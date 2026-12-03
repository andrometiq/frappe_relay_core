"""Message lines for AI summaries: the six fields, sender names and redacted secrets."""
import datetime
import unittest
from unittest.mock import patch

from frappe import _dict
from relay_core.ai import memory

TODAY = datetime.date(2026, 10, 28)


def message(number, address, text, direction='Incoming', **values):
    at = datetime.datetime.combine(TODAY, datetime.time(10, number % 60))
    row = _dict(name=f'RELAY-MSG-{number:010d}', relay_contact='R-' + address, channel='CH-1', direction=direction,
                sent_at=at, creation=at, content=text, message_data={'kind': 'text', 'text': text}, transcript=None,
                business_doctype='Customer', business_name='C1', sender_endpoint=address, owner='staff@example.com',
                legacy_author=None, legacy_triage=0)
    return _dict(row, **values)


class MessageLineTests(unittest.TestCase):
    def setUp(self):
        self.name = self.enterContext(patch.object(memory, 'display_name', return_value=None))
        self.user = self.enterContext(patch.object(memory, 'user_name', side_effect=lambda user: user))
        self.enterContext(patch.object(memory, 'team_label', return_value='Acme team'))

    def test_an_event_line_has_the_six_fields_and_no_inner_separator(self):
        row = message(1, '919800000001', 'Need invoice | copy', message_data={
            'kind': 'document', 'attachment': 'FILE-9', 'media': {'filename': 'SINV-1.pdf'}, 'caption': 'Need invoice | copy'})
        line = memory.event_line(row, 'WhatsApp')
        self.assertEqual(line, '2026-10-28 10:01 | WhatsApp | 919800000001 | Need invoice copy | FILE-9 | -')
        self.name.return_value = 'Kestrel Traders'
        self.assertIn('| Kestrel Traders |', memory.event_line(row, 'WhatsApp'), 'Incoming lines name the contact')
        reply = memory.event_line(message(2, '919800000001', 'Sent', direction='Outgoing'), 'WhatsApp')
        self.assertIn('| staff@example.com |', reply)

    def test_system_senders_get_the_team_label_and_users_their_full_name(self):
        line = memory.event_line(message(1, 'A', 'Sent', direction='Outgoing', owner='Administrator'), 'WhatsApp')
        self.assertIn('| Acme team |', line)
        self.user.side_effect = {'old@example.com': 'Old Staff'}.get
        line = memory.event_line(message(2, 'A', 'Sent', direction='Outgoing', owner='Administrator',
                                         legacy_author='old@example.com'), 'WhatsApp')
        self.assertIn('| Old Staff |', line)

    def test_secrets_are_redacted_before_the_model_reads_them(self):
        cases = {'My password: hunter2 please': 'My password: [redacted] please',
                 'Your OTP is 123456.': 'Your OTP is [redacted].', '4821 is your OTP': '[redacted] is your OTP',
                 'api_key=sk-abc123 token: xyz': 'api_key=[redacted] token: [redacted]',
                 'password Abc@123 reset': 'password [redacted] reset',
                 'Authorization Bearer abcdefgh12345': 'Authorization Bearer [redacted]',
                 'Forgot my password, ship 12 boxes to 641001': 'Forgot my password, ship 12 boxes to 641001'}
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(memory.redact(text), expected)
        line = memory.event_line(message(1, 'A', 'Login OTP 998877 for SO-1'), 'WhatsApp')
        self.assertIn('Login OTP [redacted] for SO-1', line)
        self.assertNotIn('998877', line)


if __name__ == '__main__':
    unittest.main()
