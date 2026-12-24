from __future__ import annotations

from core.db.partitioning import ensure_partitioned_table_pg, is_postgresql_session
from modules.melodi_mail.config import MailTables

MAIL_LOGS_PG_DDL = """
CREATE TABLE IF NOT EXISTS {schema}.{table} (
    log_id VARCHAR NOT NULL,
    recipient VARCHAR(500) NOT NULL,
    sender VARCHAR(255),
    subject VARCHAR(500) NOT NULL,
    provider VARCHAR(80) NOT NULL DEFAULT 'smtp',
    smtp_account_name VARCHAR(120),
    status VARCHAR(20) NOT NULL DEFAULT 'sent',
    failure_reason VARCHAR(80),
    error_message TEXT,
    batch_id VARCHAR(64),
    task_id VARCHAR(120),
    text_body TEXT,
    html_body TEXT,
    cc_json TEXT,
    bcc_json TEXT,
    reply_to VARCHAR(255),
    target_provider VARCHAR(120),
    retry_count INTEGER NOT NULL DEFAULT 0,
    max_retries INTEGER NOT NULL DEFAULT 3,
    attempts_json TEXT,
    callback_module VARCHAR(120),
    callback_action VARCHAR(120),
    callback_context_json TEXT,
    callback_status VARCHAR(30),
    callback_error TEXT,
    sent_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (log_id, created_at)
) PARTITION BY RANGE (created_at)
"""

MAIL_LOGS_PG_INDEXES = [
    "CREATE INDEX IF NOT EXISTS ix_{table}_batch_id ON {schema}.{table} (batch_id)",
    "CREATE INDEX IF NOT EXISTS ix_{table}_status_created ON {schema}.{table} (status, created_at)",
    "CREATE INDEX IF NOT EXISTS ix_{table}_created_at ON {schema}.{table} (created_at)",
]


async def migrate(options: dict) -> bool:
    migration = options.get("migration")
    session = getattr(migration, "current_session", None)
    if not is_postgresql_session(session):
        return True
    await ensure_partitioned_table_pg(
        session,
        MailTables.MAIL_LOGS,
        MAIL_LOGS_PG_DDL,
        index_sqls=MAIL_LOGS_PG_INDEXES,
    )
    return True
