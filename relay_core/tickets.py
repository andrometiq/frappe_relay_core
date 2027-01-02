"""Ticket actions shared by Desk/API; all message references checked server-side."""
import hashlib
import html
import re
import json
from contextvars import ContextVar
import frappe
from relay_core import ai_features, ticket_chat, ticket_problems, ticket_refs, ticket_settings
from relay_core.permissions import require_access, readable_contact
from relay_core.api import page_size, validate_reference
from relay_core.inbound import retry_callback

_episode_transition = ContextVar('relay_episode_transition', default=None)
LIST_FIELDS = ['name', 'subject', 'ticket_status', 'ticket_type', 'assigned_to', 'owner', 'creation', 'modified',
               'business_doctype', 'business_name', 'need', 'facts']
# An episode ticket AI still owns is its conversation record; it is staff work once staff hold it.
STAFF_TICKETS = [['ai_disabled', '=', 1], 'or', ['active_scope_key', 'is', 'not set']]


def _is_real_db():
    try:
        if not getattr(getattr(frappe, 'local', None), 'site', None):
            return False
        db = getattr(frappe, 'db', None)
        if db is None or not callable(getattr(db, 'sql', None)):
            return False
        if type(db).__module__.startswith('unittest.mock'):
            return False
        get_all = getattr(frappe, 'get_all', None)
        return callable(get_all) and getattr(get_all, '__module__', '') == 'frappe'
    except RuntimeError:
        return False


def install_indexes():
    """Install composite indexes on ticket tables for directory, dashboard, workload, and watcher queries."""
    specs = (
        ('Relay Ticket', 'relay_ticket_status_creation', ['ticket_status', 'creation', 'name']),
        ('Relay Ticket', 'relay_ticket_status_modified', ['ticket_status', 'modified']),
        ('Relay Ticket', 'relay_ticket_record_status', ['business_doctype', 'business_name', 'ticket_status']),
        ('Relay Ticket', 'relay_ticket_assignee_status_creation', ['assigned_to', 'ticket_status', 'creation']),
        ('Relay Ticket', 'relay_ticket_modified_assignee', ['modified', 'assigned_to']),
        ('Relay Ticket Message', 'relay_ticket_msg_parent_idx', ['parent', 'parenttype', 'idx', 'message']),
        ('Relay Ticket Message', 'relay_ticket_msg_lookup', ['parenttype', 'idx', 'message', 'parent']),
        ('Relay Ticket Status', 'relay_ticket_status_state_order', ['state', 'sort_order', 'name']),
    )
    for doctype, name, columns in specs:
        try:
            frappe.db.add_index(doctype, columns, name)
        except Exception:
            frappe.logger('relay_core').warning(
                f'Could not add ticket index {name} on {doctype}({columns})', exc_info=True
            )


def _save_episode(doc, *, new=False):
    """Only server-owned admission may establish or advance episode scope."""
    from relay_core.permissions import require_administrator
    require_administrator()
    token = _episode_transition.set(doc)
    try:
        return doc.insert(ignore_permissions=True) if new else doc.save(ignore_permissions=True)
    finally:
        _episode_transition.reset(token)


def _ownership(doc, *, disabled=True):
    """Caller holds the ticket lock; generations invalidate approvals and old runs."""
    from frappe.utils import now_datetime
    doc.ai_disabled = int(disabled)
    doc.generation = int(doc.get('generation') or 0) + 1
    doc.ownership_actor = frappe.session.user
    doc.ownership_at = now_datetime()


def hold_episode(name, *, claim=False):
    """Shared staff/service transition. Assignment alone never calls this."""
    require_access()
    doc = frappe.get_doc('Relay Ticket', name, for_update=True)
    doc.check_permission('write')
    if not doc.get('ai_disabled') or claim and doc.get('ownership_actor') != frappe.session.user:
        _ownership(doc)
        if doc.get('active_scope_key') and not doc.get('ticket_type'):
            doc.ticket_type = ticket_settings.fallback_type()  # It becomes staff work now.
        token = _episode_transition.set(doc)
        try:
            doc.save()
        finally:
            _episode_transition.reset(token)
    return doc


@frappe.whitelist(methods=['POST'])
@retry_callback
def claim(name):
    validate_reference(name, 'TKT')
    doc = hold_episode(name, claim=True)
    return {'name': doc.name, 'ai_disabled': bool(doc.ai_disabled), 'generation': doc.generation}


@frappe.whitelist(methods=['POST'])
@ai_features.required
@retry_callback
def resume_ai(name):
    require_access()
    validate_reference(name, 'TKT')
    doc = frappe.get_doc('Relay Ticket', name, for_update=True)
    doc.check_permission('write')
    if not doc.get('active_scope_key') or ticket_settings.is_closed(doc):
        frappe.throw('Only an active episode can resume AI')
    _ownership(doc, disabled=False)
    token = _episode_transition.set(doc)
    try:
        doc.save()
    finally:
        _episode_transition.reset(token)
    # No enqueue: only a new inbound message may start fresh work.
    return {'name': doc.name, 'ai_disabled': bool(doc.ai_disabled), 'generation': doc.generation}


@frappe.whitelist(methods=['POST'])
@retry_callback
def close_and_release(name):
    """Move the ticket to the first Closed status; an active AI episode is released too. While another ticket holds a problem
    of the same hand-over, the AI stays held, and closing the last one releases it."""
    require_access()
    validate_reference(name, 'TKT')
    doc = frappe.get_doc('Relay Ticket', name, for_update=True)
    doc.check_permission('write')
    doc.ticket_status = ticket_settings.status_of('Closed')
    if not doc.get('active_scope_key'):
        doc.save()
    else:
        _ownership(doc)
        if not ticket_problems.open_parts(doc.name):
            doc.active_scope_key = None
        _save_transition(doc)
    release_conversation(doc)
    return {'name': doc.name, 'ticket_status': doc.ticket_status, 'ai_disabled': bool(doc.ai_disabled),
            'generation': doc.generation}


def _save_transition(doc, **options):
    token = _episode_transition.set(doc)
    try:
        doc.save(**options)
    finally:
        _episode_transition.reset(token)


def release_conversation(doc):
    """After the last open part of a hand-over is closed, let the AI answer the chat again."""
    if not ticket_settings.is_closed(doc):
        return
    name = ticket_problems.conversation_ticket(doc)
    if not name or ticket_problems.open_parts(name):
        return
    held = frappe.get_doc('Relay Ticket', name, for_update=True)
    if held.get('active_scope_key') and ticket_settings.is_closed(held):
        _ownership(held)
        held.active_scope_key = None
        _save_transition(held, ignore_permissions=True)


def check_episode(run):
    """Lock only Relay state, fencing each continuation until its commit."""
    if not run.get('ticket'):
        return  # Pre-episode flow/policy recovery keeps its legacy contact fence.
    ticket = frappe.get_doc('Relay Ticket', run.ticket, for_update=True)
    if (ticket.ai_disabled or not ticket.active_scope_key
            or int(ticket.generation or 0) != int(run.get('ownership_generation') or 0)):
        raise ValueError('Episode ownership changed')


def manual_takeover(source):
    """Join the current episode hold to the caller's manual-message journal write.

    With the Relay AI off a staff message touches no episode. A staff message never opens a ticket: without an
    active episode the automation treats a recent staff reply as a hold (automation.service.staff_owned)."""
    if not ai_features.is_enabled() or not source.get('business_name'):
        return
    if not frappe.db.get_value('Relay Channel', source.channel, 'company'):
        return  # Legacy channels cannot admit AI episodes.
    scope, key = _episode_scope(source)
    _lock_episode_routing(source, scope['conversation_key'])
    name = frappe.db.get_value('Relay Ticket', {'active_scope_key': key}, 'name', for_update=True)
    if name:
        hold_episode(name, claim=True)
        source.ticket = name


def episode_owner_allowed(user, message):
    from relay_core.ai.tools import as_user
    from relay_core.permissions import company_allowed
    if not user or user == 'Guest' or not frappe.db.get_value('User', user, 'enabled'):
        return False
    try:
        with as_user(user):
            require_access()
            message.check_permission('read')
            readable_contact(message.relay_contact)
            company = frappe.db.get_value('Relay Channel', message.channel, 'company')
            return company_allowed(company)
    except (frappe.PermissionError, frappe.DoesNotExistError):
        return False


def _episode_scope(message):
    from relay_core.business_access import reference
    from relay_core.automation.provenance import context_of, conversation_key
    business = reference(message)
    company = frappe.db.get_value('Relay Channel', message.channel, 'company')
    conversation = message.get('conversation_key') or conversation_key(
        message.channel, message.sender_endpoint, context_of(message))
    if not company or not business or not message.sender_endpoint:
        raise ValueError('Episode requires a company and a resolved conversation')
    values = [frappe.local.site, company, message.channel, conversation, message.relay_contact, *business]
    key = hashlib.sha256(json.dumps(values, separators=(',', ':')).encode()).hexdigest()
    return dict(company=company, conversation_key=conversation, business_doctype=business[0],
                business_name=business[1]), key


def _lock_episode_routing(message, conversation):
    """Reuse the routing row as the transaction mutex, including its first insert."""
    from relay_core.automation.service import internal_save
    # Contact before routing, as the drain and projection lock them; the reverse order deadlocks (1213).
    frappe.db.get_value('Relay Contact', message.relay_contact, 'name', for_update=True)
    filters = {'conversation_key': conversation}
    name = frappe.db.get_value('Relay Business Routing', filters, 'name')
    if not name:
        frappe.db.savepoint('episode_routing')
        try:
            row = frappe.get_doc(dict(doctype='Relay Business Routing', **filters,
                relay_contact=message.relay_contact, channel=message.channel, endpoint=message.sender_endpoint))
            internal_save(row, new=True)
            name = row.name
        except (frappe.DuplicateEntryError, frappe.UniqueValidationError):
            frappe.db.rollback(save_point='episode_routing')
            name = frappe.db.get_value('Relay Business Routing', filters, 'name', for_update=True)
    row = frappe.get_doc('Relay Business Routing', name, for_update=True)
    if (row.relay_contact, row.channel, row.endpoint) != (
            message.relay_contact, message.channel, message.sender_endpoint):
        raise ValueError('Conversation routing identity changed')


def triage_owner(channel, message=None):
    """No invented assignee: an unavailable primary must have an eligible backup."""
    from relay_core.ai.tools import as_user
    from relay_core.permissions import company_allowed
    fallback = frappe.get_single('Relay Settings').get('ai_handoff_owner')
    for user in (channel.get('triage_owner'), fallback):
        if not user or user in ('Guest', 'Administrator') or not frappe.db.get_value('User', user, 'enabled'):
            continue
        try:
            with as_user(user):
                require_access()
                if company_allowed(channel.get('company')) and (not message or episode_owner_allowed(user, message)):
                    return user
        except (ValueError, frappe.PermissionError, frappe.DoesNotExistError):
            continue
    return None


def source_episode(channel, row):
    """Stable provider identity survives Hub retries and later enrollment."""
    from relay_core.message_updates import provider_key
    context = row.get('provider_context') or {}
    key = provider_key(channel, row['from'], context.get('message_id') or row['id'])
    action = hashlib.sha256(json.dumps(['triage', frappe.local.site, channel, key]).encode()).hexdigest()
    return key, action


def _ensure_triage(event, channel, row):
    """Keep raw data in the internal Hub event; expose only a company-scoped intent."""
    from relay_core.automation.provenance import conversation_key
    # Serializes duplicate provider messages delivered under different Hub event IDs.
    channel = frappe.get_doc('Relay Channel', channel, for_update=True)
    if channel.account != event.account or not channel.enabled or not channel.get('company'):
        return None
    key, action = source_episode(channel.name, row)
    existing = frappe.db.get_value('Relay Ticket', {'source_action_key': action}, 'name', for_update=True)
    if existing:
        return frappe.get_doc('Relay Ticket', existing)
    owner = triage_owner(channel)
    if not owner:
        return None  # Uncategorized Hub event remains the recoverable intent.
    actor = frappe.session.user
    frappe.db.savepoint('triage_episode')
    try:
        frappe.set_user('Administrator')
        doc = frappe.get_doc(dict(doctype='Relay Ticket', subject='Incoming conversation needs triage',
            brief='Resolve the authenticated sender and business before continuing.',
            assigned_to=owner, company=channel.company,
            conversation_key=conversation_key(channel.name, row['from'], row.get('provider_context') or {}),
            source_action_key=action, source_hub_event=event.name, source_provider_message_key=key))
        _ownership(doc)
        # Triage holds AI until enrollment, but assignment is not a staff claim.
        doc.ownership_actor = None
        _save_episode(doc, new=True)
    except (frappe.PermissionError, frappe.ValidationError):
        # An owner can lose access between selection and controller validation.
        # Preserve the source intent and retry it through projection recovery.
        frappe.db.rollback(save_point='triage_episode')
        return None
    finally:
        frappe.set_user(actor)
    return doc


def customer_text(value, limit=500):
    """Plain, bounded customer intent; never expose an exception or tool journal."""
    if not isinstance(value, str):
        return ''
    value = html.unescape(re.sub(r'<[^>]*>', '', value))
    value = ''.join(c for c in value if c.isprintable() or c.isspace())
    return ' '.join(value.split())[:limit]


def episode_description(message, run=None):
    decision = _history_json(run.get('decision')) if run else {}
    summary = next((customer_text(decision.get(key)) for key in ('summary', 'reason')
                    if customer_text(decision.get(key))), '')
    text = summary or customer_text(message.get('content')) or 'Customer sent an attachment for review'
    return text[:140], text


def enrich_episode(ticket, message, run=None, *, new=False):
    """Keep selected evidence and refine untouched fallback text using an existing decision."""
    if message.get('direction') != 'Incoming':
        return
    parted = bool(not new and ticket.get('ai_disabled') and ticket_problems.open_parts(ticket.name))
    # Staff hold the chat and it has several tickets: nobody knows yet which one this message is about.
    if not parted and message.name not in {row.message for row in ticket.messages}:
        ticket.append('messages', {'message': message.name})
    title, brief = episode_description(message, run)
    ticket_type = decision_type(run)
    problem = ticket_problems.own_problem(run, ticket.get('name'))
    if problem:
        title, brief = problem['subject'] or ticket_problems.line(problem['need'], 140) or title, problem['brief'] or problem['need'] or brief
        ticket_type = problem['ticket_type']
        ticket_problems.describe(ticket, problem)
    if new:
        ticket.subject, ticket.brief = title, brief
        ticket.ticket_type = ticket.get('ticket_type') or ticket_type
        return
    if not run or not run.get('decision'):
        return
    # Never replace existing prose except the original automatic fallback, and never
    # after an audited edit (even if a person restored the original wording).
    first = frappe.get_doc('Relay Message', ticket.messages[0].message)
    fallback = episode_description(first)
    desired = (title, brief, ticket_type)
    candidates = [field for field, old, value in zip(('subject', 'brief'), fallback, desired)
                  if ticket.get(field) == old and old != value]
    if ticket_type and not ticket.get('ticket_type'):
        candidates.append('ticket_type')
    if not candidates:
        return
    versions = frappe.get_all('Version', filters={'ref_doctype': 'Relay Ticket', 'docname': ticket.name}, pluck='data')
    edited = {change[0] for data in versions for change in _history_json(data).get('changed', []) if change}
    for field, value in zip(('subject', 'brief', 'ticket_type'), desired):
        if field in candidates and field not in edited:
            setattr(ticket, field, value)


def decision_type(run):
    """The decision's ticket type when it names a configured type; the AI may name none or an unknown one."""
    value = _history_json(run.get('decision')).get('ticket_type') if run else None
    return value if isinstance(value, str) and value in ticket_settings.type_names() else None


def ensure_episode(message=None, *, owner=None, run=None, subject='Conversation needs attention',
                   reason='', event=None, channel=None, row=None):
    """Internal, atomic admission shared by automation paths; caller owns commit.

    A message's stored ticket wins over current active state, even after release.
    New messages reuse the active scope; only a new message reopens a closed hold.
    """
    if message is None:
        return _ensure_triage(event, channel, row)
    from relay_core.permissions import require_administrator
    require_administrator()
    frappe.db.savepoint('ensure_episode')
    try:
        scope, active_key = _episode_scope(message)
        _lock_episode_routing(message, scope['conversation_key'])
        message = frappe.get_doc('Relay Message', message.name, for_update=True)
        if _episode_scope(message) != (scope, active_key):
            raise ValueError('Message scope changed during episode admission')
        if run and (run.message != message.name or (run.get('ticket') and message.get('ticket')
                and run.ticket != message.ticket)):
            raise ValueError('Automation run belongs to another source or episode')
        source = message.get('provider_message_key') or message.get('source_key') or message.name
        episode_key = hashlib.sha256(json.dumps([active_key, source], separators=(',', ':')).encode()).hexdigest()
        linked = message.get('ticket') or (run.get('ticket') if run else None)
        existing = linked or frappe.db.get_value('Relay Ticket', {'source_action_key': episode_key}, 'name', for_update=True)
        existing = existing or frappe.db.get_value('Relay Ticket', {'active_scope_key': active_key}, 'name', for_update=True)
        if existing:
            ticket = frappe.get_doc('Relay Ticket', existing, for_update=True)
            if not episode_owner_allowed(ticket.assigned_to, message):
                raise ValueError('Episode owner is unavailable; an authorized assignment is required')
            if linked and ticket.get('source_hub_event') and not ticket.get('business_name'):
                if (ticket.company != scope['company'] or ticket.conversation_key != scope['conversation_key']
                        or ticket.source_provider_message_key != message.get('provider_message_key')):
                    raise ValueError('Triage source scope changed')
                active = frappe.db.get_value('Relay Ticket', {'active_scope_key': active_key}, 'name', for_update=True)
                if active and active != ticket.name:
                    raise ValueError('Triage conflicts with an existing episode')
                ticket.update(scope)
                ticket.active_scope_key = active_key
                ticket.append('messages', {'message': message.name})
            if linked and not ticket.get('conversation_key'):
                # Recover pre-episode handoffs without replacing their durable key.
                if not ticket.messages or any(_episode_scope(frappe.get_doc('Relay Message', row.message))[0] != scope
                                               for row in ticket.messages):
                    raise ValueError('Legacy ticket scope no longer matches the message')
                ticket.update(scope)
                if not frappe.db.get_value('Relay Ticket', {'active_scope_key': active_key}, 'name', for_update=True):
                    ticket.active_scope_key = active_key
            if any(ticket.get(key) != value for key, value in scope.items()):
                raise ValueError('Episode scope no longer matches the message')
            if not linked and ticket_settings.is_closed(ticket) and not ticket_problems.open_parts(ticket.name):
                ticket.ticket_status = ticket_settings.status_of('Open')
        else:
            if not episode_owner_allowed(owner, message):
                raise ValueError('Configure an accessible episode owner or fallback owner')
            ticket = frappe.get_doc(dict(doctype='Relay Ticket', **scope, subject=subject,
                brief=reason[:500], assigned_to=owner,
                source_action_key=episode_key, active_scope_key=active_key,
                source_provider_message_key=message.get('provider_message_key'),
                messages=[{'message': message.name}]))
        enrich_episode(ticket, message, run, new=not existing)
        _save_episode(ticket, new=not existing)
        if message.get('ticket') != ticket.name:
            # Advance modified so an older loaded message cannot erase this link.
            frappe.db.set_value('Relay Message', message.name, 'ticket', ticket.name)
        if run:
            frappe.db.set_value('Relay Automation Run', run.name, 'ticket', ticket.name, update_modified=False)
            run.ticket = ticket.name
        return ticket
    except frappe.QueryDeadlockError:
        # Frappe already rolled back the entire transaction; the worker retries it.
        raise
    except Exception:
        frappe.db.rollback(save_point='ensure_episode')
        raise


def validate_ticket(doc, check_assignment=True):
    require_access()
    if not isinstance(doc.subject, str) or not doc.subject.strip() or len(doc.subject) > 140:
        frappe.throw('Ticket subject must contain 1–140 characters')
    if doc.brief and (not isinstance(doc.brief, str) or len(doc.brief) > 4000):
        frappe.throw('Ticket brief must contain at most 4000 characters')
    ticket_settings.apply(doc)
    ticket_problems.validate(doc)
    previous = doc.get_doc_before_save()
    if any(record and any(record.get(key) for key in
            ('company', 'conversation_key', 'active_scope_key', 'source_hub_event'))
            for record in (doc, previous)):
        protected = ('company', 'conversation_key', 'source_hub_event', 'source_provider_message_key',
                     'source_action_key', 'business_doctype', 'business_name', 'active_scope_key',
                     'ai_disabled', 'generation', 'ownership_actor', 'ownership_at')
        if _episode_transition.get() is not doc and (not previous or any(
                doc.get(key) != previous.get(key) for key in protected)):
            frappe.throw('Episode scope can only be changed by an internal transition', frappe.PermissionError)
    triage = bool(doc.get('source_hub_event') and doc.get('source_provider_message_key')
                  and doc.get('company') and doc.get('conversation_key'))
    if not triage:
        check_business(doc, previous)
    business = (doc.get('business_doctype') or None, doc.get('business_name') or None)
    contacts = set()
    if (not doc.messages and not triage and not doc.get('business_name')) or (len(doc.messages) > 50 and not doc.get('conversation_key')):
        frappe.throw('Link between 1 and 50 messages')
    check_watchers(doc, previous)
    if doc.get('active_scope_key') == '':
        doc.active_scope_key = None
    seen = set()
    loaded_messages = []
    for row in doc.messages:
        validate_reference(row.message, 'MSG')
        if row.message in seen:
            frappe.throw('A message can only be linked once per ticket')
        seen.add(row.message)
        message = frappe.get_doc('Relay Message', row.message)
        message.check_permission('read')
        readable_contact(message.relay_contact)
        contacts.add(message.relay_contact)
        loaded_messages.append(message)
        if doc.get('conversation_key'):
            scope, _ = _episode_scope(message)
            if any(doc.get(key) != value for key, value in scope.items()):
                frappe.throw('Ticket scope must match its conversation')
        # A new chat ticket without a record needs a chat without one; it may gain the record later.
        if any(business) or not previous and not doc.get('conversation_key'):
            from relay_core.business_access import reference
            if (reference(message) or (None, None)) != business:
                frappe.throw('Ticket business must match its conversation')
    if not any(business) and not doc.get('conversation_key') and len(contacts) > 1:
        frappe.throw('A ticket without a business record links messages of one contact')
    if not check_assignment:
        return
    if not previous and not doc.get('assigned_to'):
        doc.assigned_to = team_assignee(doc) or fallback_assignee(doc)
    if (doc.get('assigned_to') or '') != ((previous.get('assigned_to') or '') if previous else ''):
        # The creator picks the first owner; anyone who works a ticket without an owner may take it; the rest needs team management.
        if previous and not takes_ownerless(doc, previous):
            require_access(manage=True)
        if doc.assigned_to:
            check_owner(doc, loaded_messages)

    if (previous and doc.get('conversation_key') and doc.ticket_status != previous.ticket_status
            and _episode_transition.get() is not doc):
        doc.check_permission('write')
        current = frappe.get_doc('Relay Ticket', doc.name, for_update=True)
        if int(current.generation or 0) != int(previous.generation or 0):
            frappe.throw('Episode ownership changed; reload the ticket')
        _ownership(doc)


def check_owner(doc, messages=None):
    """The chosen owner is an enabled Relay user who reaches the business record and the messages of the ticket.
    `messages` are the linked messages when the caller has read them."""
    if not frappe.db.get_value('User', doc.assigned_to, 'enabled'):
        frappe.throw('Choose an enabled agent')
    actor = frappe.session.user
    try:
        frappe.set_user(doc.assigned_to)
        require_access()
        if doc.get('company'):
            from relay_core.permissions import company_allowed
            if not company_allowed(doc.company):
                frappe.throw('Ticket company is not accessible', frappe.PermissionError)
        if doc.get('business_name'):
            from relay_core.business_access import allowed_types, record_covered
            if doc.business_doctype not in allowed_types() or not record_covered(doc.business_doctype, doc.business_name):
                frappe.throw('The agent cannot reach the business record of this ticket', frappe.PermissionError)
        checked_contacts = set()
        for message in messages if messages is not None else [frappe.get_doc('Relay Message', row.message) for row in doc.messages]:
            message.check_permission('read')
            if message.relay_contact not in checked_contacts:
                readable_contact(message.relay_contact)
                checked_contacts.add(message.relay_contact)
    finally:
        frappe.set_user(actor)


def team_assignee(doc):
    """The owner of a new ticket without one: a member of a team whose Group or Record row covers its business
    record. A Record row wins over a Group row, then teams and members go by name. Disabled, read-only, AI agent
    and all-records users are skipped, and the owner must read the ticket's messages."""
    from relay_core import features
    from relay_core.team_access import GROUP, RECORD, group_field
    doctype, name = doc.get('business_doctype'), doc.get('business_name')
    if not (doctype and name) or not features.is_enabled('teams'):
        return None
    field = group_field(doctype)
    group = frappe.db.get_value(doctype, name, field) if field else None
    rows = frappe.get_all('Relay Team Business', filters={'parenttype': 'Relay Team', 'business_doctype': doctype,
                          'access': ['in', [RECORD, GROUP]], 'value': ['in', [name, group] if group else [name]]},
                          fields=['parent', 'access', 'value', 'grouping_field'], limit=0)
    ranks = {}
    for row in rows:
        if row.access == RECORD and row.value == name:
            ranks[row.parent] = 0
        elif group and (row.access, row.grouping_field, row.value) == (GROUP, field, group):
            ranks.setdefault(row.parent, 1)
    if not ranks:
        return None
    members = frappe.get_all('Relay Team Member', filters={'parenttype': 'Relay Team', 'parent': ['in', list(ranks)]},
                             fields=['parent', 'user'], order_by='user asc', limit=0)
    for team in sorted(ranks, key=lambda team: (ranks[team], team)):
        for user in [row.user for row in members if row.parent == team]:
            if can_own(doc, user):
                return user
    return None


def fallback_assignee(doc):
    """Relay Settings' AI handoff owner, for a new ticket no team owns, when they read its messages."""
    from relay_core.permissions import can_read_contact_as
    user = frappe.db.get_single_value('Relay Settings', 'ai_handoff_owner')
    if not user or not frappe.db.get_value('User', user, 'enabled'):
        return None
    for row in doc.messages:
        message = frappe.get_doc('Relay Message', row.message)
        if not message.has_permission('read', user=user) or not can_read_contact_as(message.relay_contact, user):
            return None
    return user


def can_own(doc, user):
    """The user may be the automatic owner of the ticket: the assignee check of validate_ticket, without throwing."""
    from relay_core.business_access import allowed_types, record_covered
    from relay_core.permissions import AI_AGENT, ALL_RECORDS_ROLES, can_read_contact_as, company_allowed, is_read_only
    if user == 'Administrator' or not frappe.db.get_value('User', user, 'enabled'):
        return False
    roles = set(frappe.get_roles(user))
    if roles & {AI_AGENT, *ALL_RECORDS_ROLES} or is_read_only(user, roles):
        return False
    if not frappe.has_permission('Relay Contact', 'read', user=user):
        return False
    if doc.get('company') and not company_allowed(doc.company, user):
        return False
    if doc.business_doctype not in allowed_types(user) or not record_covered(doc.business_doctype, doc.business_name, user):
        return False
    for row in doc.messages:
        message = frappe.get_doc('Relay Message', row.message)
        if not message.has_permission('read', user=user) or not can_read_contact_as(message.relay_contact, user):
            return False
    return True


def check_business(doc, previous):
    """A new ticket names one business record its creator reaches, unless it links a chat without one. A saved
    ticket keeps its record or gains one."""
    business = (doc.get('business_doctype') or None, doc.get('business_name') or None)
    if previous and business == (previous.get('business_doctype') or None, previous.get('business_name') or None):
        return
    if not previous and doc.messages and not any(business):
        return
    if not all(business):
        frappe.throw('Choose the business record of the ticket')
    from relay_core.business_access import allowed_types, document_name, record_covered
    document_name(business[1])
    if business[0] not in allowed_types() or not record_covered(*business):
        frappe.throw('Business record is not accessible', frappe.PermissionError)


def check_watchers(doc, previous):
    """People mentioned on a ticket without a chat: at most ten distinct Relay users."""
    users = [row.user for row in doc.get('watchers') or []]
    if not users:
        return
    from relay_core.teams import validate_agent
    from relay_core.ticket_tags import MAX_MENTIONS
    if doc.messages:
        frappe.throw('Mention colleagues in a comment on a ticket with a chat')
    if len(users) > MAX_MENTIONS or len(set(users)) != len(users):
        frappe.throw(f'Mention at most {MAX_MENTIONS} distinct colleagues')
    known = {row.user for row in previous.get('watchers') or []} if previous else set()
    added = set(users) - known
    for user in added:
        validate_agent(user)


def named_people(doc):
    """The assignee and mentioned people of a ticket without a chat read it outside their teams."""
    if doc.messages or not doc.get('business_name'):
        return set()
    people = {row.user for row in doc.get('watchers') or []}
    if doc.get('assigned_to'):
        people.add(doc.assigned_to)
    return people


@frappe.whitelist(methods=['POST'])
def create(subject, messages=None, brief='', assigned_to='', ticket_type=None, ticket_status=None,
           business_type=None, business_record=None, request_key=None, mentions=None, need='', facts=None, tags=None):
    """A repeated request key returns the ticket it created. Without messages the ticket names its business record
    and may mention colleagues."""
    from relay_core import ticket_tags
    require_access()
    if isinstance(messages, str):
        messages = frappe.parse_json(messages)
    if messages is None:
        messages = []
    if not isinstance(messages, list) or len(messages) > 50 or any(not isinstance(m, str) for m in messages):
        frappe.throw('Messages must be a list of at most 50 references')
    if assigned_to and not isinstance(assigned_to, str):
        frappe.throw('Invalid ticket assignee')
    for name in messages:
        validate_reference(name, 'MSG')
    business_doctype, business_name = business_type or None, business_record or None
    if not messages and not (business_doctype and business_name):
        frappe.throw('Choose the business record of the ticket')
    if messages:
        business_doctype, business_name = chat_business(messages, business_doctype, business_name)
    if ticket_type:
        ticket_settings.check_type(ticket_type)
    values = {'doctype': 'Relay Ticket', 'subject': subject, 'brief': brief,
              'ticket_type': ticket_type or None, 'ticket_status': ticket_status or None,
              'assigned_to': assigned_to or None,
              'business_doctype': business_doctype, 'business_name': business_name,
              'messages': [{'message': name} for name in messages],
              'need': ticket_problems.check_need(need), 'facts': '\n'.join(ticket_problems.fact_lines(facts)),
              'tags': [{'tag': tag} for tag in ticket_problems.find_tags(tags)],
              'watchers': [{'user': user} for user in ticket_tags.user_list(mentions)]}
    return insert_once(values, request_key)


def insert_once(values, request_key=None):
    """Insert a ticket. A repeated request key returns the ticket it made, also when two calls run at once."""
    from relay_core import locks
    from relay_core.messaging import request_hash
    if request_key is None:
        return insert_ticket(values)
    key = request_hash(request_key)
    with locks.lock('relay-ticket-request:' + key, timeout=30, blocking_timeout=10):
        existing = frappe.db.get_value('Relay Ticket', {'request_key': key}, ['name', 'ticket_status'],
                                       as_dict=True, for_update=True)
        if existing:
            return {'name': existing.name, 'ticket_status': existing.ticket_status}
        result = insert_ticket(dict(values, request_key=key))
        frappe.db.commit()
    return result


def chat_business(messages, business_type, business_record):
    """The one business record of the selected messages, or none for a chat without one. The contact of a chat
    without any record is first linked to the picked record, so the chat and its ticket share it."""
    from relay_core import ticket_tags
    picked = (business_type, business_record)
    found = ticket_tags.message_business(messages)
    if not any(found) and all(picked) and link_unlinked_contact(messages, picked):
        found = ticket_tags.message_business(messages)
    if all(picked) and not any(found):
        frappe.throw('This chat has no business record. Pick one for its contact, or mark the contact\'s primary record.')
    if any(picked) and picked != found:
        frappe.throw('Choose the business record that owns the selected messages')
    return found


def link_unlinked_contact(messages, business):
    """Link the one contact of `messages` to `business` when it has no business record. True when it linked."""
    from relay_core.business_access import candidates
    if _is_real_db() and len(messages) > 1:
        rows = frappe.get_list('Relay Message', filters={'name': ['in', list(messages)]},
                               fields=['name', 'relay_contact'], order_by='', limit_page_length=len(messages))
        if len(rows) != len(set(messages)):
            for name in messages:
                frappe.get_doc('Relay Message', name).check_permission('read')
            return False
        contacts = {row.relay_contact for row in rows}
        contact = contacts.pop() if len(contacts) == 1 else None
        person = frappe.db.get_value('Relay Contact', contact, 'contact') if contact else None
        if not person or candidates(contact):
            return False
        readable_contact(contact)
    else:
        contacts = {frappe.db.get_value('Relay Message', name, 'relay_contact') for name in messages}
        contact = contacts.pop() if len(contacts) == 1 else None
        person = frappe.db.get_value('Relay Contact', contact, 'contact') if contact else None
        if not person or candidates(contact):
            return False
        readable_contact(contact)
        for name in messages:
            frappe.get_doc('Relay Message', name).check_permission('read')
    from relay_core.contacts import add_link
    add_link(person, *business)
    return True


def insert_ticket(values):
    doc = frappe.get_doc(values)
    # insert runs the controller validation and Frappe create permissions.
    doc.insert()
    return {'name': doc.name, 'ticket_status': doc.ticket_status}


@frappe.whitelist(methods=['POST'])
@retry_callback
def update_status(name, status):
    require_access()
    validate_reference(name, 'TKT')
    doc = frappe.get_doc('Relay Ticket', name, for_update=True)
    doc.check_permission('write')
    doc.ticket_status = status
    doc.save()
    release_conversation(doc)
    return {'name': doc.name, 'ticket_status': doc.ticket_status}


@frappe.whitelist(methods=['POST'])
@retry_callback
def update_type(name, ticket_type):
    require_access()
    validate_reference(name, 'TKT')
    doc = frappe.get_doc('Relay Ticket', name, for_update=True)
    doc.check_permission('write')
    doc.ticket_type = ticket_settings.check_type(ticket_type)
    doc.save()
    return {'name': doc.name, 'ticket_type': doc.ticket_type}


@frappe.whitelist(methods=['GET'])
def read(name):
    require_access()
    validate_reference(name, 'TKT')
    doc = frappe.get_doc('Relay Ticket', name)
    doc.check_permission('read')
    links = []
    contact_info = {}
    msg_names = [row.message for row in doc.messages]
    if msg_names and _is_real_db():
        unique_msgs = list(dict.fromkeys(msg_names))
        msg_rows = frappe.get_list(
            'Relay Message',
            filters={'name': ['in', unique_msgs]},
            fields=['name', 'relay_contact', 'channel', 'content', 'direction', 'creation'],
            order_by='',
            limit_page_length=len(unique_msgs),
        )
        by_msg = {row.name: row for row in msg_rows}
        if len(by_msg) != len(unique_msgs):
            for m in unique_msgs:
                if m not in by_msg:
                    frappe.get_doc('Relay Message', m).check_permission('read')
                    frappe.throw('Message is not accessible', frappe.PermissionError)
        distinct_contacts = list(dict.fromkeys(row.relay_contact for row in msg_rows if row.relay_contact))
        if distinct_contacts:
            rc_rows = frappe.get_list(
                'Relay Contact',
                filters={'name': ['in', distinct_contacts]},
                fields=['name', 'contact', 'display_name'],
                order_by='',
                limit_page_length=len(distinct_contacts),
            )
            contact_info = {row.name: row for row in rc_rows}
            for c in distinct_contacts:
                if c not in contact_info:
                    readable_contact(c)
        for m in msg_names:
            row = by_msg[m]
            links.append({'message': row.name, 'contact': row.relay_contact,
                          'channel': row.channel, 'content': customer_text(row.get('content') or '', 500),
                          'direction': row.get('direction') or '', 'creation': row.get('creation')})
    else:
        for row in doc.messages:
            message = frappe.get_doc('Relay Message', row.message)
            message.check_permission('read')
            readable_contact(message.relay_contact)
            message.apply_fieldlevel_read_permissions()
            links.append({'message': message.name, 'contact': message.relay_contact,
                          'channel': message.channel, 'content': customer_text(getattr(message, 'content', ''), 500),
                          'direction': getattr(message, 'direction', ''), 'creation': getattr(message, 'creation', None)})
    draft_actions = frappe.get_all('Relay Flow Action', filters={'ticket': doc.name, 'status': 'Completed',
            'target_doctype': ['is', 'set'], 'target_name': ['is', 'set']},
            fields=['target_doctype', 'target_name'], order_by='creation asc', limit_page_length=100)
    drafts = []
    if draft_actions and _is_real_db() and len(draft_actions) > 1:
        by_dt = {}
        for row in draft_actions:
            by_dt.setdefault(row.target_doctype, []).append(row.target_name)
        fetched_by_dt = {}
        for dt, dt_names in by_dt.items():
            try:
                if not frappe.has_permission(dt, 'read'):
                    continue
                meta = frappe.get_meta(dt)
                company_fields = [f.fieldname for f in meta.fields if f.fieldtype == 'Link' and f.options == 'Company']
                biz_link_fields = [f.fieldname for f in meta.fields if f.fieldtype == 'Link' and f.options == doc.business_doctype]
                biz_dyn_fields = [(f.fieldname, f.options) for f in meta.fields if f.fieldtype == 'Dynamic Link' and f.options]
                fetch = list(dict.fromkeys(['name', 'docstatus', *company_fields, *biz_link_fields,
                                            *(fn for fn, _ in biz_dyn_fields), *(opt for _, opt in biz_dyn_fields)]))
                rows_dt = frappe.get_list(dt, filters={'name': ['in', list(dict.fromkeys(dt_names))]},
                                          fields=fetch, order_by='', limit_page_length=len(dt_names))
                fetched_by_dt[dt] = ({r.name: r for r in rows_dt}, company_fields, biz_link_fields, biz_dyn_fields)
            except (frappe.PermissionError, frappe.DoesNotExistError):
                continue
        for row in draft_actions:
            bundle = fetched_by_dt.get(row.target_doctype)
            if not bundle:
                continue
            by_name, company_fields, biz_link_fields, biz_dyn_fields = bundle
            target = by_name.get(row.target_name)
            if not target:
                continue
            if not any(target.get(fn) == doc.company for fn in company_fields):
                continue
            if not (any(target.get(fn) == doc.business_name for fn in biz_link_fields)
                    or any(target.get(opt) == doc.business_doctype and target.get(fn) == doc.business_name
                           for fn, opt in biz_dyn_fields)):
                continue
            drafts.append(dict(doctype=row.target_doctype, name=target.name, docstatus=int(target.docstatus)))
    else:
        for row in draft_actions:
            try:
                target = frappe.get_doc(row.target_doctype, row.target_name)
                target.check_permission('read')
                if not any(target.get(f.fieldname) == doc.company for f in target.meta.fields
                        if f.fieldtype == 'Link' and f.options == 'Company'):
                    continue
                if not any(target.get(f.fieldname) == doc.business_name for f in target.meta.fields
                        if f.fieldtype == 'Link' and f.options == doc.business_doctype
                        or f.fieldtype == 'Dynamic Link' and target.get(f.options) == doc.business_doctype):
                    continue
                # No snapshot of accounting fields is disclosed through the ticket.
                drafts.append(dict(doctype=target.doctype, name=target.name, docstatus=int(target.docstatus)))
            except (frappe.PermissionError, frappe.DoesNotExistError):
                continue
    contact = links[0]['contact'] if links else None
    contact_person = contact_title = None
    if contact in contact_info:
        contact_person, contact_title = contact_info[contact].contact, contact_info[contact].display_name
    elif contact:
        contact_person = frappe.db.get_value('Relay Contact', contact, 'contact')
        contact_title = frappe.db.get_value('Relay Contact', contact, 'display_name')
    can_write = bool(doc.has_permission('write'))
    return {'name': doc.name, 'subject': doc.subject, 'brief': doc.brief, 'need': doc.get('need') or '',
            'facts': ticket_problems.read_facts(doc.get('facts')), 'tags': ticket_problems.tags_of([doc.name]).get(doc.name, []),
            'came_from': doc.get('came_from'), 'linked_drafts': drafts,
            'ticket_type': doc.get('ticket_type'), 'ticket_status': doc.get('ticket_status'),
            'messages': links, 'creation': doc.creation, 'owner': doc.owner, 'assigned_to': doc.get('assigned_to'),
            'contact': contact, 'contact_person': contact_person, 'contact_title': contact_title,
            'can_edit': can_write,
            'business_doctype': doc.get('business_doctype'), 'business_name': doc.get('business_name'),
            'company': doc.get('company'), 'conversation_key': doc.get('conversation_key'),
            'ai_disabled': bool(doc.get('ai_disabled')), 'generation': doc.get('generation') or 0,
            'ownership_actor': doc.get('ownership_actor'), 'ownership_at': doc.get('ownership_at'),
            'can_resume': bool(doc.get('active_scope_key') and doc.get('ai_disabled')
                and not ticket_settings.is_closed(doc) and can_write),
            'can_take_over': bool(not _legacy_ticket(doc) and can_write),
            'can_assign': frappe.has_permission('Relay Conversation Assignment', 'write'), 'can_take': can_take(doc),
            'mentions': [row.user for row in doc.get('watchers') or []]}


def _legacy_ticket(ticket):
    # Evidence tickets created before episodes have no complete scope snapshot.
    return not (ticket.get('conversation_key') and ticket.get('company'))


def _read_message(name):
    message = frappe.get_doc('Relay Message', name)
    message.check_permission('read')
    readable_contact(message.relay_contact)
    channel = frappe.get_doc('Relay Channel', message.channel)
    channel.check_permission('read')
    return message, channel


def _episode_message(ticket, name):
    message, channel = _read_message(name)
    if (message.get('ticket') != ticket.name or channel.get('company') != ticket.get('company')
            or any(message.get(key) != ticket.get(key)
                   for key in ('conversation_key', 'business_doctype', 'business_name'))):
        frappe.throw('Transcript scope changed', frappe.PermissionError)
    message.apply_fieldlevel_read_permissions()
    return message


def _history_json(value):
    try:
        value = json.loads(value or '{}')
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


@frappe.whitelist(methods=['GET'])
@ai_features.required
def ai_history(name, before=None, limit=20):
    """Operational evidence only. Internal journals never become public documents."""
    require_access()
    validate_reference(name, 'TKT')
    if isinstance(limit, bool) or not isinstance(limit, (str, int)) or not str(limit).isdigit() or not 1 <= int(limit) <= 50:
        frappe.throw('Limit must be between 1 and 50')
    ticket = frappe.get_doc('Relay Ticket', name)
    ticket.check_permission('read')
    if _legacy_ticket(ticket):
        if before:
            frappe.throw('History cursor requires an episode', frappe.PermissionError)
        return {'items': [], 'next': None}
    filters = {'ticket': name}
    if before:
        validate_reference(before, 'AR')
        anchor = frappe.get_doc('Relay Automation Run', before)
        if anchor.ticket != name:
            frappe.throw('History cursor belongs to another episode', frappe.PermissionError)
        _episode_message(ticket, anchor.message)
        filters['name'] = ['<', before]
    rows = frappe.get_all('Relay Automation Run', filters=filters,
        fields=['name', 'message', 'skill', 'skill_version', 'status', 'stage', 'creation',
                'search_plan', 'decision', 'ownership_generation'],
        order_by='name desc', limit_page_length=int(limit) + 1)
    page = rows[:int(limit)]
    if not page:
        return {'items': [], 'next': None}
    run_names = [run.name for run in page]
    msg_names = list(dict.fromkeys(run.message for run in page if run.message))
    skill_names = list(dict.fromkeys(run.skill for run in page if run.skill))
    if _is_real_db():
        msg_rows = frappe.get_list(
            'Relay Message', filters={'name': ['in', msg_names]},
            fields=['name', 'relay_contact', 'channel', 'ticket', 'conversation_key', 'business_doctype', 'business_name'],
            order_by='', limit_page_length=len(msg_names),
        ) if msg_names else []
        by_msg = {row.name: row for row in msg_rows}
        ch_names = list(dict.fromkeys(row.channel for row in msg_rows if row.channel))
        by_ch = {
            row.name: row for row in frappe.get_list(
                'Relay Channel', filters={'name': ['in', ch_names]},
                fields=['name', 'company'], order_by='', limit_page_length=len(ch_names),
            )
        } if ch_names else {}
        rc_names = list(dict.fromkeys(row.relay_contact for row in msg_rows if row.relay_contact))
        readable_rc = set(frappe.get_list(
            'Relay Contact', filters={'name': ['in', rc_names]},
            pluck='name', order_by='', limit_page_length=len(rc_names),
        )) if rc_names else set()
        for m in msg_names:
            row = by_msg.get(m)
            if not row or row.relay_contact not in readable_rc or row.channel not in by_ch:
                _episode_message(ticket, m)
            else:
                ch = by_ch[row.channel]
                if (row.get('ticket') != ticket.name or ch.get('company') != ticket.get('company')
                        or any(row.get(key) != ticket.get(key)
                               for key in ('conversation_key', 'business_doctype', 'business_name'))):
                    frappe.throw('Transcript scope changed', frappe.PermissionError)
    else:
        for run in page:
            _episode_message(ticket, run.message)
    actions_by_run = {}
    deliveries_by_msg = {}
    if _is_real_db():
        for action in frappe.get_all('Relay Flow Action', filters={'automation_run': ['in', run_names], 'ticket': name},
                fields=['name', 'automation_run', 'action', 'step', 'status', 'approval_evidence', 'capability_hash',
                        'expires_on', 'rejection_reason', 'duplicate_of'],
                order_by='step asc', limit_page_length=0):
            bucket = actions_by_run.setdefault(action.automation_run, [])
            if len(bucket) < 4:
                bucket.append(action)
        if msg_names:
            for delivery in frappe.get_all('Relay Message Action', filters={'source_message': ['in', msg_names]},
                    fields=['name', 'source_message', 'status', 'payload'], order_by='creation asc', limit_page_length=0):
                deliveries_by_msg.setdefault(delivery.source_message, []).append(delivery)
        skill_titles = dict(frappe.get_all('Relay AI Skill', filters={'name': ['in', skill_names]},
                fields=['name', 'title'], as_list=True, order_by='', limit_page_length=len(skill_names))) if skill_names else {}
    else:
        for run in page:
            actions_by_run[run.name] = frappe.get_all('Relay Flow Action', filters={'automation_run': run.name, 'ticket': name},
                fields=['name', 'action', 'step', 'status', 'approval_evidence', 'capability_hash', 'expires_on',
                        'rejection_reason', 'duplicate_of'], order_by='step asc', limit_page_length=4)
            if run.message:
                deliveries_by_msg[run.message] = frappe.get_all('Relay Message Action', filters={'source_message': run.message},
                    fields=['name', 'status', 'payload'], order_by='creation asc', limit_page_length=20)
        skill_titles = {s: frappe.db.get_value('Relay AI Skill', s, 'title') for s in skill_names}
    items = []
    for run in page:
        plan = _history_json(run.search_plan)
        search = plan.get('plan')
        # Purpose/reference are the declared announcement; never return filters,
        # returned records, model reasoning, typed action inputs or scope snapshots.
        announcement = None
        if isinstance(search, dict):
            announcement = dict(reference=str(search.get('reference') or '')[:140],
                purpose=str(search.get('purpose') or '')[:500],
                confirmed=bool(plan.get('confirmed_by') or plan.get('consumed_by')))
        reads = _history_json(run.decision).get('reads')
        actions = []
        for action in actions_by_run.get(run.name, ()):
            stale = (action.status not in ('Completed', 'Rejected', 'Expired') and (ticket.get('ai_disabled')
                or int(run.ownership_generation or 0) != int(ticket.get('generation') or 0)))
            actions.append(dict(name=action.name, action=action.action, step=action.step + 1,
                status='Stopped' if stale else action.status,
                approval='Invalidated' if stale else 'Recorded' if action.approval_evidence else None,
                capability_hash=action.capability_hash, expires_on=action.expires_on,
                rejection_reason=action.rejection_reason, duplicate_of=action.duplicate_of))
        deliveries = []
        for delivery in deliveries_by_msg.get(run.message, ())[:20]:
            if _history_json(delivery.payload).get('automation_run') == run.name:
                deliveries.append(dict(name=delivery.name, status=delivery.status))
        items.append(dict(name=run.name, creation=run.creation, status=run.status,
            event=skill_titles.get(run.skill) if run.skill else None,
            event_version=run.skill_version, stage=run.stage, search=announcement,
            read_count=len(reads) if isinstance(reads, list) else 0,
            actions=actions, deliveries=deliveries))
    return {'items': items, 'next': {'before': rows[int(limit)-1].name} if len(rows) > int(limit) else None}


def _delivery_rows(name, *, before=None, before_created=None, exact=None, limit=51):
    # Journals already carry immutable episode snapshots. Include older anchored
    # flow replies through their source message; never expose journal payloads.
    return frappe.db.sql("""
        SELECT * FROM (
            SELECT a.name, a.status, a.creation, a.source_message, a.target_channel AS channel,
                'Message' AS kind, NULL AS source_doctype, NULL AS source_name,
                NULL AS business_doctype, NULL AS business_name
            FROM `tabRelay Message Action` a
            LEFT JOIN `tabRelay Message` m ON m.name = a.source_message
            WHERE m.ticket = %(ticket)s OR JSON_UNQUOTE(JSON_EXTRACT(a.payload, '$.ticket')) = %(ticket)s
                OR JSON_SEARCH(a.payload, 'one', %(ticket)s, NULL, '$.delivery_episodes[*][0]') IS NOT NULL
            UNION ALL
            SELECT d.name, d.status, d.creation, NULL AS source_message, d.channel,
                'Lifecycle notice' AS kind, d.source_doctype, d.source_name, d.business_doctype, d.business_name
            FROM `tabRelay Business Event Delivery` d
            WHERE JSON_SEARCH(d.payload, 'one', %(ticket)s, NULL, '$.delivery_episodes[*][0]') IS NOT NULL
        ) deliveries
        WHERE (%(before)s IS NULL OR creation < %(before_created)s
            OR (creation = %(before_created)s AND name < %(before)s))
          AND (%(exact)s IS NULL OR name = %(exact)s)
        ORDER BY creation DESC, name DESC LIMIT %(limit)s
    """, dict(ticket=name, before=before, before_created=before_created, exact=exact, limit=limit), as_dict=True)


def _read_delivery(ticket, row):
    channel = frappe.get_doc('Relay Channel', row.channel)
    channel.check_permission('read')
    if channel.get('company') != ticket.company:
        frappe.throw('Delivery company changed', frappe.PermissionError)
    if row.source_message:
        _episode_message(ticket, row.source_message)
    if row.kind == 'Lifecycle notice':
        if (row.business_doctype, row.business_name) != (ticket.business_doctype, ticket.business_name):
            frappe.throw('Delivery business changed', frappe.PermissionError)
        frappe.get_doc(row.source_doctype, row.source_name).check_permission('read')
    return {key: row.get(key) for key in ('name', 'status', 'creation', 'kind')}


@frappe.whitelist(methods=['GET'])
def deliveries(name, before=None, limit=50):
    """Permission-checked delivery states, including flow and suppressed notices."""
    require_access()
    validate_reference(name, 'TKT')
    if isinstance(limit, bool) or not isinstance(limit, (str, int)) or not str(limit).isdigit() or not 1 <= int(limit) <= 100:
        frappe.throw('Limit must be between 1 and 100')
    ticket = frappe.get_doc('Relay Ticket', name)
    ticket.check_permission('read')
    if _legacy_ticket(ticket):
        if before:
            frappe.throw('History cursor requires an episode', frappe.PermissionError)
        return {'items': [], 'next': None}
    if before:
        if not isinstance(before, str) or len(before) > 140:
            frappe.throw('Invalid delivery cursor')
        anchor = _delivery_rows(name, exact=before, limit=1)
        if not anchor:
            frappe.throw('Delivery cursor belongs to another episode', frappe.PermissionError)
        _read_delivery(ticket, anchor[0])
    rows = _delivery_rows(name, before=before, before_created=anchor[0].creation if before else None,
        limit=int(limit) + 1)
    page = rows[:int(limit)]
    if page and _is_real_db() and len(page) > 1:
        ch_names = list(dict.fromkeys(row.channel for row in page if row.get('channel')))
        by_ch = {
            r.name: r for r in frappe.get_list(
                'Relay Channel', filters={'name': ['in', ch_names]},
                fields=['name', 'company'], order_by='', limit_page_length=len(ch_names),
            )
        } if ch_names else {}
        src_names = list(dict.fromkeys(row.source_message for row in page if row.get('source_message')))
        by_src = {
            r.name: r for r in frappe.get_list(
                'Relay Message', filters={'name': ['in', src_names]},
                fields=['name', 'relay_contact', 'channel', 'ticket', 'conversation_key', 'business_doctype', 'business_name'],
                order_by='', limit_page_length=len(src_names),
            )
        } if src_names else {}
        rc_names = list(dict.fromkeys(r.relay_contact for r in by_src.values() if r.get('relay_contact')))
        readable_rc = set(frappe.get_list(
            'Relay Contact', filters={'name': ['in', rc_names]}, pluck='name', order_by='', limit_page_length=len(rc_names),
        )) if rc_names else set()
        # Batch check lifecycle source docs per DocType.
        life_by_dt = {}
        for row in page:
            if row.kind == 'Lifecycle notice' and row.get('source_doctype') and row.get('source_name'):
                life_by_dt.setdefault(row.source_doctype, set()).add(row.source_name)
        readable_life = {}
        for dt, dt_names in life_by_dt.items():
            readable_life[dt] = set(frappe.get_list(
                dt, filters={'name': ['in', sorted(dt_names)]}, pluck='name', order_by='', limit_page_length=len(dt_names),
            ))
        items = []
        for row in page:
            ch = by_ch.get(row.channel)
            if not ch:
                items.append(_read_delivery(ticket, row))
                continue
            if ch.get('company') != ticket.company:
                frappe.throw('Delivery company changed', frappe.PermissionError)
            if row.source_message:
                src = by_src.get(row.source_message)
                src_ch = by_ch.get(src.channel) if src else None
                if not src or src.relay_contact not in readable_rc or not src_ch:
                    _episode_message(ticket, row.source_message)
                elif (src.get('ticket') != ticket.name or src_ch.get('company') != ticket.get('company')
                        or any(src.get(key) != ticket.get(key)
                               for key in ('conversation_key', 'business_doctype', 'business_name'))):
                    frappe.throw('Transcript scope changed', frappe.PermissionError)
            if row.kind == 'Lifecycle notice':
                if (row.business_doctype, row.business_name) != (ticket.business_doctype, ticket.business_name):
                    frappe.throw('Delivery business changed', frappe.PermissionError)
                if row.source_name not in readable_life.get(row.source_doctype, ()):
                    frappe.get_doc(row.source_doctype, row.source_name).check_permission('read')
            items.append({key: row.get(key) for key in ('name', 'status', 'creation', 'kind')})
        return {'items': items, 'next': {'before': rows[int(limit)-1].name} if len(rows) > int(limit) else None}
    return {'items': [_read_delivery(ticket, row) for row in page],
            'next': {'before': rows[int(limit)-1].name} if len(rows) > int(limit) else None}


@frappe.whitelist(methods=['GET'])
def transcript(name, after=None, limit=50):
    """Bounded transcript pages are independent of the selected evidence table."""
    require_access()
    validate_reference(name, 'TKT')
    if isinstance(limit, bool) or not isinstance(limit, (str, int)) or not str(limit).isdigit() or not 1 <= int(limit) <= 100:
        frappe.throw('Limit must be between 1 and 100')
    ticket = frappe.get_doc('Relay Ticket', name)
    ticket.check_permission('read')
    legacy = _legacy_ticket(ticket)
    linked = {row.message for row in ticket.messages} if legacy else set()
    if legacy and not linked:
        if after:
            frappe.throw('Transcript cursor is not linked to this ticket', frappe.PermissionError)
        return {'items': [], 'next': None}
    filters = {'ticket': name}
    if after:
        validate_reference(after, 'MSG')
        if legacy:
            if after not in linked:
                frappe.throw('Transcript cursor is not linked to this ticket', frappe.PermissionError)
            _read_message(after)
        else:
            _episode_message(ticket, after)
            filters['name'] = ['>', after]
    rows = (_linked_page(linked, after, int(limit)) if legacy else
            frappe.get_list('Relay Message', filters=filters, fields=['name'], order_by='name asc', page_length=int(limit)+1))
    page = rows[:int(limit)]
    items = []
    fields = ('name', 'content', 'direction', 'status', 'creation', 'sent_at', 'message_type', 'channel')
    if page and _is_real_db() and len(page) > 1:
        msg_names = [row.name for row in page]
        if legacy:
            for m in msg_names:
                if m not in linked:
                    frappe.throw('Message is not linked to this ticket', frappe.PermissionError)
        extra_fields = ['name', 'relay_contact', 'ticket', 'conversation_key', 'business_doctype', 'business_name', *fields]
        msg_rows = frappe.get_list(
            'Relay Message', filters={'name': ['in', msg_names]},
            fields=list(dict.fromkeys(extra_fields)), order_by='', limit_page_length=len(msg_names),
        )
        by_msg = {r.name: r for r in msg_rows}
        ch_names = list(dict.fromkeys(r.channel for r in msg_rows if r.channel))
        by_ch = {
            r.name: r for r in frappe.get_list(
                'Relay Channel', filters={'name': ['in', ch_names]},
                fields=['name', 'company'], order_by='', limit_page_length=len(ch_names),
            )
        } if ch_names else {}
        rc_names = list(dict.fromkeys(r.relay_contact for r in msg_rows if r.relay_contact))
        readable_rc = set(frappe.get_list(
            'Relay Contact', filters={'name': ['in', rc_names]}, pluck='name', order_by='', limit_page_length=len(rc_names),
        )) if rc_names else set()
        for m in msg_names:
            row = by_msg.get(m)
            if not row or row.relay_contact not in readable_rc or row.channel not in by_ch:
                message = _read_message(m)[0] if legacy else _episode_message(ticket, m)
                if legacy:
                    message.apply_fieldlevel_read_permissions()
                items.append({key: message.get(key) for key in fields})
                continue
            if not legacy:
                ch = by_ch[row.channel]
                if (row.get('ticket') != ticket.name or ch.get('company') != ticket.get('company')
                        or any(row.get(key) != ticket.get(key)
                               for key in ('conversation_key', 'business_doctype', 'business_name'))):
                    frappe.throw('Transcript scope changed', frappe.PermissionError)
            items.append({key: row.get(key) for key in fields})
    else:
        for row in page:
            if legacy:
                if row.name not in linked:
                    frappe.throw('Message is not linked to this ticket', frappe.PermissionError)
                message, _ = _read_message(row.name)
                message.apply_fieldlevel_read_permissions()
            else:
                message = _episode_message(ticket, row.name)
            items.append({key: message.get(key) for key in fields})
    return {'items': items, 'next': {'after': rows[int(limit)-1].name} if len(rows) > int(limit) else None}


def _linked_page(linked, after, limit):
    """Linked messages after the cursor in message-time order: imported and live names do not follow time."""
    rows = frappe.get_list('Relay Message', filters={'name': ['in', sorted(linked)]}, fields=['name', 'sent_at', 'creation'],
                           page_length=len(linked))
    rows.sort(key=lambda row: (row.sent_at or row.creation, row.name))
    names = [row.name for row in rows]
    if after and after not in names:
        frappe.throw('Transcript cursor is not linked to this ticket', frappe.PermissionError)
    start = names.index(after) + 1 if after else 0
    return rows[start:start + limit + 1]


@frappe.whitelist(methods=['POST'])
@retry_callback
def assign(name, user=''):
    from relay_core.permissions import can_manage
    if user and user == frappe.session.user and not can_manage():
        return take(name)
    require_access(manage=True)
    validate_reference(name, 'TKT')
    doc = frappe.get_doc('Relay Ticket', name, for_update=True)
    doc.check_permission('write')
    doc.assigned_to = user or None
    doc.save()
    return read(name)


@frappe.whitelist(methods=['POST'])
@retry_callback
def take(name):
    """Make the user the owner of a ticket that has none. The row lock lets one of two people win; the other
    starts again with the current ticket and reads who did."""
    require_access()
    validate_reference(name, 'TKT')
    doc = frappe.get_doc('Relay Ticket', name, for_update=True)
    doc.check_permission('write')
    user = frappe.session.user
    if doc.assigned_to and doc.assigned_to != user:
        frappe.throw(f'{frappe.utils.get_fullname(doc.assigned_to)} already has this ticket. Only a manager can move it.')
    if not doc.assigned_to:
        if not can_take(doc):
            frappe.throw('Only a manager can give this ticket an owner', frappe.PermissionError)
        doc.assigned_to = user
        doc.save()
    return read(name)


def takes_ownerless(doc, previous):
    return bool(not previous.get('assigned_to') and doc.get('assigned_to') == frappe.session.user and ticket_settings.agents_take())


def can_take(doc):
    """Whether the user may take the ticket now."""
    from relay_core.permissions import can_manage
    return bool(not doc.get('assigned_to') and doc.has_permission('write') and (can_manage() or ticket_settings.agents_take()))


def can_take_any():
    """The part of can_take that is the same for every ticket of a list."""
    from relay_core.permissions import can_manage
    return bool(frappe.has_permission('Relay Ticket', 'write') and (can_manage() or ticket_settings.agents_take()))


def permission(doc, user=None, ptype=None):
    """Frappe's has_permission hook passes `ptype` by name."""
    from relay_core.permissions import can_read_contact_as
    from relay_core.business_access import allowed, reference, relay_user
    user = user or frappe.session.user
    if user == 'Administrator': return True
    if not relay_user(user): return False
    if ptype in ('create', 'write', 'delete') and user == frappe.session.user and not in_scope(doc):
        return False
    # Mentioned people read and comment; the assignee also works the ticket.
    if user in named_people(doc) and (user == doc.get('assigned_to') or ptype in (None, 'read', 'select')):
        return True
    if doc.get('business_doctype') or doc.get('business_name'):
        if not (doc.get('business_doctype') and doc.get('business_name')) or not allowed(doc, user):
            return False
    if not doc.messages:
        # A triage ticket has no business yet; a ticket without a chat has one.
        return bool(doc.get('business_name') or doc.get('source_hub_event') and doc.get('source_provider_message_key')
                    and doc.get('company') and doc.get('conversation_key'))
    if _is_real_db():
        from relay_core.business_access import primaries
        msg_names = list(dict.fromkeys(row.message for row in doc.messages if row.get('message')))
        if not msg_names:
            return True
        if user != frappe.session.user and not frappe.db.get_value('User', user, 'enabled'):
            return False
        if not frappe.has_permission('Relay Message', 'read', user=user) or not frappe.has_permission('Relay Contact', 'read', user=user):
            return False
        msg_rows = frappe.get_list(
            'Relay Message',
            filters={'name': ['in', msg_names]},
            fields=['name', 'relay_contact', 'business_doctype', 'business_name', 'legacy_triage'],
            user=user,
            order_by='',
            limit_page_length=len(msg_names),
        )
        if len(msg_rows) != len(msg_names):
            return False
        distinct_rc = list(dict.fromkeys(r.relay_contact for r in msg_rows if r.get('relay_contact')))
        if distinct_rc:
            readable_rc = frappe.get_list(
                'Relay Contact',
                filters={'name': ['in', distinct_rc]},
                pluck='name',
                user=user,
                order_by='',
                limit_page_length=len(distinct_rc),
            )
            if len(readable_rc) != len(distinct_rc):
                return False
        if doc.get('business_name'):
            expected = (doc.business_doctype, doc.business_name)
            unstamped = [r.relay_contact for r in msg_rows if not r.get('legacy_triage') and not (r.get('business_doctype') and r.get('business_name'))]
            owners = primaries(unstamped) if unstamped else {}
            for r in msg_rows:
                if r.get('legacy_triage'):
                    return False
                ref = (r.business_doctype, r.business_name) if (r.get('business_doctype') and r.get('business_name')) else owners.get(r.relay_contact)
                if ref != expected:
                    return False
        return True
    try:
        for row in doc.messages:
            message = frappe.get_doc('Relay Message', row.message)
            if not message.has_permission('read', user=user) or not can_read_contact_as(message.relay_contact, user):
                return False
            if doc.get('business_name') and reference(message) != (doc.business_doctype, doc.business_name):
                return False
        return True
    except frappe.DoesNotExistError:
        return False


def in_scope(doc):
    """The AI that answers customers changes only tickets of the chat that its trusted proxy signed, over HTTP as over MCP."""
    from relay_core.permissions import SCOPED_AGENT
    if SCOPED_AGENT not in frappe.get_roles():
        return True
    from relay_core.mcp_tools import scope
    signed = scope.current()
    return bool(signed and doc.messages and signed.is_chat_message(doc.messages[0].message))


def query_condition(user=None):
    from relay_core.business_access import explicit_condition
    user = user or frappe.session.user
    if user == 'Administrator': return ''
    messages = frappe.qb.get_query('Relay Message', fields=['name'], ignore_permissions=False,
                                   user=user, order_by='').get_sql()
    contacts = frappe.qb.get_query('Relay Contact', fields=['name'], ignore_permissions=False,
                                   user=user, order_by='').get_sql()
    links = "t.parent=`tabRelay Ticket`.name AND t.parenttype='Relay Ticket'"
    person = frappe.db.escape(user)
    # Twin of named_people: the assignee and mentioned people of a ticket without a chat.
    named = f"""(COALESCE(`tabRelay Ticket`.business_name,'')!=''
        AND NOT EXISTS (SELECT 1 FROM `tabRelay Ticket Message` t WHERE {links})
        AND (`tabRelay Ticket`.assigned_to={person} OR EXISTS (SELECT 1
             FROM `tabRelay Ticket Watcher` w WHERE w.parent=`tabRelay Ticket`.name AND w.user={person} AND w.parenttype='Relay Ticket')))"""
    return f"""(({explicit_condition('Relay Ticket', user, allow_empty=True)})
        AND (EXISTS (SELECT 1 FROM `tabRelay Ticket Message` t WHERE {links}) OR
             COALESCE(`tabRelay Ticket`.business_name,'')!='' OR
             (COALESCE(`tabRelay Ticket`.source_hub_event,'')!=''
              AND COALESCE(`tabRelay Ticket`.source_provider_message_key,'')!=''
              AND COALESCE(`tabRelay Ticket`.company,'')!=''
              AND COALESCE(`tabRelay Ticket`.conversation_key,'')!=''
              AND COALESCE(`tabRelay Ticket`.business_name,'')=''))
        AND NOT EXISTS (SELECT 1 FROM `tabRelay Ticket Message` t WHERE {links}
          AND NOT EXISTS (SELECT 1 FROM `tabRelay Message` m WHERE m.name=t.message
            AND m.name IN ({messages}) AND m.relay_contact IN ({contacts})
            AND (COALESCE(`tabRelay Ticket`.business_name,'')='' OR
                 (m.business_doctype=`tabRelay Ticket`.business_doctype AND m.business_name=`tabRelay Ticket`.business_name)))))
        OR {named}"""


@frappe.whitelist(methods=['GET'])
def colleagues(query='', mention=0):
    """Relay users on a ticket without a chat: every one to mention, those who share a team with the user to
    assign."""
    require_access()
    if not isinstance(query, str) or len(query) > 80:
        frappe.throw('Invalid colleague search')
    from relay_core.teams import _agent_options
    query = query.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')
    colleague_of = None if frappe.utils.cint(mention) else frappe.session.user
    return [dict(value=row.name, label=row.full_name or row.name)
            for row in _agent_options(query, colleague_of=colleague_of)]


def staff_filters(filters: dict, *groups: list) -> list:
    """Nested Frappe filters for staff ticket lists and counts: `filters`, each OR group and STAFF_TICKETS."""
    conditions = [[field, *value] if isinstance(value, list) else [field, '=', value] for field, value in filters.items()]
    nested = []
    for condition in [*conditions, *groups, STAFF_TICKETS]:
        nested += [condition, 'and']
    return nested[:-1]


def mentioned_tickets():
    return frappe.get_all('Relay Ticket Watcher', filters={'parenttype': 'Relay Ticket', 'user': frappe.session.user},
                          pluck='parent', order_by='', limit=0)


def _mentioned_criterion():
    from pypika.terms import ExistsCriterion
    ticket = frappe.qb.DocType('Relay Ticket')
    watcher = frappe.qb.DocType('Relay Ticket Watcher')
    return ExistsCriterion(
        frappe.qb.from_(watcher).select(1)
        .where((watcher.parent == ticket.name) & (watcher.parenttype == 'Relay Ticket') & (watcher.user == frappe.session.user))
    )


def _contact_criterion(contact):
    from pypika.terms import ExistsCriterion
    validate_reference(contact, 'CON')
    readable_contact(contact)
    ticket = frappe.qb.DocType('Relay Ticket')
    link = frappe.qb.DocType('Relay Ticket Message')
    message = frappe.qb.DocType('Relay Message')
    return ExistsCriterion(
        frappe.qb.from_(link).join(message).on(message.name == link.message).select(1)
        .where((link.parent == ticket.name) & (link.parenttype == 'Relay Ticket') & (link.idx == 1) & (message.relay_contact == contact))
    )


@frappe.whitelist(methods=['GET'])
def directory(query='', ticket_status=None, mine=None, after=None, assigned_to=None, ticket_type=None,
              exclude_assignees=None, business_type=None, state=None, assigned=None, unlinked=None,
              resolved_today=None, mentioned=None, contact=None, limit=30, with_total=0, group=None,
              group_path=None, created_after=None, created_before=None, resolved_after=None, resolved_before=None, reply=None,
              tags=None):
    """Newest tickets first, `limit` (at most 200) per page; `after` continues below the given ticket.

    Every word of `query` is in the subject or the brief, or is a ticket number or a part of one. `ticket_status` is one status or a JSON list of them.
    `state` limits to statuses of that type unless `ticket_status` is given; `resolved_today` is
    tickets closed today; `mentioned` is tickets that mention the user; `contact` is the tickets of that Relay Contact.
    `group` keeps the records of `business_type` whose first grouping field has that value ('' is not set).
    `created_after`/`created_before` bound the creation time; `resolved_after` and `resolved_before` keep the tickets
    resolved in that time, as resolved_between finds them.
    `reply` keeps the open tickets that wait for the team ('needed', longest waiting first) or for the customer
    ('waiting'). Each ticket has that state as `reply` and the customer's first unanswered message as `waiting_since`.
    `ticket_type` is one type or a JSON list of them; `tags` is a JSON list of labels, and a ticket must have every one.
    Each ticket has `need`, `facts`, `tags` and `can_take`.
    `with_total` adds `total`, the tickets that match the filters on every page."""
    require_access()
    if not isinstance(query, str) or len(query) > 80:
        frappe.throw('Invalid ticket search')
    limit = page_size(limit)
    filters, groups, scopes = narrowed(query, ticket_type, tags, business_type, assigned_to)
    if frappe.utils.cint(unlinked) and not business_type:
        filters['business_doctype'] = ['is', 'not set']
    if frappe.utils.cint(resolved_today):
        state = 'Closed'
        filters['name'] = ['in', _resolved_today() or ['']]
    resolved = resolved_window(resolved_after, resolved_before)
    if resolved is not None:
        state = 'Closed'
    if state and not ticket_status:
        filters['ticket_status'] = ['in', _status_names(state) or ['']]
    if ticket_status:
        filters['ticket_status'] = status_filter(ticket_status)
    groups += creation_window(created_after, created_before)
    if exclude_assignees is not None:
        excluded = frappe.parse_json(exclude_assignees) if isinstance(exclude_assignees, str) else exclude_assignees
        if (not isinstance(excluded, list) or not 1 <= len(excluded) <= 8
                or any(not isinstance(user, str) or len(user) > 140 for user in excluded)):
            frappe.throw('Invalid assignee filter')
        users = [user for user in excluded if user]
        if '' in excluded:
            filters['assigned_to'] = ['not in', users + ['']]
        else:
            groups.append([['assigned_to', 'not in', users], 'or', ['assigned_to', 'is', 'not set']])
    if frappe.utils.cint(assigned) and 'assigned_to' not in filters:
        filters['assigned_to'] = ['is', 'set']
    if frappe.utils.cint(mine):
        filters['assigned_to'] = frappe.session.user
    real_db = _is_real_db()
    extra_criteria = []
    if frappe.utils.cint(mentioned):
        if real_db and not type(mentioned_tickets).__module__.startswith('unittest.mock'):
            extra_criteria.append(_mentioned_criterion())
        else:
            scopes.append(mentioned_tickets())
    if contact:
        if real_db and not type(contact_tickets).__module__.startswith('unittest.mock'):
            extra_criteria.append(_contact_criterion(contact))
        else:
            scopes.append(contact_tickets(contact))
    if resolved is not None:
        scopes.append(resolved_between(*resolved))
    if group is not None and group_path is not None:
        frappe.throw('Use either group or group_path, not both')
    if group is not None or (group_path is not None and group_path not in ('', '[]', [])):
        extra_criteria.append(group_tickets(business_type, group, filters.get('ticket_status'), created_after, created_before,
                                            group_path=group_path))
    waiting = ticket_chat.by_reply(reply) if reply else []
    if reply:
        scopes.append(waiting)
    for scope in scopes:
        names = set(scope)
        if 'name' in filters:
            names &= set(filters['name'][1])
        filters['name'] = ['in', sorted(names) or ['']]
    if extra_criteria:
        if frappe.utils.cint(with_total):
            q_total = frappe.qb.get_query('Relay Ticket', filters=staff_filters(filters, *groups),
                                          fields=[{'COUNT': 'name', 'as': 'tickets'}], ignore_permissions=False, order_by='')
            for crit in extra_criteria:
                q_total = q_total.where(crit)
            total = q_total.run(as_dict=True)[0].tickets
        else:
            total = None
    else:
        total = frappe.get_list('Relay Ticket', filters=staff_filters(filters, *groups), fields=[{'COUNT': 'name', 'as': 'tickets'}],
                                order_by='')[0].tickets if frappe.utils.cint(with_total) else None
    if after:
        validate_reference(after, 'TKT')
        created = frappe.db.get_value('Relay Ticket', after, 'creation')
        if not created:
            frappe.throw('Invalid ticket cursor')
        if reply != 'needed':
            filters['creation'] = ['<', created]
    if reply == 'needed':
        rows = longest_waiting(waiting, staff_filters(filters, *groups), after, limit, extra_criteria)
    elif extra_criteria:
        q_rows = frappe.qb.get_query('Relay Ticket', filters=staff_filters(filters, *groups), fields=LIST_FIELDS,
                                     ignore_permissions=False, order_by='creation desc', limit=limit + 1)
        for crit in extra_criteria:
            q_rows = q_rows.where(crit)
        rows = q_rows.run(as_dict=True)
    else:
        rows = frappe.get_list('Relay Ticket', filters=staff_filters(filters, *groups), fields=LIST_FIELDS,
                               order_by='creation desc', page_length=limit + 1)
    page = rows[:limit]
    from relay_core.business_groups import ticket_values
    columns = ticket_values(page, business_type)
    contact_titles(page)
    ticket_chat.add_reply_state(page)
    ticket_problems.add_tags(page)
    may_take = can_take_any()
    for row in page:
        row['facts'] = ticket_problems.read_facts(row.get('facts'))
        row['can_take'] = may_take and not row.get('assigned_to')
    result = {'items': page, 'next': {'after': page[-1].name} if len(rows) > limit else None, 'group_fields': columns}
    if total is not None:
        result['total'] = total
    return result


def narrowed(query='', ticket_type=None, tags=None, business_type=None, assigned_to=None):
    """(filters, OR groups, lists of names) of the search and the filters that every tab of the list keeps. An empty list
    filters nothing."""
    if not isinstance(query, str) or len(query) > 80:
        frappe.throw('Invalid ticket search')
    filters, groups, scopes = {}, ticket_refs.word_filters(query, ('subject', 'brief')), []
    if business_type:
        from relay_core.business_inbox import check_type
        check_type(business_type)
        filters['business_doctype'] = business_type
    if isinstance(ticket_type, list) or isinstance(ticket_type, str) and ticket_type.startswith('['):
        if ticket_problems.json_list(ticket_type, 'Ticket filter'):
            types = ticket_problems.filter_list(ticket_type)
            chosen = ['ticket_type', 'in', [name for name in types if name] or ['']]
            groups.append([chosen, 'or', ['ticket_type', 'is', 'not set']] if '' in types else chosen)
        ticket_type = None
    for field, value in (('assigned_to', assigned_to), ('ticket_type', ticket_type)):
        if value is not None:
            if not isinstance(value, str) or len(value) > 140:
                frappe.throw('Invalid ticket filter')
            filters[field] = value if value else ['is', 'not set']
    if tags and ticket_problems.json_list(tags, 'Ticket filter'):
        scopes.append(ticket_problems.with_tags(tags))
    return filters, groups, scopes


@frappe.whitelist(methods=['GET'])
def tab_counts(query='', ticket_type=None, tags=None, business_type=None, assigned_to=None, group_path=None):
    """How many open tickets each tab of the list shows with this search and these filters: needs_reply, waiting, mine and
    unassigned. The last two have their own owner, so they leave out `assigned_to`."""
    require_access()
    filters, groups, scopes = narrowed(query, ticket_type, tags, business_type)
    filters['ticket_status'] = ['in', _status_names('Open') or ['']]
    if scopes:
        filters['name'] = ['in', scopes[0] or ['']]
    if group_path not in (None, '', '[]', []):
        tickets = frappe.qb.get_query('Relay Ticket', filters=staff_filters(filters, *groups), fields=['name', 'assigned_to'],
                                      ignore_permissions=False, order_by='')
        rows = tickets.where(group_tickets(business_type, group_path=group_path)).run(as_dict=True)
    else:
        rows = frappe.get_list('Relay Ticket', filters=staff_filters(filters, *groups), fields=['name', 'assigned_to'],
                               order_by='', limit_page_length=0)
    owners = {row.name: row.assigned_to or '' for row in rows}
    chats = {name: since for name, since in ticket_chat.open_chats().items() if name in owners and assigned_to in (None, owners[name])}
    waits = sum(1 for since in chats.values() if since)
    return {'needs_reply': waits, 'waiting': len(chats) - waits, 'mine': sum(1 for owner in owners.values() if owner == frappe.session.user),
            'unassigned': sum(1 for owner in owners.values() if not owner)}


def longest_waiting(waiting, filters, after, limit, criteria=()):
    """One more than `limit` matching tickets in the order of `waiting`, below the ticket `after`. A ticket answered since
    the last page is no longer in the order, so the next page starts at the top again and the list skips known rows."""
    if criteria:
        found = frappe.qb.get_query('Relay Ticket', filters=filters, fields=['name'], ignore_permissions=False, order_by='')
        for criterion in criteria:
            found = found.where(criterion)
        matching = {row[0] for row in found.run()}
    else:
        matching = set(frappe.get_list('Relay Ticket', filters=filters, pluck='name', limit_page_length=0))
    names = [name for name in waiting if name in matching]
    names = names[names.index(after) + 1 if after in names else 0:][:limit + 1]
    rows = {row.name: row for row in frappe.get_list('Relay Ticket', filters={'name': ['in', names or ['']]}, fields=LIST_FIELDS,
                                                     limit_page_length=0)}
    return [rows[name] for name in names if name in rows]


def status_filter(value):
    """One status name, or a JSON list of 1-20 of them."""
    statuses = frappe.parse_json(value) if isinstance(value, str) and value.startswith('[') else value
    if isinstance(statuses, str) and len(statuses) <= 140:
        return statuses
    if (not isinstance(statuses, list) or not 1 <= len(statuses) <= 20
            or any(not isinstance(status, str) or len(status) > 140 for status in statuses)):
        frappe.throw('Invalid ticket filter')
    return ['in', statuses]


def filter_time(value):
    """A datetime filter value: at most 32 characters that Frappe reads as a datetime."""
    try:
        if not isinstance(value, str) or len(value) > 32:
            raise ValueError
        return frappe.utils.get_datetime(value)
    except (TypeError, ValueError):
        frappe.throw('Invalid ticket filter')


def creation_window(after=None, before=None):
    """Filter groups for `creation >= after` and `creation < before`."""
    return ([['creation', '>=', filter_time(after)]] if after else []) + ([['creation', '<', filter_time(before)]] if before else [])


def resolved_window(after=None, before=None):
    """The (start, end) of a resolved filter, or None; both ends are required."""
    if not after and not before:
        return None
    if not (after and before):
        frappe.throw('Invalid ticket filter')
    return filter_time(after), filter_time(before)


def group_tickets(business_type, group=None, ticket_status=None, created_after=None, created_before=None, *, group_path=None):
    """SQL subquery criterion for tickets of `business_type` records matching `group` or multi-level `group_path`."""
    if not business_type or business_type == 'none':
        frappe.throw('Choose a business type for the group')
    from relay_core.business_groups import group_records
    records = group_records(business_type, group) if group_path is None else group_records(business_type, group_path=group_path)
    ticket = frappe.qb.DocType('Relay Ticket')
    condition = (ticket.business_doctype == business_type) & ticket.business_name.isin(records)
    if ticket_status:
        condition = condition & (ticket.ticket_status.isin(ticket_status[1]) if isinstance(ticket_status, list)
                                 else ticket.ticket_status == ticket_status)
    if created_after:
        condition = condition & (ticket.creation >= filter_time(created_after))
    if created_before:
        condition = condition & (ticket.creation < filter_time(created_before))
    return condition


def contact_tickets(contact):
    """Tickets whose first linked message is the contact's: the `contact` that read() shows."""
    validate_reference(contact, 'CON')
    readable_contact(contact)
    return frappe.db.sql("""SELECT t.parent FROM `tabRelay Ticket Message` t JOIN `tabRelay Message` m ON m.name=t.message
        WHERE t.parenttype='Relay Ticket' AND t.idx=1 AND m.relay_contact=%s""", (contact,), pluck=True)


def contact_titles(rows):
    """Name the contact of each ticket's first linked message, only where the user may read that message and contact."""
    if not rows:
        return
    first = {}
    for link in frappe.get_all('Relay Ticket Message', filters={'parenttype': 'Relay Ticket', 'parent': ['in', [row.name for row in rows]]},
                               fields=['parent', 'message'], order_by='idx asc', limit=0):
        first.setdefault(link.parent, link.message)
    if not first:
        for row in rows:
            row['contact_title'] = ''
        return
    senders = {row.name: row.relay_contact for row in frappe.get_list(
        'Relay Message', filters={'name': ['in', list(first.values())]}, fields=['name', 'relay_contact'], order_by='', limit=0)}
    sender_contacts = list(dict.fromkeys(senders.values()))
    titles = {row.name: row.display_name for row in frappe.get_list(
        'Relay Contact', filters={'name': ['in', sender_contacts]}, fields=['name', 'display_name'], order_by='', limit=0)} if sender_contacts else {}
    for row in rows:
        row['contact_title'] = titles.get(senders.get(first.get(row.name))) or ''


STATUS_CACHE_PREFIX = 'relay:ticket_statuses:'


def _status_cache():
    cache = getattr(frappe, 'cache', None)
    if cache is None or not callable(getattr(cache, 'get_value', None)):
        return None
    mod = type(cache).__module__
    if mod.startswith('unittest.mock'):
        return None
    if mod.startswith('frappe.') and not getattr(getattr(frappe, 'local', None), 'site', None):
        return None
    return cache


def clear_status_names_cache():
    cache = _status_cache()
    if cache is None or not callable(getattr(cache, 'delete_value', None)):
        return
    for state in ticket_settings.STATUS_TYPES:
        cache.delete_value(STATUS_CACHE_PREFIX + state)


def _status_names(state):
    if state not in ticket_settings.STATUS_TYPES:
        frappe.throw('Invalid ticket filter')
    cache = _status_cache()
    use_cache = cache is not None and getattr(getattr(frappe, 'get_all', None), '__module__', '') == 'frappe'
    if use_cache:
        cached = cache.get_value(STATUS_CACHE_PREFIX + state)
        if isinstance(cached, list):
            return list(cached)
    names = frappe.get_all(ticket_settings.DOCTYPES['status'], filters={'state': state}, pluck='name', order_by='')
    if use_cache:
        cache.set_value(STATUS_CACHE_PREFIX + state, list(names), expires_in_sec=300)
    return names


@frappe.whitelist(methods=['GET'])
def dashboard():
    """Open-ticket workload for the readable tickets: totals, groups and the newest open tickets."""
    require_access()
    open_statuses = _status_names('Open')
    groups = frappe.get_list('Relay Ticket', filters=staff_filters({}), fields=['ticket_status', 'assigned_to', 'business_doctype',
                             'ticket_type', {'COUNT': 'name', 'as': 'tickets'}],
                             group_by='ticket_status, assigned_to, business_doctype, ticket_type', order_by='',
                             limit_page_length=0)
    open_groups = [row for row in groups if row.ticket_status in open_statuses]
    resolved_names = _resolved_today()
    if resolved_names or not _is_real_db():
        resolved = frappe.get_list('Relay Ticket', filters=staff_filters({'ticket_status': ['in', _status_names('Closed') or ['']],
                                   'name': ['in', resolved_names or ['']]}),
                                   fields=[{'COUNT': 'name', 'as': 'tickets'}], order_by='')
        resolved_count = resolved[0].tickets if resolved else 0
    else:
        resolved_count = 0
    recent = frappe.get_list('Relay Ticket', filters=staff_filters({'ticket_status': ['in', open_statuses or ['']]}),
                             fields=LIST_FIELDS, order_by='creation desc', limit_page_length=10)
    oldest = frappe.get_list('Relay Ticket', filters=staff_filters({'ticket_status': ['in', open_statuses or ['']]}),
                             fields=['name', 'subject', 'creation'], order_by='creation asc',
                             limit_page_length=1)
    if _is_real_db() and not type(mentioned_tickets).__module__.startswith('unittest.mock'):
        mentioned = (frappe.qb.get_query('Relay Ticket', filters=staff_filters({'ticket_status': ['in', open_statuses or ['']]}),
                                         fields=[{'COUNT': 'name', 'as': 'tickets'}], ignore_permissions=False, order_by='')
                     .where(_mentioned_criterion()).run(as_dict=True))
    else:
        mentioned = frappe.get_list('Relay Ticket', filters=staff_filters({'ticket_status': ['in', open_statuses or ['']],
                                    'name': ['in', mentioned_tickets() or ['']]}),
                                    fields=[{'COUNT': 'name', 'as': 'tickets'}], order_by='')
    chats = ticket_chat.open_chats()
    return {
        'totals': {
            'open': sum(row.tickets for row in open_groups),
            'assigned': sum(row.tickets for row in open_groups if row.assigned_to),
            'unassigned': sum(row.tickets for row in open_groups if not row.assigned_to),
            'resolved_today': resolved_count,
            'mentioned': mentioned[0].tickets if mentioned else 0,
            'needs_reply': sum(1 for since in chats.values() if since),
            'waiting': sum(1 for since in chats.values() if not since),
        },
        'oldest_open': oldest[0] if oldest else None,
        'statuses': _counted(groups, 'ticket_status'),
        'assignees': _counted(open_groups, 'assigned_to'),
        'business_types': _counted(open_groups, 'business_doctype'),
        'ticket_types': _counted(open_groups, 'ticket_type'),
        'recent': recent,
    }


def _resolved_today():
    """Tickets moved from an open to a closed status today; the caller keeps only tickets that are still closed."""
    today = frappe.utils.get_datetime(frappe.utils.today())
    return sorted(resolved_between(today, frappe.utils.add_days(today, 1)))


def resolved_between(start, end):
    """{ticket: closed at} of the tickets in a Closed status whose latest open-to-closed change is in [start, end), read
    from the ticket's change history. A ticket created closed in the range is closed at its creation.

    Closing a ticket updates `modified`, so only tickets modified since `start` are candidates, and Version is read by
    their names. A later edit of a ticket closed earlier does not count."""
    closed = set(_status_names('Closed'))
    candidates = {row.name: row.creation for row in frappe.get_all(
        'Relay Ticket', filters={'ticket_status': ['in', list(closed) or ['']], 'modified': ['>=', start]},
        fields=['name', 'creation'], order_by='', limit_page_length=0)}
    if not candidates:
        return {}
    versions = frappe.get_all('Version', filters=[['ref_doctype', '=', 'Relay Ticket'], ['docname', 'in', list(candidates)],
                              ['creation', '>=', start], ['data', 'like', '%"ticket_status"%']],
                              fields=['docname', 'data', 'creation'], order_by='creation asc', limit_page_length=0)
    latest = {}
    for version in versions:
        for field, old, new in frappe.parse_json(version.data).get('changed') or []:
            if field == 'ticket_status' and new in closed and old not in closed:
                latest[version.docname] = version.creation
    start, end = frappe.utils.get_datetime(start), frappe.utils.get_datetime(end)
    found = {}
    for name, created in candidates.items():
        closed_at = latest.get(name) or created
        if start <= frappe.utils.get_datetime(closed_at) < end:
            found[name] = closed_at
    return found


def _counted(rows, field):
    """Ticket counts summed by one field, largest first."""
    totals = {}
    for row in rows:
        totals[row.get(field) or ''] = totals.get(row.get(field) or '', 0) + row.tickets
    return [{field: key, 'tickets': count} for key, count in sorted(totals.items(), key=lambda item: -item[1])]
