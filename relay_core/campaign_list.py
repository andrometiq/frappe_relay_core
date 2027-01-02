"""The campaign list, newest first. Everything it shows is stored with the campaign, so a page costs one query."""
import frappe

from relay_core.campaigns import readable_count, readable_query

FIELDS = ('name', 'title', 'status', 'creation', 'operation', 'channel', 'template_name', 'language', 'total_count', 'sent_count', 'replied_count',
          'attention_count', 'flow', 'flow_state', 'started_at', 'scheduled_at', 'listed_at')
STATES = {'Draft': 'draft', 'Scheduled': 'planned', 'Importing': 'checking', 'Paused': 'paused', 'Cancelling': 'cancelled', 'Cancelled': 'cancelled'}


def newest(after, query: str, filters: dict, limit: int, with_total=0) -> dict:
    table = frappe.qb.DocType('Relay Campaign')
    needle = '%' + query.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_') + '%'
    # A template is typed as it is read: "balance statement" finds balance_statement.
    found = [['title', 'like', needle], ['template_name', 'like', needle], ['template_name', 'like', needle.replace(' ', '\\_')]] if query else None
    page = {'total': readable_count(filters, found)} if with_total else {}
    search = readable_query(filters, found, list(FIELDS))
    if after:
        at, name = place(after)
        search = search.where((table.listed_at < at) | ((table.listed_at == at) & (table.name < name)))
    rows = search.orderby(table.listed_at, order=frappe.qb.desc).orderby(table.name, order=frappe.qb.desc).limit(limit + 1).run(as_dict=True)
    return {'items': [item(row) for row in rows[:limit]], 'time_zone': frappe.utils.get_system_timezone(),
            'next': f'{rows[limit - 1].listed_at}|{rows[limit - 1].name}' if len(rows) > limit else None, **page}


def place(after) -> tuple:
    at, _, name = str(after).partition('|')
    try:
        found = frappe.utils.get_datetime(at) if name else None
    except (TypeError, ValueError, frappe.ValidationError):
        found = None
    if not found:
        frappe.throw('Invalid page of the campaign list')
    return found, name


def item(row) -> dict:
    return {**row, 'sent_at': row.started_at, 'now': now(row)}


def now(row) -> dict:
    """What the list says about a campaign: what it waits for, or what it brought."""
    attention, replied = row.attention_count or 0, row.replied_count or 0
    if row.started_at and attention:
        return {'state': 'attention', 'count': attention}
    if row.status in STATES:
        return {'state': STATES[row.status], 'count': 0}
    if row.status == 'Running':
        return {'state': 'sending', 'count': 0}
    if row.flow:
        return {'state': 'waiting' if row.flow_state in ('Open', 'Paused') else 'done', 'count': 0}
    return {'state': 'replied', 'count': replied}
