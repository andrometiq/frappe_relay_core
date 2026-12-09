"""Reply with AI: staff write a note, with files, and the chat's AI agent acts on it as the business's salesperson.

The note is a Relay Internal Comment flagged ai_instruction and its files are private Files attached to it. Relay hands
the chat to the agent once per note, anchored on the newest customer message, also while the chat is paused for staff;
it never unpauses the chat. Later turns read the newest notes in reply_context, and the agent sends their files with
chat_send_staff_file (window open) or chat_send_update_template (window closed)."""
import json
import mimetypes
import re
import time

import frappe

from relay_core import ai_features, features
from relay_core.ai import hand_over
from relay_core.permissions import can_write, readable_contact, require_access

DOCTYPE = 'Relay Internal Comment'
MAX_INSTRUCTIONS = 10
REQUEST_KEY = re.compile(r'^[A-Za-z0-9_-]{16,96}$')
FILE_NAME = re.compile(r'^[0-9a-z]{4,140}$')
JOB = 'relay-ai-staff-instruction:'
# File kind -> the Relay Settings field naming its approved update template.
TEMPLATE_FIELDS = {'text': 'ai_update_template', 'document': 'ai_update_document_template',
                   'image': 'ai_update_image_template', 'video': 'ai_update_video_template'}


def update_template(kind: str) -> tuple[str, str]:
    """(template name, language) set for an update with a `kind` file, or ('', language) when none is set."""
    values = frappe.db.get_value('Relay Settings', 'Relay Settings',
                                 [TEMPLATE_FIELDS[kind], 'ai_update_template_language'], as_dict=True) or {}
    return (values.get(TEMPLATE_FIELDS[kind]) or '').strip(), (values.get('ai_update_template_language') or 'en').strip()


def staff_claim(contact: str) -> dict | None:
    """An active MCP chat claim of a person, not of an AI agent user. Reads the claim without ending an expired one."""
    from relay_core.mcp_tools.coordination import CLAIMS
    claim = frappe.cache.hget(CLAIMS, contact)
    claim = json.loads(claim) if claim else None
    if claim and claim['until'] > time.time() and not hand_over.is_agent_user(claim['user']):
        return claim
    return None


def is_window_open(message: str) -> bool:
    """The reply window of the message's chat, after the checks of a chat send; non-WhatsApp chats are always open."""
    from relay_core import messaging, service_window
    source, channel, context = messaging.readable_source(message)
    if channel.channel != 'WhatsApp' or context.get('group_id'):
        return True
    return service_window.status(source.relay_contact, channel.name, source.sender_endpoint)['open']


def blocker(contact: str) -> str:
    """Why staff cannot ask the AI to reply in this chat now, or an empty text. PermissionError: the chat's channel
    is disabled or its binding was revoked."""
    if not ai_features.is_enabled():
        return ai_features.OFF_MESSAGE
    if not features.is_automation_allowed(contact):
        return 'AI replies are limited to the automation test contacts'
    if not can_write():
        return 'Your Relay role can only read'
    anchor = hand_over.newest_customer_message(contact)
    if not anchor:
        return 'The customer has not written in this chat yet'
    if hand_over.is_group(anchor) or not hand_over.live_agent_skill(anchor):
        return 'No live AI agent answers this chat'
    if claim := staff_claim(contact):
        return f'{claim["user"]} is handling this chat'
    if not is_window_open(anchor.name) and not update_template('text')[0]:
        return 'The reply window is closed and no AI update template is set'
    return ''


def reason(contact: str) -> str:
    """blocker(), with a failing check, such as a disabled channel, read as its message."""
    try:
        return blocker(contact)
    except (frappe.PermissionError, frappe.ValidationError, frappe.DoesNotExistError, ValueError) as error:
        frappe.clear_messages()
        return str(error) or 'This chat cannot take an AI reply now'


def is_available(contact: str) -> bool:
    """The Reply with AI action shows: blocker() finds no reason. A failing check hides it."""
    return not reason(contact)


@frappe.whitelist(methods=['GET'])
def availability(contact):
    """Whether staff may ask the AI to reply in the chat now: {available, reason, window_open}. The ticket panel shows
    the reason on a disabled Reply with AI button."""
    require_access()
    readable_contact(contact)
    found = reason(contact)
    return {'available': not found, 'reason': found,
            'window_open': not found and is_window_open(hand_over.newest_customer_message(contact).name)}


@frappe.whitelist(methods=['POST'])
def upload(contact, filename, content_base64):
    """Keep one file for the next request in this chat: a private File of the uploader on the chat until the request
    moves it onto its note. The dialog uploads each file with its own call."""
    from relay_core import attachments, file_limits
    from relay_core.template_media import plain_filename
    require_access()
    readable_contact(contact)
    ai_features.require()
    plain_filename(filename)
    raw = file_limits.get_decoded_bytes(content_base64, file_limits.get_max_bytes(), 'The file')
    file = attachments.save_attachment(filename, raw, contact, doctype='Relay Contact')
    return {'name': file.name, 'filename': filename, 'size': len(raw),
            'content_type': mimetypes.guess_type(filename)[0] or 'application/octet-stream'}


@frappe.whitelist(methods=['POST'])
def request(contact, body, request_key, files=None, business_doctype=None, business_name=None, ticket=None):
    """Save the staff note with its uploaded files and hand the chat to its AI agent once. A repeated request_key
    returns the first note and never hands it over twice. The note belongs to the given business, else to the
    ticket's or the newest customer message's business, as collaboration.add requires for a contact of several
    businesses. A request from a ticket adds a comment on the ticket and names the ticket in the hand-over."""
    from relay_core import collaboration, locks
    require_access()
    readable_contact(contact)
    if not isinstance(request_key, str) or not REQUEST_KEY.match(request_key):
        frappe.throw('Invalid request key')
    names = file_names(files)
    source = ticket_of(ticket, contact) if ticket else None
    if found := blocker(contact):
        frappe.throw(found, frappe.PermissionError)
    if not (business_doctype or business_name):
        if not (source and source.get('business_name')):
            source = hand_over.newest_customer_message(contact)
        business_doctype, business_name = source.get('business_doctype'), source.get('business_name')
    with locks.lock('relay-ai-reply-' + frappe.session.user + ':' + request_key, timeout=30, blocking_timeout=5):
        note = collaboration.add(contact, body, 'ai-' + request_key, business_doctype=business_doctype,
                                 business_name=business_name)
        first = not frappe.db.get_value(DOCTYPE, note['name'], 'ai_instruction')
        frappe.db.set_value(DOCTYPE, note['name'], 'ai_instruction', 1, update_modified=False)
        for name in names:
            take_file(name, contact, note['name'])
        attached = note_files([note['name']]).get(note['name'], [])
        if ticket and first:
            comment_on_ticket(ticket, note['body'], attached)
        frappe.db.commit()
    queue(note['name'], ticket)
    return {**note, 'ai_instruction': True, 'ticket': ticket, 'files': attached}


def ticket_of(name, contact: str):
    """The ticket staff ask from, after its write check. Its chat, the contact of its first message, must be this chat."""
    from relay_core.api import validate_reference
    validate_reference(name, 'TKT')
    doc = frappe.get_doc('Relay Ticket', name)
    doc.check_permission('write')
    first = doc.messages[0].message if doc.messages else None
    if not first or frappe.db.get_value('Relay Message', first, 'relay_contact') != contact:
        frappe.throw('The ticket belongs to another chat', frappe.PermissionError)
    return doc


def comment_on_ticket(ticket: str, body: str, files: list) -> None:
    """Show the request in the ticket's comments, as a ticket response shows there."""
    from relay_core.ticket_tags import insert_comment
    names = ', '.join(row['file_name'] for row in files)
    insert_comment(ticket, ('Asked the AI to reply\n' + body + ('\nFiles: ' + names if names else ''))[:4000], [])


def file_names(files) -> list[str]:
    files = frappe.parse_json(files) if isinstance(files, str) else files or []
    if (not isinstance(files, list) or len(files) != len(set(files))
            or not all(isinstance(name, str) and FILE_NAME.match(name) for name in files)):
        frappe.throw('Attach distinct uploaded files')
    return files


def take_file(name: str, contact: str, note: str) -> None:
    """Move the uploader's file from the chat onto the note. A file already on this note (a repeated request) stays."""
    file = frappe.db.get_value('File', name, ['owner', 'is_private', 'attached_to_doctype', 'attached_to_name'],
                               as_dict=True, for_update=True)
    if file and (file.attached_to_doctype, file.attached_to_name) == (DOCTYPE, note):
        return
    if not file or not file.is_private or file.owner != frappe.session.user or (
            file.attached_to_doctype, file.attached_to_name) != ('Relay Contact', contact):
        frappe.throw('Upload the files again in this chat', frappe.PermissionError)
    frappe.db.set_value('File', name, {'attached_to_doctype': DOCTYPE, 'attached_to_name': note}, update_modified=False)


def queue(note: str, ticket: str | None = None) -> None:
    frappe.enqueue('relay_core.ai_reply.deliver', note=note, ticket=ticket, queue=hand_over.QUEUE,
                   timeout=hand_over.TIMEOUT + 20, job_id=JOB + note, deduplicate=True)


def deliver(note: str, ticket: str | None = None) -> None:
    """The background job: hand the chat to its agent with the note, at most once per note. It skips the takeover
    check (staff asked) and leaves the pause as it is. A refusal is logged, never retried."""
    from frappe_tools.ai.conversation import HandOverError
    from frappe_tools.ai.conversation import hand_over as send
    if not frappe.cache.set(frappe.cache.make_key(hand_over.CLAIM + note), '1', nx=True, ex=hand_over.CLAIM_SECONDS):
        return
    doc = frappe.get_doc(DOCTYPE, note)
    anchor = hand_over.newest_customer_message(doc.relay_contact)
    skill = anchor and ai_features.is_enabled() and hand_over.live_agent_skill(anchor)
    if doc.deleted or not skill:
        frappe.log_error(title='Relay AI staff instruction not handed over', message=f'{note}: no live AI agent for the chat.')
        return
    body = {**hand_over.payload(anchor),
            'staff_instruction': {**instruction(doc, note_files([note]).get(note, [])), 'ticket': ticket}}
    try:
        send(skill.ai_model, hand_over.ROUTE, body, headers={'X-Relay-Delivery': note}, timeout=hand_over.TIMEOUT)
    except HandOverError as error:
        frappe.log_error(title='Relay AI hand-over failed', message=f'Staff instruction {note} was not accepted: {error}')


def instruction(doc, files: list) -> dict:
    return {'comment': doc.name, 'body': doc.body, 'author': doc.owner,
            'author_name': frappe.db.get_value('User', doc.owner, 'full_name') or doc.owner,
            'created': str(doc.creation), 'files': files}


def note_files(notes: list[str]) -> dict[str, list]:
    """The files of each note: {note: [{file, file_name, content_type, size}]}."""
    rows = frappe.get_all('File', filters={'attached_to_doctype': DOCTYPE, 'attached_to_name': ['in', notes]},
                          fields=['name', 'file_name', 'file_size', 'attached_to_name'], order_by='creation asc')
    found = {}
    for row in rows:
        found.setdefault(row.attached_to_name, []).append({
            'file': row.name, 'file_name': row.file_name, 'size': row.file_size,
            'content_type': mimetypes.guess_type(row.file_name or '')[0] or 'application/octet-stream'})
    return found


def staff_instructions(contact: str) -> list[dict]:
    """The chat's newest Reply with AI notes, newest first, with their files: memory for later AI turns."""
    rows = frappe.get_all(DOCTYPE, filters={'relay_contact': contact, 'ai_instruction': 1, 'deleted': 0},
                          fields=['name', 'body', 'owner', 'creation'], order_by='name desc',
                          limit_page_length=MAX_INSTRUCTIONS)
    files = note_files([row.name for row in rows]) if rows else {}
    return [instruction(row, files.get(row.name, [])) for row in rows]


def instruction_file(message: str, name: str):
    """The File `name` when it is attached to a Reply with AI note of the message's chat, else PermissionError."""
    contact = frappe.db.get_value('Relay Message', message, 'relay_contact')
    file = frappe.db.get_value('File', name, ['name', 'file_name', 'attached_to_doctype', 'attached_to_name'],
                               as_dict=True) if isinstance(name, str) else None
    note = (frappe.db.get_value(DOCTYPE, file.attached_to_name, ['relay_contact', 'ai_instruction', 'deleted'], as_dict=True)
            if file and file.attached_to_doctype == DOCTYPE else None)
    if not (contact and note and note.relay_contact == contact and note.ai_instruction and not note.deleted):
        raise frappe.PermissionError('Send only a file of a Reply with AI note of this chat')
    return frappe.get_doc('File', file.name)


@frappe.whitelist(methods=['GET'])
def file(name, download=0):
    """One file of a Reply with AI note, for a reader of the note: the notes panel opens or downloads it."""
    from relay_core import collaboration
    from relay_core.attachments import response
    from relay_core.business_access import document_name
    require_access()
    document_name(name)
    attached = frappe.get_doc('File', name)
    if attached.attached_to_doctype != DOCTYPE or not attached.is_private:
        frappe.throw('File belongs to another record', frappe.PermissionError)
    note = frappe.get_doc(DOCTYPE, attached.attached_to_name)
    if note.deleted or not note.ai_instruction:
        frappe.throw('File belongs to another record', frappe.PermissionError)
    collaboration.authorize(note)
    mime = mimetypes.guess_type(attached.file_name)[0] or 'application/octet-stream'
    return response(attached.get_content(encodings=()), mime, attached.file_name, download)
