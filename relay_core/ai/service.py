"""Durable skill decisions; all outbound text uses the message action journal."""
import json
import time
import hashlib
import traceback
from datetime import date
import frappe
from relay_core.automation.queue import QUEUE
from relay_core.ai.tools import as_user, is_company_scoped
from relay_core.automation.service import internal_save, lock_run, lock_contact, message_hash, latest_message, outgoing_run
from relay_core.automation.contracts import action_key
from relay_core.ai.remote import site as remote

REPLY_TIMEOUT = 60
MATCHING_TIMEOUT = 40  # Matching has its own budget; a reply gets REPLY_TIMEOUT.
SEARCH_NOTICE = 'I will check your records for this.'
SEARCH_CONFIRM = "Reply 'yes' to continue, or tell me what to change."
CONFIRM_WORDS = ('yes', 'confirm', 'confirmed', 'yes please', 'yes, please',
                 'അതെ', 'हाँ', 'हां', 'ஆம்', 'అవును', 'ಹೌದು', 'হ্যাঁ', 'होय')
APPROVAL_NOTICE = 'Thanks. Your request is recorded for staff review. Our team will confirm it with you.'


def capability_hashes(skill):
    """{key: hash} of the skill's read packs, code tools and capability action packs; raises when a pack is not
    active."""
    from relay_core.ai.capabilities import manifest_hash
    from relay_core.ai.registry.builtin import tool_hashes
    from relay_core.ai.tools import contracts
    hashes = {row['key']: manifest_hash(row) for row in contracts(skill)}
    hashes.update(tool_hashes(skill))
    if skill.get('allowed_actions') and skill.allowed_actions != '[]':
        from relay_core.ai.configuration import action_contracts
        from relay_core.flows.actions import definitions
        registered = definitions(context='ai')
        hashes.update({row['action']: registered[row['action']]['capability_hash'] for row in action_contracts(skill)
                       if 'capability_hash' in registered[row['action']]})
    return hashes


def context(skill, message, capabilities=None, *, automation=True, user_without_business=False):
    """(user, business, scope) of the authenticated sender of `message` for `skill`. automation=False leaves out the
    channel automation switch, for an agent that answers the chat itself; the scope then says so, so its rechecks
    do the same. user_without_business=True accepts a sender whose contact has no business link at all and whose
    verified contact maps to a linked User; business is then (). An ambiguous business is still refused."""
    from relay_core.business_access import reference, candidates
    from relay_core.ai.skills import is_default
    business = reference(message) or ()
    no_business = False
    if user_without_business and not business and not message.get('legacy_triage') and not message.get('business_doctype'):
        from relay_core.business_access import has_business_links
        no_business = not has_business_links(message.relay_contact)
    if not no_business and (not business or business not in candidates(message.relay_contact)
                            or business[0] != skill.business_doctype and not is_default(skill)):
        raise ValueError('Business identity is missing or ambiguous')
    contact = frappe.get_doc('Relay Contact', message.relay_contact)
    person = frappe.get_doc('Contact', contact.contact)
    channel = frappe.get_doc('Relay Channel', message.channel)
    from relay_core.automation.channel import enabled
    if automation and not enabled(channel):
        raise ValueError('Channel automation is disabled')
    if message.channel != skill.channel or channel.channel not in ('WhatsApp', 'Telegram', 'Email') or not channel.enabled:
        raise ValueError('Skill channel is unavailable')
    if message.direction != 'Incoming' or message.message_type not in ('text', '', None, 'photo', 'image', 'voice', 'audio'):
        raise ValueError('This skill requires incoming text or an image')
    from relay_core.identity import authenticated_sender, contact_user
    from relay_core.automation.provenance import context_of, conversation_key
    sender = authenticated_sender(message, channel)
    if no_business and not contact_user(message.relay_contact, sender['provider'], sender['endpoint']):
        raise ValueError('Business identity is missing or ambiguous')
    conversation = conversation_key(message.channel, message.sender_endpoint, context_of(message))
    if message.get('conversation_key') != conversation or not channel.get('company') and is_company_scoped(skill):
        raise ValueError('Conversation or company scope is missing')
    # A linked but disabled/denied user must never fall back to a broader identity.
    if person.get('user') and not frappe.db.get_value('User', person.user, 'enabled'):
        raise ValueError('Contact is linked to a disabled portal user')
    user = person.get('user') or skill.run_as_user
    from relay_core.permissions import company_allowed
    with as_user(user):
        # Apply field permissions to a fresh copy, leaving the coordination source intact.
        source = frappe.get_doc('Relay Message', message.name)
        check_readable(source, user)
        source.apply_fieldlevel_read_permissions()
        if any(source.get(field) != message.get(field) for field in
               ('content', 'transcript', 'message_data', 'provider_context', 'sender_endpoint')):
            raise frappe.PermissionError('Source message fields are not accessible')
        if business:
            frappe.get_doc(*business).check_permission('read')
        if channel.get('company') and not company_allowed(channel.company):
            raise frappe.PermissionError('Conversation company is not accessible')
    scope = dict(sender, site=frappe.local.site, company=channel.company,
        channel=message.channel, conversation=conversation, message=message.name,
        contact=contact.name, person=person.name, business=list(business), user=user,
        capabilities=capability_hashes(skill) if capabilities is None else capabilities)
    if not automation:
        scope['automation'] = False
    if message.message_type in ('voice', 'audio'):
        # Empty until transcribed; decide() still refuses a voice note without its transcript.
        scope['transcript_hash'] = hashlib.sha256((message.get('transcript') or '').strip().encode()).hexdigest()
    return user, business, scope


def decide(skill, message, run_id=None, *, deadline=None):
    deadline = deadline or time.monotonic() + REPLY_TIMEOUT
    user, business, scope = context(skill, message)
    from relay_core.ai.language import incoming
    text = incoming(message)
    from relay_core.ai.matching import human_request
    if human_request(text):
        return decide_text(skill, text, user, business, scope, [], run_id=run_id, deadline=deadline)
    history = conversation_history(skill, message, user, business, scope)
    from relay_core.ai.event_memory import ReplyContext
    # The summary of the sender's own chat when every summarised message is on this company's channels, plus events
    # published to its business type.
    reference = ReplyContext(business, scope['company'], message, user)
    reference.recall(skill, text)
    if message.message_type in ('photo', 'image'):
        from relay_core.automation.multimodal import context as media_context
        from relay_core.ai.adapter import observe_image
        from relay_core.automation.service import reserve_attempt
        from relay_core.ai.adapter import require_vision
        require_vision(frappe.get_doc('AI Model', skill.ai_model))
        with as_user(user):
            text, images = media_context({'allow_images': True}, message, run_id)
        check_continuation(run_id)
        if run_id:
            reserve_attempt(skill)
        text = json.dumps({'caption': text, 'image_observation': observe_image(skill, images, run_id, deadline=deadline)})
    language_context = conversation_language(skill, message, business)
    from relay_core import ticket_problems
    return decide_text(skill, text, user, business, scope, history, reference, run_id,
                       deadline=deadline, language_context=language_context, tickets=ticket_problems.for_ai(message))


def decide_text(skill, text, user, business, scope, history, reference=None, run_id=None, *, deadline=None,
                language_context='', tickets=None):
    """Shared text decision; a missing reference means no saved memory or event notes. The model sees the sender's
    contact details only as placeholders; the decision carries their table as `minimise_table`."""
    from relay_core.ai.adapter import complete, MAX_PROMPT_LENGTH
    from relay_core.ai.minimise import Minimiser
    from relay_core.ai.registry.builtin import RunRecord
    from relay_core.ai.tools import fingerprint
    deadline = deadline or time.monotonic() + REPLY_TIMEOUT
    from relay_core.ai.matching import human_request, human_reason
    if human_request(text):
        return {'handoff': True, 'reply': '', 'reason': human_reason(text), 'user': user, 'reads': [], 'scope': fingerprint(scope)}
    minimiser = Minimiser(scope)
    while True:
        prompt = json.dumps(minimiser.mask({'history': history, 'incoming': text,
            **({'language_context': language_context} if language_context else {}),
            **({'chat_tickets': tickets} if tickets else {}),
            **(reference.prompt if reference else {})}), default=str, ensure_ascii=False)
        overflow = len(prompt) - MAX_PROMPT_LENGTH
        if overflow <= 0:
            options = {"deadline": deadline} if deadline else {}
            if run_id:
                run = frappe.get_doc('Relay Automation Run', run_id)
                if run.get('search_plan') and run.stage == 'Event':
                    options['search'] = json.loads(run.search_plan)['plan']
            check_continuation(run_id)
            record = RunRecord()
            decision = complete(skill, user, business, prompt, run_id, scope=scope, minimiser=minimiser,
                                record=record, **options)
            return dict(decision, scope=fingerprint(scope), minimise_table=minimiser.table,
                        context=reference.used if reference and not decision.get('decline') else None,
                        run_record={'tool_calls': record.tool_calls, 'usage': record.usage},
                        **({'sources': sorted(record.sources)} if record.sources else {}))
        if reference and reference.facts:
            reference.facts.pop()
        elif reference and reference.lines:
            reference.trim_memory(overflow)
        elif history:
            history.pop(0)
        elif reference and reference.chunks:
            reference.chunks.pop()
        elif reference and reference.events:
            reference.events.pop()
        elif tickets:
            tickets.pop()
        else:
            raise ValueError('Incoming message exceeds the skill prompt budget')


def check_continuation(run_id):
    """Refresh state after slow work, releasing Relay locks before model I/O."""
    if not run_id:
        return  # Saved-event previews have no operational episode.
    frappe.db.commit()
    run = frappe.get_doc('Relay Automation Run', run_id)
    skill = frappe.get_doc('Relay AI Skill', run.skill)
    message = frappe.get_doc('Relay Message', run.message)
    current(run, skill, message)
    frappe.db.commit()


def own_conversation(skill, message, business, before, page_length):
    """The sender's own earlier incoming messages on this conversation and business, read as the skill's service user.
    A sender's portal login has no Relay role, so the fixed sender filters, not that login, limit the read."""
    with as_user(skill.run_as_user):
        rows = frappe.get_list('Relay Message', filters={'conversation_key': message.conversation_key,
            'relay_contact': message.relay_contact, 'sender_endpoint': message.sender_endpoint,
            'business_doctype': business[0], 'business_name': business[1], 'direction': 'Incoming',
            'name': ['<', before]}, fields=['name'], order_by='name desc', page_length=page_length)
        sources = []
        for row in rows:
            source = frappe.get_doc('Relay Message', row.name)
            source.check_permission('read')
            source.apply_fieldlevel_read_permissions()
            sources.append(source)
    return sources


def conversation_history(skill, message, user, business, scope):
    """Keep scoped announcements; old business results require a fresh authorized read."""
    from relay_core.ai.tools import fingerprint
    history = []
    for source in reversed(own_conversation(skill, message, business, message.name, 3)):
        # The journal is internal coordination metadata. Only a reply with
        # no business reads and this exact source scope may cross into
        # history; audit records themselves stay private.
        stored = frappe.db.get_value('Relay Automation Run', {'message': source.name,
            'skill': skill.name, 'skill_version': str(skill.modified), 'status': 'Completed'},
            'decision')
        try:
            decision = json.loads(stored)
        except (TypeError, ValueError):
            continue
        if (not isinstance(decision, dict) or decision.get('reads') != [] or decision.get('handoff')
                or decision.get('user') != user
                or decision.get('scope') != fingerprint(dict(scope, message=source.name))
                or not isinstance(decision.get('reply'), str) or len(decision['reply']) > 2000):
            continue
        if not isinstance(source.get('content'), str):
            continue
        replies = [decision['reply']] if decision['reply'].strip() else []
        # Completed EXECUTE replies contain the actual clarification, while
        # the top-level reply is intentionally empty. Never replay draft inputs.
        from relay_core.flows.actions import definitions
        registered = definitions(context='ai') if decision.get('actions') else {}
        replies.extend(row['parameters']['text'] for row in decision.get('actions', [])
            if registered.get(row.get('action'), {}).get('effect') == 'reply'
            and isinstance(row.get('parameters', {}).get('text'), str))
        reply = '\n'.join(replies)
        if not reply.strip() or len(reply) > 2000:
            continue
        history.extend([{'direction': 'Incoming', 'content': source.content},
            {'direction': 'Outgoing', 'content': reply}])
    return history


def conversation_language(skill, message, business):
    """Read only language evidence, including turns whose report results cannot be replayed."""
    from relay_core.ai.language import detect, incoming
    if detect(incoming(message))['script']:
        return ''
    before = message.name
    while True:
        sources = own_conversation(skill, message, business, before, 50)
        for source in sources:
            if source.get('message_type') in ('voice', 'audio') and not (source.get('transcript') or '').strip():
                continue
            text = incoming(source)
            if detect(text)['script']:
                return text[:2000]
        if len(sources) < 50:
            return ''
        before = sources[-1].name


def check_readable(message, user):
    """A sender's own login reads its own message without a Relay role; any other user needs read access."""
    from relay_core.business_access import own_message
    if not own_message(message, user):
        message.check_permission('read')


class Superseded(ValueError):
    pass


class CapabilityChanged(Superseded):
    """A pack the decision used was changed or disabled."""


def search_scope(scope):
    from relay_core.ai.tools import fingerprint
    return fingerprint({key: value for key, value in scope.items() if key not in ('message', 'transcript_hash')})


def confirmation_required(skill, plan):
    from relay_core.ai.registry.builtin import search_references
    reference = next(row for row in search_references(skill) if row['key'] == plan['reference'])
    return (skill.get('search_confirmation') != 'When required' or reference['confirmation'] == 'Always'
            or any(spec.get('required') for spec in reference['filters'].values()))


def declare_search(run, skill, message, decision):
    from relay_core.ai.registry.builtin import search_references
    from relay_core.automation.contracts import validate_search
    if decision.get('handoff') or decision.get('reads') or run.get('search_plan'):
        return
    plan = decision.get('search')
    if not plan:
        return
    plan = validate_search(plan, search_references(skill))
    user, business, scope = current(run, skill, message)
    record = dict(plan=plan, scope=search_scope(scope), version=str(skill.modified), ticket=run.ticket,
        generation=int(run.generation or 0), ownership_generation=int(frappe.db.get_value(
            'Relay Ticket', run.ticket, 'generation') or 0),
        origin=run.name, source=message.name, source_hash=message_hash(message),
        source_transcript_hash=scope.get('transcript_hash'), confirmed_by=None, consumed_by=None)
    run.search_plan, run.stage = json.dumps(record), 'Search'
    from relay_core.ai.language import message_notice
    statement = message_notice('search', message, SEARCH_NOTICE)
    dates = date_filters(plan['arguments'].get('filters', {}))
    if dates:
        statement += f' {", ".join(dates)}.'
    if confirmation_required(skill, plan):
        statement += ' ' + message_notice('search_confirm', message, SEARCH_CONFIRM)
    decision.update(reply=statement, search=plan)


def date_filters(filters):
    """Each date filter as ISO dates and symbols, which read the same in every language."""
    shown = []
    for value in filters.values():
        operator, operand = value if isinstance(value, list) and len(value) == 2 else ('=', value)
        operands = operand if operator == 'between' else [operand]
        try:
            [date.fromisoformat(item) for item in operands]
        except (TypeError, ValueError):
            continue
        shown.append(' – '.join(operands) if operator == 'between'
                     else operand if operator == '=' else {'>=': '≥ ', '<=': '≤ '}[operator] + operand)
    return shown


def search_request_key(message, user, run=None):
    from relay_core.automation.provenance import context_of
    prefix = 'email:' if context_of(message).get('provider') == 'Email' else ''
    return hashlib.sha256((prefix + user + ':' + reply_key(message.name, 'search', run)).encode()).hexdigest()


def check_search(run, skill, record):
    """Revalidate the durable declaration and its journal receipt on every read."""
    from relay_core.ai.registry.builtin import search_references
    from relay_core.automation.contracts import validate_search
    message = frappe.get_doc('Relay Message', run.message)
    user, business, scope = current(run, skill, message)
    validate_search(record['plan'], search_references(skill))
    if (record['scope'] != search_scope(scope) or record['version'] != str(skill.modified)
            or record['ticket'] != run.ticket or record['generation'] != int(run.generation or 0)
            or record['ownership_generation'] != int(frappe.db.get_value(
                'Relay Ticket', run.ticket, 'generation') or 0)):
        raise ValueError('Declared search scope changed')
    origin = frappe.get_doc('Relay Automation Run', record['origin'])
    original = json.loads(origin.search_plan)
    source = frappe.get_doc('Relay Message', record['source'])
    check_readable(source, frappe.session.user)
    source_scope = context(skill, source)[2]
    if (origin.message != source.name or origin.skill != skill.name or origin.skill_version != str(skill.modified)
            or origin.ticket != run.ticket or original['plan'] != record['plan']
            or original['scope'] != record['scope'] or message_hash(source) != record['source_hash']
            or source_scope.get('transcript_hash') != record.get('source_transcript_hash')
            or search_scope(source_scope) != record['scope']):
        raise ValueError('Declared search source changed')
    receipt = frappe.db.get_value('Relay Message Action', {'request_key': search_request_key(source, sender(origin), origin)},
        ['status', 'source_message', 'payload'], as_dict=True)
    if (not receipt or receipt.status != 'Submitted' or receipt.source_message != source.name
            or json.loads(receipt.payload).get('automation_run') != origin.name):
        raise ValueError('Search announcement is not confirmed submitted')
    return original


def authorize_search(run_id, skill, contract, arguments):
    from relay_core.ai.render import field_names
    if not run_id:
        raise ValueError('Preview cannot read undeclared business data')
    run = lock_run(run_id)
    if not run.get('search_plan') or run.stage != 'Event' or run.status not in ('Pending', 'Deciding', 'Delivering', 'Completed'):
        raise ValueError('Declare the search before reading')
    record = json.loads(run.search_plan)
    original = check_search(run, skill, record)
    if confirmation_required(skill, record['plan']) and (
            record['confirmed_by'] != run.message or original['consumed_by'] != run.name):
        raise ValueError('Confirm the exact search before reading')
    expected = record['plan']['arguments']
    if contract['operation'] == 'get_list':
        limit = contract['limit']
        expected = dict(filters=expected.get('filters', {}), limit=expected.get('limit', limit))
        arguments = dict(filters=arguments.get('filters', {}), limit=arguments.get('limit', limit)) if not set(arguments) - {'filters', 'limit'} else arguments
    if (contract['key'] != record['plan']['reference'] or field_names(contract, 'model') != record['plan']['fields']
            or arguments != expected):
        raise ValueError('Search differs from the declared plan')


def pending_search(message, ticket, *, exclude=None, lock=True):
    """Read the latest confirmation candidate; only continue_search consumes it."""
    from relay_core.ai.language import incoming
    if not ticket or incoming(message).strip().casefold().rstrip('.!।') not in CONFIRM_WORDS:
        return None
    filters = {'ticket': ticket}
    if exclude:
        filters['name'] = ['!=', exclude]
    rows = frappe.get_all('Relay Automation Run', filters=filters,
        fields=['name'], order_by='creation desc, name desc', limit_page_length=1)
    if not rows:
        return None
    previous = lock_run(rows[0].name) if lock else frappe.get_doc('Relay Automation Run', rows[0].name)
    if not previous.get('search_plan') or previous.stage != 'Search' or previous.status != 'Completed':
        return None
    record = json.loads(previous.search_plan)
    return None if record.get('consumed_by') else (previous, record)


def continue_search(run, message):
    """Only the next exact affirmative may consume a delivered plan, once."""
    pending = pending_search(message, run.ticket, exclude=run.name)
    if not pending:
        return False
    previous, record = pending
    skill = frappe.get_doc('Relay AI Skill', previous.skill)
    run.skill, run.skill_version, run.execution_user = skill.name, previous.skill_version, previous.execution_user
    with as_user(run.execution_user):
        try:
            check_search(run, skill, record)
        except CapabilityChanged as exc:
            # The sender confirmed in good faith; a person must follow up, not silence.
            raise ValueError('The confirmed search is no longer available') from exc
    record['consumed_by'] = run.name
    previous.search_plan = json.dumps(record)
    internal_save(previous)
    record['confirmed_by'] = message.name
    run.search_plan, run.stage = json.dumps(record), 'Event'
    from relay_core.ai.tools import fingerprint
    scope = context(skill, message)[2]
    run.scope_fingerprint, run.capability_hashes = fingerprint(scope), json.dumps(scope['capabilities'])
    internal_save(run)
    return True


def search_delivered(run, skill):
    """An uncertain send stays Delivering; only its Submitted receipt advances."""
    record = json.loads(run.search_plan)
    if confirmation_required(skill, record['plan']):
        run.status = 'Completed'  # This message is complete; the next message confirms.
    else:
        run.stage, run.status, run.decision = 'Event', 'Pending', None
    internal_save(run)


def current(run, skill, message):
    if run.get('flow_run'):
        from relay_core.flows.service import scope
        actor = frappe.session.user
        try:
            scope(frappe.get_doc('Relay Flow Run', run.flow_run), message)
        finally:
            frappe.set_user(actor)
    contact = lock_contact(message.relay_contact)
    from relay_core.tickets import check_episode
    try:
        check_episode(run)
    except ValueError as exc:
        raise Superseded(str(exc)) from exc
    if not skill.enabled or str(skill.modified) != run.skill_version or contact.automation_paused or int(contact.automation_generation or 0) != int(run.generation):
        raise Superseded('Conversation or skill changed')
    if message_hash(message) != run.message_hash or not latest_message(message):
        raise Superseded('Incoming message changed or was superseded')
    try:
        capabilities = capability_hashes(skill)
    except ValueError as exc:
        raise CapabilityChanged('Capability changed') from exc
    if run.get('capability_hashes') and capabilities != json.loads(run.capability_hashes):
        raise CapabilityChanged('Capability changed')
    resolved = context(skill, message, capabilities)
    if run.get('scope_fingerprint'):
        from relay_core.ai.tools import fingerprint
        if fingerprint(resolved[2]) != run.scope_fingerprint:
            raise Superseded('Identity scope changed after event matching')
    return resolved


def undo_attempt(name):
    """A turn handed to the AI service is not an attempt; its result resumes the same attempt."""
    run = lock_run(name)
    run.attempts = max(int(run.attempts or 0) - 1, 0)
    internal_save(run)


def log_failure(run, exc):
    """Preserve failed inference logs, its traceback and a bounded explanation."""
    try:
        frappe.db.commit()
    except Exception:
        frappe.db.rollback()
    frappe.log_error(title='Relay AI run failed', message=traceback.format_exc(),
                     reference_doctype='Relay Automation Run', reference_name=run.name)
    if isinstance(exc, TimeoutError):
        return 'AI model did not answer in time'
    return (' '.join(str(exc).split()) or type(exc).__name__)[:500]


def process(name, *, deadline=None):
    from relay_core import ticket_problems
    from relay_core.ai.handoff import handoff
    run = lock_run(name)
    if run.status not in ('Pending', 'Deciding'):
        return
    skill = frappe.get_doc('Relay AI Skill', run.skill)
    if run.reason == 'Handoff owner unavailable; automation paused pending recovery':
        handoff(run, skill, 'Decision or authorization failed; review required')
        frappe.db.commit()
        return
    try:
        with as_user(run.execution_user):
            message = frappe.get_doc('Relay Message', run.message)
            user, _, scope = current(run, skill, message)
            decision = json.loads(run.decision) if run.decision else None
            from relay_core.ai import voice
            if decision is None and voice.is_untranscribed(message):
                decision = voice.decision(run, message, user, scope)
                if decision is None:
                    run.status, run.reason = 'Completed', 'Voice note without transcript; the sender was already asked to type'
                    internal_save(run); frappe.db.commit(); return
                run.decision = json.dumps(decision)
                internal_save(run); frappe.db.commit()
            if decision is None:
                if int(run.attempts or 0) >= 2:
                    raise ValueError('AI attempt limit reached')
                from relay_core.automation.service import reserve_attempt
                reserve_attempt(skill)
                run.status, run.attempts = 'Deciding', int(run.attempts or 0) + 1
                internal_save(run); frappe.db.commit()
                remote.on_handed(lambda: undo_attempt(name))
                deadline = deadline or remote.run_deadline(name, run.stage, REPLY_TIMEOUT)
                decision = decide(skill, message, run.name, deadline=deadline)
                remote.settled()
                used = decision.pop('context', None)
                table = decision.pop('minimise_table', None)
                record = decision.pop('run_record', None) or {}
                frappe.db.commit()
                run = lock_run(name)
                if run.status != 'Deciding':
                    return
                skill.reload(); message.reload()
                current(run, skill, message)
                declare_search(run, skill, message, decision)
                run.decision = json.dumps(decision)
                run.ai_context = json.dumps(used) if used else None
                run.minimise_table = json.dumps(table) if table else None
                run.tool_calls = json.dumps(record['tool_calls']) if record.get('tool_calls') else None
                run.usage = json.dumps(record['usage']) if record.get('usage') else None
                internal_save(run); frappe.db.commit()
            if skill.mode == 'Shadow':
                run.status = 'Shadow'; internal_save(run); frappe.db.commit(); return
            if decision['handoff'] and ticket_problems.only_follow_ups(run, message):
                keep_follow_ups(run, skill, message)
            elif decision['handoff']:
                handoff(run, skill, decision['reason'] or 'Outside the configured skill')
            elif decision.get('decline'):
                from relay_core.ai.adapter import DECLINE_REPLIES
                from relay_core.ai.language import message_notice
                from relay_core.ai.voice import notice_text
                kind = decision.get('notice', 'decline')
                reply = (notice_text(decision.get('language')) if kind == 'voice'
                         else message_notice(kind, message, DECLINE_REPLIES[kind]))
                result = dispatch_reply(run, skill, message, reply, slot='reply')
                run = lock_run(name)
                run.status = 'Completed' if result['status'] == 'Submitted' else 'Delivering'
                internal_save(run)
            else:
                from relay_core.flows.actions import validate_sequence
                if run.stage != 'Search':
                    validate_sequence(skill, decision.get('actions', []))
                    if decision['reply'].strip():
                        raise ValueError('Business replies require a declared EXECUTE action')
                delivery_scope(run, skill, message, decision)
                for step in range(len(decision.get('actions', []))):
                    from relay_core.flows.actions import execute_ai
                    outcome = execute_ai(run.name, step)
                    delivery_scope(run, skill, message, decision)
                    frappe.db.commit()  # Local write and journal result commit together.
                    if outcome['status'] == 'Awaiting approval':
                        from relay_core.ai.language import message_notice
                        dispatch_reply(run, skill, message, message_notice('approval_notice', message, APPROVAL_NOTICE),
                                       slot='approval_notice')
                        frappe.db.commit()
                        return
                    if outcome['status'] in ('Rejected', 'Expired'):
                        handoff(run, skill, outcome['reason'])
                        frappe.db.commit()
                        return
                    if 'reply' in outcome.get('result', {}):
                        result = dispatch_reply(run, skill, message, outcome['result']['reply'], slot=f'event_reply_{step}')
                        if result['status'] != 'Submitted':
                            run = lock_run(name)
                            run.status = 'Delivering'
                            internal_save(run); frappe.db.commit(); return
                if decision.get('actions'):
                    # Execution may be slow; never dispatch using the old scope.
                    run = lock_run(name)
                    skill.reload(); message.reload()
                    delivery_scope(run, skill, message, decision)
                result = dispatch_reply(run, skill, message, decision['reply'], slot='search') if run.stage == 'Search' else {'status': 'Submitted'}
                run = lock_run(name)
                if run.status in ('Pending', 'Deciding'):
                    run.status = 'Completed' if result['status'] == 'Submitted' else 'Delivering'
                    if run.stage == 'Search' and result['status'] == 'Submitted':
                        search_delivered(run, skill)
                    internal_save(run)
            frappe.db.commit()
            if run.status == 'Pending' and run.stage == 'Event':
                return process(run.name, deadline=deadline)
    except frappe.QueryDeadlockError:
        raise
    except Superseded:
        frappe.db.rollback()
        run = lock_run(name)
        run.status, run.reason = 'Cancelled', 'Conversation, message or skill changed'
        internal_save(run); frappe.db.commit()
    except Exception as exc:
        reason = log_failure(run, exc)
        run = lock_run(name)
        if run.status not in ('Pending', 'Deciding'):
            return
        if json.loads(run.decision or '{}').get('decline'):
            run.status, run.reason = 'Cancelled', reason
            internal_save(run)
        elif skill.mode == 'Shadow':
            run.status, run.reason = 'Shadow', reason
            internal_save(run)
        else:
            try:
                handoff(run, skill, reason)
            except Exception:
                # Leave the run recoverable if every configured owner is unavailable.
                defer_handoff(run.name)
                return
        frappe.db.commit()


def keep_follow_ups(run, skill, message):
    """The sender goes on with problems that have their tickets: add to them and say that the team will answer. Nothing new is
    handed over, so the AI goes on in the chat."""
    from relay_core import ticket_problems
    from relay_core.ai.handoff import acknowledgement
    actor = frappe.session.user
    try:
        frappe.set_user('Administrator')
        ticket_problems.keep_others(run, message, None)
    finally:
        frappe.set_user(actor)
    result = dispatch_reply(run, skill, message, acknowledgement(message), slot='reply', fixed=True)
    run = lock_run(run.name)
    run.status = 'Completed' if result['status'] == 'Submitted' else 'Delivering'
    internal_save(run)


def delivery_scope(run, skill, message, decision=None):
    from relay_core.ai.tools import recheck, fingerprint
    decision = decision if decision is not None else json.loads(run.decision)
    user, business, scope = current(run, skill, message)
    if decision.get('user') != user or decision.get('scope') != fingerprint(scope):
        raise ValueError('Conversation scope changed')
    if run.get('ai_context'):
        from relay_core.ai.event_memory import check_context
        check_context(run.ai_context, business, scope['company'])
        from relay_core.ai.fact_memory import check_used
        check_used(run.ai_context, skill, business)
    if decision.get('sources'):
        from relay_core.ai.knowledge_base.retriever import check_sources
        check_sources(skill, business, scope['company'], decision['sources'])
    recheck(skill, user, business, decision.get('reads', []), scope,
        authorize=lambda contract, arguments: authorize_search(run.name, skill, contract, arguments))


def reply_key(message, slot, run=None):
    source = message + ':' + run.name if run and run.get('flow_run') else message
    return action_key(source, slot)


def send_reply(message, reply, *, slot='reply'):
    from relay_core.automation.provenance import context_of
    context = context_of(message)
    name = outgoing_run.get()
    run = frappe.get_doc('Relay Automation Run', name) if name else None
    key = reply_key(message.name, slot, run)
    if context.get('provider') == 'Email':
        from relay_core.email import send
        subject = context.get('subject') or 'Reply'
        if not subject.lower().startswith('re:'):
            subject = 'Re: ' + subject
        return send([message.sender_endpoint], subject, reply, request_key=key,
                    message=message.name, auto_submitted=1)
    from relay_core.messaging import send
    return send(message.name, 'text', {'text': reply}, key, quote=0)


def decline_notices(message) -> dict:
    """Fixed decline notices by kind, in the sender's language."""
    from relay_core.ai.adapter import DECLINE_REPLIES
    from relay_core.ai.language import message_notice
    return {kind: message_notice(kind, message, text) for kind, text in DECLINE_REPLIES.items()}


def dispatch_reply(run, skill, message, reply, *, slot, fixed=False):
    delivery_scope(run, skill, message)
    from relay_core.ai.voice import notices
    guarded = not fixed and slot != 'approval_notice' and reply not in (*decline_notices(message).values(), *notices())
    if guarded:
        from relay_core.ai.reply_guard import check_delivery
        check_delivery(run, skill, message, reply)
    token = outgoing_run.set(run.name)
    try:
        with as_user(sender(run, skill)):
            disclose(run, message)
            result = send_reply(message, reply, **({'slot': slot} if slot != 'reply' else {}))
    finally:
        outgoing_run.reset(token)
    if result['status'] not in ('Submitted', 'Queued', 'Uncertain', 'Dispatching'):
        raise ValueError('Reply delivery requires review')
    if guarded and skill.get('memory_enabled'):
        # Facts the reply saved count from the transaction that journals the reply.
        from relay_core.ai.fact_memory import activate
        activate(run.name)
    return result


def disclose(run, message):
    """Send the assistant notice before the ticket's first AI reply; `current` holds the ticket lock."""
    from relay_core.ai.disclosure import due, send
    if not frappe.db.get_single_value('Relay Settings', 'send_ai_disclosure'):
        return
    if not run.get('ticket'):
        return  # Pre-episode runs have no ticket to record the notice on.
    if due(frappe.db.get_value('Relay Ticket', run.ticket, ['name', 'ai_disclosed'], as_dict=True)):
        send(run, message)


def complete(action):
    if action.status in ('Submitted', 'Rejected') and json.loads(action.payload).get('automation_run'):
        frappe.enqueue('relay_core.ai.service.complete_delivery', action=action.name,
                       queue=QUEUE, enqueue_after_commit=True)


def complete_delivery(action):
    from relay_core.ai.handoff import handoff
    frappe.db.get_value('Relay Message Action', action, 'name', for_update=True)
    action = frappe.get_doc('Relay Message Action', action)
    name = json.loads(action.payload).get('automation_run')
    if not name or action.status not in ('Submitted', 'Rejected'):
        return
    run = lock_run(name)
    if (not run.get('skill') or run.message != action.source_message
            or run.status not in ('Pending', 'Deciding', 'Delivering', 'Completed')):
        return
    prefix = 'email:' if action.operation == 'email' else ''
    if action.request_key == journal_key(run, 'disclosure', prefix):
        return  # The notice receipt never decides the run; its reply has its own receipt.
    if action.status == 'Submitted':
        steps = json.loads(run.decision or '{}').get('actions', [])
        # Explicit replies resume the persisted chain after receipt recovery.
        # A delayed receipt cannot reopen an already completed chain.
        if any(action.request_key == journal_key(run, f'event_reply_{step}', prefix) for step in range(len(steps))):
            if run.status != 'Completed':
                run.status = 'Pending'
                internal_save(run)
                frappe.enqueue('relay_core.automation.service.process', name=run.name, queue=QUEUE, enqueue_after_commit=True)
            frappe.db.commit()
            return
        # Delayed duplicate announcement callbacks must not complete a later reply.
        source = frappe.get_doc('Relay Message', run.message)
        if action.request_key == search_request_key(source, sender(run), run) and run.stage != 'Search':
            return
        # The run waits for staff approval; its notice receipt does not complete it.
        if action.request_key == journal_key(run, 'approval_notice', prefix):
            return
        run.status = 'Completed'
        if run.stage == 'Search':
            search_delivered(run, frappe.get_doc('Relay AI Skill', run.skill))
            if run.status == 'Pending':
                frappe.enqueue('relay_core.automation.service.process', name=run.name, queue=QUEUE, enqueue_after_commit=True)
        internal_save(run)
    elif json.loads(run.decision or '{}').get('decline'):
        run.status, run.reason = 'Cancelled', 'Decline delivery rejected'
        internal_save(run)
    else:
        skill = frappe.get_doc('Relay AI Skill', run.skill)
        try:
            handoff(run, skill, 'Reply delivery rejected; review required')
        except Exception:
            defer_handoff(run.name)
            return
    frappe.db.commit()


def sender(run, skill=None) -> str:
    """Who sends a run's customer messages: the skill's service user. The sender's own login only reads, so a portal
    user never needs Relay messaging access."""
    if not run.get('skill'):
        return run.execution_user
    skill = skill or frappe.get_doc('Relay AI Skill', run.skill)
    return skill.get('run_as_user') or run.execution_user


def journal_key(run, slot, prefix):
    """The stored request key of a run's reply slot, as `messaging.request_hash` writes it."""
    return hashlib.sha256((prefix + sender(run) + ':' + reply_key(run.message, slot, run)).encode()).hexdigest()


def recoverable_runs(limit: int = 20) -> list[str]:
    """Pending and Deciding runs to resume. A run whose step awaits approval is left alone once its approval notice
    is journaled; approval, rejection or expiry resumes it."""
    from frappe.query_builder import Order
    run = frappe.qb.DocType('Relay Automation Run')
    journal = frappe.qb.DocType('Relay Flow Action')
    awaiting = (journal.status == 'Awaiting approval') & journal.automation_run.isnotnull()
    active = run.status.isin(['Pending', 'Deciding'])
    names = (frappe.qb.from_(run).select(run.name)
        .where(active & run.name.notin(frappe.qb.from_(journal).select(journal.automation_run).where(awaiting)))
        .orderby(run.creation).limit(limit).run(pluck=True))
    # A missing notice follows its journal row within seconds, so the newest waiting runs are checked first.
    waiting = (frappe.qb.from_(run).join(journal).on(journal.automation_run == run.name)
        .select(run.name, run.message, run.execution_user, run.skill, run.flow_run).where(active & awaiting)
        .orderby(journal.creation, order=Order.desc).limit(limit).run(as_dict=True))
    return names + [row.name for row in waiting if not has_approval_notice(row)]


def has_approval_notice(run) -> bool:
    keys = [journal_key(run, 'approval_notice', prefix) for prefix in ('', 'email:')]
    return bool(frappe.db.exists('Relay Message Action', {'request_key': ['in', keys]}))


def recover_deliveries():
    from relay_core.ai.handoff import recover_acknowledgements
    recover_acknowledgements()
    run = frappe.qb.DocType('Relay Automation Run')
    action = frappe.qb.DocType('Relay Message Action')
    newer = frappe.qb.DocType('Relay Message Action').as_('newer_announcement_or_reply')
    rows = (frappe.qb.from_(run).join(action).on(run.message == action.source_message)
        .left_join(newer).on((newer.source_message == action.source_message) & (newer.name > action.name)
                            & newer.payload.like('%"automation_run":%'))
        .select(action.name).where(run.skill.isnotnull())
        .where(newer.name.isnull())
        .where(action.payload.like('%"automation_run":%'))
        .where(((run.status == 'Delivering') & action.status.isin(['Submitted', 'Rejected']))
               | ((run.status == 'Completed') & (action.status == 'Rejected')))
        .orderby(run.modified).limit(20).run(as_dict=True))
    for row in rows:
        frappe.enqueue('relay_core.ai.service.complete_delivery', action=row.name, queue=QUEUE)


def defer_handoff(name):
    frappe.db.rollback()
    run = lock_run(name)
    from relay_core.tickets import hold_episode
    if run.get('ticket'):
        actor = frappe.session.user
        try:
            frappe.set_user('Administrator')
            hold_episode(run.ticket)
        finally:
            frappe.set_user(actor)
    run.reason = 'Handoff owner unavailable; automation paused pending recovery'
    internal_save(run); frappe.db.commit()
    frappe.log_error(title='Relay handoff unavailable', message='Configure an enabled owner with conversation access')


def select_skill(run, message, name):
    """Bind a manager-selected skill using the same identity and episode checks as matching."""
    from relay_core.automation.channel import validate_skill
    from relay_core.ai.tools import fingerprint
    skill = validate_skill(name, message.channel, message.get('business_doctype'), check_read=False)
    user, _, scope = context(skill, message)
    run.skill, run.skill_version, run.execution_user = skill.name, str(skill.modified), user
    run.scope_fingerprint, run.capability_hashes = fingerprint(scope), json.dumps(scope['capabilities'])
    run.stage, run.attempts, run.status = 'Event', 0, 'Pending'
    if skill.execution_policy == 'Ticket only':
        run.status = 'Shadow' if skill.mode == 'Shadow' else 'Completed'
        run.reason = 'Event recorded for staff review'


def admit(run):
    """Match outside the drain lock, then durably select one event before tools."""
    from relay_core.ai import matching
    from relay_core.ai.tools import fingerprint
    from relay_core.automation.service import episode, triage
    deadline = remote.run_deadline(run.name, 'Matching', MATCHING_TIMEOUT)
    message = frappe.get_doc('Relay Message', run.message)
    try:
        ticket = episode(run, message)
        from relay_core.tickets import check_episode
        try:
            check_episode(run)
        except ValueError as exc:
            raise Superseded(str(exc)) from exc
        contact = lock_contact(message.relay_contact)
        if ticket.ai_disabled or contact.automation_paused or int(contact.automation_generation or 0) != int(run.generation):
            run.status, run.reason = 'Cancelled', 'Conversation is owned by staff'
            internal_save(run); frappe.db.commit(); return
        if message_hash(message) != run.message_hash or not latest_message(message):
            raise Superseded('Incoming message changed or was superseded')
        if continue_search(run, message):
            frappe.db.commit()
            return process(run.name)
        skills = matching.candidates(message)
        contexts = {skill.name: context(skill, message) for skill in skills}
        scopes = {name: fingerprint(value[2]) for name, value in contexts.items()}
        from relay_core.ai import voice
        if voice.admit(run, message, skills):
            internal_save(run); frappe.db.commit()
            return process(run.name) if run.status == 'Pending' and run.stage == 'Event' else None
        # Only prior announcements without business reads can enter matching.
        # The existing history reader rechecks source access and the exact scope.
        history = []
        for skill in skills:
            for item in conversation_history(skill, message, *contexts[skill.name]):
                if item not in history:
                    history.append(item)
        history = history[-6:]
        while len(json.dumps(history)) > 6000:
            history.pop(0)
        versions = {skill.name: str(skill.modified) for skill in skills}
        if int(run.attempts or 0) >= 2:
            raise ValueError('Matching attempt limit reached')
        run.status, run.attempts = 'Deciding', int(run.attempts or 0) + 1
        internal_save(run); frappe.db.commit()
        remote.on_handed(lambda name=run.name: undo_attempt(name))
        result = matching.select(message, skills, run.name, deadline, history=history)
        remote.settled()
        frappe.db.commit()
        run = lock_run(run.name)
        if run.status != 'Deciding' or run.stage != 'Matching':
            return
        message.reload()
        try:
            check_episode(run)
        except ValueError as exc:
            raise Superseded(str(exc)) from exc
        contact = lock_contact(message.relay_contact)
        if (contact.automation_paused or int(contact.automation_generation or 0) != int(run.generation)
                or frappe.db.get_value('Relay Ticket', run.ticket, 'ai_disabled')
                or message_hash(message) != run.message_hash or not latest_message(message)):
            raise Superseded('Conversation changed while matching')
        fresh = matching.candidates(message)
        if versions != {s.name: str(s.modified) for s in fresh}:
            raise ValueError('Event configuration changed while matching')
        if scopes != {s.name: fingerprint(context(s, message)[2]) for s in fresh}:
            raise ValueError('Identity scope changed while matching')
        run.match_result = json.dumps(dict(result, versions=versions))
        if not result['selected']:
            triage(run, message, result['reason'])
        else:
            skill = next(s for s in fresh if s.name == result['selected'])
            select_skill(run, message, skill.name)
            if result.get('decline'):
                from relay_core.ai.adapter import decline_decision
                run.status = 'Pending'
                decision = decline_decision(contexts[skill.name][0], matching.trigger(message), result['notice'])
                run.decision = json.dumps(dict(decision, scope=scopes[skill.name]))
            episode(run, message)
            internal_save(run)
        frappe.db.commit()
    except frappe.QueryDeadlockError:
        raise
    except Superseded:
        frappe.db.rollback()
        run = lock_run(run.name)
        run.status, run.reason = 'Cancelled', 'Conversation or message changed'
        internal_save(run); frappe.db.commit(); return
    except Exception as exc:
        reason = log_failure(run, exc)
        run = lock_run(run.name)
        run.match_result = json.dumps(dict(selected=None, scores=[], method='failed',
                                          reason=reason))
        triage(run, message, reason)
        frappe.db.commit(); return
    if run.status == 'Pending' and run.stage == 'Event':
        return process(run.name)
