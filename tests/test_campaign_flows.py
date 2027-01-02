"""Set-up rules of a message flow campaign without a site: buttons, the sheet's values, the flow's own templates, channel features."""
import copy
import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import frappe  # noqa: E402
from frappe import _dict  # noqa: E402

from relay_core import campaign_flows, campaign_flow_report as reports  # noqa: E402
from relay_core.bulk_sheet import person_name  # noqa: E402
from relay_core.channels import channel  # noqa: E402
from relay_core.flows import campaign_runs, due  # noqa: E402
from relay_core.flows.contracts import definition  # noqa: E402
from relay_core.flows.examples import EXAMPLES  # noqa: E402
from relay_core.hub import HubError  # noqa: E402

NODES = EXAMPLES['balance_confirmation']['nodes']
MAPPED = {'Yes': 'confirmed', 'No': 'reason'}
WHATSAPP = {'reply_window_hours': 24}


def snapshot(*buttons, fields=('1', '2'), media=None):
    rows = [{'key': f'body:{name}', 'label': f'Body value {name}', 'component': 'body', 'name': None} for name in fields]
    header = [{'key': 'header_media', 'label': 'Header attachment', 'component': 'header', 'media': media}] if media else []
    return {'fields': header + rows, 'components': [{'type': 'BUTTONS', 'buttons': [{'type': 'QUICK_REPLY', 'text': text} for text in buttons]}],
            'flow': {}}


class ButtonTests(unittest.TestCase):
    def test_every_button_leads_to_a_step_or_opts_out(self):
        source = snapshot('Yes', 'No', 'Stop')
        good = {**MAPPED, 'Stop': 'STOP'}
        with patch.object(campaign_flows, 'template_buttons', return_value=['Yes', 'No', 'Stop']):
            self.assertEqual(campaign_flows.check_buttons(source, NODES, good), good)
            for buttons, message in ((MAPPED, 'Yes, No, Stop'), (None, 'what each button'), ({**good, 'Extra': 'reason'}, 'what each button'),
                                     ({**good, 'Yes': 'nowhere'}, 'a step of this flow'), ({**good, 'Yes': 'answer'}, 'a step of this flow'),
                                     (dict.fromkeys(good, 'STOP'), 'At least one')):
                with self.subTest(buttons=buttons), self.assertRaisesRegex(ValueError, message):
                    campaign_flows.check_buttons(source, NODES, buttons)

    def test_the_flows_button_of_the_same_name_is_suggested(self):
        self.assertEqual(campaign_flows.suggested(['YES', 'Later'], NODES), {'YES': 'confirmed', 'Later': ''})

    def test_a_campaign_without_buttons_set_is_not_ready(self):
        self.assertTrue(campaign_flows.is_ready({}))
        self.assertFalse(campaign_flows.is_ready({'flow': {}}))
        self.assertTrue(campaign_flows.is_ready({'flow': {'buttons': MAPPED}}))


class FlowTests(unittest.TestCase):
    def test_values_of_the_sheet_that_the_flow_uses_must_exist(self):
        nodes = copy.deepcopy(NODES)
        nodes[1]['text'] = 'Thank you, {{row.body_1}}.'
        campaign_flows.check_flow(snapshot('Yes', 'No'), nodes, {}, MAPPED, WHATSAPP)
        with self.assertRaisesRegex(ValueError, 'The flow uses body_1, which this campaign does not have. It has: body_2'):
            campaign_flows.check_flow(snapshot('Yes', 'No', fields=('2',)), nodes, {}, MAPPED, WHATSAPP)

    def test_the_reply_window_is_checked_again_only_where_the_channel_has_one(self):
        nodes = copy.deepcopy(NODES)
        nodes[0]['reminders'] = [{'after': 30, 'unit': 'minutes', 'text': 'Please answer'}]
        campaign_flows.check_flow(snapshot('Yes', 'No'), nodes, {}, MAPPED, {})
        with self.assertRaisesRegex(ValueError, 'has not written yet'):
            campaign_flows.check_flow(snapshot('Yes', 'No'), nodes, {}, MAPPED, WHATSAPP)

    def test_a_reminder_template_is_filled_from_the_row_and_has_only_known_buttons(self):
        own, spec = snapshot('Yes', 'No', fields=('1',), media='document'), {'name': 'again', 'language': 'en', 'values': {}}
        check = campaign_flows.check_template
        with patch.object(campaign_flows, 'template_buttons', return_value=['Yes', 'No']):
            check(own, snapshot('Yes', 'No', fields=('1',), media='document'), spec, MAPPED)
            check(own, snapshot(fields=('1', '2')), {**spec, 'values': {'body:2': 'x'}})
            with self.assertRaisesRegex(ValueError, 'needs a value for Body value 2'):
                check(own, snapshot(fields=('1', '2')), spec)
            with self.assertRaisesRegex(ValueError, 'has a image header'):
                check(own, snapshot(media='image'), spec)
            with self.assertRaisesRegex(ValueError, 'has the button No'):
                check(own, snapshot(fields=()), spec, {'Yes': 'confirmed'})


class CourtesyTests(unittest.TestCase):
    def test_only_plain_thanks_call_nobody(self):
        for text in ('Thank you', 'thanks sir!', 'OK 👍🏽', '🙏🙏', 'Ok, thank you very much'):
            self.assertTrue(campaign_runs.only_courtesy(text), text)
        for text in ('', None, 'No', 'Yes', 'Thank you, but the bill is wrong', 'ok?? 500', '👎', '...', 'நன்றி'):
            self.assertFalse(campaign_runs.only_courtesy(text), text)


class ChannelTests(unittest.TestCase):
    def test_features_and_not_names_say_which_channel_offers_it(self):
        offers = {name: channel(name).features['campaign_flows'] for name in ('WhatsApp', 'Telegram', 'Email')}
        self.assertEqual(offers, {'WhatsApp': True, 'Telegram': False, 'Email': False})
        for name in offers:
            self.assertIn('choice_buttons', channel(name).features)

    def test_the_waiting_engine_names_no_channel(self):
        for name in ('waiting', 'due', 'trial', 'campaign_runs', 'template_sends'):
            source = Path(f'relay_core/flows/{name}.py').read_text()
            for word in ("'WhatsApp'", "'Telegram'", "'Email'"):
                self.assertNotIn(word, source, name)


class RecoveryTests(unittest.TestCase):
    def test_hundreds_of_waiting_answers_are_queued_again_in_one_run(self):
        from relay_core.flows import service
        names = [f'RELAY-FE-{number}' for number in range(500)]
        fake = SimpleNamespace(utils=SimpleNamespace(now_datetime=lambda: 'now'), enqueue=Mock(),
                               get_all=lambda *args, limit_page_length, **kwargs: names[:limit_page_length])
        with patch.object(service, 'frappe', fake), patch.object(due, 'start') as start, patch.object(service, 'get_queue') as queue:
            queue.return_value.count = 0
            service.recover()
        start.assert_called_once_with()
        self.assertEqual(fake.enqueue.call_count, service.RECOVER)
        self.assertEqual(fake.enqueue.call_args.kwargs['job_id'], f'relay-flow-{names[service.RECOVER - 1]}')  # Never two jobs of one answer.
        self.assertTrue(fake.enqueue.call_args.kwargs['deduplicate'])

    def test_a_busy_queue_gets_few_jobs_again_and_a_full_one_ends_the_run(self):
        from relay_core.flows import service
        names = [f'RELAY-FE-{number}' for number in range(500)]
        for error, count in ((None, service.BUSY), (service.QueueOverloaded('Too many queued background jobs'), 1)):
            fake = SimpleNamespace(utils=SimpleNamespace(now_datetime=lambda: 'now'), enqueue=Mock(side_effect=error),
                                   get_all=lambda *args, limit_page_length, **kwargs: names[:limit_page_length])
            with patch.object(service, 'frappe', fake), patch.object(due, 'start'), patch.object(service, 'get_queue') as queue:
                queue.return_value.count = 400
                service.recover()
            self.assertEqual(fake.enqueue.call_count, count)


class FullQueueTests(unittest.TestCase):
    def test_an_answer_waits_for_room_and_its_run_goes_on(self):
        from relay_core.flows import service
        event = _dict(name='EVENT', status='Pending', conversation_key='key', run='RUN', reload=Mock())
        fake = SimpleNamespace(session=_dict(user='Administrator'), set_user=Mock(), db=Mock(), get_doc=lambda *args: event,
                               get_all=lambda *args, **kwargs: [_dict(name='EVENT', run=None)], utils=Mock(),
                               PermissionError=frappe.PermissionError, ValidationError=frappe.ValidationError)
        fake.utils.add_to_date.return_value = 'in a minute'
        with patch.object(service, 'frappe', fake), patch.object(service.locks, 'lock'), patch.object(service, 'reject') as reject, \
                patch.object(service.features, 'is_enabled', return_value=True), patch.object(service, 'internal_save'), \
                patch.object(service, '_persist', side_effect=service.QueueOverloaded('Too many queued background jobs')):
            service.process('EVENT')
        reject.assert_not_called()
        self.assertEqual((event.status, event.next_attempt), ('Pending', 'in a minute'))


class ErrorTests(unittest.TestCase):
    def test_an_error_names_its_step(self):
        broken = copy.deepcopy(NODES)
        broken[0]['choices'][1]['next'] = ''
        with self.assertRaisesRegex(ValueError, '^Step answer: Each template button must lead'):
            definition(broken)
        broken = copy.deepcopy(NODES)
        broken[2]['choices'] = []
        with self.assertRaisesRegex(ValueError, '^Step reason: '):
            definition(broken)
        broken = copy.deepcopy(NODES)
        del broken[0]['timeout']
        with self.assertRaisesRegex(ValueError, '^Step answer needs a time limit'):
            definition(broken)


class LateTests(unittest.TestCase):
    def test_only_a_question_left_open_makes_a_text_a_late_answer(self):
        silent, answered = {'_visits': {'answer': 1}}, {'_visits': {'answer': 1}, 'answer': 'Yes'}
        self.assertTrue(campaign_runs.unanswered(NODES, silent))
        self.assertFalse(campaign_runs.unanswered(NODES, answered))
        self.assertTrue(campaign_runs.unanswered(NODES, {'_visits': {'answer': 1, 'reason': 1}, 'answer': 'No'}))


class SilenceTests(unittest.TestCase):
    def test_silence_needs_a_delivered_message_and_one_reminder(self):
        node, run = NODES[0], _dict(step=0, campaign='c')
        marks = [due.refused_mark(node, {}, number) for number in (1, 2)]
        with patch.object(campaign_runs, 'was_delivered', return_value=False):
            self.assertEqual(due.unasked(run, {}, node)[0], 'Not delivered')
        with patch.object(campaign_runs, 'was_delivered', return_value=True):
            self.assertIsNone(due.unasked(run, {}, node))
            self.assertIsNone(due.unasked(run, {'_refused': marks[:1]}, node))
            self.assertEqual(due.unasked(run, {'_refused': marks}, node)[0], 'Reminder not sent')
            self.assertIsNone(due.unasked(run, {'_refused': marks}, {**node, 'reminders': []}))
            self.assertIsNone(due.unasked(run, {'_refused': marks, '_visits': {'answer': 2}}, node), 'A new visit has its own reminders')

    def test_only_a_hub_without_an_answer_is_unreachable(self):
        def error(detail='', **values):
            return HubError('x', {'provider': 'Hub', 'error': values} if values else None, detail)
        for failure, expected in ((error(), True), (error(http_status=401), True), (error(http_status=400), False),
                                  (error('Row 3 is invalid'), False), (KeyError('x'), False)):
            self.assertEqual(due.is_unreachable(failure), expected, failure)


class NameTests(unittest.TestCase):
    def test_the_best_name_column_of_the_sheet_is_used(self):
        for row, name in (({'Name': '91900', 'Customer Name': ' Asha  Traders '}, 'Asha Traders'), ({'Name': '91900', 'Balance': '5'}, ''),
                          ({'Name': '91900', 'Shop': 'Shop 1', 'customer': 'Ravi'}, 'Ravi')):
            self.assertEqual(person_name(row, 'Name'), name)

    def test_the_report_names_values_as_the_sheet_does(self):
        doc = _dict(column_map=json.dumps({'phone': 'Mobile', 'fields': {'body:1': 'Shop'}, 'fixed': {'body:2': '5'}}))
        self.assertEqual(reports.columns(doc, snapshot()['fields']), {'body_1': 'Shop', 'body_2': 'Body value 2'})


class DefaultTests(unittest.TestCase):
    def test_a_new_flow_runs_as_its_maker_when_allowed_on_the_only_channel(self):
        from relay_core.flows import service
        with patch.object(service, 'require_access') as access, patch.object(service.features, 'require'), \
                patch('relay_core.flows.trial.only_channel', side_effect=lambda feature: 'CH-1' if feature == 'campaign_flows' else None), \
                patch.object(service, 'frappe', SimpleNamespace(session=_dict(user='me'), _dict=_dict)), patch.object(service, 'check_actor') as check:
            self.assertEqual(service.defaults(), {'execution_user': 'me', 'channel': '', 'campaign_channel': 'CH-1'})
            check.side_effect = ValueError('Execution identity is not permitted')
            self.assertEqual(service.defaults()['execution_user'], '')
            access.side_effect = PermissionError
            with self.assertRaises(PermissionError):
                service.defaults()
            access.assert_called_with(manage=True)


class ReportTests(unittest.TestCase):
    def test_the_document_is_named_as_it_was_sent(self):
        for value, name in (({'file_url': '/private/files/a91.pdf', 'filename': 'Statement.pdf'}, 'Statement.pdf'),
                            ('https://files.example.invalid/x/Offer.pdf?key=1', 'Offer.pdf'), (None, '')):
            self.assertEqual(reports.document_name(json.dumps({'values': {'header_media': value}})), name)
        self.assertEqual(reports.document_name(None), '')

    def test_questions_are_the_waiting_steps_in_order(self):
        self.assertEqual([(row['variable'], row['label'], row['choices']) for row in reports.questions(NODES)],
                         [('answer', 'Answer to the template', True), ('reason', 'Please tell us why the balance is not correct.', True)])

    def test_a_step_is_named_by_what_it_says(self):
        self.assertEqual(campaign_flows.step_title(NODES[1]), 'Confirmed')
        self.assertEqual(len(campaign_flows.step_title({'id': 'a', 'text': 'x' * 90})), 61)


if __name__ == '__main__':
    unittest.main()
