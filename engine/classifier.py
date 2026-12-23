"""
core/mail/classifier.py
=======================
Classification fine des erreurs d'envoi d'e-mails et structures de rapport
pour la stratégie multi-providers de MELODI.

Détermine de manière fiable si un échec provient :
- d'un **destinataire invalide ou inexistant** (syntaxe, DNS NXDOMAIN, SMTP 550 5.1.1)
  → non-faute provider (stoppe immédiatement la boucle, aucun déclassement) ;
- d'une **panne réseau locale** (ENETUNREACH, EHOSTUNREACH, perte DNS globale)
  → non-faute provider (stoppe immédiatement la boucle, aucun déclassement) ;
- d'un **message / pièce jointe invalide**
  → non-faute provider (stoppe immédiatement la boucle, aucun déclassement) ;
- d'une **défaillance du provider** (quota dépassé, auth refusée, serveur SMTP
  distant injoignable/timeout, expéditeur rejeté, mauvaise config)
  → faute provider (déclassement en dernière position et bascule vers le suivant).
"""

from __future__ import annotations

import asyncio
import errno
import logging
import re
import smtplib
import socket
import ssl
from dataclasses import dataclass, field
from typing import Any

from modules.melodi_mail.engine.enums import MailFailureReason
from modules.melodi_mail.engine.exceptions import (
    AttachmentException,
    AuthenticationException,
    ConnectionException,
    InvalidRecipientException,
    LocalNetworkException,
    MailException,
    QuotaExceededException,
    SendException,
)
from modules.melodi_mail.engine.utils import validate_email

logger = logging.getLogger("melodi_mail.engine.classifier")

# Codes d'erreur OS indiquant explicitement une perte de connectivité réseau locale
_LOCAL_NETWORK_ERRNOS = frozenset(
    code
    for code in (
        getattr(errno, "ENETUNREACH", None),
        getattr(errno, "ENETDOWN", None),
        getattr(errno, "EHOSTUNREACH", None),
        getattr(errno, "ENETRESET", None),
    )
    if code is not None
)

# Regex pour extraire un code d'état SMTP étendu RFC 3463 (ex: 5.1.1, 4.7.0)
_ENHANCED_CODE_RE = re.compile(r"\b([245]\.\d{1,3}\.\d{1,3})\b")

# Motifs indiquant une boîte / adresse destinataire inexistante (hard bounce)
_RECIPIENT_UNKNOWN_KEYWORDS = (
    "user unknown",
    "no such user",
    "unknown user",
    "mailbox unavailable",
    "mailbox not found",
    "recipient address rejected",
    "does not exist",
    "no such recipient",
    "invalid recipient",
    "address rejected",
    "bad destination mailbox",
    "bad destination system",
    "unrouteable address",
    "account has been disabled",
    "account is disabled",
    "5.1.1",
    "5.1.2",
    "5.1.3",
    "5.1.6",
    "5.1.10",
)

# Motifs indiquant un rejet imputable au provider/relais/expéditeur (pas au destinataire)
_PROVIDER_POLICY_KEYWORDS = (
    "relay access denied",
    "relaying denied",
    "not permitted to relay",
    "authentication required",
    "sender address rejected",
    "sender rejected",
    "not verified",
    "blacklist",
    "blocklist",
    "spamhaus",
    "barracuda",
    "sorbs",
    "spf",
    "dkim",
    "dmarc",
    "client host rejected",
    "service unavailable",
    "too many connections",
    "ip reputation",
)

# Motifs indiquant un dépassement de quota ou de débit côté provider
_QUOTA_KEYWORDS = (
    "quota",
    "rate limit",
    "ratelimit",
    "too many",
    "throttl",
    "daily sending limit",
    "daily limit",
    "limit exceeded",
    "sending paused",
    "max_per_month",
    "limite d'envoi",
)

# Motifs indiquant une erreur d'authentification
_AUTH_KEYWORDS = (
    "authentication failed",
    "auth failed",
    "invalid credentials",
    "username and password not accepted",
    "535 ",
    "accessdenied",
    "invalidclienttoken",
    "signaturedoesnotmatch",
    "unauthorized",
)


@dataclass
class MailFailureClassification:
    """Résultat de la classification d'une exception d'envoi d'e-mail."""

    reason: MailFailureReason
    is_provider_fault: bool
    message: str
    smtp_code: int | None = None
    enhanced_code: str | None = None
    recipients: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "reason": self.reason.value,
            "is_provider_fault": self.is_provider_fault,
            "is_recipient_error": self.reason.is_recipient_error,
            "message": self.message,
            "smtp_code": self.smtp_code,
            "enhanced_code": self.enhanced_code,
            "recipients": list(self.recipients),
        }


@dataclass
class MailSendAttempt:
    """Trace d'une tentative d'envoi sur un provider donné."""

    provider_id: str
    provider_class: str
    success: bool
    duration_ms: float
    failure_reason: str | None = None
    is_provider_fault: bool | None = None
    demoted: bool = False
    smtp_code: int | None = None
    enhanced_code: str | None = None
    error_message: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider_id": self.provider_id,
            "provider_class": self.provider_class,
            "success": self.success,
            "duration_ms": round(self.duration_ms, 2),
            "failure_reason": self.failure_reason,
            "is_provider_fault": self.is_provider_fault,
            "demoted": self.demoted,
            "smtp_code": self.smtp_code,
            "enhanced_code": self.enhanced_code,
            "error_message": self.error_message,
        }


@dataclass
class MailSendResult:
    """Résultat détaillé d'une opération d'envoi orchestrée par ``MailService``."""

    success: bool
    used_provider: str | None = None
    attempts: list[MailSendAttempt] = field(default_factory=list)
    demoted_providers: list[str] = field(default_factory=list)
    failure_reason: str | None = None
    is_provider_fault: bool | None = None
    error_message: str | None = None
    invalid_recipients: list[str] = field(default_factory=list)
    strategy_order_after: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "success": self.success,
            "used_provider": self.used_provider,
            "attempts": [a.to_dict() for a in self.attempts],
            "demoted_providers": list(self.demoted_providers),
            "failure_reason": self.failure_reason,
            "is_provider_fault": self.is_provider_fault,
            "error_message": self.error_message,
            "invalid_recipients": list(self.invalid_recipients),
            "strategy_order_after": list(self.strategy_order_after),
        }


def _decode_smtp_msg(raw: Any) -> str:
    if isinstance(raw, bytes):
        return raw.decode("utf-8", errors="replace")
    return str(raw or "")


def _extract_enhanced_code(text: str) -> str | None:
    match = _ENHANCED_CODE_RE.search(text or "")
    return match.group(1) if match else None


def _unwrap_exception_chain(exc: BaseException) -> list[BaseException]:
    """Retourne la chaîne d'exceptions (exception + original + __cause__ + __context__)."""
    chain: list[BaseException] = []
    seen: set[int] = set()
    curr: BaseException | None = exc
    while curr is not None and id(curr) not in seen:
        seen.add(id(curr))
        chain.append(curr)
        next_exc = getattr(curr, "original", None) or curr.__cause__ or curr.__context__
        curr = next_exc if isinstance(next_exc, BaseException) else None
    return chain


class MailFailureClassifier:
    """
    Moteur de classification des erreurs d'envoi d'e-mails et de pré-validation
    (syntaxe + vérification DNS MX/A optionnelle avec cache).
    """

    @classmethod
    def classify(cls, exc: BaseException) -> MailFailureClassification:
        """
        Analyse une exception (et sa chaîne de causes) pour déterminer
        sa :class:`MailFailureReason` et si le provider est en cause.
        """
        chain = _unwrap_exception_chain(exc)

        # 1. Exceptions MELODI explicitement qualifiées (priorité aux plus spécifiques)
        if isinstance(exc, LocalNetworkException):
            return MailFailureClassification(
                reason=MailFailureReason.LOCAL_NETWORK_UNAVAILABLE,
                is_provider_fault=False,
                message=str(exc),
            )

        if isinstance(exc, AttachmentException):
            return MailFailureClassification(
                reason=MailFailureReason.ATTACHMENT_INVALID,
                is_provider_fault=False,
                message=str(exc),
            )

        if isinstance(exc, QuotaExceededException):
            return MailFailureClassification(
                reason=MailFailureReason.PROVIDER_QUOTA_EXCEEDED,
                is_provider_fault=True,
                message=str(exc),
                smtp_code=exc.smtp_code,
                enhanced_code=exc.enhanced_code,
            )

        if isinstance(exc, AuthenticationException):
            return MailFailureClassification(
                reason=MailFailureReason.PROVIDER_AUTH_FAILED,
                is_provider_fault=True,
                message=str(exc),
                smtp_code=exc.smtp_code,
                enhanced_code=exc.enhanced_code,
            )

        # 2. Inspecter la chaîne de causes brutes (smtplib, OSError, socket, boto3...)
        for item in chain:
            # 2a. Erreurs smtplib précises
            if isinstance(item, smtplib.SMTPRecipientsRefused):
                return cls._classify_recipients_refused(item)

            if isinstance(item, smtplib.SMTPAuthenticationError):
                msg_text = _decode_smtp_msg(getattr(item, "smtp_error", item))
                return MailFailureClassification(
                    reason=MailFailureReason.PROVIDER_AUTH_FAILED,
                    is_provider_fault=True,
                    message=f"Authentification SMTP refusée ({item.smtp_code}) : {msg_text}",
                    smtp_code=getattr(item, "smtp_code", None),
                    enhanced_code=_extract_enhanced_code(msg_text),
                )

            if isinstance(item, smtplib.SMTPSenderRefused):
                msg_text = _decode_smtp_msg(getattr(item, "smtp_error", item))
                return MailFailureClassification(
                    reason=MailFailureReason.PROVIDER_REJECTED_SENDER,
                    is_provider_fault=True,
                    message=f"Expéditeur refusé par le serveur SMTP ({item.smtp_code}) : {msg_text}",
                    smtp_code=getattr(item, "smtp_code", None),
                    enhanced_code=_extract_enhanced_code(msg_text),
                )

            if isinstance(item, smtplib.SMTPDataError):
                code = getattr(item, "smtp_code", None)
                msg_text = _decode_smtp_msg(getattr(item, "smtp_error", item))
                lower = msg_text.lower()
                enhanced = _extract_enhanced_code(msg_text)
                if code == 552 and ("5.3.4" in lower or "message size" in lower or "too large" in lower):
                    return MailFailureClassification(
                        reason=MailFailureReason.MESSAGE_INVALID,
                        is_provider_fault=False,
                        message=f"Message trop volumineux ({code}) : {msg_text}",
                        smtp_code=code,
                        enhanced_code=enhanced,
                    )
                if any(k in lower for k in _QUOTA_KEYWORDS):
                    return MailFailureClassification(
                        reason=MailFailureReason.PROVIDER_QUOTA_EXCEEDED,
                        is_provider_fault=True,
                        message=f"Quota dépassé côté provider ({code}) : {msg_text}",
                        smtp_code=code,
                        enhanced_code=enhanced,
                    )
                return MailFailureClassification(
                    reason=MailFailureReason.PROVIDER_UNAVAILABLE,
                    is_provider_fault=True,
                    message=f"Erreur DATA SMTP ({code}) : {msg_text}",
                    smtp_code=code,
                    enhanced_code=enhanced,
                )

            if isinstance(item, (smtplib.SMTPConnectError, smtplib.SMTPServerDisconnected, smtplib.SMTPHeloError)):
                code = getattr(item, "smtp_code", None)
                msg_text = _decode_smtp_msg(getattr(item, "smtp_error", item))
                return MailFailureClassification(
                    reason=MailFailureReason.PROVIDER_UNAVAILABLE,
                    is_provider_fault=True,
                    message=f"Serveur SMTP indisponible : {msg_text}",
                    smtp_code=code,
                    enhanced_code=_extract_enhanced_code(msg_text),
                )

            # 2b. Erreurs réseau / socket / SSL
            if isinstance(item, (TimeoutError, socket.timeout)):
                return MailFailureClassification(
                    reason=MailFailureReason.PROVIDER_TIMEOUT,
                    is_provider_fault=True,
                    message=f"Timeout de connexion vers le fournisseur : {item}",
                )

            if isinstance(item, ssl.SSLError):
                return MailFailureClassification(
                    reason=MailFailureReason.PROVIDER_UNAVAILABLE,
                    is_provider_fault=True,
                    message=f"Erreur TLS/SSL avec le fournisseur : {item}",
                )

            if isinstance(item, ConnectionRefusedError):
                return MailFailureClassification(
                    reason=MailFailureReason.PROVIDER_UNAVAILABLE,
                    is_provider_fault=True,
                    message=f"Connexion refusée par le serveur fournisseur : {item}",
                )

            if isinstance(item, socket.gaierror):
                # EAI_AGAIN (échec temporaire résolution DNS) → souvent coupure réseau/DNS locale
                # EAI_NONAME / EAI_NODATA → soit coupure réseau locale soit hôte SMTP mal orthographié
                gai_errno = getattr(item, "errno", None)
                if gai_errno == getattr(socket, "EAI_AGAIN", -3):
                    return MailFailureClassification(
                        reason=MailFailureReason.LOCAL_NETWORK_UNAVAILABLE,
                        is_provider_fault=False,
                        message=f"Résolution DNS temporairement indisponible (réseau local) : {item}",
                    )
                if cls._is_local_network_down_sync():
                    return MailFailureClassification(
                        reason=MailFailureReason.LOCAL_NETWORK_UNAVAILABLE,
                        is_provider_fault=False,
                        message=f"Connectivité réseau/DNS locale indisponible : {item}",
                    )
                return MailFailureClassification(
                    reason=MailFailureReason.PROVIDER_MISCONFIGURED,
                    is_provider_fault=True,
                    message=f"Nom d'hôte du fournisseur introuvable : {item}",
                )

            if isinstance(item, OSError):
                err_no = getattr(item, "errno", None)
                if err_no in _LOCAL_NETWORK_ERRNOS:
                    return MailFailureClassification(
                        reason=MailFailureReason.LOCAL_NETWORK_UNAVAILABLE,
                        is_provider_fault=False,
                        message=f"Réseau local inaccessible (errno={err_no}) : {item}",
                    )

        # 3. InvalidRecipientException explicite
        if isinstance(exc, InvalidRecipientException):
            return MailFailureClassification(
                reason=exc.failure_reason,
                is_provider_fault=exc.is_provider_fault,
                message=str(exc),
                smtp_code=exc.smtp_code,
                enhanced_code=exc.enhanced_code,
                recipients=list(exc.recipients),
            )

        # 4. MailException déjà classifiée par un provider custom
        if isinstance(exc, MailException) and exc.failure_reason != MailFailureReason.PROVIDER_UNKNOWN_ERROR:
            return MailFailureClassification(
                reason=exc.failure_reason,
                is_provider_fault=exc.is_provider_fault,
                message=str(exc),
                smtp_code=exc.smtp_code,
                enhanced_code=exc.enhanced_code,
            )

        # 5. Heuristique sur le texte de l'exception (API AWS SES, Brevo, Mailgun, etc.)
        full_text = " | ".join(str(i) for i in chain)
        lower = full_text.lower()
        enhanced = _extract_enhanced_code(full_text)

        if any(k in lower for k in _AUTH_KEYWORDS):
            return MailFailureClassification(
                reason=MailFailureReason.PROVIDER_AUTH_FAILED,
                is_provider_fault=True,
                message=str(exc),
                enhanced_code=enhanced,
            )
        if any(k in lower for k in _QUOTA_KEYWORDS):
            return MailFailureClassification(
                reason=MailFailureReason.PROVIDER_QUOTA_EXCEEDED,
                is_provider_fault=True,
                message=str(exc),
                enhanced_code=enhanced,
            )
        if any(k in lower for k in _PROVIDER_POLICY_KEYWORDS):
            return MailFailureClassification(
                reason=MailFailureReason.PROVIDER_REJECTED_SENDER,
                is_provider_fault=True,
                message=str(exc),
                enhanced_code=enhanced,
            )
        if any(k in lower for k in _RECIPIENT_UNKNOWN_KEYWORDS):
            return MailFailureClassification(
                reason=MailFailureReason.RECIPIENT_MAILBOX_NONEXISTENT,
                is_provider_fault=False,
                message=str(exc),
                enhanced_code=enhanced,
            )

        if isinstance(exc, ConnectionException):
            return MailFailureClassification(
                reason=MailFailureReason.PROVIDER_UNAVAILABLE,
                is_provider_fault=True,
                message=str(exc),
                enhanced_code=enhanced,
            )

        return MailFailureClassification(
            reason=MailFailureReason.PROVIDER_UNKNOWN_ERROR,
            is_provider_fault=True,
            message=str(exc),
            enhanced_code=enhanced,
        )

    @classmethod
    def _classify_recipients_refused(cls, exc: smtplib.SMTPRecipientsRefused) -> MailFailureClassification:
        """
        Analyse ``SMTPRecipientsRefused.recipients`` ({email: (code, msg)}).

        Distingue un rejet lié au provider (relay denied, blacklist IP, quota 452)
        d'un destinataire réellement inexistant/invalide (550 5.1.1, 551, 553).
        """
        refused_map = getattr(exc, "recipients", None) or {}
        refused_addrs = list(refused_map.keys())
        codes: list[int] = []
        messages: list[str] = []

        for addr, detail in refused_map.items():
            if isinstance(detail, tuple) and len(detail) >= 2:
                code, raw_msg = detail[0], detail[1]
                if isinstance(code, int):
                    codes.append(code)
                messages.append(_decode_smtp_msg(raw_msg))
            else:
                messages.append(str(detail))

        joined = " ; ".join(messages)
        lower = joined.lower()
        first_code = codes[0] if codes else None
        enhanced = _extract_enhanced_code(joined)

        # Erreurs 4xx temporaires ou quota côté provider → faute provider
        if any(k in lower for k in _QUOTA_KEYWORDS):
            return MailFailureClassification(
                reason=MailFailureReason.PROVIDER_QUOTA_EXCEEDED,
                is_provider_fault=True,
                message=f"Limite/quota refusé par le serveur SMTP : {joined}",
                smtp_code=first_code,
                enhanced_code=enhanced,
                recipients=refused_addrs,
            )

        # Rejet de politique / relais / IP blacklistée → faute provider (un autre relais peut passer)
        if any(k in lower for k in _PROVIDER_POLICY_KEYWORDS):
            return MailFailureClassification(
                reason=MailFailureReason.PROVIDER_REJECTED_SENDER,
                is_provider_fault=True,
                message=f"Relais ou expéditeur rejeté par le serveur SMTP : {joined}",
                smtp_code=first_code,
                enhanced_code=enhanced,
                recipients=refused_addrs,
            )

        if first_code is not None and 400 <= first_code < 500:
            return MailFailureClassification(
                reason=MailFailureReason.PROVIDER_UNAVAILABLE,
                is_provider_fault=True,
                message=f"Erreur temporaire SMTP ({first_code}) : {joined}",
                smtp_code=first_code,
                enhanced_code=enhanced,
                recipients=refused_addrs,
            )

        # 550 / 551 / 553 avec code étendu 5.1.x ou motif boîte inexistante
        if (
            (enhanced and enhanced.startswith("5.1."))
            or any(k in lower for k in _RECIPIENT_UNKNOWN_KEYWORDS)
            or first_code in (550, 551, 553)
        ):
            reason = (
                MailFailureReason.RECIPIENT_DOMAIN_NONEXISTENT
                if (enhanced == "5.1.2" or "bad destination host" in lower or "domain not found" in lower)
                else MailFailureReason.RECIPIENT_MAILBOX_NONEXISTENT
            )
            return MailFailureClassification(
                reason=reason,
                is_provider_fault=False,
                message=f"Destinataire invalide ou inexistant ({first_code}) : {joined}",
                smtp_code=first_code,
                enhanced_code=enhanced,
                recipients=refused_addrs,
            )

        return MailFailureClassification(
            reason=MailFailureReason.PROVIDER_UNKNOWN_ERROR,
            is_provider_fault=True,
            message=f"Destinataires refusés ({first_code}) : {joined}",
            smtp_code=first_code,
            enhanced_code=enhanced,
            recipients=refused_addrs,
        )

    @staticmethod
    def _is_local_network_down_sync() -> bool:
        """
        Sonde légère (sans trafic externe intrusif) vérifiant si la pile réseau
        sortante locale est complètement indisponible (route par défaut absente).
        """
        sock = None
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.settimeout(0.5)
            # connect() sur un socket UDP n'envoie aucun paquet : le noyau vérifie
            # simplement qu'une route réseau sortante existe.
            sock.connect(("1.1.1.1", 53))
            return False
        except OSError as exc:
            return getattr(exc, "errno", None) in _LOCAL_NETWORK_ERRNOS
        except Exception:
            return False
        finally:
            if sock is not None:
                try:
                    sock.close()
                except Exception:
                    pass

    @classmethod
    def validate_recipients_syntax(cls, recipients: list[str]) -> tuple[list[str], list[str]]:
        """
        Retourne ``(valid_recipients, invalid_recipients)``.
        """
        valid: list[str] = []
        invalid: list[str] = []
        seen: set[str] = set()
        for raw in recipients:
            cleaned = (raw or "").strip().lower()
            if not cleaned or cleaned in seen:
                continue
            seen.add(cleaned)
            if validate_email(cleaned):
                valid.append(cleaned)
            else:
                invalid.append(cleaned)
        return valid, invalid

    @classmethod
    async def check_domain_mx(
        cls,
        domain: str,
        *,
        cache: Any = None,
        timeout: float = 3.0,
    ) -> tuple[bool, MailFailureReason | None, str | None]:
        """
        Vérifie de manière asynchrone et mise en cache (1h) que le domaine
        destinataire dispose d'un enregistrement MX (ou A/AAAA en fallback RFC 5321).

        Retourne ``(ok, failure_reason, detail)``.
        - ``(True, None, None)`` : domaine joignable / valide (ou domaine réservé local `.local` / `localhost`).
        - ``(False, RECIPIENT_DOMAIN_NONEXISTENT, detail)`` : domaine inexistant (NXDOMAIN / aucun MX ni A).
        - ``(False, LOCAL_NETWORK_UNAVAILABLE, detail)`` : résolveur DNS ou réseau local HS.
        """
        clean_domain = (domain or "").strip().lower().rstrip(".")
        if not clean_domain:
            return False, MailFailureReason.RECIPIENT_SYNTAX_INVALID, "Domaine vide"

        # Ne pas bloquer les domaines internes/dev (.local, .localhost, .test, .internal)
        if clean_domain == "localhost" or clean_domain.endswith((".local", ".localhost", ".internal", ".lan", ".test")):
            return True, None, None

        cache_key = f"core:mail:mx:{clean_domain}"
        if cache is not None and hasattr(cache, "aget"):
            try:
                cached = await cache.aget(cache_key)
                if isinstance(cached, dict) and "ok" in cached:
                    reason_str = cached.get("reason")
                    reason = MailFailureReason(reason_str) if reason_str else None
                    return bool(cached["ok"]), reason, cached.get("detail")
            except Exception:
                pass

        loop = asyncio.get_running_loop()
        ok, reason, detail = await loop.run_in_executor(None, cls._check_domain_mx_sync, clean_domain, timeout)

        # Ne mettre en cache que les résultats DNS stables (pas les coupures réseau temporaires)
        if cache is not None and hasattr(cache, "aset") and reason != MailFailureReason.LOCAL_NETWORK_UNAVAILABLE:
            try:
                await cache.aset(
                    cache_key,
                    {"ok": ok, "reason": reason.value if reason else None, "detail": detail},
                    ttl=3600,
                )
            except Exception:
                pass

        return ok, reason, detail

    @classmethod
    def _check_domain_mx_sync(
        cls, domain: str, timeout: float = 3.0
    ) -> tuple[bool, MailFailureReason | None, str | None]:
        """Résolution synchrone MX (via dnspython si disponible, sinon fallback socket A/AAAA)."""
        if cls._is_local_network_down_sync():
            return False, MailFailureReason.LOCAL_NETWORK_UNAVAILABLE, "Aucune route réseau sortante disponible."

        # 1. Utiliser dnspython si présent dans l'environnement
        try:
            import dns.resolver  # type: ignore

            resolver = dns.resolver.Resolver()
            resolver.lifetime = timeout
            resolver.timeout = timeout
            try:
                answers = resolver.resolve(domain, "MX")
                if answers:
                    return True, None, None
            except dns.resolver.NXDOMAIN:
                return False, MailFailureReason.RECIPIENT_DOMAIN_NONEXISTENT, f"Le domaine '{domain}' n'existe pas (NXDOMAIN)."
            except (dns.resolver.NoAnswer, dns.resolver.NoNameservers) as exc:
                if isinstance(exc, dns.resolver.NoNameservers):
                    return False, MailFailureReason.LOCAL_NETWORK_UNAVAILABLE, f"Serveurs DNS injoignables pour '{domain}'."
                # RFC 5321 : fallback sur A / AAAA si pas d'enregistrement MX explicite
                for rtype in ("A", "AAAA"):
                    try:
                        if resolver.resolve(domain, rtype):
                            return True, None, None
                    except Exception:
                        continue
                return False, MailFailureReason.RECIPIENT_DOMAIN_NONEXISTENT, f"Aucun enregistrement MX/A trouvé pour le domaine '{domain}'."
            except dns.resolver.LifetimeTimeout:
                return False, MailFailureReason.LOCAL_NETWORK_UNAVAILABLE, f"Timeout DNS lors de la résolution de '{domain}'."
        except ImportError:
            pass
        except Exception as exc:
            logger.debug("[MailFailureClassifier] Fallback DNS suite erreur dnspython sur %s : %s", domain, exc)

        # 2. Fallback bibliothèque standard Python (socket.getaddrinfo)
        try:
            socket.getaddrinfo(domain, None)
            return True, None, None
        except socket.gaierror as exc:
            gai_errno = getattr(exc, "errno", None)
            if gai_errno == getattr(socket, "EAI_AGAIN", -3):
                return False, MailFailureReason.LOCAL_NETWORK_UNAVAILABLE, f"Résolution DNS temporairement indisponible ({exc})."
            if gai_errno in (getattr(socket, "EAI_NONAME", -2), getattr(socket, "EAI_NODATA", -5)):
                return False, MailFailureReason.RECIPIENT_DOMAIN_NONEXISTENT, f"Domaine destinataire inexistant : '{domain}'."
            return True, None, None
        except OSError as exc:
            if getattr(exc, "errno", None) in _LOCAL_NETWORK_ERRNOS:
                return False, MailFailureReason.LOCAL_NETWORK_UNAVAILABLE, f"Réseau local indisponible ({exc})."
            return True, None, None
