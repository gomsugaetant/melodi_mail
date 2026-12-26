"""Fournisseur SMTP multi-comptes ``MultiSmtpMailProvider`` de ``melodi_mail``."""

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

