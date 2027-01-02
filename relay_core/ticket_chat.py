"""The chat behind a ticket: its messages since the ticket's first one, who waits for an answer, and the customer who
writes again after the ticket was closed. A ticket's chat is the contact and channel of its first linked message, so the
answers show in the ticket without being linked to it.

A chat can have several tickets, one for each problem. A message that only other tickets link is theirs. A message that no
ticket links is everybody's: every open ticket of the chat shows it and waits for its answer, and any answer in the chat
answers it. An answer that no ticket links answers all tickets of the chat.

What the AI writes does not settle a ticket: we still owe what it promised, until a person answers. Only when the AI asked
the customer something that we need to go on, its answer counts too (`waiting_for`)."""
import frappe
from relay_core import ticket_settings
from relay_core.permissions import require_access

PAGE = 100
REPLIES = ('needed', 'waiting')
# A system note or a reaction asks for no answer.
NO_ANSWER_TYPES = ('system', 'reaction')
REOPEN_REASON = 'Customer wrote again'
# How long the AI has to decide about a message after the closing.
AI_MINUTES = 5


@frappe.whitelist(methods=['GET'])
def read(name):
    """What happened on a ticket, oldest first: the messages of its chat and who changed its status or owner.

    `waiting_since` is the time of the customer's first unanswered message on an open ticket. `more` says that the chat
    has older messages than the newest PAGE. A closed ticket shows the chat up to its closing. `other_tickets` are the other open
    tickets of the chat; while there are any, a customer message that no ticket links is `unmatched`."""
    from relay_core.api import validate_reference
    require_access()
    validate_reference(name, 'TKT')
    ticket = frappe.get_doc('Relay Ticket', name)
    ticket.check_permission('read')
    changes = history(name)
    closed = ticket_settings.is_closed(ticket)
    rows, more = messages(ticket, closed_at(ticket, changes) if closed else None)
    others = [] if closed else other_open(ticket)
    linked = linked_anywhere([row['message'] for row in rows]) if others else set()
    for row in rows:
        row['unmatched'] = bool(others) and row['direction'] == 'Incoming' and row['message'] not in linked
    return {'messages': rows, 'more': more, 'history': changes, 'other_tickets': readable(others),
            'waiting_since': None if closed else open_chats([name]).get(name)}


def other_open(ticket):
    """The names of the other open tickets of the ticket's chat; the AI's own record of a conversation is none."""
    if not ticket.messages:
        return []
    first = frappe.db.get_value('Relay Message', ticket.messages[0].message, ['relay_contact', 'channel'], as_dict=True)
    return [row.name for row in open_tickets(first.relay_contact, first.channel, ticket.get('business_name')) if row.name != ticket.name]


def open_tickets(contact, channel, record=None):
    """The open staff tickets of a chat, oldest first."""
    from relay_core.tickets import _status_names
    return frappe.db.sql(f"""SELECT DISTINCT t.name, t.creation FROM `tabRelay Message` f
        JOIN `tabRelay Ticket Message` l ON l.message=f.name AND l.parenttype='Relay Ticket' AND l.idx=1
        JOIN `tabRelay Ticket` t ON t.name=l.parent
        WHERE f.relay_contact=%(contact)s AND f.channel=%(channel)s AND t.ticket_status IN %(open)s
            AND {staff_ticket('t')}
            AND (%(record)s='' OR COALESCE(t.business_name, '') IN ('', %(record)s))
        ORDER BY t.creation, t.name""", {'open': tuple(_status_names('Open')) or ('',), 'contact': contact, 'channel': channel,
                                         'record': record or ''}, as_dict=True)


def readable(names):
    return frappe.get_list('Relay Ticket', filters={'name': ['in', names]}, fields=['name', 'subject', 'ticket_status'],
                           order_by='creation asc', limit_page_length=0) if names else []


def staff_ticket(alias):
    """SQL: the ticket is staff work, not the AI's own record of a conversation, which staff do not see."""
    return f"({alias}.ai_disabled=1 OR COALESCE({alias}.active_scope_key, '')='')"


def linked_anywhere(names):
    """Which of the messages some staff ticket links."""
    return set(frappe.db.sql(f"""SELECT DISTINCT l.message FROM `tabRelay Ticket Message` l JOIN `tabRelay Ticket` t ON t.name=l.parent
        WHERE l.parenttype='Relay Ticket' AND l.message IN %(names)s AND {staff_ticket('t')}""", {'names': tuple(names) or ('',)}, pluck=True))


def of_other_tickets(ticket, contact, channel):
    """The messages of the chat that other staff tickets link and this one does not."""
    return frappe.db.sql(f"""SELECT DISTINCT l.message FROM `tabRelay Ticket Message` l JOIN `tabRelay Message` m ON m.name=l.message
        JOIN `tabRelay Ticket` t ON t.name=l.parent
        WHERE l.parenttype='Relay Ticket' AND {staff_ticket('t')} AND l.parent<>%(ticket)s AND m.relay_contact=%(contact)s AND m.channel=%(channel)s
            AND NOT EXISTS (SELECT 1 FROM `tabRelay Ticket Message` own WHERE own.message=m.name AND own.parent=%(ticket)s)""",
                         {'ticket': ticket.name, 'contact': contact, 'channel': channel}, pluck=True)


def messages(ticket, until=None):
    """(rows, more): the newest PAGE messages of the ticket that the user may read, oldest first. A message of another
    business record or of another ticket is not the ticket's."""
    from pypika import Order
    from pypika.functions import Coalesce
    from relay_core.tickets import customer_text
    from relay_core.timeline import timeline_time
    if not ticket.messages:
        return [], False
    message, time = frappe.qb.DocType('Relay Message'), timeline_time()
    linked = [row.message for row in ticket.messages]
    first = frappe.db.get_value('Relay Message', linked[0], ['relay_contact', 'channel', 'sent_at', 'creation'], as_dict=True)
    later = time >= (first.sent_at or first.creation)
    others = of_other_tickets(ticket, first.relay_contact, first.channel)
    if others:
        later = later & message.name.notin(others)
    if until:
        later = later & (time <= until)
    if ticket.get('business_name'):
        later = later & ((Coalesce(message.business_name, '') == '')
                         | ((message.business_doctype == ticket.business_doctype) & (message.business_name == ticket.business_name)))
    query = frappe.qb.get_query('Relay Message', filters={'relay_contact': first.relay_contact, 'channel': first.channel},
                                fields=['name', 'direction', 'content', 'sent_at', 'creation', 'status', 'message_type'],
                                ignore_permissions=False, order_by='', limit=PAGE + 1).where(message.name.isin(linked) | later)
    rows = query.orderby(time, order=Order.desc).orderby(message.name, order=Order.desc).run(as_dict=True)
    page = rows[:PAGE][::-1]
    senders = sent_by([row.name for row in page if row.direction == 'Outgoing'])
    return [{'message': row.name, 'direction': row.direction, 'content': customer_text(row.content), 'creation': row.sent_at or row.creation,
             'status': row.status, 'message_type': row.message_type,
             **senders.get(row.name, {'author': None, 'author_name': ''})} for row in page], len(rows) > PAGE


def sent_by(names):
    """{message: its `author` and `author_name`} of outgoing messages, named as in the chat: what a flow, a campaign or the AI
    sent is Automation, also when it runs as a person. Administrator is Relay itself and gets no name."""
    from relay_core.message_display import origins
    found = {}
    for name, origin in (origins(names) if names else {}).items():
        user = None if origin['automatic'] or origin['user'] == 'Administrator' else origin['user']
        found[name] = {'author': user, 'author_name': 'Automation' if origin['automatic'] else person(user)}
    return found


def person(user):
    return frappe.utils.get_fullname(user) if user else ''


def history(name):
    """The newest status and owner changes of a ticket, oldest first, from its change log."""
    changes = []
    for version in frappe.get_all('Version', filters={'ref_doctype': 'Relay Ticket', 'docname': name}, fields=['owner', 'creation', 'data'],
                                  or_filters=[['data', 'like', '%"ticket_status"%'], ['data', 'like', '%"assigned_to"%']],
                                  order_by='creation desc', limit_page_length=PAGE):
        data = frappe.parse_json(version.data) or {}
        reason = (data.get('updater_reference') or {}).get('label') or ''
        for field, old, new in [change[:3] for change in data.get('changed') or []]:
            if field in ('ticket_status', 'assigned_to'):
                label = person if field == 'assigned_to' else lambda value: value or ''
                changes.append({'field': field, 'old': label(old), 'new': label(new), 'by': '' if reason else version.owner,
                                'by_name': '' if reason else person(version.owner), 'reason': reason, 'creation': version.creation})
    return changes[::-1]


def closed_at(ticket, changes):
    """When a closed ticket was closed; without a change log, its last change."""
    return next((row['creation'] for row in reversed(changes) if row['field'] == 'ticket_status'), ticket.modified)


def open_chats(names=None):
    """{ticket: time of the customer's first unanswered message, or None} of the readable open tickets with a chat.

    `names` limits the tickets. An answer is a later outgoing message of a person that did not fail; what a flow or a campaign
    sends by itself answers nobody. An answer of the AI counts for a message that no ticket links, and for a ticket that
    waits for the customer. A customer's answer that a flow took asks for none, unless it is linked to the ticket,
    as the one that handed the chat over is. A message or an answer of another ticket of the chat does not count."""
    from relay_core.ticket_dashboard import permitted_tickets
    from relay_core.tickets import _status_names
    from relay_core.timeline import index_hint, timeline_sql
    if names is not None and not names:
        return {}
    values = {'open': tuple(_status_names('Open')) or ('',), 'quiet': NO_ANSWER_TYPES}
    if names is not None:
        values['names'] = tuple(names)
    chat_index = index_hint('relay_channel_time')
    in_chat = lambda message, chat: f'{message}.relay_contact={chat}.relay_contact AND {message}.channel={chat}.channel'
    linked = lambda message: f"""(SELECT 1 FROM `tabRelay Ticket Message` x WHERE x.message={message}
        AND x.parenttype='Relay Ticket' AND x.parent=chat.name LIMIT 1)"""
    linked_by_another = lambda message: f"""(SELECT 1 FROM `tabRelay Ticket Message` x JOIN `tabRelay Ticket` r ON r.name=x.parent
        WHERE x.message={message} AND x.parenttype='Relay Ticket' AND x.parent<>chat.name AND {staff_ticket('r')} LIMIT 1)"""
    of_another = lambda message: f"({linked_by_another(message)} IS NOT NULL AND {linked(message)} IS NULL)"
    settles = lambda message: f"(COALESCE({message}.by_ai, 0)=0 OR COALESCE(chat.waiting_for, '')='customer')"
    answer = lambda field, chat, also='': f"""(SELECT {field} FROM `tabRelay Message` o{chat_index}
        WHERE {in_chat('o', chat)} AND o.direction='Outgoing' AND o.automatic=0 AND COALESCE(o.status, '')<>'Failed'
            AND NOT EXISTS (SELECT 1 FROM `tabRelay Campaign Recipient` c WHERE c.provider_id=o.provider_id AND o.provider_id<>'') {also}
        ORDER BY {timeline_sql('o')} DESC LIMIT 1)"""
    time = timeline_sql('k')
    # DISTINCT keeps `chat` and `state` tables of their own, so each lookup runs once. `answered` is the last answer to the
    # ticket, `chat_answered` the last one in the chat, which also answers a message that no ticket links. They differ only
    # when the last one belongs to another ticket or is the AI's, so only then the chat is searched again. A chat with nothing
    # newer than the answer is not read. `k` reads only the index: MariaDB cannot use the time in it before it loads a row, and
    # a long chat would load them all.
    rows = frappe.db.sql(f"""WITH chat AS (SELECT DISTINCT t.name, t.waiting_for, f.relay_contact, f.channel, {timeline_sql('f')} AS start,
                (SELECT {timeline_sql('n')} FROM `tabRelay Message` n{chat_index} WHERE {in_chat('n', 'f')}
                    ORDER BY {timeline_sql('n')} DESC LIMIT 1) AS newest,
                {answer('o.name', 'f')} AS last_answer
            FROM `tabRelay Ticket` t
            JOIN `tabRelay Ticket Message` l ON l.parent=t.name AND l.parenttype='Relay Ticket' AND l.idx=1
            JOIN `tabRelay Message` f ON f.name=l.message
            WHERE t.ticket_status IN %(open)s {'AND t.name IN %(names)s' if names is not None else ''}
                AND t.name IN ({permitted_tickets(values)})),
        state AS (SELECT DISTINCT chat.*, {timeline_sql('a')} AS chat_answered,
                CASE WHEN chat.last_answer IS NOT NULL AND (NOT {settles('a')} OR {of_another('chat.last_answer')}) THEN {answer(
                    timeline_sql('o'), 'chat', f"AND {timeline_sql('o')}>=chat.start AND {settles('o')} AND NOT {of_another('o.name')}")}
                    ELSE {timeline_sql('a')} END AS answered
            FROM chat LEFT JOIN `tabRelay Message` a ON a.name=chat.last_answer)
        SELECT chat.name, CASE WHEN chat.answered IS NULL OR chat.newest>chat.answered THEN
            (SELECT {time} FROM `tabRelay Message` k{chat_index} JOIN `tabRelay Message` m ON m.name=k.name
                WHERE {in_chat('k', 'chat')} AND {time}>=chat.start AND (chat.answered IS NULL OR {time}>chat.answered)
                    AND m.direction='Incoming' AND COALESCE(m.message_type, '') NOT IN %(quiet)s
                    AND ({linked('m.name')} IS NOT NULL
                        OR (chat.chat_answered IS NULL OR {time}>chat.chat_answered) AND {linked_by_another('m.name')} IS NULL
                            AND (SELECT 1 FROM `tabRelay Flow Event` e WHERE e.message=m.name AND e.input_applied=1 LIMIT 1) IS NULL)
                ORDER BY {time} LIMIT 1)
            END AS since FROM state chat""", values, as_dict=True)
    return {row.name: row.since for row in rows}


def by_reply(reply):
    """The open tickets that wait for the team ('needed'), longest first, or for the customer ('waiting')."""
    if reply not in REPLIES:
        frappe.throw('Invalid ticket filter')
    chats = open_chats()
    if reply == 'waiting':
        return [name for name, since in chats.items() if not since]
    return sorted((name for name, since in chats.items() if since), key=lambda name: (chats[name], name))


def add_reply_state(rows):
    """Put `reply` and `waiting_since` on list rows; a closed ticket or one without a chat has neither."""
    chats = open_chats([row.name for row in rows])
    for row in rows:
        since = chats.get(row.name)
        row['reply'] = ('needed' if since else 'waiting') if row.name in chats else ''
        row['waiting_since'] = since


def on_message(doc, method=None):
    """A customer who writes again shortly after the closing opens the ticket again. The inbound message never fails for it."""
    frappe.db.savepoint('ticket_reopen')
    try:
        if is_answer(doc):
            reopen(doc)
    except frappe.QueryDeadlockError:
        raise  # The whole transaction is gone; the worker retries it.
    except Exception:
        frappe.db.rollback(save_point='ticket_reopen')
        frappe.log_error(title='Ticket was not opened again', message=frappe.get_traceback())


def is_answer(doc):
    """A live message of one customer: no import, group, reaction, opt-out word or poll tap."""
    from relay_core.ai.hand_over import is_customer_turn, is_group
    if not is_customer_turn(doc) or doc.get('legacy_triage') or not doc.get('relay_contact') or is_group(doc):
        return False
    from relay_core import automatic_texts, campaign_polls, opt_out
    return not opt_out.is_keyword(doc) and not campaign_polls.claims(doc) and not automatic_texts.is_automatic(doc)


def answers_flow(doc):
    """Whether the message is the answer a campaign's flow waits for: a tap, or a text its current step accepts. Any other
    text is for the team, also while the flow waits."""
    from relay_core.campaign_flows import claim
    from relay_core.flows.campaign_runs import RUN, as_object
    from relay_core.flows.contracts import parse_input
    from relay_core.flows.service import input_value, run_nodes
    found = claim(doc)
    if not found:
        return False
    if as_object(doc.get('message_data')).get('selection_type') or as_object(doc.get('message_data')).get('selection_id'):
        return True
    run = frappe.db.get_value(RUN, found.run, ['status', 'step', 'version', 'campaign'], as_dict=True)
    if not run or run.status != 'Waiting':
        return False
    node = run_nodes(run, frappe.db.get_value('Relay Flow Version', run.version, ['nodes'], as_dict=True))[run.step]
    try:
        parse_input(node, input_value(doc, node), {'message_type': doc.message_type, 'name': doc.name})
    except ValueError:
        return False
    return True


def reopen(doc):
    """Open the chat's last closed ticket when it was closed within the reopen days and no other ticket is open."""
    days = ticket_settings.reopen_days()
    if not days:
        return None
    since = frappe.utils.add_days(frappe.utils.now_datetime(), -days)
    rows = chat_tickets(doc, since)
    if not rows or any(not ticket_settings.is_closed(row) for row in rows):
        return None
    if answers_flow(doc):
        return None
    from relay_core.ai import hand_over
    if hand_over.handles_safely(doc):
        leave_to_ai(rows[0].name, doc.name)  # It opens the ticket again only when the message is about the same problem.
        return None
    ticket = frappe.get_doc('Relay Ticket', rows[0].name, for_update=True)
    from relay_core import ai_features
    if not ticket_settings.is_closed(ticket) or ticket.get('conversation_key') and ai_features.is_enabled():
        return None  # The AI opens its own episode for the new message.
    if not may_open_again(ticket):
        return None
    return open_again(ticket, doc.name)


def leave_to_ai(ticket, message):
    """Remember the first message that the AI has to decide about. `recover` opens the ticket when nothing comes."""
    if not frappe.db.get_value('Relay Ticket', ticket, 'asked_again'):
        frappe.db.set_value('Relay Ticket', ticket, 'asked_again', message, update_modified=False)


def checked(message):
    """The AI looked at the customer's messages up to this one and kept or closed what belongs into tickets."""
    require_access()
    doc = frappe.get_doc('Relay Message', message)
    doc.check_permission('read')
    from relay_core.tickets import contact_tickets
    for row in frappe.get_all('Relay Ticket', filters={'name': ['in', contact_tickets(doc.relay_contact) or ['']], 'asked_again': ['is', 'set']},
                              fields=['name', 'asked_again']):
        if row.asked_again <= doc.name:
            frappe.db.set_value('Relay Ticket', row.name, 'asked_again', None, update_modified=False)
    return {'message': doc.name}


def recover():
    """Every minute: open the closed tickets again whose customer wrote and whose AI stayed silent."""
    before = frappe.utils.add_to_date(frappe.utils.now_datetime(), minutes=-AI_MINUTES)
    for row in frappe.get_all('Relay Ticket', filters={'asked_again': ['is', 'set']}, fields=['name', 'asked_again'], limit_page_length=0):
        message = frappe.db.get_value('Relay Message', row.asked_again, ['name', 'relay_contact', 'channel', 'business_name', 'creation'], as_dict=True)
        if message and message.creation > before:
            continue
        try:
            settle(row.name, message)
            frappe.db.commit()
        except Exception:
            frappe.db.rollback()
            frappe.log_error(title='Ticket was not opened again', message=f'{row.name}\n{frappe.get_traceback()}')


def settle(name, message):
    """Open the ticket for the message unless a person answered it or the chat has an open ticket, which shows it already."""
    ticket = frappe.get_doc('Relay Ticket', name, for_update=True)
    if message and ticket_settings.is_closed(ticket) and may_open_again(ticket) and not person_answered(message) \
            and all(ticket_settings.is_closed(row) for row in chat_tickets(message, message.creation)):
        open_again(ticket, message.name)
    frappe.db.set_value('Relay Ticket', name, 'asked_again', None, update_modified=False)


def person_answered(message):
    return bool(frappe.db.exists('Relay Message', {'relay_contact': message.relay_contact, 'channel': message.channel, 'direction': 'Outgoing',
                                                   'automatic': 0, 'by_ai': 0, 'name': ['>', message.name], 'status': ['!=', 'Failed']}))


def may_open_again(ticket):
    """Whether a closed ticket was closed within the reopen days."""
    days = ticket_settings.reopen_days()
    since = frappe.utils.add_days(frappe.utils.now_datetime(), -days)
    return bool(days) and frappe.utils.get_datetime(closed_at(ticket, history(ticket.name))) >= since


def open_again(ticket, message):
    """Open a closed ticket for a new message of its customer and tell its owner. The caller holds the ticket lock."""
    from relay_core.ticket_tags import notify
    actor = frappe.session.user
    try:
        frappe.set_user('Administrator')
        ticket.ticket_status = ticket_settings.status_of('Open')
        ticket.flags.updater_reference = {'doctype': 'Relay Message', 'docname': message, 'label': REOPEN_REASON}
        ticket.save()
        if ticket.assigned_to:
            notify(ticket, [ticket.assigned_to], 'Alert', 'The customer wrote again, so the ticket is open again')
    finally:
        frappe.set_user(actor)
    return ticket.name


def chat_tickets(doc, since):
    """The open tickets of the message's chat and those changed after `since`, last changed first. A ticket of another
    business record is not the chat's."""
    from relay_core.tickets import _status_names
    return frappe.db.sql("""SELECT t.name, t.ticket_status FROM `tabRelay Message` f
        JOIN `tabRelay Ticket Message` l ON l.message=f.name AND l.parenttype='Relay Ticket' AND l.idx=1
        JOIN `tabRelay Ticket` t ON t.name=l.parent
        WHERE f.relay_contact=%(contact)s AND f.channel=%(channel)s AND (t.ticket_status IN %(open)s OR t.modified>=%(since)s)
            AND (%(record)s='' OR COALESCE(t.business_name, '') IN ('', %(record)s))
        ORDER BY t.modified DESC, t.name DESC""", {
            'open': tuple(_status_names('Open')) or ('',), 'since': since, 'contact': doc.relay_contact, 'channel': doc.channel,
            'record': doc.get('business_name') or ''}, as_dict=True)
