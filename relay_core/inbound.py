"""Durable, authenticated batched callbacks from the site's Relay Hub account."""
import hashlib
import hmac
import json
import random
import re
import time
from contextvars import ContextVar
from functools import wraps
import frappe
from relay_core.settings import value as connection_value
from relay_core.permissions import require_access

# Copied WhatsApp Business app chats arrive in chunks of up to 4 MiB.
MAX_CALLBACK_BYTES = 6 * 1024 * 1024


TRIES = 8  # Of one callback that meets other writes in the database.
callback_write = ContextVar('relay_authenticated_callback', default=False)


def retry_callback(method):
    """Retry the whole ingress transaction, including inline projection.

    MariaDB snapshot conflicts (1020) are QueryDeadlockError too: concurrent
    callbacks can advance tabSeries after our first read, before naming an
    event. Retrying only the insert or a savepoint cannot refresh that snapshot.
    Rollback also discards projection/wake/realtime callbacks from the attempt.
    Use only on ingress or job boundaries, never inside another write transaction.
    """
    @wraps(method)
    def receive(*args, **kwargs):
        for attempt in range(TRIES):
            try:
                return method(*args, **kwargs)
            except frappe.QueryDeadlockError:
                frappe.db.rollback()
                if attempt == TRIES - 1:
                    raise
                time.sleep(random.uniform(.01, .05) * (attempt + 1))  # Apart, or the same callbacks meet again.
    return receive


def insert_event(values, *, inline=False):
    token = callback_write.set(True)
    try:
        doc = frappe.get_doc(dict(values, doctype='Relay Hub Event'))
        doc.flags.relay_inline_projection = inline
        return doc.insert(ignore_permissions=True)
    finally:
        callback_write.reset(token)


def authenticated_payload(raw, timestamp, signature, secret, expected_account):
    if not isinstance(secret, str) or len(secret) < 32:
        raise ValueError('Callback authentication is not configured')
    if len(raw) > MAX_CALLBACK_BYTES:
        raise ValueError('Callback is too large')
    try:
        age = abs(time.time() - int(timestamp))
    except (TypeError, ValueError):
        raise ValueError('Invalid callback timestamp') from None
    if age > 300:
        raise ValueError('Expired callback')
    expected = hmac.new(secret.encode(), str(timestamp).encode() + b'.' + raw, hashlib.sha256).hexdigest()
    if not isinstance(signature, str) or not hmac.compare_digest(signature, expected):
        raise ValueError('Invalid callback signature')
    payload = json.loads(raw)
    if not isinstance(payload, dict) or payload.get('account') != expected_account:
        raise ValueError('Callback account mismatch')
    return payload


def channel_key(*values):
    """The first Hub channel key given, or None; the Hub sends none before multi-channel."""
    from relay_core.channel_sync import KEY
    for value in values:
        if value is None:
            continue
        if not isinstance(value, str) or not KEY.fullmatch(value):
            raise ValueError('Invalid channel key')
        return value
    return None


def validate_callback(raw, timestamp, signature, secret, expected_account):
    payload = authenticated_payload(raw, timestamp, signature, secret, expected_account)
    channel_key(payload.get('channel_key'))
    events = payload.get('events')
    if not isinstance(events, list) or not 1 <= len(events) <= 50:
        raise ValueError('Expected 1 to 50 events')
    for event in events:
        if not isinstance(event, dict) or type(event.get('id')) is not int or not 1 <= event['id'] <= 9223372036854775807 or not isinstance(event.get('payload'), dict):
            raise ValueError('Invalid event')
        channel_key(event.get('channel_key'), event['payload'].get('channel_key'))
    return payload


@frappe.whitelist(methods=['POST'])
@retry_callback
def receive(**_ignored):
    started = time.time_ns()
    projection_ms = 0
    require_access('Relay Hub Event', 'create')
    try:
        payload = validate_callback(
            frappe.request.get_data(), frappe.request.headers.get('X-Relay-Timestamp'),
            frappe.request.headers.get('X-Relay-Signature'), connection_value('relay_callback_secret'),
            connection_value('relay_hub_account'))
    except (ValueError, TypeError):
        frappe.throw('Invalid Relay callback', frappe.PermissionError)
    account = payload['account']
    if not isinstance(account, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,100}', account):
        frappe.throw('Invalid account')
    for event in payload['events']:
        hub_channel = channel_key(event.get('channel_key'), event['payload'].get('channel_key'), payload.get('channel_key'))
        medium = event['payload'].get('channel', 'WhatsApp')
        if medium not in ('WhatsApp', 'Telegram', 'Email'):
            frappe.throw('Unsupported event channel')
        key = (f"{account}:{event['id']}" if medium == 'WhatsApp'
               else f"{account}:{medium}:{event['id']}")
        previous = frappe.db.get_value('Relay Hub Event', {'event_key':key}, 'payload')
        if previous and json.loads(previous) == event['payload']:
            continue  # Existing unsplit events retain their original replay identity.
        for suffix, part in split_payload(event['payload']):
            part_key = key + suffix
            encoded = json.dumps(part, sort_keys=True, separators=(',', ':'))
            existing = frappe.db.get_value('Relay Hub Event', {'event_key': part_key}, ['name', 'payload'], as_dict=True)
            if existing:
                if json.loads(existing.payload) != part:
                    frappe.throw('Conflicting Hub event')
                continue
            doc = insert_event({'event_key':part_key,'account':account,'hub_channel':hub_channel,'hub_event_id':str(event['id']),'payload':encoded},
                inline=len(payload['events']) == 1 and single_text(part) and not waits_behind(part))
            projection_ms += doc.flags.get('relay_projection_ms', 0)
    # Frappe commits successful POST methods before returning the acknowledgement.
    # Per-user notifications avoid broadcasting event contents to all site users.
    frappe.publish_realtime('relay_events_available', {'account': account}, user=frappe.session.user, after_commit=True)
    return {'accepted': len(payload['events']), 'timing': {
        'receive_ms': (time.time_ns() - started) / 1e6, 'inline_projection_ms': projection_ms}}


def single_text(payload):
    """Only one small text message can bypass the projection worker."""
    try:
        if len(json.dumps(payload).encode()) > 16384:
            return False
        if payload.get('channel') in ('Telegram', 'Email'):
            from relay_core.automation.projection import extract_messages
            if 'channel_statuses' in payload or payload.get('direction') != 'inbound':
                return False
            raw = payload.get('payload') or {}
            if payload['channel'] == 'Email' and raw.get('attachments'):
                return False
            rows = extract_messages(payload)
            return len(rows) == 1 and rows[0]['type'] == 'text'
        if payload.get('channel', 'WhatsApp') != 'WhatsApp' or len(payload['entry']) != 1:
            return False
        changes = payload['entry'][0]['changes']
        if len(changes) != 1 or changes[0].get('field', 'messages') != 'messages':
            return False
        value = changes[0]['value']
        if set(value) - {'metadata', 'messaging_product', 'contacts', 'messages'}:
            return False
        messages = value['messages']
        return (len(messages) == 1 and messages[0].get('type') == 'text'
                and isinstance(messages[0]['text']['body'], str))
    except (KeyError, TypeError, AttributeError, ValueError):
        return False


def waits_behind(payload):
    """An earlier message of the same person still waits for the projection worker, such as a tapped button while the
    workers are busy. The text then goes the same way: taken at once it would be read before the tap it follows."""
    from relay_core.automation.projection import STATUS_EVENT_KEYS, whatsapp_sender
    sender = payload.get('sender') or whatsapp_sender(payload['entry'][0]['changes'][0]['value']['messages'][0])
    return bool(sender and frappe.get_all('Relay Hub Event', filters=[['projection_status', '=', 'Pending'], ['payload', 'like', f'%{json.dumps(sender)}%'],
        *(['event_key', 'not like', pattern] for pattern in STATUS_EVENT_KEYS)], order_by='name asc', limit_page_length=1))


ROUTING = {'channel_key', 'to'}  # Optional on every Hub row since multi-channel.


def routing(row):
    channel_key(row.get('channel_key'))
    if 'to' in row and (not isinstance(row['to'], str) or not 1 <= len(row['to']) <= 200 or '\x00' in row['to']):
        raise ValueError('Invalid receiving channel address')


def by_channel(payload, rows):
    """Rows grouped by the channel key of the row, else of the batch, in their order."""
    groups = {}
    for row in rows:
        groups.setdefault(row.get('channel_key') or payload.get('channel_key'), []).append(row)
    return groups


def validate_status_callback(raw, timestamp, signature, secret, expected_account):
    payload = authenticated_payload(raw, timestamp, signature, secret, expected_account)
    if not {'account', 'statuses'} <= set(payload) <= {'account', 'statuses', 'channel_key'}:
        raise ValueError('Invalid status callback fields')
    channel_key(payload.get('channel_key'))
    statuses = payload['statuses']
    if not isinstance(statuses, list) or not 1 <= len(statuses) <= 500:
        raise ValueError('Expected 1 to 500 statuses')
    previous = (0, -1)
    for row in statuses:
        required={'event_id','position','message_id','recipient','status','timestamp'}
        if not isinstance(row, dict) or not required.issubset(row) or set(row)-required-{'participant','recipient_type','error'}-ROUTING:
            raise ValueError('Invalid compact status')
        routing(row)
        if type(row['event_id']) is not int or not 1 <= row['event_id'] <= 9223372036854775807:
            raise ValueError('Invalid status event identity')
        if type(row['position']) is not int or not 0 <= row['position'] <= 1000000:
            raise ValueError('Invalid status position')
        identity = (row['event_id'], row['position'])
        if identity <= previous:
            raise ValueError('Status identities must be strictly ordered')
        previous = identity
        if row['status'] not in ('sent','delivered','read','failed'):
            raise ValueError('Invalid delivery status')
        for field, maximum in (('message_id',300),('recipient',200)):
            if not isinstance(row[field],str) or not 1 <= len(row[field]) <= maximum or '\x00' in row[field]:
                raise ValueError('Invalid receipt target')
        if 'recipient_type' in row and row['recipient_type'] not in ('group','individual'):
            raise ValueError('Invalid receipt recipient type')
        if 'participant' in row and (row.get('recipient_type')!='group' or not isinstance(row['participant'],str) or not 1<=len(row['participant'])<=200 or '\x00' in row['participant']):
            raise ValueError('Invalid receipt participant')
        if type(row['timestamp']) is not int or not 0 <= row['timestamp'] <= 9223372036854775807:
            raise ValueError('Invalid receipt timestamp')
        if 'error' in row:
            failure_reason(row)
    return payload


def failure_reason(row):
    """The Hub's {code, title, message} failure reason in Meta's receipt errors shape."""
    error = row['error']
    if row['status'] != 'failed' or not isinstance(error, dict) or set(error) - {'code', 'title', 'message'} or type(error.get('code')) is not int:
        raise ValueError('Invalid receipt error')
    if any(not isinstance(error.get(field, ''), str) or len(error.get(field, '')) > 1000 for field in ('title', 'message')):
        raise ValueError('Invalid receipt error')
    return [{'code': error['code'], 'title': error.get('title', ''), 'error_data': {'details': error.get('message', '')}}]


@frappe.whitelist(methods=['POST'])
@retry_callback
def receive_statuses(**_ignored):
    """Durably accept a bounded compact receipt batch for background projection."""
    started = time.time_ns()
    require_access('Relay Hub Event', 'create')
    try:
        payload = validate_status_callback(frappe.request.get_data(),
            frappe.request.headers.get('X-Relay-Timestamp'),frappe.request.headers.get('X-Relay-Signature'),
            connection_value('relay_callback_secret'),connection_value('relay_hub_account'))
    except (ValueError,TypeError):
        frappe.throw('Invalid Relay status callback',frappe.PermissionError)
    account = payload['account']
    if not isinstance(account,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,100}',account):
        frappe.throw('Invalid account')
    encoded = json.dumps(payload,sort_keys=True,separators=(',',':'))
    digest = 'statuses:' + hashlib.sha256(encoded.encode()).hexdigest()
    groups = by_channel(payload, payload['statuses'])
    for hub_channel, rows in groups.items():
        # One event per receiving channel; a single-channel batch keeps its original key.
        key = digest if len(groups) == 1 else f'{digest}:{hub_channel or ""}'
        if frappe.db.exists('Relay Hub Event', {'event_key':key}):
            continue
        # Retain the existing projection's verified endpoint binding, receipt
        # ordering, retry handling and update_modified=False behavior.
        statuses = [{'id':row['message_id'],'recipient_id':row['recipient'],
                     'status':row['status'],'timestamp':str(row['timestamp']),
                     **({'recipient_type':row['recipient_type']} if 'recipient_type' in row else {}),
                     **({'recipient_participant_id':row['participant']} if 'participant' in row else {}),
                     **({'errors':failure_reason(row)} if 'error' in row else {})} for row in rows]
        projection = {'entry':[{'changes':[{'value':{'statuses':statuses}}]}]}
        insert_event({'doctype':'Relay Hub Event','event_key':key,'account':account,'hub_channel':hub_channel,
            'hub_event_id':str(rows[-1]['event_id']),
            'payload':json.dumps(projection,sort_keys=True,separators=(',',':'))})
    return {'accepted':len(payload['statuses']), 'timing': {'receive_ms': (time.time_ns() - started) / 1e6}}


def validate_channel_status_callback(raw, timestamp, signature, secret, expected_account):
    """Validate the compact Telegram/email delivery-journal contract."""
    from datetime import datetime
    payload = authenticated_payload(raw, timestamp, signature, secret, expected_account)
    if not {'account', 'statuses'} <= set(payload) <= {'account', 'statuses', 'channel_key'}:
        raise ValueError('Invalid channel status fields')
    channel_key(payload.get('channel_key'))
    rows = payload['statuses']
    if not isinstance(rows, list) or not 1 <= len(rows) <= 500:
        raise ValueError('Expected 1 to 500 channel statuses')
    if len(json.dumps(rows, separators=(',', ':'), ensure_ascii=False).encode()) > 512 * 1024:
        raise ValueError('Channel status batch exceeds byte limit')
    previous = 0
    for row in rows:
        if not isinstance(row, dict) or set(row) - ROUTING != {'id','delivery_id','request_key','operation','state','receipt','occurred_at'}:
            raise ValueError('Invalid channel status row')
        routing(row)
        if type(row['id']) is not int or not previous < row['id'] <= 9223372036854775807:
            raise ValueError('Invalid channel status identity')
        previous = row['id']
        if type(row['delivery_id']) is not int or not 0 < row['delivery_id'] <= 9223372036854775807:
            raise ValueError('Invalid delivery identity')
        if not isinstance(row['request_key'], str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,120}', row['request_key']):
            raise ValueError('Invalid delivery request key')
        delivery_evidence = row['operation'] == 'email.send' and row['state'] in ('delayed', 'bounced', 'delivered')
        if row['operation'] not in ('telegram.message','email.send','whatsapp.execute') or (row['state'] not in ('submitted','rejected','uncertain','cancelled') and not delivery_evidence):
            raise ValueError('Invalid channel delivery state')
        receipt = row['receipt']
        allowed = {'message_id', 'recipient', 'delivery_status', 'status_code'} if delivery_evidence else {'message_id','chat_id','operation','sent','result','manually_reconciled','messages'}
        if not isinstance(receipt, dict) or set(receipt)-allowed:
            raise ValueError('Invalid compact receipt')
        if delivery_evidence:
            from relay_core.automation.provenance import email_message_id
            recipient = receipt.get('recipient')
            code = receipt.get('status_code')
            if (set(receipt) != allowed or not email_message_id(receipt.get('message_id'))
                    or not isinstance(recipient, str) or not 1 <= len(recipient) <= 254
                    or '@' not in recipient or any(c.isspace() or ord(c) < 32 for c in recipient)
                    or receipt['delivery_status'] != row['state']
                    or not isinstance(code, str) or not re.fullmatch(r'[245]\.[0-9]{1,3}\.[0-9]{1,3}', code)
                    or code[0] != {'delayed': '4', 'bounced': '5', 'delivered': '2'}[row['state']]):
                raise ValueError('Invalid email delivery evidence')
        if 'messages' in receipt:
            messages = receipt['messages']
            if row['operation'] != 'whatsapp.execute' or not isinstance(messages, list) or len(messages) != 1 or not isinstance(messages[0], dict) or set(messages[0]) != {'id'} or not isinstance(messages[0]['id'], str) or not 1 <= len(messages[0]['id']) <= 300:
                raise ValueError('Invalid WhatsApp receipt')
        if len(json.dumps(receipt, separators=(',', ':')).encode()) > 8192:
            raise ValueError('Receipt exceeds byte limit')
        for field in ('sent','result','manually_reconciled'):
            if field in receipt and type(receipt[field]) is not bool:
                raise ValueError('Invalid receipt flag')
        for field in ('message_id','chat_id'):
            if field in receipt and (type(receipt[field]) not in (str,int) or len(str(receipt[field])) > 512):
                raise ValueError('Invalid provider receipt identity')
        if 'operation' in receipt and (not isinstance(receipt['operation'],str) or len(receipt['operation'])>64):
            raise ValueError('Invalid receipt operation')
        if not isinstance(row['occurred_at'],str) or len(row['occurred_at'])>40:
            raise ValueError('Invalid status timestamp')
        parsed = datetime.fromisoformat(row['occurred_at'].replace('Z','+00:00'))
        if parsed.tzinfo is None:
            raise ValueError('Status timestamp requires a timezone')
    return payload


@frappe.whitelist(methods=['POST'])
@retry_callback
def receive_channel_statuses(**_ignored):
    """Acknowledge only after a signed channel status batch is durably stored."""
    require_access('Relay Hub Event', 'create')
    try:
        payload = validate_channel_status_callback(frappe.request.get_data(),
            frappe.request.headers.get('X-Relay-Timestamp'),frappe.request.headers.get('X-Relay-Signature'),
            connection_value('relay_callback_secret'),connection_value('relay_hub_account'))
    except (ValueError,TypeError):
        frappe.throw('Invalid Relay channel status callback',frappe.PermissionError)
    encoded=json.dumps(payload,sort_keys=True,separators=(',',':'))
    key='channel-statuses:'+hashlib.sha256(encoded.encode()).hexdigest()
    if not frappe.db.exists('Relay Hub Event',{'event_key':key}):
        insert_event({'doctype':'Relay Hub Event','event_key':key,'account':payload['account'],
            'hub_channel':payload.get('channel_key'),'hub_event_id':str(payload['statuses'][-1]['id']),
            'payload':json.dumps({'channel_statuses':payload['statuses']},sort_keys=True,separators=(',',':'))})
    return {'accepted':len(payload['statuses'])}


BULK_STATES = ('queued', 'submitting', 'submitted', 'rejected', 'uncertain', 'cancelled')


def validate_bulk_update_callback(raw, timestamp, signature, secret, expected_account):
    """Latest-state rows for campaign deliveries, coalesced by Hub."""
    from datetime import datetime
    payload = authenticated_payload(raw, timestamp, signature, secret, expected_account)
    if not {'account', 'updates'} <= set(payload) <= {'account', 'updates', 'channel_key'}:
        raise ValueError('Invalid bulk update fields')
    channel_key(payload.get('channel_key'))
    rows = payload['updates']
    if not isinstance(rows, list) or not 1 <= len(rows) <= 500:
        raise ValueError('Expected 1 to 500 bulk updates')
    if len(json.dumps(rows, separators=(',', ':'), ensure_ascii=False).encode()) > 512 * 1024:
        raise ValueError('Bulk update batch exceeds byte limit')
    previous = 0
    for row in rows:
        if not isinstance(row, dict) or not {'id','key','state','message_id','status','updated_at'} <= set(row) <= {'id','key','state','message_id','status','error','updated_at'} | ROUTING:
            raise ValueError('Invalid bulk update row')
        routing(row)
        if type(row['id']) is not int or not previous < row['id'] <= 9223372036854775807:
            raise ValueError('Bulk updates must be ordered by delivery identity')
        previous = row['id']
        if not isinstance(row['key'], str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,200}', row['key']):
            raise ValueError('Invalid bulk request key')
        if row['state'] not in BULK_STATES or row['status'] not in ('', 'sent', 'delivered', 'read', 'failed'):
            raise ValueError('Invalid bulk delivery state')
        if not isinstance(row['message_id'], str) or len(row['message_id']) > 300 or (row['status'] and not row['message_id']):
            raise ValueError('Invalid provider message identity')
        error = row.get('error')
        if error is not None:
            if not isinstance(error, dict) or set(error) - {'code', 'title', 'message'}:
                raise ValueError('Invalid provider error')
            if 'code' in error and (type(error['code']) is not int or not 0 <= error['code'] < 2**31):
                raise ValueError('Invalid provider error code')
            for field in ('title', 'message'):
                if field in error and (not isinstance(error[field], str) or len(error[field]) > 300
                                       or any(ord(c) < 32 for c in error[field])):
                    raise ValueError('Invalid provider error text')
        if not isinstance(row['updated_at'], str) or len(row['updated_at']) > 40:
            raise ValueError('Invalid update timestamp')
        if datetime.fromisoformat(row['updated_at'].replace('Z', '+00:00')).tzinfo is None:
            raise ValueError('Update timestamp requires a timezone')
    return payload


@frappe.whitelist(methods=['POST'])
@retry_callback
def receive_bulk_updates(**_ignored):
    """Store one signed campaign update batch; projection applies it in a worker."""
    require_access('Relay Hub Event', 'create')
    try:
        payload = validate_bulk_update_callback(frappe.request.get_data(),
            frappe.request.headers.get('X-Relay-Timestamp'),frappe.request.headers.get('X-Relay-Signature'),
            connection_value('relay_callback_secret'),connection_value('relay_hub_account'))
    except (ValueError,TypeError):
        frappe.throw('Invalid Relay bulk update callback',frappe.PermissionError)
    encoded=json.dumps(payload,sort_keys=True,separators=(',',':'))
    key='bulk-updates:'+hashlib.sha256(encoded.encode()).hexdigest()
    if not frappe.db.exists('Relay Hub Event',{'event_key':key}):
        insert_event({'event_key':key,'account':payload['account'],'hub_channel':payload.get('channel_key'),
            'hub_event_id':str(payload['updates'][-1]['id']),
            'payload':json.dumps({'bulk_updates':payload['updates']},sort_keys=True,separators=(',',':'))})
    return {'accepted':len(payload['updates'])}


def split_payload(payload):
    """Mixed Meta envelopes get independent fast-message and status jobs."""
    try:
        return _split_payload(payload)
    except (AttributeError, TypeError, ValueError):
        return [('', payload)]  # Preserve malformed evidence for failed projection.


def _split_payload(payload):
    if payload.get('channel', 'WhatsApp') != 'WhatsApp': return [('', payload)]
    fast_entries, slow_entries = [], []
    for entry in payload.get('entry', []):
        fast_changes, slow_changes = [], []
        for change in entry.get('changes', []):
            value = change.get('value') or {}
            incoming = [row for row in value.get('messages', []) if row.get('type') != 'reaction']
            reactions = [row for row in value.get('messages', []) if row.get('type') == 'reaction']
            if incoming:
                fast_changes.append(dict(change, value={key: val for key, val in dict(value, messages=incoming).items() if key != 'statuses'}))
            if not incoming:
                slow_changes.append(change)
            elif value.get('statuses') or reactions:
                slow_changes.append(dict(change, value=dict(value, messages=reactions)))
        if fast_changes: fast_entries.append(dict(entry, changes=fast_changes))
        if slow_changes: slow_entries.append(dict(entry, changes=slow_changes))
    if not fast_entries or not slow_entries: return [('', payload)]
    return [('', dict(payload, entry=fast_entries)), (':updates', dict(payload, entry=slow_entries))]
