"""Reminders and time limits of waiting steps. One bounded job per minute works off the runs that are due."""
import json
import random
import time
from contextlib import suppress
from datetime import timedelta
from functools import partial

import frappe
from redis.exceptions import LockError

from relay_core import features, locks
from relay_core.flows import campaign_runs, waiting
from relay_core.flows.contracts import render

RUN = 'Relay Flow Run'
SLICE_SECONDS = 45
BATCH = 50
LATER = 60  # Seconds until a run that could not be settled now is looked at again.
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
        campaign_runs.sync(name)
    while time.monotonic() < deadline:
        rows = due_runs()
        if not rows:
            return False
        if not settle(rows):
            return False  # Hub is unreachable; the next minute tries again with the same keys.
    return True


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


def settle(rows) -> bool:
    """Act on due runs, each under its conversation lock, so an answer and a reminder never cross."""
    from relay_core.flows.template_sends import deliver
    from relay_core.hub import HubError
    actor, held, batch = frappe.session.user, [], []
    try:
        for row in rows:
            lock = campaign_runs.conversation_lock(row.conversation_key, blocking_timeout=0)
            if not lock.acquire(blocking=False):
                postpone(row, 15)
                continue
            held.append(lock)
            frappe.db.commit()  # A fresh snapshot sees what the last holder committed.
            try:
                item = act(row)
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
                postpone(row)
                item = None
            finally:
                frappe.set_user(actor)
            if item:
                batch.append((row, *item))
        if batch:
            try:
                taken = deliver([(run, values, spec, key) for _, run, values, _, spec, key in batch])
            except HubError:
                frappe.db.rollback()
                for row, *_ in batch:
                    postpone(row)
                return False
            for _, run, _, node, _, key in batch:
                persist(partial(reminded, run, node, taken.get(key, False)))
        return True
    finally:
        for lock in held:
            with suppress(LockError):
                lock.release()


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
    version, source, channel = scope(run, message)
    nodes, values = run_nodes(run, version), json.loads(run.get('values') or '{}')
    settings, node = waiting.check_settings(version.get('settings')), nodes[run.step]
    reminders = node.get('reminders', [])
    if (run.reminders or 0) >= len(reminders):
        limit_reached(run, nodes, values, node)
        return None
    now = frappe.utils.now_datetime()
    allowed = waiting.quiet_end(now, settings)
    if allowed != now:  # The job ran late, into the quiet hours.
        frappe.db.set_value(RUN, run.name, 'due_at', allowed)
        frappe.db.commit()
        return None
    reminder = reminders[run.reminders or 0]
    visit = values.get('_visits', {}).get(node['id'], 1)
    if reminder.get('template'):
        key = f'{run.campaign_recipient}-w{run.step}-{visit}-{(run.reminders or 0) + 1}'
        return run, values, node, reminder['template'], key
    sent = send_text(run, source, channel, render(reminder['text'], values), step_key(run, node, values) + f'-w{(run.reminders or 0) + 1}')
    persist(partial(reminded, run, node, sent))
    return None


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
    number = (run.reminders or 0) + 1
    frappe.db.set_value(RUN, run.name, {'reminders': number, 'reminders_sent': (run.get('reminders_sent') or 0) + int(sent),
        'due_at': waiting.next_due(node, settings, frappe.utils.now_datetime(), number)})
    campaign_runs.notify(run)


def limit_reached(run, nodes, values, node) -> None:
    """End with the limit's outcome, or go on at its step through an event without a message."""
    from relay_core.automation.queue import QUEUE
    from relay_core.automation.service import internal_save
    from relay_core.flows.service import visit
    limit = node['timeout']
    if limit.get('outcome'):
        campaign_runs.end(run, limit['outcome'])
        frappe.db.commit()
        return
    visit(run, nodes, values, waiting.position(nodes, limit['next']))
    run.status, run.due_at = 'Running', None
    internal_save(run)
    event = frappe.get_doc({'doctype': 'Relay Flow Event', 'run': run.name, 'conversation_key': run.conversation_key,
                            'message_hash': 'time limit', 'input_applied': 1, 'status': 'Pending'})
    internal_save(event, new=True)
    campaign_runs.notify(run)
    frappe.enqueue('relay_core.flows.service.process', name=event.name, queue=QUEUE, enqueue_after_commit=True)
    frappe.db.commit()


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
