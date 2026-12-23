"""
core/mail/__init__.py
=====================
Point d'entrée public du package ``core.mail``.

``core.mail`` expose exclusivement les contrats, modèles de données, exceptions,
classifieur d'erreurs et la façade d'orchestration :class:`MailService`.
Les implémentations concrètes de transport (SMTP, SES, Brevo, etc.) vivent
dans le module dédié ``melodi_mail`` ou des modules fournisseurs tiers.
"""

from modules.melodi_mail.engine.enums import MailFailureReason, MailPriority, MailStrategyMode
from modules.melodi_mail.engine.exceptions import (
    AllProvidersFailedException,
    AttachmentException,
    AuthenticationException,
    ConnectionException,
    InvalidRecipientException,
    LocalNetworkException,
    MailException,
    QuotaExceededException,
    SendException,
)
from modules.melodi_mail.engine.classifier import (
    MailFailureClassification,
    MailFailureClassifier,
    MailSendAttempt,
    MailSendResult,
)
from modules.melodi_mail.engine.attachment import Attachment
from modules.melodi_mail.engine.message import MailMessage
from modules.melodi_mail.engine.provider import MailProvider
from modules.melodi_mail.engine.service import MailService

__all__ = [
    # Enums
    "MailPriority",
    "MailFailureReason",
    "MailStrategyMode",
    # Exceptions
    "MailException",
    "ConnectionException",
    "LocalNetworkException",
    "AuthenticationException",
    "InvalidRecipientException",
    "SendException",
    "QuotaExceededException",
    "AllProvidersFailedException",
    "AttachmentException",
    # Classification & reports
    "MailFailureClassification",
    "MailFailureClassifier",
    "MailSendAttempt",
    "MailSendResult",
    # Data models
    "Attachment",
    "MailMessage",
    # Interface
    "MailProvider",
    # Service facade
    "MailService",
]
