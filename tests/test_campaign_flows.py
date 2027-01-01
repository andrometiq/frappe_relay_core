"""Set-up rules of a message flow campaign without a site: buttons, the sheet's values, the flow's own templates, channel features."""
import copy
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from relay_core import campaign_flows, campaign_flow_report as reports  # noqa: E402
from relay_core.channels import channel  # noqa: E402
from relay_core.flows import campaign_runs  # noqa: E402
from relay_core.flows.contracts import definition  # noqa: E402
from relay_core.flows.examples import EXAMPLES  # noqa: E402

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
