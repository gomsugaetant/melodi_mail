from __future__ import annotations

import asyncio
import ssl
import smtplib
from email.message import EmailMessage
from typing import TYPE_CHECKING, Any

from core.mail.provider import MailProvider
from core.mail.message import MailMessage
from core.mail.exceptions import SendException
from modules.melodi_mail.repositories.smtp_repository import SmtpRepository, MailLogRepository

if TYPE_CHECKING:
    from core import Application
    from core.module import ApplicationModule


class MultiSmtpMailProvider(MailProvider):
    """
    Fournisseur d'e-mails multi-comptes SMTP avec rotation automatique
    et gestion des quotas mensuels, géré par le module melodi_mail.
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
        def _test():
            try:
                if acc.encryption == "ssl":
                    ctx = ssl.create_default_context()
                    s = smtplib.SMTP_SSL(acc.host, int(acc.port), context=ctx, timeout=8)
                else:
                    s = smtplib.SMTP(acc.host, int(acc.port), timeout=8)
                    if acc.encryption == "tls":
                        s.starttls()
                if acc.username and acc.password:
                    s.login(acc.username, acc.password)
                s.quit()
                return True, f"Connexion SMTP réussie à {acc.host}:{acc.port}"
            except Exception as exc:
                return False, f"Échec de connexion SMTP ({acc.host}:{acc.port}): {exc}"

        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(None, _test)

    async def send_with_account(self, acc: Any, message: MailMessage) -> None:
        msg = EmailMessage()
        msg["Subject"] = message.subject
        sender_addr = message.sender or (f"{acc.from_name} <{acc.from_email}>" if getattr(acc, "from_name", None) else acc.from_email)
        msg["From"] = sender_addr
        recipient_str = ", ".join(message.to) if isinstance(message.to, list) else str(message.to)
        msg["To"] = recipient_str
        if message.cc:
            msg["Cc"] = ", ".join(message.cc) if isinstance(message.cc, list) else str(message.cc)
        if message.reply_to:
            msg["Reply-To"] = message.reply_to

        if message.html_body and message.text_body:
            msg.set_content(message.text_body)
            msg.add_alternative(message.html_body, subtype="html")
        elif message.html_body:
            msg.set_content(message.html_body, subtype="html")
        else:
            msg.set_content(message.text_body or "")

        for att in (message.attachments or []):
            maintype, subtype = att.mime_type.split("/", 1) if "/" in att.mime_type else ("application", "octet-stream")
            msg.add_attachment(att.content, maintype=maintype, subtype=subtype, filename=att.filename)

        def _send():
            if acc.encryption == "ssl":
                context = ssl.create_default_context()
                server = smtplib.SMTP_SSL(acc.host, int(acc.port), context=context, timeout=30)
            else:
                server = smtplib.SMTP(acc.host, int(acc.port), timeout=30)
                if acc.encryption == "tls":
                    server.starttls()

            if acc.username and acc.password:
                server.login(acc.username, acc.password)

            server.send_message(msg)
            server.quit()

        loop = asyncio.get_running_loop()
        try:
            await loop.run_in_executor(None, _send)
            await self.smtp_repo.increment_sent(acc.smtp_id)
            await self.log_repo.create_log(
                recipient=recipient_str,
                sender=sender_addr,
                subject=message.subject,
                provider="smtp",
                smtp_account_name=acc.name,
                status="sent",
            )
        except Exception as exc:
            await self.log_repo.create_log(
                recipient=recipient_str,
                sender=sender_addr,
                subject=message.subject,
                provider="smtp",
                smtp_account_name=acc.name,
                status="failed",
                error_message=str(exc),
            )
            raise SendException(f"Erreur d'envoi SMTP ({acc.name}): {exc}") from exc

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
    """Service métier du module melodi_mail pour la configuration, l'envoi et le test d'e-mails."""

    def __init__(self, module: "ApplicationModule"):
        self.module = module
        self.app = module.app
        self.smtp_repo = SmtpRepository(module)
        self.log_repo = MailLogRepository(module)
        self.multi_smtp_provider = MultiSmtpMailProvider(self.app, module)

    async def get_config(self) -> dict:
        from core.utils import get_config_db
        provider = await get_config_db("email_backend", prefix="melodi_mail", default="smtp", app=self.app)
        default_from = await get_config_db("default_from", prefix="melodi_mail", default="noreply@melodi.local", app=self.app)
        ses_region = await get_config_db("aws_ses_region", prefix="melodi_mail", default="us-east-1", app=self.app)
        ses_access_key = await get_config_db("aws_ses_access_key_id", prefix="melodi_mail", default="", app=self.app)
        postfix_host = await get_config_db("postfix_host", prefix="melodi_mail", default="localhost", app=self.app)
        postfix_port = await get_config_db("postfix_port", prefix="melodi_mail", default="25", app=self.app)
        return {
            "email_backend": provider or "smtp",
            "default_from": default_from or "noreply@melodi.local",
            "aws_ses_region": ses_region or "us-east-1",
            "aws_ses_access_key_id": ses_access_key or "",
            "postfix_host": postfix_host or "localhost",
            "postfix_port": int(postfix_port) if str(postfix_port).isdigit() else 25,
        }

    async def save_config(self, data: dict) -> dict:
        from core.utils import save_config_db
        allowed_keys = [
            "email_backend",
            "default_from",
            "aws_ses_region",
            "aws_ses_access_key_id",
            "aws_ses_secret_access_key",
            "postfix_host",
            "postfix_port",
        ]
        for k in allowed_keys:
            if k in data and data[k] is not None:
                if k == "aws_ses_secret_access_key" and not str(data[k]).strip():
                    continue
                await save_config_db(k, str(data[k]).strip(), prefix="melodi_mail", app=self.app)

        if "email_backend" in data and hasattr(self.app, "mail_service") and self.app.mail_service:
            backend = str(data["email_backend"]).strip().lower()
            try:
                self.app.mail_service.set_default_provider(backend)
            except Exception:
                pass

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

        # Si un compte SMTP spécifique est ciblé
        if smtp_id:
            acc = await self.smtp_repo.get_account_by_id(smtp_id)
            if not acc:
                return {"success": False, "error": f"Compte SMTP '{smtp_id}' introuvable."}
            await self.multi_smtp_provider.send_with_account(acc, msg)
            return {"success": True, "message": f"E-mail envoyé avec succès via '{acc.name}'."}

        provider_name = cfg.get("email_backend", "smtp")
        if provider_name == "smtp":
            await self.multi_smtp_provider.send(msg)
            return {"success": True, "message": f"E-mail envoyé avec succès à {to}."}

        # Délégation vers MailService du core pour SES / Postfix
        mail_svc = getattr(self.app, "mail_service", None)
        if mail_svc:
            try:
                await mail_svc.send_async(msg, provider_name=provider_name)
                recipient_str = ", ".join(msg.to)
                await self.log_repo.create_log(
                    recipient=recipient_str,
                    sender=from_addr,
                    subject=subject,
                    provider=provider_name,
                    status="sent",
                )
                return {"success": True, "message": f"E-mail envoyé via '{provider_name}' à {recipient_str}."}
            except Exception as exc:
                recipient_str = ", ".join(msg.to)
                await self.log_repo.create_log(
                    recipient=recipient_str,
                    sender=from_addr,
                    subject=subject,
                    provider=provider_name,
                    status="failed",
                    error_message=str(exc),
                )
                return {"success": False, "error": str(exc)}

        return {"success": False, "error": "Service de messagerie indisponible."}
