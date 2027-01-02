"""A bulk campaign before it is sent: another name, message or list of customers on the same draft, and what was checked."""
import hashlib
import json

import frappe

from relay_core import bulk_sheet, campaign_flows, campaign_polls
from relay_core.automation.contracts import canonical
from relay_core.automation.service import internal_save
from relay_core.flows import start_template

RECIPIENT = 'Relay Campaign Recipient'
SEEN = 'Look at it again and send it then.'
STATES = {'checking': 'The customers are being checked.', 'not_checked': 'Choose the customers.', 'failed': 'The check of the customers failed: {error}',
          'nobody': 'No customer can get this message. The list says why.', 'ready': '', 'started': ''}


def checked_title(title, own=None) -> str:
    title = (title or '').strip() if isinstance(title, str) else ''
    if not 3 <= len(title) <= 100 or any(c in title for c in '/\\%#?<>'):
        frappe.throw('Give the campaign a readable title of 3-100 characters')
    if frappe.db.exists('Relay Campaign', {'title': title, **({'name': ['!=', own]} if own else {})}):
        frappe.throw('A campaign with this title already exists')
    return title


def checked_hours(value) -> int:
    hours = frappe.utils.cint(value)
    if not 1 <= hours <= 720:
        frappe.throw('Reply window must be 1-720 hours')
    return hours


def free_name(title: str) -> str:
    """The name is the first title of a campaign for good, so a title that was given up can come again."""
    name, number = title, 1
    while frappe.db.exists('Relay Campaign', name):
        number += 1
        name = f'{title}-{number}'
    return name


def content(template_name, language, channel, message=None) -> tuple[str, dict]:
    """(operation, snapshot) of what the campaign sends, a template as WhatsApp has it now."""
    from relay_core import bulk_campaigns as bulk, whatsapp
    try:
        if message:
            return bulk.campaign_message(frappe.parse_json(message))
        hub, _ = whatsapp.checked_client()
        template = bulk.approved_template(hub, template_name, language, channel)
        keep(template, channel)
        return 'templates.send', bulk.template_snapshot(template)
    except whatsapp.HubError as exc:
        frappe.throw(whatsapp.failure_message(exc))
    except ValueError as exc:
        frappe.throw(str(exc))


def keep(template: dict, channel: str) -> None:
    """The next reads show the template as it was seen just now."""
    from relay_core import whatsapp_templates as templates
    from relay_core.settings import value as connection_value
    account = connection_value('relay_hub_account')
    templates.remember(account, [template], templates.template_channel(account, channel).waba_id or None)


def take_usual(doc) -> bool:
    """Use the answers this message had last. One that does not fit this campaign is left for the person to choose."""
    from relay_core import features
    if not features.is_enabled('flows') or not doc.template_name or not campaign_polls.template_buttons(json.loads(doc.arguments)):
        return False
    flow = campaign_flows.usual(doc.channel, doc.template_name, campaign_polls.template_buttons(json.loads(doc.arguments)))
    if not flow:
        return False
    try:
        campaign_flows.choose(doc.name, flow)
    except frappe.ValidationError:
        frappe.clear_last_message()
        return False
    return True


@frappe.whitelist(methods=['POST'])
def change(name, title=None, template_name=None, language=None, message=None, reply_window_hours=None, poll=None):
    """Another name or message for the same Draft. The answers and the customers stay where they fit; the check runs
    again and what somebody agreed to before does not count any more. poll=1 makes it a poll, whose question is set up
    next, and poll=0 a message without one."""
    from relay_core.bulk_campaigns import bulk, fixed_file, lock_campaign, phase, read
    doc = bulk(name, ('Draft',))
    if title is not None:
        title = checked_title(title, own=name)
    hours = checked_hours(reply_window_hours) if reply_window_hours not in (None, '') else None
    poll = None if poll in (None, '') else bool(frappe.utils.cint(poll))
    if poll is not None and not (template_name or message):
        template_name, language = doc.template_name, doc.language
    wanted = bool(template_name or message)
    if template_name and not language:
        frappe.throw('Choose the language of the message')
    operation, new = content(template_name, language, doc.channel, message) if wanted else (None, None)
    if poll and not campaign_polls.template_buttons(new or {}):
        frappe.throw('A poll campaign needs a template with a quick reply button')
    lock_campaign(name)  # Hub calls stay outside the lock.
    doc, result = bulk(name, ('Draft',)), {'title': title is not None and title != doc.title, 'template': wanted, 'flow': '', 'customers': '', 'example': None}
    doc.update({key: value for key, value in (('title', title), ('reply_window_hours', hours)) if value is not None})
    if not wanted:
        internal_save(doc)
        frappe.db.commit()
        return {**read(name), 'changed': result}
    old = json.loads(doc.arguments)
    snapshot = {**new, **{key: old[key] for key in ('phases', 'validated', 'file_issues') if key in old}, 'changed': True}
    source = ((old.get('flow') or {}).get('from') or doc.flow_version) if 'flow' in old else None
    doc.update({'operation': operation, 'template_name': None if message else template_name, 'language': None if message else language,
                'flow': None, 'flow_version': None, 'flow_state': '', 'media_id': None, 'media_uploaded_at': None})
    if 'flow' in old and not poll and campaign_polls.template_buttons(snapshot):
        snapshot['flow'] = {'from': source} if source else {}
    if poll or poll is None and 'poll' in old and campaign_polls.template_buttons(snapshot):
        snapshot['poll'] = {}  # Its question names a button of the message.
    doc.arguments = canonical(snapshot)
    had = doc.column_map and frappe.db.exists(RECIPIENT, {'campaign': name})
    result['customers'] = customers(doc, old, new) if had else ''
    phase(doc, 'Message changed', **({} if result['customers'] in ('kept', '') else {'validated': False}))
    internal_save(doc)
    frappe.db.commit()
    if 'flow' in snapshot:
        result['flow'] = same_answers(doc, old) or ('usual' if take_usual(doc) else 'choose')
    elif 'flow' in old:
        result['flow'] = 'removed'
    elif 'poll' not in snapshot and ('poll' in old or doc.template_name != old.get('template', {}).get('name')) and take_usual(doc):
        result['flow'] = 'usual'
    if result['customers'] == 'checking':
        recheck(name)
    elif result['customers'] == 'needed':
        forget(name)
    elif result['customers'] == 'kept':
        fixed_file(doc)
        result['example'] = example(doc.name)
    frappe.db.commit()
    return {**read(name), 'changed': result}


def same_answers(doc, old: dict) -> str:
    """'kept' when the flow of before belongs to this message too: another language, or the same message read again."""
    source = (old.get('flow') or {}).get('from') or ''
    if source or not (old.get('flow') or {}).get('buttons'):
        return ''
    version = json.loads(doc.arguments)['flow'].get('from')
    flow = frappe.db.get_value('Relay Flow Version', version, 'flow') if version else None
    if not flow or frappe.db.get_value('Relay Flow', flow, 'template_name') != doc.template_name:
        return ''
    try:
        campaign_flows.choose(doc.name, flow)
        return 'kept'
    except frappe.ValidationError:
        frappe.clear_last_message()
        return ''


def customers(doc, old: dict, new: dict) -> str:
    """Whether the checked customers can stay, the same list is checked again by itself, or a new one is needed."""
    def needs(snapshot):
        return sorted((field['key'], field.get('media') or '') for field in snapshot['fields'])
    if 'message' in old or 'message' in new:  # Text and media also have rules of their own for each number.
        return 'checking' if doc.source_file and mapped(doc, new) else 'needed'
    if needs(old) == needs(new):
        return 'kept'
    return 'checking' if (doc.source_file or doc.recipient_filters) and mapped(doc, new) else 'needed'


def mapped(doc, new: dict) -> bool:
    """Whether the columns chosen before fill the new message: every value it needs was given a column or a fixed value."""
    mapping = json.loads(doc.column_map or '{}')
    given = {**(mapping.get('fields') or {}), **(mapping.get('fixed') or {})}
    attachment = mapping.get('header_attachment') or {}
    return all(field['key'] in given or field['key'] == 'header_media' and attachment.get('mode') in ('static', 'dynamic') for field in new['fields'])


def recheck(name) -> None:
    """The same sheet or audience for the new message."""
    from relay_core.bulk_campaigns import bulk, start_import
    doc = bulk(name, ('Draft',))
    keys = {field['key'] for field in json.loads(doc.arguments)['fields']}
    mapping = json.loads(doc.column_map)
    mapping.update({part: {key: value for key, value in (mapping.get(part) or {}).items() if key in keys} for part in ('fields', 'fixed')})
    if 'header_media' not in keys:
        mapping.pop('header_attachment', None)
    doc.column_map = canonical(mapping)
    start_import(doc)


def forget(name) -> None:
    """The customers were checked for another message: none of them may get this one."""
    from relay_core.bulk_campaigns import bulk, lock_campaign, remove_unsent
    from relay_core.bulk_updates import changed
    remove_unsent(name)
    lock_campaign(name)
    doc = bulk(name, ('Draft',))
    doc.update({'source_file': None, 'column_map': None, 'recipient_filters': None, 'last_error': ''})
    internal_save(doc)
    changed(name)


@frappe.whitelist(methods=['POST'])
def set_rows(name, rows, mapping=None):
    """Replace the customers of a Draft with JSON rows, as create_with_rows takes them."""
    from relay_core import locks
    from relay_core.bulk_campaigns import bulk, given_rows, lock_campaign, read, remove_unsent, take_rows
    bulk(name, ('Draft',))
    numbered = given_rows(rows)
    with locks.lock('relay-bulk-append:' + name, timeout=300, blocking_timeout=10):
        lock_campaign(name)
        doc = bulk(name, ('Draft',))
        doc.update({'source_file': None, 'recipient_filters': None, 'last_error': '', 'media_id': None, 'media_uploaded_at': None})
        mark_changed(doc, validated=False)
        internal_save(doc)
        remove_unsent(name)
        take_rows(bulk(name, ('Draft',)), numbered, mapping)
        frappe.db.commit()
    return read(name)


def mark_changed(doc, **more) -> None:
    doc.arguments = canonical({**json.loads(doc.arguments), 'changed': True, **more})


def example(name) -> dict | None:
    """What the first customer gets, so a value that now stands in another place is seen."""
    from relay_core.bulk_timeline import kept_header, sent_content
    from relay_core.bulk_campaigns import hub_message
    row = frappe.db.get_value(RECIPIENT, {'campaign': name, 'status': 'Pending'}, ['destination', 'arguments'], as_dict=True, order_by='sheet_row asc')
    if not row:
        return None
    doc, arguments = frappe.get_doc('Relay Campaign', name), json.loads(row.arguments or '{}')
    snapshot = json.loads(doc.arguments)
    text = sent_content(doc, snapshot, hub_message(doc, snapshot, row, kept_header(snapshot, arguments)))['text']
    return {'person': arguments.get('person') or row.destination, 'text': text}


# What was checked

def code(doc, snapshot: dict) -> str:
    """Short name of everything a person agrees to: message, answers and customers. Any change gives another one."""
    checked = [entry['at'] for entry in snapshot.get('phases', []) if entry['phase'] in ('Validated', 'Validation failed', 'Uploaded', 'Validating')]
    parts = [doc.operation, doc.template_name, doc.language, snapshot.get('template'), snapshot.get('message'), snapshot.get('flow'),
             snapshot.get('poll'), doc.get('flow_version'), doc.column_map, doc.source_file, doc.recipient_filters, checked[-1:]]
    return hashlib.sha256(canonical([None if part is None else part for part in parts]).encode()).hexdigest()[:12]


def check_seen(doc, check=None, expected=None) -> None:
    """Refuse to send what the person did not see. After a change of the draft the code is a must."""
    snapshot = json.loads(doc.arguments or '{}')
    if check and check != code(doc, snapshot):
        frappe.throw('This campaign was changed after you looked at it. ' + SEEN)
    if not check and snapshot.get('changed'):
        frappe.throw('This campaign was changed after its first check. ' + SEEN + ' Pass the check of the campaign as it is now.')
    if expected not in (None, ''):
        now = pending(doc.name)
        if frappe.utils.cint(expected) != now:
            frappe.throw(f'This campaign now goes to {now} people, not to {frappe.utils.cint(expected)}. ' + SEEN)


def pending(name) -> int:
    return frappe.db.count(RECIPIENT, {'campaign': name, 'status': 'Pending'})


def details(doc, snapshot: dict) -> dict:
    """The fields of read() about the message as WhatsApp has it, and whether the campaign can go out. No Hub call."""
    from relay_core import campaign_again
    template = described(doc, snapshot) if doc.operation == 'templates.send' else None
    state, message = ready(doc, snapshot, template)
    return {'check': code(doc, snapshot), 'check_required': bool(snapshot.get('changed')) and doc.status in ('Draft', 'Scheduled'),
            'ready': {'state': state, 'message': message}, 'template': template, 'again': campaign_again.counts(doc)}


def described(doc, snapshot: dict) -> dict:
    """The campaign's own template, and whether WhatsApp has another one by now."""
    found = start_template.describe(doc.template_name, doc.language, doc.channel, snapshot.get('template'))
    now = start_template.content(doc.template_name, doc.language, doc.channel)
    changed = bool(now) and campaign_flows.is_changed(snapshot, now, started=bool(doc.started_at))
    if changed and not found['problem'] and not doc.started_at:
        found['problem'] = 'The message was changed at WhatsApp. Choose it again to take the new one.'
    return {**found, 'changed': changed}


def ready(doc, snapshot: dict, template=None) -> tuple[str, str]:
    """(state, sentence): what is missing before this campaign can go out. Only 'ready' may be sent."""
    if doc.status == 'Importing':
        return 'checking', STATES['checking']
    if doc.status not in ('Draft', 'Scheduled'):
        return 'started', ''
    if template and template['problem'] and (campaign_flows.is_flow(snapshot) or not template['changed']):
        return 'template', template['problem']
    if problem := campaign_flows.not_ready(doc, snapshot):
        return 'needs_flow', problem
    if not campaign_polls.is_ready(snapshot):
        return 'needs_flow', 'Set up the poll question and buttons.'
    if doc.last_error:
        return 'failed', STATES['failed'].format(error=doc.last_error)
    if not snapshot.get('validated', bool(doc.column_map)):
        return 'not_checked', STATES['not_checked']
    return ('ready', '') if pending(doc.name) else ('nobody', STATES['nobody'])
