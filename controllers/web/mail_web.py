from __future__ import annotations

from core.routing import Request, Response
from core.routing.decorator import require_permission
from core.page_builder import Page, Component
from base.components import admin_layout


class MailWebController:
    """Contrôleur Web SPA pour le module MELODI Mail (/admin/melodi_mail)."""

    @staticmethod
    @require_permission("melodi_mail.mail:read")
    async def index(request: Request, response: Response):
        content = Component(module_name="melodi_mail", name="mail_shell")
        content.add_template("spa/mail_shell.html")
        page = Page("Configuration & Envoi d'E-mails", admin_layout(content))
        return await response.render_page(page)
