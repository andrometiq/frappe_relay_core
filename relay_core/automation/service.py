"""Durable skill scheduling and compatibility for existing automation outboxes.

Only background workers commit explicitly. Public enqueue methods rely on the
normal Frappe request transaction. Runtime writes use a private service flag;
all business reads and ticket writes still check the execution user's access.
"""
import hashlib
import json
from contextvars import ContextVar
import frappe
from relay_core.business_access import document_name, business_document
from relay_core import ai_features, locks
from relay_core.automation.queue import QUEUE, after_message_commit
from frappe.utils import now_datetime, add_to_date
from relay_core.permissions import require_access, can_manage
from relay_core.automation.contracts import canonical, event_key
from relay_core.automation.providers import ProviderError


outgoing_run = ContextVar('relay_automation_outgoing_run', default=None)


def internal_save(doc, new=False):
    previous = getattr(frappe.flags, 'relay_automation_internal', False)
    frappe.flags.relay_automation_internal = True
    try:
        return doc.insert(ignore_permissions=True) if new else doc.save(ignore_permissions=True)
    finally:
        frappe.flags.relay_automation_internal = previous


def lock_run(name):
    frappe.db.get_value('Relay Automation Run', name, 'name', for_update=True)
    return frappe.get_doc('Relay Automation Run', name)


def lock_contact(name):
    frappe.db.get_value('Relay Contact', name, 'name', for_update=True)
    return frappe.get_doc('Relay Contact', name)


def check_actor(policy):
    user = policy.execution_user
    if user in ('Guest', 'Administrator') or not frappe.db.get_value('User', user, 'enabled'):
        raise ValueError('Execution identity is disabled')
    if 'System Manager' in frappe.get_roles(user) or not can_manage(user):
        raise ValueError('Execution identity is not permitted')


# A kept local copy of received media, or the reason it cannot be kept, is the same input,
# so recording it does not make queued work stale.
KEPT_COPY_KEYS = ('attachment', 'attachment_source', 'media_store_skipped')


def message_hash(message):
    def parsed(value):
        if isinstance(value, str):
            try: return json.loads(value)
            except ValueError: return value
        return value
    data = parsed(message.get('message_data'))
    if isinstance(data, dict):
        data = {key: value for key, value in data.items() if key not in KEPT_COPY_KEYS}
    return hashlib.sha256(canonical({'content': message.content, 'type': message.message_type,
        'context': parsed(message.get('provider_context')), 'data': data,
        'business': [message.get('business_doctype'), message.get('business_name')],
        'destination': [message.get('relay_contact'), message.get('channel'), message.get('sender_endpoint'), message.get('conversation_key')]}).encode()).hexdigest()


def business_scope(policy, contact, message=None):
    """Recheck business and channel access at decision and delivery time."""
    business_contact = frappe.get_doc('Contact', contact.contact)
    from relay_core.business_access import require_person
    require_person(contact.contact)
    from relay_core.business_access import reference,candidates
    target=reference(message) if message else None
    if not target:
        links={(link.link_doctype,link.link_name) for link in business_contact.links
               if link.link_doctype==policy.business_doctype}
        target=next(iter(links)) if len(links)==1 else None
    if not target or target not in candidates(contact.name):
        raise ValueError('Business identity is missing or ambiguous')
    doctype,name=target
    if doctype!=policy.business_doctype:raise ValueError('Message does not match the policy business type')
    business_document(doctype, name)
    channel = frappe.get_doc('Relay Channel', policy.channel)
    channel.check_permission('read')
    if not channel.enabled or channel.channel!='WhatsApp':
        raise ValueError('Automation currently requires WhatsApp')
    return business_contact, channel, doctype, name


def latest_message(message):
    filters = {'relay_contact': message.relay_contact, 'channel': message.channel, 'direction': 'Incoming'}
    if message.get('conversation_key'):
        filters['conversation_key'] = message.conversation_key
    elif message.sender_endpoint:
        filters['sender_endpoint'] = message.sender_endpoint
    if message.get('business_doctype') and message.get('business_name'):
        filters.update(business_doctype=message.business_doctype, business_name=message.business_name)
    # Supersession is internal coordination, including during admission by an
    # ingress-only user. Content and business reads have separate scope checks.
    # A newer message must cancel this turn even if the actor cannot read it.
    rows = frappe.get_all('Relay Message', filters=filters, fields=['name'], order_by='name desc', limit_page_length=1)
    return bool(rows and rows[0].name == message.name)


def scope(run, policy):
    if not policy.enabled or str(policy.modified) != run.policy_version:
        raise ValueError('Policy changed or disabled')
    check_actor(policy)
    message = frappe.get_doc('Relay Message', run.message)
    message.check_permission('read')
    if run.get('message_hash') and run.message_hash != message_hash(message):
        raise ValueError('Source message changed since automation was queued')
    kind=message.message_type
    if kind not in (None, '', 'text') and not (kind in ('photo','image') and policy.get('allow_images') or kind in ('voice','audio') and policy.get('allow_voice')):
        raise ValueError('Media requires an enabled vision/voice policy')
    if message.direction != 'Incoming' or message.channel != policy.channel:
        raise ValueError('Message does not match policy')
    if not latest_message(message):
        raise ValueError('A newer incoming message superseded this turn')
    from relay_core.tickets import check_episode
    check_episode(run)
    contact = frappe.get_doc('Relay Contact', message.relay_contact)
    contact.check_permission('read')
    if contact.automation_paused or int(contact.automation_generation or 0) != int(run.generation):
        raise ValueError('Conversation ownership changed')
    endpoint_key = hashlib.sha256((message.channel + ':' + (message.sender_endpoint or '')).encode()).hexdigest()
    endpoint = frappe.db.get_value('Relay Contact Endpoint', {'endpoint_key': endpoint_key, 'verified': 1}, 'relay_contact')
    if endpoint != contact.name:
        raise ValueError('Endpoint verification is missing or revoked')
    business_contact,channel,doctype,name=business_scope(policy,contact,message)
    return message, contact, business_contact, channel, doctype, name


def replies(policy, channel):
    result = {}
    for name in (policy.reply_ids or '').splitlines():
        row = frappe.get_doc('Relay Canned Reply', name)
        if row.published and row.ai_enabled and row.channel == channel.channel:
            result[name] = {'body': row.body, 'language': row.language, 'version': str(row.modified)}
    if len(result) > 20:
        raise ValueError('Reply limit exceeded')
    return result


@frappe.whitelist(methods=['POST'])
@ai_features.required
def enqueue(message):
    document_name(message)
    require_access(manage=True)
    doc = frappe.get_doc('Relay Message', message)
    doc.check_permission('read')
    from relay_core.ai import hand_over
    if hand_over.handles_safely(doc):
        return {'status': 'Ignored'}  # An agent answers this chat; a manual run would make Relay AI reply too.
    return create_run(doc)


def episode(run, message, *, hold=False):
    """Create the assigned episode before either flows or event tools execute."""
    from relay_core.tickets import ensure_episode, triage_owner, hold_episode
    actor = frappe.session.user
    try:
        frappe.set_user('Administrator')
        channel = frappe.get_doc('Relay Channel', message.channel)
        owner = triage_owner(channel, message)
        ticket = ensure_episode(message, owner=owner, run=run)
        return hold_episode(ticket.name) if hold else ticket
    finally:
        frappe.set_user(actor)


def triage(run, message, reason):
    run.reason = reason[:500]
    try:
        ticket = episode(run, message, hold=True)
    except (ValueError, frappe.PermissionError, frappe.ValidationError):
        if ticket := shared_chat_ticket(run, message):
            run.stage, run.status, run.ticket = 'Triage', 'Handoff', ticket
        else:
            # The run is the durable intent when the configured owner loses access.
            run.stage, run.status = 'Triage', 'Pending'
            run.reason = 'Triage owner unavailable; review required'
    else:
        run.stage, run.status = 'Triage', 'Handoff'
        from relay_core.ai.handoff import queue_acknowledgement
        queue_acknowledgement(run, ticket, user=ticket.assigned_to)
    internal_save(run)


def shared_chat_ticket(run, message):
    """The staff ticket of a chat whose contact has several business records and whose message names none: nobody may
    answer it for a record that was not chosen. An open ticket of the chat is enough."""
    from relay_core.business_access import candidates, reference
    from relay_core.flows.service import ordinary_ticket
    from relay_core.ticket_chat import open_tickets
    from relay_core.tickets import episode_description, triage_owner
    if reference(message) or len(candidates(message.relay_contact)) < 2:
        return None
    if rows := open_tickets(message.relay_contact, message.channel):
        return rows[-1].name
    actor, (subject, brief) = frappe.session.user, episode_description(message)
    try:
        frappe.set_user('Administrator')
        owner = triage_owner(frappe.get_doc('Relay Channel', message.channel), message)
        return ordinary_ticket(run, message, subject, brief, owner).name
    finally:
        frappe.set_user(actor)


def configuration_failure(message, error):
    """Drain failures retain a ticket or a recoverable triage intent."""
    doc = frappe.get_doc('Relay Message', message, for_update=True)
    existing = frappe.db.get_value('Relay Automation Run', {'event_key': event_key(message)}, 'name', for_update=True)
    run = frappe.get_doc('Relay Automation Run', existing, for_update=True) if existing else frappe.get_doc({
        'doctype': 'Relay Automation Run', 'event_key': event_key(message),
        'message': message, 'execution_user': frappe.session.user, 'message_hash': message_hash(doc)})
    if existing and run.status not in ('Pending', 'Deciding'):
        return
    if not existing:
        internal_save(run, new=True)
    triage(run, doc, 'Automation configuration requires review')


def staff_owned(contact, *, ticket=None, message=None):
    """Preview a new message against the active episode, not its historical ticket. A ticket that was held or
    resumed decides; otherwise a recent staff reply holds the chat, as a staff reply opens no ticket
    (hand_over.is_taken_over)."""
    if contact.automation_paused:
        return True
    if ticket is None:
        from relay_core.tickets import _episode_scope
        _, key = _episode_scope(message)
        ticket = frappe.db.get_value('Relay Ticket', {'active_scope_key': key}, ['ai_disabled', 'ownership_at'], as_dict=True)
    if ticket and (ticket.ai_disabled or ticket.get('ownership_at')):
        return bool(ticket.ai_disabled)
    from relay_core.ai.hand_over import has_staff_reply
    return has_staff_reply(contact.name)


def held_without_episode(contact, message):
    """Staff hold the chat (a pause or a recent staff reply) and the message has no active episode ticket. Only a
    person opens tickets, so admission opens none; an active episode still gains the message."""
    from relay_core.tickets import _episode_scope
    try:
        _, key = _episode_scope(message)
    except ValueError:  # No episode takes a message without a business.
        from relay_core.ai.hand_over import has_staff_reply
        return bool(contact.automation_paused) or has_staff_reply(contact.name)
    return not frappe.db.exists('Relay Ticket', {'active_scope_key': key}) and staff_owned(contact, message=message)


def create_run(doc):
    """The sole admission transaction for automatic inbound handlers and APIs."""
    from relay_core.automatic_texts import is_automatic
    from relay_core.opt_out import is_keyword
    from relay_core.service_window import is_old
    from relay_core.campaign_flows import claims as flow_campaign_claims
    from relay_core.campaign_polls import claims as poll_claims
    if doc.get('legacy_source') or doc.direction != 'Incoming' or is_keyword(doc) or poll_claims(doc) or flow_campaign_claims(doc):
        return {'status': 'Ignored'}  # A consent keyword gets no automatic reply; a campaign's answer gets only the campaign's.
    if is_old(doc) or is_automatic(doc):
        return {'status': 'Ignored'}
    from relay_core import features
    if not features.is_automation_allowed(doc.relay_contact):
        return {'status': 'Disabled'}
    from relay_core.flows.service import claims, create_event
    from relay_core.ai.matching import human_request, human_reason
    from relay_core.email_preferences import automatic_allowed, automatic_reply_exists
    from relay_core.automation.provenance import context_of
    # A shared source lock serializes flow/API/drain replay and email rules.
    frappe.db.get_value('Relay Message', doc.name, 'name', for_update=True)
    existing = frappe.db.get_value('Relay Automation Run', {'event_key': event_key(doc.name)}, ['name', 'status'], as_dict=True, for_update=True)
    if existing:
        return dict(existing)
    provenance = context_of(doc)
    if not automatic_allowed(provenance) or provenance.get('provider') == 'Email' and automatic_reply_exists(doc):
        return {'status': 'Ignored'}
    from relay_core.automation import channel as channel_automation
    channel = frappe.get_doc('Relay Channel', doc.channel)
    if not channel.enabled or not channel_automation.enabled(channel):
        return {'status': 'Disabled'}
    pipeline = channel_automation.steps(channel)
    if pipeline:
        channel_automation.identity(doc, channel)
    flow = claims(doc) and not human_request(doc.content)
    if not pipeline and not flow and not (frappe.conf.get('relay_automation_enabled') and ai_features.is_enabled()):
        return {'status': 'Disabled'}
    contact = lock_contact(doc.relay_contact)
    run = frappe.get_doc({'doctype': 'Relay Automation Run', 'event_key': event_key(doc.name),
        'message': doc.name, 'execution_user': frappe.session.user, 'message_hash': message_hash(doc),
        'status': 'Pending', 'stage': 'Matching', 'generation': int(contact.automation_generation or 0)})
    internal_save(run, new=True)
    if held_without_episode(contact, doc):
        run.status, run.reason = 'Cancelled', 'Conversation is owned by staff'
        internal_save(run)
        return {'name': run.name, 'status': run.status}
    try:
        ticket = episode(run, doc)
    except (ValueError, frappe.PermissionError, frappe.ValidationError):
        triage(run, doc, 'Episode admission requires review')
        return {'name': run.name, 'status': run.status}
    run.ownership_generation = int(ticket.generation or 0)
    owned = staff_owned(contact, ticket=ticket)
    waiting = flow and channel_automation.owns_reply(doc)
    if not pipeline and flow and not waiting and not owned and frappe.conf.get('relay_automation_enabled') and ai_features.is_enabled():
        from relay_core.ai.service import continue_search
        try:
            flow = not continue_search(run, doc)
        except (ValueError, frappe.PermissionError, frappe.ValidationError):
            triage(run, doc, 'Search confirmation or authorization failed; review required')
            return {'name': run.name, 'status': run.status}
    if owned:
        run.status, run.reason = 'Cancelled', 'Conversation is owned by staff'
    elif human_request(doc.content):
        triage(run, doc, human_reason(doc.content))
    elif waiting or flow and not pipeline:
        create_event(doc)
        run.stage, run.status = 'Flow', 'Completed'
    else:
        if pipeline:
            run.stage = 'Channel'
            # Routing is internal coordination; flow/skill execution keeps its own actor.
            run.execution_user = 'Administrator'
            run.pipeline_state = json.dumps({'steps': pipeline, 'index': 0})
        frappe.enqueue('relay_core.automation.service.process', name=run.name, queue=QUEUE,
                       timeout=90, enqueue_after_commit=True)
    internal_save(run)
    return {'name': run.name, 'status': run.status}


@after_message_commit
def on_message(doc, method=None):
    from relay_core.ai import hand_over
    if hand_over.handles_safely(doc):
        return {'status': 'Ignored'}  # An agent answers; the Relay automation and AI must not reply too.
    return create_run(doc)


def reserve_attempt(policy):
    key=frappe.cache().make_key(f'relay-ai-budget:{policy.name}:{now_datetime().date()}')
    count=frappe.cache().incr(key)
    if count==1:frappe.cache().expire(key,172800)
    from relay_core.ai.remote.site import on_handed
    on_handed(lambda: frappe.cache().decr(key))
    if count>int(policy.daily_limit):raise ValueError('Daily AI limit reached')


def complete_with_fallback(policy, prompt, images=None):
    """Keep the legacy task entry point while routing through the shared AI Model."""
    from relay_core.ai.adapter import complete_json
    if images or not policy.get('ai_model'):
        raise ProviderError('Choose an AI Model; image tasks are not supported by this adapter')
    reserve_attempt(policy)
    return complete_json(policy.ai_model, prompt)


def _process(name):
    run = lock_run(name)
    if run.status not in ('Pending', 'Deciding'):
        return
    if run.get('stage') == 'Channel':
        from relay_core.automation.channel import process as process_channel
        return process_channel(run)
    if run.get('stage') == 'Triage':
        triage(run, frappe.get_doc('Relay Message', run.message), run.reason)
        frappe.db.commit()
        return
    if not (frappe.conf.get('relay_automation_enabled') and ai_features.is_enabled()):
        return
    if run.get('stage') == 'Matching':
        from relay_core.ai.service import admit
        return admit(run)
    if run.get('skill'):
        from relay_core.ai.service import process as process_skill
        return process_skill(name)
    # Existing provider-backed runs remain readable and receive a human owner.
    policy = frappe.get_doc('Relay Automation Policy', run.policy)
    if policy.mode == 'Shadow':
        run.status = 'Shadow'; run.reason = 'Configure a Relay AI Skill to replace the legacy policy'
        internal_save(run)
    else:
        from relay_core.ai.handoff import handoff
        handoff(run, policy, 'Configure a Relay AI Skill to replace the legacy policy')
    frappe.db.commit()


def dispatch(name):
    from relay_core.messaging import send
    original = frappe.session.user
    frappe.db.get_value('Relay Automation Outbox', name, 'name', for_update=True)
    out = frappe.get_doc('Relay Automation Outbox', name)
    if out.status != 'Pending':
        return
    run = frappe.get_doc('Relay Automation Run', out.run)
    try:
        policy = frappe.get_doc('Relay Automation Policy', run.policy)
        check_actor(policy); frappe.set_user(run.execution_user)
        message = frappe.get_doc('Relay Message', run.message)
        message.check_permission('read')
        if run.get('message_hash') and run.message_hash != message_hash(message):
            out.status = 'Cancelled'; internal_save(out); frappe.db.commit(); return
        contact = lock_contact(message.relay_contact)
        from relay_core.tickets import check_episode
        check_episode(run)
        if not (frappe.conf.get('relay_automation_enabled') and ai_features.is_enabled()) or not policy.enabled or str(policy.modified) != run.policy_version or int(contact.automation_generation or 0) != int(run.generation):
            out.status = 'Cancelled'; internal_save(out); frappe.db.commit(); return
        contact.check_permission('read')
        endpoint_key = hashlib.sha256((message.channel + ':' + (message.sender_endpoint or '')).encode()).hexdigest()
        if frappe.db.get_value('Relay Contact Endpoint', {'endpoint_key': endpoint_key, 'verified': 1}, 'relay_contact') != contact.name:
            out.status = 'Cancelled'; internal_save(out); frappe.db.commit(); return
        if not latest_message(message):
            out.status = 'Cancelled'; internal_save(out); frappe.db.commit(); return
        if hashlib.sha256(out.payload.encode()).hexdigest() != out.payload_hash:
            out.status = 'Conflict'; internal_save(out); frappe.db.commit(); return
        submission = json.loads(out.payload)
        person, channel, doctype, business = business_scope(policy, contact, message)
        if (submission.get('contact') != person.name
                or submission.get('business_doctype') != doctype
                or submission.get('business_name') != business
                or message.channel != channel.name
                or submission.get('channel', 'WhatsApp') != channel.channel):
            out.status = 'Cancelled'; internal_save(out); frappe.db.commit(); return
        reply = frappe.get_doc('Relay Canned Reply', out.reply)
        if submission.get('operation')!='messages.send' or submission.get('arguments')!={'body':reply.body}:
            out.status = 'Cancelled'; internal_save(out); frappe.db.commit(); return
        out.result = canonical({'journal':'message_action'})
        out.status = 'Dispatching'; out.attempts = int(out.attempts or 0) + 1
        out.lease_until = add_to_date(now_datetime(), seconds=120)
        internal_save(out); frappe.db.commit()
        # Business linkage was rechecked in Core before starting network delivery.
        reply = frappe.get_doc('Relay Canned Reply', out.reply)
        if not reply.ai_enabled or not reply.published or str(reply.modified) != out.reply_version:
            out.reload(); out.status = 'Cancelled'; internal_save(out); frappe.db.commit(); return
        from relay_core.whatsapp import prepare
        resolved=prepare(**{k:v for k,v in submission.items() if k!='key'})
        if resolved.get('to')!=out.recipient:out.reload();out.status='Cancelled';internal_save(out);frappe.db.commit();return
        token = outgoing_run.set(run.name)
        try: result=send(message.name, 'text', {'text': reply.body}, submission['key'], quote=0)
        finally: outgoing_run.reset(token)
        out.reload(); out.status = 'Submitted' if result['status'] == 'Submitted' else 'Uncertain'; out.result = canonical(result)
        internal_save(out); frappe.db.commit()
    except Exception as exc:
        frappe.db.rollback(); out.reload()
        if out.status == 'Dispatching':
            out.status = 'Uncertain'; internal_save(out); frappe.db.commit()
        elif out.status == 'Pending' and isinstance(exc, (ValueError, frappe.PermissionError, frappe.DoesNotExistError)):
            out.status = 'Cancelled'; internal_save(out); frappe.db.commit()
    finally:
        frappe.set_user(original)


def recover():
    from relay_core.automation.queue import recover as recover_messages
    recover_messages()
    from relay_core.ai.service import recover_deliveries
    recover_deliveries()
    for name in frappe.get_all('Relay Automation Run', filters={'stage': ['in', ['Channel', 'Triage']], 'status': 'Pending'},
                               pluck='name', limit_page_length=30, order_by='modified asc'):
        frappe.enqueue('relay_core.automation.service.process', name=name, queue=QUEUE,
                       job_id='relay-channel-'+name, deduplicate=True)
    if not (frappe.conf.get('relay_automation_enabled') and ai_features.is_enabled()):
        return
    # Core owns delivery recovery; the outbox follows its action without resending.
    for row in frappe.get_all('Relay Automation Outbox', filters={'status':['in',['Dispatching','Uncertain']]}, fields=['name'], limit_page_length=20, order_by='modified asc'):
        frappe.db.get_value('Relay Automation Outbox', row.name, 'name', for_update=True)
        out = frappe.get_doc('Relay Automation Outbox', row.name)
        if out.status == 'Dispatching' and out.lease_until >= now_datetime(): continue
        run = frappe.get_doc('Relay Automation Run', out.run)
        key = hashlib.sha256((run.execution_user + ':' + json.loads(out.payload)['key']).encode()).hexdigest()
        action = frappe.db.get_value('Relay Message Action', {'request_key':key}, ['name','status','outbound_message'], as_dict=True)
        if action:
            out.status = 'Submitted' if action.status == 'Submitted' else 'Uncertain'
            out.result = canonical({'action':action.name,'status':action.status,'message':action.outbound_message})
        elif json.loads(out.result or '{}').get('journal') == 'message_action':
            out.status = 'Pending'
        else:
            out.status = 'Uncertain'
        internal_save(out)
    from relay_core.ai.service import recoverable_runs
    from relay_core.ai.remote.site import expire_overdue, is_waiting
    expire_overdue()
    for name in recoverable_runs():
        if is_waiting(name):
            continue  # The AI service answers it, or expire_overdue fails it.
        frappe.enqueue('relay_core.automation.service.process', name=name, queue=QUEUE, timeout=180)
    for row in frappe.get_all('Relay Automation Outbox', filters={'status': 'Pending'}, fields=['name'], limit_page_length=20, order_by='creation asc'):
        frappe.enqueue('relay_core.automation.service.dispatch', name=row.name, queue=QUEUE, timeout=90)


@frappe.whitelist(methods=['POST'])
@ai_features.required
def takeover(contact, paused=1):
    require_access(manage=True)
    if str(paused) not in ('0', '1'):
        frappe.throw('Paused must be 0 or 1')
    from relay_core.permissions import readable_contact
    readable_contact(contact)
    doc = lock_contact(contact); doc.check_permission('read')
    doc.automation_generation = int(doc.automation_generation or 0) + 1
    doc.automation_paused = int(paused)
    doc.save(ignore_permissions=True)
    return {'paused': doc.automation_paused, 'generation': doc.automation_generation}


def process(name):
    # Two bounded model slots per site, one worker per run; database fencing
    # remains authoritative if a Redis lease expires.
    from relay_core.ai.remote.site import is_enabled
    if is_enabled():
        return process_run(name)  # The AI service bounds model calls; a job holds a worker only between turns.
    for slot in range(2):
        lease = locks.lock(f'relay-ai-slot:{slot}', timeout=240, blocking_timeout=0)
        if lease.acquire(blocking=False):
            try:
                return process_run(name)
            finally:
                try:
                    lease.release()
                except Exception:
                    pass
    # Durable Pending run is recovered later; no busy waiting or dropped event.


def process_run(name):
    from relay_core.ai.remote.site import transport
    run_lease = locks.lock(f'relay-ai-run:{name}', timeout=240, blocking_timeout=0)
    if not run_lease.acquire(blocking=False):
        return
    try:
        with transport(name):
            return _process(name)
    finally:
        try:
            run_lease.release()
        except Exception:
            pass


@frappe.whitelist(methods=['GET'])
@ai_features.required
def runs(query='', before=None, after=None):
    require_access(manage=True)
    from relay_core.api import validate_reference
    if not isinstance(query, str) or len(query) > 80 or before and after:
        frappe.throw('Invalid run search')
    filters = {}
    for value in (before, after):
        if value is not None:
            validate_reference(value, 'AR')
    if before or after:
        filters['name'] = ['<' if before else '>', before or after]
    options = {}
    if query.strip():
        pattern = '%' + '%'.join('\\' + c if c in '%_\\' else c for c in query.strip()) + '%'
        options['or_filters'] = [[field, 'like', pattern] for field in ('name', 'status', 'message')]
    rows = frappe.get_all('Relay Automation Run', filters=filters,
        fields=['name', 'message', 'status', 'ticket', 'reason', 'creation'],
        order_by='name desc' if before else 'name asc', page_length=51, **options)
    more = len(rows) > 50; rows = rows[:50]
    if before: rows.reverse()
    delivery = {}
    if rows:
        delivery = {row.run: row.status for row in frappe.get_all('Relay Automation Outbox', filters={'run': ['in', [row.name for row in rows]]}, fields=['run', 'status'], page_length=50)}
    from relay_core.permissions import readable_contact
    items=[]
    for row in rows:
        try:
            message=frappe.get_doc('Relay Message',row.message);message.check_permission('read')
            readable_contact(message.relay_contact)
        except frappe.PermissionError:continue
        transcript=frappe.db.get_value('Relay Automation Run',row.name,'transcript')
        items.append(dict(row,id=row.name,delivery=delivery.get(row.name,'No reply'),transcript=transcript,has_report=bool(frappe.db.get_value('Relay Automation Run',row.name,'report_scope'))))
    return {'items': items,
        'previous': {'before': rows[0].name} if rows and (more if before else bool(after)) else None,
        'next': {'after': rows[-1].name} if rows and (bool(before) if before else more) else None}
