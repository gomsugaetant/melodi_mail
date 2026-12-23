"""
core/mail/service.py
====================
Orchestrateur multi-backend et moteur de stratégie d'envoi d'e-mails de MELODI.

:class:`MailService` agit comme façade et point d'entrée unique pour les modules métier.
Il gère :
- Un registre dynamique de providers (`MailProvider`) enregistrés par les modules
  (`melodi_mail` par compte SMTP unitaire, SES, Postfix, modules tiers).
- Une **liste ordonnée de providers sélectionnés** par l'administrateur.
- Une **boucle de stratégie résiliente** :
  - Parcours dans l'ordre de classement : dès qu'un provider réussit, sortie immédiate.
  - En cas d'échec, classification via :class:`~melodi_mail.engine.classifier.MailFailureClassifier` :
    - **Faute du provider** (quota, auth, serveur distant HS, timeout, expéditeur rejeté) →
      déclassement en dernière position (en mode ``failover_demote``) et bascule sur le suivant.
    - **Non-faute du provider** (destinataire invalide/inexistant, domaine NXDOMAIN,
      adresse supprimée, pièce jointe invalide, coupure réseau locale) →
      arrêt immédiat sans déclassement du provider et émission d'un événement métier.
"""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Awaitable, Callable, Optional

from modules.melodi_mail.engine.classifier import (
    MailFailureClassification,
    MailFailureClassifier,
    MailSendAttempt,
    MailSendResult,
)
from modules.melodi_mail.engine.enums import MailFailureReason, MailStrategyMode
from modules.melodi_mail.engine.exceptions import (
    AllProvidersFailedException,
    AttachmentException,
    InvalidRecipientException,
    LocalNetworkException,
    MailException,
    SendException,
)

if TYPE_CHECKING:
    from core import Application
    from modules.melodi_mail.engine.message import MailMessage
    from modules.melodi_mail.engine.provider import MailProvider

logger = logging.getLogger("melodi_mail.engine.service")


class MailService:
    """
    Façade d'envoi d'e-mails multi-backend avec stratégie de routage ordonnée
    et classification intelligente des erreurs.
    """

    def __init__(self, provider: Optional["MailProvider"] = None, app: Optional["Application"] = None) -> None:
        self.app = app
        self._providers: dict[str, "MailProvider"] = {}
        self._default_provider: Optional["MailProvider"] = provider
        self._strategy_order: list[str] = []
        self._strategy_mode: MailStrategyMode = MailStrategyMode.FAILOVER_DEMOTE
        self._check_dns_mx: bool = False
        self._strategy_lock: asyncio.Lock | None = None
        self._provider_stats: dict[str, dict[str, Any]] = {}
        self._on_order_changed: Optional[Callable[[list[str]], Awaitable[None] | None]] = None

        if provider is not None:
            self._providers["custom"] = provider

    def _get_lock(self) -> asyncio.Lock:
        if self._strategy_lock is None:
            self._strategy_lock = asyncio.Lock()
        return self._strategy_lock

    @property
    def provider(self) -> "MailProvider":
        if self._default_provider is None:
            self._default_provider = self._initialize_default_provider()
        return self._default_provider

    @provider.setter
    def provider(self, new_provider: "MailProvider") -> None:
        self._default_provider = new_provider

    def _get_config(self, key: str, default: Any = "") -> Any:
        if not self.app or not hasattr(self.app, "config"):
            return default
        cfg = self.app.config
        if isinstance(cfg, dict):
            return cfg.get(key, default)
        return getattr(cfg, key, default)

    def get_default_provider_name(self) -> str:
        if self._strategy_order:
            return self._strategy_order[0]
        name = (
            self._get_config("DEFAULT_EMAIL_BACKEND")
            or self._get_config("EMAIL_MODE")
            or self._get_config("EMAIL_TYPE")
            or "smtp"
        )
        return self._normalize_provider_name(name)

    def _normalize_provider_name(self, name: str) -> str:
        clean = (name or "smtp").strip().lower()
        if clean in ["amazon_ses", "aws_ses", "amazon-ses", "aws"]:
            return "ses"
        if clean in ["sendmail", "local_postfix", "postfix_local"]:
            return "postfix"
        if clean in ["multi_smtp", "smtp_accounts"]:
            return "smtp"
        return clean

    def _create_provider_instance(self, provider_name: str) -> "MailProvider":
        norm = self._normalize_provider_name(provider_name)
        raise SendException(
            f"Fournisseur d'e-mails '{norm}' introuvable ou non enregistré. "
            "Activez le module melodi_mail et configurez au moins un fournisseur.",
            failure_reason=MailFailureReason.PROVIDER_MISCONFIGURED,
            is_provider_fault=True,
            provider_id=norm,
        )

    def _initialize_default_provider(self) -> "MailProvider":
        default_name = self.get_default_provider_name()
        if default_name in self._providers:
            return self._providers[default_name]
        if self._providers:
            first_key = next(iter(self._providers))
            return self._providers[first_key]
        return self._create_provider_instance(default_name)

    def get_provider(self, name: str | None = None) -> "MailProvider":
        """Retourne l'instance du provider d'e-mail demandé ou le provider par défaut."""
        if not name:
            return self.provider

        norm = self._normalize_provider_name(name)
        if norm in self._providers:
            return self._providers[norm]

        created = self._create_provider_instance(norm)
        self._providers[norm] = created
        return created

    def register_provider(self, name: str, provider: "MailProvider") -> None:
        """Enregistre un provider sous un identifiant donné."""
        norm = self._normalize_provider_name(name)
        self._providers[norm] = provider
        if self._strategy_order and self._strategy_order[0] == norm:
            self._default_provider = provider
        elif self._default_provider is None and self.get_default_provider_name() == norm:
            self._default_provider = provider

    def unregister_provider(self, name: str) -> bool:
        norm = self._normalize_provider_name(name)
        removed = False
        if norm in self._providers:
            del self._providers[norm]
            removed = True
        if norm in self._strategy_order:
            self._strategy_order = [pid for pid in self._strategy_order if pid != norm]
            if self._strategy_order and self._strategy_order[0] in self._providers:
                self._default_provider = self._providers[self._strategy_order[0]]
            elif not self._strategy_order:
                self._default_provider = None
        return removed

    def reload_providers(self) -> None:
        """
        Réinitialise la référence au provider par défaut tout en conservant
        les providers enregistrés dynamiquement par les modules.
        """
        self._default_provider = None
        if self._providers:
            self._default_provider = self._initialize_default_provider()

    # ------------------------------------------------------------------ #
    #  Configuration & observabilité de la stratégie multi-providers      #
    # ------------------------------------------------------------------ #

    def set_order_change_callback(
        self, callback: Optional[Callable[[list[str]], Awaitable[None] | None]]
    ) -> None:
        """Enregistre un callback asynchrone appelé lorsque l'ordre des providers change (déclassement/rotation)."""
        self._on_order_changed = callback

    def configure_strategy(
        self,
        provider_order: list[str],
        mode: str | MailStrategyMode = MailStrategyMode.FAILOVER_DEMOTE,
        *,
        check_dns_mx: bool | None = None,
    ) -> None:
        """Configure la liste ordonnée des providers sélectionnés et le mode de stratégie."""
        seen: set[str] = set()
        normalized_order: list[str] = []
        for pid in provider_order or []:
            norm = self._normalize_provider_name(str(pid))
            if norm and norm not in seen:
                seen.add(norm)
                normalized_order.append(norm)

        self._strategy_order = normalized_order
        self._strategy_mode = mode if isinstance(mode, MailStrategyMode) else MailStrategyMode.from_str(mode)
        if check_dns_mx is not None:
            self._check_dns_mx = bool(check_dns_mx)

        if self._strategy_order:
            first_id = self._strategy_order[0]
            if first_id in self._providers:
                self._default_provider = self._providers[first_id]
            else:
                self._default_provider = None

    def get_strategy_state(self) -> dict[str, Any]:
        """Retourne l'état courant de la stratégie et les statistiques de santé par provider."""
        return {
            "mode": self._strategy_mode.value,
            "ordered_provider_ids": list(self._strategy_order),
            "check_dns_mx": self._check_dns_mx,
            "registered_provider_ids": list(self._providers.keys()),
            "provider_stats": {k: dict(v) for k, v in self._provider_stats.items()},
        }

    def get_provider_stats(self, provider_id: str) -> dict[str, Any]:
        norm = self._normalize_provider_name(provider_id)
        return dict(self._provider_stats.get(norm, {
            "sent_count": 0,
            "failure_count": 0,
            "consecutive_failures": 0,
            "last_status": "idle",
            "last_error": None,
            "last_failure_reason": None,
            "last_sent_at": None,
            "last_failed_at": None,
            "demotion_count": 0,
        }))

    def _record_provider_success(self, provider_id: str) -> None:
        stats = self._provider_stats.setdefault(provider_id, {
            "sent_count": 0,
            "failure_count": 0,
            "consecutive_failures": 0,
            "last_status": "idle",
            "last_error": None,
            "last_failure_reason": None,
            "last_sent_at": None,
            "last_failed_at": None,
            "demotion_count": 0,
        })
        stats["sent_count"] += 1
        stats["consecutive_failures"] = 0
        stats["last_status"] = "healthy"
        stats["last_error"] = None
        stats["last_failure_reason"] = None
        stats["last_sent_at"] = datetime.now(timezone.utc).isoformat()

    def _record_provider_failure(
        self,
        provider_id: str,
        classification: MailFailureClassification,
        *,
        demoted: bool = False,
    ) -> None:
        stats = self._provider_stats.setdefault(provider_id, {
            "sent_count": 0,
            "failure_count": 0,
            "consecutive_failures": 0,
            "last_status": "idle",
            "last_error": None,
            "last_failure_reason": None,
            "last_sent_at": None,
            "last_failed_at": None,
            "demotion_count": 0,
        })
        stats["failure_count"] += 1
        stats["consecutive_failures"] += 1
        stats["last_status"] = "degraded"
        stats["last_error"] = classification.message[:300]
        stats["last_failure_reason"] = classification.reason.value
        stats["last_failed_at"] = datetime.now(timezone.utc).isoformat()
        if demoted:
            stats["demotion_count"] += 1

    async def demote_provider(self, provider_id: str) -> list[str]:
        """
        Retire ``provider_id`` de sa position courante dans ``_strategy_order``
        et le place en **dernière position**.

        Thread-safe / coroutine-safe via ``_strategy_lock`` et déclenche
        le callback de persistance/synchronisation cluster si défini.
        """
        norm = self._normalize_provider_name(provider_id)
        async with self._get_lock():
            if norm in self._strategy_order and len(self._strategy_order) > 1:
                new_order = [pid for pid in self._strategy_order if pid != norm]
                new_order.append(norm)
                self._strategy_order = new_order
                first_id = self._strategy_order[0]
                if first_id in self._providers:
                    self._default_provider = self._providers[first_id]
                snapshot = list(self._strategy_order)
            else:
                return list(self._strategy_order)

        if self._on_order_changed is not None:
            try:
                res = self._on_order_changed(snapshot)
                if asyncio.iscoroutine(res):
                    await res
            except Exception as exc:
                logger.warning("[MailService] Échec callback persistance ordre providers : %s", exc)

        return snapshot

    # ------------------------------------------------------------------ #
    #  Helpers Hooks / Events / ErrorTracker                              #
    # ------------------------------------------------------------------ #

    async def _emit_event(self, event_name: str, payload: dict[str, Any]) -> None:
        if not self.app or not hasattr(self.app, "hook_manager"):
            return
        event_mgr = getattr(self.app.hook_manager, "event_listener", None) or getattr(self.app.hook_manager, "event", None)
        if event_mgr is None:
            return
        try:
            if hasattr(event_mgr, "notify"):
                res = event_mgr.notify("core", event_name, payload)
                if asyncio.iscoroutine(res):
                    await res
            elif hasattr(event_mgr, "emit"):
                res = event_mgr.emit(event_name, payload)
                if asyncio.iscoroutine(res):
                    await res
        except Exception as exc:
            logger.debug("[MailService] Échec émission événement %s : %s", event_name, exc)

    async def _apply_before_send_filter(self, message: "MailMessage") -> dict[str, Any]:
        """
        Exécute le filter hook ``("core", "mail.before_send")`` permettant aux modules (ex. ``base``
        avec la liste de suppression anti-bounce) de bloquer un destinataire connu invalide
        avant même d'interroger le premier provider.
        """
        context: dict[str, Any] = {
            "allow": True,
            "recipients": list(message.all_recipients),
            "subject": message.subject,
            "sender": message.sender,
            "blocked_recipients": [],
            "reason": None,
            "error": None,
        }
        if not self.app or not hasattr(self.app, "hook_manager"):
            return context
        filter_mgr = getattr(self.app.hook_manager, "filter", None)
        if filter_mgr is None:
            return context
        try:
            if hasattr(filter_mgr, "execute"):
                res = await filter_mgr.execute("core", "mail.before_send", context)
                if isinstance(res, dict):
                    return res
        except Exception as exc:
            logger.debug("[MailService] Erreur non bloquante sur filter mail.before_send : %s", exc)
        return context

    async def _capture_provider_error(
        self,
        exc: Exception,
        *,
        provider_id: str,
        classification: MailFailureClassification,
    ) -> None:
        """Remonte uniquement les défaillances techniques de provider dans app.error_tracker (zéro PII)."""
        error_tracker = getattr(self.app, "error_tracker", None) if self.app else None
        if error_tracker is None:
            return
        try:
            await error_tracker.capture_exception(
                exc,
                module="core",
                code=f"melodi_mail.engine.{classification.reason.value}",
                context={
                    "provider_id": provider_id,
                    "failure_reason": classification.reason.value,
                    "smtp_code": classification.smtp_code,
                    "enhanced_code": classification.enhanced_code,
                },
            )
        except Exception:
            pass

    # ------------------------------------------------------------------ #
    #  Pré-validation avant boucle                                        #
    # ------------------------------------------------------------------ #

    async def _prevalidate_message(self, message: "MailMessage") -> None:
        """
        Valide le message avant de solliciter un provider :
        1. Syntaxe RFC 5322 des destinataires.
        2. Filter hook ``mail.before_send`` (liste de suppression / rebonds).
        3. Vérification DNS MX optionnelle (mise en cache).

        En cas d'échec, lève une exception avec ``is_provider_fault = False``
        (aucun provider essayé ni déclassé).
        """
        raw_all = list(message.all_recipients)
        valid_all, invalid_all = MailFailureClassifier.validate_recipients_syntax(raw_all)
        valid_to, invalid_to = MailFailureClassifier.validate_recipients_syntax(list(message.to))

        if not valid_to or not valid_all:
            bad_list = invalid_to or invalid_all or raw_all
            err_msg = (
                f"Adresse(s) destinataire(s) syntaxiquement invalide(s) : {', '.join(bad_list)}"
                if bad_list
                else "Aucun destinataire valide fourni."
            )
            exc = InvalidRecipientException(
                err_msg,
                recipient=", ".join(bad_list) if bad_list else None,
                recipients=bad_list,
                failure_reason=MailFailureReason.RECIPIENT_SYNTAX_INVALID,
                is_provider_fault=False,
            )
            await self._emit_event("mail.recipient_invalid", {
                "recipients": bad_list,
                "reason": MailFailureReason.RECIPIENT_SYNTAX_INVALID.value,
                "error_message": err_msg,
                "subject": message.subject,
                "provider_id": None,
            })
            raise exc

        # Filter hook mail.before_send (ex. liste de suppression des adresses bounced)
        filter_res = await self._apply_before_send_filter(message)
        if filter_res.get("allow") is False:
            blocked = list(filter_res.get("blocked_recipients") or valid_to)
            reason_val = filter_res.get("reason") or MailFailureReason.RECIPIENT_SUPPRESSED.value
            try:
                reason = MailFailureReason(reason_val)
            except ValueError:
                reason = MailFailureReason.RECIPIENT_SUPPRESSED
            err_msg = filter_res.get("error") or (
                f"Destinataire(s) bloqué(s) car précédemment marqué(s) invalide(s) : {', '.join(blocked)}"
            )
            raise InvalidRecipientException(
                err_msg,
                recipient=", ".join(blocked) if blocked else None,
                recipients=blocked,
                failure_reason=reason,
                is_provider_fault=False,
            )

        # Vérification DNS MX optionnelle
        if self._check_dns_mx:
            cache = getattr(self.app, "cache", None) if self.app else None
            domains_map: dict[str, list[str]] = {}
            for addr in valid_all:
                dom = addr.split("@", 1)[1].lower()
                domains_map.setdefault(dom, []).append(addr)

            for dom, addrs in domains_map.items():
                ok, reason, detail = await MailFailureClassifier.check_domain_mx(dom, cache=cache)
                if not ok:
                    if reason == MailFailureReason.LOCAL_NETWORK_UNAVAILABLE:
                        raise LocalNetworkException(
                            detail or f"Réseau/DNS local indisponible lors de la vérification du domaine '{dom}'."
                        )
                    err_msg = detail or f"Le domaine destinataire '{dom}' n'existe pas ou n'accepte pas d'e-mails."
                    await self._emit_event("mail.recipient_invalid", {
                        "recipients": addrs,
                        "reason": MailFailureReason.RECIPIENT_DOMAIN_NONEXISTENT.value,
                        "error_message": err_msg,
                        "subject": message.subject,
                        "provider_id": None,
                    })
                    raise InvalidRecipientException(
                        err_msg,
                        recipient=", ".join(addrs),
                        recipients=addrs,
                        failure_reason=MailFailureReason.RECIPIENT_DOMAIN_NONEXISTENT,
                        is_provider_fault=False,
                    )

    # ------------------------------------------------------------------ #
    #  Envoi unitaire (avec ou sans rapport détaillé)                     #
    # ------------------------------------------------------------------ #

    def _build_typed_non_provider_exception(
        self,
        exc: Exception,
        classification: MailFailureClassification,
        provider_id: str,
        message: "MailMessage",
    ) -> MailException:
        if classification.reason == MailFailureReason.LOCAL_NETWORK_UNAVAILABLE:
            if isinstance(exc, LocalNetworkException):
                exc.provider_id = provider_id
                return exc
            return LocalNetworkException(
                classification.message,
                original=exc,
                provider_id=provider_id,
            )
        if classification.reason == MailFailureReason.ATTACHMENT_INVALID:
            if isinstance(exc, AttachmentException):
                return exc
            return AttachmentException(classification.message, original=exc)
        if classification.reason.is_recipient_error:
            recipients = classification.recipients or list(message.to)
            return InvalidRecipientException(
                classification.message,
                recipient=", ".join(recipients) if recipients else None,
                recipients=recipients,
                original=exc,
                failure_reason=classification.reason,
                is_provider_fault=False,
                smtp_code=classification.smtp_code,
                enhanced_code=classification.enhanced_code,
                provider_id=provider_id,
            )
        return SendException(
            classification.message,
            original=exc,
            failure_reason=classification.reason,
            is_provider_fault=False,
            smtp_code=classification.smtp_code,
            enhanced_code=classification.enhanced_code,
            provider_id=provider_id,
        )

    async def _attempt_single_provider(
        self,
        provider_id: str,
        target_provider: "MailProvider",
        message: "MailMessage",
    ) -> tuple[bool, MailSendAttempt, Optional[MailFailureClassification], Optional[Exception]]:
        provider_class = type(target_provider).__name__
        start = time.monotonic()

        logger.info(
            "[%s:%s] Envoi d'un e-mail | Sujet : %r | De : %r | À : %r",
            provider_id,
            provider_class,
            message.subject,
            message.sender,
            message.to,
        )

        try:
            await target_provider.connect()
            await target_provider.send(message)
            elapsed_ms = (time.monotonic() - start) * 1000.0
            self._record_provider_success(provider_id)
            logger.info(
                "[%s:%s] E-mail envoyé avec succès en %.1fms | Sujet : %r | Destinataires : %d",
                provider_id,
                provider_class,
                elapsed_ms,
                message.subject,
                len(message.all_recipients),
            )
            return (
                True,
                MailSendAttempt(
                    provider_id=provider_id,
                    provider_class=provider_class,
                    success=True,
                    duration_ms=elapsed_ms,
                ),
                None,
                None,
            )
        except Exception as exc:
            elapsed_ms = (time.monotonic() - start) * 1000.0
            classification = MailFailureClassifier.classify(exc)
            logger.warning(
                "[%s:%s] Échec après %.1fms | Raison : %s | Faute provider : %s | Détail : %s",
                provider_id,
                provider_class,
                elapsed_ms,
                classification.reason.value,
                classification.is_provider_fault,
                classification.message,
            )
            attempt = MailSendAttempt(
                provider_id=provider_id,
                provider_class=provider_class,
                success=False,
                duration_ms=elapsed_ms,
                failure_reason=classification.reason.value,
                is_provider_fault=classification.is_provider_fault,
                smtp_code=classification.smtp_code,
                enhanced_code=classification.enhanced_code,
                error_message=classification.message,
            )
            return False, attempt, classification, exc
        finally:
            try:
                await target_provider.disconnect()
            except Exception:
                pass

    async def send_with_report(
        self,
        message: "MailMessage",
        provider: str | None = None,
        *,
        raise_on_error: bool = False,
    ) -> MailSendResult:
        """
        Envoie un e-mail selon la stratégie configurée (ou via ``provider`` si explicite)
        et retourne un :class:`MailSendResult` détaillé contenant les tentatives,
        la raison exacte d'échec et les déclassements effectués.
        """
        # 1. Pré-validation locale (syntaxe, suppression anti-bounce, DNS MX optionnel)
        try:
            await self._prevalidate_message(message)
        except MailException as exc:
            result = MailSendResult(
                success=False,
                failure_reason=exc.failure_reason.value,
                is_provider_fault=False,
                error_message=str(exc),
                invalid_recipients=list(getattr(exc, "recipients", []) or []),
                strategy_order_after=list(self._strategy_order),
            )
            if raise_on_error:
                raise
            return result

        # 2. Envoi direct sur un provider explicite (ne modifie pas la stratégie globale)
        if provider:
            norm_pid = self._normalize_provider_name(provider)
            target_provider = self.get_provider(norm_pid)
            ok, attempt, classification, raw_exc = await self._attempt_single_provider(
                norm_pid, target_provider, message
            )
            if ok:
                await self._emit_event("mail.sent", {
                    "provider_id": norm_pid,
                    "recipients_count": len(message.all_recipients),
                    "attempts_count": 1,
                })
                return MailSendResult(
                    success=True,
                    used_provider=norm_pid,
                    attempts=[attempt],
                    strategy_order_after=list(self._strategy_order),
                )

            assert classification is not None and raw_exc is not None
            if classification.is_provider_fault:
                self._record_provider_failure(norm_pid, classification, demoted=False)
                await self._capture_provider_error(raw_exc, provider_id=norm_pid, classification=classification)
            elif classification.reason.is_recipient_error:
                await self._emit_event("mail.recipient_invalid", {
                    "recipients": classification.recipients or list(message.to),
                    "reason": classification.reason.value,
                    "smtp_code": classification.smtp_code,
                    "enhanced_code": classification.enhanced_code,
                    "error_message": classification.message,
                    "subject": message.subject,
                    "provider_id": norm_pid,
                })

            result = MailSendResult(
                success=False,
                attempts=[attempt],
                failure_reason=classification.reason.value,
                is_provider_fault=classification.is_provider_fault,
                error_message=classification.message,
                invalid_recipients=list(classification.recipients) if classification.reason.is_recipient_error else [],
                strategy_order_after=list(self._strategy_order),
            )
            if raise_on_error:
                if not classification.is_provider_fault:
                    raise self._build_typed_non_provider_exception(raw_exc, classification, norm_pid, message) from raw_exc
                if isinstance(raw_exc, MailException):
                    raise raw_exc
                raise SendException(
                    f"Erreur inattendue lors de l'envoi via {norm_pid} : {raw_exc}",
                    original=raw_exc,
                    failure_reason=classification.reason,
                    is_provider_fault=True,
                    provider_id=norm_pid,
                ) from raw_exc
            return result

        # 3. Envoi orchestré par la stratégie ordonnée
        if self._strategy_order:
            candidates = list(self._strategy_order)
        elif self._default_provider is not None and "custom" in self._providers and self._providers["custom"] is self._default_provider:
            candidates = ["custom"]
        else:
            candidates = [self.get_default_provider_name()]

        attempts: list[MailSendAttempt] = []
        demoted_providers: list[str] = []
        last_exc: Exception | None = None

        for pid in candidates:
            target_provider = self.get_provider(pid)
            ok, attempt, classification, raw_exc = await self._attempt_single_provider(
                pid, target_provider, message
            )
            attempts.append(attempt)

            if ok:
                # En mode round_robin, on déplace le provider qui vient d'envoyer en fin de file
                if self._strategy_mode == MailStrategyMode.ROUND_ROBIN and len(self._strategy_order) > 1:
                    await self.demote_provider(pid)

                await self._emit_event("mail.sent", {
                    "provider_id": pid,
                    "recipients_count": len(message.all_recipients),
                    "attempts_count": len(attempts),
                    "demoted_providers": list(demoted_providers),
                })
                return MailSendResult(
                    success=True,
                    used_provider=pid,
                    attempts=attempts,
                    demoted_providers=demoted_providers,
                    strategy_order_after=list(self._strategy_order),
                )

            assert classification is not None and raw_exc is not None
            last_exc = raw_exc

            # Cas A : Ce n'est PAS la faute du provider (destinataire invalide/inexistant, réseau local HS, PJ invalide)
            # → Arrêt immédiat, AUCUN déclassement, AUCUN essai sur les providers suivants
            if not classification.is_provider_fault:
                if classification.reason.is_recipient_error:
                    await self._emit_event("mail.recipient_invalid", {
                        "recipients": classification.recipients or list(message.to),
                        "reason": classification.reason.value,
                        "smtp_code": classification.smtp_code,
                        "enhanced_code": classification.enhanced_code,
                        "error_message": classification.message,
                        "subject": message.subject,
                        "provider_id": pid,
                    })

                result = MailSendResult(
                    success=False,
                    attempts=attempts,
                    demoted_providers=demoted_providers,
                    failure_reason=classification.reason.value,
                    is_provider_fault=False,
                    error_message=classification.message,
                    invalid_recipients=list(classification.recipients or (list(message.to) if classification.reason.is_recipient_error else [])),
                    strategy_order_after=list(self._strategy_order),
                )
                if raise_on_error:
                    raise self._build_typed_non_provider_exception(raw_exc, classification, pid, message) from raw_exc
                return result

            # Cas B : Faute du provider → déclassement en fin de liste (selon mode) + passage au suivant
            should_demote = (
                self._strategy_mode in (MailStrategyMode.FAILOVER_DEMOTE, MailStrategyMode.ROUND_ROBIN)
                and pid in self._strategy_order
                and len(self._strategy_order) > 1
            )
            self._record_provider_failure(pid, classification, demoted=should_demote)
            await self._capture_provider_error(raw_exc, provider_id=pid, classification=classification)

            if should_demote:
                new_order = await self.demote_provider(pid)
                attempt.demoted = True
                demoted_providers.append(pid)
                logger.info(
                    "[MailService] Provider '%s' déclassé en dernière position (raison=%s). Nouvel ordre : %s",
                    pid,
                    classification.reason.value,
                    new_order,
                )
                await self._emit_event("mail.provider_demoted", {
                    "provider_id": pid,
                    "reason": classification.reason.value,
                    "error_message": classification.message,
                    "new_order": new_order,
                })

        # Tous les providers de la stratégie ont échoué
        summary_msg = (
            f"Échec de l'envoi sur l'ensemble des {len(attempts)} provider(s) configuré(s) : "
            + " ; ".join(f"{a.provider_id} ({a.failure_reason})" for a in attempts)
        )
        result = MailSendResult(
            success=False,
            attempts=attempts,
            demoted_providers=demoted_providers,
            failure_reason=attempts[-1].failure_reason if attempts else MailFailureReason.PROVIDER_UNAVAILABLE.value,
            is_provider_fault=True,
            error_message=summary_msg,
            strategy_order_after=list(self._strategy_order),
        )
        if raise_on_error:
            if len(attempts) == 1 and isinstance(last_exc, MailException):
                raise last_exc
            raise AllProvidersFailedException(
                summary_msg,
                attempts=attempts,
                original=last_exc,
            ) from last_exc
        return result

    async def send(self, message: "MailMessage", provider: str | None = None) -> None:
        """
        Envoie un e-mail unique via la stratégie ordonnée (ou le provider explicite).
        """
        await self.send_with_report(message, provider=provider, raise_on_error=True)

    async def send_many(self, messages: list["MailMessage"], provider: str | None = None) -> None:
        """
        Envoie plusieurs e-mails.
        - Si ``provider`` est explicite, réutilise la connexion de ce provider via ``send_many``.
        - Sinon, chaque message est routé via la stratégie afin de bénéficier du failover/demotion.
        """
        if not messages:
            return

        if provider is not None or not self._strategy_order:
            target_provider = self.get_provider(provider)
            provider_name = type(target_provider).__name__
            success_count = 0

            logger.info("[%s] Début d'envoi en masse : %d message(s)", provider_name, len(messages))
            try:
                await target_provider.connect()
                await target_provider.send_many(messages)
                success_count = len(messages)
            except MailException:
                logger.error(
                    "[%s] Échec de l'envoi en masse | Succès : %d | Erreurs : %d",
                    provider_name,
                    success_count,
                    len(messages) - success_count,
                )
                raise
            except Exception as exc:
                logger.error("[%s] Erreur inattendue en envoi en masse : %s", provider_name, exc)
                raise SendException(
                    f"Erreur inattendue lors de l'envoi en masse via {provider_name} : {exc}",
                    original=exc,
                ) from exc
            finally:
                await target_provider.disconnect()
            return

        for i, msg in enumerate(messages):
            try:
                await self.send(msg)
            except LocalNetworkException:
                logger.error("[MailService] Panne réseau locale au message %d/%d — abandon du lot.", i + 1, len(messages))
                raise
            except MailException as exc:
                logger.error(
                    "[MailService] Échec message %d/%d (%r) [raison=%s] : %s",
                    i + 1,
                    len(messages),
                    getattr(msg, "subject", "?"),
                    exc.failure_reason.value,
                    exc,
                )

    async def test_connection(self, provider: str | None = None) -> bool:
        """Vérifie la connexion pour le provider spécifié ou le provider #1 de la stratégie."""
        target_provider = self.get_provider(provider)
        provider_name = type(target_provider).__name__

        try:
            await target_provider.connect()
            result = await target_provider.verify_connection()
        except Exception as exc:
            logger.warning("[%s] Test de connexion échoué : %s", provider_name, exc)
            return False
        finally:
            await target_provider.disconnect()

        return bool(result)
