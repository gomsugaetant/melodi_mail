from __future__ import annotations

import logging
from typing import TYPE_CHECKING
from modules.melodi_mail.engine.provider import MailProvider
from modules.melodi_mail.engine.message import MailMessage
from modules.melodi_mail.engine.exceptions import SendException, ConnectionException

if TYPE_CHECKING:
    from core import Application

logger = logging.getLogger("melodi_mail.engine.custom_module_provider")


class CustomModuleMailProvider(MailProvider):
    """
    Fournisseur d'e-mail déléguant l'envoi à un module métier MELODI
    via le système d'actions (ActionManager).
    Le module cible doit enregistrer l'action `email_send`.
    """

    def __init__(self, app: "Application", target_module: str) -> None:
        self.app = app
        self.target_module = target_module
        self._connected = False

    async def connect(self) -> None:
        self._connected = True

    async def disconnect(self) -> None:
        self._connected = False

    async def verify_connection(self) -> bool:
        if not self.target_module:
            return False
        if self.app and hasattr(self.app, "module_manager"):
            if self.target_module not in getattr(self.app.module_manager, "modules", {}):
                return False
        return True

    async def send(self, message: MailMessage) -> None:
        if not self.target_module:
            raise SendException("Aucun module personnalisé n'est configuré pour le transport d'email.")

        payload = {
            "to": message.to,
            "subject": message.subject,
            "body": message.text_body or message.html_body,
            "html_body": message.html_body,
            "sender": message.sender,
            "cc": message.cc,
            "bcc": message.bcc,
            "reply_to": message.reply_to,
            "priority": message.priority.name if hasattr(message.priority, "name") else str(message.priority),
            "attachments": [
                {
                    "filename": a.filename,
                    "mime_type": a.mime_type,
                    "size": a.size
                }
                for a in (message.attachments or [])
            ]
        }

        try:
            res = await self.app.hook_manager.action.execute(self.target_module, "email_send", payload)
            if isinstance(res, dict) and res.get("success") is False:
                raise SendException(res.get("error", "Échec d'envoi par le module personnalisé"))
        except Exception as exc:
            logger.error("[CustomModuleMailProvider] Erreur d'envoi via '%s' : %s", self.target_module, exc)
            raise SendException(f"Erreur d'envoi via module '{self.target_module}': {exc}") from exc

    async def send_many(self, messages: list[MailMessage]) -> None:
        for msg in messages:
            await self.send(msg)
