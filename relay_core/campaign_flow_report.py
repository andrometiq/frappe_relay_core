"""Report of a message flow campaign: counts per outcome and answer, the list of people, and its Excel file."""
import json
import mimetypes

import frappe

from relay_core.campaign_polls import template_buttons
from relay_core.file_limits import get_received_max_bytes
from relay_core.flows import waiting
from relay_core.flows.campaign_runs import NOT_DELIVERED, RECIPIENT, RUN, STOP, row_values, slug
from relay_core.flows.contracts import definition

WAITING, FINISHED, NOT_SENT = 'Waiting', 'Finished', 'Not sent'
# Everybody of a campaign. Who was left out was never in the sending, so no result counts them.
IN_IT = "r.campaign=%s AND r.status!='Skipped'"
PAGE = 50
CHUNK = 1000
# What the report calls the state of a row: the run's outcome, else where the person or the message is.
OUTCOME = (f"CASE WHEN f.outcome='{NOT_DELIVERED}' AND r.status IN ('Pending', 'Queued') THEN '{WAITING}' WHEN f.name IS NULL THEN CASE WHEN r.status='Cancelled' THEN '{NOT_SENT}' "
           f"WHEN r.status IN ('Failed', 'Rejected') THEN '{NOT_DELIVERED}' ELSE '{WAITING}' END "
           f"WHEN f.status IN ('Waiting', 'Running') THEN '{WAITING}' ELSE COALESCE(NULLIF(f.outcome, ''), '{FINISHED}') END")
# The sheet's name for a number the contacts only know as a number.
SHEET_NAME = "CONVERT(JSON_UNQUOTE(JSON_EXTRACT(r.arguments, '$.person')) USING utf8mb4) COLLATE utf8mb4_unicode_ci"
PERSON = (f"COALESCE(IF(REPLACE(REPLACE(COALESCE(p.full_name, ''), '+', ''), ' ', '') IN ('', r.destination), NULL, p.full_name), "
          f"NULLIF({SHEET_NAME}, ''))")
REMARK_AT = "CAST(JSON_UNQUOTE(JSON_EXTRACT(f.values, '$._remark_at')) AS DATETIME(6))"  # Of the newest remark.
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
        from relay_core.campaign_flows import next_values
        return {**setup, 'next': next_values(doc, snapshot)}
    nodes = version_nodes(doc)
    version = frappe.db.get_value('Relay Flow Version', doc.flow_version, ['settings', 'template_name', 'language'], as_dict=True)
    settings = waiting.check_settings(version.settings)
    colors = settings.get('colors') or {}
    flow = frappe.db.get_value('Relay Flow', doc.flow, ['title', 'enabled', 'published_version'], as_dict=True) or frappe._dict()
    from relay_core.campaign_flows import step_title
    from relay_core.flows.attention import ticks
    setup.update({'template_name': version.template_name, 'language': version.language, 'attention': 0, 'times': waiting.times(nodes),
                  'results': [{'name': name, 'attention': tick} for name, tick in ticks(nodes, settings).items()]})
    setup.update({'title': flow.title, 'enabled': bool(flow.enabled), 'newer_version': flow.published_version != doc.flow_version, 'colors': colors,
                  'steps': {**{node['id']: step_title(node) for node in nodes}, STOP: 'Opt the number out'}})
    if not doc.started_at:
        return setup
    outcomes = frappe.db.sql(f'SELECT {OUTCOME} AS outcome, COUNT(*) AS count FROM {JOIN} WHERE {IN_IT} GROUP BY 1 '
                             'ORDER BY 2 DESC, 1', doc.name, as_dict=True)
    asked = questions(nodes)
    for question in asked:
        question['answers'] = answers(doc.name, question['variable']) if question['choices'] else []
    extra = frappe.db.sql(f'''SELECT COALESCE(SUM(reminders_sent), 0), COUNT(late_at), COUNT(start_message), COALESCE(SUM(reminders_refused), 0), MAX({REMARK_AT}) FROM `tab{RUN}` f
        WHERE campaign=%s''', doc.name)[0]
    late = frappe.db.sql(f'''SELECT late_answer AS answer, COUNT(*) AS count FROM `tab{RUN}` WHERE campaign=%s AND late_at IS NOT NULL
        GROUP BY 1 ORDER BY 2 DESC, 1 LIMIT 5''', doc.name, as_dict=True) if extra[1] else []
    from relay_core import campaign_attention
    setup.update({'attention': campaign_attention.total(doc), 'waiting': next((row['count'] for row in outcomes if row['outcome'] == WAITING), 0)})
    setup.update({'outcomes': outcomes, 'questions': asked, 'reminders': int(extra[0]), 'reminders_refused': int(extra[3]), 'late': extra[1], 'late_answers': late,
                  'wrote': extra[2], 'remarked_at': extra[4]})
    return setup


def answers(campaign: str, variable: str) -> list[dict]:
    """Counts per answer. The variable is a checked name, so it is safe in the JSON path."""
    rows = frappe.db.sql(f'''SELECT JSON_UNQUOTE(JSON_EXTRACT(f.values, %s)) AS answer, COUNT(*) AS count FROM `tab{RUN}` f
        WHERE f.campaign=%s GROUP BY 1 HAVING answer IS NOT NULL ORDER BY 2 DESC, 1 LIMIT 50''', ('$.' + variable, campaign), as_dict=True)
    return rows


def people(doc, nodes, outcome=None, variable=None, answer=None, query='', after=0, limit=PAGE, late=0, only=None, row=None):
    """Rows of the report after a sheet row, filtered; limit + 1 rows tell whether more follow. `only` is an SQL condition of
    this package with its values, `row` one sheet row."""
    where, values = [IN_IT, 'r.sheet_row>%s'], [doc.name, frappe.utils.cint(after)]
    if outcome:
        where.append(f'{OUTCOME}=%s')
        values.append(str(outcome))
    if variable:
        if variable not in {question['variable'] for question in questions(nodes)}:
            frappe.throw('Choose a question of this flow')
        where.append('JSON_UNQUOTE(JSON_EXTRACT(f.values, %s))=%s')
        values += ['$.' + variable, str(answer or '')]
    if frappe.utils.cint(late):
        where.append('f.late_at IS NOT NULL')
    if only:
        where.append(only[0])
        values += only[1]
    if row is not None:
        where.append('r.sheet_row=%s')
        values.append(frappe.utils.cint(row))
    if query:
        needle = '%' + str(query)[:80].replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_') + '%'
        where.append(f'(r.destination LIKE %s OR {PERSON} LIKE %s)')
        values += [needle, needle]
    return frappe.db.sql(f'''SELECT r.name AS recipient, r.sheet_row, r.destination, r.request_key, r.done_at, r.done_by, r.replied_at, r.modified AS changed_at, f.start_message, {PERSON} AS person, r.status AS delivery, r.arguments,
        {OUTCOME} AS outcome, f.name AS run, f.values, f.reminders_sent, f.reminders_refused, f.ended_at, f.late_at, f.late_answer, {REMARK_AT} AS remark_at, f.due_at, f.reason, r.reason AS refused, f.relay_contact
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
            'reminders': row.reminders_sent or 0, 'reminders_refused': row.reminders_refused or 0,
            'remarks': values.get('_remarks') or [], 'changes': [
                {'at': change['at'], 'from': change['from'], 'to': change['to'], 'outcome': change['outcome'],
                 'answers': [text(change['answers'][question['variable']]) for question in asked[1:] if question['variable'] in change['answers']]}
                for change in values.get('_changes') or []],
            'reason': (row.reason or '') if row.ended_at else '', 'values': row_values(fields, json.loads(row.arguments or '{}')),
            'answers': {question['variable']: {'text': text(values.get(question['variable'])), 'at': times.get(question['variable'])}
                        for question in asked if question['variable'] in values}}


def columns(doc, fields) -> dict:
    """{name of a value in the flow: its column in the sheet, or what the template calls it}."""
    mapped = json.loads(doc.column_map or '{}').get('fields') or {}
    return {slug(field): mapped.get(field['key']) or field['label'] for field in fields if not field.get('media')}


def contacts(channel: str, rows) -> dict:
    """The chat of each number that has one."""
    numbers = [row.destination for row in rows if not row.relay_contact]
    return dict(frappe.get_all('Relay Contact Endpoint', filters={'channel': channel, 'endpoint': ['in', numbers], 'verified': 1},
                               fields=['endpoint', 'relay_contact'], as_list=True, limit_page_length=0)) if numbers else {}


def header_item(arguments):
    return (json.loads(arguments or '{}').get('values') or {}).get('header_media')


def document_name(arguments) -> str:
    """Name of the file the person got with the campaign message, '' without one."""
    item = header_item(arguments)
    return item['filename'] if isinstance(item, dict) else str(item or '').split('?')[0].rstrip('/').rsplit('/', 1)[-1]


def flow_campaign(name: str):
    from relay_core.bulk_campaigns import bulk
    doc = bulk(name)
    if not doc.get('flow_version'):
        frappe.throw('This campaign has no message flow')
    return doc


@frappe.whitelist(methods=['GET'])
def report(name, outcome=None, variable=None, answer=None, query='', after=0, late=0):
    """One page of people: who answered what, when, and how it ended."""
    doc = flow_campaign(name)
    nodes, fields = version_nodes(doc), json.loads(doc.arguments)['fields']
    rows, asked = people(doc, nodes, outcome, variable, answer, query, after, late=late), questions(nodes)
    chats = contacts(doc.channel, rows[:PAGE])
    from relay_core import campaign_attention
    more = campaign_attention.extras(doc, rows[:PAGE])
    return {'name': doc.name, 'questions': asked, 'columns': columns(doc, fields), 'items': [
                {**shown(row, asked, fields), 'contact': row.relay_contact or chats.get(row.destination), 'document': document_name(row.arguments),
                 **more[row.recipient]}
                for row in rows[:PAGE]],
            'next': rows[PAGE - 1].sheet_row if len(rows) > PAGE else None}


@frappe.whitelist(methods=['GET'])
def download(name, outcome=None, variable=None, answer=None, query='', late=0):
    """The same list as Excel, with the campaign's own values beside the answers."""
    from relay_core.bulk_campaigns import xlsx_response
    doc = flow_campaign(name)
    nodes, fields = version_nodes(doc), json.loads(doc.arguments)['fields']
    asked = questions(nodes)
    given = columns(doc, fields)

    def rows():
        yield ('Row', 'Mobile number', 'Name', *given.values(), 'Message', 'Outcome',
               *(cell for question in asked for cell in (question['label'], 'Answered at')), 'Reminders sent', 'Ended at',
               'Late answer', 'Late answer at', 'Reminders not sent', 'Note', 'Wrote', 'Answer changed')
        after = 0
        while True:
            page = people(doc, nodes, outcome, variable, answer, query, after, CHUNK, late)
            for row in page[:CHUNK]:
                item = shown(row, asked, fields)
                replies = [item['answers'].get(question['variable']) or {} for question in asked]
                yield (item['sheet_row'], item['destination'], item['person'], *(item['values'][column] for column in given),
                       item['delivery'], item['outcome'], *(cell for one in replies for cell in (one.get('text'), moment(one.get('at')))),
                       str(item['reminders']), moment(item['ended_at']), item['late_answer'], moment(item['late_at']), str(item['reminders_refused']), item['reason'],
                       '\n'.join(f"{moment(remark['at'])} {remark['text']}" for remark in item['remarks']),
                       '\n'.join(f"{moment(change['at'])} {change['from']} → {change['to']}" for change in item['changes']))
            if len(page) <= CHUNK:
                return
            after = page[CHUNK - 1].sheet_row
    xlsx_response(rows(), 'message-flow-report.xlsx')


@frappe.whitelist(methods=['GET'])
def late_changes(name):
    """People whose result stands although they tapped another button of the campaign's question after their flow had ended.
    Only a list: `next_text` is what the other answer leads to, and `open` says whether a text can still reach the person."""
    from relay_core.service_window import status
    doc = flow_campaign(name)
    nodes, snapshot = version_nodes(doc), json.loads(doc.arguments)
    buttons, steps = snapshot['flow'].get('buttons') or {}, {node['id']: node for node in nodes}
    answer = f"JSON_UNQUOTE(JSON_EXTRACT(f.values, '$.{nodes[0]['variable']}'))"
    other = ('f.late_answer IN %s AND f.late_answer!=' + answer, [tuple(buttons) or ('',)])
    found, after = [], 0
    while True:
        rows = people(doc, nodes, after=after, limit=CHUNK, only=other)
        for row in rows[:CHUNK]:
            step = steps.get(buttons[row.late_answer]) or {}
            found.append({**{key: row[key] for key in ('sheet_row', 'person', 'destination', 'outcome', 'late_answer', 'late_at')},
                          'answer': json.loads(row['values'])[nodes[0]['variable']], 'next_text': step.get('text') or '',
                          'open': bool(row.relay_contact and status(row.relay_contact, doc.channel, row.destination)['open'])})
        if len(rows) <= CHUNK:
            return {'name': doc.name, 'items': found}
        after = rows[CHUNK - 1].sheet_row


@frappe.whitelist(methods=['GET'])
def document(name, row):
    """The header file that went to one person: the campaign's own private file, or the link of the row."""
    from relay_core.attachments import response
    from relay_core.campaign_media import header_bytes, header_file
    doc = flow_campaign(name)
    arguments = frappe.db.get_value(RECIPIENT, {'campaign': doc.name, 'sheet_row': frappe.utils.cint(row)}, 'arguments')
    item = header_item(arguments)
    if not item:
        raise frappe.DoesNotExistError('This person got no file')
    if isinstance(item, str):
        if not item.startswith('https://'):
            raise frappe.DoesNotExistError('This person got no file')
        frappe.response.update({'type': 'redirect', 'location': item})
        return None
    file = header_file(doc.name, item)
    file.check_permission('read')
    return response(header_bytes(file, get_received_max_bytes()), mimetypes.guess_type(item['filename'])[0] or '', item['filename'], 0)


def moment(value) -> str:
    return str(value)[:16] if value else ''
