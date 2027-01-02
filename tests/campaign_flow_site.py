"""A site without a Hub for message flow campaigns: a simulated Hub, real webhook shapes, real jobs run in place.

Set RELAY_FLOW_TEST_SITE and run from that bench's sites folder. Nothing leaves the machine.
RELAY_TEST_ZONES="+00:00 Asia/Kolkata" gives every database connection the first zone and the site the second."""
import json
import os
import secrets
import threading
import time
from contextlib import ExitStack
from unittest.mock import patch

import frappe
from site_labels import run_label

SITE = os.environ['RELAY_FLOW_TEST_SITE']
DB_ZONE, SITE_ZONE = (os.environ.get('RELAY_TEST_ZONES') or ' ').split(' ')
frappe.init(SITE)
if DB_ZONE:
    from frappe.database import get_db
    Database = type(get_db(user='', password='', cur_db_name=''))

    def connected(self, real=Database.create_connection):
        connection = real(self)
        connection.query(f"SET time_zone='{DB_ZONE}'")
        return connection
    Database.create_connection = connected
frappe.connect()
if SITE_ZONE and frappe.db.get_single_value('System Settings', 'time_zone') != SITE_ZONE:
    frappe.db.set_single_value('System Settings', 'time_zone', SITE_ZONE)
    frappe.db.commit()
    frappe.clear_cache()
assert not frappe.db.get_single_value('Relay Settings', 'hub_url'), 'Run only on a site without a Relay Hub'
frappe.set_user('Administrator')

from relay_core import bulk_campaigns as bulk, bulk_updates, campaign_flows, inbound, whatsapp  # noqa: E402
from relay_core.automation import projection, queue  # noqa: E402
from relay_core.flows import due, examples, service as flows  # noqa: E402
from relay_core.hub import HubError  # noqa: E402

RUN, ACCOUNT = run_label(), 'flow-' + secrets.token_hex(4)
SECRET = secrets.token_hex(20)
MANAGER = 'Relay Communication Manager'
RUNNER = 'flow-runner@example.invalid'
BODY = {'type': 'BODY', 'text': 'Dear {{1}}, your balance is {{2}}.'}
YES_NO = {'type': 'BUTTONS', 'buttons': [{'type': 'QUICK_REPLY', 'text': 'Yes'}, {'type': 'QUICK_REPLY', 'text': 'No'}]}
TEMPLATES = [{'id': str(index), 'name': name, 'language': 'en', 'status': 'APPROVED', 'category': 'UTILITY', 'components': parts}
             for index, (name, parts) in enumerate({
                 'balance_statement': [{'type': 'HEADER', 'format': 'DOCUMENT'}, BODY, YES_NO],
                 'balance_reminder': [{'type': 'HEADER', 'format': 'DOCUMENT'}, {'type': 'BODY', 'text': 'Reminder for {{1}}.'}, YES_NO],
                 'plain_question': [BODY, {'type': 'BUTTONS', 'buttons': [*YES_NO['buttons'], {'type': 'QUICK_REPLY', 'text': 'Stop messages'}]}],
                 'text_reminder': [{'type': 'BODY', 'text': 'Please answer, {{1}}.'}, YES_NO]}.items(), start=1)]


class Hub:
    """Holds every message by its key, as the real Hub does: a repeated key never sends twice."""

    def __init__(self):
        self.lock, self.sent, self.direct, self.fail, self.uploads, self.bulk_calls = threading.Lock(), {}, {}, 0, 0, 0
        self.refuse = set()  # Numbers whose reminders Hub rejects.
        self.files, self.during = {}, None  # Uploaded files by media id; what happens while Hub takes a batch.

    def execute(self, payload):
        if payload['operation'] == 'capabilities':
            return {'site': frappe.utils.get_url(), 'operations': ['messages.interactive']}
        if payload['operation'] == 'templates.list':
            return {'data': TEMPLATES}
        if payload['operation'] == 'messages.media_upload':
            self.uploads += 1
            self.files[str(9000 + self.uploads)] = payload
            return {'id': str(9000 + self.uploads)}
        raise AssertionError(payload['operation'])

    def call_tool(self, tool, args):
        if tool == 'whatsapp.bulk' and self.during:
            during, self.during = self.during, None
            during()
        with self.lock:
            if tool == 'whatsapp.bulk':
                self.bulk_calls += 1
                for row in args['messages']:
                    self.sent.setdefault(row['key'], dict(row['message'], id='wamid.' + row['key'], told=False, channel=args.get('channel')))
                if self.fail:
                    self.fail -= 1
                    raise HubError('Synthetic loss of the answer after Hub took the messages')
                refused = {row['key'] for row in args['messages'] if row['message']['to'] in self.refuse and '-w' in row['key']}
                for key in refused:
                    del self.sent[key]
                return {'deliveries': [{'key': row['key'], 'state': 'rejected' if row['key'] in refused else 'queued', 'id': '1'}
                                       for row in args['messages']], 'queued': 0}
            if tool == 'whatsapp.execute':
                item = self.direct.setdefault(args['request_key'], dict(args, id='wamid.direct.' + args['request_key'][:24]))
                return {'messages': [{'id': item['id']}]}
            if tool == 'whatsapp.deliveries':
                item = self.direct.get(args['request_key'])
                return {'deliveries': [{'key': args['request_key'], 'state': 'submitted', 'result': {'messages': [{'id': item['id']}]}}] if item else []}
        raise AssertionError(tool)

    def texts(self, number):
        """What the person received besides the campaign's own template."""
        return [row.get('interactive', {}).get('body', {}).get('text') or row.get('text', {}).get('body') or row.get('body')
                for row in self.direct.values() if row['to'] == number]

    def templates(self, number):
        return [row['name'] for row in self.sent.values() if row['to'] == number and 'name' in row]


HUB, JOBS = Hub(), []


def capture(method, **kwargs):
    kwargs = {key: value for key, value in kwargs.items() if key not in ('queue', 'timeout', 'deduplicate', 'enqueue_after_commit', 'now')}
    job = (method if isinstance(method, str) else method.__module__ + '.' + method.__name__, kwargs)
    if kwargs.get('job_id') is None or job not in JOBS:
        JOBS.append(job)


OWN = ('relay_core.flows.', 'relay_core.bulk_', 'relay_core.campaign_flow', 'relay_core.campaign_polls', 'relay_core.ai.hand_over.')


def settle():
    """Run the queued jobs until nothing is left."""
    for _ in range(200):
        frappe.db.commit()
        queue.drain()
        if not JOBS:
            return
        jobs, JOBS[:] = JOBS[:], []
        for method, kwargs in jobs:
            if method.startswith(OWN):
                frappe.get_attr(method)(**{key: value for key, value in kwargs.items() if key not in ('job_id', 'at_front')})
        frappe.db.commit()
    raise AssertionError('The jobs do not end')


def minute():
    """What the scheduler does every minute."""
    flows.recover()
    settle()


def advance(minutes):
    """Let time pass by moving every stored time back."""
    frappe.db.commit()
    for table, fields in {'Relay Flow Run': ('due_at', 'waiting_since', 'ended_at', 'creation'), 'Relay Message': ('creation', 'sent_at'),
                          'Relay Campaign Recipient': ('modified',), 'Relay Flow Event': ('next_attempt',)}.items():
        frappe.db.sql(f'UPDATE `tab{table}` SET ' + ', '.join(f'{field}={field} - INTERVAL %s MINUTE' for field in fields),
                      (minutes,) * len(fields))
    frappe.db.commit()


def pass_time(minutes):
    advance(minutes)
    minute()


def delivered(status='delivered', only=None):
    """Hub reports the status of the campaign's messages and reminders."""
    rows = [{'id': '1', 'key': key, 'state': 'submitted', 'message_id': row['id'], 'status': status, 'updated_at': '2027-01-01T10:00:00Z',
             **({'error': {'code': 131026, 'message': 'Not on WhatsApp'}} if status == 'failed' else {})}
            for key, row in HUB.sent.items() if only is None or key in only or row['to'] in only]
    bulk_updates.apply_rows(rows)
    settle()


def webhook(number, message, settled=True, identifier=None, hub_channel=None):
    """One incoming WhatsApp message in Meta's shape, through Hub event, projection and hooks."""
    identifier = identifier or 'wamid.in.' + secrets.token_hex(8)
    payload = {'object': 'whatsapp_business_account', 'entry': [{'changes': [{'field': 'messages', 'value': {
        'messaging_product': 'whatsapp', 'contacts': [{'wa_id': number, 'profile': {'name': 'Person ' + number[-3:]}}],
        'messages': [{'id': identifier, 'from': number, 'timestamp': str(int(time.time())), **message}]}}]}]}
    event = inbound.insert_event({'event_key': ACCOUNT + ':' + secrets.token_hex(6), 'account': ACCOUNT, 'hub_event_id': '1',
                                  'payload': json.dumps(payload), **({'hub_channel': hub_channel} if hub_channel else {})})
    frappe.db.commit()
    projection.project(event.name)
    frappe.db.commit()
    if settled:
        settle()
    return identifier


def write(number, text, **more):
    return webhook(number, {'type': 'text', 'text': {'body': text}}, **more)


def tap(number, label, quoted=None, **more):
    """A tap on a template button; by default on the newest template the person got."""
    quoted = quoted or [row['id'] for row in HUB.sent.values() if row['to'] == number][-1]
    return webhook(number, {'type': 'button', 'button': {'payload': label, 'text': label}, 'context': {'id': quoted}}, **more)


def choose(number, label, index=-1, **more):
    """A pick from the newest question with choices."""
    sent = [row for row in HUB.direct.values() if row['to'] == number and 'interactive' in row][index]
    action = sent['interactive']['action']
    options = ([(row['reply']['id'], row['reply']['title']) for row in action['buttons']] if 'buttons' in action else
               [(row['id'], row['title']) for section in action['sections'] for row in section['rows']])
    value = next(identifier for identifier, title in options if title == label)
    kind = 'button_reply' if 'buttons' in action else 'list_reply'
    return webhook(number, {'type': 'interactive', 'interactive': {'type': kind, kind: {'id': value, 'title': label}},
                            'context': {'id': sent['id']}}, **more)


def fixtures():
    if not frappe.db.exists('User', RUNNER):
        frappe.get_doc({'doctype': 'User', 'email': RUNNER, 'first_name': 'Flow runner', 'send_welcome_email': 0,
                        'roles': [{'role': MANAGER}]}).insert()
    frappe.db.set_single_value('Relay Settings', 'enable_flows', 1)
    frappe.db.sql("UPDATE `tabRelay Channel` SET enabled=0")
    channel = frappe.get_doc({'doctype': 'Relay Channel', 'channel': 'WhatsApp', 'account': ACCOUNT, 'enabled': 1}).insert()
    for row in TEMPLATES:
        if not frappe.db.exists('Relay WhatsApp Template', {'template_name': row['name'], 'language': 'en'}):
            doc = frappe.get_doc({'doctype': 'Relay WhatsApp Template', 'account': ACCOUNT, 'template_id': row['id'], 'record_key': ACCOUNT + row['id'],
                                  'template_name': row['name'], 'language': 'en', 'status': 'APPROVED'})
            doc.db_insert()
    frappe.db.commit()
    return channel.name


SERIAL = iter(range(1, 10 ** 6))
BASE = '91' + str(secrets.randbelow(30000) + 970000)  # All of these are mobile numbers.


def numbers(count):
    return [BASE + str(next(SERIAL)).zfill(4) for _ in range(count)]


def flow(channel, nodes, settings=None, title='Flow'):
    doc = flows.save({'title': f'{title} {RUN} {next(SERIAL)}', 'channel': channel, 'execution_user': RUNNER, 'nodes': nodes,
                      'settings': settings or {}})
    flows.publish(doc['name'])
    flows.set_enabled(doc['name'], 1)
    frappe.db.commit()
    return doc['name']


def campaign(channel, name, people, template='plain_question', buttons=None, start=True, files=None):
    """A flow campaign through the same calls as the screen and the MCP."""
    rows = [{'phone': number, 'body:1': 'Person ' + number[-3:], 'body:2': '₹1,000'} for number in people]
    fixed = {} if files is None else {'fixed': {'header_media': files}}
    title = f'Campaign {RUN} {next(SERIAL)}'
    result = bulk.create_with_rows(title, rows, template_name=template, language='en', channel=channel, flow=name,
                                   mapping={'phone': 'phone', 'fields': {'body:1': 'body:1', 'body:2': 'body:2'}, **fixed},
                                   buttons=buttons or {'Yes': 'confirmed', 'No': 'reason', 'Stop messages': 'STOP'})
    settle()
    if start:
        bulk.control(title, 'start')
        settle()
    return title if start else result


def run_of(title, number):
    return frappe.db.get_value('Relay Flow Run', {'campaign': title, 'destination': number}, '*', as_dict=True)


def outcome(title, number):
    frappe.db.commit()
    row = run_of(title, number)
    return row and (row.status, row.outcome or '')


def plain(reminder='text_reminder'):
    """The ready example with templates that need no file."""
    nodes = examples.read('balance_confirmation')['nodes']
    for item in nodes[0]['reminders']:
        item['template']['name'] = reminder
    return nodes


def patches():
    stack = ExitStack()
    real = whatsapp.connection_value
    conf = {'relay_hub_account': ACCOUNT, 'relay_hub_url': 'http://127.0.0.1:1/mcp', 'relay_hub_token': SECRET, 'relay_callback_secret': SECRET}
    frappe.conf.update(conf)
    assert real('relay_hub_account') == ACCOUNT
    for item in (patch.object(whatsapp, 'client', return_value=HUB), patch.object(frappe, 'enqueue', side_effect=capture),
                 patch.object(queue.AUTOMATION, 'wake', return_value=None), patch.object(bulk_updates, 'PROGRESS_SECONDS', 0),
                 patch.object(frappe, 'publish_realtime')):
        stack.enter_context(item)
    return stack
