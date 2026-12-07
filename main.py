import asyncio
import json
import logging
import os
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response, Depends, HTTPException
from security import require_internal, validate_webhook, require_outbound
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from twilio.rest import Client as TwilioClient
from twilio.twiml.messaging_response import MessagingResponse

import claude_client
import conversation
import instrumentation
import intake
import cv_archive
import supabase_client as db

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("maya")

AGENT_NAME = "maya"
TWILIO_FROM = os.environ.get("TWILIO_WHATSAPP_FROM", "whatsapp:+14155238886")

_twilio: TwilioClient | None = None


def get_twilio() -> TwilioClient:
    global _twilio
    if _twilio is None:
        key = os.environ.get("TWILIO_API_KEY_SID")
        secret = os.environ.get("TWILIO_API_KEY_SECRET")
        if key or secret:
            if not key or not secret:
                raise RuntimeError("Twilio API Key incompleta")
            _twilio = TwilioClient(key, secret, account_sid=os.environ["TWILIO_ACCOUNT_SID"])
        else:
            _twilio = TwilioClient(os.environ["TWILIO_ACCOUNT_SID"], os.environ["TWILIO_AUTH_TOKEN"])
    return _twilio


@asynccontextmanager
async def lifespan(app: FastAPI):
    log.info("Maya iniciando...")
    async def interview_queue_loop():
        import httpx
        while True:
            if os.environ.get("RECRUITMENT_WORKER_ENABLED") == "true":
                try:
                    async with httpx.AsyncClient(timeout=125) as client:
                        await client.post("https://kph-os-pessoas.vercel.app/api/webhooks/recruitment-worker",
                            headers={"Authorization": "Bearer " + os.environ.get("MAYA_INTERNAL_TOKEN", "")})
                except Exception:
                    log.warning("Interview worker unavailable; durable queue retained")
            await asyncio.sleep(30)
    async def cv_archive_loop():
        while True:
            try:
                await asyncio.to_thread(cv_archive.run_batch)
            except Exception as exc:
                log.warning("CV archive worker unavailable: %s", type(exc).__name__)
            await asyncio.sleep(30)
    archive_worker=asyncio.create_task(cv_archive_loop())
    worker=asyncio.create_task(interview_queue_loop())
    try:
        yield
    finally:
        archive_worker.cancel()
        worker.cancel()
        await asyncio.gather(archive_worker, worker, return_exceptions=True)
    log.info("Maya encerrando.")


app = FastAPI(title="Maya — Agente R&S KPH", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "https://kph-os.vercel.app",
        "https://kph-os-pessoas.vercel.app",
        "http://localhost:3000",
        "http://localhost:3002",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class ChatRequest(BaseModel):
    session_id: str   # ex: "web_founder_uuid"
    message: str


class ChatResponse(BaseModel):
    reply: str
    session_id: str


class SendRequest(BaseModel):
    interview: bool = False                 # scoped PIPOU queue owns its transcript
    phone: str                              # "+5511..." ou "whatsapp:+55..."
    message: str                            # texto para histórico (e freeform quando sem content_sid)
    operator_name: str = "Operador"
    content_sid: str | None = None          # HX... template aprovado pela Meta
    content_variables: dict | None = None  # {"1": "João"} — variáveis do template
    status_callback: str | None = None     # URL para Twilio enviar delivery status


class SendResponse(BaseModel):
    ok: bool
    message_sid: str | None = None
    error: str | None = None


@app.get("/health")
async def health():
    return {"status": "ok", "agent": "maya", "inbound_enabled": intake.inbound_enabled()}


@app.post("/send", response_model=SendResponse)
async def send_operator(req: SendRequest, _auth=Depends(require_internal)):
    phone = req.phone.removeprefix("whatsapp:").strip()
    if not req.message.strip() or len(req.message) > 12000:
        raise HTTPException(400, "Mensagem inválida")
    if req.interview or req.content_sid:
        require_outbound(req.phone)
    else:
        intake.require_operator_reply(phone)
    """Operador injeta mensagem — salva no histórico e envia via Twilio WhatsApp."""
    phone = req.phone.replace("whatsapp:", "").strip()
    wa_to = f"whatsapp:{phone}"

    # 3. Envia via Twilio — modo template (proativo) ou freeform (janela ativa)
    try:
        if req.content_sid:
            kwargs: dict = dict(
                from_=TWILIO_FROM,
                to=wa_to,
                content_sid=req.content_sid,
                content_variables=json.dumps(req.content_variables or {}),
            )
        else:
            kwargs = dict(from_=TWILIO_FROM, to=wa_to, body=req.message)

        if req.status_callback:
            kwargs["status_callback"] = req.status_callback

        msg = get_twilio().messages.create(**kwargs)
        log.info("Twilio send confirmed")
    except Exception as e:
        log.error("Twilio send failed (%s)", type(e).__name__)
        return SendResponse(ok=False, error="Provider send failed")

    if not req.interview:
        try:
            intake.append(phone, "operator", req.message, sid=msg.sid)
        except Exception:
            # The provider already accepted it: do not invite a duplicate retry.
            log.error("Operator message sent; history reconciliation required")
    return SendResponse(ok=True, message_sid=msg.sid)


@app.post("/chat", response_model=ChatResponse)
async def chat(req: ChatRequest, _auth=Depends(require_internal)):
    if os.environ.get("MAYA_WEB_CHAT_ENABLED") != "true":
        raise HTTPException(503, "Chat temporariamente indisponível até revisão de escopo")
    """Endpoint web para o KPH-OS (sem Twilio). Usa session_id como identificador."""
    session_key = f"web:{req.session_id}"
    log.info("Chat web [%s]: %s", session_key, req.message[:80])

    history = conversation.get_history(session_key)

    t0 = time.monotonic()
    response_text, usage = claude_client.process_message(history, req.message)
    latency_ms = (time.monotonic() - t0) * 1000

    conversation.append_message(session_key, "user", req.message)
    conversation.append_message(session_key, "assistant", response_text)

    intencao = instrumentation.detectar_intencao(req.message)
    metrics = instrumentation.log_turn(
        phone=session_key,
        input_tokens=usage["input_tokens"],
        output_tokens=usage["output_tokens"],
        latency_ms=latency_ms,
        intencao=intencao,
    )

    asyncio.create_task(
        asyncio.to_thread(db.save_metric, {
            "agent": "maya",
            "phone_last4": req.session_id[-4:],
            **metrics,
        })
    )

    return ChatResponse(reply=response_text, session_id=req.session_id)


@app.post("/webhook")
async def webhook(request: Request):
    form = await request.form()
    validate_webhook(request, form)
    if intake.inbound_enabled():
        phone, sid, text, attachments = intake.validate_event(form)
        empty = Response(content="<Response/>", media_type="application/xml")
        if not text:
            return empty
        try:
            recorded = await asyncio.to_thread(intake.append, phone, "user", text, sid, attachments)
            if not recorded.get("accepted") or recorded.get("status") != "ativa":
                return empty
            row = await asyncio.to_thread(intake.get_conversation, phone)
            if row.get("status") != "ativa":
                return empty
            history = [m for m in row.get("messages", []) if not (m.get("role") == "user" and m.get("message_sid") == sid)]
            reply, pause = await asyncio.to_thread(intake.respond, history, text, attachments, phone)
            saved = await asyncio.to_thread(intake.append, phone, "assistant", reply, sid, None, pause)
            if not saved.get("accepted"):
                return empty
            # Recheck operator takeover after model/DB latency.
            if not pause and not await asyncio.to_thread(intake.is_active, phone):
                return empty
            result = MessagingResponse()
            result.message(reply)
            return Response(content=str(result), media_type="application/xml")
        except Exception:
            log.exception("Maya intake failed")
            raise HTTPException(503, "Atendimento temporariamente indisponível")
    # No candidate contact or data writes until approved end-to-end validation.
    if os.environ.get("MAYA_OUTBOUND_ENABLED") != "true":
        return Response(content="<Response/>", media_type="application/xml")
    telefone = str(form.get("From", ""))
    require_outbound(telefone)
    # Signed events go ONLY to the scoped, durable interview queue. Never fall
    # back to the legacy agent/tools, even when the interview service is down.
    import httpx
    async with httpx.AsyncClient(timeout=15) as client:
        result = await client.post(
            "https://kph-os-pessoas.vercel.app/api/webhooks/recruitment-inbound",
            headers={"Authorization": "Bearer " + os.environ.get("MAYA_INTERNAL_TOKEN", "")},
            json={"phone": telefone.removeprefix("whatsapp:"),
                  "sid": str(form.get("MessageSid", "")),
                  "text": str(form.get("Body", "")),
                  "media": str(form.get("MediaUrl0", "")) or None})
        if result.status_code != 200:
            raise HTTPException(503, "Interview queue unavailable")
    return Response(content="<Response/>", media_type="application/xml")
