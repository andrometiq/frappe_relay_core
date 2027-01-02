"""Runs of a flow that starts from a campaign: one per recipient row, from the sent template to an outcome."""
import json
import re
from contextlib import suppress
from datetime import timedelta

import frappe
from frappe import _dict
from redis.exceptions import LockError

from relay_core import locks
from relay_core.automation.provenance import context_of
from relay_core.automation.service import check_actor, internal_save
from relay_core.flows import waiting
from relay_core.flows.contracts import definition
from relay_core.inbound import retry_callback

RUN, RECIPIENT = 'Relay Flow Run', 'Relay Campaign Recipient'
PREFIX = 'RELAY-FR-'
OPTED_OUT, NOT_DELIVERED, STOPPED, HANDED_OVER, NOT_REMINDED = 'Opted out', 'Not delivered', 'Stopped', 'Handed over', 'Reminder not sent'
REACHED, LOST = ('Sent', 'Delivered', 'Read'), ('Failed', 'Rejected', 'Cancelled')
OPEN = ('Waiting', 'Running')
STOP = waiting.STOP
ENDED = 'The flow was ended for everyone'  # Why a run stopped that somebody closed with its campaign.
# Values that name their run, so a tap finds its question without a lookup of the sent message.
CHOICE = re.compile(r'cflow:([\w-]+):(\d+):(\d+):(\d+)')
REMINDER = re.compile(r'(.+)-w(\d+)-\d+-\d+')
CHUNK = 500
COURTESY = {'ok', 'okay', 'thanks', 'thank', 'thankyou', 'thx', 'you', 'u', 'sure', 'noted', 'welcome', 'so', 'very', 'much', 'sir', 'madam'}
SIGNS = re.compile('[\\s👍🙏👌🤝✅😊🙂💐❤\ufe0f\U0001f3fb-\U0001f3ff]+')  # With the skin tones.
REMARKS = 20  # Messages kept beside the answers of one person; the chat has all.


class ChannelOff(ValueError):
    """The channel cannot send now; the run waits for it."""


class Repeated(Exception):
    """The same answer again: nothing to record and nothing to say."""


def run_name(recipient: str) -> str:
    return PREFIX + recipient


def setup(campaign: str) -> dict:
    """The campaign's flow set-up: button mapping and the templates its steps send."""
    return json.loads(frappe.db.get_value('Relay Campaign', campaign, 'arguments') or '{}').get('flow') or {}


def with_buttons(nodes, buttons: dict):
    """The flow with the first step's answers taken from the campaign's template buttons."""
    choices = [{'label': label, 'next': step} for label, step in buttons.items() if step != STOP]
    return [{**nodes[0], 'choices': choices}, *nodes[1:]]


def slug(field: dict) -> str:
    return re.sub(r'[^a-z0-9_]', '_', str(field.get('name') or field['key']).lower())[:40]


def row_values(fields, arguments) -> dict:
    """Text values of a campaign row, for {{row.<name>}}."""
    values = (arguments or {}).get('values') or {}
    return {slug(field): str(values.get(field['key']) or '') for field in fields if not field.get('media')}


def version_of(campaign) -> _dict:
    row = frappe.db.get_value('Relay Flow Version', campaign.flow_version, ['name', 'nodes', 'settings', 'flow'], as_dict=True)
    return _dict(name=row.name, flow=row.flow, nodes=definition(row.nodes), settings=waiting.check_settings(row.settings))


def campaign_row(name: str):
    return frappe.db.get_value('Relay Campaign', name, ['name', 'channel', 'status', 'flow', 'flow_version', 'flow_state',
                                                        'arguments', 'execution_user'], as_dict=True)


def open_runs(campaign, rows) -> None:
    """Insert the run of each recipient row. The name comes from the row, so a second insert changes nothing."""
    from relay_core.automation.contracts import canonical
    from relay_core.flows.service import digest
    if not rows:
        return
    version, fields = version_of(campaign), json.loads(campaign.arguments)['fields']
    endpoints = {row.endpoint: row.relay_contact for row in frappe.get_all('Relay Contact Endpoint', filters={
        'channel': campaign.channel, 'endpoint': ['in', [row.destination for row in rows]], 'verified': 1},
        fields=['endpoint', 'relay_contact'], limit_page_length=0)}
    generations = dict(frappe.get_all('Relay Contact', filters={'name': ['in', list(endpoints.values()) or ['']]},
                                      fields=['name', 'automation_generation'], as_list=True, limit_page_length=0))
    now, user, values = frappe.utils.now_datetime(), frappe.session.user, []
    start = version.nodes[0]
    for row in rows:
        since, contact = row.modified, endpoints.get(row.destination)
        state = {'row': row_values(fields, json.loads(row.arguments or '{}')), '_visits': {start['id']: 1}}
        values.append((run_name(row.name), now, now, user, user, 0, version.flow, version.name, digest('campaign', row.name),
                       campaign.name, row.name, row.destination, contact, generations.get(contact) or 0, 'Waiting', 0,
                       canonical(state), since, clock(row.status), waiting.next_due(start, version.settings, since, 0), 0, 0))
    frappe.db.bulk_insert(RUN, ('name', 'creation', 'modified', 'owner', 'modified_by', 'docstatus', 'flow', 'version',
        'conversation_key', 'campaign', 'campaign_recipient', 'destination', 'relay_contact', 'generation', 'status', 'step',
        'values', 'waiting_since', 'clock', 'due_at', 'reminders', 'reminders_sent'), values, ignore_duplicates=True)


def clock(status: str) -> str:
    return 'Delivered' if status in ('Delivered', 'Read') else 'Sent'


def sync(name: str) -> None:
    """Follow the delivery of the campaign's messages: open the runs of sent rows, start the clock again at delivery,
    end the runs of messages that failed, and mark the flow finished when nobody is left to wait for."""
    frappe.db.commit()
    campaign = campaign_row(name)
    if not campaign or not campaign.flow_version or not campaign.flow_state:
        return
    if campaign.flow_state != 'Closed':
        open_missing(campaign)
        restart_delivered(campaign)
        restart_retried(campaign)
    end_undelivered(campaign)
    frappe.db.commit()
    waits = frappe.db.exists(RUN, {'campaign': name, 'status': ['in', OPEN]})
    state = 'Open' if waits else 'Finished' if campaign.status in ('Completed', 'Cancelled') else 'Open'
    if campaign.flow_state in ('Open', 'Finished') and state != campaign.flow_state:
        frappe.db.sql("UPDATE `tabRelay Campaign` SET flow_state=%s WHERE name=%s AND flow_state=%s",
                      (state, name, campaign.flow_state))
    frappe.db.commit()


def open_missing(campaign) -> None:
    while True:
        rows = frappe.db.sql(f'''SELECT r.name, r.destination, r.arguments, r.status, r.modified FROM `tab{RECIPIENT}` r
            LEFT JOIN `tab{RUN}` f ON f.name=CONCAT(%s, r.name) WHERE r.campaign=%s AND r.status IN %s AND f.name IS NULL
            ORDER BY r.sheet_row LIMIT {CHUNK}''', (PREFIX, campaign.name, REACHED), as_dict=True)
        open_runs(campaign, rows)
        frappe.db.commit()
        if len(rows) < CHUNK:
            return


def waiting_rows(campaign, where: str, values: tuple):
    return frappe.db.sql(f'''SELECT f.name, f.values, r.modified, r.status FROM `tab{RUN}` f JOIN `tab{RECIPIENT}` r
        ON r.name=f.campaign_recipient WHERE f.campaign=%s AND {where} LIMIT {CHUNK}''', (campaign.name, *values), as_dict=True)


def restart_delivered(campaign) -> None:
    """The time counts from the delivery once that is known, unless a reminder already went out."""
    rows = waiting_rows(campaign, "f.status='Waiting' AND f.step=0 AND f.reminders=0 AND f.clock='Sent' AND r.status IN %s",
                        (('Delivered', 'Read'),))
    if not rows:
        return
    version = version_of(campaign)
    for row in rows:
        frappe.db.sql(f'''UPDATE `tab{RUN}` SET clock='Delivered', waiting_since=%s, due_at=%s
            WHERE name=%s AND status='Waiting' AND step=0 AND reminders=0''',
            (row.modified, waiting.next_due(version.nodes[0], version.settings, row.modified, 0), row.name))
    frappe.db.commit()


def restart_retried(campaign) -> None:
    """A failed message that was sent again waits again, as a new visit so its reminders get new keys."""
    rows = waiting_rows(campaign, "f.status='Cancelled' AND f.outcome=%s AND r.status IN %s", (NOT_DELIVERED, REACHED))
    if not rows:
        return
    version = version_of(campaign)
    start = version.nodes[0]
    for row in rows:
        since, values = row.modified, json.loads(row['values'] or '{}')
        visits = values.setdefault('_visits', {})
        visits[start['id']] = visits.get(start['id'], 0) + 1
        frappe.db.set_value(RUN, row.name, {'status': 'Waiting', 'outcome': '', 'ended_at': None, 'step': 0, 'reminders': 0, 'tries': 0, 'reason': '',
            'values': json.dumps(values), 'clock': clock(row.status), 'waiting_since': since,
            'due_at': waiting.next_due(start, version.settings, since, 0)})
    frappe.db.commit()


def end_undelivered(campaign) -> None:
    """A message that never arrived is not silence. Cancelled lets a retry of the message open the run again."""
    now = frappe.utils.now_datetime()
    for row in waiting_rows(campaign, "(f.status='Waiting' AND f.step=0 OR f.status='Completed' AND f.outcome=%s) AND r.status IN %s",
                            (NOT_DELIVERED, LOST)):
        frappe.db.sql(f'''UPDATE `tab{RUN}` SET status='Cancelled', outcome=%s, due_at=NULL, ended_at=%s, modified=%s
            WHERE name=%s AND (status='Waiting' AND step=0 OR status='Completed' AND outcome=%s)''',
            (NOT_DELIVERED, now, now, row.name, NOT_DELIVERED))


def end(run, outcome: str, status='Completed') -> None:
    """Close the run under its conversation lock."""
    run.update({'status': status, 'outcome': outcome, 'due_at': None, 'ended_at': frappe.utils.now_datetime()})
    frappe.db.set_value(RUN, run.name, {key: run.get(key) for key in ('status', 'outcome', 'due_at', 'ended_at')})
    notify(run)


def notify(run) -> None:
    if run.get('campaign'):
        from relay_core.bulk_updates import changed
        changed(run.campaign)


def conversation_lock(key: str, blocking_timeout=1):
    """The one lock of every change to a run: an answer, a reminder, a time limit, an opt-out."""
    return locks.lock('relay-flow-conversation-' + key, timeout=300, blocking_timeout=blocking_timeout)


def scope(run, message, handoff=False, late=False):
    """Who the next step runs as, and on which message. Staff ownership does not stop a campaign flow, as for a poll."""
    if not late and run.status not in (('Handoff',) if handoff else ('Running', 'Waiting')):
        raise ValueError('Flow is no longer active')
    version = frappe.get_doc('Relay Flow Version', run.version)
    campaign = frappe.db.get_value('Relay Campaign', run.campaign, ['channel', 'status', 'flow_state'], as_dict=True)
    if version.flow != run.flow or not campaign or campaign.channel != version.channel:
        raise ValueError('The campaign or the flow version is invalid')
    if not late and (not frappe.db.get_value('Relay Flow', run.flow, 'enabled') or campaign.flow_state == 'Closed'
                     or campaign.status in ('Cancelling', 'Cancelled')):
        raise ValueError('The flow or the campaign was stopped')
    channel = require_channel(version.channel)
    check_actor(version)
    frappe.set_user(version.execution_user)
    if not message:
        return version, None, channel
    from relay_core.messaging import readable_source
    source, channel, context = readable_source(message.name)
    if (source.direction != 'Incoming' or channel.name != version.channel or context.get('group_id')
            or source.sender_endpoint != run.destination):
        raise ValueError('Flow conversation changed')
    return version, source, channel


def require_channel(name: str):
    from relay_core.hub_channels import is_current
    from relay_core.settings import value as connection_value
    channel = frappe.get_doc('Relay Channel', name)
    if not is_current(channel, connection_value('relay_hub_account')):
        raise ChannelOff('The channel is switched off')
    return channel


def was_delivered(run) -> bool:
    """Whether the campaign message reached the person: its receipt says so, or they wrote back."""
    return bool(run.get('start_message')) or frappe.db.get_value(RECIPIENT, run.campaign_recipient, 'status') in ('Delivered', 'Read')


def adopt(run, message) -> None:
    """The person's first answer gives the run its chat, contact and business record."""
    run.start_message = run.start_message or message.name
    run.last_message, run.relay_contact = message.name, message.relay_contact
    if not run.get('business_name'):
        from relay_core.business_access import reference
        run.business_doctype, run.business_name = reference(message) or (None, None)


def show_sent(run) -> None:
    """Staff see what the person answers: the campaign message joins a chat that opened after it was sent."""
    from relay_core.bulk_timeline import catch_up
    try:
        catch_up(frappe.get_doc('Relay Campaign', run.campaign), [run.campaign_recipient])
        frappe.db.commit()
    except Exception:  # The chat is less complete, but the answer still counts.
        frappe.db.rollback()
        frappe.log_error(title='Campaign message could not be shown in the chat')


def as_object(value) -> dict:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return {}
    return value if isinstance(value, dict) else {}


def reference(message) -> tuple[str, int, str | int] | None:
    """(recipient row, step, answer) of a tap: a button of the campaign's or a reminder's template, or a choice of a question."""
    data = as_object(message.get('message_data'))
    selection = data.get('selection_id')
    if not isinstance(selection, str) or not selection:
        return None
    if data.get('selection_type') != 'template_button':
        found = CHOICE.fullmatch(selection)
        return (found[1], int(found[2]), int(found[4])) if found else None
    quoted, label = context_of(message).get('reply_to_message_id'), str(data.get('text') or message.get('content') or '')
    if not quoted:
        return None
    row = frappe.db.get_value(RECIPIENT, {'destination': message.sender_endpoint, 'provider_id': quoted}, 'name')
    if row:
        return row, 0, label
    key = frappe.db.get_value('Relay Message', {'channel': message.channel, 'provider_id': quoted, 'direction': 'Outgoing',
                                                'sender_endpoint': message.sender_endpoint}, 'source_key')
    found = REMINDER.fullmatch(key or '')
    if found:
        return found[1], int(found[2]), label
    row = unreported(message, label)
    return (row, 0, label) if row else None


def unreported(message, label: str) -> str | None:
    """A tap can arrive before Hub reports the ID of the tapped message: the one sent row whose ID is still missing."""
    rows = frappe.get_all(RECIPIENT, filters={'destination': message.sender_endpoint, 'attempted': 1, 'provider_id': ['is', 'not set'],
                          'status': ['in', ['Pending', 'Queued', 'Uncertain', 'Sent']]}, fields=['name', 'campaign'],
                          order_by='creation desc', limit_page_length=5)
    rows = [row.name for row in rows if label in (setup(row.campaign).get('buttons') or {})]
    return rows[0] if len(rows) == 1 else None


def tapped(run, message, nodes, values) -> str | None:
    """The answer a tap gives to the current step; None when the message is not a tap. Repeated for the same answer
    again, ValueError for a tap on an earlier question."""
    found = reference(message)
    if not found:
        return None
    _, step, answer = found
    node = nodes[step] if step < len(nodes) else None
    if not node or node['kind'] not in waiting.WAITING:
        raise ValueError('This answer belongs to another question')
    if isinstance(answer, int):
        from relay_core.flows.contracts import choice_options
        options = choice_options(node.get('choices'))
        answer = options[answer]['value'] if answer < len(options) else ''
    if run.status == 'Waiting' and step == run.step:
        return answer
    if answer and values.get(node['variable']) == answer:
        raise Repeated
    raise ValueError('This answer belongs to another question')


def choice_values(run, options, visit: int) -> list[dict]:
    """Choices whose values name the run, the step and the option."""
    return [{'label': row['label'], 'value': f'cflow:{run.campaign_recipient}:{run.step}:{visit}:{number}'}
            for number, row in enumerate(options)]


def first_answer(run, message, nodes) -> str | None:
    """The button of the campaign's own question that this message taps, also on a reminder Hub has not reported yet; None
    for anything else."""
    found, data = reference(message), as_object(message.get('message_data'))
    if not found and data.get('selection_type') == 'template_button':
        found = (run.campaign_recipient, 0, data.get('text'))
    return found[2] if found and not found[1] and found[2] in [row['label'] for row in nodes[0]['choices']] else None


def change(run, message) -> bool:
    """A person taps another button of the campaign's question: from now on that is the answer, also after the end. The run
    waits at its first step again and keeps what it had under `_changes`; the caller takes the answer and saves the run.
    False leaves the message as it is: no such tap, the same button again, or too late."""
    from relay_core.flows import service
    version = frappe.db.get_value('Relay Flow Version', run.version, ['nodes', 'settings'], as_dict=True)
    nodes, values = service.run_nodes(run, version), json.loads(run.get('values') or '{}')
    answer, before = first_answer(run, message, nodes), values.get(nodes[0]['variable'])
    if not answer or answer == before or run.status == 'Waiting' and not run.step or not may_change(run, message, nodes[0], version.settings):
        return False
    asked = [node['variable'] for node in nodes if node['kind'] in waiting.WAITING]
    values.setdefault('_changes', []).append({
        'at': str(frappe.utils.now_datetime()), 'from': before or '', 'to': answer, 'outcome': run.get('outcome') or '',
        'answers': {name: values.pop(name) for name in dict.fromkeys(asked) if name in values}})
    values['_at'] = {name: at for name, at in (values.get('_at') or {}).items() if name not in asked}
    values['_visits_before'] = dict(values.get('_visits') or {})  # The steps may be visited as often as before.
    run.update({'status': 'Waiting', 'step': 0, 'values': json.dumps(values), 'outcome': '', 'ended_at': None, 'due_at': None,
                'reason': '', 'late_at': None, 'late_answer': ''})
    return True


def may_change(run, message, question, settings) -> bool:
    """Until the campaign is closed or the time for its question is over, and never for a number that opted out."""
    from relay_core.flows.due import is_opted_out
    from relay_core.service_window import is_old
    if run.status not in ('Running', 'Waiting', 'Completed', 'Handoff') or run.outcome == OPTED_OUT or is_old(message):
        return False
    campaign = frappe.db.get_value('Relay Campaign', run.campaign, ['status', 'flow_state'], as_dict=True)
    if campaign.flow_state == 'Closed' or campaign.status in ('Cancelling', 'Cancelled') or not frappe.db.get_value('Relay Flow', run.flow, 'enabled'):
        return False
    return not is_over(run, question, settings) and not is_opted_out(run)


def is_over(run, question, settings) -> bool:
    """Whether the time for the campaign's question is over. It counts from the last change of the row, which is the arrival
    of its message, and a run that ended without an answer after all that time ended by it."""
    if 'timeout' not in question:
        return False
    since = frappe.db.get_value(RECIPIENT, run.campaign_recipient, 'modified')
    unanswered = question['variable'] not in json.loads(run.get('values') or '{}')
    if run.status == 'Completed' and unanswered and run.ended_at >= since + timedelta(seconds=waiting.total(question)):
        return True
    return frappe.utils.now_datetime() >= since + timedelta(seconds=waiting.total(question, waiting.quiet_length(waiting.check_settings(settings))))


def only_courtesy(text) -> bool:
    """Whether a text says thanks or ok and no more, in words or with an emoji."""
    words = re.findall(r'[^\W_]+', str(text or '').casefold())
    return COURTESY.issuperset(words) if words else bool(text) and bool(SIGNS.fullmatch(str(text)))


def remark(values: dict, message, call_staff=True) -> None:
    """Keep what the person wrote beside the answers, for staff; it changes no result."""
    entry = {'message': message.name, 'text': str(message.content or 'Message')[:500], 'at': str(message.get('sent_at') or message.creation)}
    if entry['message'] not in [row['message'] for row in values.get('_remarks', [])]:
        values['_remarks'] = [*values.get('_remarks', []), entry][-REMARKS:]
        if call_staff:
            values['_remark_at'] = str(frappe.utils.now_datetime())


def late(run, event, message) -> None:
    """Record what comes after the end: another answer, or words as a remark. It changes no result; the flow's own text is the
    only reply, and only to an answer. Words that crossed the end can be the answer to the last question."""
    from relay_core.flows import service
    version, source, channel = scope(run, message, late=True)
    nodes, values = service.run_nodes(run, version), json.loads(run.get('values') or '{}')
    try:
        answer = tapped(run, message, nodes, values)
    except Repeated:
        if run.late_at:  # Back to the answer that counts: nothing differs any more.
            run.late_at, run.late_answer = None, ''
            internal_save(run)
            notify(run)
        return
    except ValueError:
        answer = None
    adopt(run, message)
    crossed = run.ended_at and frappe.utils.get_datetime(message.creation) <= frappe.utils.get_datetime(run.ended_at)
    is_answer = bool(as_object(message.get('message_data')).get('selection_id') or crossed and unanswered(nodes, values))
    if is_answer:
        run.late_at, run.late_answer = frappe.utils.now_datetime(), str(answer or message.content or 'Message')[:500]
    else:
        remark(values, message, call_staff=message.message_type not in ('', None, 'text') or not only_courtesy(message.content))
        run.values = json.dumps(values)
    internal_save(run)
    notify(run)
    frappe.db.commit()
    reply = waiting.check_settings(version.settings).get('late_text')
    if reply and is_answer and run.outcome != OPTED_OUT:
        service.send(run, event, source, channel, reply, 'flow-' + event.name + '-late', late=True)


def unanswered(nodes, values: dict) -> bool:
    """Whether the flow ended with a question still open."""
    visits = values.get('_visits') or {}
    return any(node['kind'] in waiting.WAITING and node['id'] in visits and node['variable'] not in values for node in nodes)


@retry_callback
def stop_number(channel: str, number: str) -> None:
    """End every open campaign run of a number that opted out. Queued by the opt-out message."""
    for name in frappe.get_all(RUN, filters={'destination': number, 'status': ['in', OPEN], 'campaign': ['is', 'set']}, pluck='name'):
        key = frappe.db.get_value(RUN, name, 'conversation_key')
        lock = conversation_lock(key, blocking_timeout=40)
        if not lock.acquire():  # The number is marked already; its run ends as soon as the chat is free.
            frappe.enqueue('relay_core.flows.campaign_runs.stop_number', channel=channel, number=number, queue='long')
            return
        try:
            frappe.db.commit()
            run = frappe.get_doc(RUN, name)
            show_sent(run)
            if run.status in OPEN and frappe.db.get_value('Relay Campaign', run.campaign, 'channel') == channel:
                end(run, OPTED_OUT)
            frappe.db.commit()
        finally:
            with suppress(LockError):
                lock.release()


@retry_callback
def close_runs(campaign: str) -> None:
    """End every open run of a closed or cancelled campaign, in short transactions."""
    while True:
        now = frappe.utils.now_datetime()
        frappe.db.sql(f'''UPDATE `tab{RUN}` SET status='Cancelled', outcome=%s, reason=%s, due_at=NULL,
            ended_at=%s, modified=%s WHERE campaign=%s AND status IN %s LIMIT {CHUNK}''', (STOPPED, ENDED, now, now, campaign, OPEN))
        changed = frappe.db._cursor.rowcount
        frappe.db.commit()
        if changed < CHUNK:
            break
    from relay_core.bulk_updates import mark
    mark(campaign)
