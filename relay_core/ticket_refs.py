"""Ticket numbers in internal notes: the tickets a text names, and the search behind "#" in a note."""
import re

import frappe
from relay_core.permissions import require_access

NUMBER = re.compile(r'(?<![\w/=-])TKT-[0-9]{5,12}(?![\w-])')
DIGITS = re.compile(r'^(?:TKT-)?([0-9]{2,12})$', re.I)
FIELDS = ['name', 'subject', 'ticket_status']
MAX_NAMES = 50
MAX_FOUND = 8


def numbers(*texts):
    """The distinct ticket numbers in the texts, in order."""
    return list(dict.fromkeys(name for text in texts for name in NUMBER.findall(text or '')))


@frappe.whitelist(methods=['GET'])
def resolve(names):
    """{items: [{name, subject, ticket_status}]} of the named tickets the user may open. A missing ticket and one the user
    may not open are left out alike."""
    require_access()
    names = frappe.parse_json(names) if isinstance(names, str) else names
    if (not isinstance(names, list) or len(names) > MAX_NAMES
            or any(not isinstance(name, str) or not NUMBER.fullmatch(name) for name in names)):
        frappe.throw(f'Name at most {MAX_NAMES} tickets')
    return {'items': readable(names)}


def readable(names):
    return frappe.get_list('Relay Ticket', filters={'name': ['in', names]}, fields=FIELDS, limit_page_length=0) if names else []


@frappe.whitelist(methods=['GET'])
def search(query='', ticket='', contact=''):
    """Up to MAX_FOUND readable tickets by number or title, those of the same customer first, each with `same_customer`.
    The customer is the one of `ticket` or of the chat `contact`; `ticket` itself is left out."""
    from relay_core.tickets import staff_filters
    require_access()
    if not isinstance(query, str) or len(query) > 80:
        frappe.throw('Invalid ticket search')
    found = []
    for scope in (*customer_scopes(ticket, contact), {}):
        known = [row.name for row in found] + ([ticket] if ticket else [])
        filters = staff_filters(scope, *([['name', 'not in', known]] if known else []), *word_filters(query, ('subject',)))
        rows = frappe.get_list('Relay Ticket', filters=filters, fields=FIELDS, order_by='creation desc',
                               limit_page_length=MAX_FOUND - len(found))
        found += [frappe._dict(row, same_customer=bool(scope)) for row in rows]
        if len(found) >= MAX_FOUND:
            break
    return {'items': found}


def word_filters(query, fields):
    """A filter group per word: the word is in one of `fields`, or it is a ticket number or a part of one."""
    groups = []
    for word in query.split()[:8]:
        pattern = '%' + word.replace('%', '\\%').replace('_', '\\_') + '%'
        options = [[field, 'like', pattern] for field in fields]
        if number := DIGITS.match(word):
            options.append(['name', 'like', '%' + number[1] + '%'])
        group = []
        for option in options:
            group += [option, 'or']
        groups.append(group[:-1] if len(options) > 1 else options[0])
    return groups


def customer_scopes(ticket, contact):
    """The filters that find the tickets of the customer: by business record, and by the chat's contact."""
    from relay_core.api import validate_reference
    from relay_core.business_access import primary
    from relay_core.tickets import contact_tickets
    record = None
    if ticket:
        validate_reference(ticket, 'TKT')
        doc = frappe.get_doc('Relay Ticket', ticket)
        doc.check_permission('read')
        record = (doc.get('business_doctype'), doc.get('business_name'))
        contact = frappe.db.get_value('Relay Message', doc.messages[0].message, 'relay_contact') if doc.messages else ''
    same_chat = contact_tickets(contact) if contact else []  # Checks that the user reads the contact.
    if contact and not (record and all(record)):
        record = primary(contact)
    return ([{'business_doctype': record[0], 'business_name': record[1]}] if record and all(record) else []) + (
        [{'name': ['in', same_chat]}] if same_chat else [])
