"""The MCP tools of flows and message flow campaigns: what they ask for, what they refuse, and that sending needs a yes."""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import relay_core.mcp_tools  # noqa: E402,F401  Registers every tool.
from relay_core.flows.contracts import KINDS  # noqa: E402
from relay_core.flows.examples import EXAMPLES  # noqa: E402
from relay_core.flows.trial import simulate  # noqa: E402
from relay_core.mcp_tools import registry  # noqa: E402

KEY = 'flow-save-0001'


def tool(name):
    return registry.TOOLS[name]


class TextTests(unittest.TestCase):
    """Points A14, A15, A16 and C6 of the MCP audit."""

    def test_saving_a_new_flow_takes_a_request_key_and_old_clients_may_leave_it_out(self):
        entry = tool('flows_save')
        self.assertTrue(entry.once)
        self.assertEqual(entry.schema['required'], ['values'])
        self.assertIn('request_key', entry.description)
        with patch('relay_core.flows.service.save', Mock(return_value={})) as save:
            entry.handler(values={'title': 'A'}, request_key=KEY)
            entry.handler(values={'title': 'B'})
        self.assertEqual([call.args[0]['title'] for call in save.call_args_list], ['A', 'B'])
        self.assertNotIn('request_key', save.call_args.kwargs)

    def test_disable_is_named_as_the_safe_direction(self):
        self.assertIn('disable is the safe direction', tool('flows_publish').description)

    def test_free_objects_have_an_example_and_the_start_time_a_format_and_a_time_zone(self):
        fields = tool('campaigns_create').schema['properties']
        for name in ('rows', 'message', 'mapping', 'buttons'):
            self.assertIn('such as', fields[name]['description'], name)
        text = tool('campaigns_control').schema['properties']['scheduled_at']['description']
        self.assertIn('YYYY-MM-DD HH:MM:SS', text)
        self.assertIn('time zone of the site', text)

    def test_campaigns_name_the_channel_rules(self):
        self.assertIn('bulk_campaigns', tool('campaigns_create').description)
        self.assertIn('campaign_flows', tool('campaigns_create').description)


class GuideTests(unittest.TestCase):
    def test_the_guide_explains_every_kind_and_setting(self):
        with patch('relay_core.flows.examples.require'), patch('frappe.session', SimpleNamespace(user='office@example.invalid')):
            result = tool('flows_guide').handler(example='balance_confirmation')
        for word in (*KINDS, 'reminders', 'timeout', 'wrong', 'error_text', 'outcome', 'quiet_from', 'late_text', 'colors', 'request_key', 'execution_user', '2, 3 and 19'):
            self.assertIn(f'{word}', result['guide'])
        self.assertEqual(result['example']['execution_user'], 'office@example.invalid')
        self.assertEqual(result['example']['nodes'], EXAMPLES['balance_confirmation']['nodes'])
        self.assertEqual([row['name'] for row in result['examples']], list(EXAMPLES))


class TryTests(unittest.TestCase):
    def test_moves_are_played_by_the_real_rules(self):
        nodes, moves = EXAMPLES['balance_confirmation']['nodes'], [{'answer': 'No'}, {'answer': 'Bill not received'}]
        self.assertIsNone(registry.check(tool('flows_try').schema, {'nodes': nodes, 'moves': moves}))
        with patch('relay_core.flows.trial.run', side_effect=lambda nodes, settings, moves, row, texts=None: simulate(nodes, settings, moves, row, texts=texts)), \
                patch('relay_core.flows.trial.only_channel', return_value=None) as only, patch('relay_core.flows.trial.known_texts') as known:
            played = tool('flows_try').handler(nodes=nodes, moves=moves, template={'name': 'statement', 'language': 'en'})
            self.assertEqual(played['outcome'], 'Not confirmed')
            self.assertIn('Pass channel, the channel that sends these templates.', played['hint'])
            known.assert_not_called()
            only.return_value, known.return_value = 'Main-001', {'campaign': {'text': 'Is {{1}} correct?'}}
            played = tool('flows_try').handler(nodes=nodes, moves=moves, template={'name': 'statement', 'language': 'en'})
            self.assertEqual((played['lines'][0]['text'], known.call_args.args[0]), ('Is [body_1] correct?', 'Main-001'))
            self.assertNotIn('hint', played)
            known.return_value = {}
            self.assertIn('Pass template, the campaign template', tool('flows_try').handler(nodes=nodes)['hint'])

    def test_a_saved_flow_is_read_and_something_must_be_given(self):
        with self.assertRaisesRegex(registry.ToolError, 'name of a saved flow or its nodes'):
            tool('flows_try').handler()
        with patch('relay_core.flows.service.read', return_value={'nodes': '[1]', 'settings': '{"late_text": "x"}'}), \
                patch('relay_core.flows.trial.run') as run:
            tool('flows_try').handler(name='F1')
            self.assertEqual((run.call_args.args[0], run.call_args.kwargs['settings']), ('[1]', '{"late_text": "x"}'))
            tool('flows_try').handler(name='F1', nodes=[2])
            self.assertEqual((run.call_args.args[0], run.call_args.kwargs['settings']), ([2], '{"late_text": "x"}'))

    def test_a_move_is_one_known_thing(self):
        check = lambda move: registry.check(tool('flows_try').schema, {'name': 'F1', 'moves': [move]})  # noqa: E731
        self.assertIn('must be true', check({'silence': False}))
        self.assertIn('unknown field', check({'jump': 1}))


class CampaignTests(unittest.TestCase):
    ROWS = [{'phone': '919000000001', '1': 'Asha'}]

    def test_an_ordinary_campaign_is_created_as_before(self):
        with patch('relay_core.bulk_campaigns.create_with_rows') as create:
            tool('campaigns_create').handler(title='News', channel='CH', rows=self.ROWS, template_name='hello', language='en')
        self.assertEqual(create.call_args.kwargs, {'message': None, 'template_name': 'hello', 'language': 'en', 'mapping': None,
                                                   'start': 0, 'channel': 'CH', 'reply_window_hours': 72})

    def test_a_flow_campaign_is_a_draft_with_its_buttons(self):
        buttons = {'Yes': 'confirmed', 'No': 'reason'}
        with patch('relay_core.bulk_campaigns.create_with_rows') as create:
            tool('campaigns_create').handler(title='Balance', channel='CH', rows=self.ROWS, template_name='t', language='en', flow='F1', buttons=buttons)
            self.assertEqual({key: create.call_args.kwargs[key] for key in ('flow', 'buttons', 'start')}, {'flow': 'F1', 'buttons': buttons, 'start': 0})
            with self.assertRaisesRegex(registry.ToolError, 'buttons needs flow'):
                tool('campaigns_create').handler(title='Balance', channel='CH', rows=self.ROWS, buttons=buttons)

    def test_an_answer_needs_its_question(self):
        with patch('relay_core.campaign_flow_report.report') as report:
            for given in ({'variable': 'reason'}, {'answer': 'No'}):
                with self.assertRaisesRegex(registry.ToolError, 'variable and answer together'):
                    tool('campaigns_answers').handler(name='Balance', **given)
            report.assert_not_called()

    def test_every_flow_control_needs_the_users_yes(self):
        entry = tool('campaigns_flow_control')
        self.assertEqual((entry.safety, tool('campaigns_answers').safety, tool('flows_try').safety), (registry.SEND, registry.READ, registry.READ))
        self.assertIn('confirm is required', registry.check(entry.schema, {'name': 'Balance', 'action': 'close'}))
        self.assertIn('must be true', registry.check(entry.schema, {'name': 'Balance', 'action': 'close', 'confirm': False}))


class CheckTests(unittest.TestCase):
    """campaigns_validate tells a check that still runs from a finished one with nobody to send to."""

    def check(self, live=(0, 0), **campaign):
        row = {'name': 'Promo', 'status': 'Draft', 'operation': 'templates.send', 'validated': True, 'last_error': '', 'issues': [],
               'error_rows': [], 'counts': {'total': 9, 'skipped': 9}, **campaign}
        with patch('relay_core.bulk_campaigns.read', return_value=row), \
                patch('relay_core.bulk_updates.live_counts', return_value={'total': live[0], 'skipped': live[1]}):
            result = tool('campaigns_validate').handler(name='Promo')
            if result['state'] not in ('ready', 'started'):
                with self.assertRaises(registry.ToolError) as refused, patch('relay_core.bulk_campaigns.control') as control:
                    tool('campaigns_control').handler(name='Promo', action='start', confirm=True, expected_recipients=1)
                self.assertEqual(str(refused.exception), result['message'])
                control.assert_not_called()
        return result

    def test_a_running_check_says_so_and_asks_to_call_again(self):
        result = self.check(live=(40, 2), status='Importing', validated=False)
        self.assertEqual((result['state'], result['recipients'], result['ready']), ('checking', 0, False))
        self.assertIn('still checking', result['message'])
        self.assertIn('again in a few seconds', result['message'])

    def test_a_finished_check_with_nobody_is_something_else(self):
        result = self.check(live=(0, 3))
        self.assertEqual((result['state'], result['skipped'], result['ready']), ('nobody', 3, False))
        self.assertIn('finished', result['message'])

    def test_skipped_rows_are_not_taken_off_twice_and_the_rows_are_counted_not_the_late_counters(self):
        result = self.check(live=(2, 1))
        self.assertEqual((result['state'], result['recipients'], result['skipped'], result['ready']), ('ready', 2, 1, True))

    def test_the_other_states(self):
        self.assertEqual(self.check(validated=False)['state'], 'not_checked')
        failed = self.check(validated=False, last_error='Row 1 has no number')
        self.assertEqual((failed['state'], failed['message']), ('failed', 'The check failed: Row 1 has no number'))
        flow = self.check(live=(2, 0), flow={'mapping': {}})
        self.assertEqual((flow['state'], flow['ready']), ('needs_flow', False))
        self.assertEqual(self.check(live=(2, 0), flow={'mapping': {'Yes': 'done'}})['state'], 'ready')
        self.assertEqual(self.check(status='Running')['state'], 'started')


if __name__ == '__main__':
    unittest.main()
