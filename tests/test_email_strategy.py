import errno
import os
import smtplib
import sys
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..")))

from modules.melodi_mail.engine.classifier import MailFailureClassifier
from modules.melodi_mail.engine.enums import MailFailureReason, MailStrategyMode
from modules.melodi_mail.engine.exceptions import (
    AllProvidersFailedException,
    AuthenticationException,
    ConnectionException,
    InvalidRecipientException,
    LocalNetworkException,
    QuotaExceededException,
)
from modules.melodi_mail.engine.message import MailMessage
from modules.melodi_mail.engine.provider import MailProvider
from modules.melodi_mail.engine.service import MailService
from core.utils.hook_manager import HookManager


class ScriptedProvider(MailProvider):
    """Provider programmable pour tester chaque scénario de stratégie."""

    def __init__(self, name: str, exc: Exception | None = None):
        self.name = name
        self.exc = exc
        self.calls: list[MailMessage] = []

    async def connect(self) -> None:
        pass

    async def disconnect(self) -> None:
        pass

    async def send(self, message: MailMessage) -> None:
        self.calls.append(message)
        if self.exc is not None:
            raise self.exc

    async def send_many(self, messages: list[MailMessage]) -> None:
        for m in messages:
            await self.send(m)

    async def verify_connection(self) -> bool:
        return self.exc is None


class TestEmailStrategyEngine(unittest.IsolatedAsyncioTestCase):

    def setUp(self):
        self.mock_app = MagicMock()
        self.mock_app.config = {"DEFAULT_EMAIL_BACKEND": "p1"}
        self.mock_app.hook_manager = HookManager(app=self.mock_app)
        self.mock_app.error_tracker = MagicMock()
        self.mock_app.error_tracker.capture_exception = AsyncMock()
        self.mock_app.cache = None

    def _msg(self, to: str = "client@example.com") -> MailMessage:
        return MailMessage(
            subject="Test Stratégie",
            sender="noreply@melodi.local",
            to=[to],
            text_body="Hello",
        )

    async def test_01_first_provider_succeeds_exits_loop_immediately(self):
        p1 = ScriptedProvider("p1")
        p2 = ScriptedProvider("p2")
        svc = MailService(app=self.mock_app)
        svc.register_provider("p1", p1)
        svc.register_provider("p2", p2)
        svc.configure_strategy(["p1", "p2"], mode=MailStrategyMode.FAILOVER_DEMOTE)

        report = await svc.send_with_report(self._msg(), raise_on_error=True)
        self.assertTrue(report.success)
        self.assertEqual(report.used_provider, "p1")
        self.assertEqual(len(p1.calls), 1)
        self.assertEqual(len(p2.calls), 0)
        self.assertEqual(svc.get_strategy_state()["ordered_provider_ids"], ["p1", "p2"])

    async def test_02_provider_fault_demotes_to_end_and_failovers(self):
        p1 = ScriptedProvider("p1", exc=QuotaExceededException("Quota mensuel atteint"))
        p2 = ScriptedProvider("p2", exc=AuthenticationException("Bad password"))
        p3 = ScriptedProvider("p3")
        persisted_orders: list[list[str]] = []

        async def _on_change(new_order):
            persisted_orders.append(list(new_order))

        svc = MailService(app=self.mock_app)
        svc.register_provider("p1", p1)
        svc.register_provider("p2", p2)
        svc.register_provider("p3", p3)
        svc.configure_strategy(["p1", "p2", "p3"], mode=MailStrategyMode.FAILOVER_DEMOTE)
        svc.set_order_change_callback(_on_change)

        report = await svc.send_with_report(self._msg(), raise_on_error=True)
        self.assertTrue(report.success)
        self.assertEqual(report.used_provider, "p3")
        self.assertEqual(report.demoted_providers, ["p1", "p2"])
        self.assertEqual(len(report.attempts), 3)
        self.assertEqual(svc.get_strategy_state()["ordered_provider_ids"], ["p3", "p1", "p2"])
        self.assertEqual(persisted_orders, [["p2", "p3", "p1"], ["p3", "p1", "p2"]])
        # Erreurs techniques remontées dans error_tracker
        self.assertEqual(self.mock_app.error_tracker.capture_exception.await_count, 2)

    async def test_03_invalid_recipient_syntax_stops_before_any_provider(self):
        p1 = ScriptedProvider("p1")
        p2 = ScriptedProvider("p2")
        svc = MailService(app=self.mock_app)
        svc.register_provider("p1", p1)
        svc.register_provider("p2", p2)
        svc.configure_strategy(["p1", "p2"], mode=MailStrategyMode.FAILOVER_DEMOTE)

        with self.assertRaises(InvalidRecipientException) as ctx:
            await svc.send(self._msg(to="pas-un-email"))

        self.assertEqual(ctx.exception.failure_reason, MailFailureReason.RECIPIENT_SYNTAX_INVALID)
        self.assertFalse(ctx.exception.is_provider_fault)
        self.assertEqual(len(p1.calls), 0)
        self.assertEqual(len(p2.calls), 0)
        self.assertEqual(svc.get_strategy_state()["ordered_provider_ids"], ["p1", "p2"])

    async def test_04_smtp_550_user_unknown_stops_without_demoting_and_emits_event(self):
        refused = smtplib.SMTPRecipientsRefused({"ghost@example.com": (550, b"5.1.1 User unknown")})
        p1 = ScriptedProvider("p1", exc=refused)
        p2 = ScriptedProvider("p2")

        received_events: list[dict] = []

        async def _listener(payload):
            received_events.append(payload)

        self.mock_app.hook_manager.event_listener.add("core", "mail.recipient_invalid", _listener)

        svc = MailService(app=self.mock_app)
        svc.register_provider("p1", p1)
        svc.register_provider("p2", p2)
        svc.configure_strategy(["p1", "p2"], mode=MailStrategyMode.FAILOVER_DEMOTE)

        with self.assertRaises(InvalidRecipientException) as ctx:
            await svc.send(self._msg(to="ghost@example.com"))

        # Attendre la tâche background créée par EventListener.notify
        if self.mock_app.hook_manager.event_listener.background_tasks:
            import asyncio
            await asyncio.gather(*list(self.mock_app.hook_manager.event_listener.background_tasks))

        self.assertEqual(ctx.exception.failure_reason, MailFailureReason.RECIPIENT_MAILBOX_NONEXISTENT)
        self.assertFalse(ctx.exception.is_provider_fault)
        self.assertEqual(len(p1.calls), 1)
        self.assertEqual(len(p2.calls), 0)  # Ne tente PAS p2 !
        self.assertEqual(svc.get_strategy_state()["ordered_provider_ids"], ["p1", "p2"])  # Ordre INCHANGÉ
        self.assertEqual(len(received_events), 1)
        self.assertEqual(received_events[0]["recipients"], ["ghost@example.com"])
        self.assertEqual(received_events[0]["reason"], "recipient_mailbox_nonexistent")
        # Ne remonte pas d'erreur technique dans error_tracker pour un destinataire inexistant
        self.mock_app.error_tracker.capture_exception.assert_not_awaited()

    async def test_05_smtp_550_relay_denied_is_provider_fault_and_demotes(self):
        refused = smtplib.SMTPRecipientsRefused({"client@example.com": (550, b"5.7.1 Relay access denied")})
        p1 = ScriptedProvider("p1", exc=refused)
        p2 = ScriptedProvider("p2")

        svc = MailService(app=self.mock_app)
        svc.register_provider("p1", p1)
        svc.register_provider("p2", p2)
        svc.configure_strategy(["p1", "p2"], mode=MailStrategyMode.FAILOVER_DEMOTE)

        report = await svc.send_with_report(self._msg(), raise_on_error=True)
        self.assertTrue(report.success)
        self.assertEqual(report.used_provider, "p2")
        self.assertEqual(report.demoted_providers, ["p1"])
        self.assertEqual(svc.get_strategy_state()["ordered_provider_ids"], ["p2", "p1"])

    async def test_06_local_network_error_stops_immediately_without_demoting(self):
        net_err = OSError(errno.ENETUNREACH, "Network is unreachable")
        p1 = ScriptedProvider("p1", exc=ConnectionException("Connexion impossible", original=net_err))
        p2 = ScriptedProvider("p2")

        svc = MailService(app=self.mock_app)
        svc.register_provider("p1", p1)
        svc.register_provider("p2", p2)
        svc.configure_strategy(["p1", "p2"], mode=MailStrategyMode.FAILOVER_DEMOTE)

        with self.assertRaises(LocalNetworkException) as ctx:
            await svc.send(self._msg())

        self.assertEqual(ctx.exception.failure_reason, MailFailureReason.LOCAL_NETWORK_UNAVAILABLE)
        self.assertFalse(ctx.exception.is_provider_fault)
        self.assertEqual(len(p1.calls), 1)
        self.assertEqual(len(p2.calls), 0)
        self.assertEqual(svc.get_strategy_state()["ordered_provider_ids"], ["p1", "p2"])

    async def test_07_dns_mx_nonexistent_stops_without_demoting(self):
        p1 = ScriptedProvider("p1")
        svc = MailService(app=self.mock_app)
        svc.register_provider("p1", p1)
        svc.configure_strategy(["p1"], mode=MailStrategyMode.FAILOVER_DEMOTE, check_dns_mx=True)

        with patch.object(
            MailFailureClassifier,
            "check_domain_mx",
            new=AsyncMock(return_value=(False, MailFailureReason.RECIPIENT_DOMAIN_NONEXISTENT, "NXDOMAIN")),
        ):
            with self.assertRaises(InvalidRecipientException) as ctx:
                await svc.send(self._msg(to="user@domaine-inexistant.tld"))

        self.assertEqual(ctx.exception.failure_reason, MailFailureReason.RECIPIENT_DOMAIN_NONEXISTENT)
        self.assertEqual(len(p1.calls), 0)

    async def test_08_all_providers_fail_raises_all_providers_failed_without_loop(self):
        p1 = ScriptedProvider("p1", exc=ConnectionRefusedError("p1 down"))
        p2 = ScriptedProvider("p2", exc=TimeoutError("p2 timeout"))
        svc = MailService(app=self.mock_app)
        svc.register_provider("p1", p1)
        svc.register_provider("p2", p2)
        svc.configure_strategy(["p1", "p2"], mode=MailStrategyMode.FAILOVER_DEMOTE)

        with self.assertRaises(AllProvidersFailedException) as ctx:
            await svc.send(self._msg())

        self.assertEqual(len(ctx.exception.attempts), 2)
        self.assertEqual(len(p1.calls), 1)
        self.assertEqual(len(p2.calls), 1)

    async def test_09_static_and_round_robin_modes(self):
        # Failover static : ne réordonne pas
        p1 = ScriptedProvider("p1", exc=ConnectionRefusedError("down"))
        p2 = ScriptedProvider("p2")
        svc = MailService(app=self.mock_app)
        svc.register_provider("p1", p1)
        svc.register_provider("p2", p2)
        svc.configure_strategy(["p1", "p2"], mode=MailStrategyMode.FAILOVER_STATIC)

        await svc.send(self._msg())
        self.assertEqual(svc.get_strategy_state()["ordered_provider_ids"], ["p1", "p2"])

        # Round-robin : tourne après chaque envoi réussi
        p1.exc = None
        svc.configure_strategy(["p1", "p2"], mode=MailStrategyMode.ROUND_ROBIN)
        r1 = await svc.send_with_report(self._msg(), raise_on_error=True)
        r2 = await svc.send_with_report(self._msg(), raise_on_error=True)
        self.assertEqual(r1.used_provider, "p1")
        self.assertEqual(r2.used_provider, "p2")

    async def test_10_reload_providers_keeps_registered_providers(self):
        p1 = ScriptedProvider("p1")
        svc = MailService(app=self.mock_app)
        svc.register_provider("melodi_mail_smtp_1", p1)
        svc.configure_strategy(["melodi_mail_smtp_1"])
        svc.reload_providers()
        self.assertIs(svc.get_provider("melodi_mail_smtp_1"), p1)
        self.assertIs(svc.provider, p1)


if __name__ == "__main__":
    unittest.main()
