"""
core/mail/message.py
====================
Représentation d'un e-mail dans le système MELODI.

:class:`MailMessage` est un objet de données pur : il stocke tous les champs
nécessaires à la construction d'un e-mail mais **n'envoie jamais rien**.
L'envoi est la responsabilité exclusive de :class:`~melodi_mail.engine.service.MailService`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import TYPE_CHECKING

from modules.melodi_mail.engine.enums import MailPriority
from modules.melodi_mail.engine.exceptions import InvalidRecipientException

if TYPE_CHECKING:
    from modules.melodi_mail.engine.attachment import Attachment


@dataclass
class MailMessage:
    """
    Représente un e-mail prêt à être envoyé.

    Ce modèle est agnostique du provider : il peut être transmis à n'importe
    quelle implémentation de :class:`~melodi_mail.engine.provider.MailProvider`.

    Attributes
    ----------
    subject : str
        Objet de l'e-mail.
    sender : str
        Adresse e-mail de l'expéditeur (champ ``From``).
    to : list[str]
        Liste des adresses e-mail des destinataires principaux.
    cc : list[str]
        Liste des adresses en copie (Carbon Copy).
    bcc : list[str]
        Liste des adresses en copie cachée (Blind Carbon Copy).
    reply_to : str | None
        Adresse de réponse. Si ``None``, le destinataire répondra à ``sender``.
    text_body : str | None
        Corps du message en texte brut (fallback si HTML non supporté).
    html_body : str | None
        Corps du message en HTML.
    headers : dict[str, str]
        En-têtes personnalisés additionnels (ex. ``X-Campaign-ID``).
    attachments : list[Attachment]
        Liste des pièces jointes.
    priority : MailPriority
        Priorité de l'e-mail. Par défaut :attr:`MailPriority.NORMAL`.
    created_at : datetime
        Horodatage de création du message (UTC).

    Examples
    --------
    >>> from modules.melodi_mail.engine.message import MailMessage
    >>> from modules.melodi_mail.engine.attachment import Attachment
    >>> msg = MailMessage(
    ...     subject="Facture #2026-001",
    ...     sender="noreply@melodi.local",
    ...     to=["client@example.com"],
    ... )
    >>> msg.add_cc("compta@melodi.local")
    >>> msg.add_attachment(Attachment.from_file("/tmp/facture.pdf"))
    """

    subject: str
    sender: str
    to: list[str] = field(default_factory=list)
    cc: list[str] = field(default_factory=list)
    bcc: list[str] = field(default_factory=list)
    reply_to: str | None = None
    text_body: str | None = None
    html_body: str | None = None
    headers: dict[str, str] = field(default_factory=dict)
    attachments: list["Attachment"] = field(default_factory=list)
    priority: MailPriority = MailPriority.NORMAL
    created_at: datetime = field(
        default_factory=lambda: datetime.now(timezone.utc)
    )

    # ------------------------------------------------------------------ #
    #  Gestion des destinataires                                          #
    # ------------------------------------------------------------------ #

    def add_recipient(self, address: str) -> None:
        """
        Ajoute un destinataire principal (``To``).

        Parameters
        ----------
        address : str
            Adresse e-mail à ajouter.

        Raises
        ------
        InvalidRecipientException
            Si l'adresse est vide ou déjà présente.
        """
        address = _require_non_empty_address(address, "To")
        if address not in self.to:
            self.to.append(address)

    def add_cc(self, address: str) -> None:
        """
        Ajoute un destinataire en copie (``CC``).

        Parameters
        ----------
        address : str
            Adresse e-mail à ajouter.

        Raises
        ------
        InvalidRecipientException
            Si l'adresse est vide ou déjà présente.
        """
        address = _require_non_empty_address(address, "CC")
        if address not in self.cc:
            self.cc.append(address)

    def add_bcc(self, address: str) -> None:
        """
        Ajoute un destinataire en copie cachée (``BCC``).

        Parameters
        ----------
        address : str
            Adresse e-mail à ajouter.

        Raises
        ------
        InvalidRecipientException
            Si l'adresse est vide ou déjà présente.
        """
        address = _require_non_empty_address(address, "BCC")
        if address not in self.bcc:
            self.bcc.append(address)

    # ------------------------------------------------------------------ #
    #  Gestion des pièces jointes                                         #
    # ------------------------------------------------------------------ #

    def add_attachment(self, attachment: "Attachment") -> None:
        """
        Ajoute une pièce jointe au message.

        Parameters
        ----------
        attachment : Attachment
            Pièce jointe à ajouter.
        """
        self.attachments.append(attachment)

    def remove_attachment(self, filename: str) -> bool:
        """
        Supprime la première pièce jointe correspondant au nom de fichier.

        Parameters
        ----------
        filename : str
            Nom du fichier à supprimer.

        Returns
        -------
        bool
            ``True`` si une pièce jointe a été supprimée, ``False`` sinon.
        """
        for i, att in enumerate(self.attachments):
            if att.filename == filename:
                del self.attachments[i]
                return True
        return False

    # ------------------------------------------------------------------ #
    #  Gestion des en-têtes personnalisés                                 #
    # ------------------------------------------------------------------ #

    def add_header(self, name: str, value: str) -> None:
        """
        Ajoute ou remplace un en-tête personnalisé.

        Parameters
        ----------
        name : str
            Nom de l'en-tête (ex. ``X-Campaign-ID``).
        value : str
            Valeur de l'en-tête.

        Raises
        ------
        ValueError
            Si le nom ou la valeur de l'en-tête est vide.
        """
        if not name or not name.strip():
            raise ValueError("Le nom d'en-tête ne peut pas être vide.")
        if not value or not value.strip():
            raise ValueError(f"La valeur de l'en-tête '{name}' ne peut pas être vide.")
        self.headers[name.strip()] = value.strip()

    # ------------------------------------------------------------------ #
    #  Propriétés calculées                                               #
    # ------------------------------------------------------------------ #

    @property
    def all_recipients(self) -> list[str]:
        """
        Retourne la liste complète et dédupliquée de tous les destinataires
        (``To``, ``CC`` et ``BCC``).

        Returns
        -------
        list[str]
            Liste des adresses e-mail uniques.
        """
        seen: set[str] = set()
        result: list[str] = []
        for addr in self.to + self.cc + self.bcc:
            if addr not in seen:
                seen.add(addr)
                result.append(addr)
        return result

    @property
    def has_attachments(self) -> bool:
        """``True`` si le message possède au moins une pièce jointe."""
        return bool(self.attachments)

    @property
    def has_html(self) -> bool:
        """``True`` si le message possède un corps HTML."""
        return bool(self.html_body)

    @property
    def has_text(self) -> bool:
        """``True`` si le message possède un corps texte."""
        return bool(self.text_body)

    def __repr__(self) -> str:  # noqa: D105
        return (
            f"MailMessage("
            f"subject={self.subject!r}, "
            f"sender={self.sender!r}, "
            f"to={self.to!r}, "
            f"priority={self.priority.value!r}, "
            f"attachments={len(self.attachments)})"
        )


# --------------------------------------------------------------------------- #
#  Utilitaire privé                                                            #
# --------------------------------------------------------------------------- #


def _require_non_empty_address(address: str, field_name: str) -> str:
    """
    Valide qu'une adresse n'est pas vide et la retourne nettoyée.

    Parameters
    ----------
    address : str
        Adresse à valider.
    field_name : str
        Nom du champ (utilisé dans le message d'erreur).

    Returns
    -------
    str
        Adresse nettoyée (strip).

    Raises
    ------
    InvalidRecipientException
        Si l'adresse est vide ou ne contient que des espaces.
    """
    cleaned = address.strip() if address else ""
    if not cleaned:
        raise InvalidRecipientException(
            f"L'adresse {field_name} ne peut pas être vide.",
            recipient=address,
        )
    return cleaned
