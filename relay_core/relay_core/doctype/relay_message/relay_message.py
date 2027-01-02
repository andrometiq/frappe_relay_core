import re

import frappe
from frappe.model.document import Document
from relay_core.automation.provenance import email_message_id


class RelayMessage(Document):
    def validate(self):
        # Provider IDs are opaque text, not HTML. Preserve Message-ID brackets
        # while rejecting markup and control characters instead of sanitizing.
        value = self.provider_id
        if value and (not isinstance(value, str) or re.search(r'[\x00-\x20\x7f]', value)
                      or (('<' in value or '>' in value) and (not email_message_id(value) or '/' in value))):
            frappe.throw('Invalid provider message ID')

    def before_insert(self):
        from relay_core.permissions import is_read_only
        if self.direction == 'Outgoing' and is_read_only():
            frappe.throw('Your Relay role can only read', frappe.PermissionError)
        # Content is plain text. JSON also keeps previews independent of legacy HTML.
        if not self.get('message_data') and self.get('message_type') in (None, '', 'text'):
            self.message_data = frappe.as_json({'kind': 'text', 'text': self.get('content') or ''})
        # Atomic with the message: even death before after_commit is recoverable.
        self.automation_status = (
            'Pending' if self.direction == 'Incoming' and not self.get('legacy_source') else ''
        )


def install_indexes():
    """Ensure composite indexes on `tabRelay Message` exist for unread aggregation, thread grouping, and history."""
    for name, columns in (
        # Unread counts seek to each contact's read position and read only this index.
        ('relay_unread_messages', ['direction', 'relay_contact', 'name', 'legacy_source', 'channel']),
        # Loose index scan for conversation_threads.newest_by_thread (contact-scoped) and watermark MAX(name) lookups.
        ('relay_contact_endpoint_name', ['relay_contact', 'channel', 'sender_endpoint', 'name']),
        # Covering index for business-scoped conversation_threads.newest_by_thread (InnoDB appends PK `name`).
        ('relay_business_contact_thread', ['business_doctype', 'business_name', 'relay_contact', 'channel', 'sender_endpoint']),
        # Loose index scan for relay_chats.unread_threads (MAX(name) per direction + thread).
        ('relay_dir_thread_name', ['direction', 'relay_contact', 'channel', 'sender_endpoint', 'name']),
        # Business-scoped direction + contact covering index for unread_threads and business timelines.
        ('relay_business_dir_contact_name', ['business_doctype', 'business_name', 'direction', 'relay_contact', 'name']),
        # Ticket transcript & delivery history lookup in name order.
        ('relay_ticket_name', ['ticket', 'name']),
        # The minute job that looks for lost transcripts reads only this index, not every message.
        ('relay_transcript_pending', ['transcript_status', 'modified']),
    ):
        try:
            frappe.db.add_index('Relay Message', columns, name)
        except Exception:
            frappe.logger('relay_core').warning(
                f'Could not add message index {name} on Relay Message({columns})', exc_info=True
            )


def on_doctype_update():
    install_indexes()
