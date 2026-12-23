from __future__ import annotations

from core.tasks.registry import task


def register_mail_tasks(module) -> None:
    """Enregistre les tâches asynchrones melodi_mail dans le TaskRegistry central."""

    @task("melodi_mail.send_queued_email", module="melodi_mail")
    async def send_queued_email_task(log_id: str):
        if getattr(module, "mail_manager", None) is None:
            return {"success": False, "error": "MailManagerService non initialisé."}
        return await module.mail_manager.process_queued_email(log_id)

    @task("melodi_mail.process_bulk_chunk", module="melodi_mail")
    async def process_bulk_chunk_task(
        batch_id: str,
        items: list[dict],
        subject: str,
        html_body: str | None = None,
        text_body: str | None = None,
        sender: str | None = None,
        smtp_id: str | None = None,
        provider: str | None = None,
        reply_to: str | None = None,
        callback: dict | None = None,
        max_retries: int = 3,
    ):
        if getattr(module, "mail_manager", None) is None:
            return {"success": False, "error": "MailManagerService non initialisé."}
        return await module.mail_manager.process_bulk_chunk(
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
