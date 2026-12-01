"""Feedback on an outgoing message that a person or the Relay AI wrote.

Communication managers, Relay AI Admins and System Managers give it with text, a voice note and files. Feedback on an
AI reply becomes a Feedback fact in fact memory; feedback on a staff reply notifies its author. Templates, campaigns
and other automatic sends take no feedback."""
import hashlib
import mimetypes
import re

import frappe
from frappe.utils import add_to_date, now_datetime

from relay_core import ai_features, file_limits, locks
from relay_core.business_access import document_name
from relay_core.messaging import object_value, readable_message
from relay_core.permissions import AI_AGENT, can_admin_ai

DOCTYPE = 'Relay Message Feedback'
MAX_TEXT = 4000
MAX_FILES = 6
REQUEST_KEY = re.compile(r'[A-Za-z0-9_-]{16,100}')
FILENAME = re.compile(r'[^/\\"\x00-\x1f]{1,120}')
# Browsers record WebM (Chrome), Ogg (Firefox) or MP4 (Safari); the transcriber reads these.
VOICE_TYPES = {'webm': 'audio/webm', 'ogg': 'audio/ogg', 'm4a': 'audio/mp4', 'mp4': 'audio/mp4', 'mp3': 'audio/mpeg',
               'wav': 'audio/wav'}
DENIED = 'Only a Relay Communication Manager, Relay AI Admin or System Manager can give message feedback'
NOT_WRITTEN = 'Feedback is only for a message a person or the Relay AI wrote, not for automatic sends'
FEEDBACK_FIELDS = ['name', 'message', 'text', 'transcript', 'transcript_status', 'given_by', 'memory', 'learn_reason',
                   'creation']
MAX_TRANSCRIPT_ATTEMPTS = 3
STALE_MINUTES = 15


def require_giver() -> None:
    if not can_admin_ai():
        frappe.throw(DENIED, frappe.PermissionError)


def is_bulk(row) -> bool:
    """A template or campaign send, whoever pressed Send."""
    data = object_value(row.get('message_data') or {})
    return bool(data.get('template') or data.get('campaign'))


def authors(rows, found) -> dict:
    """{message name: {'kind', 'user', 'run', 'skill'}} of the outgoing rows a person or the Relay AI wrote. `found` is
    message_display.origins of the rows, which may be dicts or Documents. An AI run with a skill, also a flow's AI skill
    step, is the Relay AI; a user with the Relay AI Agent role (an MCP agent) is AI too. Automation without a skill,
    flow replies, events, routing, automatic email, handoff notices, Administrator's and system sends have no author."""
    runs = sorted({origin['run'] for origin in found.values() if origin['run']})
    skills = dict(frappe.get_all('Relay Automation Run', filters={'name': ['in', runs]}, fields=['name', 'skill'],
                                 as_list=True)) if runs else {}
    users = {origin['user'] for origin in found.values() if not origin['automatic'] and origin['user']} - {'Administrator'}
    agents = {user for user in users if AI_AGENT in frappe.get_roles(user)}
    result = {}
    for row in rows:
        name = row.get('name')
        origin = found.get(name)
        if not origin or is_bulk(row):
            continue
        if origin['run'] and skills.get(origin['run']):
            result[name] = {'kind': 'AI', 'user': None, 'run': origin['run'], 'skill': skills[origin['run']]}
        elif not origin['automatic'] and origin['user'] in users:
            result[name] = {'kind': 'AI' if origin['user'] in agents else 'Staff', 'user': origin['user'],
                            'run': None, 'skill': None}
    return result


def add_feedback(rows, found):
    """Mark the rows a person or the Relay AI wrote with `author` and `feedback_allowed`, and give each its saved
    `feedback` when the reader may give feedback or wrote the message. Rows are permission-checked."""
    written = authors(rows, found)
    giver, user = can_admin_ai(), frappe.session.user
    shown = sorted(name for name, author in written.items() if giver or author['user'] == user)
    saved = feedback_items(shown) if shown else {}
    for row in rows:
        author = written.get(row.get('name'))
        if author:
            row.update(author={'kind': author['kind'], 'user': author['user']}, feedback_allowed=giver,
                       feedback=saved.get(row['name'], []))
    return rows


def feedback_items(messages) -> dict:
    """{message: [feedback, oldest first]} with each feedback's giver and files."""
    from relay_core.user_profiles import user_cards
    rows = frappe.get_all(DOCTYPE, filters={'message': ['in', messages]}, fields=FEEDBACK_FIELDS + ['voice_file'],
                          order_by='name asc')
    if not rows:
        return {}
    files = {}
    for file in frappe.get_all('File', filters={'attached_to_doctype': DOCTYPE, 'attached_to_name': ['in', [row.name for row in rows]]},
                               fields=['name', 'file_name', 'file_size', 'attached_to_name'], order_by='creation asc'):
        files.setdefault(file.attached_to_name, []).append(file)
    cards = {card['user']: card['name'] for card in user_cards(sorted({row.given_by for row in rows}))}
    result = {}
    for row in rows:
        voice = row.pop('voice_file')
        result.setdefault(row.message, []).append(dict(row, given_by_name=cards.get(row.given_by) or row.given_by,
                                                       learned=bool(row.memory), files=[
            {'name': file.name, 'file_name': file.file_name, 'file_size': file.file_size, 'voice': file.name == voice}
            for file in files.get(row.name, [])]))
    return result


def written_message(message):
    """The readable message and its author, or a refusal for an automatic send."""
    from relay_core.message_display import origins
    source, _ = readable_message(message)
    author = authors([source], origins([source.name])).get(source.name) if source.direction == 'Outgoing' else None
    if not author:
        frappe.throw(NOT_WRITTEN)
    return source, author


@frappe.whitelist(methods=['GET'])
def read(message):
    """The feedback of one message, for a giver or the message's author."""
    source, author = written_message(message)
    if not can_admin_ai() and author['user'] != frappe.session.user:
        frappe.throw(DENIED, frappe.PermissionError)
    return {'message': source.name, 'author': {'kind': author['kind'], 'user': author['user']},
            'feedback_allowed': can_admin_ai(), 'items': feedback_items([source.name]).get(source.name, [])}


@frappe.whitelist(methods=['POST'])
def add(message, request_key, text='', files=None):
    """Save feedback with text and up to six files: [{filename, content_base64, voice}]. One file may be the voice
    note, which is transcribed in the background. A repeated request_key returns the first feedback."""
    require_giver()
    source, author = written_message(message)
    if not isinstance(text, str) or len(text.strip()) > MAX_TEXT:
        frappe.throw(f'Feedback must contain at most {MAX_TEXT} characters')
    if not isinstance(request_key, str) or not REQUEST_KEY.fullmatch(request_key):
        frappe.throw('Invalid feedback request key')
    text, files = text.strip(), decoded_files(files)
    if not text and not files:
        frappe.throw('Write feedback, record a voice note or attach a file')
    key = hashlib.sha256((frappe.session.user + ':' + request_key).encode()).hexdigest()
    with locks.lock('relay-feedback-' + key, timeout=30, blocking_timeout=10):
        existing = frappe.db.get_value(DOCTYPE, {'request_key': key}, ['name', 'message', 'text'], as_dict=True)
        if existing:
            if existing.message != source.name or (existing.text or '') != text:
                frappe.throw('Feedback request key was already used')
            return result(existing.name)
        doc = save(source, author, text, files, key)
        frappe.db.commit()  # Before the key is released, so a repeat finds this feedback.
    return result(doc.name)


def decoded_files(values) -> list:
    """[(filename, raw, is_voice)] within the attachment size limit for all files together."""
    values = frappe.parse_json(values) if isinstance(values, str) else values or []
    if not isinstance(values, list) or len(values) > MAX_FILES or not all(isinstance(value, dict) for value in values):
        frappe.throw(f'Attach at most {MAX_FILES} files')
    if sum(bool(value.get('voice')) for value in values) > 1:
        frappe.throw('Record one voice note per feedback')
    limit, files = file_limits.get_max_bytes(), []
    for value in values:
        filename = value.get('filename')
        if not isinstance(filename, str) or not FILENAME.fullmatch(filename):
            frappe.throw('Use a plain file name of at most 120 characters')
        if value.get('voice') and filename.rsplit('.', 1)[-1].lower() not in VOICE_TYPES:
            frappe.throw('Record the voice note as WebM, Ogg, MP4, MP3 or WAV audio')
        raw = file_limits.get_decoded_bytes(value.get('content_base64'), limit, 'The attachment')
        limit -= len(raw)
        files.append((filename, raw, bool(value.get('voice'))))
    return files


def save(source, author, text, files, key):
    from relay_core.attachments import save_attachment
    doc = frappe.get_doc(dict(doctype=DOCTYPE, message=source.name, relay_contact=source.relay_contact,
                              business_doctype=source.get('business_doctype'), business_name=source.get('business_name'),
                              author=author['user'], author_kind=author['kind'], automation_run=author['run'],
                              skill=author['skill'], given_by=frappe.session.user, text=text, request_key=key))
    doc.insert(ignore_permissions=True)
    for filename, raw, voice in files:
        file = save_attachment(filename, raw, doc.name, DOCTYPE)
        if voice:
            doc.voice_file = file.name
    if doc.voice_file:
        transcribe_later(doc)
    if author['kind'] == 'AI':
        learn(doc)
    elif author['user'] != doc.given_by:
        notify(doc)
    doc.save(ignore_permissions=True)
    publish(doc)
    return doc


def result(name):
    message = frappe.db.get_value(DOCTYPE, name, 'message')
    return next(item for item in feedback_items([message])[message] if item['name'] == name)


def transcribe_later(doc):
    from relay_core.voice_transcripts import configured_provider
    if not (ai_features.is_enabled() and configured_provider()):
        doc.transcript_status = 'Unavailable'
        return
    doc.transcript_status = 'Pending'
    enqueue_transcript(doc.name)


def enqueue_transcript(name):
    frappe.enqueue('relay_core.message_feedback.transcribe', name=name, queue='long', timeout=300,
                   job_id='relay-feedback-transcript:' + name, deduplicate=True, enqueue_after_commit=True)


def recover():
    """Queue again the voice notes whose transcription job was lost; transcribe gives up after three tries."""
    stale = add_to_date(now_datetime(), minutes=-STALE_MINUTES)
    for name in frappe.get_all(DOCTYPE, filters={'transcript_status': 'Pending', 'modified': ['<', stale]}, pluck='name',
                               order_by='modified asc', limit_page_length=20):
        enqueue_transcript(name)


def transcribe(name):
    """The voice note's transcript, with the same transcriber as received voice notes. An AI reply's feedback without
    text then learns from the transcript. A provider error fails at once; a lost job is retried by recover(). With AI
    features off the voice note is Unavailable."""
    actor = frappe.session.user
    frappe.set_user('Administrator')
    try:
        doc = frappe.get_doc(DOCTYPE, name)
        if doc.transcript_status != 'Pending':
            return
        doc.transcript_attempts = (doc.transcript_attempts or 0) + 1
        if not ai_features.is_enabled():
            doc.transcript_status = 'Unavailable'
        elif doc.transcript_attempts > MAX_TRANSCRIPT_ATTEMPTS:
            doc.transcript_status = 'Failed'
        else:
            doc.save(ignore_permissions=True)
            frappe.db.commit()  # Count the attempt first, so a crash or lost job is retried at most three times.
            doc.transcript, doc.transcript_status = transcript_of(doc)
        if doc.author_kind == 'AI' and not doc.memory and not doc.text:
            learn(doc)
        doc.save(ignore_permissions=True)
        publish(doc)
        frappe.db.commit()
    finally:
        frappe.set_user(actor)


def transcript_of(doc) -> tuple[str, str]:
    """(transcript, status) of the feedback's voice note."""
    from relay_core import voice_transcripts
    from relay_core.automation.providers import ProviderError
    try:
        provider = voice_transcripts.configured_provider()
        if not provider:
            raise ProviderError('No voice transcription provider is configured')
        voice_transcripts.check_provider(provider)
        file = frappe.get_doc('File', doc.voice_file)
        mime = VOICE_TYPES[file.file_name.rsplit('.', 1)[-1].lower()]
        text, _ = voice_transcripts.transcribe(provider, file.get_content(encodings=()), mime, (DOCTYPE, doc.name))
        return text, 'Completed'
    except (ValueError, ProviderError, frappe.ValidationError):
        frappe.db.rollback()
        return '', 'Failed'


def learn(doc):
    """Feedback on an AI reply becomes a Feedback fact: for the message's business when it has one, else for the whole
    skill. A reply without an AI run, such as an MCP agent's, uses the skill the Relay AI falls back to in that chat.
    When no fact is saved, learn_reason says why; a voice note still being transcribed has no reason yet."""
    from relay_core.ai.fact_memory import MAX_LENGTH, feedback_fact
    content = ' '.join((doc.text or doc.transcript or '').split())[:MAX_LENGTH]
    doc.learn_reason = None
    if not ai_features.is_enabled():
        doc.learn_reason = 'AI features are off'
        return
    if not content:
        if doc.transcript_status != 'Pending':
            doc.learn_reason = 'The feedback has no text or transcript to learn from'
        return
    doc.skill = doc.skill or fallback_skill(doc)
    business = {'business_doctype': doc.business_doctype, 'business_name': doc.business_name} if doc.business_name else None
    fact = feedback_fact(doc.skill, 'Business' if business else 'Skill', business, content)
    shown = len(frappe.local.message_log)
    try:
        fact.insert(ignore_permissions=True)  # require_giver authorized the giver, as Relay AI Admin has no DocPerm.
    except frappe.ValidationError as error:
        # The reason goes back as learn_reason, not as a server message on a request that saved the feedback.
        del frappe.local.message_log[shown:]
        doc.learn_reason = str(error) or 'The fact could not be saved'
        return
    doc.memory = fact.name


def fallback_skill(doc) -> str:
    """The channel's enabled default skill, which the Relay AI uses when no other skill matches, else the site's
    default skill."""
    from relay_core.ai.hand_over import default_skills
    from relay_core.ai.skills import ensure_default
    skills = default_skills(frappe._dict(channel=frappe.db.get_value('Relay Message', doc.message, 'channel')))
    return skills[0].name if skills else ensure_default()


def notify(doc):
    """The staff author hears of the feedback while they still read the chat."""
    from relay_core.permissions import can_read_contact_as
    if not can_read_contact_as(doc.relay_contact, doc.author):
        return
    key = hashlib.sha256((doc.name + ':' + doc.author).encode()).hexdigest()
    frappe.get_doc(dict(doctype='Relay Notification', user=doc.author, relay_contact=doc.relay_contact, feedback=doc.name,
                        kind='Feedback', event_key=key)).insert(ignore_permissions=True)


def notice(name) -> dict:
    """The message and a preview of one feedback for its notification row."""
    doc = frappe.get_doc(DOCTYPE, name)
    return {'message': doc.message, 'body': (doc.text or doc.transcript or 'Voice note or file')[:180]}


def publish(doc):
    """Open threads re-read only this message, as for a delivery receipt; chat lists do not change."""
    from relay_core.business_inbox import changed as business_changed
    from relay_core.realtime import contact_changed, new_change
    change = new_change()
    contact_changed(doc.relay_contact, 'messages', [doc.message], receipt=True, change=change)
    if doc.business_doctype and doc.business_name:
        business_changed(doc.business_doctype, doc.business_name, 'messages', [doc.message], True, change)


@frappe.whitelist(methods=['GET'])
def file(name, download=0):
    """One feedback file for a reader of the feedback; files are private to the feedback's message."""
    from relay_core.attachments import response
    document_name(name)
    attached = frappe.get_doc('File', name)
    if attached.attached_to_doctype != DOCTYPE or not attached.is_private:
        frappe.throw('File belongs to another record', frappe.PermissionError)
    read(frappe.db.get_value(DOCTYPE, attached.attached_to_name, 'message'))
    extension = attached.file_name.rsplit('.', 1)[-1].lower()
    mime = VOICE_TYPES.get(extension) or mimetypes.guess_type(attached.file_name)[0] or 'application/octet-stream'
    return response(attached.get_content(encodings=()), mime, attached.file_name, download)
