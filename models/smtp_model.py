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
    """Journal d'audit & Outbox asynchrone des e-mails envoyés, en file ou échoués."""

    __tablename__ = MailTables.MAIL_LOGS

    log_id = Column(String, primary_key=True)
    recipient = Column(String(500), nullable=False)
    sender = Column(String(255), nullable=True)
    subject = Column(String(500), nullable=False)
    provider = Column(String(80), default="smtp", nullable=False)
    smtp_account_name = Column(String(120), nullable=True)
    status = Column(String(20), default="sent", nullable=False)  # queued | sending | sent | retrying | failed
    failure_reason = Column(String(80), nullable=True)
    error_message = Column(Text, nullable=True)
    batch_id = Column(String(64), nullable=True, index=True)
    task_id = Column(String(120), nullable=True)
    text_body = Column(Text, nullable=True)
    html_body = Column(Text, nullable=True)
    cc_json = Column(Text, nullable=True)
    bcc_json = Column(Text, nullable=True)
    reply_to = Column(String(255), nullable=True)
    target_provider = Column(String(120), nullable=True)
    retry_count = Column(Integer, default=0, nullable=False)
    max_retries = Column(Integer, default=3, nullable=False)
    attempts_json = Column(Text, nullable=True)
    callback_module = Column(String(120), nullable=True)
    callback_action = Column(String(120), nullable=True)
    callback_context_json = Column(Text, nullable=True)
    callback_status = Column(String(30), nullable=True)  # pending | delivered | failed
    callback_error = Column(Text, nullable=True)
    sent_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class MailSuppressionModel(BaseModel):
    """Liste de suppression anti-rebond (adresses confirmées invalides ou inexistantes)."""

    __tablename__ = MailTables.EMAIL_SUPPRESSIONS

    email_normalized = Column(String(255), primary_key=True)
    reason = Column(String(80), default="recipient_mailbox_nonexistent", nullable=False)
    bounce_type = Column(String(20), default="hard", nullable=False)
    bounce_count = Column(Integer, default=1, nullable=False)
    error_message = Column(Text, nullable=True)
    source = Column(String(80), default="mail_service", nullable=False)
    is_active = Column(Boolean, default=True, nullable=False)
    first_seen_at = Column(DateTime(timezone=True), server_default=func.now())
    last_seen_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
