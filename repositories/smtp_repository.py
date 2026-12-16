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
    """Journalisation et consultation de l'historique d'envoi."""

    async def create_log(
        self,
        recipient: str,
        subject: str,
        provider: str,
        status: str,
        sender: str | None = None,
        smtp_account_name: str | None = None,
        error_message: str | None = None,
    ) -> MailLogModel:
        async with self.get_session() as session:
            entry = MailLogModel(
                log_id=f"mlog_{uuid.uuid4().hex[:10]}",
                recipient=recipient,
                sender=sender,
                subject=subject,
                provider=provider,
                smtp_account_name=smtp_account_name,
                status=status,
                error_message=error_message,
            )
            session.add(entry)
            await session.commit()
            await session.refresh(entry)
            return entry

    async def get_recent_logs(self, limit: int = 50) -> list[MailLogModel]:
        async with self.get_session() as session:
            stmt = select(MailLogModel).order_by(desc(MailLogModel.created_at)).limit(limit)
            res = await session.execute(stmt)
            return list(res.scalars().all())
