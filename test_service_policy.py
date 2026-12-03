import pytest
import service_policy as p

@pytest.mark.parametrize('agent', ['maya', 'theo'])
def test_approved_benefits_and_human_hours(agent):
    reply = p.answer(agent, 'Quais benefícios são oferecidos?')
    assert all(x in reply for x in p.BENEFITS)
    assert 'Vale-refeição' not in reply and 'Vale-alimentação' not in reply
    hours = p.answer(agent, 'Qual o horário de atendimento do RH aos sábados?')
    assert '10h00 às 12h00' in hours and '17h00 às 18h00' in hours
    assert p.OWNERS[agent] in hours and 'dias da semana não foram informados' in hours
    assert 'próximo período disponível' in hours

@pytest.mark.parametrize('text', ['Quero cancelar meu convênio', 'TotalPass bloqueado', 'Como incluir dependente no plano de saúde?', 'Preciso do meu vale-transporte'])
def test_personal_requests_continue_to_case_handling(text):
    assert p.answer('theo', text) is None

def test_active_brands_and_owners():
    assert p.BRANDS == ['Meet', 'Madonna', 'Frêneze', 'Match', 'HOS']
    reply = p.answer('theo', 'Quais marcas são atendidas?')
    assert all(b in reply for b in p.BRANDS)
    assert 'Pipokaê' not in reply and 'Levvai' not in reply
    assert all(owner in p.answer('theo', 'Quem é responsável pelo atendimento?') for owner in p.OWNERS.values())

def test_context_does_not_invent_sla_and_respects_existing_identification():
    context = p.context('theo')
    assert 'não repita a mesma mensagem' in context
    assert 'não comprovam identidade' in context
    assert 'Não presuma dias da semana' in context
    assert p.policy({})['service_days'] is None

def test_candidate_gets_approved_benefits_but_employee_keeps_theo_routing(monkeypatch):
    import intake, employee_routing
    monkeypatch.setattr(employee_routing, 'settings', lambda: {})
    monkeypatch.setattr(employee_routing, 'route', lambda *a: 'Você já trabalha no grupo ou quer uma vaga?')
    reply, pause = intake.respond([], 'Quais benefícios?', [])
    assert 'TotalPass' in reply and pause is None
    monkeypatch.setattr(employee_routing, 'route', lambda *a: 'Fale com Theo: https://wa.me/5511945133651')
    reply, pause = intake.respond([], 'Quais benefícios?', [], phone='+10000000000')
    assert '5511945133651' in reply and 'TotalPass' not in reply

def test_public_jobs_only_promotes_five_active_brands(monkeypatch):
    import intake
    from unittest.mock import Mock
    jobs = Mock(); units = Mock(); client = Mock()
    jobs.select.return_value.eq.return_value.eq.return_value.eq.return_value.eq.return_value.limit.return_value.execute.return_value.data = [
        {'id':'job1','unit_id':'u1','cargo':'Cozinha'}, {'id':'job2','unit_id':'u2','cargo':'Cozinha'}]
    units.select.return_value.in_.return_value.execute.return_value.data = [
        {'id':'u1','name':'Frêneze Centro','brands':{'name':'Frêneze'}},
        {'id':'u2','name':'Pipokaê','brands':{'name':'Pipokaê'}}]
    client.table.side_effect = lambda table: jobs if table == 'job_openings' else units
    monkeypatch.setattr(intake.db, 'get_client', lambda: client)
    result = intake.public_jobs()
    assert len(result) == 1 and result[0]['unidade'] == 'Frêneze Centro'
