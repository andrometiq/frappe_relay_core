"""The campaign screens without a site: what belongs together, what needs a person, who may get a message again, and what was checked."""
import copy
import re
import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import frappe  # noqa: E402
from frappe import _dict  # noqa: E402

import relay_core.mcp_tools  # noqa: E402,F401  Registers every tool.
from relay_core import campaign_again, campaign_attention, campaign_drafts, campaign_flows, campaign_list  # noqa: E402
from relay_core.flows import attention, service, start_template, waiting  # noqa: E402
from relay_core.flows.contracts import definition  # noqa: E402
from relay_core.flows.examples import EXAMPLES  # noqa: E402
from relay_core.mcp_tools import registry  # noqa: E402

NODES = EXAMPLES['balance_confirmation']['nodes']
NOW = datetime(2027, 1, 2, 10)


def nodes():
    return definition(copy.deepcopy(NODES))


def template(*buttons, text='Dear {{1}}'):
    return {'name': 'balance', 'language': 'en', 'components': [{'type': 'BODY', 'text': text}, {
        'type': 'BUTTONS', 'buttons': [{'type': 'QUICK_REPLY', 'text': label} for label in buttons]}]}


class AttentionTests(unittest.TestCase):
    def test_orange_and_red_results_and_the_rest_nobody_planned_need_a_person_unless_the_tick_says_otherwise(self):
        settings = {'colors': {'Confirmed': 'green', 'Not confirmed': 'orange'}}
        ticks = attention.ticks(nodes(), settings)
        self.assertEqual({name for name, tick in ticks.items() if tick} & {'Confirmed', 'Not confirmed', 'Accepted by silence', attention.LATE, 'Not delivered'},
                         {'Not confirmed', attention.LATE, 'Not delivered'})
        ticks = attention.ticks(nodes(), {**settings, 'attention': {'Not confirmed': False, 'Confirmed': True, attention.LATE: False}})
        self.assertEqual([ticks[name] for name in ('Not confirmed', 'Confirmed', attention.LATE)], [False, True, False])

    def test_the_result_behind_a_button_is_known_where_the_steps_do_not_divide(self):
        self.assertEqual([attention.result_of(nodes(), step) for step in ('confirmed', 'reason', 'nowhere')], ['Confirmed', 'Not confirmed', ''])

    def test_steps_that_nothing_leads_to_are_taken_out(self):
        steps = nodes()
        steps[0]['choices'] = [{'label': 'Yes', 'next': 'confirmed'}, {'label': 'No', 'next': 'STOP'}]
        kept = [node['id'] for node in attention.used(steps)]
        self.assertIn('confirmed', kept)
        self.assertNotIn('reason', kept)

    def test_a_newer_answer_or_result_is_not_settled_by_an_older_done(self):
        row = _dict(done_at=NOW, late_at=None, ended_at=NOW - timedelta(hours=1))
        self.assertTrue(campaign_attention.is_settled(row))
        self.assertFalse(campaign_attention.is_settled(_dict(row, late_at=NOW + timedelta(seconds=1))))
        self.assertFalse(campaign_attention.is_settled(_dict(row, ended_at=NOW + timedelta(seconds=1))))
        self.assertFalse(campaign_attention.is_settled(_dict(row, done_at=None)))

    def test_a_flow_that_somebody_ended_for_everyone_needs_nobody(self):
        wanted = {'Stopped', 'Answered late'}
        self.assertTrue(campaign_attention.is_wanted(_dict(outcome='Stopped', reason='A step failed', late_at=None), wanted))
        self.assertFalse(campaign_attention.is_wanted(_dict(outcome='Stopped', reason=campaign_attention.ENDED, late_at=None), wanted))
        self.assertTrue(campaign_attention.is_wanted(_dict(outcome='Confirmed', reason='', late_at=NOW), wanted))


class TemplateTests(unittest.TestCase):
    def test_buttons_are_the_same_in_any_order_and_case(self):
        self.assertTrue(start_template.same(['Yes', 'NO'], ['no', 'yes']))
        self.assertFalse(start_template.same(['Yes'], ['Yes', 'No']))

    def test_a_button_without_a_step_and_a_line_without_a_button_are_named(self):
        node = {'id': 'answer', 'choices': [{'label': 'yes', 'next': 'a'}, {'label': 'Maybe', 'next': 'b'}]}
        found = start_template.button_errors(node, ['Yes', 'No'])
        self.assertEqual([(row['step'], row['part'], row['button']) for row in found], [('answer', 'buttons', 'No'), ('answer', 'buttons', 'Maybe')])
        self.assertEqual(start_template.button_errors(node, [])[0]['part'], 'template')

    def test_an_error_goes_to_its_line(self):
        for message, place in (('Step why: The text must contain 1–2000 characters', ('why', 'text', None, 'The text must contain 1–2000 characters')),
                               ('Reminder 2 of step answer is too late', ('answer', 'reminder', 2, None)), ('Something else', ('', '', None, None))):
            found = start_template.place(message)
            self.assertEqual((found['step'], found['part'], found.get('number'), found['message']), (*place[:3], place[3] or message))

    def test_an_unknown_state_is_left_to_the_check_before_sending(self):
        self.assertEqual([start_template.state_problem('a', 'en', state) for state in ('', 'APPROVED')], ['', ''])
        for state, word in (('PAUSED', 'paused'), ('REJECTED', 'rejected'), ('DELETED', 'not at WhatsApp any more')):
            self.assertIn(word, start_template.state_problem('a', 'en', state))

    def test_another_template_or_other_buttons_are_refused_in_plain_words(self):
        version = _dict(title='Balance', template_name='balance', nodes=nodes())
        labels = [row['label'] for row in version.nodes[0]['choices']]
        self.assertEqual(campaign_flows.other_template(version, 'balance', labels), '')
        self.assertIn('belongs to the message balance, but this campaign sends offer', campaign_flows.other_template(version, 'offer', labels))
        self.assertIn('has the buttons Ja, but the flow Balance has', campaign_flows.other_template(version, 'balance', ['Ja']))
        self.assertEqual(campaign_flows.other_template(_dict(version, template_name=None), 'offer', ['Ja']), '')  # From before templates were stored.

    def test_the_links_of_the_examples_are_no_change_but_a_word_is(self):
        one, two = template('Yes'), template('Yes')
        one['components'][0]['example'], two['components'][0]['example'] = {'link': 'a'}, {'link': 'b'}
        self.assertEqual(campaign_flows.shape(one), campaign_flows.shape(two))
        self.assertNotEqual(campaign_flows.shape(one), campaign_flows.shape(template('Yes', text='Hello {{1}}')))

    def test_a_new_flow_has_a_line_and_a_result_for_every_button(self):
        with patch.object(campaign_flows, 'frappe', _dict(session=_dict(user='a@example.invalid'))):
            values = campaign_flows.start_values('CH', 'balance_check', 'en', ['Yes', 'No'])
        self.assertEqual((values['title'], [row['label'] for row in values['nodes'][0]['choices']]), ('Balance check', ['Yes', 'No']))
        definition(copy.deepcopy(values['nodes']))

    def test_a_button_without_a_step_is_an_error_before_anything_is_saved(self):
        open_line = [{'id': 'answer', 'kind': 'template', 'choices': [{'label': 'Yes', 'next': 'a'}, {'label': 'No', 'next': ''}]}]
        self.assertEqual([row['button'] for row in service.unsettled(open_line)], ['No'])
        for odd in (None, 'x', [], [1], [{'kind': 'template', 'choices': 'x'}], [{'kind': 'template', 'choices': [1]}]):
            self.assertEqual(service.unsettled(odd), [])

    def test_ticks_are_true_or_false_by_name(self):
        self.assertEqual(waiting.check_settings({'attention': {'Confirmed': True}})['attention'], {'Confirmed': True})
        for odd in ({'Confirmed': 1}, {'': True}, ['Confirmed']):
            with self.subTest(odd=odd), self.assertRaises(ValueError):
                waiting.check_settings({'attention': odd})


class DraftTests(unittest.TestCase):
    def doc(self, **values):
        return _dict({'operation': 'templates.send', 'template_name': 'balance', 'language': 'en', 'flow_version': 'V1', 'column_map': '{}',
                      'source_file': None, 'recipient_filters': None, 'status': 'Draft', 'name': 'C'}, **values)

    def test_the_code_changes_with_the_message_the_answers_and_the_customers_only(self):
        snapshot = {'template': template('Yes'), 'flow': {'buttons': {'Yes': 'a'}}, 'phases': [{'phase': 'Validated', 'at': '1'}]}
        code = campaign_drafts.code(self.doc(), snapshot)
        self.assertEqual(code, campaign_drafts.code(self.doc(title='Other'), {**snapshot, 'phases': [*snapshot['phases'], {'phase': 'Scheduled', 'at': '2'}]}))
        others = [campaign_drafts.code(self.doc(**doc), {**snapshot, **more}) for doc, more in (
            ({'template_name': 'offer'}, {}), ({'flow_version': 'V2'}, {}), ({'column_map': '{"a":1}'}, {}), ({}, {'template': template('No')}),
            ({}, {'flow': {'buttons': {'Yes': 'b'}}}), ({}, {'phases': [{'phase': 'Validated', 'at': '3'}]}))]
        self.assertEqual(len({code, *others}), 7)

    def test_what_changed_since_it_was_seen_is_not_sent(self):
        def refused(snapshot, *seen, people=3):
            doc = self.doc(arguments=frappe.as_json(snapshot))
            with patch.object(campaign_drafts, 'pending', return_value=people), patch.object(campaign_drafts.frappe, 'throw', side_effect=ValueError):
                campaign_drafts.check_seen(doc, *seen)
        plain = {'template': template('Yes')}
        code = campaign_drafts.code(self.doc(), plain)
        refused(plain)  # An old client sends neither.
        refused(plain, code, 3)
        for snapshot, seen in ((plain, ('other', 3)), (plain, (code, 2)), ({**plain, 'changed': True}, (None, 3))):
            with self.subTest(seen=seen), self.assertRaises(ValueError):
                refused(snapshot, *seen)
        refused({**plain, 'changed': True}, code, 3)

    def test_the_first_thing_that_is_missing_is_said(self):
        snapshot = {'validated': True, 'template': template('Yes')}
        with patch.object(campaign_drafts, 'pending', return_value=2), patch.object(campaign_flows, 'not_ready', return_value='') as flow:
            ready = lambda doc=None, found=None, **more: campaign_drafts.ready(self.doc(**(doc or {})), {**snapshot, **more}, found)[0]  # noqa: E731
            self.assertEqual([ready(), ready({'status': 'Importing'}), ready({'status': 'Running'}), ready({'last_error': 'x'}), ready(validated=False)],
                             ['ready', 'checking', 'started', 'failed', 'not_checked'])
            self.assertEqual(ready(found={'problem': 'paused', 'changed': False}), 'template')
            flow.return_value = '1 button has no next step: No.'
            self.assertEqual(campaign_drafts.ready(self.doc(), snapshot), ('needs_flow', flow.return_value))
        with patch.object(campaign_drafts, 'pending', return_value=0):
            self.assertEqual(campaign_drafts.ready(self.doc(), snapshot)[0], 'nobody')


class AgainTests(unittest.TestCase):
    def test_only_a_message_that_did_not_arrive_goes_again(self):
        self.assertEqual({status: campaign_again.state(status)[0] for status in ('Failed', 'Sent', 'Uncertain', 'Delivered', 'Read', 'Pending', 'Queued', 'Skipped')},
                         {'Failed': 'yes', 'Sent': 'ask', 'Uncertain': 'ask', 'Delivered': 'no', 'Read': 'no', 'Pending': 'no', 'Queued': 'no', 'Skipped': 'no'})
        self.assertEqual([campaign_again.state('Failed', answered=True)[0], campaign_again.state('Failed', closed=True)[0]], ['no', 'no'])


class ClockTests(unittest.TestCase):
    def test_no_stored_time_comes_from_the_clock_of_the_database(self):
        """The database of a server can be in another time zone than its site."""
        folder = Path(campaign_again.__file__).parent
        files = [*folder.glob('campaign*.py'), *folder.glob('bulk*.py'), *(folder / 'flows').glob('*.py')]
        self.assertGreater(len(files), 30)
        found = [file.name for file in files if re.search(r'\b(NOW|SYSDATE|CURDATE|CURTIME)\(|CURRENT_TIMESTAMP', file.read_text())]
        self.assertEqual(found, [])


class ListTests(unittest.TestCase):
    def test_what_the_list_says(self):
        cases = ((dict(status='Draft'), 'draft'), (dict(status='Scheduled'), 'planned'), (dict(status='Running', started_at=NOW), 'sending'),
                 (dict(status='Running', started_at=NOW, attention_count=2), 'attention'), (dict(status='Completed', started_at=NOW, flow='F', flow_state='Open'), 'waiting'),
                 (dict(status='Completed', started_at=NOW, flow='F', flow_state='Finished'), 'done'), (dict(status='Completed', started_at=NOW, replied_count=4), 'replied'))
        for row, state in cases:
            with self.subTest(state=state):
                self.assertEqual(campaign_list.now(_dict(row))['state'], state)

    def test_a_page_mark_that_is_none_is_refused(self):
        with patch.object(campaign_list.frappe, 'throw', side_effect=ValueError):
            for mark in ('x', '|name', 'soon|name'):
                with self.subTest(mark=mark), self.assertRaises(ValueError):
                    campaign_list.place(mark)


class ToolTests(unittest.TestCase):
    """The MCP tools follow the same rules."""

    def test_everything_that_sends_or_goes_live_needs_a_yes_and_sending_again_the_exact_count(self):
        for name, arguments in (('campaigns_send_again', {'name': 'C', 'expected_recipients': 1}), ('flows_turn_on', {'values': {}})):
            entry = registry.TOOLS[name]
            self.assertEqual(entry.safety, registry.SEND)
            self.assertIn('confirm', registry.check(entry.schema, arguments))
            self.assertFalse(registry.check(entry.schema, {**arguments, 'confirm': True}))
        self.assertIn('expected_recipients', registry.check(registry.TOOLS['campaigns_send_again'].schema, {'name': 'C', 'confirm': True}))
        with self.assertRaisesRegex(registry.ToolError, 'sure needs row'):
            registry.TOOLS['campaigns_send_again'].handler(name='C', expected_recipients=2, confirm=True, sure=True)

    def test_a_flow_is_turned_on_for_a_draft_campaign_too(self):
        with patch('relay_core.campaign_flows.turn_on', Mock(return_value={'on': True})) as turn_on:
            registry.TOOLS['flows_turn_on'].handler(values={'nodes': []}, confirm=True, name='F', campaign='C', remove_unused=True)
        turn_on.assert_called_once_with('C', {'nodes': []}, flow='F', remove_unused=1)

    def test_a_change_names_what_changes(self):
        for arguments in ({}, {'template_name': 'a', 'message': {'kind': 'text'}}):
            with self.assertRaises(registry.ToolError):
                registry.TOOLS['campaigns_change'].handler(name='C', **arguments)

    def test_the_check_of_the_campaign_goes_from_validate_to_control(self):
        row = {'name': 'C', 'status': 'Draft', 'operation': 'templates.send', 'validated': True, 'last_error': '', 'issues': [], 'error_rows': [],
               'counts': {}, 'check': 'abc', 'ready': {'state': 'ready', 'message': ''}}
        with patch('relay_core.bulk_campaigns.read', return_value=row), patch('relay_core.bulk_campaigns.control') as control, \
                patch('relay_core.bulk_updates.live_counts', return_value={'total': 2, 'skipped': 0}):
            validate, run = registry.TOOLS['campaigns_validate'].handler, registry.TOOLS['campaigns_control'].handler
            self.assertEqual(validate(name='C')['check'], 'abc')
            run(name='C', action='start', confirm=True, expected_recipients=2, check='abc')
            self.assertEqual(control.call_args.kwargs, {'scheduled_at': None, 'check': 'abc', 'expected_recipients': 2})
            row['ready'] = {'state': 'template', 'message': 'WhatsApp paused the message.'}
            self.assertEqual((validate(name='C')['state'], validate(name='C')['ready'], validate(name='C')['message']), ('template', False, 'WhatsApp paused the message.'))
            with self.assertRaisesRegex(registry.ToolError, 'paused'):
                run(name='C', action='start', confirm=True, expected_recipients=2)


if __name__ == '__main__':
    unittest.main()
