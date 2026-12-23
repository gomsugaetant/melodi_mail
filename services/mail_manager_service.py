from __future__ import annotations

import asyncio
import inspect
import json
import logging
import smtplib
import ssl
from datetime import datetime, timezone
from email.message import EmailMessage
from typing import TYPE_CHECKING, Any

from modules.melodi_mail.engine.enums import MailFailureReason
from modules.melodi_mail.engine.exceptions import MailException, SendException
from modules.melodi_mail.engine.message import MailMessage
from modules.melodi_mail.engine.provider import MailProvider
from modules.melodi_mail.repositories.smtp_repository import MailLogRepository, SmtpRepository
from modules.melodi_mail.services.email_service_registry import EmailServiceRegistry
from modules.melodi_mail.services.single_smtp_provider import (
    SingleSmtpAccountProvider,
    make_smtp_provider_id,
)

if TYPE_CHECKING:
    from core import Application
    from core.module import ApplicationModule

logger = logging.getLogger("melodi_mail.service")


class MultiSmtpMailProvider(MailProvider):
    """
    Fournisseur d'e-mails multi-comptes SMTP (conservé pour compatibilité ascendante).

    Note : chaque compte SMTP est désormais enregistré individuellement via
    :class:`SingleSmtpAccountProvider` afin que l'administrateur puisse
    ordonner librement sa stratégie globale dans `/admin/settings#/email`.
    """

    def __init__(self, app: "Application", module: "ApplicationModule | None" = None):
        self.app = app
        self.module = module
        self.smtp_repo = SmtpRepository(module or app)
        self.log_repo = MailLogRepository(module or app)

    async def connect(self) -> None:
        pass

    async def disconnect(self) -> None:
        pass

    async def verify_connection(self) -> bool:
        acc = await self.smtp_repo.get_available_account()
        if not acc:
            return False
        ok, _ = await self.test_account(acc)
        return ok

    @staticmethod
    async def test_account(acc: Any) -> tuple[bool, str]:
        return await SingleSmtpAccountProvider.test_account(acc)

    async def send_with_account(self, acc: Any, message: MailMessage) -> None:
        single = SingleSmtpAccountProvider(
            app=self.app,
            smtp_id=acc.smtp_id,
            module=self.module,
            smtp_repo=self.smtp_repo,
            log_repo=self.log_repo,
        )
        await single.send(message)

    async def send(self, message: MailMessage) -> None:
        acc = await self.smtp_repo.get_available_account()
        if not acc:
            recipient_str = ", ".join(message.to) if isinstance(message.to, list) else str(message.to)
            await self.log_repo.create_log(
                recipient=recipient_str,
                sender=message.sender,
                subject=message.subject,
                provider="smtp",
                status="failed",
                error_message="Aucun compte SMTP actif disponible (quota atteint ou non configuré)",
            )
            raise SendException("Aucun compte SMTP actif n'est disponible (limite d'envoi atteinte ou aucun compte configuré).")
        await self.send_with_account(acc, message)

    async def send_many(self, messages: list[MailMessage]) -> None:
        for m in messages:
            await self.send(m)


class MailManagerService:
    """
    Service métier du module ``melodi_mail`` :
    - gère les comptes SMTP en base de données ;
    - enregistre **chaque compte SMTP comme un provider indépendant** dans
      ``EmailServiceRegistry`` et ``app.mail_service`` ;
    - expose l'envoi de test et le journal d'audit.
    """

    def __init__(self, module: "ApplicationModule"):
        self.module = module
        self.app = module.app
        self.smtp_repo = SmtpRepository(module)
        self.log_repo = MailLogRepository(module)
        self.multi_smtp_provider = MultiSmtpMailProvider(self.app, module)
        self._unit_providers: dict[str, SingleSmtpAccountProvider] = {}
        self.retry_backoff_seconds: tuple[int, ...] = (15, 60, 300)
        self._retry_tasks: set[asyncio.Task] = set()

    def get_unit_provider(self, smtp_id: str) -> SingleSmtpAccountProvider:
        pid = make_smtp_provider_id(smtp_id)
        if pid not in self._unit_providers:
            self._unit_providers[pid] = SingleSmtpAccountProvider(
                app=self.app,
                smtp_id=smtp_id,
                module=self.module,
                smtp_repo=self.smtp_repo,
                log_repo=self.log_repo,
            )
        return self._unit_providers[pid]

    def build_provider_payload(self, acc: Any) -> dict[str, Any]:
        pid = make_smtp_provider_id(acc.smtp_id)
        provider = self.get_unit_provider(acc.smtp_id)
        quota_label = f"{acc.sent_this_month}/{acc.max_per_month}" if acc.max_per_month else "illimité"
        status_suffix = "" if acc.is_active else " [Compte désactivé]"
        return {
            "id": pid,
            "name": f"SMTP — {acc.name}",
            "description": f"{acc.host}:{acc.port} ({acc.from_email}) · Quota : {quota_label}{status_suffix}",
            "icon": "mail",
            "config_url": "/admin/melodi_mail/",
            "module": self.module.name,
            "provider": provider,
            "extra": {
                "smtp_id": acc.smtp_id,
                "account_name": acc.name,
                "host": acc.host,
                "port": acc.port,
                "encryption": acc.encryption,
                "from_email": acc.from_email,
                "quota_used": int(acc.sent_this_month or 0),
                "quota_max": int(acc.max_per_month or 0),
                "account_active": bool(acc.is_active),
                "transport": "smtp",
            },
        }

    async def register_smtp_account_provider(self, acc: Any) -> dict[str, Any] | None:
        """Enregistre ou met à jour un compte SMTP comme provider indépendant dans melodi_mail."""
        payload = self.build_provider_payload(acc)
        pid = payload["id"]
        provider = payload["provider"]

        registry = EmailServiceRegistry.get_instance(self.app)
        desc = registry.register_service(payload)

        mail_service = getattr(self.app, "mail_service", None)
        if mail_service is not None and hasattr(mail_service, "register_provider"):
            mail_service.register_provider(pid, provider)

        try:
            await registry.sync_mail_service(self.app)
        except Exception as exc:
            logger.debug("[melodi_mail] Sync stratégie après enregistrement '%s' ignorée : %s", pid, exc)

        res = desc.to_dict()
        res["success"] = True
        return res

    async def unregister_smtp_account_provider(self, smtp_id: str) -> None:
        """Désenregistre un compte SMTP supprimé du registre melodi_mail et de MailService."""
        pid = make_smtp_provider_id(smtp_id)
        self._unit_providers.pop(pid, None)

        registry = EmailServiceRegistry.get_instance(self.app)
        registry.unregister_service(pid)

        mail_service = getattr(self.app, "mail_service", None)
        if mail_service is not None and hasattr(mail_service, "unregister_provider"):
            mail_service.unregister_provider(pid)

        try:
            await registry.sync_mail_service(self.app)
        except Exception as exc:
            logger.debug("[melodi_mail] Sync stratégie après suppression '%s' ignorée : %s", pid, exc)

    async def sync_all_smtp_providers(self) -> list[str]:
        """Synchronise tous les comptes SMTP en base comme providers indépendants."""
        registered_ids: list[str] = []
        try:
            accounts = await self.smtp_repo.get_all_accounts()
        except Exception as exc:
            logger.warning("[melodi_mail] Impossible de charger les comptes SMTP pour enregistrement : %s", exc)
            return registered_ids

        registry = EmailServiceRegistry.get_instance(self.app)

        # Désenregistrer d'éventuels comptes obsolètes en mémoire
        current_pids = {make_smtp_provider_id(a.smtp_id) for a in accounts}
        for stale_pid in list(self._unit_providers.keys()):
            if stale_pid not in current_pids:
                self._unit_providers.pop(stale_pid, None)
                registry.unregister_service(stale_pid)
                mail_service = getattr(self.app, "mail_service", None)
                if mail_service is not None and hasattr(mail_service, "unregister_provider"):
                    mail_service.unregister_provider(stale_pid)

        for acc in accounts:
            payload = self.build_provider_payload(acc)
            pid = payload["id"]
            registry.register_service(payload)
            registered_ids.append(pid)

        try:
            await registry.sync_mail_service(self.app)
        except Exception as exc:
            logger.debug("[melodi_mail] Sync stratégie initiale ignorée : %s", exc)

        return registered_ids

    async def get_config(self) -> dict:
        from core.utils import get_config_db

        default_from = await get_config_db("default_from", prefix="melodi_mail", default="noreply@melodi.local", app=self.app)
        return {
            "default_from": default_from or "noreply@melodi.local",
        }

    async def save_config(self, data: dict) -> dict:
        from core.utils import save_config_db

        allowed_keys = ["default_from"]
        for k in allowed_keys:
            if k in data and data[k] is not None:
                await save_config_db(k, str(data[k]).strip(), prefix="melodi_mail", app=self.app)
        return await self.get_config()

    async def send_mail(
        self,
        to: str | list[str],
        subject: str,
        html_body: str | None = None,
        text_body: str | None = None,
        sender: str | None = None,
        smtp_id: str | None = None,
    ) -> dict:
        cfg = await self.get_config()
        from_addr = sender or cfg.get("default_from") or "noreply@melodi.local"
        msg = MailMessage(
            to=[to] if isinstance(to, str) else list(to),
            subject=subject,
            html_body=html_body,
            text_body=text_body or ("" if html_body else "(message vide)"),
            sender=from_addr,
        )

        # 1. Si un compte SMTP spécifique est ciblé
        if smtp_id:
            acc = await self.smtp_repo.get_account_by_id(smtp_id)
            if not acc:
                return {"success": False, "error": f"Compte SMTP '{smtp_id}' introuvable."}
            try:
                provider = self.get_unit_provider(smtp_id)
                await provider.send(msg)
                return {
                    "success": True,
                    "message": f"E-mail envoyé avec succès via '{acc.name}'.",
                    "used_provider": make_smtp_provider_id(smtp_id),
                }
            except MailException as exc:
                return {
                    "success": False,
                    "error": str(exc),
                    "failure_reason": exc.failure_reason.value,
                    "is_provider_fault": exc.is_provider_fault,
                }

        # 2. Routage via la stratégie globale de app.mail_service si disponible
        mail_service = getattr(self.app, "mail_service", None)
        send_with_report_fn = getattr(mail_service, "send_with_report", None) if mail_service is not None else None
        if send_with_report_fn is not None and inspect.iscoroutinefunction(send_with_report_fn):
            report = await send_with_report_fn(msg, raise_on_error=False)
            if report.success:
                recipient_str = ", ".join(msg.to)
                return {
                    "success": True,
                    "message": f"E-mail envoyé avec succès à {recipient_str} (via {report.used_provider}).",
                    "used_provider": report.used_provider,
                    "attempts": [a.to_dict() for a in report.attempts],
                    "demoted_providers": report.demoted_providers,
                }
            return {
                "success": False,
                "error": report.error_message or "Échec de l'envoi d'e-mail.",
                "failure_reason": report.failure_reason,
                "is_provider_fault": report.is_provider_fault,
                "attempts": [a.to_dict() for a in report.attempts],
                "demoted_providers": report.demoted_providers,
            }

        # 3. Fallback (tests isolés sans app.mail_service)
        try:
            await self.multi_smtp_provider.send(msg)
            recipient_str = ", ".join(msg.to)
            return {"success": True, "message": f"E-mail envoyé avec succès à {recipient_str}."}
        except MailException as exc:
            return {
                "success": False,
                "error": str(exc),
                "failure_reason": exc.failure_reason.value,
                "is_provider_fault": exc.is_provider_fault,
            }

    # ------------------------------------------------------------------ #
    #  Outbox asynchrone via TaskManager + Retries + Callback d'action    #
    # ------------------------------------------------------------------ #

    async def enqueue_mail(
        self,
        to: str | list[str],
        subject: str,
        *,
        html_body: str | None = None,
        text_body: str | None = None,
        sender: str | None = None,
        smtp_id: str | None = None,
        provider: str | None = None,
        cc: list[str] | str | None = None,
        bcc: list[str] | str | None = None,
        reply_to: str | None = None,
        callback: dict[str, Any] | None = None,
        max_retries: int = 3,
        batch_id: str | None = None,
    ) -> dict[str, Any]:
        """
        Enregistre l'e-mail dans l'Outbox (``ml_mail_logs``, statut ``queued``)
        et le planifie dans ``app.task_manager`` (non bloquant pour la requête HTTP).

        Paramètre ``callback`` (optionnel, style webhook interne) :
        ``{"module": "melodi_invoicing", "action": "on_invoice_mail_done", "context": {...}}``
        """
        cfg = await self.get_config()
        from_addr = sender or cfg.get("default_from") or "noreply@melodi.local"
        to_list = [to] if isinstance(to, str) else [str(x) for x in (to or []) if str(x).strip()]
        if not to_list:
            return {"success": False, "error": "Champ 'to' requis"}

        cc_list = [cc] if isinstance(cc, str) else list(cc or [])
        bcc_list = [bcc] if isinstance(bcc, str) else list(bcc or [])
        target_prov = provider or (make_smtp_provider_id(smtp_id) if smtp_id else None)

        cb_module = None
        cb_action = None
        cb_ctx_json = None
        cb_status = None
        if isinstance(callback, dict) and callback.get("module") and callback.get("action"):
            cb_module = str(callback["module"]).strip()
            cb_action = str(callback["action"]).strip()
            cb_ctx_json = json.dumps(callback.get("context") or {})
            cb_status = "pending"

        await self.log_repo.ensure_schema()
        entry = await self.log_repo.create_log(
            recipient=", ".join(to_list),
            sender=from_addr,
            subject=subject,
            provider=target_prov or "strategy",
            status="queued",
            batch_id=batch_id,
            text_body=text_body or ("" if html_body else "(message vide)"),
            html_body=html_body,
            cc_json=json.dumps(cc_list) if cc_list else None,
            bcc_json=json.dumps(bcc_list) if bcc_list else None,
            reply_to=reply_to,
            target_provider=target_prov,
            retry_count=0,
            max_retries=max(0, int(max_retries)),
            callback_module=cb_module,
            callback_action=cb_action,
            callback_context_json=cb_ctx_json,
            callback_status=cb_status,
        )

        task_id = await self._dispatch_outbox_task(entry.log_id)
        if task_id:
            await self.log_repo.update_log(entry.log_id, task_id=task_id)

        return {
            "success": True,
            "queued": True,
            "log_id": entry.log_id,
            "batch_id": batch_id,
            "task_id": task_id,
            "status": "queued",
            "message": f"E-mail mis en file d'attente ({entry.log_id}).",
        }

    @staticmethod
    def _render_template_vars(template_str: str | None, variables: dict[str, Any]) -> str | None:
        """Remplace les marqueurs simples ``{{cle}}`` sans exécution dynamique."""
        if template_str is None:
            return None
        out = str(template_str)
        for k, v in (variables or {}).items():
            key = str(k).strip()
            if not key:
                continue
            val = "" if v is None else str(v)
            out = out.replace(f"{{{{{key}}}}}", val).replace(f"{{{{ {key} }}}}", val)
        return out

    @staticmethod
    def parse_bulk_recipients(raw_recipients: Any) -> list[dict[str, Any]]:
        """
        Normalise une entrée de destinataires groupés :
        - chaîne multi-lignes / séparée par virgules ou points-virgules
        - liste de chaînes ["a@b.com", ...]
        - liste d'objets [{"to": "a@b.com", "variables": {...}, "subject": ...}]
        Déduplique par adresse (insensible à la casse) en conservant l'ordre.
        """
        import re

        items: list[dict[str, Any]] = []
        if isinstance(raw_recipients, str):
            tokens = [t.strip() for t in re.split(r"[\r\n,;]+", raw_recipients) if t.strip()]
            raw_list: list[Any] = tokens
        elif isinstance(raw_recipients, (list, tuple, set)):
            raw_list = list(raw_recipients)
        else:
            raw_list = []

        seen: set[str] = set()
        for entry in raw_list:
            if isinstance(entry, str):
                addr = entry.strip()
                item_obj: dict[str, Any] = {"to": addr, "variables": {"email": addr}}
            elif isinstance(entry, dict):
                addr = str(entry.get("to") or entry.get("email") or "").strip()
                vars_map = dict(entry.get("variables") or {})
                vars_map.setdefault("email", addr)
                item_obj = {
                    "to": addr,
                    "variables": vars_map,
                    "subject": entry.get("subject"),
                    "text_body": entry.get("text_body"),
                    "html_body": entry.get("html_body"),
                    "callback": entry.get("callback"),
                }
            else:
                continue

            if not addr:
                continue
            norm = addr.lower()
            if norm in seen:
                continue
            seen.add(norm)
            items.append(item_obj)
        return items

    async def process_bulk_chunk(
        self,
        *,
        batch_id: str,
        items: list[dict[str, Any]],
        subject: str,
        html_body: str | None = None,
        text_body: str | None = None,
        sender: str | None = None,
        smtp_id: str | None = None,
        provider: str | None = None,
        reply_to: str | None = None,
        callback: dict[str, Any] | None = None,
        max_retries: int = 3,
    ) -> dict[str, Any]:
        """Met en file individuellement chaque destinataire d'un chunk (isolation totale des erreurs)."""
        enqueued = 0
        log_ids: list[str] = []
        for item in items or []:
            to_addr = str(item.get("to") or "").strip()
            if not to_addr:
                continue
            vars_map = dict(item.get("variables") or {})
            vars_map.setdefault("email", to_addr)
            item_subject = self._render_template_vars(item.get("subject") or subject, vars_map) or subject
            item_text = self._render_template_vars(
                item.get("text_body") if item.get("text_body") is not None else text_body,
                vars_map,
            )
            item_html = self._render_template_vars(
                item.get("html_body") if item.get("html_body") is not None else html_body,
                vars_map,
            )
            item_cb = item.get("callback") or callback
            if isinstance(item_cb, dict) and item_cb.get("module") and item_cb.get("action"):
                ctx = dict(item_cb.get("context") or {})
                ctx.setdefault("batch_id", batch_id)
                ctx.setdefault("recipient", to_addr)
                item_cb = {
                    "module": item_cb["module"],
                    "action": item_cb["action"],
                    "context": ctx,
                }

            res = await self.enqueue_mail(
                to=to_addr,
                subject=item_subject,
                html_body=item_html,
                text_body=item_text,
                sender=sender,
                smtp_id=smtp_id,
                provider=provider,
                reply_to=reply_to,
                callback=item_cb,
                max_retries=max_retries,
                batch_id=batch_id,
            )
            if res.get("success") and res.get("log_id"):
                enqueued += 1
                log_ids.append(res["log_id"])

        return {"success": True, "batch_id": batch_id, "enqueued": enqueued, "log_ids": log_ids}

    async def enqueue_bulk_mail(
        self,
        recipients: Any,
        subject: str,
        *,
        html_body: str | None = None,
        text_body: str | None = None,
        sender: str | None = None,
        smtp_id: str | None = None,
        provider: str | None = None,
        reply_to: str | None = None,
        callback: dict[str, Any] | None = None,
        max_retries: int = 3,
        chunk_size: int = 100,
    ) -> dict[str, Any]:
        """
        Planifie un envoi groupé d'e-mails individuels (1 e-mail / destinataire, isolation complète).
        - Petits lots (<= chunk_size) : mise en file Outbox immédiate de chaque e-mail.
        - Gros lots (> chunk_size) : découpage en chunks dispatchés dans ``app.task_manager``.
        """
        import uuid as _uuid

        items = self.parse_bulk_recipients(recipients)
        if not items:
            return {"success": False, "error": "Aucun destinataire valide fourni."}

        batch_id = f"batch_{_uuid.uuid4().hex[:12]}"
        size = max(1, min(500, int(chunk_size or 100)))
        chunks = [items[i : i + size] for i in range(0, len(items), size)]

        task_manager = getattr(self.app, "task_manager", None) if self.app else None
        dispatch_fn = getattr(task_manager, "dispatch", None) if task_manager is not None else None
        chunk_task_ids: list[str] = []

        if len(chunks) > 1 and dispatch_fn is not None:
            for chunk in chunks:
                tid = await dispatch_fn(
                    "melodi_mail.process_bulk_chunk",
                    batch_id=batch_id,
                    items=chunk,
                    subject=subject,
                    html_body=html_body,
                    text_body=text_body,
                    sender=sender,
                    smtp_id=smtp_id,
                    provider=provider,
                    reply_to=reply_to,
                    callback=callback,
                    max_retries=max(0, int(max_retries)),
                )
                if tid:
                    chunk_task_ids.append(str(tid))
            return {
                "success": True,
                "queued": True,
                "batch_id": batch_id,
                "total_recipients": len(items),
                "chunks": len(chunks),
                "chunk_task_ids": chunk_task_ids,
                "message": f"Envoi groupé planifié pour {len(items)} destinataire(s) ({len(chunks)} lot(s)).",
            }

        res = await self.process_bulk_chunk(
            batch_id=batch_id,
            items=items,
            subject=subject,
            html_body=html_body,
            text_body=text_body,
            sender=sender,
            smtp_id=smtp_id,
            provider=provider,
            reply_to=reply_to,
            callback=callback,
            max_retries=max_retries,
        )
        return {
            "success": True,
            "queued": True,
            "batch_id": batch_id,
            "total_recipients": len(items),
            "enqueued": res.get("enqueued", 0),
            "log_ids": res.get("log_ids", []),
            "chunks": 1,
            "message": f"{res.get('enqueued', 0)} e-mail(s) mis en file d'attente (lot {batch_id}).",
        }

    async def _dispatch_outbox_task(self, log_id: str) -> str | None:
        task_manager = getattr(self.app, "task_manager", None) if self.app else None
        dispatch_fn = getattr(task_manager, "dispatch", None) if task_manager is not None else None
        if dispatch_fn is not None and inspect.iscoroutinefunction(dispatch_fn):
            try:
                return await dispatch_fn("melodi_mail.send_queued_email", log_id=log_id)
            except Exception as exc:
                logger.warning("[melodi_mail] Fallback asyncio suite erreur TaskManager (%s)", exc)

        # Fallback non bloquant si TaskManager indisponible
        bg = asyncio.create_task(self.process_queued_email(log_id))
        self._retry_tasks.add(bg)
        bg.add_done_callback(self._retry_tasks.discard)
        return None

    @staticmethod
    def _is_retryable_failure(failure_reason: str | None) -> bool:
        """
        Détermine si un échec justifie une nouvelle tentative automatique.
        Les erreurs de destinataire (syntaxe, domaine/boîte inexistant, supprimé)
        et de message/PJ invalide ne sont JAMAIS retentées.
        """
        if not failure_reason:
            return True
        try:
            reason = MailFailureReason(failure_reason)
        except ValueError:
            return True
        if reason.is_recipient_error:
            return False
        if reason in (MailFailureReason.ATTACHMENT_INVALID, MailFailureReason.MESSAGE_INVALID):
            return False
        return True

    async def _schedule_retry(self, log_id: str, retry_index: int) -> None:
        delay = (
            self.retry_backoff_seconds[min(retry_index - 1, len(self.retry_backoff_seconds) - 1)]
            if self.retry_backoff_seconds
            else 0
        )

        async def _delayed_dispatch():
            try:
                if delay > 0:
                    await asyncio.sleep(delay)
                await self._dispatch_outbox_task(log_id)
            except Exception as exc:
                logger.warning("[melodi_mail] Échec reprogrammation retry pour %s : %s", log_id, exc)

        task_handle = asyncio.create_task(_delayed_dispatch())
        self._retry_tasks.add(task_handle)
        task_handle.add_done_callback(self._retry_tasks.discard)

    async def _invoke_callback(self, entry: Any, report: Any) -> None:
        """Appelle l'action callback déclarée par le module appelant (style webhook interne)."""
        cb_module = getattr(entry, "callback_module", None)
        cb_action = getattr(entry, "callback_action", None)
        if not cb_module or not cb_action:
            return

        hook_manager = getattr(self.app, "hook_manager", None) if self.app else None
        action_mgr = getattr(hook_manager, "action", None) if hook_manager is not None else None
        if action_mgr is None:
            await self.log_repo.update_log(
                entry.log_id,
                callback_status="failed",
                callback_error="ActionManager indisponible",
            )
            return

        context_data: dict[str, Any] = {}
        raw_ctx = getattr(entry, "callback_context_json", None)
        if raw_ctx:
            try:
                parsed = json.loads(raw_ctx)
                if isinstance(parsed, dict):
                    context_data = parsed
            except Exception:
                pass

        to_list = [addr.strip() for addr in str(entry.recipient or "").split(",") if addr.strip()]
        payload = {
            "log_id": entry.log_id,
            "task_id": getattr(entry, "task_id", None),
            "status": "sent" if report.success else "failed",
            "used_provider": report.used_provider,
            "failure_reason": report.failure_reason,
            "is_provider_fault": report.is_provider_fault,
            "error_message": report.error_message,
            "to": to_list,
            "subject": entry.subject,
            "attempts": [a.to_dict() for a in (report.attempts or [])],
            "context": context_data,
        }

        try:
            await action_mgr.execute(cb_module, cb_action, payload)
            await self.log_repo.update_log(
                entry.log_id,
                callback_status="delivered",
                callback_error=None,
            )
        except Exception as exc:
            logger.warning(
                "[melodi_mail] Échec callback %s.%s pour log %s : %s",
                cb_module,
                cb_action,
                entry.log_id,
                exc,
            )
            await self.log_repo.update_log(
                entry.log_id,
                callback_status="failed",
                callback_error=str(exc)[:500],
            )
            error_tracker = getattr(self.app, "error_tracker", None) if self.app else None
            if error_tracker is not None:
                try:
                    await error_tracker.capture_exception(
                        exc,
                        module="melodi_mail",
                        code="melodi_mail.callback_failed",
                        context={
                            "log_id": entry.log_id,
                            "callback_module": cb_module,
                            "callback_action": cb_action,
                        },
                    )
                except Exception:
                    pass

    async def process_queued_email(self, log_id: str) -> dict[str, Any]:
        """
        Exécuté par le worker ``TaskManager`` (``melodi_mail.send_queued_email``) :
        - Envoie via ``app.mail_service.send_with_report`` (stratégie multi-providers).
        - Met à jour la ligne Outbox (``sent``, ``retrying`` ou ``failed``).
        - Programme un retry automatique sur panne temporaire / réseau local.
        - Appelle le callback d'action déclaré par le module appelant sur état final.
        """
        entry = await self.log_repo.get_log_by_id(log_id)
        if not entry:
            return {"success": False, "error": f"Entrée Outbox '{log_id}' introuvable."}

        await self.log_repo.update_log(log_id, status="sending")

        to_list = [addr.strip() for addr in str(entry.recipient or "").split(",") if addr.strip()]
        cc_list = json.loads(entry.cc_json) if getattr(entry, "cc_json", None) else []
        bcc_list = json.loads(entry.bcc_json) if getattr(entry, "bcc_json", None) else []

        msg = MailMessage(
            to=to_list,
            cc=cc_list,
            bcc=bcc_list,
            reply_to=getattr(entry, "reply_to", None),
            subject=entry.subject,
            sender=entry.sender or "noreply@melodi.local",
            text_body=getattr(entry, "text_body", None) or "",
            html_body=getattr(entry, "html_body", None),
        )

        mail_service = getattr(self.app, "mail_service", None) if self.app else None
        if mail_service is None or not hasattr(mail_service, "send_with_report"):
            err = "MailService indisponible dans le worker."
            await self.log_repo.update_log(
                log_id,
                status="failed",
                failure_reason=MailFailureReason.PROVIDER_MISCONFIGURED.value,
                error_message=err,
            )
            return {"success": False, "error": err}

        target_prov = getattr(entry, "target_provider", None) or None
        report = await mail_service.send_with_report(msg, provider=target_prov, raise_on_error=False)
        attempts_json = json.dumps([a.to_dict() for a in (report.attempts or [])])

        if report.success:
            updated = await self.log_repo.update_log(
                log_id,
                status="sent",
                provider=report.used_provider or entry.provider,
                failure_reason=None,
                error_message=None,
                attempts_json=attempts_json,
                sent_at=datetime.now(timezone.utc),
            )
            await self._invoke_callback(updated or entry, report)
            return {
                "success": True,
                "log_id": log_id,
                "status": "sent",
                "used_provider": report.used_provider,
            }

        # Échec : vérifier si retryable
        current_retries = int(getattr(entry, "retry_count", 0) or 0)
        max_retries = int(getattr(entry, "max_retries", 3) or 0)
        can_retry = self._is_retryable_failure(report.failure_reason) and current_retries < max_retries

        if can_retry:
            next_retry = current_retries + 1
            await self.log_repo.update_log(
                log_id,
                status="retrying",
                retry_count=next_retry,
                failure_reason=report.failure_reason,
                error_message=report.error_message,
                attempts_json=attempts_json,
            )
            await self._schedule_retry(log_id, next_retry)
            return {
                "success": False,
                "log_id": log_id,
                "status": "retrying",
                "retry_count": next_retry,
                "failure_reason": report.failure_reason,
                "error": report.error_message,
            }

        # Échec définitif : mise à jour Outbox + callback d'échec
        updated = await self.log_repo.update_log(
            log_id,
            status="failed",
            failure_reason=report.failure_reason,
            error_message=report.error_message,
            attempts_json=attempts_json,
        )
        await self._invoke_callback(updated or entry, report)
        return {
            "success": False,
            "log_id": log_id,
            "status": "failed",
            "failure_reason": report.failure_reason,
            "is_provider_fault": report.is_provider_fault,
            "error": report.error_message,
        }

    async def retry_log(self, log_id: str) -> dict[str, Any]:
        """Relance manuellement une entrée Outbox en échec depuis l'interface Admin."""
        entry = await self.log_repo.get_log_by_id(log_id)
        if not entry:
            return {"success": False, "error": f"Journal '{log_id}' introuvable."}
        if not getattr(entry, "text_body", None) and not getattr(entry, "html_body", None):
            return {
                "success": False,
                "error": "Cet ancien journal ne contient pas le corps du message et ne peut pas être relancé.",
            }

        await self.log_repo.update_log(
            log_id,
            status="queued",
            retry_count=0,
            failure_reason=None,
            error_message=None,
            callback_status="pending" if getattr(entry, "callback_action", None) else None,
            callback_error=None,
        )
        task_id = await self._dispatch_outbox_task(log_id)
        if task_id:
            await self.log_repo.update_log(log_id, task_id=task_id)

        return {
            "success": True,
            "log_id": log_id,
            "task_id": task_id,
            "status": "queued",
            "message": f"E-mail {log_id} remis en file d'attente pour renvoi.",
        }
