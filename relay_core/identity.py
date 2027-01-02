"""Canonical provider identities shared by enrollment and projection."""
import re


def authenticated_sender(message, channel):
    """Resolve a private sender from persisted transport evidence, never message text."""
    import hashlib
    import frappe
    from relay_core.automation.provenance import context_of, telegram_route
    from relay_core.email_preferences import automatic_allowed

    provider = channel.channel
    evidence = context_of(message)
    endpoint = normalize(provider, message.sender_endpoint)
    if evidence.get('provider') != provider:
        raise ValueError('Authenticated sender evidence is required')
    if provider == 'Telegram':
        telegram_route(message, '')
        if (evidence.get('chat_type') != 'private' or evidence.get('sender_chat_id')
                or str(evidence.get('participant_id')) != endpoint):
            raise ValueError('Personal records require a private sender')
    elif provider == 'WhatsApp':
        if (not endpoint.isdigit() or evidence.get('group_id')
                or normalize(provider, evidence.get('participant_id')) != endpoint):
            raise ValueError('Personal records require a private sender')
    elif not automatic_allowed(evidence):
        raise ValueError('Authenticated email sender is required')
    key = hashlib.sha256((message.channel + ':' + endpoint).encode()).hexdigest()
    # Canonical enrollment keys are indexed and unique. Legacy aliases need explicit
    # enrollment repair; reading never scans records to discover matching numbers.
    binding = frappe.db.get_value('Relay Contact Endpoint', {'endpoint_key': key},
        ['name', 'channel', 'endpoint', 'relay_contact', 'verified'], as_dict=True)
    if (not binding or not binding.verified or binding.channel != message.channel
            or binding.endpoint != endpoint or binding.relay_contact != message.relay_contact):
        raise ValueError('Endpoint verification is missing or revoked')
    return {'provider': provider, 'endpoint': endpoint, 'binding': binding.name}


def normalize(provider, value):
    if not isinstance(value, str) or not value or len(value) > 200 or any(ord(c) < 32 for c in value):
        raise ValueError('Invalid endpoint')
    if provider == 'Email':
        value = value.strip().lower()
        if not re.fullmatch(r'[^\s<>@,;]+@[^\s<>@,;]+\.[^\s<>@,;]+', value):
            raise ValueError('Provide a plain email address')
    elif provider == 'Telegram':
        if not re.fullmatch(r'-?[0-9]+', value.strip()) or not 0 < abs(int(value)) < 2**52:
            raise ValueError('Provide a numeric Telegram chat identity')
        value = str(int(value))
    elif provider == 'WhatsApp':
        # Group identities are opaque provider values.
        number = re.sub(r'[ +()\-]', '', value)
        if number.isdigit():
            value = number
    elif provider == 'Messenger':
        from relay_core.channels.messenger import normalize_psid
        value = normalize_psid(value)
    elif provider == 'Instagram':
        from relay_core.channels.instagram import normalize_igsid
        value = normalize_igsid(value)
    else:
        raise ValueError('Unsupported identity channel')
    return value


def phone_number(value, region=None):
    """E.164 digits without '+', or None. A number without + follows the length rules of the
    region (default: the System Settings country); a long number that is not valid there is
    read as international, as Contacts often store numbers without the +."""
    import phonenumbers
    text = re.sub(r'[\s().-]', '', str(value or ''))
    if text.startswith('00'):
        text = '+' + text[2:]
    if not re.fullmatch(r'\+?[0-9]{4,17}', text):
        return None
    if text.startswith('+'):
        return parsed(text, None, phonenumbers.is_possible_number)
    region = default_region() if region is None else region
    found = parsed(text, region, phonenumbers.is_valid_number) if region else None
    if not found and len(text) >= 11 and text[0] != '0':
        found = parsed('+' + text, None, phonenumbers.is_possible_number)
    return found


def parsed(text, region, accept):
    import phonenumbers
    try:
        number = phonenumbers.parse(text, region)
    except phonenumbers.NumberParseException:
        return None
    return phonenumbers.format_number(number, phonenumbers.PhoneNumberFormat.E164).lstrip('+') if accept(number) else None


def default_region():
    """Two-letter code of the System Settings country, or ''."""
    import frappe
    from frappe.geo.country_info import get_country_info
    country = frappe.db.get_single_value('System Settings', 'country')
    code = (get_country_info(country) or {}).get('code') if country else None
    return code.upper() if isinstance(code, str) and len(code) == 2 else ''


def contact_identities(person):
    """Provider identities typed on a Frappe Contact: WhatsApp numbers and email addresses."""
    numbers = [row.phone for row in person.get('phone_nos') or []] + [person.get('mobile_no'), person.get('phone')]
    emails = [row.email_id for row in person.get('email_ids') or []] + [person.get('email_id')]
    identities = {'WhatsApp': {phone_number(value) for value in numbers if value}, 'Email': set()}
    for value in filter(None, emails):
        try:
            identities['Email'].add(normalize('Email', value))
        except ValueError:
            continue
    identities['WhatsApp'].discard(None)
    return identities


def bindings(channel, provider, value):
    """Find canonical aliases without rewriting pre-normalization stored keys."""
    import frappe
    # canonical_endpoint holds normalize() of each stored value, so legacy aliases are an index read.
    yield from frappe.get_all('Relay Contact Endpoint', order_by='name asc',
        filters={'channel': channel, 'canonical_endpoint': normalize(provider, value)},
        fields=['name', 'endpoint', 'relay_contact', 'verified'])


def canonical_endpoint(provider, value):
    """normalize(), or None for a stored value that it rejects."""
    try:
        return normalize(provider, value)
    except ValueError:
        return None


def contacts_by_phone(number=None, *, region=None):
    """Normalized number -> its Frappe Contacts: ones with a Relay Contact first, then ones linked to a Customer, then oldest.
    With a number, only Contacts whose stored phones end in its last ten digits are read."""
    import frappe
    from relay_core.relay_core.doctype.relay_phone_index.relay_phone_index import contacts
    tail, names, narrow = (number or '')[-10:], None, ''
    if number:
        # The phone index finds the few Contacts with a phone ending in tail; the suffix match then picks their rows.
        names = contacts(tail)
        if not names:
            return {}
        digits = lambda column: f"REPLACE(REPLACE(REPLACE(REPLACE(REPLACE({column},' ',''),'-',''),'(',''),')',''),'.','') LIKE %(tail)s"
        narrow = 'WHERE c.name IN %(names)s AND (' + ' OR '.join(map(digits, ('p.phone', 'c.mobile_no', 'c.phone'))) + ')'
    rows = frappe.db.sql("""SELECT c.name, c.creation, p.phone, c.mobile_no, c.phone contact_phone, r.name relay,
            EXISTS(SELECT 1 FROM `tabDynamic Link` l WHERE l.parent = c.name AND l.parenttype = 'Contact'
                AND l.link_doctype = 'Customer') customer
        FROM `tabContact` c LEFT JOIN `tabContact Phone` p ON p.parent = c.name AND p.parenttype = 'Contact'
        LEFT JOIN `tabRelay Contact` r ON r.contact = c.name """ + narrow, {'tail': '%' + tail, 'names': names}, as_dict=True)
    rows.sort(key=lambda row: (not row.relay, not row.customer, row.creation, row.name))
    result = {}
    for row in rows:
        for value in (row.phone, row.mobile_no, row.contact_phone):
            found = phone_number(value, region) if value else None
            if found and row.name not in result.setdefault(found, []):
                result[found].append(row.name)
    return result


CONTACT_USER_HOOK = 'relay_contact_user'


def contact_user(contact: str, channel: str, endpoint: str) -> str | None:
    """The Frappe User that an installed app maps the Relay Contact to, on this channel ('WhatsApp', 'Telegram',
    'Email') and verified endpoint. Relay never decides it: each `relay_contact_user` hook path is called as
    fn(contact=, channel=, endpoint=) and returns a User name or None; the first enabled, non-administrator user wins.
    Without such a hook there is no user."""
    import frappe
    for path in frappe.get_hooks(CONTACT_USER_HOOK):
        user = frappe.get_attr(path)(contact=contact, channel=channel, endpoint=endpoint)
        if user and user not in ('Guest', 'Administrator') and frappe.db.get_value('User', user, 'enabled'):
            return user
    return None


def sender_user(message: str) -> dict:
    """{channel, linked_user: {name, full_name} or None} of a message's verified incoming sender, for an agent's brief.
    The caller has checked that its user may read the message."""
    import frappe
    source = frappe.get_doc('Relay Message', message)
    channel = frappe.get_doc('Relay Channel', source.channel)
    user = None
    if source.direction == 'Incoming':
        try:
            sender = authenticated_sender(source, channel)
            user = contact_user(source.relay_contact, sender['provider'], sender['endpoint'])
        except ValueError:
            user = None
    linked = {'name': user, 'full_name': frappe.db.get_value('User', user, 'full_name')} if user else None
    return {'channel': channel.channel, 'linked_user': linked}
