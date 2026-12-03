"""KPH employee routing: exact sender lookup, no employee data in model context."""
import re
import time
import unicodedata
import logging
import supabase_client as db

_cached = None
_expires = 0.0


def normalize(text):
    return ''.join(c for c in unicodedata.normalize('NFKD', text.lower()) if not unicodedata.combining(c)).strip()


def settings():
    global _cached, _expires
    if _cached is not None and time.monotonic() < _expires:
        return _cached
    try:
        rows = db.get_client().table('agent_channel_settings').select('whatsapp_number,employee_support_enabled,employee_support_contact_name,employee_support_whatsapp_number,brands,service_policy').eq('agent', 'maya').limit(1).execute().data
        if rows:
            _cached, _expires = rows[0], time.monotonic() + 60
            return _cached
    except Exception:
        logging.getLogger('maya.routing').warning('Channel settings unavailable')
    return {}


def active_sender(phone):
    if not phone or not re.fullmatch(r'\+55[0-9]{10,11}', phone):
        return False
    try:
        return db.get_client().rpc('maya_sender_is_active_employee', {'p_phone': phone}).execute().data is True
    except Exception:
        logging.getLogger('maya.routing').warning('Employee routing lookup unavailable')
        return False


def recruitment_topic(text):
    return bool(re.search(r'\b(vaga|vagas|curriculo|curriculos|candidatar|candidatura|processo seletivo|entrevista|emprego|empregos|contratando|trabalhar com voces)\b', normalize(text)))


def personal_hr_request(text):
    return bool(re.search(r'\b(holerite|contracheque|espelho de ponto|ajuste de ponto|banco de horas|atestado|meu ponto|minhas ferias|minha ferias|meu salario|meu pagamento|minha folha|meu vale|meus beneficios|meu vale.transporte|minha escala|rescisao|decimo terceiro|13o salario)\b', normalize(text)))


def employee_statement(text):
    value = normalize(text)
    if re.search(r'\b(nao sou|nao trabalho|ainda nao trabalho|ex.colaborador|ex.funcionario)\b', value):
        return False
    return bool(re.search(r'\b(sou (?:um |uma )?(?:colaborador|colaboradora|funcionario|funcionaria)|ja trabalho|trabalho (?:no|na|para o|para a)|sou da equipe|ja fui contratado|ja fui contratada)\b', value))


def contact_reply(config, attachments=False):
    number = config.get('employee_support_whatsapp_number') or ''
    if not config.get('employee_support_enabled') or not re.fullmatch(r'\+[1-9][0-9]{7,14}', number) or number == config.get('whatsapp_number'):
        return None
    name = config.get('employee_support_contact_name') or 'Theo'
    prefix = 'Recebi seu anexo aqui. Para enviar ao atendimento interno, abra o contato abaixo e encaminhe o arquivo por lá.\n\n' if attachments else ''
    return (prefix + f'Para dúvidas e solicitações de colaboradores, fale com {name}, nosso assistente de RH interno.\n\n'
            f'WhatsApp: {number}\nhttps://wa.me/{number[1:]}\n\n'
            'Abra o link e envie sua mensagem para continuar o atendimento. Eu sigo por aqui para vagas, currículos e processos seletivos.')


def route(history, text, phone=None, attachments=False):
    own_hr = personal_hr_request(text)
    # A current employee may also apply for a vacancy: explicit recruitment stays here.
    if recruitment_topic(text) and not own_hr:
        return None
    context = next((m.get('content', '') for m in reversed(history[-8:]) if m.get('role') == 'user' and isinstance(m.get('content'), str) and (personal_hr_request(m['content']) or employee_statement(m['content']) or recruitment_topic(m['content']))), '')
    if recruitment_topic(context) and not own_hr and not employee_statement(text):
        return None
    known_context = bool(context and not recruitment_topic(context) and (personal_hr_request(context) or employee_statement(context)))
    if own_hr or employee_statement(text) or known_context or active_sender(phone):
        config = settings()
        reply = contact_reply(config, attachments)
        if reply:
            return reply
        if config.get('employee_support_enabled') is False:
            return None
        return 'Não consegui consultar o contato do atendimento interno agora. Tente novamente em instantes ou escreva PESSOA para pedir apoio ao RH.'
    if re.search(r'\b(salario|ferias|beneficios|pagamento|vale.transporte|escala)\b', normalize(text)):
        return 'Você já trabalha no grupo e precisa de atendimento interno, ou quer informações sobre uma vaga?'
    return None
