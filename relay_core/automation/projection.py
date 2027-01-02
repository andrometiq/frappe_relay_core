"""Verified Hub events -> bounded, deduplicated Core message projection."""
import hashlib
import json
import math
import time
import frappe
from relay_core.automation.queue import BATCH_SIZE, TURN_SECONDS, Drain
from relay_core.automation.provenance import conversation_key, email_context, is_private, telegram_message
from relay_core.message_types import normalize, preview, referral
from relay_core.message_updates import apply_updates, provider_key
from relay_core.inbound import retry_callback
from relay_core.realtime import one_incoming_change

DRAINS = {queue: Drain(queue, 'relay_core.automation.projection.drain', signal=f'relay-projection-wake:{queue}',
                       job=f'relay-projection-drain-{queue}', lock=f'relay-projection-{queue}', kwargs={'queue': queue})
          for queue in ('short', 'long')}
STATUS_EVENT_KEYS = ('statuses:%', 'channel-statuses:%', '%:updates')  # Set by relay_core.inbound.
CURSOR = 'relay-projection-cursor:'  # Last event a drain tried; only recover() rescans older failures.


def telegram_name(sender):
    if not isinstance(sender, dict):
        return None
    name = ' '.join(part for part in (sender.get('first_name'), sender.get('last_name')) if isinstance(part, str))
    return name or (sender.get('username') if isinstance(sender.get('username'), str) else None)


def new_sender_allowed(medium, context):
    """A private Telegram chat, or mail whose sender the trusted receiver authenticated, may start a new contact."""
    if medium == 'Telegram':
        return context.get('chat_type') == 'private'
    return (medium == 'Email' and (context.get('authentication') or {}).get('status') == 'pass'
            and not context.get('auto_submitted'))


def extract_messages(payload):
    if payload.get('channel') in ('Telegram', 'Email'):
        if payload.get('direction') != 'inbound':
            return []
        provider_id, sender, body = (payload.get(k) for k in ('provider_id', 'sender', 'body'))
        if not isinstance(provider_id, str) or not 1 <= len(provider_id) <= 300:
            raise ValueError('Invalid provider identity')
        if not isinstance(sender, str) or not 1 <= len(sender) <= 200:
            raise ValueError('Invalid sender identity')
        if not isinstance(body, str):
            raise ValueError('Invalid message body')
        row = {'id': provider_id, 'from': sender, 'type': 'text', 'text': {'body': body}}
        if payload['channel'] == 'Telegram':
            context = telegram_message(payload)
            if context == {}:
                return []
            if context is not None:
                row['provider_context'] = context
                row['type'] = context.get('message_type', 'text')
                raw = payload['payload']['message']
                row['message_data'] = normalize(row['type'], raw.get(row['type'], {}), provider='Telegram', body=body)
                row['profile_name'] = telegram_name(raw.get('from'))
        if payload['channel']=='Email':
            from relay_core.email import recipients
            from relay_core.identity import normalize as normalize_identity
            raw=payload.get('payload') or {}
            row['from']=normalize_identity('Email', sender)
            row['provider_context']=email_context(raw, payload.get('subject',''), provider_id)
            row['message_data']={'kind':'text','text':body,'email':{'subject':payload.get('subject',''),'html':raw.get('html',''),'attachments':raw.get('attachments',[]),
                'to':recipients(raw.get('to')), 'cc':recipients(raw.get('cc'))}}
        return [row]
    result = []
    for entry in payload.get('entry', []):
        for change in entry.get('changes', []):
            value = change.get('value', {})
            for message in value.get('messages', []):
                if len(result) >= 50:
                    raise ValueError('Message projection batch exceeds limit')
                if not isinstance(message, dict) or not isinstance(message.get('id'), str):
                    raise ValueError('Invalid incoming message')
                row = dict(message, **{'from': whatsapp_sender(message)})
                if not 1 <= len(message['id']) <= 300 or not isinstance(row['from'], str) or not 1 <= len(row['from']) <= 200:
                    raise ValueError('Invalid incoming identity')
                if message.get('type') in ('reaction', 'edit', 'revoke'):
                    continue  # Applied to the original message, never inserted as a new turn.
                context = {'provider': 'WhatsApp', 'participant_id': row['from'], 'message_id': message['id'],
                           'reply_to_message_id': (message.get('context') or {}).get('id')}
                row['provider_context'] = context
                profiles = [item.get('profile', {}).get('name') for item in value.get('contacts', [])
                            if item.get('wa_id') == row['from'] and isinstance(item.get('profile'), dict)]
                row['profile_name'] = next((name for name in profiles if isinstance(name, str)), None)
                if message.get('group_id'):
                    group_id = message['group_id']
                    if not isinstance(group_id, str) or not 1 <= len(group_id) <= 200:
                        raise ValueError('Invalid WhatsApp group identity')
                    row['from'] = group_id
                    context['group_id'] = group_id
                kind = message.get('type', 'unsupported'); detail = message.get(kind, {})
                row['message_data'] = normalize(kind, detail, provider='WhatsApp', errors=message.get('errors'),
                    body=(detail.get('body') if kind == 'text' else detail.get('caption', '')) if isinstance(detail, dict) else '')
                if isinstance(message.get('referral'), dict):
                    row['message_data']['referral'] = referral(message['referral'])
                result.append(row)
    return result


def whatsapp_sender(message):
    """Phone first; a username user has only a business-scoped user ID."""
    system = message.get('system') if isinstance(message.get('system'), dict) else {}
    return message.get('from') or message.get('from_user_id') or system.get('previous_user_id') or system.get('user_id')


def set_status(name, status):
    frappe.db.set_value('Relay Hub Event', name, 'projection_status', status)
    from relay_core.realtime import incoming_changed
    incoming_changed()


def project(name, business_overrides=None):
    frappe.db.get_value('Relay Hub Event', name, 'name', for_update=True)
    event = frappe.get_doc('Relay Hub Event', name)
    if event.projection_status not in ('Pending', 'Uncategorized', None, ''):
        return
    try:
        payload = json.loads(event.payload)
        if not isinstance(payload, dict):
            raise ValueError('Invalid payload')
        medium = payload.get('channel', 'WhatsApp')
        if medium not in ('WhatsApp', 'Telegram', 'Email'):
            raise ValueError('Unsupported channel')
    except (ValueError, TypeError):
        set_status(name, 'Failed'); return
    if payload.get('object') == 'relay_channels':
        from relay_core.channel_sync import queue_sync
        queue_sync()
        set_status(name, 'Projected'); return
    if payload.get('object') == 'relay_signup':
        from relay_core.onboarding.signup import project_event
        set_status(name, 'Projected' if project_event(payload) else 'Failed'); return
    if 'channel_statuses' in payload:
        from relay_core.channel_statuses import project_batch
        project_batch(event, payload['channel_statuses'])
        return
    if 'bulk_updates' in payload:
        from relay_core.bulk_updates import project_batch as project_bulk
        try:
            project_bulk(event, payload['bulk_updates'])
        except (ValueError, TypeError, KeyError):
            set_status(name, 'Failed')
        return
    from relay_core.hub_channels import event_channel
    from relay_core.whatsapp_templates import project as project_templates, template_event
    key = event.get('event_key') or ''
    receipts = key.startswith('statuses:') or key.endswith(':updates')
    channel = event_channel(event.account, medium, event.get('hub_channel'), receipts=receipts)
    if not channel:
        if medium == 'WhatsApp' and template_event(payload):
            # Template updates belong to the WABA, not to one number.
            try:
                set_status(name, 'Projected' if project_templates(payload, event) else 'Ignored')
            except (ValueError, TypeError, AttributeError):
                set_status(name, 'Failed')
            return
        set_status(name, 'Uncategorized'); return
    try:
        template_update = project_templates(payload, event) if medium == 'WhatsApp' else False
        from relay_core.onboarding.coexistence import project_changes
        copied = medium == 'WhatsApp' and project_changes(payload, channel)
        incoming = extract_messages(payload)
        update_status = apply_updates(payload, channel, event)
        from relay_core.call_records import ingest as ingest_calls
        if medium == "WhatsApp" and ingest_calls(payload,channel):update_status="Uncategorized"
    except (ValueError, TypeError, AttributeError):
        set_status(name, 'Failed'); return
    unresolved = update_status == 'Uncategorized'
    decisions = json.loads(event.get('routing_decisions') or '{}')
    from relay_core.tickets import ensure_episode, source_episode, triage_owner
    from relay_core import ai_features
    # Only a user or the AI bot opens tickets: with AI off, triage records the decision without a ticket.
    triage_tickets = ai_features.is_enabled()
    if medium == 'WhatsApp' and incoming:
        from relay_core.automatic_texts import is_greeting
        from relay_core.bulk_updates import link_reply
        for row in incoming:
            if not is_greeting((row.get('message_data') or {}).get('text')):
                link_reply(row)
    for row in incoming:
        key = hashlib.sha256((event.account + ':' + channel + ':' + row['id']).encode()).hexdigest()
        context = row.get('provider_context', {})
        message_key = provider_key(channel, row['from'], context.get('message_id') or row['id'])
        if frappe.db.exists('Relay Message', {'source_key': key}) or frappe.db.exists('Relay Message', {'provider_message_key': message_key}):
            continue
        if medium == 'Telegram':
            from relay_core.telegram_links import redeem
            redeem(channel, row, context)
        endpoint_key = hashlib.sha256((channel + ':' + row['from']).encode()).hexdigest()
        contact = frappe.db.get_value('Relay Contact Endpoint', {'endpoint_key': endpoint_key, 'verified': 1}, 'relay_contact')
        if not contact and not context.get('group_id'):
            from relay_core.contact_lifecycle import sibling_contact
            contact = sibling_contact(channel, row['from'])
        private_whatsapp = medium == 'WhatsApp' and not context.get('group_id') and row['from'].isdigit()
        new_chat = private_whatsapp or new_sender_allowed(medium, context)
        if not contact and private_whatsapp:
            from relay_core.contact_lifecycle import whatsapp_contact
            contact = whatsapp_contact(channel, row['from'], row.get('profile_name'))
        elif not contact and new_chat:
            from relay_core.contact_lifecycle import new_sender_contact
            contact = new_sender_contact(channel, medium, row['from'], row.get('profile_name'))
        if not contact:
            decisions[row['id']] = 'triage_unverified'
            if triage_tickets:
                ensure_episode(event=event, channel=channel, row=row)
            unresolved = True; continue
        from relay_core.business_routing import UNKNOWN_BUSINESS, resolve
        previous_rule = decisions.get(row['id'], '')
        was_triage = previous_rule.startswith('triage_')
        business, rule = resolve(contact, channel, row['from'], context, event, (business_overrides or {}).get(row['id']))
        # Staff find a private message in the chat, whether its contact has no business record or several.
        private = is_private(context)
        unknown = not business and rule in UNKNOWN_BUSINESS and private
        decisions[row['id']] = rule
        context['business_rule'] = rule
        if not business and not unknown:
            if triage_tickets:
                ensure_episode(event=event, channel=channel, row=row)
            unresolved = True
            continue
        kind = row.get('type', 'unknown')
        detail = row.get(kind, {})
        text = detail.get('body', '') if kind == 'text' and isinstance(detail, dict) else '[Attachment or unsupported message type]'
        if not isinstance(text, str) or len(text) > 12000:
            text = '[Message exceeds automation input limit]'; kind = 'unsupported'
        data = row.get('message_data') or {'kind': kind, 'text': text}
        if kind != 'unsupported' or data.get('unsupported'):
            text = preview(data)
        if data.get('kind') in ('system', 'unsupported'):
            kind = data['kind']
        if kind in ('interactive','button') and data.get('kind')=='text':
            context['original_message_type']=kind;kind='text'
        from relay_core.timeline import provider_time
        _, source_action = source_episode(channel, row)
        # An earlier triage ticket stays as it is: an episode needs a business.
        ticket = None if unknown else frappe.db.get_value('Relay Ticket', {'source_action_key': source_action}, 'name')
        if triage_tickets and was_triage and not ticket and not private:
            intent = ensure_episode(event=event, channel=channel, row=row)
            if not intent:
                decisions[row['id']] = 'triage_owner_unavailable'
                unresolved = True
                continue
            ticket = intent.name
        values = {'doctype': 'Relay Message', 'relay_contact': contact, 'channel': channel,
            'business_doctype': business[0] if business else None, 'business_name': business[1] if business else None,
            'direction': 'Incoming', 'status': 'Delivered', 'sent_at': provider_time(payload, row), 'content': text, 'sender_endpoint': row['from'], 'source_key': key,
            'provider_id': row['id'], 'message_type': kind,
            'provider_context': json.dumps(context, sort_keys=True),
            'message_data': json.dumps(data, ensure_ascii=False), 'provider_message_key': message_key,
            'conversation_key': conversation_key(channel, row['from'], context)}
        message = frappe.get_doc({**values, 'ticket': ticket})
        if ticket:
            frappe.db.savepoint('triage_projection')
            actor = frappe.session.user
            try:
                frappe.set_user('Administrator')
                owner = triage_owner(frappe.get_doc('Relay Channel', channel), message)
                if not owner:
                    raise ValueError('Triage owner unavailable')
                message.insert(ignore_permissions=True)
                ensure_episode(message, owner=owner)
            except (ValueError, frappe.PermissionError, frappe.ValidationError):
                frappe.db.rollback(save_point='triage_projection')
                if not private:
                    decisions[row['id']] = 'triage_scope_or_owner_conflict'
                    unresolved = True
                    continue
                message = frappe.get_doc(values)  # The chat shows it, whatever becomes of its ticket.
            finally:
                frappe.set_user(actor)
        if not message.name:
            message.insert(ignore_permissions=True)
        if medium == 'WhatsApp':
            from relay_core.polls import record_vote
            record_vote(message)
    frappe.db.set_value('Relay Hub Event', name, 'routing_decisions', json.dumps(decisions, sort_keys=True))
    frappe.db.set_value('Relay Hub Event', name, 'projection_status', 'Uncategorized' if unresolved else 'Projected' if incoming or template_update or copied or update_status == 'Projected' else 'Ignored')
    from relay_core.realtime import changed
    changed(event)
    if medium == 'Telegram':
        from relay_core.telegram_topics import observe
        try:observe(payload, channel)
        except (ValueError, TypeError):pass  # Invalid topic metadata cannot alter message routing.


def on_event(doc, method=None):
    if doc.flags.get('relay_inline_projection'):
        started = time.perf_counter_ns()
        project(doc.name)
        doc.flags.relay_projection_ms = (time.perf_counter_ns() - started) / 1e6
        return
    frappe.db.after_commit.add(DRAINS[projection_queue(doc.payload)].wake)


def drain(queue='short', token=None):
    """Project this queue's Pending events in arrival order until none remain."""
    signal = DRAINS[queue]
    with signal.turn(token) as held:
        if not held:
            # This job consumed its signal; the owner may already be past its final read.
            signal.wake()
            return 0
        count, finished = project_pending(queue)
    if not finished:
        signal.wake()
    return count


def project_pending(queue):
    """Return the projected count and whether the scan reached the end within the turn."""
    deadline = time.monotonic() + TURN_SECONDS
    count, after = 0, frappe.cache.get_value(CURSOR + queue) or ''
    while time.monotonic() < deadline:
        names, last = pending(queue, after)
        frappe.db.commit()  # End the list's snapshot, so each event locks before it reads.
        if last is None:
            return count, True
        done = project_names(names, deadline)
        count += done
        # A turn that ends mid-page resumes after the last event it tried, not after the page.
        after = last if done == len(names) else names[done - 1] if done else after
        frappe.cache.set_value(CURSOR + queue, after)
    return count, False


def pending(queue, after):
    """Return the next Pending names of this queue's kind after a name, and the new cursor.

    Series names follow commit order, so the cursor skips failed events without
    skipping late commits. Status-only callback keys never hold messages.
    """
    filters = [['projection_status', '=', 'Pending'], ['name', '>', after]]
    if queue == 'short':
        filters += [['event_key', 'not like', pattern] for pattern in STATUS_EVENT_KEYS]
    rows = frappe.get_all('Relay Hub Event', filters=filters, fields=['name', 'payload'],
                          order_by='name asc', limit_page_length=BATCH_SIZE)
    if not rows:
        return [], None
    return [row.name for row in rows if projection_queue(row.payload) == queue], rows[-1].name


def project_names(names, deadline=math.inf):
    """Project events in order, each in its own transaction; a failed event stays for recovery."""
    from rq.timeouts import JobTimeoutException
    count = 0
    with one_incoming_change():
        for event in names:
            if time.monotonic() >= deadline:
                break
            try:
                project_committed(event)
            except JobTimeoutException:
                raise  # The worker stops the job; the rest stays Pending for recovery.
            except Exception:
                frappe.db.rollback()
                frappe.log_error('Relay Hub Event projection failed', reference_doctype='Relay Hub Event', reference_name=event)
                frappe.db.commit()
            count += 1
    frappe.db.commit()
    return count


def project_queued(name=None, names=(), **_ignored):
    """Compatibility for jobs queued before the projection drain."""
    project_names(names or [name])


@retry_callback
def project_committed(name):
    project(name)
    frappe.db.commit()


def recover():
    """Wake the drains for stragglers and retry a bounded page of Uncategorized events."""
    if frappe.db.exists('Relay Hub Event', {'projection_status': 'Pending'}):
        for queue, signal in DRAINS.items():
            frappe.cache.delete_value(CURSOR + queue)  # Retry failed events once a minute, not on every turn.
            signal.wake()
    project_names(frappe.get_all('Relay Hub Event', filters={'projection_status': 'Uncategorized'},
                                 pluck='name', order_by='modified asc', limit_page_length=20))


def projection_queue(payload):
    """short for messages, and for the few campaign batches in their order with them: a batch names the sent message that
    the next tap answers. Behind thousands of single status rows the tap would find no message."""
    try:
        payload = json.loads(payload) if isinstance(payload, str) else payload
        return 'short' if 'bulk_updates' in payload or extract_messages(payload) else 'long'
    except (ValueError, TypeError, AttributeError):
        return 'long'
