"""
core/mail/enums.py
==================
Énumérations partagées du système d'envoi d'e-mails de MELODI.
"""

from __future__ import annotations

from enum import Enum


class MailPriority(Enum):
    """
    Priorité d'un e-mail sortant.

    Cette valeur est transmise via l'en-tête ``X-Priority`` du message MIME.

    Valeurs
    -------
    LOW    : Priorité basse  (X-Priority: 5)
    NORMAL : Priorité normale (X-Priority: 3, valeur par défaut)
    HIGH   : Priorité haute  (X-Priority: 1)
    URGENT : Priorité urgente (X-Priority: 1, marqué comme important)

    Exemples
    --------
    >>> from modules.melodi_mail.engine.enums import MailPriority
    >>> MailPriority.HIGH.value
    'high'
    """

    LOW = "low"
    NORMAL = "normal"
    HIGH = "high"
    URGENT = "urgent"

    # ------------------------------------------------------------------ #
    #  Helpers                                                             #
    # ------------------------------------------------------------------ #

    def to_x_priority(self) -> str:
        """
        Retourne la valeur numérique RFC 2156 de l'en-tête ``X-Priority``.

        Returns
        -------
        str
            '5' (low), '3' (normal), '1' (high), '1' (urgent).
        """
        _map: dict[MailPriority, str] = {
            MailPriority.LOW: "5",
            MailPriority.NORMAL: "3",
            MailPriority.HIGH: "1",
            MailPriority.URGENT: "1",
        }
        return _map[self]

    def to_importance(self) -> str:
        """
        Retourne la valeur de l'en-tête ``Importance`` (low / normal / high).

        Returns
        -------
        str
            'low', 'normal' ou 'high'.
        """
        _map: dict[MailPriority, str] = {
            MailPriority.LOW: "low",
            MailPriority.NORMAL: "normal",
            MailPriority.HIGH: "high",
            MailPriority.URGENT: "high",
        }
        return _map[self]


class MailFailureReason(Enum):
    """
    Taxonomie structurée des causes d'échec d'envoi d'e-mail.

    Permet de distinguer formellement :
    - les causes **indépendantes du provider** (destinataire invalide/inexistant,
      panne réseau locale, message/pièce jointe invalide) qui doivent stopper
      immédiatement la boucle sans déclasser le provider ;
    - les causes **imputables au provider** (quota dépassé, auth refusée,
      serveur distant indisponible/timeout, expéditeur rejeté) qui déclenchent
      le déclassement en fin de liste et la bascule vers le provider suivant.
    """

    # --- Non-faute provider (stop boucle, aucun déclassement) ---
    RECIPIENT_SYNTAX_INVALID = "recipient_syntax_invalid"
    RECIPIENT_DOMAIN_NONEXISTENT = "recipient_domain_nonexistent"
    RECIPIENT_MAILBOX_NONEXISTENT = "recipient_mailbox_nonexistent"
    RECIPIENT_SUPPRESSED = "recipient_suppressed"
    ATTACHMENT_INVALID = "attachment_invalid"
    MESSAGE_INVALID = "message_invalid"
    LOCAL_NETWORK_UNAVAILABLE = "local_network_unavailable"

    # --- Faute provider (déclassement en fin de liste + bascule suivant) ---
    PROVIDER_AUTH_FAILED = "provider_auth_failed"
    PROVIDER_QUOTA_EXCEEDED = "provider_quota_exceeded"
    PROVIDER_UNAVAILABLE = "provider_unavailable"
    PROVIDER_TIMEOUT = "provider_timeout"
    PROVIDER_REJECTED_SENDER = "provider_rejected_sender"
    PROVIDER_DISABLED = "provider_disabled"
    PROVIDER_MISCONFIGURED = "provider_misconfigured"
    PROVIDER_UNKNOWN_ERROR = "provider_unknown_error"

    @property
    def is_provider_fault(self) -> bool:
        """Retourne ``True`` si l'échec est imputable au fournisseur."""
        return self not in _NON_PROVIDER_FAULT_REASONS

    @property
    def is_recipient_error(self) -> bool:
        """Retourne ``True`` si l'échec concerne une adresse destinataire invalide/inexistante."""
        return self in _RECIPIENT_ERROR_REASONS


_NON_PROVIDER_FAULT_REASONS = frozenset({
    MailFailureReason.RECIPIENT_SYNTAX_INVALID,
    MailFailureReason.RECIPIENT_DOMAIN_NONEXISTENT,
    MailFailureReason.RECIPIENT_MAILBOX_NONEXISTENT,
    MailFailureReason.RECIPIENT_SUPPRESSED,
    MailFailureReason.ATTACHMENT_INVALID,
    MailFailureReason.MESSAGE_INVALID,
    MailFailureReason.LOCAL_NETWORK_UNAVAILABLE,
})

_RECIPIENT_ERROR_REASONS = frozenset({
    MailFailureReason.RECIPIENT_SYNTAX_INVALID,
    MailFailureReason.RECIPIENT_DOMAIN_NONEXISTENT,
    MailFailureReason.RECIPIENT_MAILBOX_NONEXISTENT,
    MailFailureReason.RECIPIENT_SUPPRESSED,
})


class MailStrategyMode(Enum):
    """Mode d'orchestration de la liste ordonnée de providers d'e-mails."""

    FAILOVER_DEMOTE = "failover_demote"
    FAILOVER_STATIC = "failover_static"
    ROUND_ROBIN = "round_robin"

    @classmethod
    def from_str(cls, raw: str | None) -> "MailStrategyMode":
        clean = (raw or "").strip().lower()
        for member in cls:
            if member.value == clean:
                return member
        return cls.FAILOVER_DEMOTE
