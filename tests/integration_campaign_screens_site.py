"""The campaign screens over HTTP on a site without a Hub: template and flow match, drafts, list, attention, done, tickets, send again.

Run like integration_campaign_flows_site.py. Every call goes through the real endpoint with a real user's key."""
import json
import secrets
import sys
import threading
from unittest.mock import patch
from wsgiref.simple_server import WSGIRequestHandler, make_server

import requests
from campaign_flow_site import (ACCOUNT, BODY, HUB, MANAGER, RUN, RUNNER, SERIAL, TEMPLATES, campaign, choose, delivered, fixtures, flow, flows, frappe,
                                numbers, outcome, pass_time, patches, plain, run_of, settle, tap, whatsapp, write)
from frappe.utils.password import set_encrypted_password

STAFF, OUTSIDER = 'screens-staff@example.invalid', 'screens-outsider@example.invalid'
KEYS, BASE, CONF = {}, [], {}
CLOSED = {  # Every endpoint of the screens: its method and arguments that reach the permission check.
    'flows.service.turn_on': ('POST', {'values': {}}), 'campaign_flows.turn_on': ('POST', {'name': '?', 'values': {}}),
    'campaign_flows.for_template': ('GET', {'channel': '?', 'template_name': 'plain_question', 'language': 'en'}),
    'campaign_flows.configure': ('POST', {'name': '?', 'flow': ''}), 'campaign_drafts.change': ('POST', {'name': '?', 'title': 'Another name'}),
    'campaign_drafts.set_rows': ('POST', {'name': '?', 'rows': [{'phone': '919000000001'}]}), 'campaigns.directory': ('GET', {'sort': 'newest'}),
    'campaign_attention.people': ('GET', {'name': '?'}), 'campaign_attention.done': ('POST', {'name': '?', 'row': 2}),
    'campaign_attention.make_ticket': ('POST', {'name': '?', 'row': 2}), 'campaign_again.send': ('POST', {'name': '?', 'expected': 1})}


class Quiet(WSGIRequestHandler):
    def log_message(self, *args):
        pass


def user(email, *roles):
    if not frappe.db.exists('User', email):
        frappe.get_doc({'doctype': 'User', 'email': email, 'first_name': email.split('@')[0], 'send_welcome_email': 0,
                        'roles': [{'role': role} for role in roles]}).insert()
    key, secret = secrets.token_hex(12), secrets.token_hex(24)
    frappe.db.set_value('User', email, 'api_key', key)
    set_encrypted_password('User', email, secret, 'api_secret')
    KEYS[email] = {'Authorization': f'token {key}:{secret}'}


def serve():
    import frappe.app
    begin, site = frappe.app.init_request, frappe.local.site
    frappe.conf.host_name = 'http://screens.example.invalid'  # The Hub knows the site by one address.
    CONF.update({key: frappe.conf.get(key) for key in ('host_name', 'relay_hub_account', 'relay_hub_url', 'relay_hub_token', 'relay_callback_secret')})

    def started(request):
        begin(request)
        frappe.conf.update(CONF)

    def application(environ, start_response):
        environ['HTTP_X_FRAPPE_SITE_NAME'] = site
        return frappe.app.application(environ, start_response)
    patch.object(frappe.app, 'init_request', started).start()
    server = make_server('127.0.0.1', 0, application, handler_class=Quiet)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    BASE.append(f'http://127.0.0.1:{server.server_port}/api/method/relay_core.')


def call(path, refused=None, actor=RUNNER, status=None, get=False, **values):
    """One request. `refused` is part of the sentence of a refusal, which must be plain text."""
    frappe.db.commit()
    send = {'params': values} if get else {'json': values}
    answer = (requests.get if get else requests.post)(BASE[0] + path, headers=KEYS.get(actor, {}), timeout=60, **send)
    assert answer.status_code == (status or (417 if refused else 200)), (path, answer.status_code, answer.text[-1500:])
    settle()
    frappe.db.commit()
    if answer.status_code == 200:
        return answer.json()['message']
    said = ' '.join(json.loads(row)['message'] for row in json.loads(answer.json().get('_server_messages') or '[]'))
    assert not refused or refused in said, (path, said)
    return said


def read(path, **values):
    return call(path, get=True, **values)


def template(name, *buttons, language='en', body=BODY, status='APPROVED', header=None):
    """A template at WhatsApp, new or changed there."""
    parts = [*([{'type': 'HEADER', 'format': header}] if header else []), body,
             *([{'type': 'BUTTONS', 'buttons': [{'type': 'QUICK_REPLY', 'text': text} for text in buttons]}] if buttons else [])]
    TEMPLATES[:] = [row for row in TEMPLATES if (row['name'], row['language']) != (name, language)]
    TEMPLATES.append({'id': str(100 + next(SERIAL)), 'name': name, 'language': language, 'status': status, 'category': 'UTILITY', 'components': parts})
    frappe.db.delete('Relay WhatsApp Template', {'template_name': name, 'language': language})
    frappe.get_doc({'doctype': 'Relay WhatsApp Template', 'account': ACCOUNT, 'template_id': TEMPLATES[-1]['id'], 'record_key': ACCOUNT + TEMPLATES[-1]['id'],
                    'template_name': name, 'language': language, 'status': status}).db_insert()
    frappe.db.commit()
    return name


def seen(name, channel):
    """The sync keeps WhatsApp's newest copy of the template."""
    from relay_core.campaign_drafts import keep
    for row in TEMPLATES:
        if row['name'] == name:
            keep(row, channel)


def label():
    return 't' + secrets.token_hex(5)


def steps(*buttons):
    """A short flow: every button ends with its own result, `No` asks why."""
    ends = [{'id': f'end_{number}', 'kind': 'end', 'text': f'Thank you for {text}.', 'outcome': text + ' chosen'} for number, text in enumerate(buttons) if text != 'No']
    why = [{'id': 'why', 'kind': 'input', 'text': 'Please tell us why.', 'variable': 'why', 'input_type': 'text', 'timeout': {'after': 1, 'unit': 'hours', 'outcome': 'No reason'}},
           {'id': 'noted', 'kind': 'end', 'text': 'Noted.', 'outcome': 'Not confirmed'}] if 'No' in buttons else []
    targets = {text: 'why' if text == 'No' else f'end_{number}' for number, text in enumerate(buttons)}
    first = {'id': 'answer', 'kind': 'template', 'variable': 'answer', 'choices': [{'label': text, 'next': step} for text, step in targets.items()],
             'timeout': {'after': 4, 'unit': 'hours', 'outcome': 'No answer'}}
    return [first, *ends, *why]


def rows(people):
    return [{'phone': number, 'body:1': 'Person ' + number[-3:], 'body:2': '₹1,000'} for number in people]


MAPPING = {'phone': 'phone', 'fields': {'body:1': 'body:1', 'body:2': 'body:2'}}


def turned_on(channel, name, *buttons, **settings):
    result = call('flows.service.turn_on', values={'title': 'Answers ' + name, 'channel': channel, 'template_name': name, 'language': 'en',
                                                   'nodes': steps(*buttons), 'settings': settings})
    assert (result['saved'], result['on'], result['errors']) == (True, True, []), result
    return result['flow']['name']


def made(channel, name, people=(), **more):
    title = f'Screens {RUN} {next(SERIAL)}'
    result = call('bulk_campaigns.create', title=title, template_name=name, language=more.pop('language', 'en'), channel=channel, **more)
    if people:
        result = call('campaign_drafts.set_rows', name=title, rows=rows(people), mapping=MAPPING)
    return title, result


def start(title, refused=None, **given):
    page = read('bulk_campaigns.read', name=title)
    values = {'check': page['check'], 'expected_recipients': page['counts']['total'] or 1, **given}
    return call('bulk_campaigns.control', refused, name=title, action='start', **values)


def flow_and_template(channel):
    """A flow keeps its template; another template, a missing button or a wrong line never passes silently."""
    name, other = template(label(), 'Yes', 'No'), template(label(), 'Yes', 'No')
    values = {'title': 'Answers', 'channel': channel, 'language': 'en', 'nodes': steps('Yes', 'No')}
    result = call('flows.service.turn_on', values=values)
    assert result['errors'][0]['part'] == 'template', result['errors']
    values['template_name'] = name
    open_line = json.loads(json.dumps(values))
    open_line['nodes'][0]['choices'][1]['next'] = ''
    result = call('flows.service.turn_on', values=open_line)
    assert (result['saved'], result['flow'], [(row['step'], row['part'], row['button']) for row in result['errors']]) == (False, None, [('answer', 'buttons', 'No')]), result
    more = {**values, 'nodes': steps('Yes', 'No', 'Later')}
    result = call('flows.service.turn_on', values=more)
    assert (result['saved'], result['on'], [row['button'] for row in result['errors']]) == (True, False, ['Later']) and result['flow']['state'] == 'Draft', result
    draft = result['flow']['name']
    result = call('flows.service.turn_on', name=draft, values={'nodes': steps('Yes', 'No')})
    assert result['on'] and result['flow']['state'] == 'On' and result['flow']['template']['buttons'] == ['Yes', 'No'], result
    version = result['flow']['published_version']
    empty = steps('Yes', 'No')
    empty[2]['text'] = ''
    result = call('flows.service.turn_on', name=draft, values={'nodes': empty})
    assert (result['saved'], result['errors'][0]['step'], result['errors'][0]['part']) == (False, 'why', 'text'), result
    result = call('flows.service.turn_on', name=draft, values={'nodes': steps('Yes')})
    assert (result['on'], result['errors'][0]['button'], result['flow']['state'], result['flow']['published_version']) == (False, 'No', 'Changed', version), result
    assert frappe.db.get_value('Relay Flow', draft, 'enabled') == 1
    call('flows.service.turn_on', name=draft, values={'nodes': steps('Yes', 'No')})
    title, _ = made(channel, other)
    call('campaign_flows.configure', f'belongs to the message {name}, but this campaign sends {other}', name=title, flow=draft)
    title, page = made(channel, name, numbers(1), usual=1)
    page = read('bulk_campaigns.read', name=title)
    assert page['flow']['flow'] == draft and page['ready'] == {'state': 'ready', 'message': ''}, page['ready']
    frappe.db.set_value('Relay Flow Version', page['flow'] and frappe.db.get_value('Relay Campaign', title, 'flow_version'), 'template_name', other)
    start(title, f'belongs to the message {other}, but this campaign sends {name}')
    assert not HUB.sent or not any(row['name'] == name for row in HUB.sent.values())
    print('PASS a flow belongs to its template: errors stand on their line, a refused change keeps the version in use, a mismatch is never sent')


def languages(channel):
    """The same buttons in another language share the flow; other button texts need their own."""
    name = template(label(), 'Yes', 'No')
    template(name, 'YES', 'no', language='en_US')
    template(name, 'ஆம்', 'இல்லை', language='ta')
    template(name, language='hi')
    used = turned_on(channel, name, 'Yes', 'No')
    found = read('campaign_flows.for_template', channel=channel, template_name=name, language='en_US')
    assert [(row['name'], row['usual'], row['same_language'], row['state']) for row in found['flows']] == [(used, True, False, 'On')], found
    assert [row['label'] for row in found['new']['nodes'][0]['choices']] == ['YES', 'no']
    found = read('campaign_flows.for_template', channel=channel, template_name=name, language='ta')
    assert found['can_flow'] and not found['flows'][0]['usual'], found
    found = read('campaign_flows.for_template', channel=channel, template_name=name, language='hi')
    assert (found['can_flow'], found['new']) == (False, None) and 'no reply buttons' in found['why_not'], found
    title, _ = made(channel, name, language='ta')
    call('campaign_flows.configure', 'has the buttons ஆம், இல்லை, but the flow', name=title, flow=used)
    number, = numbers(1)
    title, _ = made(channel, name, [number], language='en_US', usual=1)
    start(title)
    tap(number, 'YES')
    assert outcome(title, number) == ('Completed', 'Yes chosen')
    print('PASS one flow serves the languages with the same buttons, another set of buttons is refused')


def drafts(channel):
    """Another message, name and customers on the same draft: what fits stays, what does not must be chosen, and an old yes is void."""
    first, second, plain_one = template(label(), 'Yes', 'No'), template(label(), 'yes', 'Not correct'), template(label())
    used, people = turned_on(channel, first, 'Yes', 'No'), numbers(3)
    title, _ = made(channel, first, people, usual=1)
    old = read('bulk_campaigns.read', name=title)
    result = call('campaign_drafts.change', name=title, template_name=second, language='en')
    assert (result['changed']['flow'], result['changed']['customers']) == ('choose', 'kept') and 'Person ' in result['changed']['example']['text'], result['changed']
    following = read('bulk_campaigns.read', name=title)['flow']['next']
    assert (following['flow'], following['unsettled']) == ('', ['Not correct']) and [row['result'] for row in following['before']] == ['Yes chosen', 'Not confirmed'], following
    assert following['values']['nodes'][0]['choices'] == [{'label': 'yes', 'next': 'end_0'}, {'label': 'Not correct', 'next': ''}]
    start(title, '1 button has no next step: Not correct.')
    call('bulk_campaigns.control', '1 button has no next step', name=title, action='schedule', scheduled_at=str(frappe.utils.add_to_date(None, days=1))[:19], check=result['check'], expected_recipients=3)
    refused = call('campaign_flows.turn_on', name=title, values=following['values'], flow=following['flow'])
    assert not refused['on'] and 'campaign' not in refused and refused['errors'][0]['button'] == 'Not correct', refused
    # A flow nobody asked for never stays: one refused when it is published is not saved, and one in use keeps its steps.
    flows_now = lambda: frappe.db.sql('SELECT name, nodes, modified FROM `tabRelay Flow` ORDER BY name')  # noqa: E731
    kept, wrong = flows_now(), {'title': 'Refused', 'nodes': steps('yes', 'Not correct', 'Later')}
    refused = call('campaign_flows.turn_on', name=title, values=wrong)
    assert (refused['saved'], refused['on'], refused['flow'], refused['errors'][0]['button']) == (False, False, None, 'Later') and flows_now() == kept, refused
    page = read('bulk_campaigns.read', name=title)
    assert page['ready']['state'] == 'needs_flow' and page['flow']['next'], page['ready']
    mine, _ = made(channel, first, usual=1)
    refused = call('campaign_flows.turn_on', name=mine, values={'nodes': steps('Yes', 'No', 'Later')}, flow=used)
    assert (refused['saved'], refused['on']) == (False, False) and flows_now() == kept and read('flows.service.read', name=used)['state'] == 'On', refused
    following['values']['nodes'][0]['choices'][1]['next'] = 'why'
    result = call('campaign_flows.turn_on', name=title, values=following['values'], flow=following['flow'], remove_unused=1)
    assert result['on'] and result['flow']['name'] != used and result['campaign']['ready']['state'] == 'ready' and result['campaign']['check_required'], result
    assert frappe.db.get_value('Relay Flow', used, 'template_name') == first
    call('bulk_campaigns.control', 'changed after its first check', name=title, action='start', expected_recipients=3)
    call('bulk_campaigns.control', 'changed after you looked at it', name=title, action='start', check=old['check'], expected_recipients=3)
    start(title, 'now goes to 3 people, not to 2', expected_recipients=2)
    assert not any(HUB.templates(number) for number in people)
    renamed = call('campaign_drafts.change', name=title, title=title + ' new')
    assert (renamed['name'], renamed['title'], renamed['changed']['title']) == (title, title + ' new', True), (renamed['name'], renamed['title'], renamed['changed'], title)
    again, _ = made(channel, first)
    call('campaign_drafts.change', 'already exists', name=again, title=title + ' new')
    fresh = call('bulk_campaigns.create', title=title, template_name=first, language='en', channel=channel)  # The title that was given up.
    assert fresh['title'] == title and fresh['name'] != title, fresh['name']
    start(title)
    assert [HUB.templates(number) for number in people] == [[second]] * 3
    tap(people[0], 'Not correct')
    write(people[0], 'Wrong sum')
    assert outcome(title, people[0]) == ('Completed', 'Not confirmed')
    call('campaign_drafts.change', 'Campaign is Running' if read('bulk_campaigns.read', name=title)['status'] == 'Running' else 'Campaign is Completed', name=title, title='Too late')
    title, _ = made(channel, first, numbers(2), usual=1)
    result = call('campaign_drafts.change', name=title, template_name=plain_one, language='en')
    assert (result['changed']['flow'], result['flow'], result['ready']['state']) == ('removed', None, 'ready'), (result['changed'], result['ready'])
    result = call('campaign_drafts.change', name=title, template_name=first, language='en')
    assert result['changed']['flow'] == 'usual' and result['flow']['flow'] == used, result['changed']
    other_fields = template(label(), 'Yes', 'No', body={'type': 'BODY', 'text': 'Dear {{1}}, {{2}} by {{3}}.'})
    result = call('campaign_drafts.change', name=title, template_name=other_fields, language='en')
    assert result['changed']['customers'] == 'needed' and read('bulk_campaigns.read', name=title)['counts']['total'] == 0, result['changed']
    assert result['ready']['state'] == 'needs_flow'
    page = call('campaign_flows.configure', name=title, flow='')
    assert page['flow'] is None and page['ready']['state'] == 'not_checked', page['ready']
    call('campaign_drafts.change', 'not found', name=title, template_name='no_such_template', language='en')
    print('PASS a draft takes another message, name and list; open buttons, an old check and a wrong count stop the sending')


def to_a_poll(channel):
    """A saved draft becomes a poll and goes out as one; back again it takes its usual answers."""
    name, silent = template(label(), 'Ask me', 'Stop'), template(label())
    used, people = turned_on(channel, name, 'Ask me', 'Stop'), numbers(2)
    title, page = made(channel, name, people, usual=1)
    assert page['flow']['flow'] == used
    result = call('campaign_drafts.change', name=title, poll=1)
    assert (result['changed']['flow'], result['changed']['customers'], result['flow'], result['poll']['buttons']) == ('removed', 'kept', None, ['Ask me', 'Stop']), result
    assert result['ready'] == {'state': 'needs_flow', 'message': 'Set up the poll question and buttons.'} and result['check'] != page['check'], result['ready']
    start(title, 'poll')
    back = call('campaign_drafts.change', name=title, template_name=name, language='en', poll=0)
    assert back['changed']['flow'] == 'usual' and back['flow']['flow'] == used and not back['poll'], back['changed']
    call('campaign_drafts.change', 'needs a template with a quick reply button', name=title, template_name=silent, language='en', poll=1)
    text, _ = made(channel, None, message={'kind': 'text', 'body': 'Hi'})
    call('campaign_drafts.change', 'needs a template with a quick reply button', name=text, poll=1)
    assert call('campaign_drafts.change', name=text, template_name=name, language='en', poll=1)['poll'] is not None
    call('campaign_drafts.change', name=title, template_name=name, language='en', poll=1)
    renamed = call('campaign_drafts.change', name=title, title=title + ' poll')
    assert renamed['poll']['buttons'] == ['Ask me', 'Stop'], 'Another name keeps the poll'
    call('campaign_polls.configure', name=title, poll={'question': 'Which size?', 'options': ['Small', 'Large'], 'opt_in': 'Ask me', 'opt_out': 'Stop'})
    start(title)
    delivered(only=people)
    tap(people[0], 'Ask me')
    choose(people[0], 'Large')
    choose(people[0], 'Confirm')
    results = read('bulk_campaigns.read', name=title)['poll']['results']
    assert [(row['label'], row['confirmed']) for row in results] == [('Small', 0), ('Large', 1)], results
    print('PASS a saved draft becomes a poll and back, and the poll is sent and answered')


def at_whatsapp(channel):
    """Changed, paused, rejected or deleted at WhatsApp: the person hears it before sending, and nothing goes out."""
    name = template(label(), 'Yes', 'No')
    turned_on(channel, name, 'Yes', 'No')
    title, _ = made(channel, name, numbers(1), usual=1)
    for status, sentence in (('PAUSED', 'WhatsApp paused the message'), ('REJECTED', 'WhatsApp rejected the message')):
        template(name, 'Yes', 'No', status=status)
        page = read('bulk_campaigns.read', name=title)
        assert page['ready']['state'] == 'template' and sentence in page['ready']['message'], page['ready']
        start(title, sentence)
    TEMPLATES[:] = [row for row in TEMPLATES if row['name'] != name]
    start(title, 'Template not found')
    template(name, 'Yes', 'No', body={'type': 'BODY', 'text': 'Hello {{1}}, you owe {{2}}.'})
    start(title, 'changed at WhatsApp after this campaign was set up')
    seen(name, channel)
    page = read('bulk_campaigns.read', name=title)
    assert page['template']['changed'] and 'Choose it again' in page['ready']['message'], (page['template'], page['ready'])
    result = call('campaign_drafts.change', name=title, template_name=name, language='en')
    assert (result['changed']['flow'], result['changed']['customers'], result['ready']['state']) == ('kept', 'kept', 'ready'), (result['changed'], result['ready'])
    template(name, 'Yes', 'No', 'Later', body={'type': 'BODY', 'text': 'Hello {{1}}, you owe {{2}}.'})
    result = call('campaign_drafts.change', name=title, template_name=name, language='en')
    assert result['changed']['flow'] == 'choose' and result['flow']['next']['unsettled'] == ['Later'] and result['flow']['next']['flow'], result['flow']
    assert not any(row['name'] == name for row in HUB.sent.values())
    print('PASS a template that is paused, rejected, gone or changed stops the sending with a plain sentence')


def attention(channel):
    """Who needs somebody, with Done, a new answer after Done, the ticket of this answer only, and its permission."""
    name = template(label(), 'Yes', 'No')
    turned_on(channel, name, 'Yes', 'No', colors={'Not confirmed': 'orange', 'Yes chosen': 'green'}, attention={'No answer': True}, late_text='This is closed.')
    yes, no, silent, lost = people = numbers(4)
    title, _ = made(channel, name, people, usual=1)
    assert {row['name']: row['attention'] for row in read('bulk_campaigns.read', name=title)['flow']['results']}.items() >= {
        'Yes chosen': False, 'Not confirmed': True, 'No answer': True, 'Answered late': True, 'Not delivered': True}.items()
    start(title)
    delivered(only=[yes, no, silent])
    delivered('failed', only=[lost])
    tap(yes, 'Yes')
    tap(no, 'No')
    write(no, 'The sum is wrong')
    pass_time(241)
    page = read('campaign_attention.people', name=title)
    assert {row['name']: row['count'] for row in page['groups']} == {'Not confirmed': 1, 'No answer': 1, 'Not delivered': 1} and page['total'] == 3, page
    person = next(row for row in page['groups'] if row['name'] == 'Not confirmed')['items'][0]
    assert (person['destination'], person['note'], person['ticket'], person['done'], person['again']) == (no, 'The sum is wrong', None, None, 'no') and person['contact'], person
    assert next(row for row in page['groups'] if row['kind'] == 'undelivered')['items'][0]['again'] == 'yes'
    listed = lambda: next(row for row in read('campaigns.directory', sort='newest', query=title)['items'])  # noqa: E731
    assert listed()['now'] == {'state': 'attention', 'count': 3}, listed()
    result = call('campaign_attention.done', name=title, row=person['sheet_row'])
    assert result['total'] == 2 and result['person']['done']['by'] == RUNNER and listed()['attention_count'] == 2, result
    user(OTHER, MANAGER)
    twice = call('campaign_attention.done', name=title, row=person['sheet_row'], actor=OTHER)
    assert twice['person']['done'] == result['person']['done'], 'The first name and time stay'
    write(no, 'Thanks')
    assert read('campaign_attention.people', name=title)['total'] == 2, 'A plain thank you changes nothing'
    tap(no, 'Yes')
    late = next(row for row in read('campaign_attention.people', name=title)['groups'] if row['kind'] == 'late')['items'][0]
    assert (late['destination'], late['late_answer'], late['done']) == (no, 'Yes', None), late
    assert call('campaign_attention.done', name=title, row=person['sheet_row'], done=0)['total'] == 3
    tap(yes, 'No')  # Confirmed first, and objects after the end.
    assert {row['name']: row['count'] for row in read('campaign_attention.people', name=title)['groups']} == {
        'No answer': 1, 'Answered late': 2, 'Not delivered': 1}, read('campaign_attention.people', name=title)
    from relay_core import tickets
    foreign = tickets.create('Another matter', [write_old(no)])
    frappe.db.commit()
    row = person['sheet_row']
    found = lambda actor=RUNNER: next(item for item in read('campaign_flow_report.report', name=title, actor=actor)['items'] if item['sheet_row'] == row)  # noqa: E731
    assert found()['ticket'] is None, 'A ticket of another matter is not shown'
    ticket = call('campaign_attention.make_ticket', name=title, row=row)
    assert ticket['made'] and ticket['ticket']['name'] != foreign['name'], ticket
    assert call('campaign_attention.make_ticket', name=title, row=row) == {**ticket, 'made': False} and found()['ticket'] == ticket['ticket']
    with patch('relay_core.campaign_attention.frappe.get_list', return_value=[]):
        assert found()['ticket'] is None, 'A ticket the user may not read is not shown'
    call('campaign_attention.make_ticket', 'no chat with this person yet', name=title, row=next(
        item for item in read('campaign_flow_report.report', name=title)['items'] if item['destination'] == lost)['sheet_row'])
    for item in read('campaign_flow_report.report', name=title)['items']:
        call('campaign_attention.done', name=title, row=item['sheet_row'])
    assert read('campaign_attention.people', name=title) == {'name': title, 'total': 0, 'groups': []} and listed()['now']['state'] == 'done', listed()
    call('campaign_attention.done', 'not in the campaign', status=404, name=title, row=999)
    print('PASS needs attention by reason, Done and back, a new answer after Done, and only the ticket of this answer')


OTHER = 'screens-other@example.invalid'


def write_old(number):
    """A message of this person that no campaign asked for."""
    return frappe.db.get_value('Relay Message', frappe.get_doc({
        'doctype': 'Relay Message', 'channel': frappe.db.get_value('Relay Message', {'sender_endpoint': number}, 'channel'), 'direction': 'Incoming', 'status': 'Delivered',
        'relay_contact': frappe.db.get_value('Relay Message', {'sender_endpoint': number}, 'relay_contact'), 'content': 'Something else', 'message_type': 'text',
        'sender_endpoint': number, 'source_key': secrets.token_hex(10)}).insert(ignore_permissions=True).name, 'name')


def send_again(channel):
    """To one person or to all it did not reach, under a new key; never to somebody who got it, never twice by two clicks."""
    name = template(label(), 'Yes', 'No')
    turned_on(channel, name, 'Yes', 'No')
    got, lost, lost_too, unsure = people = numbers(4)
    title, _ = made(channel, name, people, usual=1)
    start(title)
    delivered(only=[got])
    delivered('failed', only=[lost, lost_too])
    delivered('sent', only=[unsure])
    page = read('bulk_campaigns.read', name=title)
    assert page['again'] == {'failed': 2, 'waiting': 1}, page['again']
    row = {item['destination']: item['sheet_row'] for item in read('campaign_flow_report.report', name=title)['items']}
    call('campaign_again.send', 'This person got the message', name=title, row=row[got], expected=1, sure=1)
    call('campaign_again.send', 'may get it twice', name=title, row=row[unsure], expected=1)
    call('campaign_again.send', '2 people would get the message again now, not 3', name=title, expected=3)
    result = call('campaign_again.send', name=title, row=row[lost], expected=1)
    assert result['sent'] == 1 and [len(HUB.templates(number)) for number in people] == [1, 2, 1, 1], result['sent']
    call('campaign_again.send', 'on its way', name=title, row=row[lost], expected=1)
    call('campaign_again.send', name=title, row=row[unsure], expected=1, sure=1)
    assert len(HUB.templates(unsure)) == 2
    answers, both = [], threading.Barrier(2)

    def click():
        both.wait()
        answers.append(requests.post(BASE[0] + 'campaign_again.send', headers=KEYS[RUNNER], json={'name': title, 'expected': 1}, timeout=60).status_code)
    clicks = [threading.Thread(target=click) for _ in range(2)]
    for one in clicks:
        one.start()
    for one in clicks:
        one.join()
    settle()
    assert sorted(answers) == [200, 417] and [len(HUB.templates(number)) for number in people] == [1, 2, 2, 2], (answers, [len(HUB.templates(number)) for number in people])
    delivered(only=[key for key, sent in HUB.sent.items() if sent['to'] in people and '-retry' in key])
    tap(lost, 'Yes')
    assert outcome(title, lost) == ('Completed', 'Yes chosen') and run_of(title, got).status == 'Waiting'
    call('campaign_flows.control', name=title, action='close')
    call('campaign_again.send', 'was ended', name=title, expected=1)
    print('PASS the message goes again only to those it did not reach, one by one or together, and two clicks send once')


def the_list(channel):
    """Newest first with pages, search and states, and as quick with many campaigns."""
    import time
    mark, old = 'zz' + label(), template(label())
    titles = []
    for number in range(3):
        title = f'{mark} list {number}'
        call('bulk_campaigns.create', title=title, template_name=old, language='en', channel=channel)
        titles.append(title)
    call('campaign_drafts.set_rows', name=titles[0], rows=rows(numbers(2)), mapping=MAPPING)
    frappe.db.sql('UPDATE `tabRelay Campaign` SET listed_at=NOW(6) - INTERVAL 1 DAY, creation=NOW(6) - INTERVAL 1 DAY WHERE name=%s', titles[0])
    page = read('campaigns.directory', sort='newest', query=mark, limit=2)
    assert [row['name'] for row in page['items']] == titles[:0:-1] and page['next'], page
    rest = read('campaigns.directory', sort='newest', query=mark, limit=2, after=page['next'], with_total=1)
    assert ([row['name'] for row in rest['items']], rest['next'], rest['total'], rest['items'][0]['now']['state']) == ([titles[0]], None, 3, 'draft'), rest
    start(titles[0])
    first = read('campaigns.directory', sort='newest', query=mark)['items'][0]
    assert first['name'] == titles[0] and first['sent_at'] and first['template_name'] == old and first['flow'] is None, first
    assert {row['name'] for row in read('campaigns.directory', sort='newest', query=old.replace('_', ' '))['items']} == set(titles)
    assert [row['name'] for row in read('campaigns.directory', query=mark)['items']] == titles, 'Without sort the order by name stays'
    call('campaigns.directory', 'Invalid page', get=True, sort='newest', after='nonsense')
    call('campaigns.directory', 'Invalid campaign order', get=True, sort='odd')
    fields = [row[0] for row in frappe.db.sql('SHOW COLUMNS FROM `tabRelay Campaign`')]
    own = ', '.join(f'`{field}`' for field in fields if field not in ('name', 'title', 'listed_at', 'request_key'))
    frappe.db.sql(f"INSERT INTO `tabRelay Campaign` (name, title, listed_at, {own}) SELECT CONCAT('{mark}-', seq), CONCAT('{mark}-', seq), NOW(6) - INTERVAL seq HOUR, {own} "
                  'FROM `tabRelay Campaign`, seq_1_to_5000 WHERE name=%s', titles[1])
    frappe.db.sql('ANALYZE TABLE `tabRelay Campaign`')
    frappe.db.commit()
    spent, after = [], None
    for _ in range(5):
        begun = time.monotonic()
        page = read('campaigns.directory', sort='newest', limit=30, **({'after': after} if after else {}))
        spent.append(time.monotonic() - begun)
        after = page['next']
        assert len(page['items']) == 30
    plan = frappe.db.sql('EXPLAIN SELECT name FROM `tabRelay Campaign` ORDER BY listed_at DESC, name DESC LIMIT 31', as_dict=True)[0]
    frappe.db.sql(f"DELETE FROM `tabRelay Campaign` WHERE name LIKE '{mark}-%'")
    frappe.db.commit()
    assert sorted(spent)[2] < .5 and int(plan.rows) < 100, (spent, plan)
    print(f'PASS the list: newest first, pages, search and states; a page with 5,000 campaigns takes {sorted(spent)[2] * 1000:.0f} ms')


def closed_doors(channel):
    """Nobody but a communication manager: not a visitor, not a user without a role, not ordinary staff."""
    for path, (method, values) in CLOSED.items():
        for actor in (None, OUTSIDER, STAFF):
            call(path, actor=actor, status=403, get=method == 'GET', **values)
        if method == 'POST':
            call(path, status=403, get=True, **values)
    print(f'PASS {len(CLOSED)} endpoints answer 403 to a visitor, an outsider and ordinary staff, and writing by GET is refused')


def old_campaigns(channel):
    """The patch fills what older campaigns and flows do not have yet, and a second run changes nothing."""
    from relay_core.patches.v1_0.fill_campaign_list_and_flow_templates import execute
    number, silent = numbers(2)
    saved = flow(channel, plain())
    title = campaign(channel, saved, [number, silent])
    delivered('failed', only=[silent])
    version = frappe.db.get_value('Relay Campaign', title, 'flow_version')
    nodes = json.dumps([{**node, 'choices': node['choices'][:2]} if node['kind'] == 'template' else node for node in plain()])
    for doctype, name in (('Relay Flow', saved), ('Relay Flow Version', version)):  # As before this change: no template, two buttons.
        frappe.db.set_value(doctype, name, {'template_name': None, 'language': None, 'nodes': nodes})
    frappe.db.set_value('Relay Campaign', title, {'listed_at': None, 'attention_count': 0})
    frappe.db.commit()

    def stored():
        return [frappe.db.sql(f'SELECT * FROM `tab{doctype}` ORDER BY name') for doctype in ('Relay Campaign', 'Relay Campaign Recipient', 'Relay Flow', 'Relay Flow Version')]
    execute()
    once = stored()
    row = frappe.db.get_value('Relay Campaign', title, ['listed_at', 'started_at', 'attention_count'], as_dict=True)
    assert row.listed_at == row.started_at and row.attention_count == 1, row
    assert frappe.db.get_value('Relay Flow', saved, ['template_name', 'language']) == ('plain_question', 'en')
    assert [line['next'] for line in json.loads(frappe.db.get_value('Relay Flow Version', version, 'nodes'))[0]['choices']] == ['confirmed', 'reason', 'STOP'], frappe.db.get_value('Relay Flow Version', version, 'nodes')[:400]
    execute()
    assert stored() == once, 'The second run changed something'
    tap(number, 'Yes')
    assert outcome(title, number)[0] == 'Completed'
    title = f'Screens {RUN} {next(SERIAL)}'
    page = call('bulk_campaigns.create', title=title, template_name='plain_question', language='en', channel=channel)
    assert page['flow'] is None and not page['check_required'], 'A campaign without a flow is made as before'
    # The old calls go on: rows, then a start without a check.
    from relay_core.bulk_campaigns import create_with_rows
    frappe.set_user(RUNNER)
    title = create_with_rows(title + ' old', rows(numbers(2)), template_name='plain_question', language='en', channel=channel, mapping=MAPPING)['name']
    frappe.set_user('Administrator')
    call('bulk_campaigns.control', name=title, action='start')
    print('PASS the patch fills old campaigns and flows once, a running one goes on, and the old calls start without a check')


def by_mcp(channel):
    """An AI client does the same: the template's flow, a changed draft, a start with check and count, then the people one by one."""
    import relay_core.mcp_tools  # noqa: F401
    from relay_core.mcp_tools import registry

    def use(tool, refused=None, **arguments):
        frappe.db.commit()
        result = registry.call(tool, arguments)
        text = result['content'][0]['text']
        frappe.db.rollback() if result['isError'] else frappe.db.commit()
        settle()
        assert result['isError'] == bool(refused) and (not refused or refused in text), (tool, text)
        return result['structuredContent']
    name, second = template(label(), 'Yes', 'No'), template(label(), 'Yes', 'Wrong')
    new = use('flows_for_template', channel=channel, template_name=name, language='en')['new']
    use('flows_turn_on', 'confirm', values=new)
    answers = use('flows_turn_on', values={**new, 'execution_user': RUNNER, 'nodes': steps('Yes', 'No'), 'settings': {'colors': {'Not confirmed': 'red'}}}, confirm=True)
    assert answers['on'], answers
    yes, no, lost = people = numbers(3)
    title = f'Screens {RUN} {next(SERIAL)}'
    use('campaigns_create', title=title, channel=channel, rows=rows(people), template_name=name, language='en', mapping=MAPPING, flow=answers['flow']['name'])
    old = use('campaigns_validate', name=title)
    changed = use('campaigns_change', name=title, template_name=second, language='en')
    assert changed['changed']['flow'] == 'choose'
    assert use('campaigns_validate', name=title)['state'] == 'needs_flow'
    use('campaigns_control', '1 button has no next step: Wrong.', name=title, action='start', confirm=True, expected_recipients=3, check=old['check'])
    following = changed['flow']['next']
    following['values']['nodes'][0]['choices'][1]['next'] = 'why'
    assert use('flows_turn_on', values=following['values'], campaign=title, confirm=True)['on']
    use('campaigns_control', 'changed after', name=title, action='start', confirm=True, expected_recipients=3, check=old['check'])
    use('campaigns_control', 'Pass the check', name=title, action='start', confirm=True, expected_recipients=3)
    use('campaigns_control', name=title, action='start', confirm=True, expected_recipients=3, check=use('campaigns_validate', name=title)['check'])
    delivered(only=[yes, no])
    delivered('failed', only=[lost])
    tap(no, 'Wrong')
    write(no, 'Ten less')
    page = use('campaigns_attention', name=title)
    person = next(row for row in page['groups'] if row['name'] == 'Not confirmed')['items'][0]
    assert page['total'] == 2 and person['note'] == 'Ten less', page
    assert use('campaigns_make_ticket', name=title, row=person['sheet_row'])['made']
    assert use('campaigns_done', name=title, row=person['sheet_row'])['total'] == 1
    use('campaigns_send_again', 'would get the message again now', name=title, expected_recipients=2, confirm=True)
    assert use('campaigns_send_again', name=title, expected_recipients=1, confirm=True)['sent'] == 1 and len(HUB.templates(lost)) == 2
    assert use('campaigns_list', sort='newest', query=title)['items'][0]['name'] == title
    use('campaigns_set_rows', 'Campaign is', name=title, rows=rows(people))
    print('PASS the same by MCP: a flow for the template, a changed draft, check and count, attention, ticket, done and send again')


if __name__ == '__main__':
    with patches():
        try:
            number = fixtures()
            user(RUNNER)
            user(STAFF, 'Relay Communication User')
            user(OUTSIDER)
            frappe.db.commit()
            serve()
            for check in (flow_and_template, languages, drafts, to_a_poll, at_whatsapp, attention, send_again, the_list, closed_doors, old_campaigns, by_mcp):
                if len(sys.argv) < 2 or check.__name__ in sys.argv[1:]:
                    check(number)
            print('ALL PASS')
        finally:
            frappe.db.rollback()
            frappe.destroy()
