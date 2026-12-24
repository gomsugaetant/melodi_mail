from __future__ import annotations

import logging
from core.module import ApplicationModule, Permission
from modules.melodi_mail.controllers.api import MailAPIController
from modules.melodi_mail.controllers.web import MailWebController
from modules.melodi_mail.engine import MailService
from modules.melodi_mail.services import (
    EmailServiceRegistry,
    MailDeliverabilityService,
    MailManagerService,
    validate_email_provider,
)

logger = logging.getLogger("melodi_mail")


class MelodiMailModule(ApplicationModule):
    """
    Module central de gestion des e-mails de MELODI ERP :
    - Comptes SMTP unitaires (chacun enregistré comme un provider indépendant).
    - Registre central des providers d'e-mails (EmailServiceRegistry) ouvert aux modules tiers.
    - Stratégie d'envoi multi-providers (ordre, bascule, déclassement, tests individuels).
    - Protection anti-rebond (liste de suppression) & journaux d'envoi.
    """

    def __init__(self):
        super().__init__(name="melodi_mail", router_name="melodi_mail")
        self.mail_service: MailService | None = None
        self.mail_manager: MailManagerService | None = None
        self.deliverability_service: MailDeliverabilityService | None = None

    def _get_permissions(self):
        return [
            Permission(self, "mail:read", description="Consulter les comptes SMTP, la stratégie, les fournisseurs et les journaux d'e-mails"),
            Permission(self, "mail:write", description="Configurer les serveurs SMTP, la stratégie d'envoi et la liste anti-rebond"),
            Permission(self, "mail:send", description="Envoyer des e-mails et tester les fournisseurs"),
        ]

    async def run_dev_migrations(self):
        from modules.melodi_mail.models import MailLogModel, MailSuppressionModel, SmtpAccountModel
        from modules.melodi_mail.config import MailTables

        if getattr(self.app, "db", None) is not None and self.app.db.is_postgresql():
            import importlib
            from core.db.partitioning import ensure_partitioned_table_pg
            mig_mod = importlib.import_module(
                "modules.melodi_mail.migrations.001_partition_mail_logs"
            )
            async with self.app.db.get_session() as session:
                await ensure_partitioned_table_pg(
                    session,
                    MailTables.MAIL_LOGS,
                    mig_mod.MAIL_LOGS_PG_DDL,
                    index_sqls=mig_mod.MAIL_LOGS_PG_INDEXES,
                )
                await session.commit()

        await self.app.db.create_all([SmtpAccountModel, MailLogModel, MailSuppressionModel])

    async def load(self):
        if getattr(getattr(self.app, "server", None), "app", None) and self.app.server.app.debug:
            await self.run_dev_migrations()

        self.permissions = self._get_permissions()
        self.mail_service = MailService(app=self.app)
        self.app.mail_service = self.mail_service
        self.app.email_manager = self.mail_service
        self.mail_manager = MailManagerService(self)
        self.deliverability_service = MailDeliverabilityService(self)

        # Schéma idempotent de l'Outbox (ml_mail_logs) + enregistrement des tâches TaskManager
        try:
            await self.mail_manager.log_repo.ensure_schema()
        except Exception as exc:
            logger.warning("[melodi_mail] Migration colonnes Outbox ignorée : %s", exc)
        try:
            from modules.melodi_mail.config import MailTables
            self.register_partitioned_table(
                table_name=MailTables.MAIL_LOGS,
                column="created_at",
                interval="monthly",
                precreate=3,
                create_default=True,
                retention_periods=12,
                retention_action="detach",
                description="Journal d'audit & Outbox e-mails",
            )
        except Exception as exc:
            logger.debug("[melodi_mail] Déclaration PartitionManager ignorée : %s", exc)
        try:
            from modules.melodi_mail.tasks import register_mail_tasks

            register_mail_tasks(self)
        except Exception as exc:
            logger.warning("[melodi_mail] Enregistrement tâches TaskManager ignoré : %s", exc)

        # Schéma idempotent de la liste anti-rebond + hooks Core Mail
        try:
            await self.deliverability_service.ensure_schema()
            if hasattr(self.app, "hook_manager") and self.app.hook_manager:
                self.app.hook_manager.event_listener.add(
                    "core", "mail.recipient_invalid", self.deliverability_service.on_recipient_invalid
                )
                self.app.hook_manager.filter.register(
                    "core", "mail.before_send", self.deliverability_service.filter_before_send
                )
        except Exception as exc:
            logger.warning("[melodi_mail] Initialisation anti-rebond ignorée : %s", exc)

        # Synchronisation de tous les comptes SMTP unitaires dans EmailServiceRegistry & app.mail_service
        await self.mail_manager.sync_all_smtp_providers()

        # Routes API (publiques/API et admin)
        for router in (self.api_router, self.api_admin_router):
            router.add_route("/config", MailAPIController.get_config, methods=["GET"])
            router.add_route("/config", MailAPIController.save_config, methods=["POST"])
            router.add_route("/smtp-accounts", MailAPIController.list_smtp_accounts, methods=["GET"])
            router.add_route("/smtp-accounts", MailAPIController.save_smtp_account, methods=["POST"])
            router.add_route("/smtp-accounts/delete", MailAPIController.delete_smtp_account, methods=["POST", "DELETE"])
            router.add_route("/smtp-accounts/test", MailAPIController.test_smtp_account, methods=["POST"])
            router.add_route("/send", MailAPIController.send_email, methods=["POST"])
            router.add_route("/send-bulk", MailAPIController.send_bulk_email, methods=["POST"])
            router.add_route("/batches/status", MailAPIController.get_batch_status, methods=["GET"])
            router.add_route("/batches/<batch_id>", MailAPIController.get_batch_status, methods=["GET"])
            router.add_route("/logs", MailAPIController.list_logs, methods=["GET"])
            router.add_route("/logs/retry", MailAPIController.retry_log, methods=["POST"])
            router.add_route("/providers", MailAPIController.get_providers, methods=["GET"])
            router.add_route("/providers/toggle", MailAPIController.toggle_provider, methods=["POST"])
            router.add_route("/providers/default", MailAPIController.set_default_provider, methods=["POST"])
            router.add_route("/strategy", MailAPIController.save_strategy, methods=["POST"])
            router.add_route("/strategy/test", MailAPIController.test_strategy, methods=["POST"])
            router.add_route("/suppressions", MailAPIController.list_suppressions, methods=["GET"])
            router.add_route("/suppressions/remove", MailAPIController.remove_suppression, methods=["POST"])

        # Route Web SPA
        self.admin_router.add_route("/", MailWebController.index, methods=["GET"])

        # Actions hooks exposées aux autres modules (ex. providers tiers SES/Mailgun/Brevo)
        self.add_action("send_email", self.action_send_email)
        self.add_action("send_bulk", self.action_send_bulk)
        self.add_action("register_email_service", self.action_register_email_service)
        self.add_action("unregister_email_service", self.action_unregister_email_service)
        self.add_action("get_email_services", self.action_get_email_services)
        self.add_action("get_active_email_services", self.action_get_active_email_services)
        self.add_action("sync_email_strategy", self.action_sync_email_strategy)

        # Navigation Admin
        self.add_navigation()

    async def action_sync_email_strategy(self, payload: dict | None = None):
        """Resynchronise tous les providers et la stratégie avec app.mail_service (ex. après soft_reload)."""
        if self.mail_manager:
            await self.mail_manager.sync_all_smtp_providers()
        registry = EmailServiceRegistry.get_instance(self.app)
        return await registry.sync_mail_service(self.app)

    async def action_register_email_service(self, payload: dict):
        """Enregistre un provider d'e-mail externe (module tiers) dans melodi_mail."""
        registry = EmailServiceRegistry.get_instance(self.app)
        desc = registry.register_service(payload)

        mail_service = getattr(self.app, "mail_service", None)
        if mail_service:
            if desc.provider is not None:
                is_valid, missing_methods = validate_email_provider(desc.provider)
                if not is_valid:
                    error_msg = (
                        f"Rejet du provider d'email '{desc.id}' fourni par le module '{desc.module}' : "
                        f"la classe '{type(desc.provider).__name__}' n'est pas conforme au contrat MailProvider. "
                        f"Méthodes obligatoires manquantes ou invalides : {', '.join(missing_methods)}."
                    )
                    logger.error("[MELODI Mail] %s", error_msg)
                    desc.extra["validation_error"] = error_msg
                    desc.enabled = False
                    return {"success": False, "error": error_msg, **desc.to_dict()}
                desc.extra.pop("validation_error", None)
                mail_service.register_provider(desc.id, desc.provider)
            elif desc.module and desc.module != "melodi_mail" and desc.id not in ["smtp", "ses", "postfix"]:
                from modules.melodi_mail.services.custom_module_provider import CustomModuleMailProvider

                mail_service.register_provider(desc.id, CustomModuleMailProvider(app=self.app, target_module=desc.module))

        res = desc.to_dict()
        res["success"] = True
        return res

    async def action_unregister_email_service(self, payload: dict):
        service_id = payload.get("id") or payload.get("service_id")
        if not service_id:
            return {"success": False, "error": "L'identifiant du service ('id') est requis."}
        registry = EmailServiceRegistry.get_instance(self.app)
        removed = registry.unregister_service(service_id)
        mail_service = getattr(self.app, "mail_service", None)
        if mail_service:
            mail_service.unregister_provider(service_id)
        return {"success": removed, "id": service_id}

    async def action_get_email_services(self, payload: dict | None = None):
        registry = EmailServiceRegistry.get_instance(self.app)
        return [s.to_dict() for s in await registry.list_services_enriched()]

    async def action_get_active_email_services(self, payload: dict | None = None):
        registry = EmailServiceRegistry.get_instance(self.app)
        return [s.to_dict() for s in await registry.list_active_services()]

    async def action_send_email(self, payload: dict):
        """
        Action hook permettant aux autres modules d'envoyer un e-mail via ``melodi_mail``.

        Par défaut, passe par l'Outbox asynchrone + ``TaskManager`` (non bloquant) avec
        support optionnel d'un ``callback`` d'action ``{"module": "...", "action": "...", "context": {...}}``.
        Passer ``immediate=True`` (ou ``async_queue=False``) pour forcer un envoi direct.
        """
        if not self.mail_manager:
            return {"success": False, "error": "MailManagerService non initialisé"}
        to = payload.get("to")
        subject = payload.get("subject", "Notification MELODI")
        html_body = payload.get("html_body")
        text_body = payload.get("text_body")
        sender = payload.get("sender")
        smtp_id = payload.get("smtp_id")
        provider = payload.get("provider")
        cc = payload.get("cc")
        bcc = payload.get("bcc")
        reply_to = payload.get("reply_to")
        callback = payload.get("callback")
        immediate = bool(payload.get("immediate", False))
        async_queue = payload.get("async_queue")
        use_queue = (not immediate) if async_queue is None else bool(async_queue)

        if not to:
            return {"success": False, "error": "Champ 'to' requis"}

        if use_queue:
            return await self.mail_manager.enqueue_mail(
                to=to,
                subject=subject,
                html_body=html_body,
                text_body=text_body,
                sender=sender,
                smtp_id=smtp_id,
                provider=provider,
                cc=cc,
                bcc=bcc,
                reply_to=reply_to,
                callback=callback,
                max_retries=int(payload.get("max_retries", 3)),
            )

        return await self.mail_manager.send_mail(
            to=to,
            subject=subject,
            html_body=html_body,
            text_body=text_body,
            sender=sender,
            smtp_id=smtp_id,
        )

    async def action_send_bulk(self, payload: dict):
        """
        Action hook permettant aux autres modules d'envoyer un lot d'e-mails individuels
        (1 e-mail par destinataire, isolation des erreurs, découpage TaskManager).
        """
        if not self.mail_manager:
            return {"success": False, "error": "MailManagerService non initialisé"}
        recipients = payload.get("recipients")
        if recipients is None:
            recipients = payload.get("to")
        subject = payload.get("subject", "Notification MELODI")
        if not recipients:
            return {"success": False, "error": "Champ 'recipients' requis"}
        return await self.mail_manager.enqueue_bulk_mail(
            recipients=recipients,
            subject=subject,
            html_body=payload.get("html_body"),
            text_body=payload.get("text_body"),
            sender=payload.get("sender"),
            smtp_id=payload.get("smtp_id"),
            provider=payload.get("provider"),
            reply_to=payload.get("reply_to"),
            callback=payload.get("callback"),
            max_retries=int(payload.get("max_retries", 3)),
            chunk_size=int(payload.get("chunk_size", 100)),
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
