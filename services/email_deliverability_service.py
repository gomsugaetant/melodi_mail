from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

from sqlalchemy import select

from modules.melodi_mail.engine.enums import MailFailureReason
from core.service import Service
from modules.melodi_mail.models.smtp_model import MailSuppressionModel

logger = logging.getLogger("melodi_mail.deliverability")


class MailDeliverabilityService(Service):
    """
    Gestion de la liste de suppression anti-rebond (``ml_mail_suppressions``)
    intégralement portée par le module ``melodi_mail``.

    - Écoute ``("core", "mail.recipient_invalid")`` pour bloquer automatiquement
      les adresses confirmées invalides ou inexistantes.
    - Enregistre le filter hook ``("core", "mail.before_send")`` afin de bloquer
      les renvois vers ces adresses avant sollicitation des providers.
    """

    _schema_verified_engines: set[int] = set()

    def __init__(self, module=None):
        super().__init__(module)

    def _get_app(self):
        return getattr(self.module, "app", None)

    def _get_db(self):
        app = self._get_app()
        if app is not None and hasattr(app, "db"):
            return app.db
        return getattr(self.module, "db", None)

    @staticmethod
    def normalize_email(email: str | None) -> str:
        return (email or "").strip().lower()

    async def ensure_schema(self) -> None:
        db = self._get_db()
        if db is None:
            return
        engine = getattr(db, "engine", None)
        engine_key = id(engine or db)
        if engine_key in MailDeliverabilityService._schema_verified_engines:
            return

        try:
            if engine is not None and hasattr(engine, "begin"):
                async with engine.begin() as conn:
                    await conn.run_sync(
                        lambda sync_conn: MailSuppressionModel.__table__.create(
                            sync_conn, checkfirst=True
                        )
                    )
            else:
                async with db.get_session() as session:
                    bind = session.get_bind()
                    if bind is not None and hasattr(bind, "begin"):
                        async with bind.begin() as conn:
                            await conn.run_sync(
                                lambda sync_conn: MailSuppressionModel.__table__.create(
                                    sync_conn, checkfirst=True
                                )
                            )
            MailDeliverabilityService._schema_verified_engines.add(engine_key)
        except Exception as exc:
            logger.warning("[MailDeliverabilityService] Échec ensure_schema : %s", exc)

    async def list_suppressions(self, limit: int = 100) -> list[dict[str, Any]]:
        db = self._get_db()
        if db is None:
            return []
        await self.ensure_schema()
        async with db.get_session() as session:
            stmt = (
                select(MailSuppressionModel)
                .filter_by(is_active=True)
                .order_by(MailSuppressionModel.last_seen_at.desc())
                .limit(limit)
            )
            res = await session.execute(stmt)
            rows = list(res.scalars().all())
            return [
                {
                    "email": r.email_normalized,
                    "reason": r.reason,
                    "bounce_type": r.bounce_type,
                    "bounce_count": int(r.bounce_count or 1),
                    "error_message": r.error_message,
                    "source": r.source,
                    "first_seen_at": r.first_seen_at.isoformat() if r.first_seen_at else None,
                    "last_seen_at": r.last_seen_at.isoformat() if r.last_seen_at else None,
                }
                for r in rows
            ]

    async def clear_suppression(self, email: str) -> bool:
        clean = self.normalize_email(email)
        if not clean:
            return False
        db = self._get_db()
        if db is None:
            return False
        await self.ensure_schema()

        removed = False
        async with db.get_session() as session:
            stmt = select(MailSuppressionModel).filter_by(email_normalized=clean)
            res = await session.execute(stmt)
            entry = res.scalars().first()
            if entry is not None and entry.is_active:
                entry.is_active = False
                removed = True
                await session.commit()
        return removed

    async def record_invalid_recipient(
        self,
        recipients: list[str],
        *,
        reason: str = MailFailureReason.RECIPIENT_MAILBOX_NONEXISTENT.value,
        error_message: str | None = None,
        source: str = "mail_service",
    ) -> dict[str, Any]:
        db = self._get_db()
        if db is None or not recipients:
            return {"suppressed": []}

        await self.ensure_schema()
        now = datetime.now()
        clean_emails = [self.normalize_email(e) for e in recipients if self.normalize_email(e) and "@" in self.normalize_email(e)]
        suppressed: list[str] = []
        safe_err = (error_message or reason)[:250]

        async with db.get_session() as session:
            for email in clean_emails:
                stmt = select(MailSuppressionModel).filter_by(email_normalized=email)
                res = await session.execute(stmt)
                entry = res.scalars().first()
                if entry is None:
                    entry = MailSuppressionModel(
                        email_normalized=email,
                        reason=reason,
                        bounce_type="hard",
                        bounce_count=1,
                        error_message=safe_err,
                        source=source,
                        is_active=True,
                        first_seen_at=now,
                        last_seen_at=now,
                    )
                    session.add(entry)
                else:
                    entry.bounce_count = int(entry.bounce_count or 0) + 1
                    entry.reason = reason
                    entry.error_message = safe_err
                    entry.source = source
                    entry.is_active = True
                    entry.last_seen_at = now
                suppressed.append(email)
            await session.commit()

        return {"suppressed": suppressed}

    async def filter_before_send(self, context: dict[str, Any]) -> dict[str, Any]:
        recipients = list(context.get("recipients") or [])
        if not recipients:
            return context
        db = self._get_db()
        if db is None:
            return context

        clean_list = [self.normalize_email(r) for r in recipients if self.normalize_email(r)]
        if not clean_list:
            return context

        try:
            await self.ensure_schema()
            async with db.get_session() as session:
                stmt = select(MailSuppressionModel).where(
                    MailSuppressionModel.email_normalized.in_(clean_list),
                    MailSuppressionModel.is_active == True,  # noqa: E712
                )
                res = await session.execute(stmt)
                blocked_entries = list(res.scalars().all())
                if blocked_entries:
                    blocked_addrs = [b.email_normalized for b in blocked_entries]
                    context["allow"] = False
                    context["blocked_recipients"] = blocked_addrs
                    context["reason"] = MailFailureReason.RECIPIENT_SUPPRESSED.value
                    context["error"] = (
                        f"Envoi bloqué : adresse(s) précédemment marquée(s) invalide(s)/rebond : "
                        f"{', '.join(blocked_addrs)} (motif : {blocked_entries[0].reason})."
                    )
        except Exception as exc:
            logger.debug("[MailDeliverabilityService] Erreur filter_before_send : %s", exc)
        return context

    async def on_recipient_invalid(self, payload: dict[str, Any]) -> None:
        if not isinstance(payload, dict):
            return
        recipients = list(payload.get("recipients") or [])
        if not recipients:
            return
        reason = str(payload.get("reason") or MailFailureReason.RECIPIENT_MAILBOX_NONEXISTENT.value)
        error_message = payload.get("error_message")
        source = payload.get("provider_id") or "mail_service"
        await self.record_invalid_recipient(
            recipients,
            reason=reason,
            error_message=error_message,
            source=str(source),
        )
