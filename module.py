from __future__ import annotations

from core.module import ApplicationModule, Permission
from modules.melodi_mail.controllers.api import MailAPIController
from modules.melodi_mail.controllers.web import MailWebController
from modules.melodi_mail.services import MailManagerService


class MelodiMailModule(ApplicationModule):
    """Module fournisseur d'envoi d'e-mails par SMTP multi-comptes avec rotation et quotas mensuels."""

    def __init__(self):
        super().__init__(name="melodi_mail", router_name="melodi_mail")
        self.mail_manager: MailManagerService | None = None

    def _get_permissions(self):
        return [
            Permission(self, "mail:read", description="Consulter les comptes SMTP et les journaux d'e-mails"),
            Permission(self, "mail:write", description="Configurer les serveurs SMTP"),
            Permission(self, "mail:send", description="Envoyer des e-mails et messages de test via SMTP"),
        ]

    async def run_dev_migrations(self):
        from modules.melodi_mail.models import SmtpAccountModel, MailLogModel
        await self.app.db.create_all([SmtpAccountModel, MailLogModel])

    async def load(self):
        if getattr(getattr(self.app, "server", None), "app", None) and self.app.server.app.debug:
            await self.run_dev_migrations()

        self.permissions = self._get_permissions()
        self.mail_manager = MailManagerService(self)

        # Enregistrement du provider multi-SMTP auprès de core.mail.MailService
        if hasattr(self.app, "mail_service") and self.app.mail_service:
            try:
                self.app.mail_service.register_provider("smtp", self.mail_manager.multi_smtp_provider)
            except Exception as exc:
                if getattr(self.app, "error_tracker", None):
                    await self.app.error_tracker.capture_exception(
                        exc,
                        code="melodi_mail.provider_register_failed",
                        module_name=self.name,
                    )

        # Enregistrement dans EmailServiceRegistry de façon découplée via integration_with_module
        await self.integration_with_module("base", self._register_with_base_email_registry)

        # Routes API
        self.api_router.add_route("/config", MailAPIController.get_config, methods=["GET"])
        self.api_router.add_route("/config", MailAPIController.save_config, methods=["POST"])
        self.api_router.add_route("/smtp-accounts", MailAPIController.list_smtp_accounts, methods=["GET"])
        self.api_router.add_route("/smtp-accounts", MailAPIController.save_smtp_account, methods=["POST"])
        self.api_router.add_route("/smtp-accounts/delete", MailAPIController.delete_smtp_account, methods=["POST", "DELETE"])
        self.api_router.add_route("/smtp-accounts/test", MailAPIController.test_smtp_account, methods=["POST"])
        self.api_router.add_route("/send", MailAPIController.send_email, methods=["POST"])
        self.api_router.add_route("/logs", MailAPIController.list_logs, methods=["GET"])

        self.api_admin_router.add_route("/config", MailAPIController.get_config, methods=["GET"])
        self.api_admin_router.add_route("/config", MailAPIController.save_config, methods=["POST"])
        self.api_admin_router.add_route("/smtp-accounts", MailAPIController.list_smtp_accounts, methods=["GET"])
        self.api_admin_router.add_route("/smtp-accounts", MailAPIController.save_smtp_account, methods=["POST"])
        self.api_admin_router.add_route("/smtp-accounts/delete", MailAPIController.delete_smtp_account, methods=["POST", "DELETE"])
        self.api_admin_router.add_route("/smtp-accounts/test", MailAPIController.test_smtp_account, methods=["POST"])
        self.api_admin_router.add_route("/send", MailAPIController.send_email, methods=["POST"])
        self.api_admin_router.add_route("/logs", MailAPIController.list_logs, methods=["GET"])

        # Route Web SPA
        self.admin_router.add_route("/", MailWebController.index, methods=["GET"])

        # Hooks actions pour les autres modules
        self.add_action("send_email", self.action_send_email)

        # Navigation Admin
        self.add_navigation()

    async def _register_with_base_email_registry(self):
        """Enregistre melodi_mail comme fournisseur d'e-mails dans le registre."""
        if self.mail_manager:
            await self.execute_action("base", "register_email_service", {
                "id": "smtp",
                "name": "MELODI Mail (SMTP Multi-comptes)",
                "description": "Transport SMTP géré par le module dédié melodi_mail avec quotas mensuels.",
                "icon": "mail",
                "config_url": "/admin/melodi_mail/",
                "module": self.name,
                "provider": self.mail_manager.multi_smtp_provider,
            })

    async def action_send_email(self, payload: dict):
        """Action hook permettant aux autres modules d'envoyer un e-mail via melodi_mail."""
        if not self.mail_manager:
            return {"success": False, "error": "MailManagerService non initialisé"}
        to = payload.get("to")
        subject = payload.get("subject", "Notification MELODI")
        html_body = payload.get("html_body")
        text_body = payload.get("text_body")
        sender = payload.get("sender")
        smtp_id = payload.get("smtp_id")
        if not to:
            return {"success": False, "error": "Champ 'to' requis"}
        return await self.mail_manager.send_mail(
            to=to,
            subject=subject,
            html_body=html_body,
            text_body=text_body,
            sender=sender,
            smtp_id=smtp_id,
        )

    def add_navigation(self):
        self.register_navigation(
            label="Messagerie (SMTP)",
            icon="name=mail&fill=white",
            url="/admin/melodi_mail/",
            priority=60,
            required_permission="melodi_mail.mail:read",
        )


module = MelodiMailModule()
