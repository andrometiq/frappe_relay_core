"""Staff create contacts and link them to business records. Contact.links stays the source of
links; Relay Contact keeps only which link is primary."""
import hashlib
from contextlib import ExitStack

import frappe
from relay_core.business_access import document_name
from relay_core.permissions import can_manage, readable_contact, require_access
from relay_core.business_access import business_document, allowed_types, record_covered, require_person
from relay_core import locks


def business_links(links):
    """Validate requested links: configured types and records the user can read."""
    from relay_core.business_access import _is_real_db, covered_names, enabled_business_types
    links = frappe.parse_json(links) if isinstance(links, str) else links
    if not isinstance(links, list) or len(links) > 50:
        frappe.throw('Choose at most 50 business records')
    parsed = []
    for row in links:
        doctype, name = (row.get('doctype'), row.get('name')) if isinstance(row, dict) else (None, None)
        if not isinstance(doctype, str) or not isinstance(name, str) or not name or len(name) > 140:
            frappe.throw('Choose a business type and record')
        parsed.append((doctype, name))
    unique = list(dict.fromkeys(parsed))
    if not unique:
        return []
    if _is_real_db():
        enabled = enabled_business_types()
        allowed = allowed_types()
        by_dt = {}
        for doctype, name in unique:
            if doctype not in enabled:
                frappe.throw('Choose a configured business type', frappe.PermissionError)
            if doctype not in allowed:
                frappe.throw('Business type is not accessible', frappe.PermissionError)
            document_name(name)
            by_dt.setdefault(doctype, []).append(name)
        for doctype, names in by_dt.items():
            covered = covered_names(doctype, names)
            missing = [n for n in names if n not in covered]
            if missing:
                for n in missing:
                    if not frappe.db.exists(doctype, n):
                        frappe.throw(f'{doctype} {n} not found', frappe.DoesNotExistError)
                frappe.throw('Business record is not accessible', frappe.PermissionError)
        return unique
    result = []
    for doctype, name in unique:
        if not frappe.db.exists('Relay Contact Type', {'business_doctype': doctype, 'enabled': 1}):
            frappe.throw('Choose a configured business type', frappe.PermissionError)
        business_document(doctype, name)
        result.append((doctype, name))
    return result


HIDDEN_CHARACTERS = {*range(0x200B, 0x2010), *range(0x202A, 0x202F), *range(0x2066, 0x206A)}


def display_name(value):
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > 140:
        frappe.throw('Enter a name of at most 140 characters')
    if any(c in '<>' for c in value):
        frappe.throw('Name cannot contain < or >')
    if any(ord(c) < 32 or ord(c) == 127 for c in value):
        frappe.throw('Name cannot contain tabs or line breaks')
    if any(ord(c) in HIDDEN_CHARACTERS for c in value):
        frappe.throw('Name cannot contain hidden or direction-control characters')
    return value.strip()


def sheet_name(value: str) -> str:
    """The name a sheet gives a new person, without the characters display_name refuses."""
    return ''.join(c for c in value if c not in '<>' and ord(c) >= 32 and ord(c) != 127 and ord(c) not in HIDDEN_CHARACTERS).strip()


def whatsapp_channel(channel):
    from relay_core.api import validate_reference
    validate_reference(channel, 'CH')
    doc = frappe.get_doc('Relay Channel', channel)
    doc.check_permission('read')
    if doc.channel != 'WhatsApp' or not doc.enabled:
        frappe.throw('Choose an enabled WhatsApp channel')
    return doc


@frappe.whitelist(methods=['POST'])
def create(name, phone, channel, links=None):
    """New Frappe Contact, Relay Contact and verified WhatsApp endpoint for one number.
    A number that one Contact already has gives {existing, display_name} instead, so the user opens that Contact."""
    require_access(manage=True)
    name, channel = display_name(name), whatsapp_channel(channel)
    from relay_core.identity import bindings, phone_number
    number = phone_number(phone)
    if not number:
        frappe.throw('Enter a valid phone number')
    links = business_links(links or [])
    key = hashlib.sha256((channel.name + ':' + number).encode()).hexdigest()
    with locks.lock('relay-enroll:' + key, timeout=30):
        def insert():
            if any(bindings(channel.name, 'WhatsApp', number)):
                frappe.throw('This number already belongs to a contact', frappe.DuplicateEntryError)
            return new_person(name, number, links)
        person, owner = inserted_or_existing(insert, '+' + number)
        if owner:
            return existing(owner)
        relay = ensure_relay(person)
        from relay_core.contact_lifecycle import enroll
        endpoint = enroll(relay, channel.name, 'WhatsApp', number, locked=True)
    return {'contact': person.name, 'relay_contact': relay, 'endpoint': endpoint.name}


def existing(contact):
    return {'existing': contact, 'display_name': frappe.db.get_value('Contact', contact, 'full_name') or contact}


MULTIPLE = object()


def identity_value(channel_value):
    """The normalised email address or phone number (E.164 digits), or None."""
    from relay_core.identity import canonical_endpoint, phone_number
    return canonical_endpoint('Email', channel_value) if '@' in channel_value else phone_number(channel_value)


def existing_owner(channel_value):
    """The one Frappe Contact that already has this phone number or email address, None for no Contact,
    or MULTIPLE when several Contacts have it."""
    from relay_core.identity import contacts_by_phone
    value = identity_value(channel_value)
    if not value:
        owners = set()
    elif '@' in value:
        owners = set(frappe.get_all('Contact Email', filters={'email_id': value, 'parenttype': 'Contact'}, pluck='parent')
                     + frappe.get_all('Contact', filters={'email_id': value}, pluck='name'))
    else:
        owners = set(contacts_by_phone(value).get(value, []))
    if len(owners) > 1:
        return MULTIPLE
    return next(iter(owners), None)


def inserted_or_existing(insert, *channel_values):
    """(new Contact, None), or (None, Contact name) for the one Contact that already has a phone number or email
    address in channel_values, or that a Contact rule names when it refuses the insert (the error carries
    existing_contact). Values with no or several Contacts get a new Contact.

    One lock per identity serializes every Relay path that creates a Contact for that value."""
    channel_values = [value for value in channel_values if value]
    with ExitStack() as held:
        for value in sorted({identity_value(value) for value in channel_values} - {None}):
            held.enter_context(locks.lock('relay-identity:' + hashlib.sha256(value.encode()).hexdigest(), timeout=30))
        owners = {existing_owner(value) for value in channel_values} - {None, MULTIPLE}
        if len(owners) == 1:
            return None, owners.pop()
        frappe.db.savepoint('relay_new_person')
        try:
            return insert(), None
        except Exception as exc:
            owner = getattr(exc, 'existing_contact', None)
            if not owner:
                raise
            frappe.db.rollback(save_point='relay_new_person')
            frappe.clear_last_message()
            return None, owner


def new_person(name, number, links=(), *, ignore_permissions=False, email=None):
    return frappe.get_doc({'doctype': 'Contact', 'first_name': name,
        'phone_nos': [{'phone': '+' + number, 'is_primary_mobile_no': 1}] if number else [],
        'email_ids': [{'email_id': email, 'is_primary': 1}] if email else [],
        'links': [{'link_doctype': doctype, 'link_name': record} for doctype, record in links]
    }).insert(ignore_permissions=ignore_permissions)


def ensure_relay(person):
    """One Relay conversation per Frappe Contact, including concurrent channel enrollment."""
    with locks.lock('relay-person:' + person.name, timeout=30):
        name = frappe.db.get_value('Relay Contact', {'contact': person.name}, 'name')
        if name:
            return name
        return frappe.get_doc({'doctype': 'Relay Contact', 'contact': person.name,
            'display_name': person.get('full_name') or person.get('first_name') or person.name
        }).insert(ignore_permissions=True).name


@frappe.whitelist(methods=['POST'])
def set_links(contact, links):
    """Replace the business links the user can read; other links stay as they are."""
    require_access()
    require_person(contact)
    person = frappe.get_doc('Contact', contact)
    manager = can_manage_links(person.name)
    if not manager:
        person.check_permission('write')
    from relay_core.business_access import enabled_business_types, readable_links
    wanted = business_links(links)
    configured = enabled_business_types()
    readable_set = set(readable_links([(row.link_doctype, row.link_name) for row in person.links if row.link_doctype in configured]))
    kept = [row for row in person.links if row.link_doctype not in configured or (row.link_doctype, row.link_name) not in readable_set]
    relay = frappe.db.get_value('Relay Contact', {'contact': person.name}, 'name')
    if relay:
        from relay_core.business_access import preserve_primary_history
        preserve_primary_history(relay)
    person.set('links', [{'link_doctype': row.link_doctype, 'link_name': row.link_name} for row in kept]
               + [{'link_doctype': doctype, 'link_name': name} for doctype, name in wanted])
    if manager:
        person.save(ignore_permissions=True)
    else:
        person.save()
    return summary(person.name)


@frappe.whitelist(methods=['POST'])
def add_link(contact, doctype, name):
    """Append through the existing link service, preserving inaccessible links."""
    from relay_core.business_access import enabled_business_types, readable_links
    document_name(contact)
    person = frappe.get_doc('Contact', contact)
    configured = enabled_business_types()
    readable_set = set(readable_links([(row.link_doctype, row.link_name) for row in person.links if row.link_doctype in configured]))
    wanted = [{'doctype': row.link_doctype, 'name': row.link_name} for row in person.links
              if row.link_doctype in configured and (row.link_doctype, row.link_name) in readable_set]
    if {'doctype': doctype, 'name': name} not in wanted:
        wanted.append({'doctype': doctype, 'name': name})
    return set_links(contact, wanted)


def readable(row):
    try:
        return row.link_doctype in allowed_types() and record_covered(row.link_doctype, row.link_name)
    except frappe.DoesNotExistError:
        return False


@frappe.whitelist(methods=['POST'])
def set_primary(contact, doctype=None, name=None):
    """Mark one linked record as primary; no record clears the mark."""
    require_access()
    require_person(contact)
    person = frappe.get_doc('Contact', contact)
    if not can_manage_links(person.name):
        person.check_permission('write')
    relay = frappe.db.get_value('Relay Contact', {'contact': person.name}, 'name')
    if not relay:
        frappe.throw('This contact has no Relay conversation')
    readable_contact(relay)  # The primary routes the conversation, so only its readers set it.
    target = (None, None)
    if doctype or name:
        from relay_core.business_access import candidates
        target = business_links([{'doctype': doctype, 'name': name}])[0]
        if target not in candidates(relay):
            frappe.throw('Link the record to this contact first')
    from relay_core.business_access import preserve_primary_history
    preserve_primary_history(relay, authorize=True)
    doc = frappe.get_doc('Relay Contact', relay)
    doc.primary_doctype, doc.primary_name = target
    doc.save(ignore_permissions=True)
    if target[0]:
        from relay_core.relay_chats import merge
        merge(relay, target)
    return summary(person.name)


def summary(contact):
    from relay_core.business_access import enabled_business_types, primary_record, readable_links
    relay = frappe.db.get_value('Relay Contact', {'contact': contact}, 'name')
    configured = enabled_business_types()
    person_links = [(row.link_doctype, row.link_name) for row in frappe.get_doc('Contact', contact).links if row.link_doctype in configured]
    links = [{'doctype': dt, 'name': nm} for dt, nm in readable_links(person_links)]
    return {'contact': contact, 'relay_contact': relay, 'links': links,
            'primary': primary_record(relay) if relay else None}


def can_manage_links(contact):
    """Relay managers edit the business links of a Relay conversation's Contact without general Contact write access.
    Links to records they cannot read stay as they are."""
    return can_manage() and bool(frappe.db.get_value('Relay Contact', {'contact': contact}, 'name'))


def contact_emails(people):
    """A verified email address of each Frappe Contact's chat, for Contacts that have no email_id."""
    if not people:
        return {}
    return dict(frappe.db.sql("""SELECT r.contact, MIN(e.endpoint) FROM `tabRelay Contact` r
        JOIN `tabRelay Contact Endpoint` e ON e.relay_contact=r.name AND e.verified=1
        JOIN `tabRelay Channel` c ON c.name=e.channel AND c.channel='Email'
        WHERE r.contact IN %(people)s GROUP BY r.contact""", {'people': people}))


def linked_contacts(names):
    """Business membership for a page, independent of the viewer's business permissions."""
    if not names:
        return set()
    rows = frappe.db.sql("""SELECT DISTINCT r.name FROM `tabRelay Contact` r
        JOIN `tabDynamic Link` l ON l.parent=r.contact AND l.parenttype='Contact' AND l.parentfield='links'
        JOIN `tabRelay Contact Type` t ON t.business_doctype=l.link_doctype AND t.enabled=1
        WHERE r.name IN %(names)s""", {'names': names})
    return {row[0] for row in rows}


def unlinked_people():
    """A query-builder filter for people with no configured business links."""
    from pypika.terms import ExistsCriterion
    person = frappe.qb.DocType('Contact')
    link = frappe.qb.DocType('Dynamic Link')
    types = frappe.qb.DocType('Relay Contact Type')
    linked = (frappe.qb.from_(link).join(types).on(types.business_doctype == link.link_doctype)
              .select(1).where((link.parent == person.name) & (link.parenttype == 'Contact') & (link.parentfield == 'links')))
    return ~ExistsCriterion(linked)


@frappe.whitelist(methods=['GET'])
def unlinked(query='', after=None, before=None):
    """Shared unlinked contact queue, newest activity first, with stable keyset pagination."""
    require_access()
    if not isinstance(query, str) or len(query) > 80:
        frappe.throw('Search must be at most 80 characters')
    values = {'query': '%' + query.strip() + '%'}
    cursor = ''
    if after:
        from relay_core.api import validate_reference
        validate_reference(after, 'CON')
        values.update(after=after, before=frappe.utils.get_datetime(before))
        cursor = 'AND (COALESCE(r.last_message_at,r.creation),r.name) < (%(before)s,%(after)s)'
    from relay_core.business_access import person_condition
    scope = person_condition('r.contact')
    rows = frappe.db.sql("""SELECT r.name, r.contact, r.display_name, r.last_message_at, r.creation,
            COALESCE(NULLIF(c.mobile_no,''),c.phone) phone
        FROM `tabRelay Contact` r LEFT JOIN `tabContact` c ON c.name=r.contact
        WHERE """ + scope + """ AND NOT EXISTS (SELECT 1 FROM `tabDynamic Link` l
            JOIN `tabRelay Contact Type` t ON t.business_doctype=l.link_doctype
            WHERE l.parent=r.contact AND l.parenttype='Contact' AND l.parentfield='links')
        AND (r.display_name LIKE %(query)s OR c.full_name LIKE %(query)s OR c.mobile_no LIKE %(query)s
            OR c.phone LIKE %(query)s OR EXISTS (SELECT 1 FROM `tabContact Phone` p
                WHERE p.parent=c.name AND p.parenttype='Contact' AND p.phone LIKE %(query)s)
            OR EXISTS (SELECT 1 FROM `tabRelay Contact Endpoint` e
                WHERE e.relay_contact=r.name AND e.endpoint LIKE %(query)s)) """ + cursor + """
        ORDER BY COALESCE(r.last_message_at,r.creation) DESC, r.name DESC LIMIT 31""", values, as_dict=True)
    from relay_core.inbox import directory_items
    items = directory_items(rows[:30])
    return {'items': items, 'next': {'after': rows[29].name,
        'before': str(rows[29].last_message_at or rows[29].creation)} if len(rows) > 30 else None}
