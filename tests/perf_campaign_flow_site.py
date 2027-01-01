"""Time to open and to remind PEOPLE runs of one message flow campaign at once; a simulated Hub takes the messages."""
import os
import time

from campaign_flow_site import HUB, JOBS, advance, bulk, campaign, campaign_flows, due, fixtures, flow, frappe, numbers, patches, plain, settle

from relay_core import bulk_updates, campaign_flow_report as reports

PEOPLE = int(os.environ.get('RELAY_FLOW_PERF_PEOPLE', '3000'))


def timed(label, job):
    started = time.perf_counter()
    result = job()
    print(f'{label}: {time.perf_counter() - started:.2f} s', flush=True)
    return result


def main():
    channel, people = fixtures(), numbers(PEOPLE)
    title = timed(f'{PEOPLE} rows created, started and sent', lambda: campaign(channel, flow(channel, plain()), people))
    rows = [{'id': '1', 'key': key, 'state': 'submitted', 'message_id': row['id'], 'status': 'delivered', 'updated_at': 'x'}
            for key, row in HUB.sent.items()]
    frappe.db.commit()
    timed('delivery reports applied', lambda: [bulk_updates.apply_rows(rows[at:at + 200]) for at in range(0, len(rows), 200)])
    timed('runs opened', settle)
    assert frappe.db.count('Relay Flow Run', {'campaign': title, 'status': 'Waiting'}) == PEOPLE
    advance(31)
    timed(f'{PEOPLE} first reminders (in slices of 45 s)', lambda: (due.work(), settle()))
    assert sum(len(HUB.templates(number)) for number in people[:20]) == 40 and not JOBS
    done = frappe.db.count('Relay Flow Run', {'campaign': title, 'reminders': 1})
    assert done == PEOPLE, done
    advance(61)
    timed(f'{PEOPLE} second reminders, every number in the contacts now', lambda: (due.work(), settle()))
    print('bulk calls:', HUB.bulk_calls)
    timed('campaign page with counts', lambda: bulk.read(title))
    timed('report page', lambda: reports.report(title))
    timed('Excel', lambda: reports.download(title))
    campaign_flows.control(title, 'close')
    timed('closed', settle)


if __name__ == '__main__':
    with patches():
        main()
