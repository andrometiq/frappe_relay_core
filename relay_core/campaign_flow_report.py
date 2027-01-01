"""Report of a message flow campaign: counts per outcome and answer, the list of people, and its Excel file."""
import json

import frappe

from relay_core.campaign_polls import template_buttons
from relay_core.flows import waiting
from relay_core.flows.campaign_runs import NOT_DELIVERED, RECIPIENT, RUN, STOP, row_values
from relay_core.flows.contracts import definition

WAITING, FINISHED, NOT_SENT = 'Waiting', 'Finished', 'Not sent'
PAGE = 50
CHUNK = 1000
# What the report calls the state of a row: the run's outcome, else where the person or the message is.
OUTCOME = (f"CASE WHEN f.name IS NULL THEN CASE WHEN r.status IN ('Skipped', 'Cancelled') THEN '{NOT_SENT}' "
           f"WHEN r.status IN ('Failed', 'Rejected') THEN '{NOT_DELIVERED}' ELSE '{WAITING}' END "
           f"WHEN f.status IN ('Waiting', 'Running') THEN '{WAITING}' ELSE COALESCE(NULLIF(f.outcome, ''), '{FINISHED}') END")
JOIN = f'`tab{RECIPIENT}` r LEFT JOIN `tab{RUN}` f ON f.name=CONCAT(\'RELAY-FR-\', r.name)'


def questions(nodes) -> list[dict]:
    """The steps that wait for an answer, in reading order; their variable names are the report columns."""
    found, seen = [], set()
    for node in nodes:
        if node['kind'] in waiting.WAITING and node['variable'] not in seen:
            seen.add(node['variable'])
            label = 'Answer to the template' if node['kind'] == 'template' else node['text']
            found.append({'variable': node['variable'], 'label': ' '.join(label.split())[:80],
                          'choices': node.get('input_type') in ('choice', 'multi_choice') or node['kind'] == 'template'})
    return found


def version_nodes(doc):
    return definition(frappe.db.get_value('Relay Flow Version', doc.flow_version, 'nodes'))


def summary(doc, snapshot: dict) -> dict:
    """The set-up of the campaign's flow and its live counts."""
    setup = {'buttons': template_buttons(snapshot), 'mapping': snapshot['flow'].get('buttons') or {}, 'flow': doc.get('flow'),
             'state': doc.get('flow_state') or ''}
    if not doc.get('flow_version'):
        return setup
    nodes = version_nodes(doc)
    flow = frappe.db.get_value('Relay Flow', doc.flow, ['title', 'enabled', 'published_version'], as_dict=True) or frappe._dict()
    from relay_core.campaign_flows import step_title
    setup.update({'title': flow.title, 'enabled': bool(flow.enabled), 'newer_version': flow.published_version != doc.flow_version,
                  'steps': {**{node['id']: step_title(node) for node in nodes}, STOP: 'Opt the number out'}})
    if not doc.started_at:
        return setup
    outcomes = frappe.db.sql(f'SELECT {OUTCOME} AS outcome, COUNT(*) AS count FROM {JOIN} WHERE r.campaign=%s GROUP BY 1 '
                             'ORDER BY 2 DESC, 1', doc.name, as_dict=True)
    asked = questions(nodes)
    for question in asked:
        question['answers'] = answers(doc.name, question['variable']) if question['choices'] else []
    extra = frappe.db.sql(f'''SELECT COALESCE(SUM(reminders_sent), 0), COUNT(late_at), COUNT(start_message) FROM `tab{RUN}`
        WHERE campaign=%s''', doc.name)[0]
    setup.update({'outcomes': outcomes, 'questions': asked, 'reminders': int(extra[0]), 'late': extra[1], 'wrote': extra[2]})
    return setup


def answers(campaign: str, variable: str) -> list[dict]:
    """Counts per answer. The variable is a checked name, so it is safe in the JSON path."""
    rows = frappe.db.sql(f'''SELECT JSON_UNQUOTE(JSON_EXTRACT(f.values, %s)) AS answer, COUNT(*) AS count FROM `tab{RUN}` f
        WHERE f.campaign=%s GROUP BY 1 HAVING answer IS NOT NULL ORDER BY 2 DESC, 1 LIMIT 50''', ('$.' + variable, campaign), as_dict=True)
    return rows


def people(doc, nodes, outcome=None, variable=None, answer=None, query='', after=0, limit=PAGE):
    """Rows of the report after a sheet row, filtered; limit + 1 rows tell whether more follow."""
    where, values = ['r.campaign=%s', 'r.sheet_row>%s'], [doc.name, frappe.utils.cint(after)]
    if outcome:
        where.append(f'{OUTCOME}=%s')
        values.append(str(outcome))
    if variable:
        if variable not in {question['variable'] for question in questions(nodes)}:
            frappe.throw('Choose a question of this flow')
        where.append('JSON_UNQUOTE(JSON_EXTRACT(f.values, %s))=%s')
        values += ['$.' + variable, str(answer or '')]
    if query:
        needle = '%' + str(query)[:80].replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_') + '%'
        where.append('(r.destination LIKE %s OR p.full_name LIKE %s)')
        values += [needle, needle]
    return frappe.db.sql(f'''SELECT r.sheet_row, r.destination, p.full_name AS person, r.status AS delivery, r.arguments,
        {OUTCOME} AS outcome, f.name AS run, f.values, f.reminders_sent, f.ended_at, f.late_at, f.late_answer, f.due_at, f.reason
        FROM {JOIN} LEFT JOIN `tabContact` p ON p.name=r.contact WHERE {' AND '.join(where)}
        ORDER BY r.sheet_row LIMIT {int(limit) + 1}''', values, as_dict=True)


def shown(row, asked, fields) -> dict:
    values = json.loads(row['values'] or '{}')
    times = values.get('_at') or {}

    def text(value):
        if isinstance(value, dict):
            return value.get('text') or value.get('type') or ''
        return ', '.join(map(str, value)) if isinstance(value, list) else str(value or '')
    return {**{key: row[key] for key in ('sheet_row', 'destination', 'person', 'delivery', 'outcome', 'run', 'ended_at',
                                         'late_at', 'late_answer', 'due_at')},
            'reminders': row.reminders_sent or 0, 'values': row_values(fields, json.loads(row.arguments or '{}')),
            'answers': {question['variable']: {'text': text(values.get(question['variable'])), 'at': times.get(question['variable'])}
                        for question in asked if question['variable'] in values}}


def flow_campaign(name: str):
    from relay_core.bulk_campaigns import bulk
    doc = bulk(name)
    if not doc.get('flow_version'):
        frappe.throw('This campaign has no message flow')
    return doc


@frappe.whitelist(methods=['GET'])
def report(name, outcome=None, variable=None, answer=None, query='', after=0):
    """One page of people: who answered what, when, and how it ended."""
    doc = flow_campaign(name)
    nodes, fields = version_nodes(doc), json.loads(doc.arguments)['fields']
    rows, asked = people(doc, nodes, outcome, variable, answer, query, after), questions(nodes)
    return {'name': doc.name, 'questions': asked, 'items': [shown(row, asked, fields) for row in rows[:PAGE]],
            'next': rows[PAGE - 1].sheet_row if len(rows) > PAGE else None}


@frappe.whitelist(methods=['GET'])
def download(name, outcome=None, variable=None, answer=None, query=''):
    """The same list as Excel, with the campaign's own values beside the answers."""
    from relay_core.bulk_campaigns import xlsx_response
    doc = flow_campaign(name)
    nodes, fields = version_nodes(doc), json.loads(doc.arguments)['fields']
    asked = questions(nodes)
    columns = list(row_values(fields, {}))

    def rows():
        yield ('Row', 'Mobile number', 'Name', *columns, 'Message', 'Outcome',
               *(cell for question in asked for cell in (question['label'], 'Answered at')), 'Reminders sent', 'Ended at',
               'Late answer', 'Late answer at')
        after = 0
        while True:
            page = people(doc, nodes, outcome, variable, answer, query, after, CHUNK)
            for row in page[:CHUNK]:
                item = shown(row, asked, fields)
                given = [item['answers'].get(question['variable']) or {} for question in asked]
                yield (item['sheet_row'], item['destination'], item['person'], *(item['values'][column] for column in columns),
                       item['delivery'], item['outcome'], *(cell for one in given for cell in (one.get('text'), moment(one.get('at')))),
                       str(item['reminders']), moment(item['ended_at']), item['late_answer'], moment(item['late_at']))
            if len(page) <= CHUNK:
                return
            after = page[CHUNK - 1].sheet_row
    xlsx_response(rows(), 'message-flow-report.xlsx')


def moment(value) -> str:
    return str(value)[:16] if value else ''
