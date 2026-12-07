"""Synthetic CV archive tests: no live candidates, provider calls or credentials."""
import hashlib
import os
import sys
import types
import unittest
from unittest.mock import patch
from datetime import datetime, timezone
import httpx

sys.modules.setdefault("supabase_client", types.SimpleNamespace(get_client=lambda: None))
import cv_archive as a

SID = "SM" + "a" * 32
MID = "ME" + "b" * 32
CID = "11111111-1111-4111-8111-111111111111"
PHONE = "+5511000000000"
CHANNEL = "whatsapp:+5511000000001"
ACCOUNT = "AC" + "c" * 32
PDF = b"%PDF-1.4\nsynthetic"

class Bucket:
    def __init__(self):
        self.files = {}
    def upload(self, path, data, file_options):
        if path in self.files:
            raise RuntimeError("already exists")
        self.files[path] = data
    def download(self, path):
        return self.files[path]

class DB:
    def __init__(self, candidate=None):
        self.bucket = Bucket()
        self.storage = types.SimpleNamespace(from_=lambda name: self.bucket)
        self.candidate = candidate
    def rpc(self, name, params):
        return types.SimpleNamespace(execute=lambda: types.SimpleNamespace(data=self.candidate))

class CVArchiveTests(unittest.TestCase):
    def test_formats_and_redirect_fence(self):
        self.assertTrue(a.valid_bytes(PDF, "application/pdf"))
        self.assertFalse(a.valid_bytes(b"not pdf", "application/pdf"))
        self.assertFalse(a.valid_bytes(PDF, "text/html"))
        self.assertTrue(a.cdn_allowed("https://mms.twiliocdn.com/signed"))
        self.assertFalse(a.cdn_allowed("https://twiliocdn.com.evil.test/signed"))
        self.assertFalse(a.cdn_allowed("http://mms.twiliocdn.com/signed"))
        self.assertFalse(a.cdn_allowed("https://user:pass@mms.twiliocdn.com/signed"))

    def test_archive_retries_are_immutable(self):
        b = Bucket()
        a.persist(b, "path", PDF, "application/pdf")
        a.persist(b, "path", PDF, "application/pdf")
        with self.assertRaises(RuntimeError):
            a.persist(b, "path", PDF+b"x", "application/pdf")
        self.assertEqual(b.files["path"], PDF)

    def test_archive_validates_sender_and_does_not_forward_credentials(self):
        requests = []
        def handler(req):
            requests.append(req)
            if req.url.host == "mms.twiliocdn.com":
                self.assertNotIn("authorization", req.headers)
                return httpx.Response(200, content=PDF)
            self.assertIn("authorization", req.headers)
            if req.url.path.endswith(SID+".json"):
                return httpx.Response(200,json={"sid":SID,"from":"whatsapp:"+PHONE,"to":CHANNEL,"direction":"inbound","date_sent":"Mon, 07 Dec 2026 18:00:00 +0000"})
            if req.url.path.endswith("/Media.json"):
                return httpx.Response(200,json={"media_list":[{"sid":MID,"content_type":"application/pdf"}],"next_page_uri":None})
            if req.url.path.endswith(MID):
                return httpx.Response(302,headers={"location":"https://mms.twiliocdn.com/synthetic"})
            return httpx.Response(404)
        job={"message_sid":SID,"conversation_id":CID,"phone":PHONE,"expected_count":1,"received_at":datetime.now(timezone.utc).isoformat()}
        sb=DB()
        with patch.dict(os.environ,{"TWILIO_ACCOUNT_SID":ACCOUNT,"TWILIO_AUTH_TOKEN":"synthetic","TWILIO_WHATSAPP_FROM":CHANNEL}), httpx.Client(transport=httpx.MockTransport(handler),follow_redirects=False) as client:
            out=a.process_job(sb,job,client)
            self.assertEqual(out["status"],"archived")
            self.assertEqual(out["files"][0]["sha256"],hashlib.sha256(PDF).hexdigest())
            self.assertEqual(sb.bucket.files[out["files"][0]["storage_path"]],PDF)
            self.assertIsNone(out["suggested_candidate_id"])
            with self.assertRaises(ValueError):
                a.process_job(sb,{**job,"phone":"+5511999999999"},client)

if __name__=="__main__":
    unittest.main()
