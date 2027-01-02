"""Try a flow without sending, saving or calling anything: the same rules as a real run, with a clock that jumps."""
import datetime
import json
import re

import frappe

from relay_core.flows import waiting
from relay_core.flows.contracts import (DEFAULT_VISITS, LAST_INPUT, choice_options, definition, matches, next_step,
                                        parse_input, prompt, references, render)

MOVES, AUTOMATIC = 40, 60
ROW = re.compile(r'\{\{row\.([a-z0-9_]{1,40})\}\}')
FIELD = re.compile(r'\{\{\s*([a-z0-9_]+)\s*\}\}')
NOTES = {'ticket': 'A ticket is created', 'topic': 'A topic is saved', 'assign': 'The chat is assigned',
         'ai_skill': 'AI answers here', 'action': 'The business action runs here'}


class Trial:
    """One made-up person walking through the steps."""

    def __init__(self, nodes, settings: dict, row: dict, start: datetime.datetime, texts: dict):
        self.texts, self.row = texts, row
        self.nodes, self.settings, self.started, self.now = nodes, settings, start, start
        self.values = {'row': row} if waiting.is_campaign(nodes) else {}
        self.lines, self.visits, self.wrongs = [], {}, {}
        self.status, self.outcome, self.reason = 'Running', '', ''
        self.step, self.reminders, self.due = 0, 0, None
        self.go(0)

    def say(self, sender: str, text: str, **more) -> None:
        self.lines.append({'from': sender, 'text': text, 'after': int((self.now - self.started).total_seconds()), **more})

    def end(self, outcome: str, status='Completed', reason='') -> None:
        self.status, self.outcome, self.reason, self.due = status, outcome, reason, None

    def go(self, index: int) -> None:
        """Run from a step until one waits for an answer or the flow ends."""
        for _ in range(AUTOMATIC):
            self.step = index
            if index >= len(self.nodes):
                return self.end('')
            node = self.nodes[index]
            self.visits[node['id']] = self.visits.get(node['id'], 0) + 1
            if self.visits[node['id']] > node.get('max_visits', DEFAULT_VISITS):
                return self.end('', 'Cancelled', f"Step {node['id']} repeated too often")
            if node['kind'] in waiting.WAITING:
                return self.wait(node)
            if node['kind'] in ('end', 'handoff'):
                self.message(node)
                if node['kind'] == 'handoff':
                    self.say('note', 'A colleague takes over the chat')
                return self.end(node.get('outcome', '') or ('Handed over' if node['kind'] == 'handoff' else ''))
            index = self.automatic(node, index)
        self.end('', 'Cancelled', 'The flow does not stop by itself')

    def automatic(self, node, index: int) -> int:
        if node['kind'] == 'condition':
            return waiting.position(self.nodes, node['then'] if matches(node, self.values) else node['otherwise'])
        if node['kind'] == 'wait':
            self.now += datetime.timedelta(seconds=node['seconds'])
            self.say('time', 'The waiting time of this step is over')
        elif node['kind'] == 'reply':
            self.message(node)
        else:
            self.say('note', NOTES[node['kind']])
            if node['kind'] == 'action' and node.get('variable'):
                self.values[node['variable']] = {}
        return next_step(self.nodes, index)

    def template(self, name: str, key: str, given=None, buttons=None, **more) -> None:
        """A template with its text, where the text is known. A value nobody gave is shown by its name."""
        known = self.texts.get(key) or {}

        def value(match):
            own = (given or {}).get('body:' + match[1])
            return render(own, self.values) if own else str(self.row.get('body_' + match[1]) or f'[body_{match[1]}]')
        buttons = buttons or known.get('buttons')
        self.say('flow', FIELD.sub(value, known.get('text') or ''), template=name, **({'buttons': buttons} if buttons else {}), **more)

    def message(self, node) -> None:
        if node.get('template'):
            self.template(node['template']['name'], waiting.template_key(node['template']), node['template'].get('values'))
        elif node['text'].strip():
            self.say('flow', render(node['text'], self.values))

    def wait(self, node) -> None:
        if node['kind'] == 'template':
            self.template('campaign', 'campaign', buttons=[row['label'] for row in node['choices']])
        elif node['input_type'] == 'choice' and not node.get('optional'):
            self.say('flow', render(node['text'], self.values), buttons=[row['label'] for row in choice_options(node['choices'])])
        else:
            self.say('flow', prompt(node, self.values))
        self.status, self.reminders = 'Waiting', 0
        self.due = waiting.next_due(node, self.settings, self.now, 0)

    def answer(self, text: str) -> None:
        """The person taps a button or writes."""
        self.say('person', text)
        if self.status != 'Waiting':
            if self.settings.get('late_text'):
                self.say('flow', self.settings['late_text'])
            return
        node = self.nodes[self.step]
        try:
            value = parse_input(node, text, {'message_type': 'text', 'name': None})
        except ValueError as error:
            return self.wrong(node, str(error))
        self.values[node['variable']] = self.values[LAST_INPUT] = value
        if node['kind'] == 'template' and any(row['label'] == value and row['next'] == waiting.STOP for row in node['choices']):
            return self.end('Opted out')
        self.go(waiting.after_answer(self.nodes, self.step, value))

    def wrong(self, node, error: str) -> None:
        place, limit = (node['id'], self.visits[node['id']]), node.get('wrong')
        self.wrongs[place] = self.wrongs.get(place, 0) + 1
        if limit and self.wrongs[place] >= limit['limit']:
            return self.leave(limit, 'Too many wrong answers')
        if node.get('error_text') or node['kind'] == 'template':
            self.say('flow', node.get('error_text') or 'Please select one of the given options.')
        else:
            self.say('flow', error + '\n' + prompt(node, self.values))

    def leave(self, limit: dict, why: str) -> None:
        self.say('time', why)
        if limit.get('outcome'):
            return self.end(limit['outcome'])
        self.go(waiting.position(self.nodes, limit['next']))

    def silence(self) -> None:
        """Nobody answers until the next reminder or the time limit."""
        if self.status != 'Waiting' or not self.due:
            return
        node, self.now = self.nodes[self.step], self.due
        reminders = node.get('reminders', [])
        if self.reminders >= len(reminders):
            return self.leave(node['timeout'], 'No answer: the time is over')
        reminder = reminders[self.reminders]
        self.reminders += 1
        if reminder.get('template'):
            spec = reminder['template']
            self.template(spec['name'], waiting.template_key(spec), spec.get('values'), reminder=self.reminders)
        else:
            self.say('flow', render(reminder['text'], self.values), reminder=self.reminders)
        self.due = waiting.next_due(node, self.settings, self.now, self.reminders)

    def result(self) -> dict:
        node = self.nodes[self.step] if self.step < len(self.nodes) else None
        return {'lines': self.lines, 'status': self.status, 'outcome': self.outcome, 'reason': self.reason,
                'step': node['id'] if node else None, 'reminders': self.reminders,
                'next_in': int((self.due - self.now).total_seconds()) if self.due else None,
                'answers': {key: value for key, value in self.values.items() if key not in ('row', LAST_INPUT)}}


def template_text(template: dict) -> dict:
    """What a person reads of an approved template, and its quick reply buttons."""
    parts = {str(part.get('type') or '').upper(): part for part in template.get('components') or []}
    header, buttons = parts.get('HEADER') or {}, (parts.get('BUTTONS') or {}).get('buttons') or []
    kind = str(header.get('format') or 'TEXT').upper()
    shown = [header.get('text') if kind == 'TEXT' else f'[{kind.lower()}]' if header else '', (parts.get('BODY') or {}).get('text')]
    return {'text': '\n'.join(filter(None, shown)), 'buttons': [row.get('text') for row in buttons if str(row.get('type')).upper() == 'QUICK_REPLY']}


def simulate(nodes, settings=None, moves=(), row=None, start=None, texts=None) -> dict:
    """The chat after the moves: {'answer': text} for a tap or a message, {'silence': true} until the next due moment."""
    nodes, settings = definition(nodes), waiting.check_settings(settings)
    if not isinstance(moves, list | tuple) or len(moves) > MOVES:
        raise ValueError(f'Try at most {MOVES} moves')
    # A value nobody gave is shown by its name, so the text stays readable.
    names = {name for node in nodes if 'row' in references(node) for name in ROW.findall(json.dumps(node, ensure_ascii=False))}
    sample = {name: f'[{name}]' for name in names}
    sample.update({str(key): str(value)[:1000] for key, value in (row or {}).items()})
    trial = Trial(nodes, settings, sample, start or datetime.datetime.now().replace(microsecond=0),
                  texts if isinstance(texts, dict) else {})
    for move in moves:
        if isinstance(move, dict) and set(move) == {'answer'} and isinstance(move['answer'], str) and move['answer'].strip():
            trial.answer(move['answer'][:1000])
        elif move == {'silence': True}:
            trial.silence()
        else:
            raise ValueError('A move is {"answer": "text"} or {"silence": true}')
    return {**trial.result(), 'times': waiting.times(nodes)}


@frappe.whitelist(methods=['POST'])
def run(nodes, settings=None, moves='[]', row=None, texts=None):
    """Play a draft or published flow. Nothing is sent, saved or called. texts: {template key: {text, buttons}} to show templates with."""
    from relay_core import features
    from relay_core.permissions import require_access
    require_access(manage=True)
    features.require('flows')
    try:
        return simulate(frappe.parse_json(nodes), frappe.parse_json(settings) or {}, frappe.parse_json(moves) or [],
                        frappe.parse_json(row) or {}, frappe.utils.now_datetime().replace(microsecond=0), frappe.parse_json(texts) or {})
    except ValueError as error:
        frappe.throw(frappe.utils.escape_html(str(error)))


def only_channel(feature='campaign_flows') -> str | None:
    """The one enabled channel with the feature: to start flows from a campaign or from a chat. None when there are several."""
    from relay_core.channels import CHANNELS
    kinds = [name for name, kind in CHANNELS.items() if feature == 'flows' or kind.features[feature]]  # Every channel has chat flows.
    found = frappe.get_list('Relay Channel', filters={'enabled': 1, 'channel': ['in', kinds]}, pluck='name', page_length=2)
    return found[0] if len(found) == 1 else None


def known_texts(channel: str, nodes, template=None) -> dict:
    """Texts of the templates the steps send, and of the campaign's own template, from the channel's approved ones."""
    from relay_core import whatsapp
    from relay_core.bulk_campaigns import approved_template
    from relay_core.permissions import require_access
    require_access(manage=True)
    try:
        wanted, found = {waiting.template_key(spec): spec for spec in waiting.templates(definition(nodes))}, {}
    except ValueError:
        return {}  # The trial itself says what is wrong.
    if template:
        wanted['campaign'] = template
    for key, spec in wanted.items():
        try:
            found[key] = template_text(approved_template(whatsapp.client(), spec['name'], spec['language'], channel))
        except (whatsapp.HubError, ValueError, frappe.ValidationError):
            frappe.clear_last_message()  # A template that is not approved yet shows its name only.
    return found
