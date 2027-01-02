"""Every MCP tool over HTTP with each kind of user, on a throwaway site without a Hub.

Set SITES_PATH and RELAY_MCP_TEST_SITE. The Hub is simulated (mcp_world), nothing leaves the machine."""
import json
import os
import re
import secrets
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
os.chdir(os.environ['SITES_PATH'])

import frappe  # noqa: E402
import frappe.app  # noqa: E402
import mcp_world as world  # noqa: E402
from werkzeug.test import Client  # noqa: E402

SITE = os.environ['RELAY_MCP_TEST_SITE']
URL = '/api/method/relay_core.mcp.endpoint'
RUN = frappe.generate_hash(length=8)
PNG = 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=='


class Mcp:
    def __init__(self):
        self.client, self.tokens = Client(self.application), {}

    @staticmethod
    def application(environ, start_response):
        environ['HTTP_X_FRAPPE_SITE_NAME'] = SITE
        return frappe.app.application(environ, start_response)

    def add(self, role):
        from frappe.core.doctype.user.user import generate_keys
        doc = frappe.get_doc('User', world.user(role))
        secret = generate_keys(doc.name)['api_secret']
        self.tokens[role] = f'token {frappe.db.get_value("User", doc.name, "api_key")}:{secret}'

    def post(self, role, method, params=None, **headers):
        body = {'jsonrpc': '2.0', 'id': 1, 'method': method, 'params': params or {}}
        return self.client.post(URL, base_url='http://' + SITE, json=body, headers={'Authorization': self.tokens[role], 'Accept': 'application/json', **headers})

    def call(self, role, tool, arguments):
        """(is an error, the answer) of one tool."""
        response = self.post(role, 'tools/call', {'name': tool, 'arguments': arguments})
        answer = response.json or {}
        if 'result' not in answer:
            return True, f'{response.status_code} {answer.get("error", {}).get("message") or answer.get("exception") or response.text[:300]}'
        result = answer['result']
        return result['isError'], result['content'][0]['text'] if result['isError'] else result.get('structuredContent', result['content'])

    def tools(self, role):
        answer = self.post(role, 'tools/list').json
        return {tool['name'] for tool in answer['result']['tools']} if 'result' in answer else set()


def arguments(role, chats, channels) -> dict:
    """Good arguments for every tool, in the order of a working day; each role gets its own new records."""
    chat, key = chats['Asha Raman'], f'{RUN}-{role}-'
    message = frappe.db.get_value('Relay Message', {'relay_contact': chat, 'direction': 'Incoming'}, 'name')
    mail = frappe.db.get_value('Relay Message', {'relay_contact': chats['Dinesh Rao'], 'direction': 'Incoming'}, 'name')
    telegram = frappe.db.get_value('Relay Message', {'relay_contact': chats['Chitra Devi'], 'direction': 'Incoming'}, 'name')
    whatsapp, person = channels['WhatsApp'], frappe.db.get_value('Relay Contact', chat, 'contact')
    event = {'title': f'Fair {key}', 'description': 'Visit us.', 'event_starts_on': '2027-02-01', 'event_ends_on': '2027-02-03', 'audience': ['Customer']}
    return {
        'guide_read': {}, 'channels_list': {}, 'settings_read': {}, 'account_overview': {}, 'records_types': {},
        'records_list': {'doctype': 'Customer'}, 'records_messages': {'doctype': 'Customer', 'name': 'Lotus Stores'},
        'inbox_list': {}, 'messages_list_unread': {'limit': 5}, 'messages_list': {'contact': chat}, 'messages_read_one': {'message': message},
        'reply_context': {'contact': chat}, 'contacts_search': {'query': 'asha'}, 'contacts_read': {'contact': chat},
        'reports_activity': {'since': str(frappe.utils.add_days(frappe.utils.today(), -30))}, 'changes_since': {}, 'activity_log': {},
        'templates_list': {'channel': whatsapp}, 'events_list': {}, 'knowledge_list': {}, 'persona_read': {}, 'persona_list': {},
        'events_read': {'name': frappe.db.get_value('Relay AI Event', {'title': 'Winter vests launch'}, 'name')}, 'knowledge_read': {'name': 'desk/hours'}, 'business_lookup_types': {},
        'chat_options': {'kind': 'team'}, 'saved_replies_list': {}, 'sends_pending': {'contact': chat}, 'chat_comment_list': {'contact': chat},
        'tickets_list': {}, 'message_feedback_list': {'message': message},
        'chat_claim': {'contact': chat, 'minutes': 2}, 'chat_typing': {'contact': chat}, 'chat_mark_read': {'contact': chat, 'read': 1},
        'chat_comment_add': {'contact': chat, 'body': 'Note', 'request_key': key + 'note'},
        'message_feedback_add': {'message': message, 'text': 'Good', 'request_key': key + 'feedback'},
        'chat_update': {'contact': chat, 'starred': 1}, 'chat_send_text': {'message': message, 'text': 'Hello', 'request_key': key + 'text'},
        'send_status': {'message': message}, 'chat_send_choices': {'message': message, 'body': 'Which day?', 'choices': [
            {'id': 'a', 'title': 'Monday'}, {'id': 'b', 'title': 'Tuesday'}], 'request_key': key + 'choices'},
        'chat_send_file': {'message': message, 'filename': 'dot.png', 'content_base64': PNG, 'media_type': 'image', 'request_key': key + 'file'},
        'chat_send_media': {'channel': whatsapp, 'number': '919800000001', 'media_type': 'image', 'media_url': 'https://example.test/a.png',
                            'request_key': key + 'media'},
        'chat_send_other': {'message': message, 'kind': 'reaction', 'data': {'emoji': '👍'}, 'request_key': key + 'other'},
        'chat_send_template': {'channel': whatsapp, 'number': '919800000002', 'template': 'order_ready', 'language': 'en',
                               'params': ['Bala', 'SO-1'], 'request_key': key + 'template'},
        'chat_send_email': {'channel': channels['Email'], 'to': ['dinesh@delta.example.test'], 'subject': 'Order', 'body': 'Hello',
                            'message': mail, 'request_key': key + 'email'},
        'chat_send_telegram': {'channel': channels['Telegram'], 'chat_id': '700000003', 'text': 'Hello', 'request_key': key + 'telegram'},
        'chat_start': {'contact': person, 'channel': whatsapp, 'business_doctype': 'Customer', 'business_name': 'Lotus Stores', 'kind': 'text',
                       'text': 'Hello', 'request_key': key + 'start'},
        'chat_release': {'contact': chat}, 'chat_assign': {'contact': chat, 'assigned_to': world.user('agent')},
        'chat_automation_set': {'contact': chat, 'paused': 0},
        'contacts_create': {'name': 'Gita ' + role, 'phone': '9198' + str(abs(hash(key)) % 10**8).zfill(8), 'channel': whatsapp},
        'contacts_set_links': {'contact': person, 'links': [{'doctype': 'Customer', 'name': 'Lotus Stores'}]},
        'contacts_set_primary': {'contact': person, 'doctype': 'Customer', 'name': 'Lotus Stores'},
        'tickets_create': {'subject': 'Missing pieces ' + key, 'messages': [telegram], 'request_key': key + 'ticket'},
        'tickets_keep': {'messages': [telegram], 'need': 'Send the missing pieces', 'facts': ['2 boxes'], 'request_key': key + 'problem'},
        'campaigns_list': {}, 'campaigns_create': {'title': 'News ' + key, 'channel': whatsapp, 'template_name': 'shop_news', 'language': 'en',
                                                   'rows': [{'phone': '919800000001', '1': 'Asha'}]},
        'campaigns_read': {'name': 'News ' + key}, 'campaigns_validate': {'name': 'News ' + key},
        'campaigns_append': {'name': 'News ' + key, 'rows': [{'phone': '919800000002', '1': 'Bala'}]},
        'flows_list': {}, 'events_save': {'values': event, 'request_key': key + 'event'},
        'knowledge_save': {'values': {'title': 'Parking ' + key, 'instructions': 'Free parking.'}, 'request_key': key + 'rule'},
        'persona_save': {'name': frappe.db.get_value('Relay AI Persona', {}, 'name'), 'values': {'persona_name': 'Mira'}},
        'templates_create': {'channel': whatsapp, 'name': 'note_' + RUN, 'language': 'en', 'category': 'UTILITY',
                             'components': [{'type': 'BODY', 'text': 'Thank you.'}]},
        'templates_delete': {'channel': whatsapp, 'name': 'note_' + RUN, 'confirm': True},
    }


def guess(schema, message):
    """The smallest arguments the schema allows, for a tool whose subject the small world has not (a flow, a file, a failed
    send). The answer may be a refusal, never a crash."""
    def value(name, item):
        if name == 'message':
            return message
        if 'const' in item:
            return item['const']
        if item.get('enum'):
            return item['enum'][0]
        kind = item.get('type') or item['anyOf'][0]['type']
        if kind == 'object':
            return guess(item, message) if item.get('properties') else {}
        if kind == 'array':
            return [value('', item['items'])] if item.get('minItems') else []
        pattern = item.get('pattern', '')
        text = next((sample for sample in ('guess-key-0001', 'RELAY-CON-9999999999', 'RELAY-MSG-9999999999', 'TKT-99999', 'https://example.test/x',
                                           '2027-01-01') if re.search(pattern, sample)), 'x') if pattern else 'x'
        return {'integer': item.get('minimum', 0), 'number': 0, 'boolean': False}.get(kind, text)
    return {name: value(name, schema['properties'][name]) for name in schema.get('required', ())}


def sign_in(mcp, address, scope=None):
    """The whole OAuth way of an AI connector: register, ask the signed-in user, trade the code; returns the access token."""
    import base64
    import hashlib
    from urllib.parse import parse_qs, urlsplit

    from frappe.utils.password import update_password
    user, password = world.user('agent'), frappe.generate_hash(length=20)
    update_password(user, password)
    frappe.db.commit()
    browser, base = Client(mcp.application), {'base_url': 'http://' + SITE}
    method = '/api/method/frappe.integrations.oauth2.'
    client = browser.post(method + 'register_client', json={'client_name': 'Connector', 'redirect_uris': [address],
                          'token_endpoint_auth_method': 'none', **({'scope': scope} if scope else {})}, **base).json
    browser.post('/api/method/login', data={'usr': user, 'pwd': password}, **base)
    verifier = secrets.token_urlsafe(48)
    ask = {'client_id': client['client_id'], 'redirect_uri': address, 'response_type': 'code', 'state': 'state-1',
           'scope': client['scope'], 'resource': 'http://' + SITE, 'code_challenge_method': 'S256',
           'code_challenge': base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b'=').decode()}
    page = browser.get(method + 'authorize', query_string=ask, **base)
    csrf = re.search(r'csrf_token["\' ]*[:=]\s*["\']([0-9a-f]{20,})', page.text)
    approved = browser.post(method + 'approve', query_string=ask, headers={'X-Frappe-CSRF-Token': csrf[1]} if csrf else {}, **base)
    code = parse_qs(urlsplit(approved.headers['Location']).query)['code'][0]
    return Client(mcp.application).post(method + 'get_token', data={'grant_type': 'authorization_code', 'code': code, 'redirect_uri': address,
                                        'client_id': client['client_id'], 'code_verifier': verifier}, **base).json['access_token']


def sign_ins(mcp) -> list[str]:
    failures = []
    frappe.db.set_single_value('OAuth Settings', {'enable_dynamic_client_registration': 1, 'show_protected_resource_metadata': 1,
                                                  'show_auth_server_metadata': 1})
    for address, status in (('https://claude.ai/api/mcp/auth_callback', 200), ('https://chatgpt.com/connector/oauth/AbC-1', 200),
                            ('https://oauth-redirect.googleusercontent.com/r/user_bound_custom-mcp-1', 200),
                            ('https://client.test/callback', 401), ('http://localhost:3118/callback', 401)):
        token = sign_in(mcp, address)
        answer = mcp.post('agent', 'tools/list', Authorization='Bearer ' + token)
        if answer.status_code != status or (status == 401 and 'resource_metadata=' not in answer.headers.get('WWW-Authenticate', '')) or (
                status == 200 and {tool['name'] for tool in answer.json['result']['tools']} != mcp.tools('agent')):
            failures.append(f'sign-in of {address}: {answer.status_code} {answer.text[:200]}')
    return failures


def behaviour(mcp, chats, channels) -> list[str]:
    """What only the real site shows; returns the failures."""
    chat, whatsapp, failures = chats['Asha Raman'], channels['WhatsApp'], []

    def expect(name, condition, answer):
        if not condition:
            failures.append(f'{name}: {answer}')

    incoming = frappe.db.get_value('Relay Message', {'relay_contact': chat, 'direction': 'Incoming'}, 'name')
    for person, kind in (('Asha Raman', 'WhatsApp'), ('Chitra Devi', 'Telegram'), ('Dinesh Rao', 'Email')):
        context = mcp.call('agent', 'reply_context', {'contact': chats[person], 'limit': 1})[1]
        expect(f'{kind} reply_context with the customer message before the page', context['channel'] == kind and context['reply_to']
               and context['reply_window']['open'] and context['reply_to']['send_with'], context)
        reply = {key: context['reply_to'][key] for key in ('message', 'after_message')}
        for tool, more in (('chat_send_text', {'text': 'Hello from ' + RUN}),
                           ('chat_send_file', {'filename': 'dot.png', 'content_base64': PNG, 'media_type': 'image', 'caption': 'A dot'})):
            sent = mcp.call('agent', tool, {**reply, **more, 'request_key': f'{RUN}-{kind}-{tool}'})[1]
            expect(f'{kind} {tool}', isinstance(sent, dict) and sent['status'] == 'Submitted' and sent['message'] and 'next_step' not in sent, sent)
            reply['after_message'] = sent['message'] if isinstance(sent, dict) else ''
    closed = mcp.call('agent', 'chat_send_text', {'text': 'Hi', 'request_key': RUN + '-closed', 'message': frappe.db.get_value(
        'Relay Message', {'relay_contact': chats['Bala Kumar'], 'channel': whatsapp, 'direction': 'Incoming'}, 'name')})
    expect('a closed window names the template tool', closed[0] and 'chat_send_template' in closed[1], closed)
    stale = mcp.call('agent', 'chat_send_text', {'message': incoming, 'after_message': incoming, 'text': 'Late', 'request_key': RUN + '-stale'})
    expect('the reply guard', stale[0] and 'Chat changed' in stale[1], stale)

    mcp.call('manager', 'chat_claim', {'contact': chat, 'minutes': 2, 'typing': False})
    for number in ('919800000001', '+91 98000 00001'):
        blocked = mcp.call('agent', 'chat_send_template', {'channel': whatsapp, 'number': number, 'template': 'order_ready', 'language': 'en',
                                                           'params': {'1': 'Asha', '2': 'SO-1'}, 'request_key': f'{RUN}-claim-{len(number)}'})
        expect(f'a claimed chat written to as {number}', blocked[0] and 'claimed by' in blocked[1], blocked)
    mcp.call('manager', 'chat_release', {'contact': chat})

    first = mcp.call('agent', 'messages_list_unread', {'limit': 1})[1]
    seen, page = [row['contact'] for row in first['chats']], first
    for _ in range(20):
        if not page['next']:
            break
        page = mcp.call('agent', 'messages_list_unread', {'limit': 1, 'after': page['next']})[1]
        seen += [row['contact'] for row in page['chats']]
    whole = mcp.call('agent', 'messages_list_unread', {'limit': 50})[1]
    expect('unread pages of one show every chat once', sorted(seen) == sorted(row['contact'] for row in whole['chats']), seen)

    expect('settings_read names the signed-in user', mcp.call('agent', 'settings_read', {})[1]['user'] == world.user('agent'), '')

    meta = {'_meta': {'io.modelcontextprotocol/protocolVersion': '2026-07-28', 'io.modelcontextprotocol/clientInfo': {'name': 'site-test', 'version': '1'},
                      'io.modelcontextprotocol/clientCapabilities': {}}}
    headers = {'MCP-Protocol-Version': '2026-07-28', 'Mcp-Method': 'tools/list'}
    modern = mcp.post('agent', 'tools/list', meta, **headers)
    expect('tools/list of protocol 2026-07-28', modern.status_code == 200 and modern.json['result'].get('resultType') == 'complete', modern.text[:300])
    return failures


def main():
    frappe.init(SITE)
    frappe.connect()
    frappe.set_user('Administrator')
    frappe.conf.ignore_csrf = 1
    world.simulate()
    world.build()
    from relay_core.mcp_tools import registry
    from relay_core.mcp_tools.registry import READ
    mcp = Mcp()
    for role in world.ROLES:
        mcp.add(role)
    chats = dict(frappe.get_all('Relay Contact', fields=['display_name', 'name'], as_list=True))
    channels = dict(frappe.get_all('Relay Channel', fields=['channel', 'name'], as_list=True))
    worlds = {role: arguments(role, chats, channels) for role in world.ROLES}
    frappe.db.commit()
    message = worlds['agent']['messages_read_one']['message']
    listed = {entry.name: entry for entry in registry.listed()}
    crashes, table = [], {}
    for role in world.ROLES:
        shown = mcp.tools(role)
        for name, entry in sorted(listed.items(), key=lambda item: (list(worlds[role]).index(item[0]) if item[0] in worlds[role] else 999, item[0])):
            given = worlds[role].get(name)
            failed, answer = mcp.call(role, name, given if given is not None else guess(entry.schema, message))
            table.setdefault(name, {})[role] = ('no' if failed else 'ok', answer, given is not None, name in shown)
            if failed and (registry.GENERIC_ERROR in answer or answer.startswith('500')):
                crashes.append((role, name, answer))
    problems = [f'{name} crashed for {role}: {answer}' for role, name, answer in crashes] + behaviour(mcp, chats, channels) + sign_ins(mcp)
    for name, row in table.items():
        given = row['manager'][2]
        if name.startswith('chat_send') and row['manager'][0] == 'ok' and row['manager'][1]['status'] != 'Submitted':
            problems.append(f'{name} did not send: {row["manager"][1]}')
        if given and row['manager'][0] == 'no':
            problems.append(f'{name} refused a manager: {row["manager"][1]}')
        if row['outsider'][0] == 'ok' and name != 'guide_read':
            problems.append(f'{name} answered a user without a Relay role')
        if row['reader'][0] == 'ok' and listed[name].safety != READ:
            problems.append(f'{name} let a read-only user write')
        if given and listed[name].safety == READ and row['agent'][0] == 'no' and 'Not permitted' not in row['agent'][1]:
            problems.append(f'{name} refused an agent: {row["agent"][1]}')
    if '-v' in sys.argv:
        for name, row in sorted(table.items()):
            print(name, {role: state if state == 'ok' else f'{state}: {str(answer)[:110]}' for role, (state, answer, _, _) in row.items()})
    print(json.dumps({'tools': len(table), 'calls': sum(map(len, table.values())), 'ok': {role: sum(row[role][0] == 'ok' for row in table.values()) for role in world.ROLES},
                      'guessed': sorted(set(table) - set(worlds['manager'])), 'problems': problems}, indent=1))
    frappe.destroy()
    sys.exit(bool(problems))


if __name__ == '__main__':
    main()
