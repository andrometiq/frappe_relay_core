import json
import unittest
from unittest.mock import patch

from frappe import _dict

from relay_core import automatic_texts


class GreetingTests(unittest.TestCase):
    def test_greeting_and_away_texts_of_the_whatsapp_business_app(self):
        for text in ('Thank you for contacting Sample Traders! Please let us know how we can help you.',
                     'Hi, thanks for messaging us. How may we help you today?',
                     "Thank you for your message. We're unavailable right now, but will respond as soon as possible.",
                     'Thank you for your message. We\u2019re away at the moment.',
                     'Thanks for reaching out to Sample Stores. We will get back to you soon.'):
            with self.subTest(text=text):
                self.assertTrue(automatic_texts.is_greeting(text))

    def test_an_unclear_text_is_a_persons(self):
        for text in ('Thank you', 'Thank you for your message', 'Thanks for the statement, please check the balance', 'How can I help you?',
                     'Thank you for contacting us, the balance is wrong. How can we help you correct it?', 'We are closed today', 'Yes', '', None,
                     'Thank you for contacting Sample Traders', 'Thank you for contacting us. How can we help you? ' + 'x' * 600):
            with self.subTest(text=text):
                self.assertFalse(automatic_texts.is_greeting(text))


class MessageTests(unittest.TestCase):
    GREETING = 'Thank you for contacting Sample Traders! How can we help you?'

    def message(self, content, data=None, **context):
        return _dict(direction='Incoming', message_type='text', content=content, relay_contact='contact', channel='channel',
                     sent_at='2027-01-02 10:00:05', message_data=json.dumps(data or {'kind': 'text', 'text': content}),
                     provider_context=json.dumps({'provider': 'WhatsApp', **context}))

    def test_a_tap_a_quote_a_file_and_another_channel_are_a_persons(self):
        self.assertTrue(automatic_texts.is_automatic(self.message(self.GREETING)))
        for message in (self.message(self.GREETING, {'kind': 'text', 'selection_id': 'Yes'}), self.message(self.GREETING, reply_to_message_id='wamid.1'),
                        _dict(self.message(self.GREETING), message_type='image'), self.message(self.GREETING, provider='Telegram'),
                        _dict(self.message(self.GREETING), direction='Outgoing')):
            with self.subTest(message=message):
                self.assertFalse(automatic_texts.is_automatic(message))

    def test_thanks_for_the_contact_alone_need_our_message_right_before(self):
        for ours in (True, False):
            with patch.object(automatic_texts, 'follows_ours', return_value=ours):
                self.assertEqual(automatic_texts.is_automatic(self.message('Thank you for contacting Sample Traders.')), ours)
                self.assertFalse(automatic_texts.is_automatic(self.message('Thank you for contacting me about the bill')))
