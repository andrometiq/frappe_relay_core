import unittest
from unittest.mock import patch

from relay_core import whatsapp
from relay_core.hub import HubError


def rejected():
    error = HubError('rejected')
    error.detail = 'Message template can\'t be edited: You can only edit an active template once in 24 hours.'
    return error


class FailureMessageTests(unittest.TestCase):
    def test_template_editor_sees_the_reason_for_a_template_operation(self):
        with patch.object(whatsapp, 'can_manage', return_value=False):
            self.assertIn('once in 24 hours', whatsapp.failure_message(rejected(), 'templates.update'))

    def test_other_operations_stay_generic_for_non_managers(self):
        with patch.object(whatsapp, 'can_manage', return_value=False):
            self.assertEqual(whatsapp.failure_message(rejected(), 'messages.send'), whatsapp.FAILURE)
            self.assertEqual(whatsapp.failure_message(rejected()), whatsapp.FAILURE)

    def test_managers_see_the_reason(self):
        with patch.object(whatsapp, 'can_manage', return_value=True):
            self.assertIn('once in 24 hours', whatsapp.failure_message(rejected()))
