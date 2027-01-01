"""What makes the tools easy for any AI client: forgiving arguments, next steps, channel rules, ready reply arguments."""
import unittest
from unittest.mock import Mock, patch

import relay_core.mcp_tools  # noqa: F401  Registers every tool.
from relay_core.channels import CHANNELS
from relay_core.mcp_tools import channel_rules, coordination, inbox, reach, registry, send, teamwork
from relay_core.mcp_tools.registry import ToolError, check, normalized, with_next_step

CON, KEY = 'RELAY-CON-0000000001', 'agent-key-0001'


def message(number):
    return f'RELAY-MSG-{number:010d}'


class ArgumentTests(unittest.TestCase):
    def accepted(self, tool, **arguments):
        schema = registry.TOOLS[tool].schema
        value = normalized(schema, arguments)
        self.assertIsNone(check(schema, value), tool)
        return value

    def test_null_for_an_optional_field_is_left_out(self):
        self.assertEqual(self.accepted('inbox_list', query='ram', after=None, limit=None), {'query': 'ram'})

    def test_numbers_flags_lists_and_cursors_arrive_in_the_form_models_write(self):
        self.assertEqual(self.accepted('inbox_list', limit='30', starred=True), {'limit': 30, 'starred': 1})
        self.assertEqual(self.accepted('inbox_list', limit=30.0), {'limit': 30})
        self.assertEqual(self.accepted('inbox_list', after={'after': CON}), {'after': CON})
        self.assertEqual(self.accepted('tickets_create', subject='Late', messages=f'["{message(1)}"]')['messages'], [message(1)])

    def test_a_phone_number_may_be_written_with_spaces(self):
        value = self.accepted('chat_send_template', channel='CH-1', number='+91 98000-00001', template='hello', language='en', request_key=KEY)
        self.assertEqual(value['number'], '+919800000001')

    def test_a_wrong_format_says_which_one_is_right(self):
        schema = registry.TOOLS['chat_send_template'].schema
        self.assertIn('country code', check(schema, {'channel': 'CH-1', 'number': 'Asha', 'template': 'hello', 'language': 'en', 'request_key': KEY}))

    def test_template_params_are_taken_as_an_object_or_a_list(self):
        for params in ({'1': 'Asha'}, ['Asha', '12 May']):
            self.accepted('chat_send_template', channel='CH-1', number='919800000001', template='hello', language='en', params=params,
                          request_key=KEY)

    def test_a_confirmation_is_never_converted(self):
        schema = registry.TOOLS['templates_delete'].schema
        for value in ('true', 1):
            self.assertIn('must be true', check(schema, normalized(schema, {'channel': 'CH-1', 'name': 'x', 'confirm': value})))

    def test_a_null_for_a_required_field_and_an_unknown_field_are_still_refused(self):
        schema = registry.TOOLS['messages_list'].schema
        self.assertIsNotNone(check(schema, normalized(schema, {'contact': None})))
        self.assertIn('unknown field', check(schema, normalized(schema, {'contact': CON, 'phone': None})))


class NextStepTests(unittest.TestCase):
    def test_a_known_error_says_what_to_do_and_an_unknown_one_stays(self):
        self.assertIn('chat_send_template', with_next_step('Outside the 24-hour reply window'))
        self.assertIn('new request_key', with_next_step('Request key was already used for different content'))
        self.assertEqual(with_next_step('Something else'), 'Something else')

    def test_a_send_that_did_not_go_out_names_the_next_step(self):
        for status in ('Rejected', 'Failed', 'Uncertain', 'Queued', 'Dispatching'):
            self.assertTrue(coordination.next_step(status)['next_step'])
        self.assertEqual(coordination.next_step('Submitted'), {})


class ChannelRuleTests(unittest.TestCase):
    def test_every_channel_of_the_registry_has_rules(self):
        for name in CHANNELS:
            rules = channel_rules.reply_rules(name)
            self.assertEqual(rules['channel'], name)
            self.assertTrue(rules['rules'])

    def test_an_unknown_channel_gives_nothing_instead_of_whatsapp_rules(self):
        self.assertIsNone(channel_rules.reply_rules('Fax'))
        self.assertEqual(channel_rules.send_tools('Fax', True), [])

    def test_a_new_channel_with_a_window_and_no_templates_needs_no_new_tool(self):
        features = {**CHANNELS['Telegram'].features, 'reply_window_hours': 24, 'templates': False, 'choice_buttons': True}
        with patch.dict(channel_rules.CHANNELS, {'Instagram': Mock(features=features)}):
            self.assertIn('until the customer writes again', channel_rules.rules('Instagram')[0])
            self.assertIn('chat_send_choices', channel_rules.send_tools('Instagram', True))
            self.assertEqual(channel_rules.send_tools('Instagram', False), [])

    def test_a_closed_whatsapp_window_leaves_the_template(self):
        self.assertEqual(channel_rules.send_tools('WhatsApp', False), ['chat_send_template'])
        self.assertIn('chat_send_email', channel_rules.send_tools('Email', True))


class ReplyToTests(unittest.TestCase):
    INCOMING = {'name': message(3), 'channel': 'CH-1', 'sender_endpoint': '919800000001'}
    ITEMS = [{'name': message(3), 'direction': 'Incoming'}, {'name': message(4), 'direction': 'Outgoing', 'channel': 'CH-1'}]

    def test_it_answers_the_last_customer_message_after_the_newest_one(self):
        reply = inbox.reply_to(self.ITEMS, self.INCOMING, 'WhatsApp', {'open': True}, False)
        self.assertEqual((reply['message'], reply['after_message'], reply['channel']), (message(3), message(4), 'CH-1'))
        self.assertIn('chat_send_text', reply['send_with'])

    def test_a_chat_taken_over_by_staff_offers_no_send(self):
        self.assertEqual(inbox.reply_to(self.ITEMS, self.INCOMING, 'WhatsApp', {'open': True}, True)['send_with'], [])
        self.assertIsNone(inbox.reply_to([], None, None, {}, False))

    def test_a_long_text_is_cut_and_marked_in_a_list(self):
        row = inbox.listed({'name': message(1), 'content': 'x' * 10_001})
        self.assertEqual((len(row['content']), row['content_truncated']), (10_000, True))
        self.assertNotIn('content_truncated', inbox.listed({'name': message(1), 'content': 'short'}))


class UnreadPagingTests(unittest.TestCase):
    def read(self, chats, limit, following=None):
        rows = [{'name': f'RELAY-CON-{number:010d}', 'unread': 10} for number in range(chats)]
        page = {'items': rows, 'next': following, 'total': 99}
        texts = {'items': [{'name': message(number), 'direction': 'Incoming'} for number in range(10)]}
        with patch('relay_core.inbox.directory', return_value=page), patch('relay_core.api.messages', return_value=texts):
            return registry.TOOLS['messages_list_unread'].handler(limit=limit)

    def test_next_continues_after_the_last_chat_shown_so_none_is_skipped(self):
        page = self.read(5, 20)
        self.assertEqual(len(page['chats']), 2)
        self.assertEqual(page['next'], {'after': 'RELAY-CON-0000000001'})

    def test_a_page_read_to_its_end_keeps_the_cursor_of_the_list(self):
        self.assertEqual(self.read(2, 20, {'after': 'X'})['next'], {'after': 'X'})
        self.assertIsNone(self.read(1, 20)['next'])


    def test_unread_messages_behind_newer_replies_are_found(self):
        rows = [{'name': message(1), 'direction': 'Incoming'}, *({'name': message(number), 'direction': 'Outgoing'} for number in (2, 3)),
                {'name': message(4), 'direction': 'Incoming'}]
        with patch('relay_core.api.messages', side_effect=lambda contact, limit, channel: {'items': rows[-limit:]}):
            self.assertEqual([row['name'] for row in inbox.unread_of(CON, 2, None)], [message(1), message(4)])


class ReachTests(unittest.TestCase):
    ROWS = [{'channel': 'CH-1', 'type': 'WhatsApp', 'address': '919800000001', 'verified': True},
            {'channel': 'CH-2', 'type': 'Email', 'address': 'asha@example.test', 'verified': True},
            {'channel': 'CH-3', 'type': 'Telegram', 'address': '7', 'verified': False}]

    def reach(self, last, is_open):
        query = Mock(run=Mock(return_value=[{'name': last}] if last else []))
        with patch.object(reach, 'endpoints_of', return_value=self.ROWS), patch('relay_core.timeline.page_query', return_value=query), \
                patch('relay_core.service_window.status', return_value={'open': is_open}):
            return {row['type']: row['send_with'] for row in reach.reachable(CON)}

    def test_each_verified_channel_says_what_gets_through_now(self):
        self.assertEqual(self.reach(message(1), False), {'WhatsApp': ['chat_send_template'],
                                                         'Email': ['chat_send_text', 'chat_send_file', 'chat_send_email']})
        self.assertIn('chat_send_choices', self.reach(message(1), True)['WhatsApp'])

    def test_a_person_who_never_wrote_gets_a_template_or_a_new_email(self):
        self.assertEqual(self.reach(None, False), {'WhatsApp': ['chat_send_template'], 'Email': ['chat_send_email']})


class EmailReplyTests(unittest.TestCase):
    SOURCE = Mock(sender_endpoint='asha@example.test')

    def test_text_goes_into_the_email_thread(self):
        with patch.object(send, 'email_source', return_value=(self.SOURCE, 'mailbox')), \
                patch('relay_core.ticket_responses.send_text', return_value={'status': 'Submitted'}) as reply:
            registry.TOOLS['chat_send_text'].handler(message=message(1), text='Hi', request_key=KEY)
            reply.assert_called_once_with(self.SOURCE, 'mailbox', {'text': 'Hi'}, KEY)
            with self.assertRaisesRegex(ToolError, 'leave out via'):
                registry.TOOLS['chat_send_text'].handler(message=message(1), text='Hi', request_key=KEY, via='CH-2')

    def test_a_file_goes_as_an_attachment_with_the_caption_as_text(self):
        with patch.object(send, 'email_source', return_value=(self.SOURCE, 'mailbox')), \
                patch('relay_core.attachments.upload', return_value={'name': 'FILE-1'}), \
                patch('relay_core.ticket_responses.reply_subject', return_value='Re: Bill'), \
                patch('relay_core.email.send', return_value={'status': 'Submitted'}) as mail:
            registry.TOOLS['chat_send_file'].handler(filename='bill.pdf', content_base64='JVBERg==', media_type='document', request_key=KEY,
                                                     message=message(1), caption='Your bill')
        self.assertEqual(mail.call_args.args, (['asha@example.test'], 'Re: Bill', 'Your bill'))
        self.assertEqual(mail.call_args.kwargs, {'request_key': KEY, 'message': message(1), 'attachment_ids': ['FILE-1']})

    def test_a_file_without_a_caption_is_refused_before_the_upload(self):
        with patch.object(send, 'email_source', return_value=(self.SOURCE, 'mailbox')), patch('relay_core.attachments.upload') as upload, \
                self.assertRaisesRegex(ToolError, 'Give caption'):
            registry.TOOLS['chat_send_file'].handler(filename='bill.pdf', content_base64='JVBERg==', media_type='document', request_key=KEY,
                                                     message=message(1))
        upload.assert_not_called()


class TeamworkTests(unittest.TestCase):
    def test_assigning_a_person_keeps_the_team_and_an_empty_value_clears_it(self):
        database = Mock(get_value=Mock(return_value={'team': 'Sales', 'assigned_to': 'a@example.test'}))
        for given, expected in (({'assigned_to': 'b@example.test'}, ('Sales', 'b@example.test')), ({'team': ''}, ('', 'a@example.test'))):
            with patch('frappe.db', database), patch('relay_core.teams.assign', return_value={}) as assign:
                teamwork.chat_assign(CON, **given)
            assign.assert_called_once_with(CON, *expected)
        with self.assertRaisesRegex(ToolError, 'Give assigned_to or team'):
            teamwork.chat_assign(CON)

    def test_a_report_takes_1_to_31_days(self):
        self.assertEqual([str(day) for day in teamwork.period('2026-12-01', '2026-12-31')], ['2026-12-01', '2026-12-31'])
        for since, until in (('2026-12-02', '2026-12-01'), ('2026-12-01', '2027-01-01')):
            with self.assertRaisesRegex(ToolError, '1 to 31 days'):
                teamwork.period(since, until)

    def test_the_same_report_within_a_minute_is_counted_once_per_user(self):
        cache = {}
        store = Mock(get_value=cache.get, set_value=Mock(side_effect=lambda key, value, expires_in_sec: cache.update({key: value})))
        with patch('frappe.cache', store), patch('relay_core.permissions.require_access') as access, \
                patch.object(teamwork, 'activity', return_value={'incoming': 1}) as count:
            for user in ('a@example.test', 'a@example.test', 'b@example.test'):
                with patch('frappe.session', Mock(user=user)):
                    self.assertEqual(teamwork.reports_activity('2026-12-01', '2026-12-02'), {'incoming': 1})
        self.assertEqual((count.call_count, access.call_count), (2, 3))

    def test_failed_sends_are_part_of_outgoing(self):
        rows = [{'direction': 'Outgoing', 'status': 'Failed', 'messages': 2}, {'direction': 'Outgoing', 'status': 'Sent', 'messages': 5},
                {'direction': 'Incoming', 'status': 'Received', 'messages': 4}]
        self.assertEqual(teamwork.totals(rows), {'incoming': 4, 'outgoing': 7, 'failed': 2})

    def test_a_short_note_key_becomes_one_stable_core_key(self):
        self.assertEqual(inbox.note_key('k' * 16), 'k' * 16)
        self.assertEqual(inbox.note_key(KEY), inbox.note_key(KEY))
        self.assertTrue(16 <= len(inbox.note_key(KEY)) <= 100)

    def test_colleagues_need_a_chat(self):
        with self.assertRaisesRegex(ToolError, 'needs contact'):
            teamwork.chat_options('colleague')


if __name__ == '__main__':
    unittest.main()
