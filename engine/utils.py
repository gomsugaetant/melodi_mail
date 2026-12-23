"""
core/mail/utils.py
==================
Fonctions utilitaires partagées du système d'envoi d'e-mails de MELODI.

Ce module contient :
- La validation des adresses e-mail (RFC 5322 simplifiée).
- La construction du message MIME complet depuis un :class:`~melodi_mail.engine.message.MailMessage`.
- Des helpers de nettoyage/sanitisation des destinataires.

Ces fonctions sont utilisées par les providers concrets pour éviter toute
duplication de logique MIME entre SMTPProvider, PostfixProvider, etc.
"""

from __future__ import annotations

import re
import logging
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from typing import TYPE_CHECKING

from modules.melodi_mail.engine.exceptions import InvalidRecipientException

if TYPE_CHECKING:
    from modules.melodi_mail.engine.message import MailMessage

logger = logging.getLogger("melodi_mail.engine.utils")

# --------------------------------------------------------------------------- #
#  Pattern RFC 5322 simplifié (couvre 99 % des cas réels)                     #
# --------------------------------------------------------------------------- #
_EMAIL_PATTERN = re.compile(
    r"^[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}$"
)


def validate_email(address: str) -> bool:
    """
    Valide syntaxiquement une adresse e-mail (RFC 5322 simplifié).

    Cette fonction effectue uniquement une validation de format local —
    elle ne tente **pas** de vérifier l'existence du domaine via DNS.

    Parameters
    ----------
    address : str
        Adresse e-mail à valider.

    Returns
    -------
    bool
        ``True`` si l'adresse est syntaxiquement valide, ``False`` sinon.

    Examples
    --------
    >>> validate_email("user@example.com")
    True
    >>> validate_email("not-an-email")
    False
    >>> validate_email("")
    False
    """
    if not address or not isinstance(address, str):
        return False
    return bool(_EMAIL_PATTERN.match(address.strip()))


def sanitize_recipients(recipients: list[str]) -> list[str]:
    """
    Filtre et nettoie une liste de destinataires.

    Les adresses vides, doublons ou syntaxiquement invalides sont supprimées.
    Les adresses valides sont nettoyées (strip, lowercase).

    Parameters
    ----------
    recipients : list[str]
        Liste brute d'adresses e-mail.

    Returns
    -------
    list[str]
        Liste filtrée et dédupliquée d'adresses e-mail valides.

    Examples
    --------
    >>> sanitize_recipients(["user@example.com", "  ", "invalid", "user@example.com"])
    ['user@example.com']
    """
    seen: set[str] = set()
    valid: list[str] = []

    for addr in recipients:
        cleaned = addr.strip().lower() if addr else ""
        if not cleaned:
            continue
        if cleaned in seen:
            continue
        if not validate_email(cleaned):
            logger.warning("Adresse e-mail ignorée (invalide) : %r", cleaned)
            continue
        seen.add(cleaned)
        valid.append(cleaned)

    return valid


def build_mime_message(message: "MailMessage") -> EmailMessage:
    """
    Construit un objet :class:`email.message.EmailMessage` complet depuis un
    :class:`~melodi_mail.engine.message.MailMessage`.

    Cette fonction centralise toute la logique de construction MIME :
    - Corps texte et/ou HTML (multipart/alternative)
    - Pièces jointes (multipart/mixed)
    - Pièces jointes inline (Content-Disposition: inline, CID)
    - En-têtes standard (Date, Message-ID, X-Priority, Importance)
    - En-têtes personnalisés
    - CC, Reply-To

    Parameters
    ----------
    message : MailMessage
        Modèle de message à convertir en message MIME.

    Returns
    -------
    email.message.EmailMessage
        Message MIME prêt à être passé à ``smtplib.SMTP.send_message()``.

    Raises
    ------
    InvalidRecipientException
        Si la liste ``to`` est vide après sanitisation.
    """
    from modules.melodi_mail.engine.message import MailMessage  # évite l'import circulaire

    msg = EmailMessage()

    # ------------------------------------------------------------------ #
    #  En-têtes obligatoires                                              #
    # ------------------------------------------------------------------ #
    msg["Subject"] = message.subject
    msg["From"] = message.sender
    msg["Date"] = formatdate(localtime=False)
    msg["Message-ID"] = make_msgid(domain=_extract_domain(message.sender))

    # ------------------------------------------------------------------ #
    #  Destinataires                                                      #
    # ------------------------------------------------------------------ #
    clean_to = sanitize_recipients(message.to)
    if not clean_to:
        raise InvalidRecipientException(
            "Aucun destinataire valide dans le champ 'To'.",
        )
    msg["To"] = ", ".join(clean_to)

    clean_cc = sanitize_recipients(message.cc)
    if clean_cc:
        msg["CC"] = ", ".join(clean_cc)

    if message.reply_to and validate_email(message.reply_to):
        msg["Reply-To"] = message.reply_to

    # ------------------------------------------------------------------ #
    #  Priorité                                                           #
    # ------------------------------------------------------------------ #
    msg["X-Priority"] = message.priority.to_x_priority()
    msg["Importance"] = message.priority.to_importance()

    # ------------------------------------------------------------------ #
    #  En-têtes personnalisés                                             #
    # ------------------------------------------------------------------ #
    for header_name, header_value in message.headers.items():
        msg[header_name] = header_value

    # ------------------------------------------------------------------ #
    #  Corps du message                                                   #
    # ------------------------------------------------------------------ #
    _set_body(msg, message)

    # ------------------------------------------------------------------ #
    #  Pièces jointes                                                     #
    # ------------------------------------------------------------------ #
    for att in message.attachments:
        if att.inline:
            msg.add_related(
                att.content,
                maintype=att.main_type,
                subtype=att.sub_type,
                cid=att.content_id,
                filename=att.filename,
            )
        else:
            msg.add_attachment(
                att.content,
                maintype=att.main_type,
                subtype=att.sub_type,
                filename=att.filename,
            )

    return msg


# --------------------------------------------------------------------------- #
#  Helpers privés                                                              #
# --------------------------------------------------------------------------- #


def _set_body(msg: EmailMessage, message: "MailMessage") -> None:
    """
    Configure le corps du message MIME (texte, HTML ou les deux).

    Si les deux corps sont fournis, un ``multipart/alternative`` est créé
    avec le texte en premier (fallback) et le HTML en second (préféré).

    Parameters
    ----------
    msg : EmailMessage
        Message MIME à modifier en place.
    message : MailMessage
        Source des corps texte et HTML.
    """
    if message.html_body and message.text_body:
        # multipart/alternative : texte en fallback, HTML préféré
        msg.set_content(message.text_body)
        msg.add_alternative(message.html_body, subtype="html")
    elif message.html_body:
        msg.set_content(message.html_body, subtype="html")
    elif message.text_body:
        msg.set_content(message.text_body)
    # Si aucun corps — le message reste vide (cas limite, accepté)


def _extract_domain(sender: str) -> str:
    """
    Extrait le domaine d'une adresse e-mail pour la génération du Message-ID.

    Parameters
    ----------
    sender : str
        Adresse e-mail de l'expéditeur.

    Returns
    -------
    str
        Domaine extrait, ou ``"melodi.local"`` en fallback.
    """
    try:
        return sender.split("@", 1)[1].strip()
    except (IndexError, AttributeError):
        return "melodi.local"
