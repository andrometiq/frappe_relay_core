"""Range metrics of the ticket dashboard: people, business groups and chats, and the to-do board by ticket type.

Every metric is one grouped query under the user's ticket or chat permissions, bounded by the range or by the open
backlog; none runs per ticket or per chat."""
import datetime

import frappe
from relay_core.permissions import can_manage, require_access

PERIOD_DAYS = {'today': 1, '7d': 7, '30d': 30}
MAX_DAYS = 92
OVERDUE_HOURS = 48
TODO_OVERDUE_HOURS = 24
MAX_GROUPS = 30
OLDEST_CHATS = 10
OTHER_TYPES = 'Other business types'
NO_WORK = {'open': 0, 'overdue': 0, 'oldest_open': None}


@frappe.whitelist(methods=['GET'])
def metrics(period='7d', start=None, end=None):
    """Created, resolved, response and resolution figures for a date range, the open work per person and group, and the
    chats that wait for a reply. Message figures are a current snapshot."""
    require_access()
    first, last = date_range(period, start, end)
    overdue_before = frappe.utils.add_to_date(frappe.utils.now_datetime(), hours=-OVERDUE_HOURS)
    values = {'start': first, 'end': last}
    permitted = permitted_tickets(values)
    resolved = resolved_tickets(first, last)
    responses = first_responses(permitted, values)
    btypes = business_types()
    groups = ticket_groups(permitted, values, btypes=btypes)
    return {
        'range': {'period': period, 'start': str(first), 'end': str(last), 'today': frappe.utils.today(),
                  'overdue_before': str(overdue_before)},
        'totals': {'created': sum(group['created'] for group in groups), 'resolved': len(resolved),
                   'first_response_avg': average(reply_seconds(responses)),
                   'first_response_waiting': sum(1 for row in responses if not row.first_reply),
                   'resolution_avg': average(resolution_seconds(resolved))},
        'people': people(open_work(overdue_before), resolved, responses),
        'groups': groups,
        'messages': messages(btypes=btypes),
    }


@frappe.whitelist(methods=['GET'])
def todo():
    """The to-do board: open, overdue and oldest open ticket per ticket type and per assignee, today's created and closed
    tickets per type, and the session user's own queue. Overdue is open for more than TODO_OVERDUE_HOURS. The table per
    assignee is for managers."""
    require_access()
    overdue_before = frappe.utils.add_to_date(frappe.utils.now_datetime(), hours=-TODO_OVERDUE_HOURS)
    start, end = date_range('today')
    work = open_work(overdue_before)
    manager = can_manage()
    return {
        'overdue_before': str(overdue_before), 'overdue_hours': TODO_OVERDUE_HOURS, 'today': {'start': str(start), 'end': str(end)},
        'types': todo_types(open_work(overdue_before, 'ticket_type'), created_by_type(start, end), closed_by_type(start, end)),
        'mine': work.get(frappe.session.user, NO_WORK),
        'manager': manager,
        'assignees': sorted((dict(row, user=user) for user, row in work.items()),
                            key=lambda row: (not row['user'], -row['open'], -row['overdue'], row['user'])) if manager else [],
    }


def todo_types(work, created, closed):
    """One card per ticket type in sort order, then "No type" when it has tickets, each with its open work and today's figures."""
    types = frappe.get_all('Relay Ticket Type', fields=['name', 'label', 'colour'], order_by='sort_order asc, name asc', limit_page_length=0)
    rows = [{'ticket_type': row.name, 'label': row.label or row.name, 'colour': row.colour or 'gray'} for row in types]
    rows.append({'ticket_type': '', 'label': 'No type', 'colour': 'gray'})
    cards = []
    for row in rows:
        card = dict(row, **work.get(row['ticket_type'], NO_WORK), created_today=created.get(row['ticket_type'], 0),
                    closed_today=closed.get(row['ticket_type'], 0))
        if row['ticket_type'] or card['open'] or card['created_today'] or card['closed_today']:
            cards.append(card)
    return cards


def created_by_type(start, end):
    """{ticket_type: tickets} of the readable tickets created in [start, end), in one grouped query."""
    from relay_core.tickets import staff_filters
    rows = frappe.get_list('Relay Ticket', filters=staff_filters({}, ['creation', '>=', start], ['creation', '<', end]),
                           fields=['ticket_type', {'COUNT': 'name', 'as': 'tickets'}], group_by='ticket_type', order_by='',
                           limit_page_length=0)
    return {row.ticket_type or '': int(row.tickets) for row in rows}


def closed_by_type(start, end):
    """{ticket_type: tickets} of the readable tickets resolved in [start, end)."""
    counts = {}
    for row in resolved_tickets(start, end):
        counts[row['ticket_type'] or ''] = counts.get(row['ticket_type'] or '', 0) + 1
    return counts


def date_range(period='7d', start=None, end=None):
    """[start, end) of a period in system time: today, the last 7 or 30 days with today, or custom dates of at most
    MAX_DAYS that end by today."""
    today = frappe.utils.getdate(frappe.utils.today())
    if period in PERIOD_DAYS:
        first, last = today - datetime.timedelta(days=PERIOD_DAYS[period] - 1), today
    elif period == 'custom':
        first, last = range_date(start), range_date(end)
        if first > last or last > today or (last - first).days >= MAX_DAYS:
            frappe.throw('Invalid dashboard range')
    else:
        frappe.throw('Invalid dashboard range')
    midnight = datetime.time()
    return datetime.datetime.combine(first, midnight), datetime.datetime.combine(last + datetime.timedelta(days=1), midnight)


def range_date(value):
    try:
        if not isinstance(value, str) or len(value) != 10:
            raise ValueError
        return datetime.date.fromisoformat(value)
    except ValueError:
        frappe.throw('Invalid dashboard range')


def permitted_tickets(values):
    """SQL for the names of the staff tickets the user reads, the scope of tickets.directory."""
    from relay_core.business_groups import bound_query
    from relay_core.tickets import staff_filters
    query = frappe.qb.get_query('Relay Ticket', fields=['name'], filters=staff_filters({}), ignore_permissions=False, order_by='')
    return bound_query(query, values, 'permitted_')


def average(samples):
    return round(sum(samples) / len(samples)) if samples else None


def seconds(start, end):
    return (frappe.utils.get_datetime(end) - frappe.utils.get_datetime(start)).total_seconds()


def resolved_tickets(start, end):
    """[{name, assigned_to, ticket_type, creation, closed_at}] of the readable tickets resolved in the range."""
    from relay_core.tickets import resolved_between, staff_filters
    closed = resolved_between(start, end)
    if not closed:
        return []
    rows = frappe.get_list('Relay Ticket', filters=staff_filters({'name': ['in', list(closed)]}),
                           fields=['name', 'assigned_to', 'ticket_type', 'creation'], order_by='', limit_page_length=0)
    return [dict(row, closed_at=closed[row.name]) for row in rows]


def resolution_seconds(rows):
    """Open-to-closed times; a ticket created closed has none."""
    return [seconds(row['creation'], row['closed_at']) for row in rows
            if frappe.utils.get_datetime(row['closed_at']) != frappe.utils.get_datetime(row['creation'])]


def reply_seconds(rows):
    return [seconds(row.since, row.first_reply) for row in rows if row.first_reply]


def first_responses(permitted, values):
    """[{name, assigned_to, since, first_reply}] of the assigned tickets whose current assignment began in the range.

    `since` is the last Version that changed the assignee, else the creation. `first_reply` is the time of the first
    outgoing message at or after `since` in the ticket's chat that the assignee sent, or None. The chat is the ticket's
    record, else the contact of its first linked message. Assigning a ticket updates `modified`, which bounds the scan."""
    from relay_core.timeline import index_hint, timeline_sql
    time = timeline_sql('m')
    # The chat first: from the actions, MariaDB reads every sent message again for each ticket.
    join = 'JOIN' if frappe.db.db_type == 'postgres' else 'STRAIGHT_JOIN'

    def reply(index, chat):
        return f"""(SELECT {time} FROM `tabRelay Message` m{index_hint(index)}
            {join} `tabRelay Message Action` a ON a.request_key=m.source_key
            WHERE {chat} AND {time}>=s.since AND m.direction='Outgoing' AND a.owner=s.assigned_to
            ORDER BY {time}, m.name LIMIT 1)"""
    contact = """(SELECT lm.relay_contact FROM `tabRelay Ticket Message` tm JOIN `tabRelay Message` lm ON lm.name=tm.message
        WHERE tm.parent=s.name AND tm.parenttype='Relay Ticket' AND tm.idx=1)"""
    return frappe.db.sql(f"""SELECT s.name, s.assigned_to, s.since, CASE WHEN s.business_name<>'' THEN
            {reply('relay_business_time', 'm.business_doctype=s.business_doctype AND m.business_name=s.business_name')}
        ELSE {reply('relay_contact_time', 'm.relay_contact=' + contact)} END AS first_reply
        FROM (SELECT t.name, t.assigned_to, t.business_doctype, COALESCE(t.business_name, '') AS business_name,
                GREATEST(t.creation, COALESCE(MAX(v.creation), t.creation)) AS since
            FROM `tabRelay Ticket` t
            LEFT JOIN `tabVersion` v ON v.ref_doctype='Relay Ticket' AND v.docname=t.name AND v.data LIKE '%%"assigned_to"%%'
            WHERE t.name IN ({permitted}) AND COALESCE(t.assigned_to, '')<>'' AND t.modified>=%(start)s
            GROUP BY t.name, t.assigned_to, t.business_doctype, t.business_name, t.creation
            HAVING since>=%(start)s AND since<%(end)s) s""", values, as_dict=True)


def open_work(overdue_before, field='assigned_to'):
    """{field value: {open, overdue, oldest_open}} of the open tickets by assignee or ticket type.
    Overdue tickets were created before `overdue_before`; '' is no value."""
    from relay_core.business_access import _is_real_db
    from relay_core.tickets import _status_names, staff_filters
    statuses = {'ticket_status': ['in', _status_names('Open') or ['']]}
    if _is_real_db() and not type(getattr(frappe, 'get_list', None)).__module__.startswith('unittest.mock'):
        from pypika.functions import Count, Min, Sum
        from pypika.terms import Case
        ticket = frappe.qb.DocType('Relay Ticket')
        col = ticket[field]
        counts = (frappe.qb.get_query('Relay Ticket', filters=staff_filters(statuses),
                                      fields=[col, Count(ticket.name).as_('tickets'),
                                              Sum(Case().when(ticket.creation < overdue_before, 1).else_(0)).as_('overdue'),
                                              Min(ticket.creation).as_('oldest')],
                                      ignore_permissions=False, order_by='')
                  .groupby(col).run(as_dict=True))
        if not counts:
            return {}
        late = {row[field] or '': int(row.overdue or 0) for row in counts}
    else:
        counts = frappe.get_list('Relay Ticket', filters=staff_filters(statuses), group_by=field, order_by='',
                                 fields=[field, {'COUNT': 'name', 'as': 'tickets'}, {'MIN': 'creation', 'as': 'oldest'}],
                                 limit_page_length=0)
        if not counts:
            return {}
        overdue = frappe.get_list('Relay Ticket', filters=staff_filters(dict(statuses, creation=['<', overdue_before])), group_by=field,
                                  fields=[field, {'COUNT': 'name', 'as': 'tickets'}], order_by='', limit_page_length=0)
        late = {row[field] or '': row.tickets for row in overdue}
    oldest = frappe.get_list('Relay Ticket', filters=staff_filters(dict(statuses, creation=['in', [row.oldest for row in counts]])),
                             fields=['name', 'subject', 'creation', field], order_by='creation asc, name asc',
                             limit_page_length=0)
    work = {row[field] or '': {'open': int(row.tickets), 'overdue': late.get(row[field] or '', 0), 'oldest_open': None,
                               'since': row.oldest} for row in counts}
    for ticket in oldest:
        group = work.get(ticket[field] or '')
        if group and not group['oldest_open'] and frappe.utils.get_datetime(ticket.creation) == frappe.utils.get_datetime(group['since']):
            group['oldest_open'] = {'name': ticket.name, 'subject': ticket.subject, 'creation': ticket.creation}
    return {key: {name: value for name, value in row.items() if name != 'since'} for key, row in work.items()}


def people(work, resolved, responses):
    """One row per person with open work, resolved tickets or a first-response sample; most open first, Unassigned last."""
    users = set(work) | {row['assigned_to'] or '' for row in resolved} | {row.assigned_to for row in responses}
    rows = []
    for user in users:
        mine = [row for row in resolved if (row['assigned_to'] or '') == user]
        replies = [row for row in responses if row.assigned_to == user]
        current = work.get(user, {})
        rows.append({'user': user, 'open': current.get('open', 0), 'overdue': current.get('overdue', 0),
                     'oldest_open': current.get('oldest_open'), 'resolved': len(mine),
                     'resolution_avg': average(resolution_seconds(mine)),
                     'first_response': {'answered': sum(1 for row in replies if row.first_reply),
                                        'waiting': sum(1 for row in replies if not row.first_reply),
                                        'avg': average(reply_seconds(replies))}})
    return sorted(rows, key=lambda row: (not row['user'], -row['open'], -row['resolved'], row['user']))


def business_types():
    """[(doctype, label, grouping field)] of the enabled business types the user may read."""
    from relay_core.business_access import allowed_types
    from relay_core.business_groups import configuration
    allowed = allowed_types()
    return [(row.business_doctype, row.label or row.business_doctype, next(iter(configuration(row.business_doctype)), ''))
            for row in frappe.get_all('Relay Contact Type', filters={'enabled': 1}, fields=['business_doctype', 'label'],
                                      order_by='business_doctype asc', limit_page_length=0)
            if row.business_doctype in allowed]


def field_label(doctype, field):
    return (frappe.get_meta(doctype).get_field(field).label or field) if field else ''


def ticket_groups(permitted, values, *, btypes=None):
    """Open and created tickets by business type and ticket type, and inside each type by its first grouping field.

    "Not linked" is business type ''. Tickets of types the user may not browse, which an assignee or watcher can still
    read, add up in one unlinked "Other business types" group. One statement for the types and one per type that has a
    grouping field."""
    from relay_core.business_groups import identifier
    from relay_core.tickets import _status_names
    values['open'] = tuple(_status_names('Open')) or ('',)
    counted = """SUM(t.ticket_status IN %(open)s) AS open, SUM(t.creation>=%(start)s AND t.creation<%(end)s) AS created
        FROM `tabRelay Ticket` t"""
    scope = f"""t.name IN ({permitted}) AND (t.ticket_status IN %(open)s OR (t.creation>=%(start)s AND t.creation<%(end)s))"""
    rows = frappe.db.sql(f"""SELECT COALESCE(t.business_doctype, '') AS dt, COALESCE(t.ticket_type, '') AS ticket_type, {counted}
        WHERE {scope} GROUP BY 1, 2""", values, as_dict=True)
    types = {doctype: (label, field) for doctype, label, field in (btypes if btypes is not None else business_types())}
    groups = {}
    for row in rows:
        linked = not row.dt or row.dt in types
        doctype = row.dt if linked else None
        label, field = types.get(row.dt, ('Not linked' if not row.dt else OTHER_TYPES, ''))
        group = groups.setdefault(doctype, {'business_doctype': doctype, 'label': label, 'field': field, 'linked': linked,
                                            'field_label': field_label(row.dt, field), 'open': 0, 'created': 0, 'types': [], 'rows': []})
        add_type(group, row)
    for doctype, group in groups.items():
        if not group['field']:
            continue
        found = frappe.db.sql(f"""SELECT COALESCE(b.{identifier(group['field'])}, '') AS value,
                COALESCE(t.ticket_type, '') AS ticket_type, {counted}
            JOIN {identifier('tab' + doctype)} b ON b.name=t.business_name
            WHERE {scope} AND t.business_doctype=%(dt)s GROUP BY 1, 2""", dict(values, dt=doctype), as_dict=True)
        group['rows'] = group_rows(found)
    return sorted(groups.values(), key=lambda group: (not group['business_doctype'], -group['open'], group['label']))


def add_type(target, row):
    """Add a (ticket type, open, created) count row to a type or group total and its ticket-type breakdown."""
    open_count, created = int(row.open or 0), int(row.created or 0)
    target['open'] += open_count
    target['created'] += created
    kind = next((kind for kind in target['types'] if kind['ticket_type'] == row.ticket_type), None)
    if kind is None:
        kind = {'ticket_type': row.ticket_type, 'open': 0, 'created': 0}
        target['types'].append(kind)
    kind['open'] += open_count
    kind['created'] += created
    target['types'].sort(key=lambda item: (-item['open'], -item['created'], item['ticket_type']))


def group_rows(found):
    rows = {}
    for row in found:
        add_type(rows.setdefault(row.value, {'value': row.value, 'label': row.value or 'Not set', 'open': 0, 'created': 0,
                                             'types': []}), row)
    return sorted(rows.values(), key=lambda row: (-row['open'], -row['created'], row['label']))[:MAX_GROUPS]


def messages(*, btypes=None):
    """Chats that need a reply, wait on the customer or are unread, in total, by business type and by group."""
    from relay_core.inbox_records import scope_filters
    from relay_core.relay_chats import CHAT, CONTACT
    chat = frappe.qb.DocType(CHAT)
    by_type = {row.business_doctype: row for row in chat_counts([chat.business_doctype != CONTACT], chat.business_doctype)}
    unlinked = chat_counts(scope_filters(business_type='none'))[0]
    totals = chat_counts([])[0]
    types = []
    for doctype, label, field in (btypes if btypes is not None else business_types()):
        counts = by_type.get(doctype) or {}
        rows = chat_group_rows(doctype, field) if field else []
        types.append(dict(count_values(counts), business_doctype=doctype, label=label, field=field, rows=rows))
    types.append(dict(count_values(unlinked), business_doctype='', label='Not linked', field='', rows=[]))
    return {'totals': count_values(totals), 'types': types, 'oldest_needs_reply': oldest_needing_reply()}


COUNTS = ('needs_reply', 'waiting', 'unread_chats', 'unread_messages')


def count_values(row):
    return {key: int((row or {}).get(key) or 0) for key in COUNTS}


def chat_counts(filters, *group, join=None):
    """The four chat counts under the Relay Chat permission query, grouped by `group` terms."""
    from pypika.functions import Sum
    from pypika.terms import Case
    from relay_core.chat_conditions import needs_reply, waiting
    from relay_core.relay_chats import CHAT
    chat = frappe.qb.DocType(CHAT)
    counted = [Sum(Case().when(needs_reply(), 1).else_(0)).as_('needs_reply'), Sum(Case().when(waiting(), 1).else_(0)).as_('waiting'),
               Sum(chat.is_unread).as_('unread_chats'), Sum(chat.unread_count).as_('unread_messages')]
    query = frappe.qb.get_query(CHAT, fields=[*group, *counted], filters=filters, ignore_permissions=False, order_by='')
    if join is not None:
        query = query.join(join[0]).on(join[1])
    for term in group:
        query = query.groupby(term)
    return query.run(as_dict=True)


def chat_group_rows(doctype, field):
    """Chat counts of one business type by its first grouping field, most needing a reply first."""
    from pypika.functions import Coalesce
    from relay_core.relay_chats import CHAT
    chat, record = frappe.qb.DocType(CHAT), frappe.qb.DocType(doctype)
    value = Coalesce(record[field], '')
    found = chat_counts([chat.business_doctype == doctype], value.as_('group_value'), join=(record, record.name == chat.business_name))
    rows = [dict(count_values(row), value=row.group_value, label=row.group_value or 'Not set') for row in found]
    return sorted(rows, key=lambda row: (-row['needs_reply'], -row['unread_chats'], row['label']))[:MAX_GROUPS]


def oldest_needing_reply():
    """The chats that have waited longest for a reply, oldest last message first."""
    from relay_core.chat_conditions import needs_reply
    from relay_core.relay_chats import CHAT, CONTACT
    rows = frappe.get_list(CHAT, filters=[needs_reply()], fields=['business_doctype', 'business_name', 'title', 'last_message_at'],
                           order_by='last_message_at asc', limit_page_length=OLDEST_CHATS)
    return [{'kind': 'contact', 'contact': row.business_name, 'title': row.title or row.business_name,
             'last_message_at': row.last_message_at} if row.business_doctype == CONTACT else
            {'kind': 'business', 'doctype': row.business_doctype, 'record': row.business_name,
             'title': row.title or row.business_name, 'last_message_at': row.last_message_at} for row in rows]
