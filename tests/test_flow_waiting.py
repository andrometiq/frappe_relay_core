"""Waiting steps without a site: reminders, limits, quiet hours, the reply window, results, the examples and the trial run."""
import copy
import datetime
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from relay_core.flows import trial, waiting  # noqa: E402
from relay_core.flows.contracts import definition  # noqa: E402
from relay_core.flows.examples import EXAMPLES  # noqa: E402
from relay_core.flows.trial import simulate  # noqa: E402

BALANCE = EXAMPLES['balance_confirmation']['nodes']
WHATSAPP, FREE = {'reply_window_hours': 24}, {}
START = datetime.datetime(2027, 1, 4, 11, 0)
ASK = {'id': 'ask', 'kind': 'input', 'text': 'Size?', 'variable': 'size', 'input_type': 'choice', 'choices': ['S', 'M']}
END = {'id': 'end', 'kind': 'end', 'text': 'Thanks', 'outcome': 'Done'}


def at(hour, minute=0, day=4):
    return datetime.datetime(2027, 1, day, hour, minute)


def changed(index, **values):
    nodes = copy.deepcopy(BALANCE)
    nodes[index].update(values)
    return nodes


def said(result, sender='flow'):
    return [line['text'] or line.get('template') for line in result['lines'] if line['from'] == sender]


class DefinitionTests(unittest.TestCase):
    def refused(self, nodes, message):
        with self.assertRaisesRegex(ValueError, message):
            definition(nodes)

    def test_the_example_and_an_old_flow_are_valid(self):
        self.assertEqual(definition(BALANCE), BALANCE)
        self.assertEqual(definition([ASK, END]), [ASK, END])

    def test_a_reminder_needs_a_time_and_one_message(self):
        for reminders, message in (([{'after': 0, 'unit': 'minutes', 'text': 'x'}], 'between 1 minute and 30 days'),
                                   ([{'after': 31, 'unit': 'days', 'text': 'x'}], 'between 1 minute and 30 days'),
                                   ([{'after': True, 'unit': 'minutes', 'text': 'x'}], 'between 1 minute and 30 days'),
                                   ([{'after': 5, 'unit': 'weeks', 'text': 'x'}], 'between 1 minute and 30 days'),
                                   ([{'after': 5, 'unit': 'minutes'}], 'either a text or a template'),
                                   ([{'after': 5, 'unit': 'minutes', 'text': 'x', 'template': {'name': 'a', 'language': 'en'}}], 'either a text or a template'),
                                   ([{'after': 5, 'unit': 'minutes', 'text': ' '}], '1–1000 characters'),
                                   ([{'after': 5, 'unit': 'minutes', 'text': 'x'}] * 6, 'at most 5 reminders')):
            with self.subTest(reminders=reminders):
                self.refused([{**ASK, 'reminders': reminders}, END], message)

    def test_a_limit_leads_to_exactly_one_place_that_exists(self):
        limit = {'after': 1, 'unit': 'hours'}
        for target in ({}, {'next': 'end', 'outcome': 'Late'}):
            self.refused([{**ASK, 'timeout': {**limit, **target}}, END], 'Choose a step or an outcome')
        self.refused([{**ASK, 'wrong': {'limit': 0, 'outcome': 'Unclear'}}, END], '1–20')
        self.refused([{**ASK, 'timeout': {**limit, 'outcome': 'x' * 81}}, END], '1–80')
        with self.assertRaises(ValueError):
            definition([{**ASK, 'timeout': {**limit, 'next': 'nowhere'}}, END])

    def test_a_campaign_flow_never_waits_for_ever_and_the_template_step_is_first(self):
        nodes = changed(2)
        del nodes[2]['timeout']
        self.refused(nodes, 'Step reason needs a time limit')
        self.refused([ASK, {**copy.deepcopy(BALANCE[0]), 'choices': [{'label': 'Yes', 'next': 'end'}]}, END], 'must be the first step')
        self.refused(changed(0, choices=[{'label': 'Yes', 'next': 'nowhere'}, {'label': 'No', 'next': 'reason'}]), '.')
        self.refused(changed(0, choices=[]), '1–10 template buttons')
        self.refused(changed(2, variable='row'), 'another answer name')

    def test_only_a_campaign_flow_sends_templates(self):
        reminder = {'after': 5, 'unit': 'minutes', 'template': {'name': 'again', 'language': 'en', 'values': {}}}
        self.refused([{**ASK, 'reminders': [reminder]}, END], 'starts from a campaign can send templates')


class SettingsTests(unittest.TestCase):
    def test_settings_are_off_when_empty_and_checked_when_given(self):
        self.assertEqual(waiting.check_settings(None), {})
        self.assertEqual(waiting.check_settings('{"late_text": "  "}'), {})
        self.assertEqual(waiting.check_settings({'quiet_from': '21:00', 'quiet_to': '08:00'}), {'quiet_from': '21:00', 'quiet_to': '08:00'})
        for value in ({'quiet_from': '21:00'}, {'quiet_from': '9', 'quiet_to': '10:00'}, {'quiet_from': '08:00', 'quiet_to': '08:00'}):
            with self.assertRaisesRegex(ValueError, 'quiet hours start and end'):
                waiting.check_settings(value)
        with self.assertRaisesRegex(ValueError, 'Invalid flow settings'):
            waiting.check_settings({'color': 'red'})

    def test_a_result_has_a_known_colour_or_none(self):
        self.assertEqual(waiting.check_settings({'colors': {' Confirmed ': 'green'}}), {'colors': {'Confirmed': 'green'}})
        self.assertEqual(waiting.check_settings({'colors': {}, 'late_text': 'Closed'}), {'late_text': 'Closed'})
        for colors in ({'Confirmed': 'pink'}, {'': 'green'}, {'x' * 81: 'green'}, ['green'], 'green'):
            with self.subTest(colors=colors), self.assertRaisesRegex(ValueError, 'colour of each result: gray, green'):
                waiting.check_settings({'colors': colors})

    def test_quiet_hours_move_a_moment_to_their_end(self):
        night, lunch = {'quiet_from': '21:00', 'quiet_to': '08:00'}, {'quiet_from': '13:00', 'quiet_to': '14:00'}
        self.assertEqual(waiting.quiet_end(at(22), night), at(8, day=5))
        self.assertEqual(waiting.quiet_end(at(3), night), at(8))
        self.assertEqual(waiting.quiet_end(at(8), night), at(8))
        self.assertEqual(waiting.quiet_end(at(13, 30), lunch), at(14))
        self.assertEqual(waiting.quiet_end(at(14), lunch), at(14))
        self.assertEqual(waiting.quiet_end(at(22), {}), at(22))

    def test_each_time_counts_from_the_message_before(self):
        node = BALANCE[0]
        self.assertEqual(waiting.next_due(node, {}, at(11), 0), at(11, 30))
        self.assertEqual(waiting.next_due(node, {}, at(11, 30), 1), at(12, 30))
        self.assertEqual(waiting.next_due(node, {}, at(12, 30), 2), at(13, 30))
        self.assertIsNone(waiting.next_due(ASK, {}, at(11), 0))

    def test_a_silent_end_ignores_quiet_hours_but_a_step_that_writes_waits(self):
        quiet, limit = {'quiet_from': '21:00', 'quiet_to': '08:00'}, {'after': 1, 'unit': 'hours'}
        self.assertEqual(waiting.next_due({**ASK, 'timeout': {**limit, 'outcome': 'Silent'}}, quiet, at(21), 0), at(22))
        self.assertEqual(waiting.next_due({**ASK, 'timeout': {**limit, 'next': 'end'}}, quiet, at(21), 0), at(8, day=5))


class WindowTests(unittest.TestCase):
    def test_the_example_fits_and_a_channel_without_a_window_has_no_problem(self):
        self.assertEqual(waiting.window_problems(BALANCE, {}, WHATSAPP), [])
        text = [{'after': 30, 'unit': 'minutes', 'text': 'Please answer'}]
        self.assertEqual(waiting.window_problems(changed(0, reminders=text), {}, FREE), [])

    def test_a_text_to_a_person_who_never_wrote_is_named(self):
        text = [{'after': 30, 'unit': 'minutes', 'text': 'Please answer'}]
        problems = waiting.window_problems(changed(0, reminders=text), {}, WHATSAPP)
        self.assertEqual(len(problems), 1)
        self.assertIn('Reminder 1 of step answer goes to a person who has not written yet', problems[0])
        after = waiting.window_problems(changed(0, timeout={'after': 1, 'unit': 'hours', 'next': 'confirmed'}), {}, WHATSAPP)
        self.assertIn('Step confirmed can be reached when the person never wrote', ' '.join(after))

    def test_a_late_reminder_counts_the_quiet_hours_too(self):
        late = [{'after': 20, 'unit': 'hours', 'text': 'Please choose'}]
        self.assertEqual(waiting.window_problems(changed(2, reminders=late), {}, WHATSAPP), [])
        problems = waiting.window_problems(changed(2, reminders=late), {'quiet_from': '21:00', 'quiet_to': '08:00'}, WHATSAPP)
        self.assertIn('more than 24 hours after the person last wrote', problems[0])

    def test_times_count_from_sending(self):
        nodes = copy.deepcopy(BALANCE)
        nodes[0]['reminders'] = [{**nodes[0]['reminders'][0], 'after': after, 'unit': 'hours'} for after in (2, 3)]
        nodes[0]['timeout'] = {'after': 19, 'unit': 'hours', 'outcome': 'Accepted by silence'}
        first, second = waiting.times(nodes)
        self.assertEqual(([row['after'] for row in first['reminders']], first['end']['after'], first['end']['outcome'], first['counted_from']),
                         (['2 hours', '5 hours'], '1 day', 'Accepted by silence', 'sending'))
        self.assertEqual((second['step'], second['counted_from']), ('reason', 'this question'))
        self.assertEqual(waiting.longest(nodes, {}), 24 * 3600 + waiting.total(nodes[2]))
        self.assertEqual(waiting.duration(9000), '2 hours 30 minutes')

    def test_an_old_flow_keeps_its_rules(self):
        self.assertEqual(waiting.window_problems([{'id': 'w', 'kind': 'wait', 'text': '', 'seconds': 86400}, ASK, END], {}, WHATSAPP), [])


class TrialTests(unittest.TestCase):
    def play(self, *moves, nodes=BALANCE, settings=None, start=START):
        return simulate(nodes, settings, [move if isinstance(move, dict) else {'answer': move} for move in moves], start=start)

    def test_yes_no_with_reason_and_silence_end_as_configured(self):
        yes = self.play('Yes')
        self.assertEqual((yes['status'], yes['outcome'], said(yes)[-1]), ('Completed', 'Confirmed', 'Thank you for confirming your balance.'))
        no = self.play('No', 'Bill not received')
        self.assertEqual((no['outcome'], no['answers']), ('Not confirmed', {'answer': 'No', 'reason': 'Bill not received'}))
        silent = self.play(*[{'silence': True}] * 3)
        self.assertEqual((silent['outcome'], silent['reminders']), ('Accepted by silence', 2))
        self.assertEqual([line['after'] for line in silent['lines']], [0, 1800, 5400, 9000])

    def test_a_wrong_answer_repeats_the_hint_and_keeps_the_clock(self):
        result = self.play('What is this?')
        self.assertEqual((result['status'], said(result)[-1], result['next_in']), ('Waiting', 'Please select one of the given options.', 1800))
        self.assertEqual(self.play('hm', 'eh', 'Yes')['outcome'], 'Confirmed')

    def test_the_limit_of_wrong_answers_ends_or_leads_on(self):
        nodes = changed(0, wrong={'limit': 2, 'outcome': 'Unclear answer'})
        self.assertEqual(self.play('hm', nodes=nodes)['status'], 'Waiting')
        self.assertEqual(self.play('hm', 'eh', nodes=nodes)['outcome'], 'Unclear answer')
        self.assertEqual(self.play('hm', nodes=changed(0, wrong={'limit': 1, 'next': 'reason'}))['step'], 'reason')

    def test_an_answer_after_the_end_gets_the_late_text_only_when_set(self):
        silent = [{'silence': True}] * 3
        self.assertEqual(said(self.play(*silent, 'No', settings={'late_text': 'We closed this.'}))[-1], 'We closed this.')
        self.assertEqual(said(self.play(*silent, 'No')), said(self.play(*silent)))

    def test_quiet_hours_hold_a_reminder_until_the_morning(self):
        result = self.play({'silence': True}, settings={'quiet_from': '21:00', 'quiet_to': '08:00'}, start=at(20, 45))
        self.assertEqual(result['lines'][-1]['after'], (11 * 60 + 15) * 60)

    def test_template_texts_show_with_the_values_of_the_row(self):
        text = {'text': 'Dear {{1}}, is {{2}} correct?', 'buttons': ['Yes', 'No']}
        key = waiting.template_key(BALANCE[0]['reminders'][0]['template'])
        played = simulate(BALANCE, None, [{'silence': True}], row={'body_1': 'Asha Traders'}, start=START, texts={'campaign': text, key: text})
        first, reminder = played['lines'][0], next(line for line in played['lines'] if line.get('reminder'))
        self.assertEqual((first['text'], first['buttons'], first['template']), ('Dear Asha Traders, is [body_2] correct?', ['Yes', 'No'], 'campaign'))
        self.assertEqual((reminder['text'], reminder['buttons']), ('Dear Asha Traders, is [body_2] correct?', ['Yes', 'No']))
        unknown = simulate(BALANCE, None, [{'silence': True}], start=START)['lines'][0]
        self.assertEqual((unknown['text'], unknown['template']), ('', 'campaign'))

    def test_a_template_reads_as_header_body_and_quick_replies(self):
        self.assertEqual(trial.template_text({'components': [{'type': 'HEADER', 'format': 'DOCUMENT'}, {'type': 'BODY', 'text': 'Hello'},
            {'type': 'BUTTONS', 'buttons': [{'type': 'QUICK_REPLY', 'text': 'Yes'}, {'type': 'URL', 'text': 'Open'}]}]}),
            {'text': '[document]\nHello', 'buttons': ['Yes']})

    def test_an_ordinary_flow_plays_too(self):
        nodes = [{**ASK, 'reminders': [{'after': 10, 'unit': 'minutes', 'text': 'Which size?'}]}, {**END, 'text': 'Size {{size}} it is'}]
        result = self.play({'silence': True}, 'M', nodes=nodes)
        self.assertEqual((said(result)[-2:], result['outcome']), (['Which size?', 'Size M it is'], 'Done'))

    def test_bad_moves_are_refused(self):
        for moves in ([{'answer': ''}], [{'jump': 1}], [{'silence': True}] * 41):
            with self.assertRaises(ValueError):
                simulate(BALANCE, None, moves)


if __name__ == '__main__':
    unittest.main()
