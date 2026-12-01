import os, unittest
from unittest.mock import patch, Mock
os.environ.setdefault("ANTHROPIC_API_KEY", "synthetic-test")
from fastapi.testclient import TestClient
from twilio.request_validator import RequestValidator
import sys
# No model, database or message provider may run during ingress tests.
for name in ["claude_client","conversation","instrumentation","supabase_client"]:
 sys.modules[name]=Mock()
import main
class SecurityTest(unittest.TestCase):
 def setUp(self):
  self.env=patch.dict(os.environ,{"MAYA_INTERNAL_TOKEN":"synthetic-internal","TWILIO_AUTH_TOKEN":"synthetic-twilio","TWILIO_WEBHOOK_URL":"https://maya.example/webhook","MAYA_OUTBOUND_ENABLED":"false"});self.env.start();self.c=TestClient(main.app)
 def tearDown(self):self.env.stop()
 def test_no_secret_no_side_effect(self):
  with patch.object(main.conversation,"append_message") as write,patch.object(main,"get_twilio") as send:
   self.assertEqual(self.c.post("/send",json={"phone":"+5500000000000","message":"test"}).status_code,401);write.assert_not_called();send.assert_not_called()
 def test_bad_signature(self):
  with patch.object(main.conversation,"get_history") as read:
   self.assertEqual(self.c.post("/webhook",data={"From":"whatsapp:+5500000000000","Body":"test"}).status_code,403);read.assert_not_called()
 def test_signed_paused(self):
  data={"From":"whatsapp:+5500000000000","Body":"test"};sig=RequestValidator("synthetic-twilio").compute_signature("https://maya.example/webhook",data)
  with patch.object(main.conversation,"get_history") as read:
   r=self.c.post("/webhook",data=data,headers={"X-Twilio-Signature":sig});self.assertEqual(r.status_code,200);self.assertEqual(r.text,"<Response/>");read.assert_not_called()
 def test_authenticated_outbound_paused(self):
  with patch.object(main.conversation,"append_message") as write,patch.object(main,"get_twilio") as send:
   self.assertEqual(self.c.post("/send",json={"phone":"+5500000000000","message":"test"},headers={"Authorization":"Bearer synthetic-internal"}).status_code,423);write.assert_not_called();send.assert_not_called()
 def test_tampered_signed_body(self):
  sig=RequestValidator("synthetic-twilio").compute_signature("https://maya.example/webhook",{"Body":"original"})
  self.assertEqual(self.c.post("/webhook",data={"Body":"changed"},headers={"X-Twilio-Signature":sig}).status_code,403)
 def test_chat_not_public(self):
  self.assertEqual(self.c.post("/chat",json={"session_id":"test","message":"test"}).status_code,401)
if __name__=="__main__": unittest.main()
