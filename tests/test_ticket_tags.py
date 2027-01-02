"""Ticket tags and notifications service boundary tests; no site data is created."""
import importlib.util
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import Mock, patch

import relay_core.inbound  # noqa: F401  Loads with the real frappe, before the tests replace it.


class TicketTagTests(unittest.TestCase):
    def setUp(self):
        self.types = self.enterContext(patch('relay_core.business_access.allowed_types', return_value=set()))
        def throw(message, exception=ValueError): raise exception(message)
        self.logs = Mock()
        self.f = types.SimpleNamespace(throw=throw, whitelist=lambda **kw: lambda fn: fn, PermissionError=PermissionError,
            parse_json=__import__('json').loads, session=types.SimpleNamespace(user='author@example.invalid'), get_roles=Mock(return_value=[]),
            db=types.SimpleNamespace(get_value=Mock(return_value=1)), has_permission=Mock(return_value=True),
            publish_realtime=Mock(), utils=types.SimpleNamespace(get_fullname=lambda user: user.split('@')[0].title()))
        self.tickets = types.ModuleType('relay_core.tickets')
        self.tickets.permission = Mock(return_value=True)
        self.tickets._episode_transition = types.SimpleNamespace(get=lambda: None)
        log_module = types.ModuleType('notification_log')
        log_module.make_notification_logs = self.logs
        modules = {'frappe': self.f, 'relay_core.tickets': self.tickets,
                   'relay_core.permissions': types.SimpleNamespace(require_access=Mock()),
                   'relay_core.api': types.SimpleNamespace(validate_reference=Mock()),
                   'frappe.desk.doctype.notification_log.notification_log': log_module}
        self.modules = patch.dict(sys.modules, modules)
        self.modules.start()
        self.addCleanup(self.modules.stop)
        spec = importlib.util.spec_from_file_location('tested_ticket_tags', Path('relay_core/ticket_tags.py'))
        self.module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.module)

    def ticket(self, assigned_to=None, previous=None):
        doc = types.SimpleNamespace(name='TKT-00001', subject='Refund <late>', assigned_to=assigned_to,
            get_doc_before_save=lambda: previous)
        doc.get = lambda key, default=None: getattr(doc, key, default)
        return doc

    def test_message_business_rejects_cross_business_and_unreadable_records(self):
        self.f.get_doc = lambda doctype, name: name
        records = {'one': ('Customer', 'LOCAL-1'), 'two': ('Customer', 'LOCAL-2'), 'unfiled': None}
        with patch('relay_core.business_access.reference', side_effect=records.get) as reference:
            with self.assertRaisesRegex(ValueError, 'same business'):
                self.module.message_business(['one', 'two'])
            with self.assertRaises(PermissionError): self.module.message_business(['one'])
            self.types.return_value = {'Customer'}
            self.assertEqual(self.module.message_business(['one', 'one']), ('Customer', 'LOCAL-1'))
            self.assertEqual(self.module.message_business(['unfiled']), (None, None))
        reference.assert_called_with('unfiled')

    def test_user_list_rejects_duplicates_wrong_types_and_too_many(self):
        self.assertEqual(self.module.user_list('["a@example.invalid"]'), ['a@example.invalid'])
        self.assertEqual(self.module.user_list(None), [])
        for values in (['a', 'a'], [1], [''], ['u%s' % i for i in range(11)], {'user': 'a'}):
            with self.assertRaises(ValueError): self.module.user_list(values)

    def test_a_new_assignee_is_notified_once(self):
        previous = self.ticket(assigned_to='old@example.invalid')
        doc = self.ticket(assigned_to='owner@example.invalid', previous=previous)
        self.module.on_update(doc)
        [(assigned, users)] = [entry.args for entry in self.logs.call_args_list]
        self.assertEqual((assigned['type'], users), ('Assignment', ['owner@example.invalid']))
        self.assertEqual(assigned['link'], '/relay#/tickets?ticket=TKT-00001')
        self.assertIn('Refund &lt;late&gt;', assigned['subject'])
        notice = self.f.publish_realtime.call_args_list[0]
        self.assertEqual(notice.args[0], 'relay_ticket_notice')
        self.assertEqual(notice.kwargs['user'], 'owner@example.invalid')
        self.assertEqual(notice.args[1]['subject'], 'Refund <late>')

    def test_only_newly_mentioned_people_are_notified(self):
        person = lambda user: types.SimpleNamespace(user=user)
        previous = self.ticket()
        previous.watchers = [person('known@example.invalid')]
        doc = self.ticket(previous=previous)
        doc.watchers = [person('known@example.invalid'), person('new@example.invalid')]
        self.module.on_update(doc)
        [(mention, users)] = [entry.args for entry in self.logs.call_args_list]
        self.assertEqual((mention['type'], users), ('Mention', ['new@example.invalid']))
        self.logs.reset_mock()
        previous.watchers = doc.watchers
        self.module.on_update(doc)
        self.logs.assert_not_called()

    def test_notifications_skip_actor_and_users_without_access(self):
        self.tickets.permission.side_effect = lambda doc, user: user != 'blocked@example.invalid'
        sent = self.module.notify(self.ticket(), ['author@example.invalid', 'blocked@example.invalid', 'ok@example.invalid'],
                                  'Mention', 'Author tagged you on a ticket')
        self.assertEqual(sent, ['ok@example.invalid'])
        self.logs.reset_mock()
        self.assertEqual(self.module.notify(self.ticket(), ['author@example.invalid'], 'Mention', 'x'), [])
        self.logs.assert_not_called()

    def test_internal_episode_saves_stay_silent(self):
        doc = self.ticket(assigned_to='owner@example.invalid')
        self.tickets._episode_transition = types.SimpleNamespace(get=lambda: doc)
        self.module.on_update(doc)
        self.logs.assert_not_called()

    def test_comment_rejects_empty_body_and_inaccessible_mention_before_writing(self):
        self.f.get_doc = Mock()
        with self.assertRaises(ValueError): self.module.add_comment('TKT-00001', '  ')
        ticket = self.ticket()
        ticket.check_permission = Mock()
        self.f.get_doc.return_value = ticket
        self.tickets.permission.return_value = False
        with self.assertRaises(PermissionError):
            self.module.add_comment('TKT-00001', 'Please check', ['blocked@example.invalid'])
        self.assertEqual(self.f.get_doc.call_count, 1)

    def test_readers_comment_but_only_writers_mention(self):
        ticket = self.ticket(); ticket.check_permission = Mock()
        self.f.get_doc = Mock(side_effect=lambda value, *args, **kwargs: Mock() if isinstance(value, dict) else ticket)
        self.tickets.permission.return_value = True
        with patch.dict(sys.modules, {'relay_core.realtime': types.SimpleNamespace(changed=Mock())}):
            self.module.insert_comment('TKT-00001', 'Checked the stock', [])
            ticket.check_permission.assert_called_once_with('read')
            ticket.check_permission.reset_mock()
            self.module.insert_comment('TKT-00001', 'Please check @Local agent', ['agent@example.invalid'])
            ticket.check_permission.assert_called_once_with('write')
            ticket.check_permission.side_effect = PermissionError
            with self.assertRaises(PermissionError):
                self.module.insert_comment('TKT-00001', 'Please check @Local agent', ['agent@example.invalid'])

    def test_the_ai_that_answers_customers_needs_the_write_check_for_a_note(self):
        ticket = self.ticket(); ticket.check_permission = Mock()
        self.f.get_doc = Mock(side_effect=lambda value, *args, **kwargs: Mock() if isinstance(value, dict) else ticket)
        self.f.get_roles.return_value = ['Relay Scoped Agent']
        with patch.dict(sys.modules, {'relay_core.realtime': types.SimpleNamespace(changed=Mock())}):
            self.module.insert_comment('TKT-00001', 'Done', [])
        ticket.check_permission.assert_called_once_with('write')

    def test_a_mention_on_a_ticket_without_a_chat_lets_the_person_read_it(self):
        ticket = self.ticket(); ticket.check_permission = Mock(); ticket.save = Mock()
        ticket.business_name, ticket.messages, ticket.watchers = 'LOCAL-C1', [], []
        ticket.append = lambda field, row: ticket.watchers.append(types.SimpleNamespace(**row))
        self.f.get_doc = Mock(side_effect=lambda value, *args, **kwargs: Mock() if isinstance(value, dict) else ticket)
        self.tickets.permission.side_effect = lambda doc, user: user in {row.user for row in getattr(doc, 'watchers', [])} or user == 'teammate@example.invalid'
        with patch.dict(sys.modules, {'relay_core.realtime': types.SimpleNamespace(changed=Mock())}):
            self.module.insert_comment('TKT-00001', 'Please check', ['outsider@example.invalid', 'teammate@example.invalid'])
        self.assertEqual([row.user for row in ticket.watchers], ['outsider@example.invalid'], 'Only people who cannot read it are added')
        ticket.save.assert_called_once_with()
        [(mention, users)] = [entry.args for entry in self.logs.call_args_list]
        self.assertEqual(users, ['teammate@example.invalid'], 'The ticket save already notified the new watcher')
        chat = self.ticket(); chat.check_permission = Mock(); chat.save = Mock()
        chat.business_name, chat.messages = 'LOCAL-C1', [types.SimpleNamespace(message='RELAY-MSG-0000000001')]
        self.f.get_doc = Mock(side_effect=lambda value, *args, **kwargs: Mock() if isinstance(value, dict) else chat)
        with self.assertRaises(PermissionError):
            self.module.insert_comment('TKT-00001', 'Please check', ['outsider@example.invalid'])
        chat.save.assert_not_called()

    def test_a_repeated_comment_request_key_adds_the_comment_once(self):
        import contextlib
        import relay_core
        ticket = self.ticket(); ticket.check_permission = Mock()
        comment = Mock()
        self.f.get_doc = Mock(side_effect=lambda value, *args, **kwargs: comment if isinstance(value, dict) else ticket)
        cache = {}
        self.f.cache = types.SimpleNamespace(get_value=cache.get, set_value=lambda key, value, expires_in_sec: cache.__setitem__(key, value))
        self.f.db.commit = Mock()
        self.f.get_all = Mock(return_value=[])
        self.tickets.read = Mock()
        locks = types.SimpleNamespace(lock=Mock(side_effect=lambda *args, **kwargs: contextlib.nullcontext()))
        messaging = types.SimpleNamespace(request_hash=lambda key: 'user-' + key)
        with patch.object(relay_core, 'locks', locks, create=True), \
                patch.dict(sys.modules, {'relay_core.messaging': messaging, 'relay_core.realtime': types.SimpleNamespace(changed=Mock())}):
            for _ in range(2):
                self.assertEqual(self.module.add_comment('TKT-00001', 'Please call Acme Textiles', request_key='key-1'), [])
            self.module.add_comment('TKT-00001', 'Please call Acme Textiles', request_key='key-2')
        self.assertEqual(comment.insert.call_count, 2)
        self.assertEqual(self.f.db.commit.call_count, 2)
        self.assertEqual(sorted(cache), ['relay-ticket-comment:user-key-1', 'relay-ticket-comment:user-key-2'])


if __name__ == '__main__':
    unittest.main()
