"""Relay AI hand-over: a new customer message goes to the Live Relay AI skill whose AI Model is a conversation agent.

frappe_tools holds the agent's endpoint, secret and model (AI Provider Account and AI Model). The agent answers the
whole chat through the Relay MCP as its own Relay AI Agent user. Relay hands each message over at most once, in one short
job queued right after the message commits; retries and unanswered chats are the agent's job. A voice note goes at once,
with Relay's transcript when it has one."""
import json
import re
import time
from datetime import UTC
from functools import partial
from zoneinfo import ZoneInfo

import frappe
from frappe.exceptions import QueueOverloaded
from frappe.utils import add_to_date, get_datetime, get_system_timezone, now_datetime

from relay_core import ai_features, features

ROUTE = 'relay'
QUEUE = 'short'
TIMEOUT = 10
CLAIM = 'relay-ai-hand-over-claim:'  # Set by the job that hands the message over.
CLAIM_SECONDS = 2 * 24 * 60 * 60
SKIPPED_KINDS = ('system', 'reaction')
CONTACT_DETAIL = re.compile(r'@|^[\d\s()+.-]+$')
STAFF_REPLY_HOURS = 24
_CONVERSATION_AVAILABLE = None


def _conversation_module():
    """Return `frappe_tools.ai.conversation` when installed, caching unavailability cleanly without error logs."""
    global _CONVERSATION_AVAILABLE
    if _CONVERSATION_AVAILABLE is False:
        return None
    try:
        from frappe_tools.ai import conversation
    except (ImportError, ModuleNotFoundError):
        _CONVERSATION_AVAILABLE = False
        return None
    _CONVERSATION_AVAILABLE = True
    return conversation


def is_group(doc) -> bool:
    from relay_core.automation.provenance import context_of, is_private
    return not is_private(context_of(doc))


def live_agent_skill(doc):
    """The first Live skill of Relay AI's candidates for the message whose AI Model is a conversation agent. A message
    with no business record has no candidates, so it falls back to the channel's default skill."""
    conv = _conversation_module()
    if conv is None:
        return None

    from relay_core.ai.matching import candidates
    return next((skill for skill in candidates(doc) or default_skills(doc)
                 if skill.mode == 'Automatic' and skill.ai_model and conv.is_conversation_agent(skill.ai_model)), None)


def default_skills(doc):
    """The channel's enabled default skill, with the channel filter of Relay AI's candidates."""
    from relay_core.ai.skills import DEFAULT_KEY
    names = frappe.get_all('Relay AI Skill', filters={'channel': doc.channel, 'enabled': 1, 'sample_key': DEFAULT_KEY},
                           pluck='name', order_by='name asc')
    return [frappe.get_doc('Relay AI Skill', name) for name in names]


def is_customer_turn(doc) -> bool:
    """A new customer message an agent may answer; it reads only the document."""
    return not doc.get('legacy_source') and doc.direction == 'Incoming' and doc.get('message_type') not in SKIPPED_KINDS


def agent_skill(doc):
    """The skill whose agent, not the Relay automation, answers this message; None leaves it to Relay."""
    if not is_customer_turn(doc):
        return None
    if not ai_features.is_enabled() or not features.is_automation_allowed(doc.relay_contact):
        return None  # While automation is limited to test contacts, only those contacts go to an agent.
    from relay_core.automation.provenance import context_of
    from relay_core.email_preferences import automatic_allowed
    from relay_core.automatic_texts import is_automatic
    from relay_core.opt_out import is_keyword
    from relay_core.service_window import is_old
    from relay_core.campaign_flows import claims as flow_campaign_claims
    from relay_core.campaign_polls import claims as poll_claims
    if (is_keyword(doc) or is_group(doc) or poll_claims(doc) or flow_campaign_claims(doc) or not automatic_allowed(context_of(doc))
            or is_old(doc) or is_automatic(doc)):
        return None
    skill = live_agent_skill(doc)
    if not skill or is_taken_over(doc.relay_contact, doc):
        return None
    return skill


def handles(doc) -> bool:
    return agent_skill(doc) is not None


def handles_safely(doc) -> bool:
    """handles() for the other inbound handlers: an unexpected error is logged and the message stays Relay's, so the
    inbound drain never rolls back and retries the message for a hand-over problem."""
    try:
        return handles(doc)
    except Exception:
        frappe.log_error(title='Relay AI hand-over check failed', message=f'Message {doc.name} stays with the Relay automation.')
        return False


def is_taken_over(contact: str, message=None) -> bool:
    """True when staff own the chat: the Relay automation's rule (a paused contact, or a held episode ticket), less
    the agent's own holds. A pause for an MCP claim is the claim's (its guard stops another sender while active, and an
    expired claim is ended on sight), and a ticket held by the reply of a Relay AI Agent user is the agent's. A staff
    reply alone does not hold the chat for the agent: it reads the recent messages and decides whether the staff
    conversation is still going on."""
    paused, generation = frappe.db.get_value('Relay Contact', contact, ['automation_paused', 'automation_generation'])
    if paused and not is_claim_pause(contact, generation):
        return True
    if not message:
        return False
    try:
        ticket = held_ticket(message)
    except ValueError:
        ticket = None
    return bool(ticket and ticket.ai_disabled and not is_agent_user(ticket.ownership_actor))


def is_agent_user(user: str | None) -> bool:
    from relay_core.permissions import AI_AGENT
    return bool(user) and AI_AGENT in frappe.get_roles(user)


def is_claim_pause(contact: str, generation) -> bool:
    """The contact's pause belongs to an MCP chat claim. An expired claim is released so it never strands the chat."""
    from relay_core.mcp_tools import coordination
    claim = coordination.read_claim(contact)
    if not (claim and claim.get('paused_generation') and int(claim['paused_generation']) == int(generation or 0)):
        return False
    if claim['until'] <= time.time():
        coordination.release_expired_claim(contact, commit=False, blocking=False)
    return True


def held_ticket(message):
    """The ownership of the message's active episode ticket, or None when it has none. ValueError: the message has
    no episode scope."""
    from relay_core.tickets import _episode_scope
    _, key = _episode_scope(message)
    return frappe.db.get_value('Relay Ticket', {'active_scope_key': key}, ['ai_disabled', 'ownership_actor', 'ownership_at'],
                               as_dict=True)


def has_staff_reply(contact: str) -> bool:
    """The newest outgoing message a person sent in the chat within STAFF_REPLY_HOURS is a staff reply, not the
    agent's. Automatic sends (automation, flows, business events, campaigns) and Administrator's are not a person's."""
    from relay_core.message_display import senders
    names = frappe.get_all('Relay Message', filters={'relay_contact': contact, 'direction': 'Outgoing',
                           'creation': ['>', add_to_date(now_datetime(), hours=-STAFF_REPLY_HOURS)]},
                           pluck='name', order_by='name desc', limit_page_length=50)
    found = senders(names) if names else {}
    user = next((found[name] for name in names if found.get(name) not in (None, 'Administrator')), None)
    return bool(user) and not is_agent_user(user)


def newest_customer_message(contact: str):
    """The chat's newest incoming message, or None when the customer never wrote."""
    newest = frappe.get_all('Relay Message', filters={'relay_contact': contact, 'direction': 'Incoming'}, pluck='name',
                            order_by='name desc', limit_page_length=1)
    return frappe.get_doc('Relay Message', newest[0]) if newest else None


def is_chat_taken_over(contact: str) -> bool:
    """is_taken_over for the chat's newest customer message, for reply_context."""
    return is_taken_over(contact, newest_customer_message(contact))


def job_id(message: str) -> str:
    return 'relay-ai-hand-over:' + message


def on_message(doc, method=None):
    """after_insert queues the hand-over job right after the message commits; only a tap is read during the insert. In the
    inbound drain it queues the job again only when no job took the message, such as when Redis failed at commit."""
    if _conversation_module() is None:
        return
    if method == 'after_insert':
        if is_customer_turn(doc) and not is_campaign_tap(doc):
            frappe.db.after_commit.add(partial(enqueue, doc.name))
        return
    if not frappe.cache.exists(CLAIM + doc.name) and not is_campaign_tap(doc):
        enqueue(doc.name, retry=True)


def is_campaign_tap(doc) -> bool:
    """A tap that a campaign's poll or flow answers. It gets no job: thousands of people tap at once after a campaign, and
    a job each would hold back the answers. The job asks the same again, so an error here only costs a job."""
    from relay_core import campaign_flows, campaign_polls
    try:
        return bool(selection(message_data(doc))) and (campaign_polls.claims(doc) or campaign_flows.claims(doc))
    except Exception:
        frappe.log_error(title='Relay AI hand-over check failed', message=f'Message {doc.name} gets a hand-over job.')
        return False


def enqueue(message: str, retry: bool = False) -> None:
    """Queue the message's one hand-over job. A hand-over problem must never stop the other inbound work; only a full queue
    does in the inbound drain (retry), which keeps the message for later."""
    try:
        frappe.enqueue('relay_core.ai.hand_over.deliver', message=message, queue=QUEUE, timeout=TIMEOUT + 20,
                       job_id=job_id(message), deduplicate=True)
    except QueueOverloaded:
        if retry:
            raise
    except Exception:
        frappe.log_error(title='Relay AI hand-over enqueue failed', message=f'Message {message} was not handed over.')


def utc_stamp(value) -> str:
    local = get_datetime(value).replace(tzinfo=ZoneInfo(get_system_timezone()))
    return local.astimezone(UTC).strftime('%Y-%m-%dT%H:%M:%SZ')


def message_data(doc) -> dict:
    data = doc.get('message_data')
    data = json.loads(data) if isinstance(data, str) and data else data
    return data if isinstance(data, dict) else {}


def selection(data: dict) -> dict:
    """The tapped choice of a button or list reply; absent for other messages."""
    if not data.get('selection_id'):
        return {}
    return {'selection_id': data['selection_id'], 'selection_type': data.get('selection_type') or 'interactive'}


def business(doc) -> dict | None:
    if not (doc.get('business_doctype') and doc.get('business_name')):
        return None
    from relay_core.business_types import type_label
    return {'doctype': doc.business_doctype, 'doctype_label': type_label(doc.business_doctype), 'name': doc.business_name}


def payload(doc) -> dict:
    """The contract body, signed for the agent. It carries no secret. Beside the version 1 fields it carries what the
    agent would read with messages_read_one: the media details, the caption, the Relay channel, the sender endpoint
    Relay recorded and the User the site maps the verified sender to."""
    from relay_core.identity import sender_user
    name = frappe.db.get_value('Relay Contact', doc.relay_contact, 'display_name') or ''
    data = message_data(doc)
    return {'version': 1, 'site': frappe.local.site, 'message_id': doc.name, 'chat': doc.relay_contact,
            'contact': doc.relay_contact, 'contact_name': '' if CONTACT_DETAIL.search(name) else name,
            'channel': frappe.db.get_value('Relay Channel', doc.channel, 'channel'),
            'text': doc.get('transcript') or doc.get('content') or '', 'transcript': doc.get('transcript') or '',
            'transcript_status': doc.get('transcript_status') or '', 'message_type': doc.get('message_type') or 'text',
            'has_media': bool(data.get('media')), 'business': business(doc),
            'timestamp': utc_stamp(doc.get('sent_at') or doc.creation), **selection(data),
            'relay_channel': doc.channel, 'media': data.get('media'), 'caption': data.get('caption') or '',
            'sender_endpoint': doc.get('sender_endpoint') or '', 'linked_user': sender_user(doc.name)['linked_user']}


def deliver(message: str) -> None:
    """The background job: hand the message to its skill's agent at most once. A refusal is logged, never retried."""
    conv = _conversation_module()
    if conv is None:
        return
    if not frappe.cache.set(frappe.cache.make_key(CLAIM + message), '1', nx=True, ex=CLAIM_SECONDS):
        return  # Another job of this message ran: a retried or second job never posts it twice.
    doc = frappe.get_doc('Relay Message', message)
    skill = agent_skill(doc)
    if not skill:
        return  # Staff took the chat over, or the skill changed, after the message was queued.
    frappe.db.commit()  # Commit any expired-claim resume and drop row locks before calling the agent.
    try:
        conv.hand_over(skill.ai_model, ROUTE, payload(doc), headers={'X-Relay-Delivery': doc.name}, timeout=TIMEOUT)
    except conv.HandOverError as error:
        frappe.log_error(title='Relay AI hand-over failed', message=f'Message {doc.name} was not accepted: {error}')
