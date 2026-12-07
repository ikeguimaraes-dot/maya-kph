"""Durable, private archival of incoming recruitment documents; no scoring or hiring decisions."""
import hashlib
import logging
import os
import re
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

import httpx
import supabase_client as db

log = logging.getLogger("maya.cv_archive")
SID = re.compile(r"(?:SM|MM)[a-fA-F0-9]{32}")
MEDIA = re.compile(r"ME[a-fA-F0-9]{32}")
UUID = re.compile(r"[a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12}")
PHONE = re.compile(r"\+[1-9][0-9]{7,14}")
MAX_BYTES = 10 * 1024 * 1024  # existing candidate-cvs bucket limit
BUCKET = "candidate-cvs"
TYPES = {
    "application/pdf": "pdf",
    "image/jpeg": "jpg",
    "image/png": "png",
    "application/msword": "doc",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": "docx",
}


class UnsupportedDocument(Exception):
    pass


def valid_bytes(data, mime):
    if not data or len(data) > MAX_BYTES:
        return False
    return {
        "application/pdf": data.startswith(b"%PDF-"),
        "image/jpeg": data.startswith(b"\xff\xd8\xff"),
        "image/png": data.startswith(b"\x89PNG\r\n\x1a\n"),
        "application/msword": data.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"),
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document": data.startswith(b"PK\x03\x04"),
    }.get(mime, False)


def cdn_allowed(location):
    u = urlsplit(location or "")
    host = u.hostname or ""
    return u.scheme == "https" and not u.username and not u.password and u.port in (None, 443) and (
        host == "twiliocdn.com" or host.endswith(".twiliocdn.com")
    )


def read_limited(response):
    response.raise_for_status()
    length = response.headers.get("content-length")
    if length and int(length) > MAX_BYTES:
        raise UnsupportedDocument("size")
    data = bytearray()
    for chunk in response.iter_bytes():
        data.extend(chunk)
        if len(data) > MAX_BYTES:
            raise UnsupportedDocument("size")
    return bytes(data)


def download(client, url, auth):
    with client.stream("GET", url, auth=auth) as r:
        if r.status_code not in (302, 307):
            return read_limited(r)
        location = r.headers.get("location")
        if not cdn_allowed(location):
            raise ValueError("unrecognized media destination")
    # The signed CDN location must never receive Twilio Basic auth.
    with client.stream("GET", location, auth=None) as r:
        return read_limited(r)


def persist(bucket, path, data, mime):
    # Deterministic immutable path: concurrent/retried jobs never overwrite documents.
    try:
        bucket.upload(path, data, file_options={"content-type": mime, "upsert": "false"})
    except Exception:
        # Upload may have succeeded before a network failure or an earlier attempt.
        existing = bucket.download(path)
        if hashlib.sha256(existing).digest() != hashlib.sha256(data).digest():
            raise RuntimeError("archive conflict")


def process_job(sb, job, client):
    sid, conversation, phone = job["message_sid"], job["conversation_id"], job["phone"]
    if not SID.fullmatch(sid) or not UUID.fullmatch(conversation) or not PHONE.fullmatch(phone):
        raise ValueError("invalid archive job")
    account, token = os.environ["TWILIO_ACCOUNT_SID"], os.environ["TWILIO_AUTH_TOKEN"]
    if not re.fullmatch(r"AC[a-fA-F0-9]{32}", account):
        raise ValueError("invalid account")
    channel = os.environ["TWILIO_WHATSAPP_FROM"]
    base = f"https://api.twilio.com/2010-04-01/Accounts/{account}/Messages/{sid}"
    auth = (account, token)
    res = client.get(base + ".json", auth=auth)
    res.raise_for_status()
    message = res.json()
    if (message.get("sid"), message.get("from"), message.get("to"), message.get("direction")) != (
        sid, "whatsapp:" + phone, channel, "inbound"
    ):
        raise ValueError("message outside archive scope")
    res = client.get(base + "/Media.json", params={"PageSize": 100}, auth=auth)
    res.raise_for_status()
    listing = res.json()
    media = listing.get("media_list")
    if not isinstance(media, list) or len(media) != job["expected_count"] or listing.get("next_page_uri"):
        raise RuntimeError("incomplete provider listing")
    bucket = sb.storage.from_(BUCKET)
    files = []
    rejected = 0
    for m in media:
        mid, mime = m.get("sid", ""), m.get("content_type", "")
        if not MEDIA.fullmatch(mid):
            raise ValueError("invalid media identifier")
        if mime not in TYPES:
            rejected += 1
            continue
        try:
            data = download(client, base + "/Media/" + mid, auth)
            if not valid_bytes(data, mime):
                raise UnsupportedDocument("invalid file signature")
            path = f"maya-inbound/{conversation}/{sid}/{mid}.{TYPES[mime]}"
            persist(bucket, path, data, mime)
            files.append({"media_sid": mid, "content_type": mime, "storage_path": path,
                          "size": len(data), "sha256": hashlib.sha256(data).hexdigest(),
                          "received_at": message.get("date_sent") or job["received_at"]})
        except UnsupportedDocument:
            rejected += 1
    # A unique sender match is a suggestion only; a person must verify who owns the CV.
    candidate = sb.rpc("maya_cv_candidate_match", {"p_phone": phone}).execute().data
    return {"files": files, "status": "partial" if rejected else "archived",
            "suggested_candidate_id": candidate if isinstance(candidate, str) and UUID.fullmatch(candidate) else None,
            "last_error": "unsupported_or_oversize" if rejected else None}


def run_batch():
    sb = db.get_client()
    jobs = sb.rpc("claim_maya_cv_archives", {"p_limit": 3}).execute().data or []
    with httpx.Client(timeout=httpx.Timeout(20, connect=5), follow_redirects=False) as client:
        for job in jobs:
            try:
                update = process_job(sb, job, client)
            except Exception as exc:
                # No applicant phone, CV content, or provider URL in logs.
                log.warning("CV archive attempt failed: %s", type(exc).__name__)
                update = {"status": "retry", "last_error": type(exc).__name__[:100],
                          "next_attempt_at": (datetime.now(timezone.utc) + timedelta(minutes=min(60, 2 ** job["attempts"]))).isoformat()}
            update["updated_at"] = datetime.now(timezone.utc).isoformat()
            sb.table("maya_cv_archive").update(update).eq("message_sid", job["message_sid"]).eq("attempts", job["attempts"]).eq("status", "processing").execute()
