"""AI hygiene: graceful missing frappe_tools.ai.conversation handling, default API Key auth, and safe summary caps."""
import unittest
from datetime import datetime
from unittest.mock import Mock, patch

from frappe import _dict
from relay_core import ai_reply
from relay_core.ai import adapter, contact_summary, hand_over


class MissingConversationModuleTests(unittest.TestCase):
    def setUp(self):
        self._prev = hand_over._CONVERSATION_AVAILABLE
        hand_over._CONVERSATION_AVAILABLE = None
        self.addCleanup(self._restore)

    def _restore(self):
        hand_over._CONVERSATION_AVAILABLE = self._prev

    def test_hand_over_caches_missing_conversation_module_without_error_logs(self):
        fake = Mock()
        doc = _dict(name='RELAY-MSG-0000000001', direction='Incoming', relay_contact='RELAY-CON-0000000001',
                    channel='RELAY-CH-1', content='Hi', message_type='text',
                    creation=datetime(2026, 12, 1, 10, 0))
        with patch.object(hand_over, 'frappe', fake), \
                patch.object(hand_over.ai_features, 'is_enabled', return_value=True), \
                patch.object(hand_over.features, 'is_automation_allowed', return_value=True), \
                patch('relay_core.opt_out.keywords', return_value=set()), \
                patch('relay_core.campaign_polls.claims', return_value=False), \
                patch('relay_core.campaign_flows.claims', return_value=False):
            self.assertIsNone(hand_over.live_agent_skill(doc))
            self.assertIs(hand_over._CONVERSATION_AVAILABLE, False)
            self.assertFalse(hand_over.handles(doc))
            self.assertFalse(hand_over.handles_safely(doc))
            hand_over.on_message(doc, 'after_insert')
            hand_over.deliver(doc.name)
        fake.log_error.assert_not_called()
        fake.enqueue.assert_not_called()

    def test_ai_reply_handles_missing_conversation_module_cleanly(self):
        fake = Mock()
        anchor = _dict(name='RELAY-MSG-0000000001', relay_contact='RELAY-CON-0000000001', channel='RELAY-CH-1')
        with patch.object(ai_reply, 'frappe', fake), \
                patch.object(ai_reply.ai_features, 'is_enabled', return_value=True), \
                patch.object(ai_reply.features, 'is_automation_allowed', return_value=True), \
                patch.object(ai_reply, 'can_write', return_value=True), \
                patch.object(ai_reply.hand_over, 'newest_customer_message', return_value=anchor), \
                patch.object(ai_reply.hand_over, 'is_group', return_value=False):
            self.assertEqual(ai_reply.blocker('RELAY-CON-0000000001'), 'No live AI agent answers this chat')
            self.assertFalse(ai_reply.is_available('RELAY-CON-0000000001'))
            ai_reply.deliver('RELAY-NOTE-0000000001')
        fake.log_error.assert_not_called()


class AdapterAndSummaryCapsTests(unittest.TestCase):
    def test_default_allowed_auth_types_include_api_key(self):
        fake = Mock()
        fake.db.get_single_value.return_value = None
        with patch.object(adapter, 'frappe', fake):
            self.assertEqual(adapter.allowed_auth_types(), {'ChatGPT Login', 'API Key'})
        fake.db.get_single_value.return_value = 'ChatGPT Login'
        with patch.object(adapter, 'frappe', fake):
            self.assertEqual(adapter.allowed_auth_types(), {'ChatGPT Login'})

    def test_contact_summary_default_caps_are_bounded(self):
        self.assertEqual(contact_summary.MAX_ROLLS_PER_RUN, 100)
        self.assertEqual(contact_summary.MODES['recent'][2], 15)
        self.assertEqual(contact_summary.MODES['daily'][2], 60)


if __name__ == '__main__':
    unittest.main()
