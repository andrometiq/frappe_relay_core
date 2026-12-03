"""Message lines and redaction for AI summaries."""
import re

import frappe

MESSAGE = 'Relay Message'
MESSAGE_FIELDS = ['name', 'relay_contact', 'channel', 'direction', 'sent_at', 'creation', 'content', 'message_data',
                  'transcript', 'business_doctype', 'business_name', 'sender_endpoint', 'owner', 'legacy_author',
                  'legacy_triage']
MAX_MESSAGE_LENGTH = 2000
TEAM_USERS = ('', 'Administrator', 'Guest')
REDACTED = '[redacted]'
SECRETS = (
    (re.compile(r'(?i)\b(otp|one[ -]time (?:password|code|pin)|verification code|security code)\b([^\d\n]{0,25})\d{4,8}\b'),
     rf'\1\2{REDACTED}'),
    (re.compile(r'(?i)\b\d{4,8}\b(?=\s+(?:is\s+)?(?:your\s+|the\s+)?(?:otp|one[ -]time|verification code)\b)'), REDACTED),
    (re.compile(r'(?i)\b(password|passwd|pwd|passcode|api[ _-]?key|access[ _-]?token|auth[ _-]?token|token|secret)'
                r'(\s*(?::|=|\bis\b)\s*)\S+'), rf'\1\2{REDACTED}'),
    (re.compile(r'(?i)\b(password|passwd|pwd|passcode)(\s+)(?=\S*\d)\S+'), rf'\1\2{REDACTED}'),
    (re.compile(r'(?i)\b(bearer)(\s+)[\w.~+/=-]{8,}'), rf'\1\2{REDACTED}'),
)


def memory_model() -> str | None:
    return frappe.db.get_single_value('Relay Settings', 'memory_model')


def redact(text: str) -> str:
    """`text` with passwords, OTPs and tokens replaced, before it goes to the model."""
    for pattern, replacement in SECRETS:
        text = pattern.sub(replacement, text)
    return text


def event_line(row, medium: str) -> str:
    """One message as "time | channel | who | text | file | -", with its text up to MAX_MESSAGE_LENGTH."""
    from relay_core.inbox import directory_preview
    from relay_core.messaging import object_value
    data = object_value(row.message_data or {})
    if row.direction == 'Incoming':
        who = display_name(row.relay_contact) or row.sender_endpoint or row.relay_contact
    else:
        author = row.legacy_author or row.owner or ''
        who = team_label(row.channel) if author in TEAM_USERS else user_name(author)
    sent = data.get('attachment') or (data.get('media') or {}).get('filename')
    fields = [str(row.sent_at or row.creation)[:16], medium, who, redact(directory_preview(row, MAX_MESSAGE_LENGTH)),
              sent, '-']
    return ' | '.join(re.sub(r'[|\s]+', ' ', str(value or '-')).strip() or '-' for value in fields)


def medium_of(channel: str) -> str:
    return frappe.get_cached_value('Relay Channel', channel, 'channel')


def display_name(contact: str) -> str | None:
    return frappe.get_cached_value('Relay Contact', contact, 'display_name')


def user_name(user: str) -> str:
    from frappe.utils import get_fullname
    return get_fullname(user)


def team_label(channel: str) -> str:
    """The sender of messages that a system user sent: "<company> team", else the channel label."""
    company, label, title = frappe.get_cached_value('Relay Channel', channel, ['company', 'label', 'title']) or (
        None, None, None)
    return f'{company} team' if company else label or title or 'Team'


def install_indexes() -> None:
    """Indexes for the scans by message time. Runs after timeline.install_indexes, which adds the time column."""
    if frappe.conf.db_type == 'postgres':
        for name, scope in (('relay_memory_time', ''), ('relay_memory_endpoint_time', 'sender_endpoint, ')):
            frappe.db.sql(f'CREATE INDEX IF NOT EXISTS "{name}" ON "tabRelay Message" '
                          f'({scope}(COALESCE(sent_at, creation)), name)')
        return
    frappe.db.add_index(MESSAGE, ['relay_timeline_time', 'name'], 'relay_memory_time')
    frappe.db.add_index(MESSAGE, ['sender_endpoint', 'relay_timeline_time', 'name'], 'relay_memory_endpoint_time')
