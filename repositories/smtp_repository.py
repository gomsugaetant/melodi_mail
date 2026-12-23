from __future__ import annotations

import uuid
from datetime import datetime
from sqlalchemy import select, desc
from core.db.repository import Repository
from modules.melodi_mail.models.smtp_model import SmtpAccountModel, MailLogModel


class SmtpRepository(Repository):
    """Gestion CRUD et rotation des comptes SMTP."""

    async def get_all_accounts(self) -> list[SmtpAccountModel]:
        async with self.get_session() as session:
            stmt = select(SmtpAccountModel).order_by(SmtpAccountModel.created_at)
            res = await session.execute(stmt)
            return list(res.scalars().all())

    async def get_account_by_id(self, smtp_id: str) -> SmtpAccountModel | None:
        async with self.get_session() as session:
            stmt = select(SmtpAccountModel).filter_by(smtp_id=smtp_id)
            res = await session.execute(stmt)
            return res.scalars().first()

    async def get_account_with_reset(self, smtp_id: str) -> SmtpAccountModel | None:
        """Retourne un compte SMTP en réinitialisant son compteur si le mois a changé."""
        current_month = datetime.now().strftime("%Y-%m")
        async with self.get_session() as session:
            stmt = select(SmtpAccountModel).filter_by(smtp_id=smtp_id)
            res = await session.execute(stmt)
            acc = res.scalars().first()
            if not acc:
                return None
            if acc.last_reset_month != current_month:
                acc.last_reset_month = current_month
                acc.sent_this_month = 0
                session.add(acc)
                await session.commit()
                await session.refresh(acc)
            return acc

    async def create_account(self, data: dict) -> SmtpAccountModel:
        async with self.get_session() as session:
            acc = SmtpAccountModel(**data)
            if not acc.smtp_id:
                acc.smtp_id = f"smtp_{uuid.uuid4().hex[:8]}"
            if not acc.last_reset_month:
                acc.last_reset_month = datetime.now().strftime("%Y-%m")
            session.add(acc)
            await session.commit()
            await session.refresh(acc)
            return acc

    async def update_account(self, smtp_id: str, data: dict) -> SmtpAccountModel | None:
        async with self.get_session() as session:
            stmt = select(SmtpAccountModel).filter_by(smtp_id=smtp_id)
            res = await session.execute(stmt)
            acc = res.scalars().first()
            if not acc:
                return None
            for k, v in data.items():
                if hasattr(acc, k) and k != "smtp_id":
                    setattr(acc, k, v)
            await session.commit()
            await session.refresh(acc)
            return acc

    async def delete_account(self, smtp_id: str) -> bool:
        async with self.get_session() as session:
            stmt = select(SmtpAccountModel).filter_by(smtp_id=smtp_id)
            res = await session.execute(stmt)
            acc = res.scalars().first()
            if not acc:
                return False
            await session.delete(acc)
            await session.commit()
            return True

    async def get_available_account(self) -> SmtpAccountModel | None:
        current_month = datetime.now().strftime("%Y-%m")
        async with self.get_session() as session:
            stmt = (
                select(SmtpAccountModel)
                .filter_by(is_active=True)
                .order_by(SmtpAccountModel.created_at)
            )
            res = await session.execute(stmt)
            accounts = list(res.scalars().all())
            for acc in accounts:
                if acc.last_reset_month != current_month:
                    acc.last_reset_month = current_month
                    acc.sent_this_month = 0
                    session.add(acc)
                    await session.commit()
                if acc.sent_this_month < acc.max_per_month:
                    return acc
            return None

    async def increment_sent(self, smtp_id: str) -> None:
        async with self.get_session() as session:
            stmt = select(SmtpAccountModel).filter_by(smtp_id=smtp_id)
            res = await session.execute(stmt)
            acc = res.scalars().first()
            if acc:
                acc.sent_this_month += 1
                await session.commit()


class MailLogRepository(Repository):
    """Journalisation, Outbox asynchrone et consultation de l'historique d'envoi."""

    _schema_verified_engines: set[int] = set()

    async def ensure_schema(self) -> None:
        """Garantit de manière idempotente la présence des colonnes Outbox & Callback sur ml_mail_logs."""
        from sqlalchemy import text

        db = getattr(getattr(self, "module", None), "app", None)
        db = getattr(db, "db", None) if db is not None else getattr(self, "db", None)
        if db is None:
            return
        engine = getattr(db, "engine", None)
        engine_key = id(engine or db)
        if engine_key in MailLogRepository._schema_verified_engines:
            return

        new_cols = [
            ("failure_reason", "VARCHAR(80)"),
            ("batch_id", "VARCHAR(64)"),
            ("task_id", "VARCHAR(120)"),
            ("text_body", "TEXT"),
            ("html_body", "TEXT"),
            ("cc_json", "TEXT"),
            ("bcc_json", "TEXT"),
            ("reply_to", "VARCHAR(255)"),
            ("target_provider", "VARCHAR(120)"),
            ("retry_count", "INTEGER NOT NULL DEFAULT 0"),
            ("max_retries", "INTEGER NOT NULL DEFAULT 3"),
            ("attempts_json", "TEXT"),
            ("callback_module", "VARCHAR(120)"),
            ("callback_action", "VARCHAR(120)"),
            ("callback_context_json", "TEXT"),
            ("callback_status", "VARCHAR(30)"),
            ("callback_error", "TEXT"),
            ("sent_at", "TIMESTAMP"),
        ]
        tbl = MailLogModel.__tablename__
        try:
            async with self.get_session() as session:
                bind = session.get_bind()
                dialect_name = getattr(getattr(bind, "dialect", None), "name", "")
                if dialect_name == "postgresql":
                    for col_name, col_def in new_cols:
                        await session.execute(text(f"ALTER TABLE {tbl} ADD COLUMN IF NOT EXISTS {col_name} {col_def}"))
                    await session.commit()
                elif dialect_name == "sqlite":
                    res = await session.execute(text(f"PRAGMA table_info({tbl})"))
                    existing = {row[1] for row in res.fetchall()}
                    if existing:
                        for col_name, col_def in new_cols:
                            if col_name not in existing:
                                await session.execute(text(f"ALTER TABLE {tbl} ADD COLUMN {col_name} {col_def}"))
                        await session.commit()
            MailLogRepository._schema_verified_engines.add(engine_key)
        except Exception:
            pass

    async def create_log(
        self,
        recipient: str,
        subject: str,
        provider: str,
        status: str,
        sender: str | None = None,
        smtp_account_name: str | None = None,
        error_message: str | None = None,
        **extra_fields,
    ) -> MailLogModel:
        async with self.get_session() as session:
            entry = MailLogModel(
                log_id=extra_fields.pop("log_id", None) or f"mlog_{uuid.uuid4().hex[:10]}",
                recipient=recipient,
                sender=sender,
                subject=subject,
                provider=provider,
                smtp_account_name=smtp_account_name,
                status=status,
                error_message=error_message,
                **{k: v for k, v in extra_fields.items() if hasattr(MailLogModel, k)},
            )
            session.add(entry)
            await session.commit()
            await session.refresh(entry)
            return entry

    async def get_log_by_id(self, log_id: str) -> MailLogModel | None:
        async with self.get_session() as session:
            stmt = select(MailLogModel).filter_by(log_id=log_id)
            res = await session.execute(stmt)
            return res.scalars().first()

    async def update_log(self, log_id: str, **fields) -> MailLogModel | None:
        async with self.get_session() as session:
            stmt = select(MailLogModel).filter_by(log_id=log_id)
            res = await session.execute(stmt)
            entry = res.scalars().first()
            if not entry:
                return None
            for k, v in fields.items():
                if hasattr(entry, k) and k != "log_id":
                    setattr(entry, k, v)
            await session.commit()
            await session.refresh(entry)
            return entry

    async def get_recent_logs(
        self,
        limit: int = 50,
        status: str | None = None,
        batch_id: str | None = None,
    ) -> list[MailLogModel]:
        async with self.get_session() as session:
            stmt = select(MailLogModel)
            if status:
                stmt = stmt.filter_by(status=status)
            if batch_id:
                stmt = stmt.filter_by(batch_id=batch_id)
            stmt = stmt.order_by(desc(MailLogModel.created_at)).limit(limit)
            res = await session.execute(stmt)
            return list(res.scalars().all())

    async def get_batch_summary(self, batch_id: str) -> dict:
        """Retourne les compteurs d'avancement d'un lot d'envoi groupé (batch_id)."""
        from sqlalchemy import func as sa_func

        async with self.get_session() as session:
            stmt = (
                select(MailLogModel.status, sa_func.count(MailLogModel.log_id))
                .where(MailLogModel.batch_id == batch_id)
                .group_by(MailLogModel.status)
            )
            rows = (await session.execute(stmt)).all()

        counts = {"queued": 0, "sending": 0, "retrying": 0, "sent": 0, "failed": 0}
        for st, cnt in rows:
            key = str(st or "").lower()
            if key in counts:
                counts[key] += int(cnt or 0)
        total = sum(counts.values())
        completed = counts["sent"] + counts["failed"]
        progress_pct = round((completed / total) * 100) if total > 0 else 0
        return {
            "batch_id": batch_id,
            "total": total,
            **counts,
            "completed": completed,
            "done": total > 0 and completed >= total,
            "progress_pct": progress_pct,
        }
