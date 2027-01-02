"""Waiting steps: reminders, time limit, wrong-answer limit, quiet hours and the 24-hour rule. Pure functions."""
import datetime
import json
import math
import re

WAITING = ('input', 'template')
UNITS = {'minutes': 60, 'hours': 3600, 'days': 86400}
MAX_REMINDERS = 5
MAX_WAIT = 30 * 86400
LATE = 600  # A due job may run a few minutes late, so a text needs this much of the reply window left.
CLOSED = 10 ** 9  # The person wrote once, but longer ago than the reply window.
NEVER = math.inf  # The person never wrote.
SETTINGS = {'quiet_from', 'quiet_to', 'late_text', 'colors', 'attention'}
MAPS = ('colors', 'attention')
STOP = 'STOP'  # A template button that leads here opts the number out; step names are lower case.
COLORS = ('gray', 'green', 'orange', 'red', 'blue')
NEEDS_MESSAGE = {'input': 'ask a question', 'ticket': 'raise a ticket', 'topic': 'save a topic', 'handoff': 'hand over',
                 'ai_skill': 'run an AI skill'}
CLOCK = re.compile(r'([01]\d|2[0-3]):[0-5]\d')


def is_campaign(nodes) -> bool:
    """A flow whose first step waits for the answer to a campaign template starts only from a campaign."""
    return bool(nodes) and nodes[0]['kind'] == 'template'


def seconds(spec) -> int:
    return spec['after'] * UNITS[spec['unit']]


def check_settings(value) -> dict:
    """Flow settings: quiet hours without reminders, the reply to an answer after the end, and per result a colour and
    whether it needs attention. All off when empty."""
    if isinstance(value, str):
        value = json.loads(value or '{}')
    if value is None:
        return {}
    if not isinstance(value, dict) or set(value) - SETTINGS or any(
            not isinstance(item, str) for key, item in value.items() if key not in MAPS):
        raise ValueError('Invalid flow settings')
    maps = {'colors': check_colors(value.get('colors')), 'attention': check_attention(value.get('attention'))}
    value = {key: item.strip() for key, item in value.items() if key not in MAPS and item.strip()}
    start, end = value.get('quiet_from'), value.get('quiet_to')
    if bool(start) != bool(end) or start and (start == end or not CLOCK.fullmatch(start) or not CLOCK.fullmatch(end)):
        raise ValueError('Choose when the quiet hours start and end, such as 21:00 and 08:00')
    if len(value.get('late_text', '')) > 1000:
        raise ValueError('The reply to a late answer must contain at most 1000 characters')
    return {**value, **{key: item for key, item in maps.items() if item}}


def check_colors(value) -> dict:
    """The colour a result has in the report; a result without one is gray."""
    if value is None:
        return {}
    if not isinstance(value, dict) or len(value) > 50 or any(
            not isinstance(name, str) or not 0 < len(name.strip()) <= 80 or color not in COLORS for name, color in value.items()):
        raise ValueError('Choose the colour of each result: ' + ', '.join(COLORS))
    return {name.strip(): color for name, color in value.items()}


def check_attention(value) -> dict:
    """The results whose people need a look, as the manager ticked them. flows.attention has the default of the others."""
    if value is None:
        return {}
    if not isinstance(value, dict) or len(value) > 50 or any(
            not isinstance(name, str) or not 0 < len(name.strip()) <= 80 or type(tick) is not bool for name, tick in value.items()):
        raise ValueError('Say for each result whether it needs attention: true or false')
    return {name.strip(): tick for name, tick in value.items()}


def check_delay(spec):
    if type(spec.get('after')) is not int or spec.get('unit') not in UNITS or not 1 <= seconds(spec) <= MAX_WAIT:
        raise ValueError('A waiting time must be between 1 minute and 30 days')


def check_template(spec):
    if not isinstance(spec, dict) or set(spec) - {'name', 'language', 'values'}:
        raise ValueError('Invalid template settings')
    if (not isinstance(spec.get('name'), str) or not re.fullmatch(r'[a-z0-9_]{1,512}', spec['name'])
            or not isinstance(spec.get('language'), str) or not re.fullmatch(r'[A-Za-z_]{2,20}', spec['language'])):
        raise ValueError('Choose an approved template')
    values = spec.get('values', {})
    if not isinstance(values, dict) or len(values) > 30 or any(
            not isinstance(item, str) or len(item) > 1000 for pair in values.items() for item in pair):
        raise ValueError('Invalid template values')


def check_outcome(value, required=False):
    if not isinstance(value, str) or len(value) > 80 or required and not value.strip():
        raise ValueError('An outcome label must contain 1–80 characters')


def check_target(spec, extra):
    """Where a limit leads: to a step, or to the end with an outcome label."""
    if not isinstance(spec, dict) or set(spec) - {'next', 'outcome', *extra} or bool(spec.get('next')) == bool(spec.get('outcome')):
        raise ValueError('Choose a step or an outcome for what happens next')
    if spec.get('outcome'):
        check_outcome(spec['outcome'], required=True)


def check_waiting(node):
    reminders = node.get('reminders', [])
    if not isinstance(reminders, list) or len(reminders) > MAX_REMINDERS:
        raise ValueError(f'A step can send at most {MAX_REMINDERS} reminders')
    for reminder in reminders:
        if (not isinstance(reminder, dict) or set(reminder) - {'after', 'unit', 'text', 'template'}
                or bool(reminder.get('text')) == bool(reminder.get('template'))):
            raise ValueError('A reminder needs a waiting time and either a text or a template')
        check_delay(reminder)
        if reminder.get('template'):
            check_template(reminder['template'])
        elif not isinstance(reminder['text'], str) or not 1 <= len(reminder['text'].strip()) <= 1000:
            raise ValueError('A reminder must contain 1–1000 characters')
    if 'timeout' in node:
        check_target(node['timeout'], {'after', 'unit'})
        check_delay(node['timeout'])
    if 'wrong' in node:
        check_target(node['wrong'], {'limit'})
        if type(node['wrong'].get('limit')) is not int or not 1 <= node['wrong']['limit'] <= 20:
            raise ValueError('The limit of wrong answers must be 1–20')


def check_start(node):
    """The first step of a campaign flow: the buttons of its template, each with the step it leads to or STOP."""
    from relay_core.flows.contracts import choice_options
    choices = node.get('choices')
    if not isinstance(choices, list) or not 1 <= len(choices) <= 10 or any(
            not isinstance(row, dict) or set(row) != {'label', 'next'} or not isinstance(row['next'], str) for row in choices):
        raise ValueError('Add 1–10 template buttons and choose the step each one leads to')
    choice_options([row['label'] for row in choices])
    if all(row['next'] == STOP for row in choices):
        raise ValueError('At least one template button must lead to a step')


def button_targets(node) -> list[str]:
    """The steps the template buttons lead to; a button that opts the number out leads to none."""
    return [row['next'] for row in node['choices'] if row['next'] != STOP]


def check_nodes(nodes):
    """Rules over the whole flow: the template step comes first, and a campaign flow never waits for ever."""
    for index, node in enumerate(nodes):
        if node['kind'] == 'template' and index:
            raise ValueError('The step that waits for the template answer must be the first step')
        if node['kind'] in WAITING and is_campaign(nodes) and 'timeout' not in node:
            raise ValueError(f"Step {node['id']} needs a time limit: how long to wait and what happens then")
        if node['kind'] == 'ai_skill' and is_campaign(nodes):
            raise ValueError('AI steps are not available in a flow that starts from a campaign')
        if node.get('variable') == 'row' and is_campaign(nodes):
            raise ValueError('Choose another answer name: row holds the values of the campaign sheet')
    if is_campaign(nodes):
        return
    if any('template' in spec for node in nodes for spec in (node, *node.get('reminders', []))):
        raise ValueError('Only a flow that starts from a campaign can send templates')


def templates(nodes) -> list[dict]:
    """Every template the steps send."""
    return [spec['template'] for node in nodes for spec in (node, *node.get('reminders', [])) if spec.get('template')]


def template_key(spec: dict) -> str:
    return spec['name'] + '|' + spec['language']


def limits(node) -> list[dict]:
    return [node[key] for key in ('timeout', 'wrong') if node['kind'] in WAITING and key in node]


def quiet_end(moment: datetime.datetime, settings: dict) -> datetime.datetime:
    """The same moment, or the end of the quiet hours it falls into."""
    if not settings.get('quiet_from'):
        return moment
    start, end = (datetime.time.fromisoformat(settings[key]) for key in ('quiet_from', 'quiet_to'))
    now = moment.time()
    inside = start <= now < end if start < end else now >= start or now < end
    if not inside:
        return moment
    day = moment.date() + datetime.timedelta(days=int(now >= end))
    return datetime.datetime.combine(day, end)


def quiet_length(settings: dict) -> int:
    if not settings.get('quiet_from'):
        return 0
    start, end = (datetime.time.fromisoformat(settings[key]) for key in ('quiet_from', 'quiet_to'))
    return ((end.hour - start.hour) * 3600 + (end.minute - start.minute) * 60) % 86400


def next_due(node, settings: dict, base: datetime.datetime, sent: int) -> datetime.datetime | None:
    """When the step acts next after `sent` reminders; `base` is when the last message went out."""
    reminders = node.get('reminders', [])
    if sent < len(reminders):
        return quiet_end(base + datetime.timedelta(seconds=seconds(reminders[sent])), settings)
    if 'timeout' not in node:
        return None
    due = base + datetime.timedelta(seconds=seconds(node['timeout']))
    return quiet_end(due, settings) if node['timeout'].get('next') else due


def after_answer(nodes, index: int, value) -> int:
    """The step an accepted answer leads to."""
    from relay_core.flows.contracts import next_step
    node = nodes[index]
    if node['kind'] != 'template':
        return next_step(nodes, index)
    target = next(row['next'] for row in node['choices'] if row['label'] == value)
    return position(nodes, target)


def position(nodes, identifier: str) -> int:
    return next(index for index, node in enumerate(nodes) if node['id'] == identifier)


def silence(nodes, settings: dict, window: float) -> list[float]:
    """Per step, the longest time since the person last wrote when the flow reaches it."""
    places = {node['id']: index for index, node in enumerate(nodes)}
    quiet = quiet_length(settings)
    known: dict[int, float] = {0: NEVER if is_campaign(nodes) else 0}
    pending = [0]

    def reach(index, value):
        value = value if value == NEVER or value < window else CLOSED
        if index < len(nodes) and value > known.get(index, -1):
            known[index] = value
            pending.append(index)
    while pending:
        index = pending.pop()
        node, entry = nodes[index], known[index]
        if node['kind'] in WAITING:
            answered = [places[target] for target in button_targets(node)] if node['kind'] == 'template' else [
                places[node['next']] if node.get('next') else index + 1]
            for target in answered:
                reach(target, 0)
            if node.get('wrong', {}).get('next'):
                reach(places[node['wrong']['next']], 0)
            if node.get('timeout', {}).get('next'):
                reach(places[node['timeout']['next']], entry + total(node, quiet))
        elif node['kind'] == 'condition':
            for key in ('then', 'otherwise'):
                reach(places[node[key]], entry)
        elif node['kind'] not in ('end', 'handoff'):
            reach(places[node['next']] if node.get('next') else index + 1, entry + node.get('seconds', 0))
    return [known.get(index, 0) for index in range(len(nodes))]


def total(node, quiet=0) -> int:
    """The longest time a waiting step waits before its limit."""
    reminders = node.get('reminders', [])
    return sum(seconds(row) + quiet for row in reminders) + (seconds(node['timeout']) + quiet if 'timeout' in node else 0)


def longest(nodes, settings: dict) -> int:
    """Seconds a campaign flow can wait in all, with every waiting step once."""
    quiet = quiet_length(settings)
    return sum(total(node, quiet) for node in nodes if node['kind'] in WAITING)


def duration(value: int) -> str:
    """7200 as "2 hours"."""
    parts, left = [], round(value / 60)
    for name, size in (('day', 1440), ('hour', 60), ('minute', 1)):
        count, left = divmod(left, size)
        if count:
            parts.append(f'{count} {name}' + ('' if count == 1 else 's'))
    return ' '.join(parts) or '0 minutes'


def times(nodes) -> list[dict]:
    """When each waiting step writes and stops, counted from the start of that step instead of from the message before.
    Quiet hours can move a reminder later."""
    found = []
    for index, node in enumerate(nodes):
        if node['kind'] not in WAITING or not (node.get('reminders') or 'timeout' in node):
            continue
        elapsed, reminders = 0, []
        for reminder in node.get('reminders', []):
            elapsed += seconds(reminder)
            reminders.append({'seconds': elapsed, 'after': duration(elapsed)})
        limit = node.get('timeout')
        end = {'seconds': elapsed + seconds(limit), 'after': duration(elapsed + seconds(limit)),
               **{key: limit[key] for key in ('outcome', 'next') if limit.get(key)}} if limit else None
        found.append({'step': node['id'], 'counted_from': 'sending' if node['kind'] == 'template' and not index else 'this question',
                      'reminders': reminders, 'end': end})
    return found


def window_problems(nodes, settings: dict, features: dict) -> list[str]:
    """Plain sentences for every message the channel would refuse because the person last wrote before its reply window."""
    hours = features.get('reply_window_hours')
    if not hours:
        return []
    campaign = is_campaign(nodes)
    if not campaign and not any(node.get('reminders') or node.get('timeout') for node in nodes):
        return []  # Flows without reminders and limits keep their rules.
    problems, quiet, window = [], quiet_length(settings), hours * 3600 - LATE
    for node, entry in zip(nodes, silence(nodes, settings, window), strict=True):
        if entry >= CLOSED:
            why = 'the person never wrote' if entry == NEVER else f'the person last wrote more than {hours} hours ago'
            if node['kind'] in NEEDS_MESSAGE:
                problems.append(f"Step {node['id']} can be reached when {why}, so it cannot {NEEDS_MESSAGE[node['kind']]}.")
            elif node['kind'] in ('reply', 'end') and node.get('text', '').strip() and not node.get('template'):
                fix = 'Use an approved template' if node['kind'] == 'reply' else 'Leave its message empty'
                problems.append(f"Step {node['id']} can be reached when {why}, so its text cannot be sent. {fix}.")
        elapsed = entry
        for number, reminder in enumerate(node.get('reminders', []), start=1):
            elapsed += seconds(reminder) + quiet
            if reminder.get('template') or elapsed < window:
                continue
            why = ('goes to a person who has not written yet. Use an approved template' if entry == NEVER else
                   f'can go out more than {hours} hours after the person last wrote. Use an approved template or a shorter waiting time')
            problems.append(f"Reminder {number} of step {node['id']} {why}.")
    return problems
