"""Give response from a ticket: chat checks, template approval, message link and ticket comment; no site data."""
import importlib.util
import json
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import Mock, patch

import relay_core.inbound  # noqa: F401  Loads with the real frappe, before the tests replace it.

import relay_core


class Refused(Exception):
    pass


class TicketResponseTests(unittest.TestCase):
    def setUp(self):
        def throw(message, exception=Refused): raise exception(message)
        self.rows = [types.SimpleNamespace(name='MSG-1', direction='Incoming')]
        self.ticket = types.SimpleNamespace(name='TKT-00001', conversation_key=None,
            messages=[types.SimpleNamespace(message='MSG-1')], check_permission=Mock(), save=Mock())
        self.ticket.get = lambda key, default=None: getattr(self.ticket, key, default)
        self.ticket.append = lambda table, row: self.ticket.messages.append(types.SimpleNamespace(**row))
        self.cache = {}
        self.f = types.SimpleNamespace(throw=throw, whitelist=lambda **kw: lambda fn: fn,
            PermissionError=PermissionError, ValidationError=Refused,
            get_doc=Mock(return_value=self.ticket), get_all=Mock(side_effect=lambda *a, **kw: self.rows),
            clear_messages=Mock(),
            cache=types.SimpleNamespace(get_value=self.cache.get,
                set_value=lambda key, value, expires_in_sec=None: self.cache.__setitem__(key, value)),
            db=types.SimpleNamespace(get_value=Mock(return_value='Order is on the way'), savepoint=Mock(),
                rollback=Mock(), commit=Mock()))
        self.source = types.SimpleNamespace(name='MSG-1', relay_contact='C1', sender_endpoint='919800000001',
            direction='Incoming', content='Where is my order?', provider_context='{}', message_data='{}',
            business_doctype='Customer', business_name='CUST-1')
        self.source.get = lambda key, default=None: getattr(self.source, key, default)
        self.channel = types.SimpleNamespace(name='CH-1', channel='WhatsApp', label='Shop', title='Shop')
        self.messaging = types.SimpleNamespace(readable_source=Mock(side_effect=lambda name: (self.source, self.channel, {})),
            object_value=lambda value: json.loads(value) if isinstance(value, str) else value,
            send=Mock(return_value={'action': 'ACT-1', 'status': 'Submitted', 'message': 'MSG-2'}))
        self.window = types.SimpleNamespace(status=Mock(return_value={'open': False}))
        self.comments = Mock()
        self.starts = types.SimpleNamespace(send=Mock(return_value={'action': 'ACT-2', 'status': 'Submitted', 'message': 'MSG-3'}))
        self.template = {'name': 'order_update', 'language': 'en', 'status': 'APPROVED'}
        self.templates = types.SimpleNamespace(definition=Mock(side_effect=lambda *args: self.template))
        self.email = types.SimpleNamespace(send=Mock(return_value={'action': 'ACT-3', 'status': 'Submitted', 'message': 'MSG-4'}))
        modules = {'frappe': self.f, 'relay_core.messaging': self.messaging, 'relay_core.service_window': self.window,
                   'relay_core.api': types.SimpleNamespace(validate_reference=Mock()),
                   'relay_core.permissions': types.SimpleNamespace(require_access=Mock()),
                   'relay_core.ticket_tags': types.SimpleNamespace(insert_comment=self.comments),
                   'relay_core.conversation_start': self.starts, 'relay_core.whatsapp_templates': self.templates,
                   'relay_core.email': self.email,
                   'relay_core.tickets': types.SimpleNamespace(customer_text=lambda value: value)}
        self.enterContext(patch.dict(sys.modules, modules))
        for name in ('messaging', 'service_window'):
            self.enterContext(patch.object(relay_core, name, modules['relay_core.' + name], create=True))
        spec = importlib.util.spec_from_file_location('tested_ticket_responses', Path('relay_core/ticket_responses.py'))
        self.module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.module)

    def test_a_text_response_goes_through_the_chat_send_and_is_linked_with_a_comment(self):
        result = self.module.send('TKT-00001', 'text', '{"text": "It ships today"}', 'key-1')
        self.assertEqual(result['message'], 'MSG-2')
        self.messaging.send.assert_called_once_with('MSG-1', 'text', {'text': 'It ships today'}, 'key-1', quote=0)
        self.ticket.check_permission.assert_called_once_with('write')
        self.assertEqual([row.message for row in self.ticket.messages], ['MSG-1', 'MSG-2'])
        self.ticket.save.assert_called_once()
        self.comments.assert_called_once_with('TKT-00001', 'Responded via text\nOrder is on the way', [])

    def test_a_repeated_request_links_and_comments_once(self):
        for _ in range(2):
            self.module.send('TKT-00001', 'text', {'text': 'It ships today'}, 'key-1')
        self.assertEqual([row.message for row in self.ticket.messages], ['MSG-1', 'MSG-2'])
        self.comments.assert_called_once()

    def test_a_send_that_meets_another_write_starts_again_with_the_same_key(self):
        inbound = relay_core.inbound
        sent = self.messaging.send.return_value
        self.messaging.send.side_effect = [inbound.frappe.QueryDeadlockError, sent]
        with patch.object(inbound.frappe, 'db', Mock()) as db:
            self.assertEqual(self.module.send('TKT-00001', 'text', {'text': 'It ships today'}, 'key-1'), sent)
        db.rollback.assert_called_once_with()
        self.assertEqual([call.args[3] for call in self.messaging.send.call_args_list], ['key-1', 'key-1'])
        self.comments.assert_called_once()

    def test_a_ticket_that_refuses_the_link_still_gets_the_comment_once(self):
        self.ticket.save.side_effect = Refused('Ticket scope must match its conversation')
        for _ in range(2):
            self.module.record('TKT-00001', 'MSG-2', 'text')
        self.f.db.rollback.assert_called_once_with(save_point='ticket_response')
        self.comments.assert_called_once()

    def test_a_chat_outside_the_users_scope_or_a_ticket_without_write_sends_nothing(self):
        self.messaging.readable_source.side_effect = PermissionError('Not permitted')
        with self.assertRaises(PermissionError):
            self.module.send('TKT-00001', 'text', {'text': 'Hi'}, 'key-1')
        self.ticket.check_permission.side_effect = PermissionError('Not permitted')
        with self.assertRaises(PermissionError):
            self.module.options('TKT-00001')
        self.messaging.send.assert_not_called()
        self.comments.assert_not_called()

    def test_a_closed_window_offers_only_templates_and_refuses_one_that_is_not_approved(self):
        self.assertEqual(self.module.options('TKT-00001')['kinds'], ['template'])
        self.template = dict(self.template, status='PENDING')
        with self.assertRaisesRegex(Refused, 'approved template'):
            self.module.send('TKT-00001', 'template', {'name': 'order_update', 'language': 'en', 'components': []}, 'key-2')
        self.template = None
        with self.assertRaisesRegex(Refused, 'approved template'):
            self.module.send('TKT-00001', 'template', {'name': 'missing', 'language': 'en'}, 'key-2')
        self.starts.send.assert_not_called()

    def test_each_channel_offers_what_it_supports(self):
        for name, kinds, hours in (('WhatsApp', ['template'], 24), ('Telegram', ['text'], None), ('Email', ['text'], None)):
            with self.subTest(channel=name):
                self.channel.channel = name
                options = self.module.options('TKT-00001')
                self.assertEqual((options['provider'], options['kinds'], options['window_hours']), (name, kinds, hours))

    def test_an_approved_template_goes_through_the_chat_endpoint_and_names_the_template(self):
        self.f.db.get_value.side_effect = lambda doctype, *args, **kw: 'END-1' if doctype == 'Relay Contact Endpoint' else 'Order update'
        data = {'name': 'order_update', 'language': 'en', 'components': []}
        self.module.send('TKT-00001', 'template', data, 'key-2')
        self.starts.send.assert_called_once_with('C1', 'END-1', 'template', data, 'key-2', 'Customer', 'CUST-1')
        self.comments.assert_called_once_with('TKT-00001', 'Responded via template order_update\nOrder update', [])

    def test_other_channels_take_text_only_and_email_replies_on_the_thread_subject(self):
        self.channel.channel = 'Email'
        self.assertEqual(self.module.options('TKT-00001')['kinds'], ['text'])
        with self.assertRaisesRegex(Refused, 'text'):
            self.module.send('TKT-00001', 'template', {'name': 'order_update', 'language': 'en'}, 'key-3')
        self.source.message_data = '{"email": {"subject": "Order 42"}}'
        self.module.send('TKT-00001', 'text', {'text': 'It ships today'}, 'key-3')
        self.email.send.assert_called_once_with(['919800000001'], 'Re: Order 42', 'It ships today',
                                                request_key='key-3', message='MSG-1')

    def test_the_newest_linked_customer_message_is_the_source(self):
        self.ticket.messages = [types.SimpleNamespace(message=name) for name in ('MSG-1', 'MSG-5', 'MSG-6')]
        self.rows = [types.SimpleNamespace(name='MSG-6', direction='Outgoing'),
                     types.SimpleNamespace(name='MSG-5', direction='Incoming')]
        self.module.options('TKT-00001')
        self.messaging.readable_source.assert_called_with('MSG-5')
        self.ticket.messages = []
        with self.assertRaisesRegex(Refused, 'no chat'):
            self.module.options('TKT-00001')


if __name__ == '__main__':
    unittest.main()
