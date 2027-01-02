"""The approved template a campaign flow starts from: its state at WhatsApp, its text, and whether its buttons are the flow's."""
import re

import frappe

from relay_core import bulk_sheet
from relay_core.flows import waiting
from relay_core.settings import value as connection_value

TEMPLATE = 'Relay WhatsApp Template'
STATES = {'PAUSED': 'WhatsApp paused the message {name} because of low quality. Wait until it is active again, or choose another message.',
          'DISABLED': 'WhatsApp switched the message {name} off because of low quality. Choose another message.',
          'REJECTED': 'WhatsApp rejected the message {name}. Change it under Templates, or choose another message.',
          'PENDING': 'WhatsApp still checks the message {name}. Wait until it is approved, or choose another message.',
          'IN_APPEAL': 'WhatsApp still checks the message {name}. Wait until it is approved, or choose another message.'}
GONE = 'The message {name} ({language}) is not at WhatsApp any more. Choose another message.'


def state(name: str, language: str) -> str:
    """Status in Relay's copy of the template list, '' when the list does not have it. An approved one wins over an older copy."""
    found = frappe.get_all(TEMPLATE, filters={'template_name': name, 'language': language}, pluck='status',
                           order_by='modified desc', limit_page_length=20)
    return 'APPROVED' if 'APPROVED' in found else found[0] if found else ''


def state_problem(name: str, language: str, status: str) -> str:
    """'' also while nothing is known: the live check before sending has the last word."""
    return '' if not status or status == 'APPROVED' else STATES.get(status, GONE).format(name=name, language=language)


def content(name: str, language: str, channel: str, live=False) -> dict | None:
    """The template's parts from Relay's cache; only `live` asks Hub when the cache has none."""
    from relay_core import whatsapp_templates as templates
    if live:
        return templates.definition(name, language, channel)
    account = connection_value('relay_hub_account')
    target = templates.template_channel(account, channel)
    return frappe.cache.hget(templates.definitions_key(account, target.waba_id or None), f'{name}|{language}')


def buttons(template: dict | None) -> list[str]:
    from relay_core.campaign_polls import template_buttons
    return template_buttons({'template': template or {}})


def same(labels, others) -> bool:
    """The same buttons in any order; upper and lower case count as the same, as for a typed answer."""
    return {label.casefold() for label in labels} == {label.casefold() for label in others}


def fields(template: dict | None) -> list[dict]:
    try:
        found = bulk_sheet.template_fields(template or {})
    except ValueError:
        return []
    return [{'key': field['key'], 'label': field['label'], 'name': field.get('name')} for field in found]


def text(template: dict | None) -> str:
    parts = {str(part.get('type') or '').upper(): part for part in (template or {}).get('components') or []}
    return '\n'.join(filter(None, [(parts.get('HEADER') or {}).get('text'), (parts.get('BODY') or {}).get('text')]))


def header(template: dict | None) -> str:
    part = next((part for part in (template or {}).get('components') or [] if str(part.get('type') or '').upper() == 'HEADER'), None)
    return str(part.get('format') or 'TEXT').upper() if part else ''


def describe(name: str, language: str, channel: str, template=None) -> dict:
    """What the screens show of a template, without a Hub call. `template` is its known content, else the cache is read."""
    known = content(name, language, channel)
    template, status = template or known, state(name, language) or str((known or {}).get('status') or '').upper()
    return {'name': name, 'language': language, 'status': status, 'text': text(template), 'header': header(template),
            'buttons': buttons(template), 'fields': fields(template), 'problem': state_problem(name, language, status)}


def errors(flow, nodes, live=False) -> list[dict]:
    """What is wrong between a campaign flow and its template, each with the button it is about."""
    name, language = flow.get('template_name'), flow.get('language')
    if not waiting.is_campaign(nodes) or not name:
        return []  # A flow from before the template was stored gets it from its first campaign.
    found, template = [], content(name, language, flow.get('channel'), live)
    status = state(name, language) or str((template or {}).get('status') or ('DELETED' if live else '')).upper()
    if problem := state_problem(name, language, status):
        found.append({'step': '', 'part': 'template', 'message': problem})
    return found + (button_errors(nodes[0], buttons(template)) if template else [])


def button_errors(node, labels) -> list[dict]:
    """The buttons of the template without a step, and the lines of the flow without a button."""
    if not labels:
        return [{'step': node['id'], 'part': 'template', 'message': 'This message has no reply buttons, so nothing can follow an answer. Choose a message with buttons.'}]
    known = {row['label'].casefold() for row in node['choices'] if row.get('next')}
    own = {label.casefold() for label in labels}
    return [{'step': node['id'], 'part': 'buttons', 'button': label, 'message': f'The button {label} has no next step.'}
            for label in labels if label.casefold() not in known] + [
           {'step': node['id'], 'part': 'buttons', 'button': row['label'], 'message': f"The message has no button {row['label']}. It has: {', '.join(labels)}."}
            for row in node['choices'] if row['label'].casefold() not in own]


def place(message: str, nodes=()) -> dict:
    """An error as {step, part, number, message}: the line of the screen it belongs to."""
    if found := re.match(r'Reminder (\d+) of step ([a-z][a-z0-9_]*)', message):
        return {'step': found[2], 'part': 'reminder', 'number': int(found[1]), 'message': message}
    if found := re.match(r'Step ([a-z][a-z0-9_]*)\b(?:: )?', message):
        return {'step': found[1], 'part': 'text' if 'text' in message else '', 'message': message[found.end():] if found[0].endswith(': ') else message}
    if found := re.match(r'Template ([a-z0-9_]+)\b', message):
        for node in nodes:
            for number, reminder in enumerate(node.get('reminders') or [], start=1):
                if (reminder.get('template') or {}).get('name') == found[1]:
                    return {'step': node['id'], 'part': 'reminder', 'number': number, 'message': message}
            if (node.get('template') or {}).get('name') == found[1]:
                return {'step': node['id'], 'part': 'template', 'message': message}
    return {'step': '', 'part': '', 'message': message}
