"""
core/mail/provider.py
=====================
Interface abstraite (ABC) pour les providers d'envoi d'e-mails de MELODI.

Tout nouveau provider (SMTP, SES, Mailgun, SendGrid, Microsoft Graph, etc.)
doit implémenter cette interface. :class:`~melodi_mail.engine.service.MailService` ne
connaît **que** cette interface — jamais les implémentations concrètes.

Principe Open/Closed : pour ajouter un nouveau provider, il suffit de créer
une classe héritant de :class:`MailProvider` sans modifier le code existant.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from modules.melodi_mail.engine.message import MailMessage


class MailProvider(ABC):
    """
    Interface abstraite pour un provider d'envoi d'e-mails.

    Tous les providers concrets (SMTP, Postfix, SES, Mailgun…) doivent
    implémenter l'intégralité des méthodes déclarées ici.

    Les méthodes sont toutes ``async`` afin de s'intégrer nativement dans
    la boucle d'événements Quart de MELODI. Les implémentations basées sur
    des bibliothèques synchrones (ex. ``smtplib``) doivent utiliser
    ``asyncio.get_running_loop().run_in_executor`` pour ne jamais bloquer.

    Examples
    --------
    Créer un provider personnalisé :

    >>> from modules.melodi_mail.engine.provider import MailProvider
    >>> from modules.melodi_mail.engine.message import MailMessage
    >>>
    >>> class MyProvider(MailProvider):
    ...     async def connect(self) -> None: ...
    ...     async def disconnect(self) -> None: ...
    ...     async def send(self, message: MailMessage) -> None: ...
    ...     async def send_many(self, messages: list[MailMessage]) -> None: ...
    ...     async def verify_connection(self) -> bool: ...
    """

    @abstractmethod
    async def connect(self) -> None:
        """
        Établit la connexion avec le serveur de messagerie.

        Cette méthode doit être idempotente : appeler ``connect()`` sur une
        connexion déjà ouverte ne doit pas lever d'exception.

        Raises
        ------
        ConnectionException
            Si la connexion au serveur échoue (timeout, refus, TLS…).
        AuthenticationException
            Si les identifiants sont invalides ou le compte est bloqué.
        """

    @abstractmethod
    async def disconnect(self) -> None:
        """
        Ferme proprement la connexion au serveur de messagerie.

        Cette méthode doit être idempotente : appeler ``disconnect()`` sans
        connexion active ne doit pas lever d'exception.
        """

    @abstractmethod
    async def send(self, message: "MailMessage") -> None:
        """
        Envoie un e-mail unique.

        Le message est transmis tel quel au serveur de messagerie.
        L'implémentation est responsable de la construction du message MIME,
        de la gestion des pièces jointes et des reconnexions si nécessaire.

        Parameters
        ----------
        message : MailMessage
            Message à envoyer. Doit avoir au moins un destinataire (``to``).

        Raises
        ------
        ConnectionException
            Si la connexion est perdue et la reconnexion échoue.
        InvalidRecipientException
            Si aucun destinataire valide n'est fourni.
        SendException
            Si le serveur refuse d'envoyer le message.
        AttachmentException
            Si une pièce jointe ne peut pas être lue ou construite.
        """

    @abstractmethod
    async def send_many(self, messages: list["MailMessage"]) -> None:
        """
        Envoie plusieurs e-mails en séquence via la même connexion.

        L'implémentation doit réutiliser la connexion ouverte pour tous les
        messages afin d'éviter l'overhead de reconnexion répété.

        Parameters
        ----------
        messages : list[MailMessage]
            Liste de messages à envoyer. Les messages invalides sont ignorés
            avec journalisation, sauf si une exception critique survient.

        Raises
        ------
        ConnectionException
            Si la connexion est perdue et ne peut pas être rétablie.
        SendException
            Si une erreur fatale empêche la poursuite de l'envoi en masse.
        """

    @abstractmethod
    async def verify_connection(self) -> bool:
        """
        Vérifie que la connexion au serveur de messagerie est fonctionnelle.

        Cette méthode doit effectuer un test léger (ex. SMTP NOOP, ping API)
        sans envoyer d'e-mail réel.

        Returns
        -------
        bool
            ``True`` si la connexion est opérationnelle, ``False`` sinon.
        """
