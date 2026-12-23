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
                saved_acc = await svc.smtp_repo.update_account(smtp_id, account_data)
                msg = f"Compte SMTP '{name}' mis à jour"
            else:
                account_data["smtp_id"] = smtp_id
                saved_acc = await svc.smtp_repo.create_account(account_data)
                msg = f"Compte SMTP '{name}' créé avec succès"

            # Enregistrer / mettre à jour dynamiquement le compte comme provider indépendant
            if saved_acc is not None and hasattr(svc, "register_smtp_account_provider"):
                try:
                    await svc.register_smtp_account_provider(saved_acc)
                except Exception:
                    pass
            if getattr(request, "app", None) is not None and hasattr(request.app, "bump_config_version"):
                try:
                    await request.app.bump_config_version()
                except Exception:
                    pass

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
                if hasattr(svc, "unregister_smtp_account_provider"):
                    try:
                        await svc.unregister_smtp_account_provider(smtp_id)
                    except Exception:
                        pass
                if getattr(request, "app", None) is not None and hasattr(request.app, "bump_config_version"):
                    try:
                        await request.app.bump_config_version()
                    except Exception:
                        pass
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
    @require_permission("melodi_mail.mail:send")
    async def send_bulk_email(request: Request, response: Response):
        try:
            svc = MailAPIController._get_service(request)
            body = request.json or {}
            recipients = body.get("recipients")
            if recipients is None:
                recipients = body.get("to")
            subject = (body.get("subject") or "").strip()
            html_body = body.get("html_body")
            text_body = body.get("text_body") or body.get("message") or ""
            sender = (body.get("sender") or "").strip() or None
            smtp_id = (body.get("smtp_id") or "").strip() or None
            provider = (body.get("provider") or "").strip() or None
            reply_to = (body.get("reply_to") or "").strip() or None
            callback = body.get("callback")
            chunk_size = int(body.get("chunk_size") or 100)
            max_retries = int(body.get("max_retries", 3))

            if not subject:
                return response.send_json({"success": False, "error": "Sujet (subject) requis."}, status=400)
            if not text_body and not html_body:
                return response.send_json({"success": False, "error": "Contenu (text_body ou html_body) requis."}, status=400)

            res = await svc.enqueue_bulk_mail(
                recipients=recipients,
                subject=subject,
                html_body=html_body,
                text_body=text_body,
                sender=sender,
                smtp_id=smtp_id,
                provider=provider,
                reply_to=reply_to,
                callback=callback,
                max_retries=max_retries,
                chunk_size=chunk_size,
            )
            status = 200 if res.get("success") else 400
            return response.send_json(res, status=status)
        except Exception as e:
            return response.send_json({"success": False, "error": str(e)}, status=500)

    @staticmethod
    @require_permission("melodi_mail.mail:read")
    async def get_batch_status(request: Request, response: Response):
        try:
            svc = MailAPIController._get_service(request)
            params = getattr(request, "params", None) or {}
            query = getattr(request, "query", None) or {}
            batch_id = str(params.get("batch_id") or query.get("batch_id") or "").strip()
            if not batch_id:
                return response.send_json({"success": False, "error": "batch_id requis."}, status=400)
            summary = await svc.log_repo.get_batch_summary(batch_id)
            return response.send_json({"success": True, "data": summary})
        except Exception as e:
            return response.send_json({"success": False, "error": str(e)}, status=500)

    @staticmethod
    @require_permission("melodi_mail.mail:read")
    async def list_logs(request: Request, response: Response):
        try:
            svc = MailAPIController._get_service(request)
            limit = int(request.query.get("limit") or 50)
            status_filter = (request.query.get("status") or "").strip() or None
            batch_filter = (request.query.get("batch_id") or "").strip() or None
            logs = await svc.log_repo.get_recent_logs(
                limit=limit,
                status=status_filter,
                batch_id=batch_filter,
            )
            data = [
                {
                    "log_id": l.log_id,
                    "batch_id": getattr(l, "batch_id", None),
                    "recipient": l.recipient,
                    "sender": l.sender,
                    "subject": l.subject,
                    "provider": l.provider,
                    "smtp_account_name": l.smtp_account_name,
                    "status": l.status,
                    "failure_reason": getattr(l, "failure_reason", None),
                    "error_message": l.error_message,
                    "task_id": getattr(l, "task_id", None),
                    "retry_count": int(getattr(l, "retry_count", 0) or 0) if isinstance(getattr(l, "retry_count", 0), int) else 0,
                    "max_retries": int(getattr(l, "max_retries", 3) or 3) if isinstance(getattr(l, "max_retries", 3), int) else 3,
                    "callback_module": getattr(l, "callback_module", None),
                    "callback_action": getattr(l, "callback_action", None),
                    "callback_status": getattr(l, "callback_status", None),
                    "callback_error": getattr(l, "callback_error", None),
                    "can_retry": bool(
                        l.status == "failed"
                        and (getattr(l, "text_body", None) or getattr(l, "html_body", None))
                    ),
                    "created_at": l.created_at.isoformat() if getattr(l, "created_at", None) else None,
                }
                for l in logs
            ]
            return response.send_json({"success": True, "data": data})
        except Exception as e:
            return response.send_json({"success": False, "error": str(e), "data": []}, status=500)

    @staticmethod
    @require_permission("melodi_mail.mail:send")
    async def retry_log(request: Request, response: Response):
        """POST /api/melodi_mail/logs/retry — Relance manuellement un e-mail en échec via TaskManager."""
        try:
            svc = MailAPIController._get_service(request)
            body = request.json or {}
            log_id = (body.get("log_id") or request.query.get("log_id") or "").strip()
            if not log_id:
                return response.send_json({"success": False, "error": "log_id requis"}, status=400)
            res = await svc.retry_log(log_id)
            return response.send_json(res, status=200 if res.get("success") else 400)
        except Exception as e:
            return response.send_json({"success": False, "error": str(e)}, status=500)

    # ─── Stratégie Multi-Providers, Tests & Anti-Rebond (melodi_mail) ────

    @staticmethod
    @require_permission("melodi_mail.mail:read")
    async def get_providers(request: Request, response: Response):
        """
        GET /api/melodi_mail/providers
        Retourne tous les providers déclarés (comptes SMTP unitaires + modules tiers),
        leur rang dans la stratégie active, leur état de santé et la configuration de stratégie.
        """
        from modules.melodi_mail.services.email_service_registry import EmailServiceRegistry

        try:
            registry = EmailServiceRegistry.get_instance(request.app)
            strategy = await registry.get_strategy_config()
            enriched = await registry.list_services_enriched()
            active_ids = strategy["ordered_provider_ids"]
            default_id = active_ids[0] if active_ids else await registry.get_default_service_id()

            return response.send_json({
                "success": True,
                "data": {
                    "providers": [s.to_dict() for s in enriched],
                    "active_ids": active_ids,
                    "default_id": default_id,
                    "strategy": strategy,
                },
            })
        except Exception as e:
            return response.send_json({"success": False, "error": str(e)}, status=500)

    @staticmethod
    @require_permission("melodi_mail.mail:write")
    async def toggle_provider(request: Request, response: Response):
        """
        POST /api/melodi_mail/providers/toggle
        Ajoute ou retire un provider de la liste de stratégie.
        """
        from modules.melodi_mail.services.email_service_registry import EmailServiceRegistry

        try:
            data = request.json or {}
            raw_id = (data.get("id") or data.get("provider_id") or "").strip()
            enabled = bool(data.get("enabled", True))
            if not raw_id:
                return response.send_json({"success": False, "error": "Identifiant du fournisseur requis."}, status=400)

            registry = EmailServiceRegistry.get_instance(request.app)
            service_id = registry.normalize_id(raw_id)
            desc = registry.get_service(service_id)
            if not desc:
                return response.send_json({"success": False, "error": f"Fournisseur '{service_id}' introuvable."}, status=404)

            if enabled and desc.extra.get("validation_error"):
                return response.send_json(
                    {"success": False, "error": f"Impossible d'activer '{desc.name}' : {desc.extra['validation_error']}"},
                    status=400,
                )

            strategy = await registry.get_strategy_config()
            active_ids = list(strategy["ordered_provider_ids"])

            if enabled:
                if service_id not in active_ids:
                    active_ids.append(service_id)
            else:
                remaining = [sid for sid in active_ids if sid != service_id]
                if not remaining:
                    return response.send_json(
                        {"success": False, "error": "Au moins un fournisseur doit rester actif dans la stratégie."},
                        status=400,
                    )
                active_ids = remaining

            updated_strategy = await registry.save_strategy_config(active_ids)
            await registry.sync_mail_service(request.app)
            if hasattr(request.app, "bump_config_version"):
                try:
                    await request.app.bump_config_version()
                except Exception:
                    pass

            enriched = await registry.list_services_enriched()
            return response.send_json({
                "success": True,
                "message": f"Fournisseur '{desc.name}' {'ajouté à' if enabled else 'retiré de'} la stratégie.",
                "data": {
                    "providers": [s.to_dict() for s in enriched],
                    "active_ids": updated_strategy["ordered_provider_ids"],
                    "default_id": updated_strategy["ordered_provider_ids"][0] if updated_strategy["ordered_provider_ids"] else None,
                    "strategy": updated_strategy,
                },
            })
        except Exception as e:
            return response.send_json({"success": False, "error": str(e)}, status=500)

    @staticmethod
    @require_permission("melodi_mail.mail:write")
    async def set_default_provider(request: Request, response: Response):
        """
        POST /api/melodi_mail/providers/default
        Place un provider en priorité #1 dans la stratégie.
        """
        from modules.melodi_mail.services.email_service_registry import EmailServiceRegistry

        try:
            data = request.json or {}
            raw_id = (data.get("id") or data.get("provider_id") or "").strip()
            if not raw_id:
                return response.send_json({"success": False, "error": "Identifiant du fournisseur requis."}, status=400)

            registry = EmailServiceRegistry.get_instance(request.app)
            service_id = registry.normalize_id(raw_id)
            desc = registry.get_service(service_id)
            if not desc:
                return response.send_json({"success": False, "error": f"Fournisseur '{service_id}' introuvable."}, status=404)

            strategy = await registry.get_strategy_config()
            ordered = [service_id] + [sid for sid in strategy["ordered_provider_ids"] if sid != service_id]
            updated_strategy = await registry.save_strategy_config(ordered)
            await registry.sync_mail_service(request.app)
            if hasattr(request.app, "bump_config_version"):
                try:
                    await request.app.bump_config_version()
                except Exception:
                    pass

            enriched = await registry.list_services_enriched()
            return response.send_json({
                "success": True,
                "message": f"Fournisseur '{desc.name}' placé en priorité #1.",
                "data": {
                    "providers": [s.to_dict() for s in enriched],
                    "active_ids": updated_strategy["ordered_provider_ids"],
                    "default_id": service_id,
                    "strategy": updated_strategy,
                },
            })
        except Exception as e:
            return response.send_json({"success": False, "error": str(e)}, status=500)

    @staticmethod
    @require_permission("melodi_mail.mail:write")
    async def save_strategy(request: Request, response: Response):
        """
        POST /api/melodi_mail/strategy
        Enregistre la liste ordonnée des providers, le mode de stratégie et le check DNS/MX.
        """
        from modules.melodi_mail.engine.enums import MailStrategyMode
        from modules.melodi_mail.services.email_service_registry import EmailServiceRegistry

        try:
            data = request.json or {}
            raw_ids = data.get("ordered_provider_ids")
            if raw_ids is None:
                raw_ids = data.get("provider_order") or data.get("active_ids")

            if not isinstance(raw_ids, list) or len(raw_ids) == 0:
                return response.send_json(
                    {"success": False, "error": "Veuillez sélectionner au moins un fournisseur d'e-mails dans la stratégie."},
                    status=400,
                )

            registry = EmailServiceRegistry.get_instance(request.app)
            validated_ids: list[str] = []
            seen: set[str] = set()
            for raw_id in raw_ids:
                sid = registry.normalize_id(str(raw_id))
                if not sid or sid in seen:
                    continue
                desc = registry.get_service(sid)
                if not desc:
                    return response.send_json(
                        {"success": False, "error": f"Fournisseur d'e-mails '{sid}' introuvable."},
                        status=404,
                    )
                if desc.extra.get("validation_error"):
                    return response.send_json(
                        {"success": False, "error": f"Fournisseur '{desc.name}' invalide : {desc.extra['validation_error']}"},
                        status=400,
                    )
                seen.add(sid)
                validated_ids.append(sid)

            previous = await registry.get_strategy_config()
            mode_val = data.get("mode")
            if mode_val is not None:
                mode_val = MailStrategyMode.from_str(str(mode_val)).value
            check_dns_mx = data.get("check_dns_mx")
            if check_dns_mx is not None:
                check_dns_mx = bool(check_dns_mx)

            updated_strategy = await registry.save_strategy_config(
                validated_ids,
                mode=mode_val,
                check_dns_mx=check_dns_mx,
            )
            await registry.sync_mail_service(request.app)

            if hasattr(request.app, "bump_config_version"):
                try:
                    await request.app.bump_config_version()
                except Exception:
                    pass

            tracker = getattr(request.app, "activity_tracker", None)
            if tracker is not None:
                try:
                    await tracker.log(
                        action="melodi_mail.strategy.updated",
                        module="melodi_mail",
                        category="settings",
                        severity="info",
                        outcome="success",
                        request=request,
                        resource_type="email_strategy",
                        resource_id="default",
                        summary=f"Stratégie d'envoi e-mail mise à jour ({updated_strategy['mode']}, {len(validated_ids)} provider(s))",
                        summary_key="melodi_mail.audit_strategy_updated",
                        summary_params={"mode": updated_strategy["mode"], "count": len(validated_ids)},
                        before=previous,
                        after=updated_strategy,
                        immediate=True,
                    )
                except Exception:
                    pass

            enriched = await registry.list_services_enriched()
            return response.send_json({
                "success": True,
                "message": "Stratégie d'envoi d'e-mails enregistrée avec succès.",
                "data": {
                    "providers": [s.to_dict() for s in enriched],
                    "active_ids": updated_strategy["ordered_provider_ids"],
                    "default_id": updated_strategy["ordered_provider_ids"][0],
                    "strategy": updated_strategy,
                },
            })
        except Exception as e:
            return response.send_json({"success": False, "error": str(e)}, status=500)

    @staticmethod
    @require_permission("melodi_mail.mail:send")
    async def test_strategy(request: Request, response: Response):
        """
        POST /api/melodi_mail/strategy/test
        Teste l'envoi via la stratégie complète OU un provider spécifique déclaré (``provider``).
        """
        from modules.melodi_mail.engine.message import MailMessage
        from modules.melodi_mail.services.email_service_registry import EmailServiceRegistry

        try:
            data = request.json or {}
            to_email = (data.get("to") or "").strip()
            if not to_email:
                return response.send_json(
                    {"success": False, "error": "Veuillez indiquer une adresse e-mail destinataire pour le test."},
                    status=400,
                )

            subject = (data.get("subject") or "Test d'envoi — MELODI Mail").strip()
            text_body = (
                data.get("text_body")
                or "Ceci est un e-mail de test envoyé depuis MELODI Mail."
            )
            target_provider = (data.get("provider") or "").strip() or None

            svc = MailAPIController._get_service(request)
            cfg = await svc.get_config()
            sender = (data.get("sender") or cfg.get("default_from") or "noreply@melodi.local").strip()

            registry = EmailServiceRegistry.get_instance(request.app)
            await registry.sync_mail_service(request.app)

            mail_service = getattr(request.app, "mail_service", None)
            if mail_service is None:
                return response.send_json({"success": False, "error": "MailService indisponible."}, status=503)

            msg = MailMessage(subject=subject, sender=sender, to=[to_email], text_body=text_body)
            report = await mail_service.send_with_report(msg, provider=target_provider, raise_on_error=False)
            updated_strategy = await registry.get_strategy_config()
            enriched = await registry.list_services_enriched()

            return response.send_json({
                "success": report.success,
                "message": (
                    f"E-mail de test envoyé avec succès via '{report.used_provider}'."
                    if report.success
                    else (report.error_message or "Échec de l'envoi de test.")
                ),
                "data": {
                    "report": report.to_dict(),
                    "providers": [s.to_dict() for s in enriched],
                    "active_ids": updated_strategy["ordered_provider_ids"],
                    "default_id": updated_strategy["ordered_provider_ids"][0] if updated_strategy["ordered_provider_ids"] else None,
                    "strategy": updated_strategy,
                },
            })
        except Exception as e:
            return response.send_json({"success": False, "error": str(e)}, status=500)

    @staticmethod
    @require_permission("melodi_mail.mail:read")
    async def list_suppressions(request: Request, response: Response):
        """GET /api/melodi_mail/suppressions — Liste les adresses bloquées anti-rebond."""
        from modules.melodi_mail.services.email_deliverability_service import MailDeliverabilityService

        try:
            module = getattr(request, "module", None) or request.app.module_manager.modules.get("melodi_mail")
            svc = MailDeliverabilityService(module)
            items = await svc.list_suppressions(limit=100)
            return response.send_json({"success": True, "data": items})
        except Exception as e:
            return response.send_json({"success": False, "error": str(e), "data": []}, status=500)

    @staticmethod
    @require_permission("melodi_mail.mail:write")
    async def remove_suppression(request: Request, response: Response):
        """POST /api/melodi_mail/suppressions/remove — Débloque une adresse de la liste anti-rebond."""
        from modules.melodi_mail.services.email_deliverability_service import MailDeliverabilityService

        try:
            data = request.json or {}
            email = (data.get("email") or "").strip()
            if not email:
                return response.send_json({"success": False, "error": "Adresse e-mail requise."}, status=400)
            module = getattr(request, "module", None) or request.app.module_manager.modules.get("melodi_mail")
            svc = MailDeliverabilityService(module)
            await svc.clear_suppression(email)
            items = await svc.list_suppressions(limit=100)
            return response.send_json({
                "success": True,
                "message": f"L'adresse '{email}' a été retirée de la liste anti-rebond.",
                "data": items,
            })
        except Exception as e:
            return response.send_json({"success": False, "error": str(e)}, status=500)
