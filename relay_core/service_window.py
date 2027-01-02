"""Local WhatsApp reply-window evidence; provider admission remains authoritative.

Reference: https://business.whatsapp.com/policy (24 September 2026).
"""
from zoneinfo import ZoneInfo

import frappe
from relay_core.timeline import page_query

HOURS = 24


def expires_at(row):
    stamp=frappe.utils.get_datetime(row.sent_at or row.creation)
    # A future provider clock cannot extend the local reply window.
    stamp=min(stamp,frappe.utils.get_datetime(row.creation))
    return frappe.utils.add_to_date(stamp,hours=HOURS)


def is_old(message) -> bool:
    """A message that waited past its reply window is kept, but nothing answers it by itself any more."""
    return expires_at(message)<=frappe.utils.now_datetime()


def status(contact, channel, endpoint=None):
    filters={'relay_contact':contact,'channel':channel,'direction':'Incoming'}
    if endpoint:filters['sender_endpoint']=endpoint
    rows=page_query(['name','sent_at','creation'],filters,1).run(as_dict=True)
    expires=expires_at(rows[0]) if rows else None
    remaining=max(0,(expires-frappe.utils.now_datetime()).total_seconds()) if expires else 0
    return {'open':remaining>0,'expires_at':expires,
            'expires_at_iso':expires.replace(tzinfo=ZoneInfo(frappe.utils.get_system_timezone())).isoformat() if expires else None,
            'remaining_seconds':remaining}


def accepts_text(source, channel) -> bool:
    """Whether the channel takes a free text to this person now: they wrote, and its reply window, if it has one, is open."""
    from relay_core.channels import channel as channel_type
    if not source:
        return False
    if not channel_type(channel.channel).features['reply_window_hours']:
        return True
    return status(source.relay_contact,channel.name,source.sender_endpoint)['open']


def open_numbers(channel, numbers):
    """Numbers among these with an open reply window on the channel, by the same rule as status."""
    if not numbers:
        return set()
    now=frappe.utils.now_datetime()
    rows=frappe.get_all('Relay Message',filters={'channel':channel,'direction':'Incoming',
        'sender_endpoint':['in',list(numbers)],'creation':['>',frappe.utils.add_to_date(now,hours=-HOURS)]},
        fields=['sender_endpoint','sent_at','creation'],limit_page_length=0)
    return {row.sender_endpoint for row in rows if expires_at(row)>now}


def require_open(contact, channel, endpoint=None):
    if not status(contact,channel,endpoint)['open']:
        frappe.throw('The WhatsApp reply window is closed. Choose an approved template to continue.')
