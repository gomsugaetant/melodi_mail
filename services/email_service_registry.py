from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, TYPE_CHECKING

from modules.melodi_mail.engine.enums import MailStrategyMode
from core.utils.url import _url

if TYPE_CHECKING:
    from core import Application

logger = logging.getLogger("melodi_mail.registry")

REQUIRED_EMAIL_PROVIDER_METHODS = ["connect", "disconnect", "send", "send_many", "verify_connection"]


def validate_email_provider(provider: Any) -> tuple[bool, List[str]]:
    """
    Vérifie la conformité d'un objet provider avec le contrat MailProvider sans créer
    de dépendance rigide entre modules (supporte héritage ou duck typing).
    Retourne (is_valid, missing_methods).
    """
    if provider is None:
        return False, ["provider est None"]

    missing = []
    for method in REQUIRED_EMAIL_PROVIDER_METHODS:
        attr = getattr(provider, method, None)
        if attr is None or not callable(attr):
            missing.append(method)

    return (len(missing) == 0, missing)


def resolve_email_icon(icon: str | None) -> str:
    """
    Résout l'icône d'un service d'e-mail :
    - URL externe (http://, https://) ou chemin absolu (/static/...) -> conservé tel quel.
    - Nom d'icône système (ex: 'mail', 'cloud') -> converti via _url('icons', ...).
    """
    if not icon:
        return _url("icons", {"name": "email", "fill": "#64748b"})
    icon = icon.strip()
    if icon.startswith("http://") or icon.startswith("https://") or icon.startswith("/"):
        return icon
    return _url("icons", {"name": icon})


@dataclass
class EmailServiceDescriptor:
    id: str
    name: str
    description: str
    icon: str
    config_url: str
    module: str = "melodi_mail"
    enabled: bool = False
    is_default: bool = False
    rank: Optional[int] = None
    provider: Optional[Any] = None
    provider_type: str = "native"  # "native", "custom_instance", "custom_module"
    extra: Dict[str, Any] = field(default_factory=dict)
    health: Dict[str, Any] = field(default_factory=dict)

    @property
    def resolved_icon(self) -> str:
        return resolve_email_icon(self.icon)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "icon": self.icon,
            "resolved_icon": self.resolved_icon,
            "config_url": self.config_url,
            "module": self.module,
            "enabled": self.enabled,
            "is_default": self.is_default,
            "rank": self.rank,
            "provider_type": self.provider_type,
            "extra": self.extra,
            "health": self.health,
        }


class EmailServiceRegistry:
    """
    Registre central des fournisseurs d'e-mails géré exclusivement par ``melodi_mail``.

    Centralise :
    - les comptes SMTP unitaires de ``melodi_mail`` (``melodi_mail_<smtp_id>``) ;
    - tout provider tiers enregistré par un autre module via l'action
      ``melodi_mail.register_email_service`` (AWS SES, Brevo, Mailgun, etc.) ;
    - la stratégie d'envoi ordonnée (ordre, mode, check DNS/MX) et sa synchronisation
      avec ``app.mail_service``.
    """

    SETTING_ORDER_KEY = "email_provider_order"
    SETTING_MODE_KEY = "email_strategy_mode"
    SETTING_CHECK_MX_KEY = "email_check_dns_mx"
    CONFIG_PREFIX = "melodi_mail"

    _instance: Optional[EmailServiceRegistry] = None

    def __init__(self, app: Application | None = None):
        self.app = app
        self._services: Dict[str, EmailServiceDescriptor] = {}

    @classmethod
    def get_instance(cls, app: Application | None = None) -> EmailServiceRegistry:
        if cls._instance is None:
            cls._instance = EmailServiceRegistry(app)
        elif app and cls._instance.app is None:
            cls._instance.app = app
        return cls._instance

    @staticmethod
    def normalize_id(service_id: str) -> str:
        clean = (service_id or "").strip().lower()
        if clean in ["amazon_ses", "aws_ses", "amazon-ses", "aws"]:
            return "ses"
        if clean in ["sendmail", "local_postfix", "postfix_local"]:
            return "postfix"
        if clean in ["multi_smtp", "smtp_accounts"]:
            return "smtp"
        return clean

    async def _get_setting(self, key: str, store: Any = None) -> Optional[str]:
        if store is not None and hasattr(store, "get_setting"):
            return await store.get_setting(key)
        try:
            from core.utils import get_config_db

            return await get_config_db(key, prefix=self.CONFIG_PREFIX, default=None, app=self.app)
        except Exception:
            return None

    async def _set_setting(self, key: str, value: str, store: Any = None) -> None:
        if store is not None and hasattr(store, "set_setting"):
            await store.set_setting(key, value)
            return
        from core.utils import save_config_db

        await save_config_db(key, value, prefix=self.CONFIG_PREFIX, app=self.app)

    def register_service(self, data: Dict[str, Any] | EmailServiceDescriptor) -> EmailServiceDescriptor:
        if isinstance(data, EmailServiceDescriptor):
            norm_id = self.normalize_id(data.id)
            data.id = norm_id
            self._services[norm_id] = data
            return data

        raw_id = data.get("id") or data.get("code") or data.get("name")
        if not raw_id:
            raise ValueError("L'identifiant du service d'e-mail ('id') est obligatoire.")

        service_id = self.normalize_id(str(raw_id))
        title = data.get("name") or data.get("title") or service_id.capitalize()
        desc = data.get("description") or f"Service d'e-mail {title}"
        icon = data.get("icon") or "mail"
        config_url = data.get("config_url") or "/admin/melodi_mail/#/accounts"
        module_name = data.get("module") or "melodi_mail"
        provider = data.get("provider")
        extra = dict(data.get("extra") or {})

        if provider is not None:
            provider_type = "custom_instance"
        elif module_name and module_name != "melodi_mail" and service_id not in ["smtp", "ses", "postfix"]:
            provider_type = "custom_module"
        else:
            provider_type = "native"

        descriptor = EmailServiceDescriptor(
            id=service_id,
            name=title,
            description=desc,
            icon=icon,
            config_url=config_url,
            module=module_name,
            provider=provider,
            provider_type=provider_type,
            extra=extra,
        )

        self._services[service_id] = descriptor
        return descriptor

    def unregister_service(self, service_id: str) -> bool:
        norm_id = self.normalize_id(service_id)
        if norm_id in self._services:
            del self._services[norm_id]
            return True
        return False

    def get_service(self, service_id: str) -> Optional[EmailServiceDescriptor]:
        norm_id = self.normalize_id(service_id)
        return self._services.get(norm_id)

    def list_services(self) -> List[EmailServiceDescriptor]:
        return list(self._services.values())

    def _expand_legacy_ids(self, raw_ids: List[str]) -> List[str]:
        expanded: List[str] = []
        seen: set[str] = set()

        unit_smtp_ids = [
            s.id
            for s in self._services.values()
            if s.module == "melodi_mail"
            and s.id != "smtp"
            and not s.extra.get("validation_error")
            and s.extra.get("account_active", True)
        ]

        for raw in raw_ids:
            norm = self.normalize_id(raw)
            if norm == "smtp" and "smtp" not in self._services and unit_smtp_ids:
                for uid in unit_smtp_ids:
                    if uid not in seen:
                        seen.add(uid)
                        expanded.append(uid)
                continue
            if norm and norm not in seen:
                seen.add(norm)
                expanded.append(norm)

        return expanded

    async def get_active_service_ids(self, store: Any = None) -> List[str]:
        raw_order = await self._get_setting(self.SETTING_ORDER_KEY, store)
        if raw_order:
            try:
                parsed = json.loads(raw_order)
                if isinstance(parsed, list) and len(parsed) > 0:
                    return self._expand_legacy_ids([str(s) for s in parsed])
            except Exception:
                pass

        raw_active = await self._get_setting("active_email_services", store)
        if raw_active:
            try:
                parsed = json.loads(raw_active)
                if isinstance(parsed, list) and len(parsed) > 0:
                    return self._expand_legacy_ids([str(s) for s in parsed])
            except Exception:
                pass

        expanded_default = self._expand_legacy_ids(["smtp"])
        return expanded_default if expanded_default else []

    async def get_default_service_id(self, store: Any = None) -> Optional[str]:
        active = await self.get_active_service_ids(store)
        if active:
            return active[0]
        default_val = await self._get_setting("default_email_backend", store)
        if default_val:
            expanded = self._expand_legacy_ids([str(default_val)])
            if expanded:
                return expanded[0]
        return None

    async def get_strategy_config(self, store: Any = None) -> Dict[str, Any]:
        active_ids = await self.get_active_service_ids(store)

        if self._services:
            ordered = [
                sid
                for sid in active_ids
                if sid in self._services and not self._services[sid].extra.get("validation_error")
            ]
            if not ordered:
                ordered = [
                    s.id
                    for s in self._services.values()
                    if not s.extra.get("validation_error") and s.extra.get("account_active", True)
                ]
        else:
            ordered = list(active_ids)

        mode_raw = await self._get_setting(self.SETTING_MODE_KEY, store)
        mode = MailStrategyMode.from_str(mode_raw).value

        check_mx_raw = await self._get_setting(self.SETTING_CHECK_MX_KEY, store)
        check_dns_mx = str(check_mx_raw or "").strip().lower() in ("true", "1", "yes", "on")

        return {
            "mode": mode,
            "ordered_provider_ids": ordered,
            "check_dns_mx": check_dns_mx,
        }

    async def save_strategy_config(
        self,
        ordered_provider_ids: List[str],
        *,
        mode: str | None = None,
        check_dns_mx: bool | None = None,
        store: Any = None,
    ) -> Dict[str, Any]:
        seen: set[str] = set()
        cleaned: List[str] = []
        for pid in ordered_provider_ids or []:
            norm = self.normalize_id(str(pid))
            if norm and norm not in seen:
                seen.add(norm)
                cleaned.append(norm)

        await self._set_setting(self.SETTING_ORDER_KEY, json.dumps(cleaned), store)
        await self._set_setting("active_email_services", json.dumps(cleaned), store)
        if cleaned:
            await self._set_setting("default_email_backend", cleaned[0], store)

        if mode is not None:
            norm_mode = MailStrategyMode.from_str(mode).value
            await self._set_setting(self.SETTING_MODE_KEY, norm_mode, store)

        if check_dns_mx is not None:
            await self._set_setting(self.SETTING_CHECK_MX_KEY, "true" if check_dns_mx else "false", store)

        return await self.get_strategy_config(store)

    async def sync_mail_service(self, app: Application | None = None, store: Any = None) -> Dict[str, Any]:
        target_app = app or self.app
        mail_service = getattr(target_app, "mail_service", None) if target_app else None
        strategy = await self.get_strategy_config(store)

        if mail_service is None:
            return strategy

        for srv in self.list_services():
            if srv.provider is not None and not srv.extra.get("validation_error"):
                mail_service.register_provider(srv.id, srv.provider)

        if hasattr(mail_service, "configure_strategy"):
            mail_service.configure_strategy(
                strategy["ordered_provider_ids"],
                mode=strategy["mode"],
                check_dns_mx=strategy["check_dns_mx"],
            )

        if strategy["ordered_provider_ids"]:
            first_id = strategy["ordered_provider_ids"][0]
            first_desc = self.get_service(first_id)
            if first_desc and first_desc.provider is not None and not first_desc.extra.get("validation_error"):
                mail_service.provider = first_desc.provider

        if hasattr(mail_service, "set_order_change_callback"):
            async def _persist_rotated_order(new_order: List[str]) -> None:
                try:
                    await self.save_strategy_config(new_order, store=store)
                    if target_app and hasattr(target_app, "bump_config_version"):
                        await target_app.bump_config_version()
                except Exception as exc:
                    logger.warning("[melodi_mail] Échec persistance ordre après déclassement : %s", exc)

            mail_service.set_order_change_callback(_persist_rotated_order)

        return strategy

    async def list_services_enriched(self, store: Any = None) -> List[EmailServiceDescriptor]:
        strategy = await self.get_strategy_config(store)
        ordered_ids = strategy["ordered_provider_ids"]
        rank_map = {pid: idx + 1 for idx, pid in enumerate(ordered_ids)}
        default_id = ordered_ids[0] if ordered_ids else await self.get_default_service_id(store)
        mail_service = getattr(self.app, "mail_service", None) if self.app else None

        enriched: List[EmailServiceDescriptor] = []
        for s in self._services.values():
            health = (
                mail_service.get_provider_stats(s.id)
                if mail_service is not None and hasattr(mail_service, "get_provider_stats")
                else {}
            )
            rank = rank_map.get(s.id)
            enriched.append(EmailServiceDescriptor(
                id=s.id,
                name=s.name,
                description=s.description,
                icon=s.icon,
                config_url=s.config_url,
                module=s.module,
                enabled=(rank is not None),
                is_default=(s.id == default_id),
                rank=rank,
                provider=s.provider,
                provider_type=s.provider_type,
                extra=dict(s.extra),
                health=health,
            ))

        enriched.sort(key=lambda item: (0 if item.rank is not None else 1, item.rank or 999999, item.name.lower()))
        return enriched

    async def list_active_services(self, store: Any = None) -> List[EmailServiceDescriptor]:
        return [s for s in await self.list_services_enriched(store) if s.enabled]
