import os
os.environ.setdefault('ANTHROPIC_API_KEY', 'synthetic-only')
import unittest
from datetime import datetime, timezone, timedelta
from unittest.mock import patch, Mock
from types import SimpleNamespace
from fastapi.testclient import TestClient
from fastapi import HTTPException
from twilio.request_validator import RequestValidator
import main
import intake

PHONE = '+5500000000000'
SID = 'SM' + 'a' * 32
ACCOUNT = 'AC' + 'b' * 32
ENV = {'MAYA_INBOUND_ENABLED': 'true', 'MAYA_INBOUND_ALLOWED_RECIPIENTS': PHONE,
       'TWILIO_AUTH_TOKEN': 'synthetic-token', 'TWILIO_ACCOUNT_SID': ACCOUNT,
       'TWILIO_WEBHOOK_URL': 'https://maya.example/webhook', 'TWILIO_WHATSAPP_FROM': 'whatsapp:+5511945035921',
       'MAYA_INTERNAL_TOKEN': 'synthetic-internal', 'MAYA_OUTBOUND_ENABLED': 'false', 'MAYA_WEB_CHAT_ENABLED': 'false'}

class IntakeTest(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, ENV); self.env.start()
        self.client = TestClient(main.app)
        self.form = {'From': 'whatsapp:' + PHONE, 'To': ENV['TWILIO_WHATSAPP_FROM'], 'AccountSid': ACCOUNT,
                     'MessageSid': SID, 'Body': 'oi', 'NumMedia': '0'}
    def tearDown(self):
        self.env.stop()
    def post(self, change=None, signed=True):
        form = {**self.form, **(change or {})}
        sig = RequestValidator(ENV['TWILIO_AUTH_TOKEN']).compute_signature(ENV['TWILIO_WEBHOOK_URL'], form)
        return self.client.post('/webhook', data=form, headers={'X-Twilio-Signature': sig} if signed else {})
    def test_signature_account_channel_recipient_and_input_rejected_before_db(self):
        changes = [{'AccountSid': 'AC'+'c'*32}, {'To':'whatsapp:+5511945133651'}, {'From':'whatsapp:+5511000000000'},
                   {'MessageSid':'bad'}, {'NumMedia':'11'}, {'NumMedia':'NaN'}, {'Body':'x'*12001}]
        with patch.object(intake,'append') as append:
            self.assertEqual(self.post(signed=False).status_code,403)
            for change in changes:self.assertIn(self.post(change).status_code,(400,403))
            append.assert_not_called()
    def test_signed_inbound_records_reply_and_never_sends_rest(self):
        with patch.object(intake,'append',return_value={'accepted':True,'status':'ativa'}) as append, patch.object(intake,'get_conversation',return_value={'status':'ativa','messages':[]}), patch.object(intake,'respond',return_value=('Olá! <teste>',None)), patch.object(intake,'is_active',return_value=True), patch.object(main,'get_twilio') as twilio:
            out=self.post();self.assertEqual(out.status_code,200);self.assertIn('&lt;teste&gt;',out.text)
            self.assertEqual(append.call_count,2);twilio.assert_not_called()
    def test_duplicate_or_human_owned_or_closed_suppresses_model_and_reply(self):
        for result in [{'accepted':False,'status':'ativa'},{'accepted':True,'status':'assumida'},{'accepted':True,'status':'encerrada'}]:
            with patch.object(intake,'append',return_value=result), patch.object(intake,'respond') as model:
                out=self.post();self.assertEqual(out.text,'<Response/>');model.assert_not_called()
    def test_takeover_during_generation_suppresses_reply(self):
        with patch.object(intake,'append',side_effect=[{'accepted':True,'status':'ativa'},{'accepted':False,'status':'assumida'}]), patch.object(intake,'get_conversation',return_value={'status':'ativa','messages':[]}), patch.object(intake,'respond',return_value=('reply',None)):
            self.assertEqual(self.post().text,'<Response/>')
    def test_final_takeover_suppresses_reply(self):
        with patch.object(intake,'append',return_value={'accepted':True,'status':'ativa'}), patch.object(intake,'get_conversation',return_value={'status':'ativa','messages':[]}), patch.object(intake,'respond',return_value=('reply',None)), patch.object(intake,'is_active',return_value=False):
            self.assertEqual(self.post().text,'<Response/>')
    def test_captionless_cv_is_saved_and_acknowledged_without_model(self):
        with patch.object(intake,'append',return_value={'accepted':True,'status':'ativa'}) as append, patch.object(intake,'get_conversation',return_value={'status':'ativa','messages':[]}), patch.object(intake,'is_active',return_value=True), patch.object(intake,'public_jobs') as jobs:
            out=self.post({'Body':'','NumMedia':'1','MediaContentType0':'application/pdf'})
            self.assertIn('Recebi seu anexo',out.text);self.assertEqual(append.call_args_list[0].args[2],'[Anexo recebido]')
            self.assertEqual(append.call_args_list[0].args[4][0]['content_type'],'application/pdf');jobs.assert_not_called()
    def test_human_and_stop_pause_atomically_without_model(self):
        for text, pause in [('PESSOA','assumida'),('quero falar com o RH','assumida'),('PARAR','encerrada')]:
            with patch.object(intake,'public_jobs') as jobs:
                reply,actual=intake.respond([],text,[]);self.assertEqual(actual,pause);self.assertTrue(reply);jobs.assert_not_called()
    def test_model_has_no_tools_and_only_supplied_sender_history(self):
        client=Mock();client.messages.create.return_value=SimpleNamespace(content=[SimpleNamespace(type='text',text='Veja a vaga pública.')])
        with patch.object(intake,'_client',client),patch.object(intake,'public_jobs',return_value=[{'cargo':'Cozinha','unidade':'Frêneze'}]):
            intake.respond([{'role':'operator','content':'private operator field'},{'role':'user','content':'cozinha','attachments':[{}]}],'tem vagas?',[])
            kwargs=client.messages.create.call_args.kwargs
            self.assertNotIn('tools',kwargs);self.assertEqual(kwargs['messages'],[{'role':'user','content':'cozinha'},{'role':'user','content':'tem vagas?'}]);self.assertIn('Frêneze',kwargs['system'])
    def test_model_outage_keeps_intake_available(self):
        client=Mock();client.messages.create.side_effect=RuntimeError('down')
        with patch.object(intake,'_client',client),patch.object(intake,'public_jobs',return_value=[]):
            self.assertEqual(intake.respond([],'tem vagas?',[]),(intake.FALLBACK,None))
    def test_operator_requires_taken_conversation_and_recent_verified_inbound(self):
        now=datetime.now(timezone.utc)
        for row in [{'status':'ativa','messages':[]},{'status':'assumida','messages':[]},{'status':'assumida','messages':[{'role':'user','message_sid':SID,'received_at':(now-timedelta(hours=25)).isoformat()}]}]:
            with patch.object(intake,'get_conversation',return_value=row):
                with self.assertRaises(HTTPException):intake.require_operator_reply(PHONE)
        with patch.object(intake,'get_conversation',return_value={'status':'assumida','messages':[{'role':'user','message_sid':SID,'received_at':now.isoformat()}]}):
            intake.require_operator_reply(PHONE)
    def test_unauthorized_send_and_proactive_templates_stay_blocked(self):
        with patch.object(main,'get_twilio') as twilio:
            self.assertEqual(self.client.post('/send',json={'phone':PHONE,'message':'hi'}).status_code,401)
            for extra in [{'interview':True},{'content_sid':'HX'+'f'*32}]:
                out=self.client.post('/send',json={'phone':PHONE,'message':'hi',**extra},headers={'Authorization':'Bearer synthetic-internal'})
                self.assertEqual(out.status_code,423)
            twilio.assert_not_called()
    def test_operator_send_records_only_after_provider_confirmation(self):
        provider=Mock();provider.messages.create.return_value=SimpleNamespace(sid=SID)
        with patch.object(intake,'require_operator_reply'),patch.object(main,'get_twilio',return_value=provider),patch.object(intake,'append') as append:
            out=self.client.post('/send',json={'phone':PHONE,'message':'hi'},headers={'Authorization':'Bearer synthetic-internal'})
            self.assertTrue(out.json()['ok']);append.assert_called_once_with(PHONE,'operator','hi',sid=SID)
            provider.messages.create.side_effect=RuntimeError('failed');append.reset_mock()
            out=self.client.post('/send',json={'phone':PHONE,'message':'hi'},headers={'Authorization':'Bearer synthetic-internal'})
            self.assertFalse(out.json()['ok']);append.assert_not_called()
    def test_database_failure_is_not_silently_successful(self):
        with patch.object(intake,'append',side_effect=RuntimeError('database unavailable')):
            self.assertEqual(self.post().status_code,503)

if __name__ == '__main__':unittest.main()
