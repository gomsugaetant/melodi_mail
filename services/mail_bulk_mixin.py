"""Mixin de gestion des envois en masse (bulk chunking & templating) pour ``MailManagerService``."""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
import smtplib
import ssl
from datetime import datetime, timezone
from email.message import EmailMessage
from typing import TYPE_CHECKING, Any

from modules.melodi_mail.engine.enums import MailFailureReason
from modules.melodi_mail.engine.exceptions import MailException, SendException
from modules.melodi_mail.engine.message import MailMessage
from modules.melodi_mail.engine.provider import MailProvider
from modules.melodi_mail.repositories.smtp_repository import MailLogRepository, SmtpRepository
from modules.melodi_mail.services.email_service_registry import EmailServiceRegistry
from modules.melodi_mail.services.single_smtp_provider import (
    SingleSmtpAccountProvider,
    make_smtp_provider_id,
)

if TYPE_CHECKING:
    from core import Application
    from core.module import ApplicationModule

logger = logging.getLogger("melodi_mail.service")



class MailBulkMixin:
    """Méthodes de parsing, rendu de variables et découpage par lots d'e-mails."""

    @staticmethod
    def _render_template_vars(template_str: str | None, variables: dict[str, Any]) -> str | None:
        """Remplace les marqueurs simples ``{{cle}}`` sans exécution dynamique."""
        if template_str is None:
            return None
        out = str(template_str)
        for k, v in (variables or {}).items():
            key = str(k).strip()
            if not key:
                continue
            val = "" if v is None else str(v)
            out = out.replace(f"{{{{{key}}}}}", val).replace(f"{{{{ {key} }}}}", val)
        return out

    @staticmethod
    def parse_bulk_recipients(raw_recipients: Any) -> list[dict[str, Any]]:
        """
        Normalise une entrée de destinataires groupés :
        - chaîne multi-lignes / séparée par virgules ou points-virgules
        - liste de chaînes ["a@b.com", ...]
        - liste d'objets [{"to": "a@b.com", "variables": {...}, "subject": ...}]
        Déduplique par adresse (insensible à la casse) en conservant l'ordre.
        """
        import re

        items: list[dict[str, Any]] = []
        if isinstance(raw_recipients, str):
            tokens = [t.strip() for t in re.split(r"[\r\n,;]+", raw_recipients) if t.strip()]
            raw_list: list[Any] = tokens
        elif isinstance(raw_recipients, (list, tuple, set)):
            raw_list = list(raw_recipients)
        else:
            raw_list = []

        seen: set[str] = set()
        for entry in raw_list:
            if isinstance(entry, str):
                addr = entry.strip()
                item_obj: dict[str, Any] = {"to": addr, "variables": {"email": addr}}
            elif isinstance(entry, dict):
                addr = str(entry.get("to") or entry.get("email") or "").strip()
                vars_map = dict(entry.get("variables") or {})
                vars_map.setdefault("email", addr)
                item_obj = {
                    "to": addr,
                    "variables": vars_map,
                    "subject": entry.get("subject"),
                    "text_body": entry.get("text_body"),
                    "html_body": entry.get("html_body"),
                    "callback": entry.get("callback"),
                }
            else:
                continue

            if not addr:
                continue
            norm = addr.lower()
            if norm in seen:
                continue
            seen.add(norm)
            items.append(item_obj)
        return items

    async def process_bulk_chunk(
        self,
        *,
        batch_id: str,
        items: list[dict[str, Any]],
        subject: str,
        html_body: str | None = None,
        text_body: str | None = None,
        sender: str | None = None,
        smtp_id: str | None = None,
        provider: str | None = None,
        reply_to: str | None = None,
        callback: dict[str, Any] | None = None,
        max_retries: int = 3,
    ) -> dict[str, Any]:
        """Met en file individuellement chaque destinataire d'un chunk (isolation totale des erreurs)."""
        enqueued = 0
        log_ids: list[str] = []
        for item in items or []:
            to_addr = str(item.get("to") or "").strip()
            if not to_addr:
                continue
            vars_map = dict(item.get("variables") or {})
            vars_map.setdefault("email", to_addr)
            item_subject = self._render_template_vars(item.get("subject") or subject, vars_map) or subject
            item_text = self._render_template_vars(
                item.get("text_body") if item.get("text_body") is not None else text_body,
                vars_map,
            )
            item_html = self._render_template_vars(
                item.get("html_body") if item.get("html_body") is not None else html_body,
                vars_map,
            )
            item_cb = item.get("callback") or callback
            if isinstance(item_cb, dict) and item_cb.get("module") and item_cb.get("action"):
                ctx = dict(item_cb.get("context") or {})
                ctx.setdefault("batch_id", batch_id)
                ctx.setdefault("recipient", to_addr)
                item_cb = {
                    "module": item_cb["module"],
                    "action": item_cb["action"],
                    "context": ctx,
                }

            res = await self.enqueue_mail(
                to=to_addr,
                subject=item_subject,
                html_body=item_html,
                text_body=item_text,
                sender=sender,
                smtp_id=smtp_id,
                provider=provider,
                reply_to=reply_to,
                callback=item_cb,
                max_retries=max_retries,
                batch_id=batch_id,
            )
            if res.get("success") and res.get("log_id"):
                enqueued += 1
                log_ids.append(res["log_id"])

        return {"success": True, "batch_id": batch_id, "enqueued": enqueued, "log_ids": log_ids}

    async def enqueue_bulk_mail(
        self,
        recipients: Any,
        subject: str,
        *,
        html_body: str | None = None,
        text_body: str | None = None,
        sender: str | None = None,
        smtp_id: str | None = None,
        provider: str | None = None,
        reply_to: str | None = None,
        callback: dict[str, Any] | None = None,
        max_retries: int = 3,
        chunk_size: int = 100,
    ) -> dict[str, Any]:
        """
        Planifie un envoi groupé d'e-mails individuels (1 e-mail / destinataire, isolation complète).
        - Petits lots (<= chunk_size) : mise en file Outbox immédiate de chaque e-mail.
        - Gros lots (> chunk_size) : découpage en chunks dispatchés dans ``app.task_manager``.
        """
        import uuid as _uuid

        items = self.parse_bulk_recipients(recipients)
        if not items:
            return {"success": False, "error": "Aucun destinataire valide fourni."}

        batch_id = f"batch_{_uuid.uuid4().hex[:12]}"
        size = max(1, min(500, int(chunk_size or 100)))
        chunks = [items[i : i + size] for i in range(0, len(items), size)]

        task_manager = getattr(self.app, "task_manager", None) if self.app else None
        dispatch_fn = getattr(task_manager, "dispatch", None) if task_manager is not None else None
        chunk_task_ids: list[str] = []

        if len(chunks) > 1 and dispatch_fn is not None:
            for chunk in chunks:
                tid = await dispatch_fn(
                    "melodi_mail.process_bulk_chunk",
                    batch_id=batch_id,
                    items=chunk,
                    subject=subject,
                    html_body=html_body,
                    text_body=text_body,
                    sender=sender,
                    smtp_id=smtp_id,
                    provider=provider,
                    reply_to=reply_to,
                    callback=callback,
                    max_retries=max(0, int(max_retries)),
                )
                if tid:
                    chunk_task_ids.append(str(tid))
            return {
                "success": True,
                "queued": True,
                "batch_id": batch_id,
                "total_recipients": len(items),
                "chunks": len(chunks),
                "chunk_task_ids": chunk_task_ids,
                "message": f"Envoi groupé planifié pour {len(items)} destinataire(s) ({len(chunks)} lot(s)).",
            }

        res = await self.process_bulk_chunk(
            batch_id=batch_id,
            items=items,
            subject=subject,
            html_body=html_body,
            text_body=text_body,
            sender=sender,
            smtp_id=smtp_id,
            provider=provider,
            reply_to=reply_to,
            callback=callback,
            max_retries=max_retries,
        )
        return {
            "success": True,
            "queued": True,
            "batch_id": batch_id,
            "total_recipients": len(items),
            "enqueued": res.get("enqueued", 0),
            "log_ids": res.get("log_ids", []),
            "chunks": 1,
            "message": f"{res.get('enqueued', 0)} e-mail(s) mis en file d'attente (lot {batch_id}).",
        }

