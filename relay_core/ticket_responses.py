"""Give a response to a ticket's customer on the ticket's own chat and channel, without opening the chat."""
import hashlib
import frappe
from relay_core import messaging, service_window
from relay_core.api import validate_reference
from relay_core.inbound import retry_callback
from relay_core.permissions import require_access

KINDS = ('text', 'template')
SEEN_SECONDS = 86400


def ticket_chat(name):
    """(ticket, source message, channel) after the ticket write check and the checks of a chat send.

    The source is the newest linked customer message, else the newest linked message."""
    require_access()
    validate_reference(name, 'TKT')
    ticket = frappe.get_doc('Relay Ticket', name)
    ticket.check_permission('write')
    linked = [row.message for row in ticket.messages]
    rows = frappe.get_all('Relay Message', filters={'name': ['in', linked]}, fields=['name', 'direction'],
                          order_by='creation desc', limit_page_length=0) if linked else []
    newest = next((row.name for row in rows if row.direction == 'Incoming'), rows[0].name if rows else None)
    if not newest:
        frappe.throw('This ticket has no chat to respond on')
    source, channel, _ = messaging.readable_source(newest)
    return ticket, source, channel


def kinds(channel, window):
    """What the chat's channel takes now: a text while its reply window is open, and its approved templates."""
    return (['text'] if window['open'] else []) + (['template'] if features(channel)['templates'] else [])


def features(channel):
    from relay_core.channels import channel as channel_type
    return channel_type(channel.channel).features


@frappe.whitelist(methods=['GET'])
def options(name):
    """The chat a response goes to, its reply window and the kinds of response it allows now."""
    from relay_core.tickets import customer_text
    _, source, channel = ticket_chat(name)
    window = (service_window.status(source.relay_contact, channel.name, source.sender_endpoint)
              if features(channel)['reply_window_hours'] else {'open': True})
    return {'provider': channel.channel, 'channel': channel.name, 'label': channel.label or channel.title,
            'window': window, 'window_hours': features(channel)['reply_window_hours'], 'kinds': kinds(channel, window),
            'customer_message': customer_text(source.content) if source.direction == 'Incoming' else ''}


@frappe.whitelist(methods=['POST'])
@retry_callback  # The request key finds a message that is already on its way.
def send(name, kind, data, request_key):
    """Send through the chat's own send, link the sent message to the ticket and note the response on it.

    A repeated request key returns the first send and adds nothing."""
    ticket, source, channel = ticket_chat(name)
    data = messaging.object_value(data)
    if kind not in kinds(channel, {'open': True}):
        frappe.throw('Choose a text, or an approved template on a channel that has templates')
    if kind == 'template':
        result = send_template(source, channel, data, request_key)
        label = 'template ' + data['name']
    else:
        result = send_text(source, channel, data, request_key)
        label = 'text'
    if result.get('message'):
        record(ticket.name, result['message'], label)
    return result


def send_text(source, channel, data, request_key):
    if set(data) != {'text'}:
        frappe.throw('Write the response text')
    if channel.channel != 'Email':
        return messaging.send(source.name, 'text', data, request_key, quote=0)
    from relay_core.email import send as send_email
    return send_email([source.sender_endpoint], reply_subject(source), data['text'], request_key=request_key,
                      message=source.name)


def reply_subject(source):
    context = messaging.object_value(source.provider_context or {})
    content = messaging.object_value(source.message_data or {})
    subject = (content.get('email') or content).get('subject') or context.get('subject') or ''
    return subject if subject.lower().startswith('re:') else 'Re: ' + subject


def send_template(source, channel, data, request_key):
    """An approved template of the chat's number, open window or not, through the conversation start send."""
    from relay_core import conversation_start
    from relay_core.whatsapp_templates import definition
    name, language = data.get('name'), data.get('language')
    found = definition(name, language, channel.name) if isinstance(name, str) and isinstance(language, str) else None
    if not found or str(found.get('status') or '').upper() != 'APPROVED':
        frappe.throw('Choose an approved template')
    key = hashlib.sha256((channel.name + ':' + source.sender_endpoint).encode()).hexdigest()
    endpoint = frappe.db.get_value('Relay Contact Endpoint', {'endpoint_key': key, 'verified': 1,
                                   'relay_contact': source.relay_contact}, 'name')
    if not endpoint:
        frappe.throw('Conversation binding is missing or revoked', frappe.PermissionError)
    return conversation_start.send(source.relay_contact, endpoint, 'template', data, request_key,
                                   source.get('business_doctype'), source.get('business_name'))


@retry_callback  # The message is sent and committed; only this note starts again.
def record(name, message, label):
    """Link the sent message to the ticket as its other messages are linked, and add a ticket comment once.

    A ticket that cannot take the link (a full legacy ticket or a changed scope) still gets the comment."""
    from relay_core.ticket_tags import insert_comment
    seen = 'relay-ticket-response:' + name + ':' + message
    ticket = frappe.get_doc('Relay Ticket', name, for_update=True)
    if frappe.cache.get_value(seen) or message in {row.message for row in ticket.messages}:
        return
    if ticket.get('conversation_key') or len(ticket.messages) < 50:
        frappe.db.savepoint('ticket_response')
        try:
            ticket.append('messages', {'message': message})
            ticket.save()
        except (frappe.ValidationError, frappe.PermissionError):
            frappe.db.rollback(save_point='ticket_response')
            frappe.clear_messages()
    content = frappe.db.get_value('Relay Message', message, 'content') or ''
    insert_comment(name, ('Responded via ' + label + '\n' + content)[:4000], [])
    frappe.db.commit()
    frappe.cache.set_value(seen, 1, expires_in_sec=SEEN_SECONDS)
