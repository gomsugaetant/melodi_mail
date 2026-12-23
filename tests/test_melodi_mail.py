import unittest
from unittest.mock import MagicMock, AsyncMock, patch
from core.routing import Request, Response
from modules.melodi_mail.controllers.api import MailAPIController
from modules.melodi_mail.controllers.web import MailWebController


class TestMelodiMailModule(unittest.IsolatedAsyncioTestCase):

    async def asyncSetUp(self):
        self.app = MagicMock()
        self.app.module_manager = MagicMock()
        self.module = MagicMock()
        self.module.dirname = "melodi_mail"
        self.module.name = "melodi_mail"
        self.module.app = self.app

        self.svc = MagicMock()
        self.svc.smtp_repo = AsyncMock()
        self.svc.log_repo = AsyncMock()
        self.module.mail_manager = self.svc
        self.app.module_manager.modules = {"melodi_mail": self.module}

    def _create_response(self):
        resp = MagicMock(spec=Response)
        resp.send_json = MagicMock(side_effect=lambda data, status=200: (data, status))
        return resp

    async def test_01_smtp_accounts_crud(self):
        """Vérifie le CRUD des comptes SMTP dans melodi_mail."""
        mock_acc = MagicMock()
        mock_acc.smtp_id = "smtp_main"
        mock_acc.name = "Serveur Principal"
        mock_acc.host = "smtp.mailgun.org"
        mock_acc.port = 587
        mock_acc.username = "postmaster"
        mock_acc.encryption = "tls"
        mock_acc.from_email = "noreply@melodi.local"
        mock_acc.from_name = "MELODI"
        mock_acc.is_active = True
        mock_acc.max_per_month = 5000
        mock_acc.sent_this_month = 10
        mock_acc.last_reset_month = "2026-11"
        mock_acc.created_at = None

        self.svc.smtp_repo.get_all_accounts.return_value = [mock_acc]
        self.svc.smtp_repo.get_account_by_id.return_value = None
        self.svc.smtp_repo.create_account.return_value = mock_acc
        self.svc.smtp_repo.delete_account.return_value = True

        req = MagicMock(spec=Request)
        req.app = self.app
        req.module = self.module

        # 1. List
        resp = self._create_response()
        data, status = await MailAPIController.list_smtp_accounts(req, resp)
        self.assertEqual(status, 200)
        self.assertTrue(data["success"])
        self.assertEqual(len(data["data"]), 1)
        self.assertEqual(data["data"][0]["smtp_id"], "smtp_main")

        # 2. Create
        req.json = {
            "name": "Nouveau Serveur",
            "host": "smtp.sendgrid.net",
            "port": 587,
            "from_email": "hello@melodi.local",
            "encryption": "tls",
        }
        resp = self._create_response()
        data, status = await MailAPIController.save_smtp_account(req, resp)
        self.assertEqual(status, 200)
        self.assertTrue(data["success"])
        self.svc.smtp_repo.create_account.assert_awaited_once()

        # 3. Delete
        req.params = {"id": "smtp_main"}
        req.query = {}
        req.json = {}
        resp = self._create_response()
        data, status = await MailAPIController.delete_smtp_account(req, resp)
        self.assertEqual(status, 200)
        self.assertTrue(data["success"])
        self.svc.smtp_repo.delete_account.assert_awaited_once_with("smtp_main")

    async def test_02_send_email_endpoint(self):
        """Vérifie l'envoi d'e-mail via POST /api/melodi_mail/send."""
        self.svc.send_mail = AsyncMock(return_value={"success": True, "message": "E-mail envoyé avec succès"})
        req = MagicMock(spec=Request)
        req.app = self.app
        req.module = self.module
        req.json = {
            "to": "dest@melodi.local",
            "subject": "Test melodi_mail",
            "text_body": "Contenu de test",
        }
        resp = self._create_response()
        data, status = await MailAPIController.send_email(req, resp)
        self.assertEqual(status, 200)
        self.assertTrue(data["success"])
        self.svc.send_mail.assert_awaited_once()

    async def test_03_logs_endpoint(self):
        """Vérifie la consultation du journal d'envoi."""
        mock_log = MagicMock()
        mock_log.log_id = "mlog_1"
        mock_log.recipient = "dest@melodi.local"
        mock_log.sender = "noreply@melodi.local"
        mock_log.subject = "Test"
        mock_log.provider = "smtp"
        mock_log.smtp_account_name = "Principal"
        mock_log.status = "sent"
        mock_log.error_message = None
        mock_log.created_at = None
        self.svc.log_repo.get_recent_logs.return_value = [mock_log]

        req = MagicMock(spec=Request)
        req.app = self.app
        req.module = self.module
        req.query = {}
        resp = self._create_response()
        data, status = await MailAPIController.list_logs(req, resp)
        self.assertEqual(status, 200)
        self.assertTrue(data["success"])
        self.assertEqual(len(data["data"]), 1)
        self.assertEqual(data["data"][0]["status"], "sent")

    async def test_04_web_controller_serves_spa_shell(self):
        """Vérifie que MailWebController.index sert la coquille SPA MelodiJS."""
        req = MagicMock(spec=Request)
        req.module = self.module
        req.app = self.app
        req.get_session = MagicMock(return_value={"username": "admin", "is_sudo": True})
        req.data_context = {}
        req.type_request = "web"

        base_mock = MagicMock()
        base_mock.inject_user_context = AsyncMock(return_value={})
        base_mock.t = MagicMock(side_effect=lambda key, default=None, **kwargs: default or key)
        self.app.module_manager.modules = {"base": base_mock, "melodi_mail": self.module}

        res = Response()
        res.set_module(self.module)
        res.global_template_context = {
            "user_is_authenticated": True,
            "current_user": {"username": "admin", "is_sudo": True},
        }

        html = await MailWebController.index(req, res)
        self.assertIn('id="melodi-mail-app"', html)
        self.assertIn('/static/melodi_mail/spa/mail/app.js', html)
        self.assertIn('id="tpl-mail-accounts"', html)
        self.assertIn('id="tpl-mail-config"', html)
        self.assertIn('id="tpl-mail-send"', html)
        self.assertIn('id="tpl-mail-logs"', html)
        self.assertNotIn('aws_ses_region', html)
        self.assertNotIn('postfix_host', html)

    async def test_05_mail_manager_smtp_only_and_send_exception_handling(self):
        """Vérifie que MailManagerService est strictement SMTP et intercepte SendException."""
        from modules.melodi_mail.engine.exceptions import SendException
        from modules.melodi_mail.services.mail_manager_service import MailManagerService

        svc = MailManagerService(self.module)
        svc.multi_smtp_provider.send = AsyncMock(side_effect=SendException("Aucun compte SMTP actif"))

        with patch("core.utils.get_config_db", new=AsyncMock(return_value="noreply@melodi.local")):
            cfg = await svc.get_config()
            self.assertEqual(cfg, {"default_from": "noreply@melodi.local"})

            res = await svc.send_mail(to="dest@melodi.local", subject="Test", text_body="Bonjour")
            self.assertFalse(res["success"])
            self.assertIn("Aucun compte SMTP actif", res["error"])

    async def test_06_each_smtp_account_registered_as_individual_provider(self):
        """Vérifie que melodi_mail enregistre chaque compte SMTP comme un provider distinct."""
        from modules.melodi_mail.services.mail_manager_service import MailManagerService
        from modules.melodi_mail.services.single_smtp_provider import make_smtp_provider_id

        acc1 = MagicMock(
            smtp_id="smtp_1", name="Serveur Brevo", host="smtp-relay.brevo.com", port=587,
            encryption="tls", from_email="a@example.com", from_name="A", is_active=True,
            sent_this_month=5, max_per_month=1000,
        )
        acc2 = MagicMock(
            smtp_id="smtp_2", name="Serveur Mailgun", host="smtp.mailgun.org", port=587,
            encryption="tls", from_email="b@example.com", from_name="B", is_active=True,
            sent_this_month=12, max_per_month=5000,
        )

        self.app.mail_service = MagicMock()
        self.app.mail_service.register_provider = MagicMock()

        from modules.melodi_mail.services.email_service_registry import EmailServiceRegistry
        EmailServiceRegistry._instance = None

        svc = MailManagerService(self.module)
        svc.smtp_repo = AsyncMock()
        svc.smtp_repo.get_all_accounts.return_value = [acc1, acc2]

        registered = await svc.sync_all_smtp_providers()
        self.assertEqual(registered, [make_smtp_provider_id("smtp_1"), make_smtp_provider_id("smtp_2")])
        self.assertEqual(self.app.mail_service.register_provider.call_count, 2)
        registry = EmailServiceRegistry.get_instance(self.app)
        self.assertIsNotNone(registry.get_service("melodi_mail_smtp_1"))
        self.assertIsNotNone(registry.get_service("melodi_mail_smtp_2"))
        self.assertEqual(registry.get_service("melodi_mail_smtp_1").extra["smtp_id"], "smtp_1")

    async def test_07_single_smtp_provider_quota_exceeded_raises_provider_fault(self):
        """Vérifie qu'un compte SMTP ayant atteint son quota lève QuotaExceededException (faute provider)."""
        from modules.melodi_mail.engine.exceptions import QuotaExceededException
        from modules.melodi_mail.engine.message import MailMessage
        from modules.melodi_mail.services.single_smtp_provider import SingleSmtpAccountProvider

        acc_full = MagicMock(
            smtp_id="smtp_full", name="Quota Plein", host="smtp.example.com", port=587,
            encryption="tls", from_email="a@example.com", from_name="A", is_active=True,
            sent_this_month=100, max_per_month=100,
        )
        smtp_repo = AsyncMock()
        smtp_repo.get_account_with_reset.return_value = acc_full
        log_repo = AsyncMock()

        provider = SingleSmtpAccountProvider(
            app=self.app, smtp_id="smtp_full", module=self.module, smtp_repo=smtp_repo, log_repo=log_repo
        )
        msg = MailMessage(subject="Test", sender="a@example.com", to=["dest@melodi.local"], text_body="Hi")

        with self.assertRaises(QuotaExceededException) as ctx:
            await provider.send(msg)
        self.assertTrue(ctx.exception.is_provider_fault)
        log_repo.create_log.assert_awaited_once()

    async def test_08_single_smtp_provider_550_user_unknown_not_provider_fault(self):
        """Vérifie qu'un rejet SMTP 550 5.1.1 est classé en non-faute provider."""
        import smtplib
        from modules.melodi_mail.engine.enums import MailFailureReason
        from modules.melodi_mail.engine.exceptions import InvalidRecipientException
        from modules.melodi_mail.engine.message import MailMessage
        from modules.melodi_mail.services.single_smtp_provider import SingleSmtpAccountProvider

        acc_ok = MagicMock(
            smtp_id="smtp_ok", name="SMTP OK", host="smtp.example.com", port=587,
            username="u", password="p", encryption="none", from_email="a@example.com",
            from_name="A", is_active=True, sent_this_month=0, max_per_month=100,
        )
        smtp_repo = AsyncMock()
        smtp_repo.get_account_with_reset.return_value = acc_ok
        log_repo = AsyncMock()

        provider = SingleSmtpAccountProvider(
            app=self.app, smtp_id="smtp_ok", module=self.module, smtp_repo=smtp_repo, log_repo=log_repo
        )
        msg = MailMessage(subject="Test", sender="a@example.com", to=["ghost@example.com"], text_body="Hi")

        fake_smtp = MagicMock()
        fake_smtp.send_message.side_effect = smtplib.SMTPRecipientsRefused(
            {"ghost@example.com": (550, b"5.1.1 User unknown")}
        )

        with patch("smtplib.SMTP", return_value=fake_smtp):
            with self.assertRaises(InvalidRecipientException) as ctx:
                await provider.send(msg)

        self.assertFalse(ctx.exception.is_provider_fault)
        self.assertEqual(ctx.exception.failure_reason, MailFailureReason.RECIPIENT_MAILBOX_NONEXISTENT)

    async def test_09_melodi_mail_strategy_and_direct_provider_test_api(self):
        """Vérifie /api/melodi_mail/strategy et /api/melodi_mail/strategy/test (ciblé & global)."""
        from modules.melodi_mail.engine.exceptions import QuotaExceededException
        from modules.melodi_mail.engine.provider import MailProvider
        from modules.melodi_mail.engine.service import MailService
        from modules.melodi_mail.services.email_service_registry import EmailServiceRegistry

        class _Prov(MailProvider):
            def __init__(self, fail_exc=None):
                self.fail_exc = fail_exc
                self.calls = 0

            async def connect(self): pass
            async def disconnect(self): pass
            async def verify_connection(self): return self.fail_exc is None
            async def send_many(self, msgs): pass

            async def send(self, message):
                self.calls += 1
                if self.fail_exc:
                    raise self.fail_exc

        EmailServiceRegistry._instance = None
        p_a = _Prov(fail_exc=QuotaExceededException("Quota atteint"))
        p_b = _Prov()

        self.app.config = {}
        self.app.mail_service = MailService(app=self.app)
        self.app.activity_tracker = None
        self.app.bump_config_version = AsyncMock()

        registry = EmailServiceRegistry.get_instance(self.app)
        registry.register_service({"id": "melodi_mail_smtp_a", "name": "SMTP A", "provider": p_a})
        registry.register_service({"id": "melodi_mail_smtp_b", "name": "SMTP B", "provider": p_b})

        stored: dict[str, str] = {}

        async def _fake_get(key, prefix="", default=None, app=None):
            return stored.get(f"{prefix}:{key}", default)

        async def _fake_save(key, value, prefix="", app=None):
            stored[f"{prefix}:{key}"] = value

        self.svc.get_config = AsyncMock(return_value={"default_from": "noreply@melodi.local"})

        def make_req(payload=None):
            req = MagicMock(spec=Request)
            req.app = self.app
            req.module = self.module
            req.json = payload or {}
            req.get_session = MagicMock(return_value={"username": "admin", "is_sudo": True})
            req.data_context = {}
            return req

        with patch("core.utils.get_config_db", new=_fake_get), patch("core.utils.save_config_db", new=_fake_save):
            # 1. Enregistrer stratégie [A, B]
            data, status = await MailAPIController.save_strategy(
                make_req({"ordered_provider_ids": ["melodi_mail_smtp_a", "melodi_mail_smtp_b"], "mode": "failover_demote"}),
                self._create_response(),
            )
            self.assertEqual(status, 200)
            self.assertTrue(data["success"])

            # 2. Test direct sur B uniquement -> A non appelé, ordre inchangé
            data, status = await MailAPIController.test_strategy(
                make_req({"to": "dest@melodi.local", "provider": "melodi_mail_smtp_b"}),
                self._create_response(),
            )
            self.assertEqual(status, 200)
            self.assertTrue(data["success"])
            self.assertEqual(data["data"]["report"]["used_provider"], "melodi_mail_smtp_b")
            self.assertEqual(p_a.calls, 0)
            self.assertEqual(data["data"]["strategy"]["ordered_provider_ids"], ["melodi_mail_smtp_a", "melodi_mail_smtp_b"])

            # 3. Test stratégie complète -> A échoue et passe en fin de liste, B envoie
            data, status = await MailAPIController.test_strategy(
                make_req({"to": "dest@melodi.local"}),
                self._create_response(),
            )
            self.assertEqual(status, 200)
            self.assertTrue(data["success"])
            self.assertEqual(data["data"]["report"]["used_provider"], "melodi_mail_smtp_b")
            self.assertEqual(data["data"]["report"]["demoted_providers"], ["melodi_mail_smtp_a"])
            self.assertEqual(data["data"]["strategy"]["ordered_provider_ids"], ["melodi_mail_smtp_b", "melodi_mail_smtp_a"])

    async def test_10_melodi_mail_deliverability_suppression_blocks_resend(self):
        """Vérifie la liste de suppression anti-rebond portée par melodi_mail."""
        from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
        from modules.melodi_mail.engine.enums import MailFailureReason
        from modules.melodi_mail.engine.exceptions import InvalidRecipientException
        from modules.melodi_mail.engine.message import MailMessage
        from modules.melodi_mail.engine.provider import MailProvider
        from modules.melodi_mail.engine.service import MailService
        from core.utils.hook_manager import HookManager
        from modules.melodi_mail.models.smtp_model import MailSuppressionModel
        from modules.melodi_mail.services.email_deliverability_service import MailDeliverabilityService

        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with engine.begin() as conn:
            await conn.run_sync(MailSuppressionModel.__table__.create)

        session_factory = async_sessionmaker(engine, expire_on_commit=False)

        class _FakeDB:
            def __init__(self):
                self.engine = engine

            def get_session(self):
                return session_factory()

        class _OkProv(MailProvider):
            def __init__(self): self.calls = 0
            async def connect(self): pass
            async def disconnect(self): pass
            async def verify_connection(self): return True
            async def send_many(self, msgs): pass
            async def send(self, msg): self.calls += 1

        self.app.db = _FakeDB()
        self.app.hook_manager = HookManager(app=self.app)
        self.module.db = self.app.db

        deliv = MailDeliverabilityService(self.module)
        MailDeliverabilityService._schema_verified_engines.add(id(engine))
        await deliv.record_invalid_recipient(["bounce@example.com"], reason=MailFailureReason.RECIPIENT_MAILBOX_NONEXISTENT.value)

        self.app.hook_manager.filter.register("core", "mail.before_send", deliv.filter_before_send)
        prov = _OkProv()
        svc = MailService(app=self.app)
        svc.register_provider("p1", prov)
        svc.configure_strategy(["p1"])

        with self.assertRaises(InvalidRecipientException) as ctx:
            await svc.send(MailMessage(subject="Hi", sender="a@b.com", to=["bounce@example.com"], text_body="Hi"))
        self.assertEqual(ctx.exception.failure_reason, MailFailureReason.RECIPIENT_SUPPRESSED)
        self.assertEqual(prov.calls, 0)

        await deliv.clear_suppression("bounce@example.com")
        await svc.send(MailMessage(subject="Hi", sender="a@b.com", to=["bounce@example.com"], text_body="Hi"))
        self.assertEqual(prov.calls, 1)
        await engine.dispose()

    async def test_11_outbox_taskmanager_enqueue_send_and_success_callback(self):
        """Vérifie l'Outbox + TaskManager + appel du callback d'action (webhook interne) en cas de succès."""
        from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
        from core.utils.hook_manager import HookManager
        from modules.melodi_mail.engine.provider import MailProvider
        from modules.melodi_mail.engine.service import MailService
        from modules.melodi_mail.models.smtp_model import MailLogModel
        from modules.melodi_mail.repositories.smtp_repository import MailLogRepository
        from modules.melodi_mail.services.mail_manager_service import MailManagerService

        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with engine.begin() as conn:
            await conn.run_sync(MailLogModel.__table__.create)
        session_factory = async_sessionmaker(engine, expire_on_commit=False)

        class _FakeDB:
            def __init__(self): self.engine = engine
            def get_session(self, read_only: bool = False): return session_factory()

        class _OkProv(MailProvider):
            async def connect(self): pass
            async def disconnect(self): pass
            async def verify_connection(self): return True
            async def send_many(self, msgs): pass
            async def send(self, msg): pass

        self.app.db = _FakeDB()
        self.app.config = {}
        self.app.hook_manager = HookManager(app=self.app)
        self.app.error_tracker = None
        self.app.task_manager = MagicMock()
        self.app.task_manager.dispatch = AsyncMock(return_value="task_abc123")
        self.app.mail_service = MailService(app=self.app)
        self.app.mail_service.register_provider("melodi_mail_smtp_1", _OkProv())
        self.app.mail_service.configure_strategy(["melodi_mail_smtp_1"])
        self.module.db = self.app.db

        callback_events: list[dict] = []

        async def _on_invoice_mail(payload: dict):
            callback_events.append(payload)

        self.app.hook_manager.action.register("melodi_invoicing", "on_invoice_mail", _on_invoice_mail)

        svc = MailManagerService(self.module)
        svc.log_repo = MailLogRepository(self.module)
        MailLogRepository._schema_verified_engines.add(id(engine))

        with patch("core.utils.get_config_db", new=AsyncMock(return_value="noreply@melodi.local")):
            enq = await svc.enqueue_mail(
                to="client@example.com",
                subject="Facture #42",
                text_body="Votre facture",
                callback={
                    "module": "melodi_invoicing",
                    "action": "on_invoice_mail",
                    "context": {"invoice_id": "INV-42"},
                },
            )

        self.assertTrue(enq["success"])
        self.assertTrue(enq["queued"])
        self.assertEqual(enq["task_id"], "task_abc123")
        self.app.task_manager.dispatch.assert_awaited_once_with(
            "melodi_mail.send_queued_email", log_id=enq["log_id"]
        )

        # Exécuter le worker
        proc = await svc.process_queued_email(enq["log_id"])
        self.assertTrue(proc["success"])
        self.assertEqual(proc["status"], "sent")
        self.assertEqual(len(callback_events), 1)
        self.assertEqual(callback_events[0]["status"], "sent")
        self.assertEqual(callback_events[0]["used_provider"], "melodi_mail_smtp_1")
        self.assertEqual(callback_events[0]["context"], {"invoice_id": "INV-42"})

        entry = await svc.log_repo.get_log_by_id(enq["log_id"])
        self.assertEqual(entry.status, "sent")
        self.assertEqual(entry.callback_status, "delivered")
        await engine.dispose()

    async def test_12_outbox_permanent_recipient_error_no_retry_and_failure_callback(self):
        """Vérifie qu'un destinataire inexistant (550 5.1.1) ne déclenche AUCUN retry et appelle le callback d'échec."""
        import smtplib
        from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
        from core.utils.hook_manager import HookManager
        from modules.melodi_mail.engine.provider import MailProvider
        from modules.melodi_mail.engine.service import MailService
        from modules.melodi_mail.models.smtp_model import MailLogModel
        from modules.melodi_mail.repositories.smtp_repository import MailLogRepository
        from modules.melodi_mail.services.mail_manager_service import MailManagerService

        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with engine.begin() as conn:
            await conn.run_sync(MailLogModel.__table__.create)
        session_factory = async_sessionmaker(engine, expire_on_commit=False)

        class _FakeDB:
            def __init__(self): self.engine = engine
            def get_session(self, read_only: bool = False): return session_factory()

        class _RejectProv(MailProvider):
            async def connect(self): pass
            async def disconnect(self): pass
            async def verify_connection(self): return True
            async def send_many(self, msgs): pass
            async def send(self, msg):
                raise smtplib.SMTPRecipientsRefused({"ghost@example.com": (550, b"5.1.1 User unknown")})

        self.app.db = _FakeDB()
        self.app.config = {}
        self.app.hook_manager = HookManager(app=self.app)
        self.app.error_tracker = None
        self.app.task_manager = MagicMock()
        self.app.task_manager.dispatch = AsyncMock(return_value="task_bad1")
        self.app.mail_service = MailService(app=self.app)
        self.app.mail_service.register_provider("p1", _RejectProv())
        self.app.mail_service.configure_strategy(["p1"])
        self.module.db = self.app.db

        cb_payloads: list[dict] = []

        async def _cb(payload):
            cb_payloads.append(payload)

        self.app.hook_manager.action.register("melodi_invoicing", "on_mail_err", _cb)

        svc = MailManagerService(self.module)
        svc.log_repo = MailLogRepository(self.module)
        MailLogRepository._schema_verified_engines.add(id(engine))

        with patch("core.utils.get_config_db", new=AsyncMock(return_value="noreply@melodi.local")):
            enq = await svc.enqueue_mail(
                to="ghost@example.com",
                subject="Facture #99",
                text_body="Bonjour",
                callback={"module": "melodi_invoicing", "action": "on_mail_err", "context": {"id": 99}},
                max_retries=3,
            )

        proc = await svc.process_queued_email(enq["log_id"])
        self.assertFalse(proc["success"])
        self.assertEqual(proc["status"], "failed")
        self.assertEqual(proc["failure_reason"], "recipient_mailbox_nonexistent")
        self.assertEqual(len(cb_payloads), 1)
        self.assertEqual(cb_payloads[0]["status"], "failed")
        self.assertEqual(cb_payloads[0]["failure_reason"], "recipient_mailbox_nonexistent")
        self.assertFalse(cb_payloads[0]["is_provider_fault"])
        self.assertEqual(cb_payloads[0]["context"], {"id": 99})

        entry = await svc.log_repo.get_log_by_id(enq["log_id"])
        self.assertEqual(entry.retry_count, 0)
        self.assertEqual(entry.callback_status, "delivered")
        await engine.dispose()

    async def test_13_outbox_temporary_error_retries_then_succeeds_and_manual_retry_api(self):
        """Vérifie le retry automatique sur panne temporaire puis succès + endpoint /logs/retry."""
        import errno
        from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
        from core.utils.hook_manager import HookManager
        from modules.melodi_mail.engine.provider import MailProvider
        from modules.melodi_mail.engine.service import MailService
        from modules.melodi_mail.models.smtp_model import MailLogModel
        from modules.melodi_mail.repositories.smtp_repository import MailLogRepository
        from modules.melodi_mail.services.mail_manager_service import MailManagerService

        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with engine.begin() as conn:
            await conn.run_sync(MailLogModel.__table__.create)
        session_factory = async_sessionmaker(engine, expire_on_commit=False)

        class _FakeDB:
            def __init__(self): self.engine = engine
            def get_session(self, read_only: bool = False): return session_factory()

        class _FlakyProv(MailProvider):
            def __init__(self): self.fail = True
            async def connect(self): pass
            async def disconnect(self): pass
            async def verify_connection(self): return True
            async def send_many(self, msgs): pass
            async def send(self, msg):
                if self.fail:
                    raise OSError(errno.ENETUNREACH, "Network unreachable")

        self.app.db = _FakeDB()
        self.app.config = {}
        self.app.hook_manager = HookManager(app=self.app)
        self.app.error_tracker = None
        self.app.task_manager = MagicMock()
        self.app.task_manager.dispatch = AsyncMock(return_value="task_retry_1")
        flaky = _FlakyProv()
        self.app.mail_service = MailService(app=self.app)
        self.app.mail_service.register_provider("p1", flaky)
        self.app.mail_service.configure_strategy(["p1"])
        self.module.db = self.app.db

        cb_calls: list[dict] = []

        async def _cb(payload):
            cb_calls.append(payload)

        self.app.hook_manager.action.register("melodi_hr", "on_payslip_mail", _cb)

        svc = MailManagerService(self.module)
        svc.log_repo = MailLogRepository(self.module)
        svc.retry_backoff_seconds = (0, 0, 0)
        MailLogRepository._schema_verified_engines.add(id(engine))

        with patch("core.utils.get_config_db", new=AsyncMock(return_value="noreply@melodi.local")):
            enq = await svc.enqueue_mail(
                to="emp@example.com",
                subject="Bulletin",
                text_body="PDF",
                callback={"module": "melodi_hr", "action": "on_payslip_mail", "context": {"emp_id": "E1"}},
                max_retries=2,
            )

        # 1ère exécution : réseau local HS -> statut retrying, callback NON encore appelé
        with patch.object(svc, "_schedule_retry", new=AsyncMock()) as mock_sched:
            r1 = await svc.process_queued_email(enq["log_id"])
            self.assertEqual(r1["status"], "retrying")
            self.assertEqual(r1["retry_count"], 1)
            self.assertEqual(len(cb_calls), 0)
            mock_sched.assert_awaited_once_with(enq["log_id"], 1)

        # 2ème exécution : réseau revenu -> statut sent, callback appelé !
        flaky.fail = False
        r2 = await svc.process_queued_email(enq["log_id"])
        self.assertTrue(r2["success"])
        self.assertEqual(r2["status"], "sent")
        self.assertEqual(len(cb_calls), 1)
        self.assertEqual(cb_calls[0]["status"], "sent")

        # Tester l'endpoint API POST /api/melodi_mail/logs/retry
        self.module.mail_manager = svc
        req = MagicMock(spec=Request)
        req.app = self.app
        req.module = self.module
        req.json = {"log_id": enq["log_id"]}
        req.query = {}
        data, status = await MailAPIController.retry_log(req, self._create_response())
        self.assertEqual(status, 200)
        self.assertTrue(data["success"])
        self.assertEqual(data["status"], "queued")

        await engine.dispose()

    async def test_14_bulk_mail_isolation_personalization_and_chunking(self):
        """Vérifie l'envoi groupé (isolation par destinataire, variables {{name}}, chunking TaskManager & suivi batch)."""
        import smtplib
        from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
        from core.utils.hook_manager import HookManager
        from modules.melodi_mail.engine.provider import MailProvider
        from modules.melodi_mail.engine.service import MailService
        from modules.melodi_mail.models.smtp_model import MailLogModel
        from modules.melodi_mail.repositories.smtp_repository import MailLogRepository
        from modules.melodi_mail.services.mail_manager_service import MailManagerService

        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with engine.begin() as conn:
            await conn.run_sync(MailLogModel.__table__.create)
        session_factory = async_sessionmaker(engine, expire_on_commit=False)

        class _FakeDB:
            def __init__(self): self.engine = engine
            def get_session(self, read_only: bool = False): return session_factory()

        sent_messages = []

        class _SelectiveProv(MailProvider):
            async def connect(self): pass
            async def disconnect(self): pass
            async def verify_connection(self): return True
            async def send_many(self, msgs): pass
            async def send(self, msg):
                if "ghost@example.com" in msg.to:
                    raise smtplib.SMTPRecipientsRefused({"ghost@example.com": (550, b"5.1.1 User unknown")})
                sent_messages.append((list(msg.to), msg.subject, msg.text_body))

        self.app.db = _FakeDB()
        self.app.config = {}
        self.app.hook_manager = HookManager(app=self.app)
        self.app.error_tracker = None
        self.app.task_manager = MagicMock()
        self.app.task_manager.dispatch = AsyncMock(return_value="task_bulk_item")
        self.app.mail_service = MailService(app=self.app)
        self.app.mail_service.register_provider("p1", _SelectiveProv())
        self.app.mail_service.configure_strategy(["p1"])
        self.module.db = self.app.db

        svc = MailManagerService(self.module)
        svc.log_repo = MailLogRepository(self.module)
        MailLogRepository._schema_verified_engines.add(id(engine))

        with patch("core.utils.get_config_db", new=AsyncMock(return_value="noreply@melodi.local")):
            # 1) Petit lot avec personnalisation + doublon + 1 adresse inexistante
            bulk = await svc.enqueue_bulk_mail(
                recipients=[
                    {"to": "alice@example.com", "variables": {"name": "Alice"}},
                    {"to": "ALICE@example.com", "variables": {"name": "Duplicate"}},
                    {"to": "ghost@example.com", "variables": {"name": "Ghost"}},
                    {"to": "bob@example.com", "variables": {"name": "Bob"}},
                ],
                subject="Bonjour {{name}}",
                text_body="Message pour {{name}} ({{email}})",
            )

        self.assertTrue(bulk["success"])
        self.assertEqual(bulk["total_recipients"], 3)
        self.assertEqual(bulk["enqueued"], 3)
        batch_id = bulk["batch_id"]

        # Exécuter chaque e-mail du lot via le worker Outbox
        for lid in bulk["log_ids"]:
            await svc.process_queued_email(lid)

        # Isolation : Alice et Bob ont reçu leur e-mail personnalisé, seul Ghost a échoué
        self.assertEqual(len(sent_messages), 2)
        self.assertEqual(sent_messages[0], (["alice@example.com"], "Bonjour Alice", "Message pour Alice (alice@example.com)"))
        self.assertEqual(sent_messages[1], (["bob@example.com"], "Bonjour Bob", "Message pour Bob (bob@example.com)"))

        summary = await svc.log_repo.get_batch_summary(batch_id)
        self.assertEqual(summary["total"], 3)
        self.assertEqual(summary["sent"], 2)
        self.assertEqual(summary["failed"], 1)
        self.assertTrue(summary["done"])
        self.assertEqual(summary["progress_pct"], 100)

        # 2) Vérifier le chunking via TaskManager quand len > chunk_size
        self.app.task_manager.dispatch.reset_mock()
        with patch("core.utils.get_config_db", new=AsyncMock(return_value="noreply@melodi.local")):
            chunked = await svc.enqueue_bulk_mail(
                recipients="u1@example.com, u2@example.com; u3@example.com\nu4@example.com\nu5@example.com",
                subject="Campagne",
                text_body="Hello",
                chunk_size=2,
            )
        self.assertTrue(chunked["success"])
        self.assertEqual(chunked["total_recipients"], 5)
        self.assertEqual(chunked["chunks"], 3)
        self.assertEqual(self.app.task_manager.dispatch.await_count, 3)

        await engine.dispose()


if __name__ == "__main__":
    unittest.main()
