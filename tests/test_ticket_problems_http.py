"""The ticket calls of the second design over HTTP on a real site: status, shape and denials, and the chat limit of the AI login.

Run with RELAY_AUTOMATION_TEST_SITES=<sites path> (and RELAY_TEST_SITE), like test_mcp_http."""
import json
import secrets
import unittest
from unittest.mock import patch

from test_mcp_http import SITES, MCPSite

API = '/api/method/relay_core.'


@unittest.skipUnless(SITES, 'needs RELAY_AUTOMATION_TEST_SITES and a test site')
class TicketProblemHTTPTests(MCPSite):
    @classmethod
    def add_users(cls, frappe):
        from channel_site_fixtures import user
        from relay_core.mcp_tools import scope
        cls.operator = user('relay-problem-staff@example.invalid', manager=True)
        cls.agent = user('relay-problem-agent@example.invalid', manager=True)
        frappe.get_doc('User', cls.agent).add_roles('Relay AI Agent', 'Relay Scoped Agent')
        cls.reader = cls.plain_user(frappe, 'relay-problem-reader@example.invalid')
        frappe.get_doc('User', cls.reader).add_roles('Relay Read Only')
        cls.outsider = cls.plain_user(frappe, 'relay-problem-outsider@example.invalid')
        for actor in (cls.operator, cls.agent, cls.reader, cls.outsider):
            cls.add_token(frappe, actor)
        cls.message, cls.second, cls.foreign = cls.chats(frappe)
        cls.tickets = []
        # The name of the site's database stands in for the secret that the proxy shares.
        cls.secret = patch.object(scope, 'SECRET', 'db_name')
        cls.secret.start()

    @classmethod
    def chats(cls, frappe):
        """Two messages of one chat without a business record, and one of another customer."""
        from relay_core.business_access import reference
        rows = frappe.get_all('Relay Message', filters={'direction': 'Incoming'}, fields=['name', 'relay_contact', 'channel'], order_by='name desc',
                              limit_page_length=300)
        rows = [row for row in rows if frappe.has_permission('Relay Message', 'read', doc=row.name, user=cls.operator)
                and frappe.has_permission('Relay Contact', 'read', doc=row.relay_contact, user=cls.operator)]
        seen = {}
        for row in rows:
            found = seen.setdefault((row.relay_contact, row.channel, reference(frappe.get_doc('Relay Message', row.name))), [])
            found.append(row.name)
            other = next((name for key, names in seen.items() for name in names if key[0] != row.relay_contact), None)
            if len(found) == 2 and other:
                return found[1], found[0], other
        raise unittest.SkipTest('the site has no two readable chats')

    @classmethod
    def tearDownClass(cls):
        import frappe
        cls.secret.stop()
        frappe.db.rollback()
        frappe.set_user('Administrator')
        for name in reversed(cls.tickets):
            frappe.delete_doc('Relay Ticket', name, ignore_permissions=True, force=True)
        frappe.db.commit()
        super().tearDownClass()

    def post(self, method, actor=None, headers=None, **values):
        import requests
        return requests.post(self.base + API + method, json=values, headers={'Authorization': self.tokens[actor or self.operator], **(headers or {})}, timeout=60)

    def good(self, method, actor=None, headers=None, **values):
        response = self.post(method, actor, headers, **values)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()['message']

    def kept(self, actor=None, headers=None, message=None, **values):
        made = self.good('ticket_problems.keep', actor, headers, **{'messages': json.dumps([message or self.message]), 'subject': 'LR copy', 'need': 'Send the LR copy',
                                                                    'request_key': secrets.token_hex(12), **values})
        if made['name'] not in self.tickets:
            self.tickets.append(made['name'])
        import frappe
        frappe.db.rollback()  # See what the site wrote.
        return made

    def signed(self, message):
        import frappe
        from relay_core.mcp_tools import scope
        return {scope.HEADER: message, scope.SIGNATURE: scope.signature(frappe.conf.db_name, message)}

    def test_each_call_answers_with_its_shape(self):
        made = self.kept()
        self.assertEqual(set(made), {'name', 'ticket_status', 'result', 'came_from'})
        self.assertEqual((made['result'], made['came_from']), ('created', None))
        name = made['name']
        self.assertEqual(self.good('ticket_problems.update_need', name=name, need='Call the shop', facts=json.dumps([{'text': 'Bill 12', 'note': True}])),
                         {'name': name, 'need': 'Call the shop', 'facts': [{'text': 'Bill 12', 'note': True}]})
        self.assertEqual(self.good('ticket_problems.update_tags', name=name, tags='[]'), {'name': name, 'tags': []})
        self.assertEqual(self.good('ticket_problems.add_messages', name=name, messages=json.dumps([self.second])),
                         {'name': name, 'messages': [self.message, self.second]})
        import frappe
        kind = frappe.get_all('Relay Ticket Type', pluck='name', limit_page_length=1)[0]
        self.assertEqual(self.good('tickets.update_type', name=name, ticket_type=kind), {'name': name, 'ticket_type': kind})
        self.assertEqual(set(self.good('ticket_problems.keep', messages=[self.second], ticket=name, need='Call again', request_key=secrets.token_hex(12))),
                         {'name', 'ticket_status', 'result', 'came_from'})

    def test_one_message_splits_into_three_and_a_second_tap_into_none(self):
        first = self.kept()['name']
        made = []
        for key in ('a' * 20, 'a' * 20, 'b' * 20):
            row = self.good('ticket_problems.split', name=first, messages=[self.message], subject='Other problem', request_key=key + first)
            self.assertEqual(set(row), {'name', 'ticket_status', 'subject'})
            made.append(row['name'])
        self.tickets.extend(dict.fromkeys(made))
        self.assertEqual((made[0], len(set(made))), (made[1], 2))

    def test_a_split_ticket_never_gets_the_news_of_the_closed_one(self):
        import frappe
        first = self.kept()['name']
        part = self.good('ticket_problems.split', name=first, messages=[self.message], subject='Scheme list', request_key=secrets.token_hex(12))['name']
        self.tickets.append(part)
        self.good('tickets.close_and_release', name=first)
        frappe.db.rollback()
        days = frappe.db.get_single_value('Relay Settings', 'ticket_reopen_days')
        frappe.db.set_single_value('Relay Settings', 'ticket_reopen_days', '0')
        frappe.db.commit()
        try:
            made = self.kept(message=self.second, ticket=first)
        finally:
            frappe.db.set_single_value('Relay Settings', 'ticket_reopen_days', days)
            frappe.db.commit()
        self.assertEqual((made['result'], made['came_from']), ('followed', first))
        self.assertNotEqual(made['name'], part)

    def test_wrong_values_are_refused(self):
        name = self.kept()['name']
        for method, values in {'ticket_problems.update_need': {'need': 'x' * 201}, 'ticket_problems.update_tags': {'tags': '{'},
                               'ticket_problems.add_messages': {'messages': [self.foreign]}, 'ticket_problems.split': {'messages': [], 'subject': 'x'},
                               'tickets.update_type': {'ticket_type': 'No such type'},
                               'ticket_problems.keep': {'messages': [self.message], 'waiting_for': 'nobody', 'request_key': 'k' * 20}}.items():
            with self.subTest(method=method):
                self.assertEqual(self.post(method, name=name, **values).status_code, 417)

    def writes(self, name):
        return {'ticket_problems.update_need': {'name': name, 'need': 'x'}, 'ticket_problems.update_tags': {'name': name, 'tags': []},
                'ticket_problems.add_messages': {'name': name, 'messages': [self.message]},
                'ticket_problems.split': {'name': name, 'messages': [self.message], 'subject': 'x'},
                'ticket_problems.keep': {'messages': [self.message], 'ticket': name, 'request_key': secrets.token_hex(12)},
                'tickets.update_type': {'name': name, 'ticket_type': 'x'}, 'tickets.update_status': {'name': name, 'status': 'x'},
                'tickets.close_and_release': {'name': name}, 'tickets.claim': {'name': name}, 'tickets.assign': {'name': name, 'user': ''},
                'tickets.take': {'name': name}, 'ticket_tags.add_comment': {'name': name, 'body': 'x'},
                'tickets.create': {'subject': 'x', 'messages': [self.message]}, 'ticket_drafts.start': {'name': name, 'draft': secrets.token_hex(12)},
                'ticket_responses.send': {'name': name, 'kind': 'text', 'data': {'text': 'x'}, 'request_key': secrets.token_hex(12)}}

    def test_a_reader_and_an_outsider_change_nothing(self):
        name = self.kept()['name']
        for method, values in self.writes(name).items():
            for actor in (self.reader, self.outsider):
                if (method, actor) != ('ticket_tags.add_comment', self.reader):  # Every reader may leave a note.
                    with self.subTest(method=method, actor=actor):
                        self.assertEqual(self.post(method, actor, **values).status_code, 403)

    def test_the_ai_login_writes_only_in_the_signed_chat_over_plain_http(self):
        import frappe
        name = self.kept()['name']
        before = frappe.db.get_value('Relay Ticket', name, ['modified', 'ticket_status', 'need'])
        for headers in ({}, self.signed(self.foreign), {**self.signed(self.message), 'X-Relay-Scope-Signature': '0' * 64}):
            for method, values in self.writes(name).items():
                with self.subTest(method=method, headers=sorted(headers)):
                    self.assertEqual(self.post(method, self.agent, headers, **values).status_code, 403)
        frappe.db.commit()
        self.assertEqual(frappe.db.get_value('Relay Ticket', name, ['modified', 'ticket_status', 'need']), before)
        signed = self.signed(self.message)
        self.assertEqual(self.good('ticket_problems.update_need', self.agent, signed, name=name, need='Send it today')['need'], 'Send it today')
        self.kept(self.agent, signed)
        self.good('ticket_tags.add_comment', self.agent, signed, name=name, body='Noted')

    def test_the_tab_numbers_follow_the_filters(self):
        import requests
        name = self.kept()['name']
        self.good('ticket_problems.update_tags', name=name, tags=json.dumps(['Counted ' + name]))
        get = lambda method, actor=None, **values: requests.get(self.base + API + method, params=values, timeout=60,
                                                                headers={'Authorization': self.tokens[actor or self.operator]})
        found = get('tickets.tab_counts', tags=json.dumps(['Counted ' + name])).json()['message']
        self.assertEqual(set(found), {'needs_reply', 'waiting', 'mine', 'unassigned'})
        self.assertEqual(found['needs_reply'] + found['waiting'], 1)
        self.assertEqual(get('tickets.tab_counts', tags='[]').json(), get('tickets.tab_counts').json())
        self.assertEqual(get('tickets.directory', tags='[]', ticket_type='[]').status_code, 200)
        self.assertEqual(get('tickets.tab_counts', self.outsider).status_code, 403)


if __name__ == '__main__':
    unittest.main()
