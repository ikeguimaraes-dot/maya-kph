"""Fail-closed ingress and egress controls. Never trust forwarded Host for signatures."""
import hmac
import os
from fastapi import HTTPException, Request
from twilio.request_validator import RequestValidator

async def require_internal(request: Request):
    expected = os.environ.get("MAYA_INTERNAL_TOKEN", "")
    supplied = request.headers.get("authorization", "")
    if not expected or not hmac.compare_digest(supplied, "Bearer " + expected):
        raise HTTPException(401, "Unauthorized")

def validate_webhook(request, form):
    signature = request.headers.get("x-twilio-signature", "")
    token = os.environ.get("TWILIO_AUTH_TOKEN", "")
    url = os.environ.get("TWILIO_WEBHOOK_URL", "")
    if not signature or not token or not url or not RequestValidator(token).validate(url, form, signature):
        raise HTTPException(403, "Invalid Twilio signature")

def require_outbound(phone):
    if os.environ.get("MAYA_OUTBOUND_ENABLED") != "true":
        raise HTTPException(423, "Envios bloqueados até aprovação do piloto")
    # During validation, allow ONLY explicitly approved test destinations.
    allowed = {x.strip().removeprefix("whatsapp:") for x in os.environ.get("MAYA_ALLOWED_RECIPIENTS", "").split(",") if x.strip()}
    if phone.strip().removeprefix("whatsapp:") not in allowed:
        raise HTTPException(403, "Destinatário fora da lista aprovada")
