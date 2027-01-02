"""Send a campaign message again: to one person, or to everybody whose message failed. Never twice to somebody who got it."""
import json

import frappe

from relay_core import locks
from relay_core.automation.service import internal_save

RECIPIENT, RUN = 'Relay Campaign Recipient', 'Relay Flow Run'
UNSURE = ('Sent', 'Uncertain')  # It left, and no phone confirmed it.
ON_THE_WAY = 'The message is on its way.'
ARRIVED = 'This person got the message.'
MAYBE = 'The message was sent but not delivered yet. It can still arrive, so this person may get it twice.'
NOT_SENT = 'This person was left out. Make a new campaign for them.'


def state(status: str, answered=False, closed=False) -> tuple[str, str]:
    """('yes'|'ask'|'no', why) for one row of a campaign."""
    if closed:
        return 'no', 'This campaign was ended.'
    if answered or status in ('Delivered', 'Read'):
        return 'no', ARRIVED
    if status == 'Failed':
        return 'yes', ''
    if status in UNSURE:
        return 'ask', MAYBE
    return 'no', NOT_SENT if status in ('Skipped', 'Cancelled') else ON_THE_WAY


def is_closed(doc) -> bool:
    return doc.status not in ('Running', 'Completed') or doc.get('flow_state') == 'Closed'


def counts(doc) -> dict:
    """{failed, waiting}: whom a second sending is for, and who was not reached yet but still may be."""
    if not doc.started_at or is_closed(doc):
        return {'failed': 0, 'waiting': 0}
    rows = dict(frappe.db.sql(f'''SELECT r.status, COUNT(*) FROM `tab{RECIPIENT}` r LEFT JOIN `tab{RUN}` f ON f.name=CONCAT('RELAY-FR-', r.name)
        WHERE r.campaign=%s AND r.status IN ('Failed', 'Sent', 'Uncertain') AND COALESCE(f.start_message, '')='' AND r.replied_at IS NULL GROUP BY 1''', doc.name))
    return {'failed': rows.get('Failed', 0), 'waiting': sum(rows.get(status, 0) for status in UNSURE)}


def rows_for(doc, row=None, sure=False) -> list[str]:
    """The names of the rows that go out again, read under the lock of the campaign."""
    wanted = ('Failed', *(UNSURE if row and sure else ()))
    return [name for name, in frappe.db.sql(f'''SELECT r.name FROM `tab{RECIPIENT}` r LEFT JOIN `tab{RUN}` f ON f.name=CONCAT('RELAY-FR-', r.name)
        WHERE r.campaign=%s AND r.status IN %s AND COALESCE(f.start_message, '')='' AND r.replied_at IS NULL {'AND r.sheet_row=%s' if row else ''}''',
        (doc.name, wanted, *([frappe.utils.cint(row)] if row else [])))]


@frappe.whitelist(methods=['POST'])
def send(name, expected, row=None, sure=0):
    """The message again under a new key. `expected` is how many people the button showed; another number now sends nothing."""
    from relay_core.bulk_campaigns import WAIT, bulk, check_ready, enqueue, lock_campaign, next_attempt, phase, read
    from relay_core.bulk_updates import changed, open_reply_window
    doc, sure, expected = bulk(name, ('Running', 'Completed')), bool(frappe.utils.cint(sure)), frappe.utils.cint(expected)
    refuse(doc, row, sure)
    media = check_ready(doc)  # Hub calls stay outside the lock.
    with locks.lock('relay-bulk-control:' + name, timeout=30, blocking_timeout=10):
        lock_campaign(name)
        doc = bulk(name, ('Running', 'Completed'))
        refuse(doc, row, sure)
        names = rows_for(doc, row, sure)
        if len(names) != expected:
            frappe.throw(f'{len(names)} people would get the message again now, not {expected}. Look at the list again.')
        again(names, f'-retry{next_attempt(doc)}')
        open_reply_window(doc.reply_window_hours)
        doc.update(media)
        doc.execution_user, doc.finished_at = frappe.session.user, None
        doc.status, doc.last_error = 'Running', ''
        phase(doc, 'Sending again')
        internal_save(doc)
        frappe.db.commit()  # Before the lock is released, so a second click sees it.
    frappe.cache.delete_value(WAIT + name)
    enqueue('send_job', name, slot='control')
    changed(name)
    return {'sent': len(names), 'campaign': read(name)}


def refuse(doc, row, sure: bool) -> None:
    """Say why nobody, or not this person, can get the message again."""
    if is_closed(doc):
        frappe.throw('This campaign was ended, so nothing can be sent again')
    if not row:
        if not counts(doc)['failed']:
            frappe.throw('There is no failed message to send again')
        return
    found = frappe.db.sql(f'''SELECT r.status, COALESCE(f.start_message, r.replied_at) AS answer FROM `tab{RECIPIENT}` r LEFT JOIN `tab{RUN}` f ON f.name=CONCAT('RELAY-FR-', r.name)
        WHERE r.campaign=%s AND r.sheet_row=%s''', (doc.name, frappe.utils.cint(row)), as_dict=True)
    if not found:
        frappe.throw('This person is not in the campaign', frappe.DoesNotExistError)
    can, why = state(found[0].status, bool(found[0].answer))
    if can == 'no' or can == 'ask' and not sure:
        frappe.throw(why)


def again(names, suffix: str) -> None:
    """Rows back to the start under a new key. Their runs stop until the new message is out; its sending opens them again."""
    from relay_core.flows.campaign_runs import NOT_DELIVERED
    now = frappe.utils.now_datetime()
    for start in range(0, len(names), 1000):
        part = tuple(names[start:start + 1000])
        frappe.db.sql(f'''UPDATE `tab{RUN}` SET status='Cancelled', outcome=%s, due_at=NULL, ended_at=%s, modified=%s
            WHERE campaign_recipient IN %s AND (status='Waiting' AND step=0 OR outcome=%s)''', (NOT_DELIVERED, now, now, part, NOT_DELIVERED))
        frappe.db.sql(f'''UPDATE `tab{RECIPIENT}` SET status='Pending', reason='', error_code=0, delivery_id='', provider_id=NULL, attempted=0,
            done_at=NULL, done_by=NULL, request_key=CONCAT(recipient_key, %s), modified=%s WHERE name IN %s''', (suffix, now, part))
