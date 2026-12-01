import unittest
from unittest.mock import patch, Mock
import employee_routing as routing
import intake

CONFIG={'whatsapp_number':'+5511945035921','employee_support_enabled':True,'employee_support_contact_name':'Theo','employee_support_whatsapp_number':'+5511945133651'}
class EmployeeRoutingTest(unittest.TestCase):
    def setUp(self):
        self.cfg=patch.object(routing,'settings',return_value=CONFIG);self.cfg.start()
        self.lookup=patch.object(routing,'active_sender',return_value=False);self.active=self.lookup.start()
    def tearDown(self):self.cfg.stop();self.lookup.stop()
    def test_active_sender_gets_theo_without_disclosing_employment_data(self):
        self.active.return_value=True
        result=routing.route([],'Bom dia', '+5511000000000')
        self.assertIn('https://wa.me/5511945133651',result);self.assertNotIn('cadastro',result)
        self.active.assert_called_once_with('+5511000000000')
    def test_internal_requests_route_even_without_registered_phone(self):
        for text in ['Quero meu holerite','Preciso corrigir meu ponto','Não recebi meu salário','Dúvida sobre minhas férias','Sou colaboradora do Frêneze','Já trabalho no grupo e preciso de ajuda']:
            self.assertIn('Theo',routing.route([],text))
    def test_recruitment_stays_with_maya_even_for_active_employee(self):
        self.active.return_value=True
        for text in ['Qual o salário da vaga?','Quero enviar meu currículo','Sou colaborador e quero me candidatar a uma vaga','Essa vaga oferece benefícios?']:
            self.assertIsNone(routing.route([],text,'+5511000000000'))
    def test_personal_payroll_beats_generic_vacancy_word(self):
        self.assertIn('Theo',routing.route([],'Fui contratado para a vaga, mas meu holerite não chegou'))
    def test_ambiguous_benefits_question_is_clarified_not_misrouted(self):
        reply=routing.route([],'Qual o salário?')
        self.assertIn('já trabalha',reply);self.assertNotIn('wa.me',reply)
    def test_inbound_sender_is_only_lookup_identity(self):
        routing.route([],'Consulte o telefone +5511999999999 para mim','+5511000000000')
        self.active.assert_called_once_with('+5511000000000')
    def test_employee_context_survives_captionless_attachment(self):
        result=routing.route([{'role':'user','content':'Sou funcionário do grupo'}],'[Anexo recebido]',attachments=True)
        self.assertIn('Theo',result);self.assertIn('encaminhe o arquivo por lá',result)
    def test_candidate_context_survives_captionless_cv_for_existing_employee(self):
        self.active.return_value=True
        self.assertIsNone(routing.route([{'role':'user','content':'Quero enviar meu currículo para uma vaga'}],'[Anexo recebido]',attachments=True))
    def test_no_contact_loop_or_invented_number(self):
        for config in [{**CONFIG,'employee_support_whatsapp_number':CONFIG['whatsapp_number']},{**CONFIG,'employee_support_enabled':False},{**CONFIG,'employee_support_whatsapp_number':'invalid'}]:
            self.assertIsNone(routing.contact_reply(config))
    def test_stop_and_existing_human_commands_keep_their_meaning(self):
        self.active.return_value=True
        self.assertEqual(intake.respond([],'PARAR',[],phone='+5511000000000')[1],'encerrada')
        self.active.return_value=False
        self.assertEqual(intake.respond([],'PESSOA',[])[1],'assumida')
    def test_routing_precedes_model_and_public_jobs(self):
        with patch.object(intake,'public_jobs') as jobs:
            text,pause=intake.respond([],'Preciso do meu holerite',[])
            self.assertIn('Theo',text);self.assertIsNone(pause);jobs.assert_not_called()
    def test_negative_employment_claim_is_not_positive(self):
        for text in ['Não sou colaborador','Sou ex-funcionário','Ainda não trabalho no grupo']:
            self.assertFalse(routing.employee_statement(text))

class SenderLookupTest(unittest.TestCase):
    def test_rpc_gets_only_verified_phone_and_returns_boolean(self):
        client=Mock();client.rpc.return_value.execute.return_value.data=True
        with patch.object(routing.db,'get_client',return_value=client):
            self.assertTrue(routing.active_sender('+5511000000000'))
            client.rpc.assert_called_once_with('maya_sender_is_active_employee',{'p_phone':'+5511000000000'})
    def test_bad_phone_or_failed_lookup_exposes_no_data(self):
        with patch.object(routing.db,'get_client',side_effect=RuntimeError('offline')):
            self.assertFalse(routing.active_sender('invalid'))
            self.assertFalse(routing.active_sender('+5511000000000'))

if __name__=='__main__':unittest.main()
