"""Reminders and time limits of waiting steps. One bounded job per minute works off the runs that are due."""
import json
import random
import time
from contextlib import suppress
from datetime import timedelta
from functools import partial

import frappe
from frappe.exceptions import QueueOverloaded
from redis.exceptions import LockError

from relay_core import features, locks
from relay_core.flows import campaign_runs, waiting
from relay_core.flows.contracts import render

RUN = 'Relay Flow Run'
SLICE_SECONDS = 45
BATCH = 50
LATER = 60  # Seconds until a run that could not be settled now is looked at again.
TRIES = 8  # Tries of one step that fail for an unknown reason, each after twice the time: about two hours in all.
HOLD = 600  # Seconds between two looks at a channel that is off, and for the answers that wait in Hub once it is on.
HOLD_LIMIT = timedelta(days=3)
METHOD = 'relay_core.flows.due.work'


def start(step=0) -> None:
    """A slice continues under the other of two job IDs, because its own is still running."""
    frappe.enqueue(METHOD, step=step, queue='long', timeout=SLICE_SECONDS + 300, job_id=f'relay-flow-due:{step % 2}',
                   deduplicate=True)


def work(step=0) -> None:
    if not features.is_enabled('flows'):
        return
    try:
        with locks.lock('relay-flow-due', timeout=SLICE_SECONDS + 300, blocking_timeout=1):
            more = settle_all(time.monotonic() + SLICE_SECONDS)
    except LockError:
        return  # Another worker does it.
    if more:
        start(step + 1)


def settle_all(deadline: float) -> bool:
    """True when the time ran out with runs left."""
    for name in frappe.get_all('Relay Campaign', filters={'flow_state': ['in', ['Open', 'Paused']],
                               'started_at': ['is', 'set']}, pluck='name', order_by='started_at desc', limit_page_length=50):
        follow(name)
    while time.monotonic() < deadline:
        rows = due_runs()
        if not rows:
            return False
        if not settle(rows):
            return False  # Hub is unreachable; the next minute tries again with the same keys.
    return True


def follow(name: str) -> None:
    """A campaign that cannot be followed now does not hold the others; the next minute tries it again."""
    try:
        campaign_runs.sync(name)
    except frappe.QueryDeadlockError:
        frappe.db.rollback()
    except Exception:
        frappe.db.rollback()
        frappe.log_error(title='Flow campaign could not be followed')
        frappe.db.commit()


def due_runs() -> list:
    frappe.db.commit()
    return frappe.db.sql(f'''SELECT f.name, f.conversation_key, f.due_at FROM `tab{RUN}` f
        LEFT JOIN `tabRelay Campaign` c ON c.name=f.campaign WHERE f.status='Waiting' AND f.due_at<=%s
        AND (COALESCE(f.campaign, '')='' OR c.flow_state IN ('Open', 'Finished') AND c.status IN ('Running', 'Completed'))
        ORDER BY f.due_at LIMIT {BATCH}''', frappe.utils.now_datetime(), as_dict=True)


def persist(job) -> None:
    """Write in a transaction of its own; another worker may have changed the same run since this one last read."""
    for attempt in range(8):
        frappe.db.commit()
        try:
            job()
            frappe.db.commit()
            return
        except frappe.QueryDeadlockError:
            frappe.db.rollback()
            if attempt == 7:
                raise
            time.sleep(random.uniform(.01, .05) * (attempt + 1))


def postpone(row, seconds=LATER) -> None:
    """Only when nobody else moved the run meanwhile."""
    persist(lambda: frappe.db.sql(f'UPDATE `tab{RUN}` SET due_at=%s WHERE name=%s AND due_at=%s',
                                  (frappe.utils.now_datetime() + timedelta(seconds=seconds), row.name, row.due_at)))


def failed(row) -> None:
    """Try again later and stop after a few tries. Only when nobody else moved the run meanwhile."""
    tries = (frappe.db.get_value(RUN, row.name, 'tries') or 0) + 1
    if tries >= TRIES:
        return stop(row.name, f'This step failed {TRIES} times. The error log has the details')
    due = frappe.utils.now_datetime() + timedelta(seconds=LATER * 2 ** (tries - 1))
    return persist(lambda: frappe.db.sql(f'UPDATE `tab{RUN}` SET due_at=%s, tries=%s WHERE name=%s AND due_at=%s',
                                         (due, tries, row.name, row.due_at)))


def hold(row) -> None:
    """The channel is off: the run waits for it, for a few days at most."""
    now, since = frappe.utils.now_datetime(), frappe.db.get_value(RUN, row.name, 'held_since')
    if since and now - since > HOLD_LIMIT:
        return stop(row.name, f'The channel was off for more than {HOLD_LIMIT.days} days')
    return persist(lambda: frappe.db.sql(f'UPDATE `tab{RUN}` SET due_at=%s, held_since=%s WHERE name=%s AND due_at=%s',
                                         (now + timedelta(seconds=HOLD), since or now, row.name, row.due_at)))


def settle(rows) -> bool:
    """Act on due runs, each under its conversation lock, so an answer and a reminder never cross."""
    from relay_core.flows.service import wake
    actor, held, batch = frappe.session.user, [], []
    try:
        for row in rows:
            lock = campaign_runs.conversation_lock(row.conversation_key, blocking_timeout=0)
            if not lock.acquire(blocking=False):
                postpone(row, 15)
                continue
            held.append((row.conversation_key, lock))
            frappe.db.commit()  # A fresh snapshot sees what the last holder committed.
            try:
                item = act(row)
            except campaign_runs.ChannelOff:
                frappe.db.rollback()
                hold(row)
                item = None
            except QueueOverloaded:
                frappe.db.rollback()
                postpone(row, 60)
                item = None
            except (frappe.PermissionError, frappe.ValidationError, ValueError) as error:
                frappe.db.rollback()
                stop(row.name, error)
                item = None
            except frappe.QueryDeadlockError:
                frappe.db.rollback()
                postpone(row, 5)
                item = None
            except Exception:
                frappe.db.rollback()
                frappe.log_error(title='Flow reminder failed')
                failed(row)
                item = None
            finally:
                frappe.set_user(actor)
            if item:
                batch.append((row, *item))
        campaigns = {}
        for item in batch:
            campaigns.setdefault(item[1].campaign, []).append(item)
        reached = True
        for group in campaigns.values():
            reached = reached and send_group(group)
            if not reached:
                for row, *_ in group:
                    postpone(row)
        return reached
    finally:
        for key, lock in held:
            with suppress(LockError):
                lock.release()
            with suppress(QueueOverloaded):  # The recovery takes what waits then.
                wake(key)


def send_group(group) -> bool:
    """One bulk call for the reminders of one campaign; False when Hub cannot be reached. When the call fails for
    another reason each reminder goes alone with the same key, so one bad row does not hold the others."""
    from relay_core.flows.template_sends import deliver
    actor = frappe.session.user
    try:
        taken = deliver([(run, values, spec, key) for _, run, values, _, spec, key in group])
    except Exception as error:
        frappe.db.rollback()
        frappe.set_user(actor)
        if is_unreachable(error):
            return False
        if len(group) > 1:
            return all(send_group([item]) for item in group)
        frappe.log_error(title='Flow reminder failed')
        failed(group[0][0])
        return True
    for _, run, _, node, _, key in group:
        persist(partial(reminded, run, node, taken.get(key, False)))
    return True


def is_unreachable(error) -> bool:
    """Hub gave no answer about the messages, or refused the site's own login: no run is at fault."""
    from relay_core.hub import HubError
    return isinstance(error, HubError) and (error.metadata.get('error', {}).get('http_status') in (401, 403)
                                            or not (error.detail or error.metadata))


def stop(name: str, error) -> None:
    run = frappe.get_doc(RUN, name)
    if run.status == 'Waiting':
        frappe.db.set_value(RUN, name, 'reason', str(error)[:140] or 'The flow was stopped')
        campaign_runs.end(run, campaign_runs.STOPPED if run.get('campaign') else '', 'Cancelled')
    frappe.db.commit()


def act(row):
    """Settle one due run. Returns (run, values, node, template, key) when its reminder joins the bulk call."""
    from relay_core.flows.service import run_nodes, scope, step_key
    run = frappe.get_doc(RUN, row.name)
    if run.status != 'Waiting' or run.due_at != row.due_at:
        return None
    if answer_arrived(run):
        postpone(row, 15)
        return None
    message = frappe.get_doc('Relay Message', run.last_message) if run.get('last_message') else None
    if run.get('campaign') and is_opted_out(run):
        campaign_runs.end(run, campaign_runs.OPTED_OUT)
        frappe.db.commit()
        return None
    campaign_runs.require_channel(frappe.db.get_value('Relay Flow Version', run.version, 'channel'))
    if run.get('held_since'):  # The channel is back: answers that waited in Hub come first.
        frappe.db.set_value(RUN, run.name, {'held_since': None, 'due_at': frappe.utils.now_datetime() + timedelta(seconds=HOLD)})
        frappe.db.commit()
        return None
    version, source, channel = scope(run, message)
    nodes, values = run_nodes(run, version), json.loads(run.get('values') or '{}')
    settings, node = waiting.check_settings(version.get('settings')), nodes[run.step]
    reminders, number = node.get('reminders', []), (run.reminders or 0) + 1
    now = frappe.utils.now_datetime()
    allowed = waiting.quiet_end(now, settings)
    if allowed != now and (number <= len(reminders) or node['timeout'].get('next')):  # It would write in the quiet hours.
        frappe.db.set_value(RUN, run.name, 'due_at', allowed)
        frappe.db.commit()
        return None
    refused_later(run, node, values)
    if number > len(reminders):
        limit_reached(run, nodes, values, node)
        return None
    reminder, key = reminders[number - 1], reminder_key(run, node, values, number)
    if reminder.get('template'):
        return run, values, node, reminder['template'], key
    sent = send_text(run, source, channel, render(reminder['text'], values), key)
    persist(partial(reminded, run, node, sent))
    return None


def reminder_key(run, node, values, number: int) -> str:
    """Stable per reminder, so a repeated send is the same message for Hub."""
    from relay_core.flows.service import step_key
    if node['reminders'][number - 1].get('template'):
        return f"{run.campaign_recipient}-w{run.step}-{values.get('_visits', {}).get(node['id'], 1)}-{number}"
    return step_key(run, node, values) + f'-w{number}'


def refused_mark(node, values, number: int) -> str:
    return f"{node['id']}:{values.get('_visits', {}).get(node['id'], 1)}:{number}"


def refused_later(run, node, values) -> None:
    """Hub took these reminders, but the channel refused them afterwards: they do not count as sent."""
    from relay_core.messaging import request_hash
    known, keys = values.get('_refused', []), {}
    for number in range(1, (run.reminders or 0) + 1):
        if (mark := refused_mark(node, values, number)) not in known:
            key = reminder_key(run, node, values, number)
            keys[key if node['reminders'][number - 1].get('template') else request_hash(key)] = mark
    lost = frappe.get_all('Relay Message', filters={'source_key': ['in', list(keys)], 'status': 'Failed'}, pluck='source_key') if keys else []
    if not lost:
        return
    values['_refused'] = known + [keys[key] for key in lost]
    run.values, run.reminders_refused = json.dumps(values), len(values['_refused'])
    run.reminders_sent = max(0, (run.reminders_sent or 0) - len(lost))
    frappe.db.set_value(RUN, run.name, {key: run.get(key) for key in ('values', 'reminders_refused', 'reminders_sent')})
    campaign_runs.notify(run)


def send_text(run, source, channel, text, key) -> bool:
    """False when the channel's reply window is over: the reminder is left out and the time goes on."""
    from relay_core.flows.service import send
    from relay_core.service_window import accepts_text
    if not accepts_text(source, channel):
        return False
    send(run, None, source, channel, text, key)
    return True


def reminded(run, node, sent: bool) -> None:
    """Count the reminder and set the next time from now, so a late job never sends two reminders together."""
    settings = waiting.check_settings(frappe.db.get_value('Relay Flow Version', run.version, 'settings'))
    number, values = (run.reminders or 0) + 1, json.loads(run.get('values') or '{}')
    refused = values.get('_refused', []) + ([] if sent else [refused_mark(node, values, number)])
    if refused:
        values['_refused'] = refused
    frappe.db.set_value(RUN, run.name, {'reminders': number, 'reminders_sent': (run.get('reminders_sent') or 0) + int(sent),
        'reminders_refused': len(refused), 'values': json.dumps(values), 'tries': 0,
        'due_at': waiting.next_due(node, settings, frappe.utils.now_datetime(), number)})
    campaign_runs.notify(run)


def limit_reached(run, nodes, values, node) -> None:
    """End with the limit's outcome, or go on at its step through an event without a message."""
    from relay_core.automation.queue import QUEUE
    from relay_core.automation.service import internal_save
    from relay_core.flows.service import visit
    if run.get('campaign') and (outcome := unasked(run, values, node)):
        run.reason = outcome[1]
        frappe.db.set_value(RUN, run.name, 'reason', run.reason)
        campaign_runs.end(run, outcome[0])
        frappe.db.commit()
        return
    limit = node['timeout']
    if limit.get('outcome'):
        campaign_runs.end(run, limit['outcome'])
        frappe.db.commit()
        return
    visit(run, nodes, values, waiting.position(nodes, limit['next']))
    run.status, run.due_at, run.tries = 'Running', None, 0
    internal_save(run)
    event = frappe.get_doc({'doctype': 'Relay Flow Event', 'run': run.name, 'conversation_key': run.conversation_key,
                            'message_hash': 'time limit', 'input_applied': 1, 'status': 'Pending'})
    internal_save(event, new=True)
    campaign_runs.notify(run)
    frappe.enqueue('relay_core.flows.service.process', name=event.name, queue=QUEUE, enqueue_after_commit=True)
    frappe.db.commit()


def unasked(run, values, node) -> tuple[str, str] | None:
    """(result, reason) when the silence of the person says nothing: the question or none of its reminders reached them."""
    if not run.step and not campaign_runs.was_delivered(run):
        return campaign_runs.NOT_DELIVERED, 'The message was sent, but it was not delivered in time'
    numbers = range(1, len(node.get('reminders', [])) + 1)
    if numbers and all(refused_mark(node, values, number) in values.get('_refused', []) for number in numbers):
        return campaign_runs.NOT_REMINDED, 'No reminder of this step could be sent'
    return None


def answer_arrived(run) -> bool:
    """The person wrote and the message is not processed yet: the answer goes first."""
    if frappe.db.exists('Relay Flow Event', {'conversation_key': run.conversation_key, 'status': 'Pending'}):
        return True
    if not run.get('campaign'):
        return False
    channel = frappe.db.get_value('Relay Campaign', run.campaign, 'channel')
    return bool(frappe.db.exists('Relay Message', {'automation_status': 'Pending', 'direction': 'Incoming', 'channel': channel,
                                                   'sender_endpoint': run.destination}))


def is_opted_out(run) -> bool:
    from relay_core.bulk_campaigns import endpoint_facts
    return bool(endpoint_facts(frappe.db.get_value('Relay Campaign', run.campaign, 'channel'), [run.destination])[1])
