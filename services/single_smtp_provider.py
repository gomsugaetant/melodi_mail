"""
modules/melodi_mail/services/single_smtp_provider.py
====================================================
Provider unitaire (MailProvider) représentant un unique compte SMTP
(`SmtpAccountModel`) de `melodi_mail`.

Chaque compte SMTP configuré dans `melodi_mail` est enregistré comme un
provider indépendant (`id="melodi_mail_<smtp_id>"`) dans `EmailServiceRegistry`
et `app.mail_service`, permettant à l'administrateur de composer librement sa
stratégie multi-providers (ordre, bascule, déclassement, quotas).
"""

from __future__ import annotations

import asyncio
import smtplib
import ssl
from email.message import EmailMessage
from typing import TYPE_CHECKING, Any

from modules.melodi_mail.engine.classifier import MailFailureClassifier
from modules.melodi_mail.engine.enums import MailFailureReason
from modules.melodi_mail.engine.exceptions import (
    AuthenticationException,
    ConnectionException,
    InvalidRecipientException,
    LocalNetworkException,
    QuotaExceededException,
    SendException,
)
from modules.melodi_mail.engine.message import MailMessage
from modules.melodi_mail.engine.provider import MailProvider
from modules.melodi_mail.engine.utils import sanitize_recipients
from modules.melodi_mail.repositories.smtp_repository import MailLogRepository, SmtpRepository

if TYPE_CHECKING:
    from core import Application
    from core.module import ApplicationModule


def make_smtp_provider_id(smtp_id: str) -> str:
    """Construit l'identifiant normalisé de provider pour un compte SMTP unitaire."""
    clean = (smtp_id or "").strip().lower()
    if clean.startswith("melodi_mail_"):
        return clean
    return f"melodi_mail_{clean}"


class SingleSmtpAccountProvider(MailProvider):
    """
    Fournisseur d'e-mail unitaire lié à un seul compte ``SmtpAccountModel``.

    - Recharge dynamiquement les paramètres et le quota mensuel en base à chaque envoi.
    - Lève ``QuotaExceededException`` (faute provider) si la limite mensuelle est atteinte,
      permettant à ``MailService`` de déclasser ce compte et de basculer sur le suivant.
    - Préserve la classification exacte des erreurs SMTP / réseau (destinataire invalide vs
      panne réseau locale vs faute du serveur SMTP).
    """

    def __init__(
        self,
        app: "Application",
        smtp_id: str,
        module: "ApplicationModule | None" = None,
        smtp_repo: SmtpRepository | None = None,
        log_repo: MailLogRepository | None = None,
    ) -> None:
        self.app = app
        self.smtp_id = smtp_id
        self.provider_id = make_smtp_provider_id(smtp_id)
        self.module = module
        self.smtp_repo = smtp_repo or SmtpRepository(module or app)
        self.log_repo = log_repo or MailLogRepository(module or app)

    async def connect(self) -> None:
        pass

    async def disconnect(self) -> None:
        pass

    async def verify_connection(self) -> bool:
        acc = await self.smtp_repo.get_account_by_id(self.smtp_id)
        if not acc or not acc.is_active:
            return False
        ok, _ = await self.test_account(acc)
        return ok

    @staticmethod
    async def test_account(acc: Any) -> tuple[bool, str]:
        def _test() -> tuple[bool, str]:
            try:
                if acc.encryption == "ssl":
                    ctx = ssl.create_default_context()
                    server = smtplib.SMTP_SSL(acc.host, int(acc.port), context=ctx, timeout=8)
                else:
                    server = smtplib.SMTP(acc.host, int(acc.port), timeout=8)
                    if acc.encryption == "tls":
                        server.starttls(context=ssl.create_default_context())
                if acc.username and acc.password:
                    server.login(acc.username, acc.password)
                server.quit()
                return True, f"Connexion SMTP réussie à {acc.host}:{acc.port}"
            except Exception as exc:
                return False, f"Échec de connexion SMTP ({acc.host}:{acc.port}): {exc}"

        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(None, _test)

    @staticmethod
    def _build_mime(acc: Any, message: MailMessage) -> tuple[EmailMessage, str, str, list[str]]:
        msg = EmailMessage()
        msg["Subject"] = message.subject

        default_acc_sender = (
            f"{acc.from_name} <{acc.from_email}>"
            if getattr(acc, "from_name", None)
            else acc.from_email
        )
        sender_addr = message.sender or default_acc_sender
        if sender_addr == "noreply@melodi.local" and getattr(acc, "from_email", None):
            sender_addr = default_acc_sender
        msg["From"] = sender_addr

        clean_to = sanitize_recipients(message.to if isinstance(message.to, list) else [str(message.to)])
        clean_cc = sanitize_recipients(message.cc if isinstance(message.cc, list) else ([str(message.cc)] if message.cc else []))
        clean_bcc = sanitize_recipients(message.bcc if isinstance(message.bcc, list) else ([str(message.bcc)] if message.bcc else []))

        if not clean_to and not clean_cc and not clean_bcc:
            raise InvalidRecipientException(
                "Aucun destinataire valide (To, CC, BCC).",
                failure_reason=MailFailureReason.RECIPIENT_SYNTAX_INVALID,
                is_provider_fault=False,
            )

        recipient_str = ", ".join(clean_to)
        msg["To"] = recipient_str
        if clean_cc:
            msg["Cc"] = ", ".join(clean_cc)
        if message.reply_to:
            msg["Reply-To"] = message.reply_to

        for hdr_name, hdr_val in (getattr(message, "headers", None) or {}).items():
            if hdr_name not in msg:
                msg[hdr_name] = hdr_val

        if message.html_body and message.text_body:
            msg.set_content(message.text_body)
            msg.add_alternative(message.html_body, subtype="html")
        elif message.html_body:
            msg.set_content(message.html_body, subtype="html")
        else:
            msg.set_content(message.text_body or "")

        for att in (message.attachments or []):
            maintype, subtype = (
                att.mime_type.split("/", 1)
                if "/" in getattr(att, "mime_type", "")
                else ("application", "octet-stream")
            )
            if getattr(att, "inline", False) and getattr(att, "content_id", None):
                msg.add_related(
                    att.content,
                    maintype=maintype,
                    subtype=subtype,
                    cid=att.content_id,
                    filename=att.filename,
                )
            else:
                msg.add_attachment(
                    att.content,
                    maintype=maintype,
                    subtype=subtype,
                    filename=att.filename,
                )

        envelope_recipients = list(dict.fromkeys(clean_to + clean_cc + clean_bcc))
        return msg, sender_addr, recipient_str, envelope_recipients

    async def send(self, message: MailMessage) -> None:
        acc = await self.smtp_repo.get_account_with_reset(self.smtp_id)
        recipient_preview = ", ".join(message.to) if isinstance(message.to, list) else str(message.to)

        if not acc:
            err_msg = f"Compte SMTP '{self.smtp_id}' introuvable."
            await self.log_repo.create_log(
                recipient=recipient_preview,
                sender=message.sender,
                subject=message.subject,
                provider=self.provider_id,
                status="failed",
                error_message=f"[{MailFailureReason.PROVIDER_MISCONFIGURED.value}] {err_msg}",
            )
            raise SendException(
                err_msg,
                failure_reason=MailFailureReason.PROVIDER_MISCONFIGURED,
                is_provider_fault=True,
                provider_id=self.provider_id,
            )

        if not acc.is_active:
            err_msg = f"Compte SMTP '{acc.name}' désactivé."
            await self.log_repo.create_log(
                recipient=recipient_preview,
                sender=message.sender or acc.from_email,
                subject=message.subject,
                provider=self.provider_id,
                smtp_account_name=acc.name,
                status="failed",
                error_message=f"[{MailFailureReason.PROVIDER_DISABLED.value}] {err_msg}",
            )
            raise SendException(
                err_msg,
                failure_reason=MailFailureReason.PROVIDER_DISABLED,
                is_provider_fault=True,
                provider_id=self.provider_id,
            )

        if acc.max_per_month > 0 and acc.sent_this_month >= acc.max_per_month:
            err_msg = (
                f"Quota mensuel atteint pour '{acc.name}' "
                f"({acc.sent_this_month}/{acc.max_per_month})."
            )
            await self.log_repo.create_log(
                recipient=recipient_preview,
                sender=message.sender or acc.from_email,
                subject=message.subject,
                provider=self.provider_id,
                smtp_account_name=acc.name,
                status="failed",
                error_message=f"[{MailFailureReason.PROVIDER_QUOTA_EXCEEDED.value}] {err_msg}",
            )
            raise QuotaExceededException(
                err_msg,
                provider_id=self.provider_id,
            )

        msg, sender_addr, recipient_str, envelope_recipients = self._build_mime(acc, message)

        def _send_sync() -> None:
            if acc.encryption == "ssl":
                context = ssl.create_default_context()
                server = smtplib.SMTP_SSL(acc.host, int(acc.port), context=context, timeout=30)
            else:
                server = smtplib.SMTP(acc.host, int(acc.port), timeout=30)
                if acc.encryption == "tls":
                    server.starttls(context=ssl.create_default_context())

            try:
                if acc.username and acc.password:
                    server.login(acc.username, acc.password)
                server.send_message(msg, to_addrs=envelope_recipients)
            finally:
                try:
                    server.quit()
                except Exception:
                    try:
                        server.close()
                    except Exception:
                        pass

        loop = asyncio.get_running_loop()
        try:
            await loop.run_in_executor(None, _send_sync)
        except Exception as exc:
            classification = MailFailureClassifier.classify(exc)
            await self.log_repo.create_log(
                recipient=recipient_str,
                sender=sender_addr,
                subject=message.subject,
                provider=self.provider_id,
                smtp_account_name=acc.name,
                status="failed",
                error_message=f"[{classification.reason.value}] {classification.message}",
            )
            raise self._wrap_exception(acc.name, exc, classification) from exc

        await self.smtp_repo.increment_sent(acc.smtp_id)
        await self.log_repo.create_log(
            recipient=recipient_str,
            sender=sender_addr,
            subject=message.subject,
            provider=self.provider_id,
            smtp_account_name=acc.name,
            status="sent",
        )

    def _wrap_exception(self, acc_name: str, exc: Exception, classification: Any) -> Exception:
        reason = classification.reason
        detail = f"Erreur SMTP ({acc_name}) : {classification.message}"

        if reason == MailFailureReason.LOCAL_NETWORK_UNAVAILABLE:
            return LocalNetworkException(detail, original=exc, provider_id=self.provider_id)
        if reason.is_recipient_error:
            return InvalidRecipientException(
                detail,
                recipient=", ".join(classification.recipients) if classification.recipients else None,
                recipients=classification.recipients,
                original=exc,
                failure_reason=reason,
                is_provider_fault=False,
                smtp_code=classification.smtp_code,
                enhanced_code=classification.enhanced_code,
                provider_id=self.provider_id,
            )
        if reason == MailFailureReason.PROVIDER_AUTH_FAILED:
            return AuthenticationException(
                detail,
                original=exc,
                smtp_code=classification.smtp_code,
                enhanced_code=classification.enhanced_code,
                provider_id=self.provider_id,
            )
        if reason == MailFailureReason.PROVIDER_QUOTA_EXCEEDED:
            return QuotaExceededException(
                detail,
                original=exc,
                smtp_code=classification.smtp_code,
                enhanced_code=classification.enhanced_code,
                provider_id=self.provider_id,
            )
        if reason in (MailFailureReason.PROVIDER_UNAVAILABLE, MailFailureReason.PROVIDER_TIMEOUT):
            return ConnectionException(
                detail,
                original=exc,
                failure_reason=reason,
                is_provider_fault=True,
                smtp_code=classification.smtp_code,
                enhanced_code=classification.enhanced_code,
                provider_id=self.provider_id,
            )
        return SendException(
            detail,
            original=exc,
            failure_reason=reason,
            is_provider_fault=classification.is_provider_fault,
            smtp_code=classification.smtp_code,
            enhanced_code=classification.enhanced_code,
            provider_id=self.provider_id,
        )

    async def send_many(self, messages: list[MailMessage]) -> None:
        for m in messages:
            await self.send(m)
