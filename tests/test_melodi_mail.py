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
        from core.mail.exceptions import SendException
        from modules.melodi_mail.services.mail_manager_service import MailManagerService

        svc = MailManagerService(self.module)
        svc.multi_smtp_provider.send = AsyncMock(side_effect=SendException("Aucun compte SMTP actif"))

        with patch("core.utils.get_config_db", new=AsyncMock(return_value="noreply@melodi.local")):
            cfg = await svc.get_config()
            self.assertEqual(cfg, {"default_from": "noreply@melodi.local"})

            res = await svc.send_mail(to="dest@melodi.local", subject="Test", text_body="Bonjour")
            self.assertFalse(res["success"])
            self.assertIn("Aucun compte SMTP actif", res["error"])


if __name__ == "__main__":
    unittest.main()
