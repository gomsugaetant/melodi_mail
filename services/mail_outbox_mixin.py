"""Mixin Outbox, retries exponentiels et callbacks pour ``MailManagerService``."""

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



class MailOutboxMixin:
    """Méthodes de file d'attente Outbox, retries et exécution des callbacks."""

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

