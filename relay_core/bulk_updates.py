"""Coalesced Hub outcomes, reply links and throttled progress for bulk campaigns."""
import time
import frappe
from frappe.exceptions import QueueOverloaded
from relay_core.settings import value as connection_value

RECIPIENT = 'Relay Campaign Recipient'
# Uncertain ranks above Queued: Hub reports it after the send started, and a later receipt can still move it on.
RANK = {'Pending': 0, 'Queued': 1, 'Uncertain': 2, 'Cancelled': 3, 'Sent': 4, 'Failed': 5, 'Delivered': 6, 'Read': 7}
STATUS = {'sent': 'Sent', 'delivered': 'Delivered', 'read': 'Read', 'failed': 'Failed'}
STATE = {'queued': 'Queued', 'submitting': 'Queued', 'submitted': 'Sent', 'rejected': 'Failed',
         'uncertain': 'Uncertain', 'cancelled': 'Cancelled'}
REACHABLE = "('Pending', 'Queued', 'Uncertain', 'Sent', 'Delivered', 'Read')"  # Rows a reply may answer once attempted.
FINAL = ('submitted', 'rejected', 'uncertain', 'cancelled')
UNCONFIRMED = 'WhatsApp did not confirm this message, so it may or may not have been sent'
NO_OUTCOME = 'Hub reported no final outcome within 6 hours, so it may or may not have been sent'
STALE_HOURS = 6  # Hub sends a queued row within minutes, retries included; a row held this long lost its outcome.
STALE_BATCH = 50
NO_DELIVERY = 'delivery unavailable'
PROGRESS_SECONDS = 3
# A refresh may sleep out the throttle. Workers take 'short' before 'long', so back-to-back refreshes there
# held send slices back; in 'long' they take turns with them.
QUEUE = 'long'
REPLY_GATE = 'relay-bulk-reply-until'
DIRTY = 'relay-bulk-dirty'
PUBLISHED = 'relay-bulk-progress-at:'


def target(row):
    return STATUS[row['status']] if row['status'] else STATE[row['state']]


def lower(status):
    return tuple(name for name, rank in RANK.items() if rank < RANK[status])


def reason(error):
    if not error:
        return ''
    detail = ': '.join(part for part in (error.get('title'), error.get('message')) if part)
    return (f"Meta error {error['code']}" + (f': {detail}' if detail else '') if error.get('code') else detail)[:500]


def project_batch(event, rows):
    if event.account != connection_value('relay_hub_account'):
        raise ValueError('Bulk updates belong to another account')
    apply_rows(rows)
    frappe.db.set_value('Relay Hub Event', event.name, 'projection_status', 'Projected')


def apply_rows(rows):
    """Monotonic apply with one UPDATE per target status; the status guard lives in SQL so replays and races
    cannot regress."""
    timeline, groups = [], {}
    for row in sorted(rows, key=lambda item: item['key']):
        status = target(row)
        error = row.get('error') or {}
        detail = reason(error) or (UNCONFIRMED if status == 'Uncertain' else '')
        timeline.append({'key': row['key'], 'status': status, 'message_id': row['message_id'], 'reason': detail})
        groups.setdefault(status, []).append((row['key'], row['message_id'], str(row['id']), error.get('code') or 0, detail))
    for status in sorted(groups, key=RANK.get):
        failure = ', r.error_code=u.code, r.reason=u.reason' if status in ('Failed', 'Uncertain') else ''
        table, values = derived(('request_key', 'message_id', 'delivery_id', 'code', 'reason'), groups[status])
        frappe.db.sql(f'''UPDATE `tab{RECIPIENT}` r JOIN ({table}) u ON r.request_key=u.request_key
            SET r.status=%s, r.provider_id=IF(u.message_id='', r.provider_id, u.message_id),
            r.delivery_id=u.delivery_id{failure}, r.modified=%s WHERE r.status IN %s''',
            (*values, status, frappe.utils.now_datetime(), lower(status)))
    names = frappe.get_all(RECIPIENT, filters={'request_key': ['in', [row['key'] for row in rows]]},
                           pluck='campaign', distinct=True, limit_page_length=0)
    from relay_core.bulk_timeline import apply
    apply(timeline)
    for name in names:
        changed(name)  # Also after cancel: rows Hub still sent keep moving, and so do the counters.


def reconcile_stale(doc):
    """Read by request key the rows Hub has held for STALE_HOURS and apply what Hub reports. A lookup never
    sends again. A row without a final outcome becomes Uncertain, so the campaign can complete."""
    rows = frappe.db.sql(f'''SELECT request_key, delivery_id FROM `tab{RECIPIENT}` WHERE campaign=%s AND status='Queued'
        AND modified < %s ORDER BY modified LIMIT {STALE_BATCH}''', (doc.name, frappe.utils.add_to_date(None, hours=-STALE_HOURS, as_datetime=True)),
        as_dict=True)
    if not rows:
        return
    from relay_core import whatsapp
    from relay_core.hub_channels import hub_arguments
    hub, updates = whatsapp.client(), []
    for row in rows:
        try:
            found = hub.call_tool('whatsapp.deliveries', hub_arguments(doc.channel, {'request_key': row.request_key}))
            delivery = (found.get('deliveries') or [{}])[0]
        except whatsapp.HubError as exc:
            if NO_DELIVERY not in (exc.detail or ''):
                break  # Hub is unreachable; the next recovery run asks again.
            delivery = {}
        updates.append(stale_update(row, delivery))
    if updates:
        apply_rows(updates)
        frappe.db.commit()


def stale_update(row, delivery):
    """One bulk update row from a Hub delivery lookup."""
    state = delivery.get('state') if delivery.get('key') == row.request_key else None
    if state not in FINAL:
        return {'id': row.delivery_id, 'key': row.request_key, 'state': 'uncertain', 'message_id': '', 'status': '',
                'error': {'message': NO_OUTCOME}}
    messages = (delivery.get('result') or {}).get('messages') if state == 'submitted' else None
    code = (delivery.get('provider_error') or {}).get('code')
    error = {'code': code} if type(code) is int else {}
    if state == 'rejected' and delivery.get('error'):
        error['message'] = str(delivery['error'])[:300]
    return {'id': delivery.get('id') or row.delivery_id, 'key': row.request_key, 'state': state,
            'message_id': str((messages or [{}])[0].get('id') or ''), 'status': '', 'error': error}


def derived(columns, rows):
    """A derived table of rows for one multi-row UPDATE ... JOIN, and its flat parameters."""
    first = 'SELECT ' + ', '.join(f'%s AS {column}' for column in columns)
    other = ' UNION ALL SELECT ' + ', '.join(['%s'] * len(columns))
    return first + other * (len(rows) - 1), [value for row in rows for value in row]


def open_reply_window(hours):
    until = time.time() + int(hours or 72) * 3600 + 86400
    current = frappe.utils.flt(frappe.cache.get_value(REPLY_GATE))
    frappe.cache.set_value(REPLY_GATE, max(until, current))


def reply_window_open():
    until = frappe.cache.get_value(REPLY_GATE)
    if until is None:
        now = frappe.utils.now_datetime()  # The stored times have the site's clock; the database may have another zone.
        left = frappe.db.sql('''SELECT MAX(TIMESTAMPDIFF(SECOND, %s, COALESCE(finished_at, %s)) + reply_window_hours * 3600)
            FROM `tabRelay Campaign` WHERE operation IN ('templates.send', 'messages.send', 'messages.media')
            AND started_at IS NOT NULL''', (now, now))[0][0]
        until = time.time() + float(left) if left is not None else 0.0
        frappe.cache.set_value(REPLY_GATE, until, expires_in_sec=600)
    return float(until) > time.time()


def link_reply(row):
    """Link an inbound WhatsApp message to the campaign row it answers: the row whose provider ID it quotes,
    else the newest row Hub holds or sent to that number in an open reply window. A reply can arrive before
    Hub reports the provider ID; recount counts it once that ID is known."""
    if not reply_window_open():
        return None
    reply_to = (row.get('provider_context') or {}).get('reply_to_message_id')
    match = None
    if reply_to:
        match = frappe.db.sql(f'SELECT name, campaign FROM `tab{RECIPIENT}` WHERE provider_id=%s LIMIT 1', reply_to, as_dict=True)
    if not match:
        match = frappe.db.sql(f'''SELECT r.name, r.campaign FROM `tab{RECIPIENT}` r JOIN `tabRelay Campaign` c ON c.name=r.campaign
            WHERE r.destination=%s AND r.attempted=1 AND r.status IN {REACHABLE}
            AND c.started_at >= %s - INTERVAL c.reply_window_hours HOUR ORDER BY r.creation DESC LIMIT 1''',
            (row['from'], frappe.utils.now_datetime()), as_dict=True)
    if not match:
        return None
    frappe.db.sql(f'UPDATE `tab{RECIPIENT}` SET replied_at=%s, reply_provider_id=%s WHERE name=%s AND replied_at IS NULL',
                  (frappe.utils.now_datetime(), row['id'], match[0].name))
    changed(match[0].campaign)
    return match[0].name


def changed(name):
    """After commit, mark the campaign; the change that marks it enqueues one trailing refresh."""
    frappe.db.after_commit.add(lambda: mark(name))


def mark(name):
    if frappe.cache.execute_command('SADD', frappe.cache.make_key(DIRTY), name):
        try:
            frappe.enqueue('relay_core.bulk_updates.refresh', name=name, queue=QUEUE, timeout=120)
        except QueueOverloaded:
            pass  # The work that changed the campaign is committed; recover() refreshes what is still marked.


def refresh(name):
    """Single owner of campaign counters, completion and progress events, at most one per PROGRESS_SECONDS.
    It waits out the rest of that time instead of dropping the change, so the last change is always published."""
    delay = PROGRESS_SECONDS - (time.time() - frappe.utils.flt(frappe.cache.get_value(PUBLISHED + name)))
    if delay > 0:
        time.sleep(delay)
    frappe.cache.srem(DIRTY, name)  # Before the snapshot: a later change marks again and gets its own refresh.
    frappe.db.commit()  # A fresh snapshot: count what committed during the wait.
    progress = recount(name)
    from relay_core.flows.campaign_runs import sync
    from relay_core.campaign_attention import store
    try:
        sync(name)
        progress = {**progress, 'attention': store(name)}
    except frappe.QueryDeadlockError:  # It met an answer being written: the next refresh does it again.
        frappe.db.rollback()
        mark(name)
    publish(name, progress)
    frappe.cache.set_value(PUBLISHED + name, time.time(), expires_in_sec=60)


def recover():
    """Refresh campaigns a stopped worker left marked."""
    for name in list(frappe.cache.smembers(DIRTY))[:50]:
        name = name.decode() if isinstance(name, bytes) else name
        frappe.enqueue('relay_core.bulk_updates.refresh', name=name, queue=QUEUE, timeout=120)


def tally(rows):
    by_status = {row[0]: row[1] for row in rows}
    total = sum(by_status.values())

    def count(*statuses):
        return sum(by_status.get(status, 0) for status in statuses)

    return {'total': total - count('Skipped'), 'skipped': count('Skipped'),
            'queued': count('Pending', 'Dispatching', 'Queued'),
            'sent': count('Sent', 'Submitted', 'Delivered', 'Read'), 'delivered': count('Delivered', 'Read'),
            'read': count('Read'), 'failed': count('Failed', 'Rejected'), 'replied': sum(row[2] for row in rows)}


def live_counts(name) -> dict:
    """The counters from the rows themselves; the campaign's own fields follow a moment later. total leaves out skipped rows."""
    # A reply counts once Hub reports the provider ID of a send that did not fail.
    rows = frappe.db.sql(f'''SELECT status, COUNT(*), CAST(SUM(replied_at IS NOT NULL AND IFNULL(provider_id, '')!=''
        AND status NOT IN ('Failed', 'Rejected')) AS SIGNED)
        FROM `tab{RECIPIENT}` WHERE campaign=%s GROUP BY status''', name)
    return tally([(status, int(total), int(replied or 0)) for status, total, replied in rows])


def recount(name):
    from relay_core.bulk_campaigns import lock_campaign
    status = lock_campaign(name)  # Before the count: the counts and the status written below are current.
    counts = live_counts(name)
    values = {key + '_count': value for key, value in counts.items()}
    if status == 'Running' and counts['queued'] == 0:
        values.update(status='Completed', finished_at=frappe.utils.now_datetime())
        from relay_core.bulk_campaigns import phase
        doc = frappe.get_doc('Relay Campaign', name)
        phase(doc, 'Completed')
        values['arguments'] = doc.arguments
    frappe.db.set_value('Relay Campaign', name, values, update_modified=False)
    frappe.db.commit()
    return {'counts': counts, 'status': values.get('status', status)}


def publish(name, progress):
    frappe.publish_realtime('relay_campaign_progress', dict(progress, name=name),
                            doctype='Relay Campaign', docname=name)
