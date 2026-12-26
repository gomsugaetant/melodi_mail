"""Service d'orchestration SMTP, envoi direct, bulk et Outbox de ``melodi_mail``."""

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


from .mail_bulk_mixin import MailBulkMixin
from .mail_outbox_mixin import MailOutboxMixin
from .multi_smtp_provider import MultiSmtpMailProvider


class MailManagerService(MailBulkMixin, MailOutboxMixin):
    """Service métier du module ``melodi_mail`` :
- gère les comptes SMTP en base de données ;
- enregistre **chaque compte SMTP comme un provider indépendant** dans
  ``EmailServiceRegistry`` et ``app.mail_service`` ;
- expose l'envoi de test et le journal d'audit."""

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

