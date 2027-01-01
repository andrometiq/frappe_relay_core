"""Contact search, profile and business links."""
from relay_core.mcp_tools.inbox import CONTACT
from relay_core.mcp_tools.registry import CURSOR, NAME_FIELD, PAGE_LIMIT, PAGING, READ, WRITE, obj, tool
from relay_core.mcp_tools.send import CHANNEL, NUMBER

PERSON = NAME_FIELD | {'description': 'Frappe Contact name from contacts_search, not a RELAY-CON id.'}
LINKS = {'type': 'array', 'maxItems': 50, 'description': 'The business records of the person, as {doctype, name} from records_list.',
         'items': obj({'doctype': NAME_FIELD, 'name': NAME_FIELD}, ('doctype', 'name'))}


@tool('contacts_search', READ, obj({'query': {'type': 'string', 'maxLength': 80}, 'business_type': NAME_FIELD,
                                    'business_name': NAME_FIELD, 'after': CURSOR, 'limit': PAGE_LIMIT}), {
    'summary': 'Find Frappe Contacts by name, mobile or email; optionally only those linked to a business record. ' + PAGING,
    'use_when': 'you need a person by name, number or email: their chat, or their Frappe Contact name to start one.',
    'avoid_when': 'you look for an existing chat; use inbox_list with query.',
    'returns': '{items: [{name (Frappe Contact), full_name, mobile_no, email, relay_contact: the RELAY-CON id of the chat or '
               'null without a chat}], next: cursor for after or null, total: contacts that match on all pages}.',
    'errors': '"Business type is not accessible"; "Choose a business type first" when only business_name is given.'})
def contacts_search(query='', business_type=None, business_name=None, after=None, limit=30):
    from relay_core.api import contact_directory
    page = contact_directory(query, after=after, business_type=business_type, business_name=business_name, limit=limit,
                             with_total=1)
    return {**page, 'items': with_chats(page['items'])}


def with_chats(rows):
    """Contact rows with the email and the chat the user may open."""
    if not rows:
        return []
    import frappe

    from relay_core.contacts import contact_emails
    names = [row['name'] for row in rows]
    emails = contact_emails(names) | {row.name: row.email_id for row in frappe.get_all(
        'Contact', filters={'name': ['in', names], 'email_id': ['is', 'set']}, fields=['name', 'email_id'], limit_page_length=0)}
    chats = {row.contact: row.name for row in frappe.get_list('Relay Contact', filters={'contact': ['in', names]},
                                                            fields=['name', 'contact'], limit_page_length=0)}
    return [{**row, 'email': emails.get(row['name'], ''), 'relay_contact': chats.get(row['name'])} for row in rows]


@tool('contacts_read', READ, obj({'contact': CONTACT}, ('contact',)), {
    'summary': 'Read the profile of one chat contact: name, phone, email, primary business record, link count and the channels it uses.',
    'use_when': 'you need who a chat belongs to, or on which channels you can reach the person.',
    'avoid_when': 'you only have a Frappe Contact name; use contacts_search.',
    'returns': '{name, display_name, contact (Frappe Contact), primary, link_count, phone, email, endpoints: '
               '[{channel (RELAY-CH id), type, address, verified}]}. Only verified endpoints can be messaged.',
    'errors': '"Not found" or "Not permitted" for a contact outside the user\'s scope.'})
def contacts_read(contact):
    from relay_core.api import contact_profile
    return {**contact_profile(contact), 'endpoints': endpoints_of(contact)}


def endpoints_of(contact):
    """The addresses of a readable chat on the channels the user may read."""
    import frappe
    rows = frappe.get_all('Relay Contact Endpoint', filters={'relay_contact': contact}, fields=['channel', 'endpoint', 'verified'],
                          limit_page_length=100)
    types = {row.name: row.channel for row in frappe.get_list(
        'Relay Channel', filters={'name': ['in', [row.channel for row in rows]]}, fields=['name', 'channel'],
        limit_page_length=0)} if rows else {}
    return [{'channel': row.channel, 'type': types[row.channel], 'address': row.endpoint, 'verified': bool(row.verified)}
            for row in rows if row.channel in types]


@tool('contacts_create', WRITE, obj({'name': {'type': 'string', 'minLength': 1, 'maxLength': 140,
                                              'description': 'The full name of the person.'}, 'phone': NUMBER,
                                     'channel': CHANNEL, 'links': LINKS}, ('name', 'phone', 'channel')), {
    'summary': 'Create a contact with a WhatsApp number on one channel. Communication managers only. Sends nothing.',
    'use_when': 'the user wants to add a new person before sending a template.',
    'avoid_when': 'the number may already exist; check contacts_search first.',
    'returns': '{contact (Frappe Contact), relay_contact (RELAY-CON-...), endpoint}.',
    'errors': '"Already exists: This number already belongs to a contact"; "Enter a valid phone number"; "Not permitted" for non-managers.'})
def contacts_create(name, phone, channel, links=None):
    from relay_core.contacts import create
    return create(name, phone, channel, links=links)


@tool('contacts_set_links', WRITE, obj({'contact': PERSON, 'links': LINKS}, ('contact', 'links')), {
    'summary': 'Replace the business records a Frappe Contact is linked to. Links the user cannot read stay as they are.',
    'use_when': 'the user says a person belongs to a customer or another record.',
    'avoid_when': 'you only want to mark which link is primary; use contacts_set_primary.',
    'returns': 'the contact summary with its links.',
    'errors': '"Choose a configured business type"; "Not permitted" without write access to the Contact.'})
def contacts_set_links(contact, links):
    from relay_core.contacts import set_links
    return set_links(contact, links)


@tool('contacts_set_primary', WRITE, obj({'contact': PERSON, 'doctype': NAME_FIELD, 'name': NAME_FIELD}, ('contact',)), {
    'summary': 'Mark one linked business record of a Frappe Contact as primary; no record clears the mark.',
    'use_when': 'a person is linked to several records and their chat should route to one.',
    'avoid_when': 'the record is not linked yet; use contacts_set_links first.',
    'returns': 'the contact summary.',
    'errors': '"This contact has no Relay conversation"; "Not permitted".'})
def contacts_set_primary(contact, doctype=None, name=None):
    from relay_core.contacts import set_primary
    return set_primary(contact, doctype, name)
