"""
core/mail/exceptions.py
=======================
Hiérarchie d'exceptions typées du système d'envoi d'e-mails de MELODI.

Toutes les exceptions métier du package ``core.mail`` héritent de
:class:`MailException` et exposent des métadonnées structurées
(``failure_reason``, ``is_provider_fault``, ``smtp_code``, ``enhanced_code``,
``provider_id``) afin de piloter la stratégie multi-providers.
"""

from __future__ import annotations

from typing import Any

from modules.melodi_mail.engine.enums import MailFailureReason


class MailException(Exception):
    """
    Exception racine du système d'envoi d'e-mails.

    Toutes les exceptions spécifiques héritent de cette classe.
    Ne jamais lever cette classe directement — utiliser une sous-classe.
    """

    default_failure_reason: MailFailureReason = MailFailureReason.PROVIDER_UNKNOWN_ERROR

    def __init__(
        self,
        message: str,
        original: BaseException | None = None,
        *,
        failure_reason: MailFailureReason | None = None,
        is_provider_fault: bool | None = None,
        smtp_code: int | None = None,
        enhanced_code: str | None = None,
        provider_id: str | None = None,
    ) -> None:
        super().__init__(message)
        self.original = original
        self.failure_reason: MailFailureReason = failure_reason or self.default_failure_reason
        self.is_provider_fault: bool = (
            self.failure_reason.is_provider_fault
            if is_provider_fault is None
            else bool(is_provider_fault)
        )
        self.smtp_code = smtp_code
        self.enhanced_code = enhanced_code
        self.provider_id = provider_id

    def __str__(self) -> str:  # noqa: D105
        base = super().__str__()
        if self.original:
            return f"{base} (cause : {type(self.original).__name__}: {self.original})"
        return base


# --------------------------------------------------------------------------- #
#  Sous-classes spécialisées                                                   #
# --------------------------------------------------------------------------- #


class ConnectionException(MailException):
    """
    Levée lorsque la connexion au serveur de messagerie échoue ou est perdue.
    """

    default_failure_reason = MailFailureReason.PROVIDER_UNAVAILABLE


class LocalNetworkException(ConnectionException):
    """
    Levée lorsque le serveur local n'a plus de connectivité réseau/DNS globale.

    Ce n'est **pas** la faute du provider : la boucle de stratégie s'arrête
    immédiatement sans déclasser le provider.
    """

    default_failure_reason = MailFailureReason.LOCAL_NETWORK_UNAVAILABLE


class AuthenticationException(MailException):
    """
    Levée lorsque l'authentification auprès du serveur de messagerie échoue.

    .. warning::
        Ne jamais inclure le mot de passe dans le ``message``.
    """

    default_failure_reason = MailFailureReason.PROVIDER_AUTH_FAILED


class InvalidRecipientException(MailException):
    """
    Levée lorsqu'une adresse e-mail destinataire est invalide, supprimée ou inexistante.

    Par défaut ``is_provider_fault = False`` : la boucle de stratégie s'arrête
    sans déclasser le provider.
    """

    default_failure_reason = MailFailureReason.RECIPIENT_SYNTAX_INVALID

    def __init__(
        self,
        message: str,
        recipient: str | None = None,
        original: BaseException | None = None,
        *,
        recipients: list[str] | None = None,
        failure_reason: MailFailureReason | None = None,
        is_provider_fault: bool | None = None,
        smtp_code: int | None = None,
        enhanced_code: str | None = None,
        provider_id: str | None = None,
    ) -> None:
        super().__init__(
            message,
            original,
            failure_reason=failure_reason or self.default_failure_reason,
            is_provider_fault=False if is_provider_fault is None else is_provider_fault,
            smtp_code=smtp_code,
            enhanced_code=enhanced_code,
            provider_id=provider_id,
        )
        self.recipient = recipient
        self.recipients: list[str] = list(recipients) if recipients else ([recipient] if recipient else [])

    def __str__(self) -> str:  # noqa: D105
        base = super().__str__()
        if self.recipient:
            return f"{base} [destinataire : {self.recipient}]"
        return base


class SendException(MailException):
    """
    Levée lorsque l'envoi d'un e-mail échoue après connexion et authentification.
    """

    default_failure_reason = MailFailureReason.PROVIDER_UNKNOWN_ERROR


class QuotaExceededException(SendException):
    """
    Levée lorsqu'un provider atteint sa limite d'envoi (quota mensuel ou throttling).

    ``is_provider_fault = True`` : déclenche le déclassement et la bascule
    vers le provider suivant.
    """

    default_failure_reason = MailFailureReason.PROVIDER_QUOTA_EXCEEDED


class AllProvidersFailedException(SendException):
    """
    Levée lorsque tous les providers de la stratégie configurée ont échoué
    sur une même demande d'envoi.
    """

    default_failure_reason = MailFailureReason.PROVIDER_UNAVAILABLE

    def __init__(
        self,
        message: str,
        *,
        attempts: list[Any] | None = None,
        original: BaseException | None = None,
    ) -> None:
        super().__init__(
            message,
            original,
            failure_reason=MailFailureReason.PROVIDER_UNAVAILABLE,
            is_provider_fault=True,
        )
        self.attempts: list[Any] = list(attempts or [])


class AttachmentException(MailException):
    """
    Levée lorsqu'une pièce jointe est invalide ou ne peut pas être lue.

    ``is_provider_fault = False`` : ce n'est pas la faute du provider.
    """

    default_failure_reason = MailFailureReason.ATTACHMENT_INVALID

    def __init__(
        self,
        message: str,
        filename: str | None = None,
        original: BaseException | None = None,
        *,
        failure_reason: MailFailureReason | None = None,
        is_provider_fault: bool | None = None,
    ) -> None:
        super().__init__(
            message,
            original,
            failure_reason=failure_reason or self.default_failure_reason,
            is_provider_fault=False if is_provider_fault is None else is_provider_fault,
        )
        self.filename = filename

    def __str__(self) -> str:  # noqa: D105
        base = super().__str__()
        if self.filename:
            return f"{base} [fichier : {self.filename}]"
        return base
