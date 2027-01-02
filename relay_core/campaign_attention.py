"""The people of a message flow campaign who need somebody: why, their ticket, and who settled it."""
import json

import frappe

from relay_core import campaign_again, campaign_flow_report as reports
from relay_core.flows import attention, waiting
from relay_core.flows.campaign_runs import ENDED, NOT_DELIVERED, RECIPIENT, RUN, STOPPED, only_courtesy, run_name
from relay_core.flows.contracts import definition

PAGE = 50
# A newer answer, message or result than the moment somebody said Done needs a look again.
SETTLED = (f"(r.done_at IS NOT NULL AND r.done_at >= GREATEST(COALESCE(f.late_at, r.done_at), COALESCE(f.ended_at, r.done_at), "
           f"COALESCE({reports.REMARK_AT}, r.done_at)))")
WROTE = f"({reports.REMARK_AT} > COALESCE(r.done_at, '1900-01-01'))"


def groups(doc) -> list[str]:
    """The results of this campaign's flow that need attention, answered late first."""
    version = frappe.db.get_value('Relay Flow Version', doc.flow_version, ['nodes', 'settings'], as_dict=True)
    ticks = attention.ticks(definition(version.nodes), waiting.check_settings(version.settings))
    return sorted((name for name, tick in ticks.items() if tick), key=lambda name: name != attention.LATE)


def group_sql(wanted) -> tuple[str, list]:
    """The group a person stands in, as one SQL value: NULL for somebody who needs nothing."""
    results = [name for name in wanted if name not in (attention.LATE, attention.WROTE)]
    late = f"WHEN f.late_at IS NOT NULL THEN '{attention.LATE}' " if attention.LATE in wanted else ''
    wrote = f"WHEN {WROTE} THEN '{attention.WROTE}' " if attention.WROTE in wanted else ''
    return (f"CASE WHEN {SETTLED} THEN NULL {late}WHEN {reports.OUTCOME} IN %s AND NOT ({reports.OUTCOME}='{STOPPED}' AND COALESCE(f.reason, '')=%s) "
            f'THEN {reports.OUTCOME} {wrote}END'), [tuple(results) or ('',), ENDED]


def counts(doc) -> dict[str, int]:
    """{group: people}, without the groups nobody is in."""
    if not doc.get('flow_version') or not doc.get('started_at'):
        return {}
    wanted = groups(doc)
    place, values = group_sql(wanted)
    found = dict(frappe.db.sql(f'SELECT {place} AS place, COUNT(*) FROM {reports.JOIN} WHERE {reports.IN_IT} GROUP BY 1 HAVING place IS NOT NULL',
                               (*values, doc.name)))
    last = (attention.WROTE, attention.LATE, NOT_DELIVERED)
    order = [*(name for name in wanted if name not in last), *last]
    return {name: int(found[name]) for name in order if found.get(name)}


def total(doc) -> int:
    return sum(counts(doc).values())


def store(name: str) -> int:
    """Keep the number with the campaign for the list. Only these two places write it: a refresh and Done."""
    doc = frappe.db.get_value('Relay Campaign', name, ['name', 'flow_version', 'started_at', 'attention_count'], as_dict=True)
    if not doc:
        return 0
    number = total(doc)
    if number != (doc.attention_count or 0):
        frappe.db.sql('UPDATE `tabRelay Campaign` SET attention_count=%s WHERE name=%s', (number, name))
        frappe.db.commit()
    return number


# One person

def extras(doc, rows) -> dict[str, dict]:
    """{recipient: what the screens add to a person}: may the message go again, the ticket, who settled it."""
    closed, linked, wanted = campaign_again.is_closed(doc), tickets(rows), set(groups(doc)) if doc.get('started_at') else set()
    names = dict(frappe.get_all('User', filters={'name': ['in', [row.done_by for row in rows if row.done_by] or ['']]},
                                fields=['name', 'full_name'], as_list=True, limit_page_length=0))
    found = {}
    for row in rows:
        again, note = campaign_again.state(row.delivery, bool(row.start_message or row.replied_at), closed)
        done = is_settled(row)
        found[row.recipient] = {'again': again, 'again_note': note, 'ticket': linked.get(row.recipient),
                                'done': {'by': row.done_by, 'name': names.get(row.done_by) or row.done_by, 'at': row.done_at} if done else None,
                                'attention': not done and is_wanted(row, wanted)}
    return found


def is_settled(row) -> bool:
    return bool(row.done_at) and all(row.done_at >= at for at in (row.late_at, row.ended_at, row.remark_at) if at)


def is_wanted(row, wanted) -> bool:
    if row.late_at and attention.LATE in wanted:
        return True
    if row.remark_at and attention.WROTE in wanted and not (row.done_at and row.done_at >= row.remark_at):
        return True
    return row.outcome in wanted and not (row.outcome == STOPPED and row.reason == ENDED)


def answer_messages(rows) -> dict[str, str]:
    """{message: recipient} of every answer the people gave in this campaign, and of the campaign's message in their chat."""
    if not rows:  # An empty list in a filter finds every message without a key.
        return {}
    runs = {run_name(row.recipient): row.recipient for row in rows}
    found = {row.message: runs[row.run] for row in frappe.get_all('Relay Flow Event', filters={'run': ['in', list(runs)], 'message': ['is', 'set']},
             fields=['message', 'run'], order_by='creation asc', limit_page_length=0)}
    keys = {row.request_key: row.recipient for row in rows}
    found.update({row.name: keys[row.source_key] for row in frappe.get_all('Relay Message', filters={'source_key': ['in', list(keys)]},
                  fields=['name', 'source_key'], limit_page_length=0)})
    return found


def tickets(rows) -> dict[str, dict]:
    """{recipient: ticket}: the newest ticket that holds one of these messages and that the user may read."""
    messages = answer_messages(rows)
    if not messages:
        return {}
    links = frappe.get_all('Relay Ticket Message', filters={'parenttype': 'Relay Ticket', 'message': ['in', list(messages)]},
                           fields=['parent', 'message'], limit_page_length=0)
    if not links:
        return {}
    allowed = {row.name: row for row in frappe.get_list('Relay Ticket', filters={'name': ['in', list({link.parent for link in links})]},
               fields=['name', 'subject', 'ticket_status as status', 'creation'], page_length=0)}
    found = {}
    for link in sorted(links, key=lambda link: str(allowed[link.parent].creation) if link.parent in allowed else ''):
        if ticket := allowed.get(link.parent):
            found[messages[link.message]] = {'name': ticket.name, 'subject': ticket.subject, 'status': ticket.status}
    return found


def person(row, asked, fields, chats, more) -> dict:
    """One line of the list: what the person said, and what can be done."""
    shown = reports.shown(row, asked, fields)
    said = [{'question': question['label'], **shown['answers'][question['variable']]} for question in asked if question['variable'] in shown['answers']]
    wrote = next((remark for remark in reversed(shown['remarks']) if not only_courtesy(remark['text'])), None)
    note = shown['late_answer'] if row.late_at else wrote['text'] if wrote else said[-1]['text'] if said else reports_reason(row, fields)
    return {**{key: shown[key] for key in ('sheet_row', 'person', 'destination', 'outcome', 'late_answer', 'late_at', 'ended_at', 'delivery', 'remarks', 'changes')},
            'said': said, 'wrote': wrote['text'] if wrote else None, 'note': note, 'at': row.late_at or (wrote or (said[-1] if said else {})).get('at') or row.ended_at or row.changed_at,
            'contact': row.relay_contact or chats.get(row.destination), 'document': reports.document_name(row.arguments), **more}


def reports_reason(row, fields) -> str:
    """Why nobody answered: what WhatsApp said about the message, else why the run ended."""
    from relay_core.bulk_campaigns import friendly_reason
    if row.delivery == 'Failed':
        return friendly_reason(row.refused, fields) or 'The message did not arrive'
    return row.reason or ''


def listed(doc, rows) -> list[dict]:
    nodes, fields = reports.version_nodes(doc), json.loads(doc.arguments)['fields']
    asked, chats, more = reports.questions(nodes), reports.contacts(doc.channel, rows), extras(doc, rows)
    return [person(row, asked, fields, chats, more[row.recipient]) for row in rows]


@frappe.whitelist(methods=['GET'])
def people(name, group=None, after=0):
    """Who needs somebody, by reason: 50 people of every group, or the next 50 of one."""
    doc = reports.flow_campaign(name)
    found, place = counts(doc), group_sql(groups(doc))
    if group and group not in found:
        found = {**found, group: 0}
    nodes, result = reports.version_nodes(doc), []
    for title in [group] if group else found:
        rows = reports.people(doc, nodes, after=after if group else 0, only=(f'{place[0]}=%s', [*place[1], title]))
        result.append({'name': title, 'kind': {attention.LATE: 'late', attention.WROTE: 'wrote', NOT_DELIVERED: 'undelivered'}.get(title, 'result'), 'count': found[title],
                       'items': listed(doc, rows[:PAGE]), 'next': rows[PAGE - 1].sheet_row if len(rows) > PAGE else None})
    return {'name': name, 'total': sum(found.values()), 'groups': result}


def one(doc, row) -> frappe._dict:
    rows = reports.people(doc, reports.version_nodes(doc), row=row)
    if not rows:
        frappe.throw('This person is not in the campaign', frappe.DoesNotExistError)
    return rows[0]


@frappe.whitelist(methods=['POST'])
def done(name, row, done=1):
    """Somebody settled what this person answered, or takes that back. A newer answer needs a look again by itself."""
    from relay_core.bulk_updates import changed
    doc = reports.flow_campaign(name)
    if not doc.started_at:
        frappe.throw('This campaign was not sent yet')
    found = one(doc, row)
    if not frappe.utils.cint(done):
        values = (None, None)
    elif is_settled(found):
        values = None  # The first name and time stay.
    else:
        values = (frappe.utils.now_datetime(), frappe.session.user)
    if values:
        # Not its modified time: that says when the message arrived.
        frappe.db.sql(f'UPDATE `tab{RECIPIENT}` SET done_at=%s, done_by=%s WHERE name=%s', (*values, found.recipient))
        frappe.db.commit()
    number = store(name)
    changed(name)
    return {'person': listed(doc, [one(doc, row)])[0], 'total': number}


@frappe.whitelist(methods=['POST'])
def make_ticket(name, row, subject=None):
    """A ticket with what this person answered in the campaign. A second call gives the ticket that is there."""
    from relay_core import locks, tickets as ticket_service
    doc = reports.flow_campaign(name)
    found = one(doc, row)
    with locks.lock('relay-campaign-ticket:' + found.recipient, timeout=60, blocking_timeout=20):
        frappe.db.commit()
        if ticket := tickets([found]).get(found.recipient):
            return {'ticket': ticket, 'made': False}
        messages = list(answer_messages([found]))
        if not messages:
            frappe.throw('There is no chat with this person yet, so a ticket has nothing to belong to')
        shown = listed(doc, [found])[0]
        lines = [f"{item['question']}: {item['text']}" for item in shown['said']]
        if shown['late_answer']:
            lines.append(f"Answered late: {shown['late_answer']}")
        lines += [f"Wrote: {remark['text']}" for remark in shown['remarks']]
        reason = ': '.join(filter(None, [shown['outcome'], shown['note']]))
        title = ' '.join(str(subject or '').split()) or ', '.join(filter(None, [shown['person'], reason]))
        # The newest 50 messages are more than any flow asks.
        made = ticket_service.create(title[:140], messages=messages[-50:], brief='\n'.join([f'Campaign: {doc.title}', *lines])[:500],
                                     request_key=f'campaign-{found.recipient}')
        frappe.db.commit()
    ticket = tickets([found]).get(found.recipient) or {'name': made['name'], 'subject': title[:140], 'status': made['ticket_status']}
    return {'ticket': ticket, 'made': True}
