"""Everything an agent needs before it replies in one chat, read as the signed-in user.

It applies the same event and knowledge rules as the Relay AI, but gives only what the user can already read: a
section the user may not read is null. It works while AI features are off."""
import frappe

from relay_core.ai.event_memory import EVENT, MAX_EVENTS, available_events
from relay_core.ai.persona import DOCTYPE as PERSONA
from relay_core.ai.playbooks import DOCTYPE as PLAYBOOK

RECORD_FIELDS = 12
NO_SUMMARY_TYPES = frozenset({'Table', 'Table MultiSelect', 'Password', 'Code', 'HTML', 'Attach', 'Attach Image',
                              'Signature', 'Geolocation', 'JSON'})


def read(contact: str, limit: int = 20) -> dict:
    """The contact, its business record, persona, active events, knowledge, the contact's summary and mood, recent
    messages, the last message of the customer, the reply window and the staff's Reply with AI instructions."""
    from relay_core import api
    from relay_core.ai_reply import staff_instructions
    from relay_core.mcp_tools.scope import in_scope, scoped_profile
    profile = scoped_profile(api.contact_profile(contact))
    page = api.messages(contact, limit=limit)
    newest = page['items'][-1] if page['items'] else None
    company = frappe.db.get_value('Relay Channel', newest['channel'], 'company') if newest else None
    business = in_scope(business_of(newest, profile))  # A message before or after this turn can name another one.
    summary, mood = summary_of(contact, newest)
    incoming = last_incoming(contact, page)
    return {'contact': profile, 'company': company, 'business_record': record_summary(*business) if business else None,
            'persona': readable(PERSONA, lambda: persona_of(company, business)),
            'events': readable(EVENT, lambda: events_of(business, company)),
            'knowledge': readable(PLAYBOOK, lambda: knowledge_of(business, company)),
            'summary': summary, 'mood': mood, 'messages': page, 'last_incoming': incoming,
            'reply_window': reply_window(incoming),
            'staff_instructions': staff_instructions(contact)}


def summary_of(contact, newest) -> tuple[dict | None, dict | None]:
    """The summary and mood of the chat of the newest message, or None for both when they fail to load: the reply
    then works as before."""
    from relay_core.ai.contact_summary import context
    from relay_core.relay_chats import key_of
    try:
        return context(contact, key_of(newest or {'relay_contact': contact}))
    except Exception:
        frappe.logger('relay_core').exception(f'Contact summary of {contact} could not be read')
        return None, None


def readable(doctype, load):
    """`load()` when the user may read `doctype`, else None: the context never widens access."""
    return load() if frappe.has_permission(doctype, 'read') else None


def business_of(newest, profile) -> tuple[str, str] | None:
    """The record of the newest message, else the contact's primary record."""
    if newest and newest.get('business_doctype') and newest.get('business_name'):
        return newest['business_doctype'], newest['business_name']
    primary = profile.get('primary')
    return (primary['doctype'], primary['name']) if primary else None


def record_summary(doctype: str, name: str) -> dict | None:
    """The record title and its configured Relay Contact Type `profile_fields` (falling back to list-view fields
    only when `profile_fields` is empty) that the user may read, or None when the user cannot read the record."""
    from relay_core.business_access import readable_links
    from relay_core.business_groups import title_field
    from relay_core.business_types import profile
    if not readable_links([(doctype, name)]) or not frappe.has_permission(doctype, 'read', doc=name):
        return None
    doc = frappe.get_doc(doctype, name)
    doc.apply_fieldlevel_read_permissions()
    configured = profile(doc)
    if configured:
        summary_fields = [row for row in configured if row.get('value') not in (None, '')][:RECORD_FIELDS]
    else:
        fields = [field for field in frappe.get_meta(doctype).fields
                  if field.in_list_view and field.fieldtype not in NO_SUMMARY_TYPES and doc.get(field.fieldname) not in (None, '')]
        summary_fields = [{'label': field.label or field.fieldname, 'value': doc.get(field.fieldname)}
                          for field in fields[:RECORD_FIELDS]]
    return {'doctype': doctype, 'name': name, 'title': str(doc.get(title_field(doctype)) or name),
            'fields': summary_fields}


def persona_of(company, business=None) -> dict | None:
    """The persona for the company and the business type of the record."""
    from relay_core.ai.persona import find
    row = find(company, frappe.get_list, business[0] if business else None)
    return {'persona_name': row.persona_name, 'instructions': row.instructions or ''} if row else None


def events_of(business, company) -> list:
    """The events the Relay AI may use for this business type and company today, with their own text."""
    if not business:
        return []
    rows = available_events(business[0], company, fields=('description',), reader=frappe.get_list)[:MAX_EVENTS]
    return [{key: row.get(key) for key in ('name', 'title', 'description', 'event_starts_on', 'event_ends_on',
                                           'available_to')} for row in rows]


def knowledge_of(business, company) -> list:
    """The standing rules the Relay AI follows for this business type and company."""
    from relay_core.ai.playbooks import global_rows
    return [{'title': row.title, 'instructions': row.instructions}
            for row in global_rows(business or (None, None), company, frappe.get_list)]


def last_incoming(contact, page) -> dict | None:
    """The customer's newest message, also when more replies than one page followed it."""
    from relay_core.timeline import page_query
    fields = ['name', 'channel', 'sender_endpoint']
    row = next((row for row in reversed(page['items']) if row.get('direction') == 'Incoming'), None)
    if not row and page.get('has_more'):
        row = next(iter(page_query(fields, {'relay_contact': contact, 'direction': 'Incoming'}, 1).run(as_dict=True)), None)
    return {field: row.get(field) for field in fields} if row else None


def reply_window(incoming) -> dict:
    """The reply window of the customer's newest message; closed when the customer never wrote."""
    from relay_core.messaging import reply_window as window
    return window(incoming['name']) if incoming else {'open': False}
