"""Relay Chat conditions that the inbox and the ticket dashboard share, so both count the same chats."""
import frappe
from pypika.functions import Coalesce
from pypika.terms import Criterion, ExistsCriterion

from relay_core.relay_chats import CHAT, CONTACT

REPLY_FILTERS = (None, '', 'needed', 'waiting')


def last_message_is(direction):
    chat = frappe.qb.DocType(CHAT)
    message = frappe.qb.DocType('Relay Message')
    return ExistsCriterion(
        frappe.qb.from_(message).select(1)
        .where((message.name == chat.last_message) & (message.direction == direction))
    )


def needs_reply():
    """The chat's last message is incoming, so nobody has answered it yet."""
    return last_message_is('Incoming')


def waiting():
    """The chat's last message is outgoing and it has an open staff ticket that the user reads: its record's ticket, or
    for a chat without a record a ticket without a record whose first message is from that contact."""
    chat, ticket = frappe.qb.DocType(CHAT), frappe.qb.DocType('Relay Ticket')
    link, message = frappe.qb.DocType('Relay Ticket Message'), frappe.qb.DocType('Relay Message')
    record = ExistsCriterion(open_tickets(ticket.name).where(ticket.business_doctype == chat.business_doctype)
                             .where(ticket.business_name == chat.business_name))
    contact = ExistsCriterion(
        open_tickets(ticket.name)
        .join(link).on((link.parent == ticket.name) & (link.parenttype == 'Relay Ticket') & (link.idx == 1))
        .join(message).on(message.name == link.message)
        .where((message.relay_contact == chat.business_name) & (Coalesce(ticket.business_name, '') == ''))
    )
    has_ticket = ((chat.business_doctype != CONTACT) & record) | ((chat.business_doctype == CONTACT) & contact)
    return Criterion.all([last_message_is('Outgoing'), has_ticket])


def open_tickets(column):
    """`column` of the staff tickets in an Open status that the user may read; AI-owned episodes, which STAFF_TICKETS
    hides, are left out."""
    from relay_core import tickets
    ticket = frappe.qb.DocType('Relay Ticket')
    if frappe is tickets.frappe:
        statuses = tickets._status_names('Open') or ['']
    else:
        statuses = frappe.get_all('Relay Ticket Status', filters={'state': 'Open'}, pluck='name', order_by='') or ['']
    return (frappe.qb.get_query('Relay Ticket', fields=[column], ignore_permissions=False, order_by='')
            .where(ticket.ticket_status.isin(statuses))
            .where((ticket.ai_disabled == 1) | (Coalesce(ticket.active_scope_key, '') == '')))


def reply_condition(reply):
    """The condition of an inbox `reply` filter, or None for no filter."""
    if reply not in REPLY_FILTERS:
        frappe.throw('Invalid conversation filter')
    return {'needed': needs_reply, 'waiting': waiting}.get(reply or '', lambda: None)()
