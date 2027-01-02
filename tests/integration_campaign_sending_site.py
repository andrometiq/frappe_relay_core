"""Campaigns on their way over HTTP on a site without a Hub: clocks, text, photo and video, two numbers, pause, end, files, rights.

Run like integration_campaign_screens_site.py. With RELAY_TEST_ZONES="+00:00 Asia/Kolkata" the database and the site have
different clocks, as on a server; "+05:30 UTC" is the other way round."""
import io
import sys

import requests
from campaign_flow_site import (ACCOUNT, DB_ZONE, HUB, MANAGER, RUNNER, SITE_ZONE, bulk_updates, delivered, fixtures, frappe, numbers,
                                outcome, pass_time, patches, run_of, settle, tap, write)
from integration_campaign_screens_site import (BASE, KEYS, MAPPING, OTHER, OUTSIDER, call, label, made, read, rows, serve, start, template, turned_on, user,
                                               write_old)
from openpyxl import load_workbook

from relay_core import campaign_schedule

NOW = frappe.utils.now_datetime
PNG = (b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\rIDATx\x9cc\xf8\xcf\xc0\xf0'
       b'\x1f\x00\x05\x00\x01\xff\x89\x99=\x1d\x00\x00\x00\x00IEND\xaeB`\x82')
TEXT = {'phone': 'phone', 'fields': {'text:Name': 'Name'}}


def near(value, minutes=0, slack=90):
    """Whether a time of the server is the site's clock, `minutes` ago."""
    value = frappe.utils.get_datetime(value)
    return abs((NOW() - value).total_seconds() - minutes * 60) < slack


def sheet(path, **values):
    """The rows of a downloaded Excel file."""
    answer = requests.get(BASE[0] + path, params=values, headers=KEYS[RUNNER], timeout=60)
    assert answer.status_code == 200 and 'spreadsheetml' in answer.headers['Content-Type'], (path, answer.status_code, answer.text[:300])
    return [tuple('' if cell is None else cell for cell in row) for row in load_workbook(io.BytesIO(answer.content)).active.iter_rows(values_only=True)]


def listed(mark):
    return read('campaigns.directory', sort='newest', query=mark)


def clock(channel):
    """One clock in the data, the site's: the list, the report, attention, Done, late answers, send again and the Excel file."""
    name = template(label(), 'Yes', 'No')
    turned_on(channel, name, 'Yes', 'No', attention={'No answer': True})
    yes, late, lost, silent = people = numbers(4)
    early, _ = made(channel, name, numbers(1), usual=1)
    start(early)
    title, _ = made(channel, name, people, usual=1)
    start(title)
    page = listed(name)
    assert [row['name'] for row in page['items']] == [title, early] and all(near(row['sent_at']) and near(row['listed_at']) for row in page['items']), page
    assert page['time_zone'] == frappe.utils.get_system_timezone() and (not SITE_ZONE or page['time_zone'] == SITE_ZONE)
    delivered(only=[yes, late, silent])
    delivered('failed', only=[lost])
    tap(yes, 'Yes')
    row = lambda number, group=None: next(item for part in read('campaign_attention.people', name=title)['groups'] for item in part['items']  # noqa: E731
                                          if item['destination'] == number and group in (None, part['kind']))
    assert near(row(lost, 'undelivered')['at']), row(lost)
    assert near(run_of(title, silent).waiting_since) and near(run_of(title, silent).due_at, minutes=-240), run_of(title, silent)
    pass_time(239)
    assert outcome(title, silent) == ('Waiting', ''), 'Too early'
    pass_time(2)
    assert outcome(title, silent) == ('Completed', 'No answer') and near(row(silent)['ended_at']), 'Too late'
    tap(late, 'No')
    found = row(late, 'late')
    assert near(found['late_at']) and near(found['at']), found
    done = call('campaign_attention.done', name=title, row=found['sheet_row'])['person']['done']
    assert near(done['at']) and not [part for part in read('campaign_attention.people', name=title)['groups'] if part['kind'] == 'late'], done
    tap(late, 'Yes')
    assert row(late, 'late')['done'] is None, 'A newer answer comes after Done on the same clock'
    call('campaign_again.send', name=title, row=row(lost)['sheet_row'], expected=1)
    delivered('failed', only=[key for key, sent in HUB.sent.items() if sent['to'] == lost and '-retry' in key])
    assert near(row(lost, 'undelivered')['at']) and run_of(title, lost) is None, row(lost)
    call('campaign_again.send', name=title, row=row(lost)['sheet_row'], expected=1)
    delivered(only=[key for key, sent in HUB.sent.items() if sent['to'] == lost and '-retry2' in key])
    assert near(run_of(title, lost).waiting_since) and near(run_of(title, lost).due_at, minutes=-240), run_of(title, lost)
    page = read('bulk_campaigns.read', name=title)
    assert near(page['started_at']) and all(near(entry['at']) for entry in page['phases']), page['phases']
    head, *lines = sheet('campaign_flow_report.download', name=title)
    lines = {str(line[1]): dict(zip(reversed(head), reversed(line))) for line in lines}  # The first "Answered at" is the template's.
    shown = {item['destination']: item for item in read('campaign_flow_report.report', name=title)['items']}
    assert set(lines) == set(people) == set(shown)
    for number, item in shown.items():
        for cell, value in ((lines[number]['Answered at'], (item['answers'].get('answer') or {}).get('at')), (lines[number]['Ended at'], item['ended_at']),
                            (lines[number]['Late answer at'], item['late_at'])):
            assert cell == str(value or '')[:16], (number, cell, value)
    assert near(lines[yes]['Answered at'], slack=150) and near(lines[late]['Late answer at'], slack=150)
    replied = frappe.db.get_value('Relay Campaign Recipient', {'campaign': title, 'destination': yes}, ['replied_at', 'modified'], as_dict=True)
    assert near(replied.replied_at), replied
    stored = frappe.db.sql('SELECT MAX(creation), MAX(modified) FROM `tabRelay Campaign Recipient` WHERE campaign=%s', title)[0]
    assert all(near(value, slack=300) for value in stored), stored
    print(f"PASS every time is the site's clock (database {DB_ZONE or 'as the laptop'}, site {page['time_zone']}): list, report, attention, Done, late, again, Excel")


def later(channel):
    """Send later, the reply window and a Hub that never answered count on the same clock."""
    name = template(label(), 'Yes', 'No')
    title, _ = made(channel, name, numbers(1))
    page, at = read('bulk_campaigns.read', name=title), frappe.utils.add_to_date(None, hours=1)
    values = {'name': title, 'action': 'schedule', 'check': page['check'], 'expected_recipients': 1}
    call('bulk_campaigns.control', 'in the future', scheduled_at=str(frappe.utils.add_to_date(None, minutes=-2))[:19], **values)
    planned = call('bulk_campaigns.control', scheduled_at=str(at)[:19], **values)
    assert planned['status'] == 'Scheduled' and planned['scheduled_at'][:16] == str(at)[:16], planned['scheduled_at']
    other, _ = made(channel, name)
    assert {row['name']: row['now']['state'] for row in listed(name)['items']} == {title: 'planned', other: 'draft'}
    campaign_schedule.start_due()
    settle()
    assert read('bulk_campaigns.read', name=title)['status'] == 'Scheduled', 'Too early'
    frappe.db.sql('UPDATE `tabRelay Campaign` SET scheduled_at=scheduled_at - INTERVAL 59 MINUTE WHERE name=%s', title)
    campaign_schedule.start_due()
    settle()
    assert read('bulk_campaigns.read', name=title)['status'] == 'Scheduled', 'A minute too early'
    frappe.db.sql('UPDATE `tabRelay Campaign` SET scheduled_at=scheduled_at - INTERVAL 2 MINUTE WHERE name=%s', title)
    campaign_schedule.start_due()
    settle()
    page = read('bulk_campaigns.read', name=title)
    assert page['started_at'] and near(page['started_at']), page['started_at']
    assert [row['name'] for row in listed(name)['items']][0] == title, 'Sent is newer than made'
    soon, slow = people = numbers(2)
    title, _ = made(channel, name, people, reply_window_hours=2)
    start(title)
    delivered(only=people)
    for hours, number in ((1, soon), (3, slow)):  # Both started `hours` ago.
        frappe.db.sql('UPDATE `tabRelay Campaign` SET started_at=%s, finished_at=%s WHERE name=%s', (*[frappe.utils.add_to_date(None, hours=-hours)] * 2, title))
        frappe.cache.delete_value(bulk_updates.REPLY_GATE)
        write(number, 'Hello')
    replied = {row.destination: row.replied_at for row in frappe.get_all('Relay Campaign Recipient', filters={'campaign': title}, fields=['destination', 'replied_at'])}
    assert replied[soon] and near(replied[soon]) and replied[slow] is None, replied
    held, old = people = numbers(2)
    title, _ = made(channel, name, people)
    start(title)
    for number, hours in ((held, 5), (old, 7)):  # Hub took both and never said more.
        frappe.db.sql('UPDATE `tabRelay Campaign Recipient` SET modified=%s WHERE campaign=%s AND destination=%s', (frappe.utils.add_to_date(None, hours=-hours), title, number))
    bulk_updates.reconcile_stale(frappe.get_doc('Relay Campaign', title))
    frappe.db.commit()
    state = {row.destination: row.status for row in frappe.get_all('Relay Campaign Recipient', filters={'campaign': title}, fields=['destination', 'status'])}
    assert state == {held: 'Queued', old: 'Uncertain'}, state
    print('PASS send later starts at the minute it says, an answer counts as long as it should, and the Hub is asked after six hours')


def sent_to(number):
    return [row for row in HUB.sent.values() if row['to'] == number]


def text(channel):
    """A text goes out with each person's own words to those who wrote in the last day; the others fail with a reason."""
    near_one, far, never = people = numbers(3)
    for number in (near_one, far):
        write(number, 'Hello')
    title, page = made(channel, None, message={'kind': 'text', 'body': 'Hello {{Name}}, your order is ready.'})
    assert page['template'] is None and page['message']['body']
    call('campaign_drafts.set_rows', name=title, rows=[{'phone': number, 'Name': f'Person {number[-3:]}'} for number in people], mapping=TEXT)
    assert read('bulk_campaigns.window', name=title) == {'open': 2, 'closed': 0}
    page = read('bulk_campaigns.read', name=title)
    assert (page['counts']['total'], page['counts']['skipped'], page['error_rows'][0]['destination']) == (2, 1, never), page['counts']
    # A day later the message of one of them is too old.
    frappe.db.sql('UPDATE `tabRelay Message` SET creation=creation - INTERVAL 25 HOUR, sent_at=sent_at - INTERVAL 25 HOUR WHERE sender_endpoint=%s', far)
    assert read('bulk_campaigns.window', name=title) == {'open': 1, 'closed': 1}
    start(title)
    page = read('bulk_campaigns.read', name=title)
    assert [(row['operation'], row['body']) for row in sent_to(near_one)] == [('messages.send', f'Hello Person {near_one[-3:]}, your order is ready.')], sent_to(near_one)
    assert not sent_to(far) and not sent_to(never) and page['counts']['failed'] == 1, page['counts']
    delivered(only=[near_one])
    write(near_one, 'Thank you')
    page = read('bulk_campaigns.read', name=title)
    assert (page['status'], page['counts']['delivered'], page['counts']['replied'], page['flow']) == ('Completed', 1, 1, None), page['counts']
    assert {row['destination']: row['status'] for row in page['recipients']} == {near_one: 'Delivered', far: 'Failed', never: 'Skipped'}
    head, *lines = sheet('bulk_campaigns.error_report', name=title)
    reasons = {row['destination']: row['reason'] for row in page['recipients'] if row['status'] != 'Delivered'}
    assert head == ('Row', 'Mobile number', 'Outcome', 'Reason') and {str(line[1]): line[3] for line in lines} == reasons and all('24' in reason for reason in reasons.values()), lines
    write(far, 'Hello')
    assert call('campaign_again.send', name=title, expected=1)['sent'] == 1
    assert len(sent_to(far)) == 1 and not sent_to(never) and len(sent_to(near_one)) == 1
    print('PASS a text campaign reaches who wrote in the last 24 hours, with their own words; the others have a reason, and again after they wrote')


def site_file(name, content):
    from relay_core import bulk_campaigns  # noqa: F401
    frappe.set_user(RUNNER)
    file = frappe.get_doc({'doctype': 'File', 'file_name': name, 'is_private': 1, 'content': content}).insert()
    frappe.set_user('Administrator')
    frappe.db.commit()
    return file.file_url


def media(channel):
    """A photo that everybody gets is uploaded once; a video comes from the link of each row."""
    people = numbers(2)
    for number in people:
        write(number, 'Hello')
    url, before = site_file(f'photo-{label()}.png', PNG), HUB.uploads
    title, _ = made(channel, None, message={'kind': 'photo', 'caption': 'New for {{Name}}'})
    mapping = {**TEXT, 'fixed': {'media_url': url}}
    call('campaign_drafts.set_rows', name=title, rows=[{'phone': number, 'Name': number[-3:]} for number in people], mapping=mapping)
    start(title)
    sent = [sent_to(number)[0] for number in people]
    assert HUB.uploads == before + 1 and {row['media_id'] for row in sent} == {str(9000 + HUB.uploads)}, sent
    assert [(row['operation'], row['media_type'], row['caption']) for row in sent] == [('messages.media', 'image', 'New for ' + number[-3:]) for number in people], sent
    delivered(only=people)
    write(people[0], 'Nice')
    page = read('bulk_campaigns.read', name=title)
    assert (page['status'], page['message']['kind'], page['counts']['delivered'], page['counts']['replied']) == ('Completed', 'photo', 2, 1), page['counts']
    title, _ = made(channel, None, message={'kind': 'video', 'caption': ''})
    links = [f'https://media.example.com/{number}.mp4' for number in people]
    bad = numbers(1)[0]
    call('campaign_drafts.set_rows', name=title, rows=[*({'phone': number, 'film': link} for number, link in zip(people, links)), {'phone': bad, 'film': 'not a link'}],
                mapping={'phone': 'phone', 'fields': {'media_url': 'film'}})
    page = read('bulk_campaigns.read', name=title)
    assert (page['counts']['total'], page['counts']['skipped']) == (2, 1) and 'link' in page['error_rows'][0]['reason'], page['error_rows']
    start(title)
    sent = [sent_to(number)[-1] for number in people]
    assert [(row['media_type'], row['media_url'], 'caption' in row) for row in sent] == [('video', link, False) for link in links], sent
    title, _ = made(channel, None, message={'kind': 'photo', 'caption': ''})
    wrong = site_file(f'note-{label()}.txt', b'no picture')
    call('campaign_drafts.set_rows', 'format WhatsApp accepts', name=title, rows=[{'phone': people[0]}], mapping={'phone': 'phone', 'fields': {}, 'fixed': {'media_url': wrong}})
    print('PASS a photo is uploaded once and sent with its words, a video goes by the link of each row, a wrong file is refused')


def two_numbers(channel):
    """With two WhatsApp numbers the campaign, its flow and the answer stay on the number that sent."""
    second = frappe.get_doc({'doctype': 'Relay Channel', 'channel': 'WhatsApp', 'account': ACCOUNT, 'enabled': 1, 'hub_channel': 'wa-' + label(), 'title': 'Second number'}).insert()
    first = 'wa-' + label()
    frappe.db.set_value('Relay Channel', channel, 'hub_channel', first)
    frappe.db.commit()
    try:
        name = template(label(), 'Yes', 'No')
        one, two = turned_on(channel, name, 'Yes', 'No'), turned_on(second.name, name, 'Yes', 'No')
        number, other = numbers(2)
        mine, page = made(channel, name, [number], usual=1)
        assert (page['channel'], page['flow']['flow']) == (channel, one)
        theirs, page = made(second.name, name, [number, other], usual=1)
        assert (page['channel'], page['flow']['flow']) == (second.name, two), 'Each number has its own answers'
        call('campaign_flows.configure', 'belongs to another number', name=theirs, flow=one)
        assert [row['name'] for row in read('campaign_flows.for_template', channel=second.name, template_name=name, language='en')['flows']] == [two]
        start(mine)
        start(theirs)
        assert [(row['channel'], row['name']) for row in sent_to(number)] == [(first, name), (second.hub_channel, name)], sent_to(number)
        delivered(only=[number, other])
        ids = [row['id'] for row in sent_to(number)]
        tap(number, 'Yes', quoted=ids[1], hub_channel=second.hub_channel)
        assert outcome(theirs, number) == ('Completed', 'Yes chosen') and outcome(mine, number) == ('Waiting', ''), (outcome(theirs, number), outcome(mine, number))
        thanks = [row for row in HUB.direct.values() if row['to'] == number]
        assert [row.get('channel') for row in thanks] == [second.hub_channel], thanks
        tap(number, 'No', quoted=ids[0], hub_channel=first)
        write(number, 'Wrong sum', hub_channel=first)
        assert outcome(mine, number) == ('Completed', 'Not confirmed') and outcome(theirs, number) == ('Completed', 'Yes chosen')
        assert {row['channel'] for row in HUB.direct.values() if row['to'] == number and row not in thanks} == {first}
        counts = [read('bulk_campaigns.read', name=title)['counts']['replied'] for title in (mine, theirs)]
        assert counts == [1, 1], counts
    finally:
        frappe.db.set_value('Relay Channel', channel, 'hub_channel', None)
        frappe.db.set_value('Relay Channel', second.name, 'enabled', 0)
        frappe.db.commit()
    print('PASS two numbers: message, flow and answer of a campaign stay on its own number')


def again_to_all(channel):
    """Send again to all: only those whose message failed, once more under a new key, and the flow goes on for them."""
    name = template(label(), 'Yes', 'No')
    turned_on(channel, name, 'Yes', 'No')
    got, answered, *lost = people = numbers(5)
    title, _ = made(channel, name, people, usual=1)
    start(title)
    delivered(only=[got, answered])
    delivered('failed', only=lost)
    tap(answered, 'Yes')
    page = read('bulk_campaigns.read', name=title)
    assert page['again'] == {'failed': 3, 'waiting': 0} and {row['outcome']: row['count'] for row in page['flow']['outcomes']} == {'Not delivered': 3, 'Waiting': 1, 'Yes chosen': 1}
    result = call('campaign_again.send', name=title, expected=3)
    assert result['sent'] == 3 and [len(sent_to(number)) for number in people] == [1, 1, 2, 2, 2], result['sent']
    call('campaign_again.send', 'no failed message', name=title, expected=3)
    fresh = [key for key, sent in HUB.sent.items() if sent['to'] in lost and '-retry' in key]
    delivered('failed', only=fresh[:1])
    delivered(only=fresh[1:])
    page = read('bulk_campaigns.read', name=title)
    assert page['again']['failed'] == 1 and {row['outcome']: row['count'] for row in page['flow']['outcomes']} == {'Waiting': 3, 'Not delivered': 1, 'Yes chosen': 1}, page['flow']['outcomes']
    tap(lost[1], 'No')
    write(lost[1], 'Never got the bill')
    assert outcome(title, lost[1]) == ('Completed', 'Not confirmed')
    call('campaign_again.send', name=title, expected=1)
    assert [len(sent_to(number)) for number in people] == [1, 1, 3, 2, 2]
    print('PASS send again to all reaches only the failed ones, each time under a new key, and their answers count')


def end_flow(channel):
    """Ending a flow: no more reminders or follow-ups, results stay, nobody needs attention because of it, and it cannot go on."""
    name = template(label(), 'Yes', 'No')
    flow = turned_on(channel, name, 'Yes', 'No', attention={'No answer': True})
    done, asked, silent = people = numbers(3)
    title, _ = made(channel, name, people, usual=1)
    start(title)
    delivered(only=people)
    tap(done, 'Yes')
    tap(asked, 'No')  # Waits for the reason.
    assert call('campaign_flows.control', name=title, action='pause')['flow']['state'] == 'Paused'
    pass_time(500)
    assert outcome(title, silent) == ('Waiting', ''), 'A paused flow waits'
    call('campaign_flows.control', name=title, action='resume')
    page = call('campaign_flows.control', name=title, action='close')
    settle()
    said = len([row for row in HUB.direct.values() if row['to'] in people])
    pass_time(1000)
    page = read('bulk_campaigns.read', name=title)
    found = {row['outcome']: row['count'] for row in page['flow']['outcomes']}
    assert page['flow']['state'] == 'Closed' and found['Yes chosen'] == 1 and 'Waiting' not in found and sum(found.values()) == 3, page['flow']
    assert not [row for group in read('campaign_attention.people', name=title)['groups'] for row in group['items'] if row['outcome'] == 'Stopped']
    write(asked, 'The sum is wrong')
    assert len([row for row in HUB.direct.values() if row['to'] in people]) == said, 'Nothing more goes out'
    call('campaign_flows.control', 'is Closed', name=title, action='resume')
    call('campaign_again.send', 'was ended', name=title, expected=1)
    assert read('flows.service.read', name=flow)['state'] == 'On', 'Only this campaign ended'
    print('PASS an ended flow sends nothing more, keeps its results and stays ended; the flow itself stays on')


def pause(channel):
    """Paused while it is sending: what went out stays out, the rest waits, and going on sends each person one message."""
    from relay_core import bulk_campaigns
    name = template(label(), 'Yes', 'No')
    turned_on(channel, name, 'Yes', 'No')
    size, people = bulk_campaigns.BATCH, numbers(7)
    bulk_campaigns.BATCH = 3
    try:
        title, _ = made(channel, name, people, usual=1)
        HUB.during = lambda: requests.post(BASE[0] + 'bulk_campaigns.control', headers=KEYS[RUNNER], json={'name': title, 'action': 'pause'}, timeout=60).raise_for_status()
        start(title)
        page = read('bulk_campaigns.read', name=title)
        assert page['status'] == 'Paused' and sum(map(len, map(sent_to, people))) == 3 and listed(name)['items'][0]['now']['state'] == 'paused', (page['status'], page['counts'])
        delivered(only=people[:3])
        tap(people[0], 'Yes')
        pass_time(5)
        assert outcome(title, people[0]) == ('Completed', 'Yes chosen') and sum(map(len, map(sent_to, people))) == 3, 'Answers count while the sending rests'
        page = read('bulk_campaigns.read', name=title)
        assert {row['outcome']: row['count'] for row in page['flow']['outcomes']} == {'Waiting': 6, 'Yes chosen': 1}, page['flow']['outcomes']
        call('bulk_campaigns.control', name=title, action='resume')
        assert [len(sent_to(number)) for number in people] == [1] * 7
        delivered(only=people[1:])
        assert read('bulk_campaigns.read', name=title)['status'] == 'Completed' and outcome(title, people[0])[1] == 'Yes chosen'
        call('bulk_campaigns.control', 'Campaign is Completed', name=title, action='pause')
    finally:
        bulk_campaigns.BATCH, HUB.during = size, None
    print('PASS a campaign paused while sending stops after the batch, takes answers, and goes on without a second message to anybody')


def files(channel):
    """The Excel file holds what the page shows, with each filter; who was left out is in the error file only and in no result."""
    name = template(label(), 'Yes', 'No')
    turned_on(channel, name, 'Yes', 'No')
    yes, no, lost, silent = people = numbers(4)
    title, _ = made(channel, name, usual=1)
    given = [*rows(people), {'phone': '12345', 'body:1': '=1+1', 'body:2': 'x'}, rows([yes])[0]]
    call('campaign_drafts.set_rows', name=title, rows=given, mapping=MAPPING)
    page = read('bulk_campaigns.read', name=title)
    assert (page['counts']['total'], page['counts']['skipped']) == (4, 2), page['counts']
    start(title)
    delivered(only=[yes, no, silent])
    delivered('failed', only=[lost])
    tap(yes, 'Yes')
    tap(no, 'No')
    write(no, '=SUM(A1:A9) is wrong')
    page = read('bulk_campaigns.read', name=title)
    found = {row['outcome']: row['count'] for row in page['flow']['outcomes']}
    assert found == {'Yes chosen': 1, 'Not confirmed': 1, 'Not delivered': 1, 'Waiting': 1} and sum(found.values()) == page['counts']['total'] == 4, found
    shown = read('campaign_flow_report.report', name=title)['items']
    keyless = write_old(no)
    frappe.db.set_value('Relay Message', keyless, 'source_key', None)  # Found by an empty list of keys, which broke an empty page.
    assert [row['destination'] for row in shown] == people and not read('campaign_flow_report.report', name=title, outcome='Not sent')['items']
    everything = sheet('campaign_flow_report.download', name=title)
    head = everything[0]
    for line, item in zip(everything[1:], shown, strict=True):
        line = dict(zip(head, line))
        assert (int(line['Row']), str(line['Mobile number']), line['Name'], line['Outcome'], line['Message']) == (
            item['sheet_row'], item['destination'], item['person'] or '', item['outcome'], item['delivery']), (line, item)
        assert str(line['Answer to the template']) == (item['answers'].get('answer') or {}).get('text', ''), line
    formula = next(dict(zip(head, line)) for line in everything[1:] if str(line[1]) == no)['Please tell us why.']
    assert 'SUM(A1:A9) is wrong' in formula, formula
    for filters in ({'outcome': 'Not delivered'}, {'outcome': 'Waiting'}, {'variable': 'answer', 'answer': 'No'}, {'query': yes[-5:]}):
        assert [str(line[1]) for line in sheet('campaign_flow_report.download', name=title, **filters)[1:]] == [
            row['destination'] for row in read('campaign_flow_report.report', name=title, **filters)['items']] != [], filters
    head, *lines = sheet('bulk_campaigns.error_report', name=title)
    left = {(str(row['sheet_row']), row['reason']) for row in page['error_rows']}
    assert {(str(line[0]), line[3]) for line in lines} == left and len([line for line in lines if line[2] == 'Skipped']) == 2, (lines, left)
    assert [str(line[1]) for line in lines if line[2] == 'Failed'] == [lost], lines
    for path in ('campaign_flow_report.download', 'bulk_campaigns.error_report'):
        call(path, actor=OUTSIDER, status=403, get=True, name=title)
    print('PASS the Excel files open and hold what the page shows; who was left out is in the error file and in no result')


def unreadable_ticket(channel):
    """A manager whose rights leave out a ticket sees the person, but not the ticket: no number, subject or state."""
    name = template(label(), 'Yes', 'No')
    turned_on(channel, name, 'Yes', 'No', attention={'Not confirmed': True})
    number, other = people = numbers(2)
    title, _ = made(channel, name, people, usual=1)
    start(title)
    delivered(only=people)
    for one in people:
        tap(one, 'No')
        write(one, 'Secret reason')
    row = {item['destination']: item['sheet_row'] for item in read('campaign_flow_report.report', name=title)['items']}
    hidden = call('campaign_attention.make_ticket', name=title, row=row[number], subject='Hidden matter')['ticket']
    seen = call('campaign_attention.make_ticket', name=title, row=row[other])['ticket']
    user(OTHER, MANAGER)
    ticket = lambda actor, one: next(item for part in call('campaign_attention.people', get=True, actor=actor, name=title)['groups']  # noqa: E731
                                     for item in part['items'] if item['destination'] == one)['ticket']
    assert ticket(OTHER, number) == hidden, 'Without a limit a manager sees it'
    frappe.permissions.add_user_permission('Relay Ticket', seen['name'], OTHER, ignore_permissions=True)
    frappe.db.commit()
    try:
        assert ticket(OTHER, number) is None and ticket(OTHER, other) == seen and ticket(RUNNER, number) == hidden
        answer = requests.get(BASE[0] + 'campaign_flow_report.report', params={'name': title}, headers=KEYS[OTHER], timeout=60).text
        assert hidden['name'] not in answer and 'Hidden matter' not in answer and seen['name'] in answer
        answer = requests.post(BASE[0] + 'campaign_attention.make_ticket', json={'name': title, 'row': row[number]}, headers=KEYS[OTHER], timeout=60)
        assert hidden['name'] not in answer.text and 'Hidden matter' not in answer.text, answer.text[:600]
        assert frappe.db.count('Relay Ticket Message', {'parenttype': 'Relay Ticket', 'message': ['in', frappe.get_all(
            'Relay Ticket Message', filters={'parent': hidden['name']}, pluck='message')]}) == frappe.db.count('Relay Ticket Message', {'parent': hidden['name']}), 'No second ticket'
    finally:
        frappe.db.delete('User Permission', {'user': OTHER})
        frappe.db.commit()
        frappe.clear_cache(user=OTHER)
    print('PASS a ticket that a user may not read shows nowhere for them, and asking for one does not tell it')


CHECKS = (clock, later, text, media, two_numbers, again_to_all, end_flow, pause, files, unreadable_ticket)

if __name__ == '__main__':
    with patches():
        try:
            number = fixtures()
            user(RUNNER)
            user(OUTSIDER)
            frappe.db.commit()
            serve()
            for check in CHECKS:
                if len(sys.argv) < 2 or check.__name__ in sys.argv[1:]:
                    check(number)
            print('ALL PASS')
        finally:
            frappe.db.rollback()
            frappe.destroy()
