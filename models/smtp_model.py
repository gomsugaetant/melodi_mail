from __future__ import annotations

from sqlalchemy import Column, String, Integer, Boolean, DateTime, Text
from sqlalchemy.sql import func
from core.orm.model import BaseModel
from modules.melodi_mail.config import MailTables


class SmtpAccountModel(BaseModel):
    """Compte SMTP configuré avec suivi de quota mensuel."""

    __tablename__ = MailTables.SMTP_ACCOUNTS

    smtp_id = Column(String, primary_key=True)
    name = Column(String(120), nullable=False)
    host = Column(String(255), nullable=False)
    port = Column(Integer, default=587, nullable=False)
    username = Column(String(255), nullable=True)
    password = Column(String(255), nullable=True)
    encryption = Column(String(20), default="tls", nullable=False)  # none | tls | ssl
    from_email = Column(String(255), nullable=False)
    from_name = Column(String(120), nullable=True)
    is_active = Column(Boolean, default=True, nullable=False)
    max_per_month = Column(Integer, default=1000, nullable=False)
    sent_this_month = Column(Integer, default=0, nullable=False)
    last_reset_month = Column(String(7), nullable=True)  # YYYY-MM

    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class MailLogModel(BaseModel):
    """Journal d'audit des e-mails envoyés ou échoués."""

    __tablename__ = MailTables.MAIL_LOGS

    log_id = Column(String, primary_key=True)
    recipient = Column(String(500), nullable=False)
    sender = Column(String(255), nullable=True)
    subject = Column(String(500), nullable=False)
    provider = Column(String(50), default="smtp", nullable=False)
    smtp_account_name = Column(String(120), nullable=True)
    status = Column(String(20), default="sent", nullable=False)  # sent | failed
    error_message = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
