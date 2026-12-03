"""An in-memory site for chat summary tests: Relay Contact Summary, Relay Memory and Relay Message rows behind
frappe.get_all, frappe.db.get_value and frappe.db.count, a chat whose saves stay in that store, and a fake model."""
import datetime
import json
import operator
from unittest.mock import MagicMock, patch

import frappe
from frappe import _dict

from relay_core.ai import contact_summary

CHAT = 'RELAY-CON-0000000001'
KEY = ('Relay Contact', CHAT)
TODAY = datetime.date(2026, 12, 3)
OPERATORS = {'<': operator.lt, '<=': operator.le, '>': operator.gt, '>=': operator.ge}


def message(number, day, direction='Incoming', text='Where is my order SO-0001?', channel='CH-1'):
    at = datetime.datetime.combine(day, datetime.time(10, number % 60))
    return _dict(name=f'RELAY-MSG-{number:010d}', relay_contact=CHAT, channel=channel, direction=direction, sent_at=at,
                 creation=at, content=text, message_data={'kind': 'text', 'text': text}, transcript=None,
                 business_doctype=None, business_name=None, sender_endpoint='919800000001',
                 owner='staff@example.com', legacy_author=None, legacy_triage=0)


def line(row, medium):
    return f'{str(row.sent_at)[:16]} | {medium} | Ram | {row.content} | - | -'


def matches(row, filters) -> bool:
    for field, condition in (filters or {}).items():
        value = row.get(field)
        if isinstance(condition, list):
            kind, other = condition
            if kind == 'in':
                ok = value in other
            elif kind == 'is':
                ok = bool(value) == (other == 'set')
            else:
                ok = value is not None and OPERATORS[kind](value, other)
        else:
            ok = value == condition
        if not ok:
            return False
    return True


class Store:
    """Rows by DocType, read with the frappe.get_all filters the chat summary uses."""

    def __init__(self):
        self.tables = {contact_summary.DOCTYPE: [], contact_summary.PERIOD: [], contact_summary.MESSAGE: []}

    def rows(self, doctype, filters=None):
        return [row for row in self.tables[doctype] if matches(row, filters)]

    def get_all(self, doctype, filters=None, fields=None, order_by=None, limit=None, pluck=None, distinct=False,
                **kwargs):
        rows = self.rows(doctype, filters)
        for part in reversed([part.split() for part in (order_by or '').split(',') if part.strip()]):
            rows = sorted(rows, key=lambda row: str(row.get(part[0]) or ''), reverse=part[-1] == 'desc')
        if pluck:
            values = [row.get(pluck) for row in rows]
            return list(dict.fromkeys(values)) if distinct else values[:limit]
        rows = rows[:limit] if limit else rows
        aliases = [field.split(' as ') for field in fields or () if ' as ' in field]
        return [_dict(row, **{alias: row.get(field) for field, alias in aliases}) for row in rows]

    def get_value(self, doctype, filters, fields=None, as_dict=False, **kwargs):
        rows = self.rows(doctype, filters)
        if not rows:
            return None
        return _dict(rows[0]) if not isinstance(fields, str) else rows[0].get(fields)

    def count(self, doctype, filters=None):
        return len(self.rows(doctype, filters))

    def periods(self, level=None):
        return sorted((row for row in self.tables[contact_summary.PERIOD] if not level or row.level == level),
                      key=lambda row: row.period_start)


class FakeChat(contact_summary.ContactSummary):
    """A chat whose saves and raw message reads use the Store."""

    def __init__(self, store, today=TODAY, budget=None):
        super().__init__(CHAT, KEY, today=today, budget=budget)
        self.store = store

    def save(self, **values):
        rows = self.store.rows(contact_summary.DOCTYPE, self.chat)
        if rows:
            rows[0].update(values)
        else:
            self.store.tables[contact_summary.DOCTYPE].append(_dict(name=CHAT, **self.chat, **values))
        self.row.update({**values, 'name': CHAT})

    def save_period(self, row, **values):
        if not row.get('name'):
            row.name = f'MEM-{len(self.store.tables[contact_summary.PERIOD]) + 1}'
            self.store.tables[contact_summary.PERIOD].append(_dict(self.chat, name=row.name, level=row.level,
                                                                   period_start=row.period_start,
                                                                   period_end=row.period_end))
        stored = next(item for item in self.store.tables[contact_summary.PERIOD] if item.name == row.name)
        stored.update(values)
        row.update(values)

    def messages_in(self, start, end, name, newest_first):
        rows = [row for row in self.store.tables[contact_summary.MESSAGE]
                if start <= row.sent_at.date() < end and matches(row, {'name': name})]
        return sorted(rows, key=lambda row: row.name, reverse=newest_first)[:contact_summary.MAX_NEW_MESSAGES]

    def edge(self, newest):
        rows = self.store.tables[contact_summary.MESSAGE]
        if not rows:
            return None
        return max(rows, key=lambda row: row.name) if newest else min(rows, key=lambda row: row.sent_at)


class Model:
    """A fake summary model that records every prompt and answers by prompt kind."""

    def __init__(self):
        self.prompts = []
        self.mock = MagicMock(side_effect=self.answer)

    def answer(self, model, prompt, **kwargs):
        prompt = json.loads(prompt)
        self.prompts.append(prompt)
        if prompt['instruction'] == contact_summary.WEEK_PROMPT:
            return {'week': f'- week of {prompt["period_start"]}: {len(prompt["new_messages"])} new',
                    'facts': ['Call me Ram'], 'open_requests': ['Status of SO-0001'], 'mood': 'annoyed',
                    'mood_reason': 'The order is late.'}
        count = len(prompt.get('new_messages') or []) or 1
        return {'summary': f'- {prompt["level"]} {prompt["period_start"]}: {count} more'}

    def kinds(self):
        return [{contact_summary.WEEK_PROMPT: 'week', contact_summary.SEGMENT_PROMPT: 'segment',
                 contact_summary.ROLL_PROMPT: 'roll'}[prompt['instruction']] for prompt in self.prompts]


def site(test, store, model=None):
    """Patch frappe and the model for `test`; returns the Model."""
    model = model or Model()
    database = MagicMock(get_value=store.get_value, count=store.count)
    for item in (patch.object(frappe, 'get_all', store.get_all, create=True), patch.object(frappe, 'db', database),
                 patch.object(frappe, 'logger', create=True),
                 patch.object(frappe, 'get_cached_value', create=True, return_value='Sim Company'),
                 patch('relay_core.ai.adapter.complete_json', model.mock),
                 patch.object(contact_summary, 'event_line', side_effect=line),
                 patch.object(contact_summary, 'medium_of', return_value='WhatsApp'),
                 patch.object(contact_summary, 'parts', return_value=[{'relay_contact': CHAT, 'legacy_triage': 0}]),
                 patch.object(contact_summary, 'now_datetime', return_value=datetime.datetime(2026, 12, 3, 9))):
        test.enterContext(item)
    return model

