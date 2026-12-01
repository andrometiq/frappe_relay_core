import unittest
from unittest.mock import patch
from frappe import _dict
from relay_core.message_display import add_senders, decorate_messages, mailbox_addresses


class MessageDisplayTests(unittest.TestCase):
    def test_mailbox_identity_is_from_configuration_not_inbound_claims(self):
        channel = {'channel': 'Email', 'title': 'Customer support', 'mailbox_address': 'Support <Support@example.invalid>',
                   'mailbox_aliases': 'Help@example.invalid\nsupport@example.invalid, Sales <sales@example.invalid>'}
        rows = [{'channel': 'Support-001', 'provider_context': '{"from":"customer@example.invalid","mailbox_addresses":["attacker@example.invalid"]}'}]
        decorate_messages(rows, {'Support-001': channel})
        self.assertEqual(rows[0]['channel_title'], 'Customer support')
        self.assertEqual(rows[0]['provider_context']['mailbox_addresses'], ['help@example.invalid', 'sales@example.invalid', 'support@example.invalid'])
        self.assertEqual(rows[0]['provider_context']['from'], 'customer@example.invalid')

    def test_missing_configuration_and_malformed_context_are_safe(self):
        self.assertEqual(mailbox_addresses({}), [])
        for context in ('invalid', '[]', None, {'mailbox_addresses': ['untrusted@example.invalid']}):
            row = {'channel': 'email', 'provider_context': context}
            decorate_messages([row], {'email': {'channel': 'Email'}})
            self.assertEqual(row['provider_context']['mailbox_addresses'], [])
        row = {'channel': 'telegram', 'provider_context': {'provider': 'Telegram'}}
        decorate_messages([row], {'telegram': {'channel': 'Telegram'}})
        self.assertEqual(row['provider_context'], {'provider': 'Telegram'})


class SenderTests(unittest.TestCase):
    def test_an_outgoing_row_names_the_person_who_sent_it_and_automation_is_not_a_person(self):
        actions = [_dict(request_key='K1', owner='anitha@example.invalid', payload='{"tool":"send"}'),
                   _dict(request_key='K2', owner='Administrator', payload='{"flow_run":{"name":"F1"}}'),
                   _dict(request_key='K3', owner='prakash@example.invalid', payload={'automation_run': 'RUN-1'}),
                   _dict(request_key='K7', owner='prakash@example.invalid', payload={'business_event': 'EV-1'}),
                   _dict(request_key='K8', owner='prakash@example.invalid', payload={'routing': {'channel': 'C'}}),
                   _dict(request_key='K9', owner='prakash@example.invalid', payload={'email_values': {'auto_submitted': 1}}),
                   _dict(request_key='K10', owner='prakash@example.invalid', payload={'handoff_notice': True}),
                   _dict(request_key='K12', owner='Administrator', payload={'automation_run': 'RUN-1', 'channel_step': True})]
        messages = [_dict(name='M1', source_key='K1'), _dict(name='M2', source_key='K2'), _dict(name='M3', source_key='K3'),
                    _dict(name='M4', source_key=None), _dict(name='M5', source_key='old-key', legacy_author='old@example.invalid'),
                    _dict(name='M7', source_key='K7'), _dict(name='M8', source_key='K8'), _dict(name='M9', source_key='K9'),
                    _dict(name='M10', source_key='K10'), _dict(name='M11', source_key='campaign-row-key'),
                    _dict(name='M12', source_key='K12')]
        keys = []

        def get_all(doctype, filters, **kwargs):
            if doctype == 'Relay Message Action':
                keys.append(filters['request_key'][1])
                return actions
            return messages
        rows = [{'name': 'M1', 'direction': 'Outgoing'}, {'name': 'M2', 'direction': 'Outgoing'}, {'name': 'M3', 'direction': 'Outgoing'},
                {'name': 'M4', 'direction': 'Outgoing'}, {'name': 'M5', 'direction': 'Outgoing'}, {'name': 'M6', 'direction': 'Incoming'},
                *({'name': name, 'direction': 'Outgoing'} for name in ('M7', 'M8', 'M9', 'M10', 'M11', 'M12'))]
        cards = [{'user': 'anitha@example.invalid', 'name': 'Anitha K', 'image': '/files/a.png'}]
        with patch('frappe.get_all', side_effect=get_all), patch('relay_core.user_profiles.user_cards', return_value=cards) as read, \
                patch('relay_core.message_feedback.add_feedback', side_effect=lambda rows, found: rows) as feedback:
            add_senders(rows)
        read.assert_called_once_with(['anitha@example.invalid', 'old@example.invalid'])
        found = feedback.call_args.args[1]
        self.assertEqual(found['M3'], {'user': 'prakash@example.invalid', 'automatic': True, 'run': 'RUN-1'},
                         'Feedback learns which automation run wrote a message')
        self.assertIsNone(found['M10']['run'], 'A handoff notice is no reply of its run')
        self.assertEqual(found['M12'], {'user': 'Administrator', 'automatic': True, 'run': None},
                         'A fixed channel step message is no AI reply, even when its run later picks a skill')
        self.assertEqual(found['M1'], {'user': 'anitha@example.invalid', 'automatic': False, 'run': None})
        self.assertEqual(keys, [['K1', 'K2', 'K3', 'old-key', 'K7', 'K8', 'K9', 'K10', 'campaign-row-key', 'K12']], 'Actions are read by their unique request key, in one query')
        self.assertEqual(rows[0]['sender'], {'user': 'anitha@example.invalid', 'name': 'Anitha K', 'image': '/files/a.png'})
        for row in rows[1:4]:
            self.assertEqual(row['sender'], {'automated': 1, 'name': 'Automation'}, row['name'])
        self.assertEqual(rows[4]['sender'], {'user': 'old@example.invalid', 'name': 'old@example.invalid', 'image': ''},
                         'A message without a send action names its import author')
        self.assertNotIn('sender', rows[5], 'The contact sends incoming messages')
        for row in rows[6:]:
            self.assertEqual(row['sender'], {'automated': 1, 'name': 'Automation'},
                             row['name'] + ': business events, routing, automatic email, handoff notices and action-less system sends are Automation')

    def test_business_inbox_messages_carry_the_import_author(self):
        import inspect
        from relay_core import business_inbox
        source = inspect.getsource(business_inbox.messages)
        self.assertIn("'send_group','legacy_author']", source)
        self.assertIn('add_senders(decorate_messages(items, channel_docs))', source)

    def test_rows_without_outgoing_messages_read_no_sender_but_get_their_feedback(self):
        rows = [{'name': 'M1', 'direction': 'Incoming'}]
        with patch('frappe.get_all') as get_all, \
                patch('relay_core.message_feedback.add_feedback', side_effect=lambda rows, found: rows) as feedback:
            self.assertEqual(add_senders(rows), rows)
        get_all.assert_not_called()
        feedback.assert_called_once_with(rows, {})


class ChannelStepMarkerTests(unittest.TestCase):
    def test_a_fixed_channel_step_send_carries_the_marker_and_other_sends_do_not(self):
        from relay_core import messaging
        source = _dict(name='M1', business_doctype=None, business_name=None)

        class Captured(Exception):
            pass

        def capture(payload, *args):
            raise Captured(payload)
        payloads = []
        with patch.object(messaging, 'readable_source', return_value=(source, _dict(), {})), \
                patch.object(messaging, 'prepare', return_value=('whatsapp.execute', {}, 'Closed now')), \
                patch.object(messaging, 'delivery_snapshot', side_effect=capture), \
                patch.object(messaging, 'request_hash', return_value='key'):
            for marked in (True, False):
                token = messaging.outgoing_step.set(marked)
                try:
                    messaging.send_one('M1', 'text', {'text': 'Closed now'}, 'request-key')
                except Captured as error:
                    payloads.append(error.args[0])
                finally:
                    messaging.outgoing_step.reset(token)
        self.assertTrue(payloads[0]['channel_step'])
        self.assertNotIn('channel_step', payloads[1], 'Other sends keep their payload unchanged')

    def test_the_channel_pipeline_marks_only_its_fixed_step_messages(self):
        import inspect
        from relay_core.automation import channel
        source = inspect.getsource(channel)
        self.assertIn("outgoing_step.set(True)", source)
        self.assertIn("result = send_reply(message, row['message'])", source.split('outgoing_step.set(True)')[1].split('finally')[0])
