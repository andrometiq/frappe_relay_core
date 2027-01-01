"""Several actors on one chat: actor identity, chat claims, the reply guard, change cursors and the MCP audit log.

Claims live in MariaDB (Relay Chat Claim) in the same transaction as the claim holder's pause of the Relay automation
(Relay Contact.automation_paused), so cache clears and Redis restarts never orphan a pause. Redis holds only the
short-lived per-chat mutex and client/idempotency caches."""
from datetime import datetime, timezone
import hashlib
import json
import re
import time

import frappe

from relay_core.mcp_tools.registry import READ, ToolError
from relay_core import locks

CLAIM_DOCTYPE = 'Relay Chat Claim'
CLAIM_FIELDS = ['relay_contact', 'claimed_by_user', 'client_name', 'until_epoch', 'paused_generation', 'ai_paused', 'ai_note']
CLIENT = 'relay-mcp-client:'
CLIENT_SECONDS = 30 * 86400
SENT = 'relay-mcp-sent:'
SENT_SECONDS = 86400
SAVED = 'relay-mcp-saved:'
LOCK_SECONDS = 120
AUTOMATIC = ('automation_run', 'flow_run', 'handoff_notice', 'campaign_poll')
SUBJECT = 'MCP '
MAX_CLAIM_MINUTES = 30
CONTACT_ID = re.compile(r'^RELAY-CON-[0-9]{10}$')


def remember_client(info):
    """The clientInfo name of initialize, kept per API user; one user is one agent."""
    name = info.get('name') if isinstance(info, dict) else None
    if isinstance(name, str) and name.isprintable() and 0 < len(name) <= 80:
        frappe.cache.set_value(CLIENT + frappe.session.user, name, expires_in_sec=CLIENT_SECONDS)


def client_name():
    return frappe.cache.get_value(CLIENT + frappe.session.user) or ''


def run(entry, arguments):
    """A write or send under the chat's claim and reply guard, then one audit row."""
    arguments = dict(arguments)
    after = arguments.pop('after_message', None)
    if entry.once and arguments.get('request_key'):
        return run_once(entry, arguments)
    contact = chat_of(arguments, after) if entry.chat else None
    if not contact:
        value = entry.handler(**arguments)
        audit(entry, arguments, value, None)
        return value
    sent_key = SENT + frappe.session.user + ':' + str(arguments.get('request_key') or arguments.get('message'))
    with chat_lock(contact):
        frappe.db.commit()  # A fresh snapshot sees the send another agent committed while we waited.
        if not frappe.cache.get_value(sent_key):  # A repeat of our own send only returns its first result.
            require_unclaimed(contact)
            if after:
                require_unchanged(contact, after)
        value = entry.handler(**arguments)
        audit(entry, arguments, value, contact)
        frappe.db.commit()  # Before the lock is released, so the next sender's guard sees this send.
        frappe.cache.set_value(sent_key, 1, expires_in_sec=SENT_SECONDS)
    if isinstance(value, dict):
        value = dict(value, sent_by=frappe.session.user, via='mcp', client=client_name(), **next_step(value.get('status')))
    return value


# A send that the Core took but that is not with the customer: the status alone reads like a success.
SEND_STEPS = {
    'Rejected': 'NOT SENT. Tell the user. Read the chat again, then send with a new request_key or use send_retry.',
    'Failed': 'NOT SENT. Tell the user. Read the chat again, then send with a new request_key or use send_retry.',
    'Uncertain': 'It is not known if this was sent. Repeat the same call with the same request_key; it never sends twice.',
    'Dispatching': 'Still being sent. Check later with send_status and this action.',
    'Queued': 'Waiting to be sent. Check later with send_status and this action.',
}


def next_step(status) -> dict:
    return {'next_step': SEND_STEPS[status]} if status in SEND_STEPS else {}


def run_once(entry, arguments):
    """A write with the agent's request_key: a repeat of the key within a day returns the first result, never a second record."""
    key = f'{SAVED}{frappe.session.user}:{entry.name}:{arguments["request_key"]}'
    digest = hashlib.sha256(json.dumps(arguments, sort_keys=True, default=str).encode()).hexdigest()
    with locks.lock(key, timeout=LOCK_SECONDS, blocking_timeout=LOCK_SECONDS):
        saved = frappe.cache.get_value(key)
        if saved:
            if saved['arguments'] != digest:
                raise ToolError('Request key already belongs to different content; use a new request_key')
            return saved['value']
        value = entry.handler(**arguments)
        audit(entry, arguments, value, None)
        frappe.db.commit()  # Before the key is kept, so a repeat never returns a record that was rolled back.
        frappe.cache.set_value(key, {'arguments': digest, 'value': value}, expires_in_sec=SENT_SECONDS)
    return value


def chat_lock(contact):
    """One sender at a time per chat, across web workers, for the guard check and the send."""
    return locks.lock('relay-mcp-chat:' + contact, timeout=LOCK_SECONDS, blocking_timeout=LOCK_SECONDS)


def chat_of(arguments, after=None):
    """The Relay Contact a send goes to, after the user's read check, or None when the tool names no chat."""
    from relay_core.permissions import readable_contact
    message, given = arguments.get('message'), arguments.get('contact')
    contact = frappe.db.get_value('Relay Message', message, 'relay_contact') if message else None
    if not contact and isinstance(given, str):
        contact = given if CONTACT_ID.match(given) else frappe.db.get_value('Relay Contact', {'contact': given}, 'name')
    address = None if contact else address_of(arguments)
    if address:
        contact = frappe.db.get_value('Relay Contact Endpoint', {'endpoint': address, 'channel': arguments.get('channel')},
                                      'relay_contact')
    if not contact and after:  # The address has no chat on this channel yet; the agent read the person's other chat.
        contact = frappe.db.get_value('Relay Message', after, 'relay_contact')
    if contact:
        readable_contact(contact)
    return contact


def address_of(arguments):
    """The endpoint a send names itself: a phone number as the send normalizes it, the first email address or a Telegram chat."""
    if number := arguments.get('number'):
        from relay_core.identity import phone_number
        return phone_number(number) or number.lstrip('+')
    if to := arguments.get('to'):
        return to[0].lower()
    return str(arguments['chat_id']) if arguments.get('chat_id') else None


def require_unclaimed(contact):
    claim = active_claim(contact, locked=True)
    if claim and claim['user'] != frappe.session.user:
        raise ToolError(f'Chat claimed by {holder(claim)} until {stamp(claim["until"])}. Read changes_since and try later.')


def require_unchanged(contact, after):
    """Refuse a send when the chat has a message, or a send in flight, newer than the one the agent saw."""
    seen = frappe.db.get_value('Relay Message', after, ['relay_contact', 'creation'], as_dict=True)
    if not seen or seen.relay_contact != contact:
        raise ToolError('after_message must be a message of this chat')
    newer = frappe.get_list('Relay Message', filters={'relay_contact': contact, 'name': ['>', after]},
                            fields=['name', 'direction', 'content'], order_by='name asc', limit_page_length=5)
    if newer:
        summary = '; '.join(f'{row.direction} {row.name}: {(row.content or "")[:80]}' for row in newer)
        raise ToolError(f'Chat changed: {summary}. Read the chat again and pass the newest message as after_message.')
    from relay_core.messaging import actions
    pending = [row for row in actions(contact)['items'] if row['creation'] > seen.creation and row['status'] != 'Rejected']
    if pending:
        raise ToolError(f'Chat changed: a {pending[0]["operation"]} send ({pending[0]["status"]}) started after '
                        f'{after}. Read the chat again.')


def _utc_datetime(epoch):
    """Naive UTC datetime stored in claimed_until for Desk readability alongside exact until_epoch."""
    return datetime.fromtimestamp(float(epoch), timezone.utc).replace(tzinfo=None)


def _row_to_claim(row):
    if not row:
        return None
    claim = {
        'user': row['claimed_by_user'],
        'client': row.get('client_name') or '',
        'until': float(row['until_epoch']),
        'paused_generation': int(row['paused_generation']) if row.get('paused_generation') else None,
        'ai_paused': bool(row.get('ai_paused')),
    }
    if row.get('ai_note'):
        claim['ai_note'] = row['ai_note']
    return claim


def _claim_values(claim):
    return {
        'claimed_by_user': claim['user'],
        'client_name': claim.get('client') or '',
        'claimed_until': _utc_datetime(claim['until']),
        'until_epoch': float(claim['until']),
        'paused_generation': int(claim['paused_generation']) if claim.get('paused_generation') else 0,
        'ai_paused': 1 if claim.get('ai_paused') else 0,
        'ai_note': claim.get('ai_note') or '',
    }


def _save_claim(contact, claim, *, update=False):
    """Upsert the durable Relay Chat Claim row in the current MariaDB transaction without committing."""
    values = _claim_values(claim)
    if update or frappe.db.exists(CLAIM_DOCTYPE, contact):
        frappe.db.set_value(CLAIM_DOCTYPE, contact, values)
    else:
        frappe.get_doc({'doctype': CLAIM_DOCTYPE, 'relay_contact': contact, **values}).insert(ignore_permissions=True)


def read_claim(contact, *, for_update=False):
    """Raw claim dict for one contact from MariaDB, without ending an expired one."""
    kwargs = {'as_dict': True}
    if for_update:
        kwargs['for_update'] = True
    row = frappe.db.get_value(CLAIM_DOCTYPE, contact, CLAIM_FIELDS, **kwargs)
    return _row_to_claim(row)


def claims():
    """Active claims by contact; expired ones are released under their chat locks on the way."""
    rows = frappe.get_all(CLAIM_DOCTYPE, fields=CLAIM_FIELDS) or []
    found = {row['relay_contact']: _row_to_claim(row) for row in rows}
    now = time.time()
    for contact, claim in list(found.items()):
        if claim['until'] <= now:
            release_expired_claim(contact)
            del found[contact]
    return found


def active_claim(contact, *, locked=False):
    """The contact's active claim, or None. Ends an expired claim for this contact only."""
    claim = read_claim(contact)
    if not claim:
        return None
    if claim['until'] <= time.time():
        if locked:
            end_claim(contact, claim)
        else:
            release_expired_claim(contact)
        return None
    return claim


def release_expired_claim(contact, *, commit=True, blocking=True):
    """End one contact's expired claim under its chat lock. Returns True when no active claim remains."""
    lock = locks.lock('relay-mcp-chat:' + contact, timeout=LOCK_SECONDS,
                      blocking_timeout=LOCK_SECONDS if blocking else 0)
    if not lock.acquire(blocking=blocking):
        return False
    try:
        if commit:
            frappe.db.commit()  # A fresh snapshot sees any claim extension or release committed while we waited.
        claim = read_claim(contact, for_update=not commit)
        if not claim:
            return True
        if claim['until'] > time.time():
            return False
        end_claim(contact, claim, commit=commit)
        return True
    finally:
        try:
            lock.release()
        except Exception:
            pass


def reap_expired_claims():
    """Scheduler sweep: end every expired MCP chat claim so automation resumes even in idle chats."""
    now = time.time()
    contacts = frappe.get_all(CLAIM_DOCTYPE, filters={'until_epoch': ['<=', now]}, pluck='relay_contact') or []
    if not contacts:
        return 0
    reaped = 0
    for contact in contacts:
        try:
            if release_expired_claim(contact, commit=True, blocking=False):
                reaped += 1
        except Exception:
            frappe.db.rollback()
            frappe.log_error(title='Relay MCP expired claim reap failed',
                             message=f'Could not reap expired claim for {contact}.')
    return reaped


def holder(claim):
    return claim['user'] + (f' ({claim["client"]})' if claim.get('client') else '')


def stamp(epoch):
    return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(epoch))


def claim_chat(contact, minutes):
    from relay_core.permissions import readable_contact
    readable_contact(contact)
    with chat_lock(contact):
        frappe.db.commit()  # A fresh snapshot sees any claim or takeover committed while we waited.
        current = active_claim(contact, locked=True)
        if current and current['user'] != frappe.session.user:
            raise ToolError(f'Chat claimed by {holder(current)} until {stamp(current["until"])}')
        try:
            claim = dict(current) if current else {'user': frappe.session.user, 'client': client_name(),
                                                   **pause_automation(contact)}
            claim['until'] = time.time() + minutes * 60
            _save_claim(contact, claim, update=bool(current))
            frappe.db.commit()  # Persist automation_paused=1 and the claim row atomically in one transaction.
        except Exception:
            frappe.db.rollback()
            raise
    return public_claim(contact, claim)


def release_chat(contact):
    from relay_core.permissions import readable_contact
    readable_contact(contact)
    with chat_lock(contact):
        frappe.db.commit()  # A fresh snapshot sees any claim or takeover committed while we waited.
        claim = active_claim(contact, locked=True)
        if not claim:
            return {'contact': contact, 'released': False}
        if claim['user'] != frappe.session.user:
            raise ToolError(f'Only {holder(claim)} can release this claim before {stamp(claim["until"])}')
        end_claim(contact, claim)
    return {'contact': contact, 'released': True}


def pause_automation(contact):
    """Pause the Relay automation and AI for the claim through the staff takeover. Returns what to undo later."""
    if frappe.db.get_value('Relay Contact', contact, 'automation_paused'):
        return {'paused_generation': None, 'ai_paused': True}
    from relay_core.automation.service import takeover
    from relay_core.mcp_tools.registry import core_message
    try:
        return {'paused_generation': takeover(contact, 1)['generation'], 'ai_paused': True}
    except frappe.PermissionError as error:
        return {'paused_generation': None, 'ai_paused': False, 'ai_note': core_message(error) or 'automation pause not permitted'}


def end_claim(contact, claim, *, commit=True):
    """Resume automation when nobody changed the takeover since the claim paused it, and delete the claim row atomically."""
    if claim.get('paused_generation'):
        generation = frappe.db.get_value('Relay Contact', contact, 'automation_generation')
        if int(generation or 0) == int(claim['paused_generation']):
            from relay_core.automation.service import takeover
            actor = frappe.session.user
            try:
                frappe.set_user(claim['user'])  # The resume undoes that user's own pause, under that user's rights.
                takeover(contact, 0)
            except frappe.PermissionError:
                frappe.log_error(title='Relay MCP claim could not resume automation')
            finally:
                frappe.set_user(actor)
    frappe.db.delete(CLAIM_DOCTYPE, {'name': contact})
    if commit:
        frappe.db.commit()


def public_claim(contact, claim):
    return {'contact': contact, 'claimed_by': holder(claim), 'until': stamp(claim['until']), 'ai_paused': claim['ai_paused'],
            **({'ai_note': claim['ai_note']} if claim.get('ai_note') else {})}


def audit(entry, arguments, value, contact):
    """One Activity Log row per MCP write or send: actor, client, tool, chat and response time."""
    if entry.safety == READ:
        return
    given = arguments.get('contact')
    contact = contact or (given if isinstance(given, str) and CONTACT_ID.match(given) else None)
    result = value if isinstance(value, dict) else {}
    action = result.get('action') or (frappe.db.get_value('Relay Message Action', {'outbound_message': result['message']}, 'name')
                                      if result.get('message') else None)
    details = {'tool': entry.name, 'client': client_name(), 'request_key': arguments.get('request_key'),
               'message': result.get('message') or result.get('outbound_message'), 'response_seconds': response_seconds(contact)}
    frappe.get_doc({'doctype': 'Activity Log', 'subject': SUBJECT + entry.name, 'status': 'Success', 'user': frappe.session.user,
                    'reference_doctype': 'Relay Contact' if contact else None, 'reference_name': contact,
                    'link_doctype': 'Relay Message Action' if action else None, 'link_name': action,
                    'content': json.dumps(details, default=str)}).insert(ignore_permissions=True)


def response_seconds(contact):
    """Seconds since the customer's newest message in the chat, for reply-time analytics."""
    if not contact:
        return None
    rows = frappe.get_list('Relay Message', filters={'relay_contact': contact, 'direction': 'Incoming'}, fields=['creation'],
                           order_by='name desc', limit_page_length=1)
    return int((frappe.utils.now_datetime() - rows[0].creation).total_seconds()) if rows else None


def actors(messages):
    """Who sent each outgoing message: {name: {sent_by, via, client}}; via is mcp, automation, staff or system."""
    names = [row['name'] for row in messages if row.get('direction') == 'Outgoing']
    if not names:
        return {}
    sends = frappe.get_all('Relay Message Action', filters={'outbound_message': ['in', names]},
                           fields=['name', 'outbound_message', 'owner', 'payload'])
    logged = {row.link_name: json.loads(row.content or '{}').get('client', '') for row in frappe.get_all(
        'Activity Log', filters={'link_doctype': 'Relay Message Action', 'link_name': ['in', [row.name for row in sends]]},
        fields=['link_name', 'content'])} if sends else {}
    found = {row.outbound_message: row for row in sends}
    return {name: describe(found.get(name), logged) for name in names}


def describe(send, logged):
    if not send:
        return {'sent_by': None, 'via': 'system'}
    if send.name in logged:
        return {'sent_by': send.owner, 'via': 'mcp', 'client': logged[send.name]}
    return {'sent_by': send.owner, 'via': 'automation' if send.owner in ('Administrator', 'Guest') or is_automatic(send) else 'staff'}


def is_automatic(send):
    """The Relay AI and flows send as a user of their own; the payload of the send names their run."""
    payload = json.loads(send.get('payload') or '{}')
    return any(payload.get(mark) for mark in AUTOMATIC)


def with_actors(rows):
    found = actors(rows)
    return [dict(row, **found.get(row.get('name'), {})) for row in rows]
