from __future__ import annotations

import uuid
from core.routing import Request, Response
from core.routing.decorator import require_permission
from modules.melodi_mail.services.mail_manager_service import MailManagerService, MultiSmtpMailProvider


class MailAPIController:
    """Contrôleur API REST pour la configuration et l'envoi d'e-mails (melodi_mail)."""

    @staticmethod
    def _get_service(request: Request) -> MailManagerService:
        module = getattr(request, "module", None) or request.app.module_manager.modules.get("melodi_mail")
        if module and getattr(module, "mail_manager", None):
            return module.mail_manager
        return MailManagerService(module)

    @staticmethod
    @require_permission("melodi_mail.mail:read")
    async def get_config(request: Request, response: Response):
        try:
            svc = MailAPIController._get_service(request)
            cfg = await svc.get_config()
            return response.send_json({"success": True, "data": cfg})
        except Exception as e:
            return response.send_json({"success": False, "error": str(e)}, status=500)

    @staticmethod
    @require_permission("melodi_mail.mail:write")
    async def save_config(request: Request, response: Response):
        try:
            svc = MailAPIController._get_service(request)
            body = request.json or {}
            cfg = await svc.save_config(body)
            return response.send_json({"success": True, "message": "Configuration e-mail enregistrée avec succès", "data": cfg})
        except Exception as e:
            return response.send_json({"success": False, "error": str(e)}, status=500)

    @staticmethod
    @require_permission("melodi_mail.mail:read")
    async def list_smtp_accounts(request: Request, response: Response):
        try:
            svc = MailAPIController._get_service(request)
            accounts = await svc.smtp_repo.get_all_accounts()
            data = [
                {
                    "smtp_id": acc.smtp_id,
                    "name": acc.name,
                    "host": acc.host,
                    "port": acc.port,
                    "username": acc.username,
                    "encryption": acc.encryption,
                    "from_email": acc.from_email,
                    "from_name": acc.from_name,
                    "is_active": acc.is_active,
                    "max_per_month": acc.max_per_month,
                    "sent_this_month": acc.sent_this_month,
                    "last_reset_month": acc.last_reset_month,
                    "created_at": acc.created_at.isoformat() if getattr(acc, "created_at", None) else None,
                }
                for acc in accounts
            ]
            return response.send_json({"success": True, "data": data})
        except Exception as e:
            return response.send_json({"success": False, "error": str(e), "data": []}, status=500)

    @staticmethod
    @require_permission("melodi_mail.mail:write")
    async def save_smtp_account(request: Request, response: Response):
        try:
            svc = MailAPIController._get_service(request)
            body = request.json or {}
            smtp_id = (body.get("smtp_id") or "").strip()
            name = (body.get("name") or "").strip()
            host = (body.get("host") or "").strip()
            port = int(body.get("port") or 587)
            username = (body.get("username") or "").strip()
            password = body.get("password")
            encryption = (body.get("encryption") or "tls").strip().lower()
            from_email = (body.get("from_email") or "").strip()
            from_name = (body.get("from_name") or "").strip()
            is_active = bool(body.get("is_active", True))
            max_per_month = int(body.get("max_per_month") or 1000)

            if not name or not host or not from_email:
                return response.send_json({"success": False, "error": "Champs nom, serveur hôte et e-mail expéditeur requis"}, status=400)

            if not smtp_id:
                smtp_id = f"smtp_{uuid.uuid4().hex[:8]}"

            existing = await svc.smtp_repo.get_account_by_id(smtp_id)
            account_data = {
                "name": name,
                "host": host,
                "port": port,
                "username": username,
                "encryption": encryption,
                "from_email": from_email,
                "from_name": from_name,
                "is_active": is_active,
                "max_per_month": max_per_month,
            }
            if password:
                account_data["password"] = password

            if existing:
                await svc.smtp_repo.update_account(smtp_id, account_data)
                msg = f"Compte SMTP '{name}' mis à jour"
            else:
                account_data["smtp_id"] = smtp_id
                await svc.smtp_repo.create_account(account_data)
                msg = f"Compte SMTP '{name}' créé avec succès"

            return response.send_json({"success": True, "message": msg, "data": {"smtp_id": smtp_id}})
        except Exception as e:
            return response.send_json({"success": False, "error": str(e)}, status=500)

    @staticmethod
    @require_permission("melodi_mail.mail:write")
    async def delete_smtp_account(request: Request, response: Response):
        try:
            svc = MailAPIController._get_service(request)
            body = request.json or {}
            smtp_id = (request.params.get("id") or request.query.get("smtp_id") or body.get("smtp_id") or "").strip()
            if not smtp_id:
                return response.send_json({"success": False, "error": "smtp_id requis"}, status=400)

            ok = await svc.smtp_repo.delete_account(smtp_id)
            if ok:
                return response.send_json({"success": True, "message": f"Compte SMTP {smtp_id} supprimé"})
            return response.send_json({"success": False, "error": "Compte introuvable"}, status=404)
        except Exception as e:
            return response.send_json({"success": False, "error": str(e)}, status=500)

    @staticmethod
    @require_permission("melodi_mail.mail:write")
    async def test_smtp_account(request: Request, response: Response):
        try:
            svc = MailAPIController._get_service(request)
            body = request.json or {}
            smtp_id = (body.get("smtp_id") or "").strip()
            if smtp_id:
                acc = await svc.smtp_repo.get_account_by_id(smtp_id)
                if not acc:
                    return response.send_json({"success": False, "error": "Compte SMTP introuvable"}, status=404)
                ok, msg = await MultiSmtpMailProvider.test_account(acc)
                return response.send_json({"success": ok, "message": msg})

            # Test à partir des paramètres saisis directement
            class _TempAcc:
                host = (body.get("host") or "").strip()
                port = int(body.get("port") or 587)
                username = (body.get("username") or "").strip()
                password = body.get("password") or ""
                encryption = (body.get("encryption") or "tls").strip().lower()

            if not _TempAcc.host:
                return response.send_json({"success": False, "error": "Hôte SMTP requis pour tester"}, status=400)

            ok, msg = await MultiSmtpMailProvider.test_account(_TempAcc)
            return response.send_json({"success": ok, "message": msg})
        except Exception as e:
            return response.send_json({"success": False, "error": str(e)}, status=500)

    @staticmethod
    @require_permission("melodi_mail.mail:send")
    async def send_email(request: Request, response: Response):
        try:
            svc = MailAPIController._get_service(request)
            body = request.json or {}
            to = (body.get("to") or "").strip()
            subject = (body.get("subject") or "Test MELODI Mail").strip()
            html_body = body.get("html_body")
            text_body = body.get("text_body") or body.get("message") or ""
            sender = (body.get("sender") or "").strip() or None
            smtp_id = (body.get("smtp_id") or "").strip() or None

            if not to:
                return response.send_json({"success": False, "error": "Destinataire (to) requis"}, status=400)

            res = await svc.send_mail(
                to=to,
                subject=subject,
                html_body=html_body,
                text_body=text_body,
                sender=sender,
                smtp_id=smtp_id,
            )
            status = 200 if res.get("success") else 400
            return response.send_json(res, status=status)
        except Exception as e:
            return response.send_json({"success": False, "error": str(e)}, status=500)

    @staticmethod
    @require_permission("melodi_mail.mail:read")
    async def list_logs(request: Request, response: Response):
        try:
            svc = MailAPIController._get_service(request)
            limit = int(request.query.get("limit") or 50)
            logs = await svc.log_repo.get_recent_logs(limit=limit)
            data = [
                {
                    "log_id": l.log_id,
                    "recipient": l.recipient,
                    "sender": l.sender,
                    "subject": l.subject,
                    "provider": l.provider,
                    "smtp_account_name": l.smtp_account_name,
                    "status": l.status,
                    "error_message": l.error_message,
                    "created_at": l.created_at.isoformat() if getattr(l, "created_at", None) else None,
                }
                for l in logs
            ]
            return response.send_json({"success": True, "data": data})
        except Exception as e:
            return response.send_json({"success": False, "error": str(e), "data": []}, status=500)
