"""
core/mail/attachment.py
=======================
Représentation d'une pièce jointe e-mail dans le système MELODI.

Cette classe est immuable par convention après construction : ses champs ne
doivent pas être modifiés directement. Utiliser les classmethods pour créer
des instances à partir d'un fichier ou de bytes.
"""

from __future__ import annotations

import mimetypes
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from modules.melodi_mail.engine.exceptions import AttachmentException


@dataclass
class Attachment:
    """
    Représente une pièce jointe e-mail.

    Une pièce jointe peut être en ligne (``inline=True``) ou en attachement
    classique (``inline=False``). Les pièces jointes en ligne sont référencées
    dans le corps HTML via leur ``content_id`` (CID).

    Attributes
    ----------
    filename : str
        Nom du fichier tel qu'il apparaîtra dans l'e-mail.
    content : bytes
        Contenu binaire de la pièce jointe.
    mime_type : str
        Type MIME de la pièce jointe (ex. ``application/pdf``).
    inline : bool
        Si ``True``, la pièce jointe est embarquée dans le corps HTML
        (image inline). Par défaut ``False``.
    content_id : str
        Identifiant unique CID (Content-ID) utilisé pour les pièces jointes
        inline. Généré automatiquement si non fourni.
    path : str | None
        Chemin du fichier source sur le disque, ou ``None`` si créé depuis
        des bytes.

    Examples
    --------
    >>> att = Attachment.from_file("/tmp/report.pdf")
    >>> att.filename
    'report.pdf'

    >>> att = Attachment.from_bytes("logo.png", b"...", "image/png", inline=True)
    >>> att.inline
    True
    """

    filename: str
    content: bytes
    mime_type: str
    inline: bool = False
    content_id: str = field(default_factory=lambda: f"<{uuid.uuid4()}@melodi.mail>")
    path: str | None = None

    # ------------------------------------------------------------------ #
    #  Classmethods — constructeurs alternatifs                           #
    # ------------------------------------------------------------------ #

    @classmethod
    def from_file(
        cls,
        path: str | Path,
        *,
        inline: bool = False,
        content_id: str | None = None,
        mime_type: str | None = None,
    ) -> "Attachment":
        """
        Crée une pièce jointe à partir d'un fichier sur le disque.

        Parameters
        ----------
        path : str | Path
            Chemin absolu ou relatif vers le fichier source.
        inline : bool
            Si ``True``, la pièce jointe sera embarquée en ligne dans le HTML.
        content_id : str | None
            CID personnalisé. Un UUID est généré si ``None``.
        mime_type : str | None
            Type MIME à forcer. Si ``None``, il est détecté automatiquement
            depuis l'extension du fichier.

        Returns
        -------
        Attachment
            Instance initialisée avec le contenu du fichier.

        Raises
        ------
        AttachmentException
            Si le fichier n'existe pas, n'est pas lisible, ou si le type MIME
            ne peut pas être déterminé.
        """
        resolved = Path(path).resolve()

        if not resolved.exists():
            raise AttachmentException(
                f"Le fichier de pièce jointe est introuvable : {resolved}",
                filename=str(resolved),
            )

        if not resolved.is_file():
            raise AttachmentException(
                f"Le chemin indiqué n'est pas un fichier : {resolved}",
                filename=str(resolved),
            )

        try:
            content = resolved.read_bytes()
        except OSError as exc:
            raise AttachmentException(
                f"Impossible de lire le fichier de pièce jointe : {resolved}",
                filename=str(resolved),
                original=exc,
            ) from exc

        detected_mime = mime_type or _detect_mime(resolved)

        cid = content_id or f"<{uuid.uuid4()}@melodi.mail>"

        return cls(
            filename=resolved.name,
            content=content,
            mime_type=detected_mime,
            inline=inline,
            content_id=cid,
            path=str(resolved),
        )

    @classmethod
    def from_bytes(
        cls,
        filename: str,
        data: bytes,
        mime_type: str,
        *,
        inline: bool = False,
        content_id: str | None = None,
    ) -> "Attachment":
        """
        Crée une pièce jointe directement depuis des bytes en mémoire.

        Parameters
        ----------
        filename : str
            Nom du fichier qui sera visible par le destinataire.
        data : bytes
            Contenu binaire de la pièce jointe.
        mime_type : str
            Type MIME de la pièce jointe (ex. ``image/png``).
        inline : bool
            Si ``True``, la pièce jointe sera embarquée en ligne dans le HTML.
        content_id : str | None
            CID personnalisé. Un UUID est généré si ``None``.

        Returns
        -------
        Attachment
            Instance initialisée.

        Raises
        ------
        AttachmentException
            Si ``data`` est vide ou si ``filename`` est vide.
        """
        if not filename or not filename.strip():
            raise AttachmentException(
                "Le nom de fichier de la pièce jointe ne peut pas être vide.",
                filename=filename,
            )

        if not data:
            raise AttachmentException(
                f"Le contenu de la pièce jointe '{filename}' est vide.",
                filename=filename,
            )

        cid = content_id or f"<{uuid.uuid4()}@melodi.mail>"

        return cls(
            filename=filename.strip(),
            content=data,
            mime_type=mime_type,
            inline=inline,
            content_id=cid,
            path=None,
        )

    # ------------------------------------------------------------------ #
    #  Helpers                                                            #
    # ------------------------------------------------------------------ #

    @property
    def size_bytes(self) -> int:
        """Taille du contenu de la pièce jointe en octets."""
        return len(self.content)

    @property
    def main_type(self) -> str:
        """Type MIME principal (ex. ``image`` depuis ``image/png``)."""
        return self.mime_type.split("/")[0]

    @property
    def sub_type(self) -> str:
        """Sous-type MIME (ex. ``png`` depuis ``image/png``)."""
        parts = self.mime_type.split("/")
        return parts[1] if len(parts) > 1 else "octet-stream"

    def __repr__(self) -> str:  # noqa: D105
        return (
            f"Attachment(filename={self.filename!r}, "
            f"mime_type={self.mime_type!r}, "
            f"size={self.size_bytes}B, "
            f"inline={self.inline})"
        )


# --------------------------------------------------------------------------- #
#  Utilitaire privé                                                            #
# --------------------------------------------------------------------------- #


def _detect_mime(path: Path) -> str:
    """
    Détecte le type MIME d'un fichier depuis son extension.

    Parameters
    ----------
    path : Path
        Chemin vers le fichier.

    Returns
    -------
    str
        Type MIME détecté, ou ``application/octet-stream`` en fallback.

    Raises
    ------
    AttachmentException
        (Non levée ici — le fallback est retourné à la place.)
    """
    mime, _ = mimetypes.guess_type(str(path))
    return mime or "application/octet-stream"
