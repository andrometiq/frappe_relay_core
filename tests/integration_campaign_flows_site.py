"""The owner's balance confirmation as a message flow campaign, on a real database with a simulated Hub.

RELAY_FLOW_TEST_SITE=<throwaway site> PYTHONPATH=<worktree>:<worktree>/tests python -B tests/integration_campaign_flows_site.py"""
import sys
import threading
from unittest.mock import patch

from redis.exceptions import LockError

from campaign_flow_site import HUB, JOBS, SITE, advance, bulk, campaign, campaign_flows, choose, delivered, due, fixtures, flow, flows, \
    frappe, minute, numbers, outcome, patches, pass_time, plain, run_of, settle, tap, webhook, write

from relay_core import campaign_flow_report as reports
from relay_core.flows import campaign_runs

WRONG = 'Please select one of the given options.'


def whole_example(channel):
    yes, no, silent, half, wrong, stop, lost = people = numbers(7)
    title = campaign(channel, flow(channel, plain()), people)
    delivered(only=people[:-1])
    delivered('failed', only=[lost])
    tap(yes, 'Yes')
    assert outcome(title, yes) == ('Completed', 'Confirmed') and HUB.texts(yes) == ['Thank you for confirming your balance.'], HUB.texts(yes)
    tap(no, 'No')
    assert outcome(title, no) == ('Waiting', '')
    choose(no, 'Bill not received')
    assert outcome(title, no) == ('Completed', 'Not confirmed') and HUB.texts(no)[-1].startswith('Thank you.')
    tap(half, 'No')
    write(wrong, 'What is this?')
    assert HUB.texts(wrong) == [WRONG] and outcome(title, wrong) == ('Waiting', '')
    write(stop, 'STOP')
    assert outcome(title, stop) == ('Completed', 'Opted out') and not HUB.texts(stop)
    pass_time(29)
    assert len(HUB.templates(silent)) == 1
    pass_time(2)
    assert HUB.templates(silent)[1:] == ['text_reminder'] and HUB.texts(half)[-1].startswith('Please choose a reason')
    assert HUB.templates(wrong)[1:] == ['text_reminder'] and not HUB.templates(stop)[1:] and not HUB.templates(lost)[1:]
    pass_time(58)
    assert len(HUB.templates(silent)) == 2
    tap(wrong, 'Yes')  # On the reminder's own button.
    assert outcome(title, wrong) == ('Completed', 'Confirmed')
    pass_time(3)
    assert len(HUB.templates(silent)) == 3 and outcome(title, silent) == ('Waiting', '')
    pass_time(61)
    assert outcome(title, silent) == ('Completed', 'Accepted by silence') and outcome(title, half) == ('Completed', 'Not confirmed')
    before = len(HUB.direct)
    tap(silent, 'No')  # Too late: recorded, no answer, no new step.
    assert len(HUB.direct) == before and run_of(title, silent).late_answer == 'No' and outcome(title, silent)[1] == 'Accepted by silence'
    found = reports.report(title)
    assert {row['destination']: row['outcome'] for row in found['items']} == {
        yes: 'Confirmed', no: 'Not confirmed', silent: 'Accepted by silence', half: 'Not confirmed', wrong: 'Confirmed',
        stop: 'Opted out', lost: 'Not delivered'}
    row = next(row for row in found['items'] if row['destination'] == no)
    assert row['answers']['reason']['text'] == 'Bill not received' and row['answers']['reason']['at']
    flow_state = frappe.db.get_value('Relay Campaign', title, 'flow_state')
    assert flow_state == 'Finished', flow_state
    summary = campaign_flows.control(title, 'close')['flow']
    assert {row.outcome: row.count for row in summary['outcomes']} == {'Confirmed': 2, 'Not confirmed': 2, 'Accepted by silence': 1,
                                                                       'Opted out': 1, 'Not delivered': 1}
    assert [row['destination'] for row in reports.report(title, variable='reason', answer='Bill not received')['items']] == [no]
    assert len(reports.report(title, outcome='Confirmed')['items']) == 2
    reports.download(title)
    assert frappe.response.filecontent[:2] == b'PK'
    print('PASS the whole example: yes, no with reason, silence, wrong answer, STOP, not delivered, late answer, report, Excel')



def pdf(number):
    from io import BytesIO
    from pypdf import PdfWriter
    writer, out = PdfWriter(), BytesIO()
    writer.add_blank_page(100, 100)
    writer.add_metadata({'/Title': number})
    writer.write(out)
    return out.getvalue()


def own_document(channel):
    """Each person has an own PDF, which goes out again with the reminder; a static file is uploaded once."""
    mine, other = people = numbers(2)
    files = []
    for number in people:
        file = frappe.get_doc({'doctype': 'File', 'file_name': number + '.pdf', 'is_private': 1, 'content': pdf(number)}).insert()
        files.append({'file_url': file.file_url, 'filename': number + '.pdf'})
    frappe.db.commit()
    nodes = plain('balance_reminder')
    nodes[1:2] = [{'id': 'confirmed', 'kind': 'reply', 'template': {'name': 'balance_reminder', 'language': 'en', 'values': {'body:1': 'you, {{row.body_1}}'}},
                   'next': 'finished'}]
    nodes.append({'id': 'finished', 'kind': 'end', 'outcome': 'Confirmed'})
    title = 'Campaign PDF ' + mine
    bulk.create_with_rows(title, [{'phone': number, 'name': 'P' + number[-3:], 'amount': '5'} for number in people],
        template_name='balance_statement', language='en', channel=channel, flow=flow(channel, nodes),
        mapping={'phone': 'phone', 'fields': {'body:1': 'name', 'body:2': 'amount'}, 'header_attachment': {'mode': 'dynamic', 'files': files}},
        buttons={'Yes': 'confirmed', 'No': 'reason'})
    settle()
    bulk.control(title, 'start')
    settle()
    delivered()
    uploads = HUB.uploads
    tap(mine, 'Yes')
    pass_time(31)
    assert HUB.templates(mine) == ['balance_statement', 'balance_reminder'] == HUB.templates(other), (HUB.templates(mine), HUB.templates(other))
    assert HUB.uploads == uploads, 'The uploaded document is used again'
    for number in people:
        first, second = [row['components'][0]['parameters'][0]['document'] for row in HUB.sent.values() if row['to'] == number]
        assert first == second and first['filename'] == number + '.pdf', (first, second)
    texts = [row['components'][1]['parameters'][0]['text'] for row in HUB.sent.values() if row['to'] == mine]
    assert texts == ['P' + mine[-3:], 'you, P' + mine[-3:]], texts
    assert outcome(title, mine) == ('Completed', 'Confirmed')
    print('PASS own PDF per person in the message, the reminder and a template step')


def repeated_and_crossing(channel):
    """Duplicate webhooks, double taps, a tap before the delivery report, two campaigns to one number."""
    one, two, early = people = numbers(3)
    first = campaign(channel, flow(channel, plain()), people)
    tap(early, 'Yes')  # Hub has not reported any message ID yet.
    assert outcome(first, early) == ('Completed', 'Confirmed')
    delivered()
    assert outcome(first, early) == ('Completed', 'Confirmed')
    identifier = tap(one, 'No')
    questions = len(HUB.texts(one))
    tap(one, 'No', identifier=identifier)  # The same webhook again.
    tap(one, 'No')  # The same button again.
    assert len(HUB.texts(one)) == questions and outcome(first, one) == ('Waiting', '')
    tap(one, 'Yes')  # The other button of the answered question is a wrong answer now.
    assert outcome(first, one) == ('Waiting', '') and len(HUB.texts(one)) == questions + 1
    statement = [row['id'] for row in HUB.sent.values() if row['to'] == two][-1]
    second = campaign(channel, flow(channel, plain()), [two])
    delivered()
    write(two, 'yes')  # Written: the newest campaign asked last.
    assert outcome(second, two) == ('Completed', 'Confirmed') and outcome(first, two) == ('Waiting', '')
    tap(two, 'No', quoted=statement)  # A tap belongs to the tapped message.
    assert outcome(first, two) == ('Waiting', '') and run_of(first, two).step == 2
    choose(two, 'Amount is wrong')
    assert outcome(first, two) == ('Completed', 'Not confirmed')
    print('PASS repeated webhooks and taps, a tap before the delivery report, two campaigns to one number')


def choice_to_opt_out(channel):
    number, free = numbers(2)
    title = campaign(channel, flow(channel, plain()), [number, free])
    delivered()
    tap(number, 'Stop messages')
    assert outcome(title, number) == ('Completed', 'Opted out') and not HUB.texts(number)
    again = campaign(channel, flow(channel, plain()), [number, free])
    delivered()
    assert run_of(again, number) is None and run_of(again, free), 'An opted-out number gets no later campaign'
    write(free, 'unsubscribe')
    assert outcome(title, free) == outcome(again, free) == ('Completed', 'Opted out'), 'STOP ends every open run of the number'
    print('PASS opt-out by a mapped button and by word, in every open campaign')


def limits(channel):
    """Wrong answers end or move on; a time limit can lead to a step; an unmapped person never gets a closed-window text."""
    nodes = plain()
    nodes[0]['wrong'] = {'limit': 2, 'outcome': 'Unclear'}
    nodes[0]['timeout'] = {'after': 1, 'unit': 'hours', 'next': 'last'}
    nodes[0]['reminders'] = []
    nodes.append({'id': 'last', 'kind': 'reply', 'template': {'name': 'text_reminder', 'language': 'en', 'values': {}}, 'next': 'silent'})
    nodes.append({'id': 'silent', 'kind': 'end', 'outcome': 'Accepted by silence'})
    nodes[2]['wrong'] = {'limit': 1, 'next': 'thanks'}
    wrong, quiet, moved = people = numbers(3)
    title = campaign(channel, flow(channel, nodes), people)
    delivered()
    write(wrong, 'hello')
    write(wrong, 'hello again')
    assert outcome(title, wrong) == ('Completed', 'Unclear') and len(HUB.texts(wrong)) == 1, (outcome(title, wrong), HUB.texts(wrong))
    tap(moved, 'No')
    write(moved, 'I do not know')
    assert outcome(title, moved) == ('Completed', 'Not confirmed')
    pass_time(61)
    settle()
    assert HUB.templates(quiet) == ['plain_question', 'text_reminder'] and outcome(title, quiet) == ('Completed', 'Accepted by silence')
    print('PASS limit of wrong answers with an outcome and with a step; a time limit that leads to a template step')


def pause_and_close(channel):
    waits, answers, closed = people = numbers(3)
    title = campaign(channel, flow(channel, plain()), people)
    delivered()
    advance(20)
    campaign_flows.control(title, 'pause')
    frappe.db.commit()
    advance(600)
    frappe.db.set_value('Relay Campaign', title, 'flow_paused_at', frappe.utils.add_to_date(None, minutes=-600), update_modified=False)
    minute()
    assert HUB.templates(waits) == ['plain_question']
    tap(answers, 'Yes')  # An answer is taken also while the reminders are paused.
    assert outcome(title, answers) == ('Completed', 'Confirmed')
    campaign_flows.control(title, 'resume')
    minute()
    assert HUB.templates(waits) == ['plain_question']
    pass_time(8)
    assert HUB.templates(waits) == ['plain_question'], 'The wait goes on with the time it had left'
    pass_time(3)
    assert HUB.templates(waits) == ['plain_question', 'text_reminder']
    campaign_flows.control(title, 'close')
    settle()
    assert outcome(title, closed) == ('Cancelled', 'Stopped') and outcome(title, answers)[1] == 'Confirmed'
    pass_time(600)
    tap(closed, 'Yes')
    assert outcome(title, closed) == ('Cancelled', 'Stopped') and not HUB.texts(closed) and run_of(title, closed).late_answer == 'Yes'
    print('PASS pause, answer while paused, resume with the time left, close, late answer after the close')


def failures(channel):
    """Hub loses its answer, and the worker dies after the send: the same key never sends twice and the reminder counts once."""
    people = numbers(3)
    title = campaign(channel, flow(channel, plain()), people)
    delivered()
    HUB.fail = 1
    pass_time(31)
    assert all(run_of(title, number).reminders == 0 for number in people), 'Nothing is known after a lost answer'
    pass_time(2)
    assert all(run_of(title, number).reminders == 1 and len(HUB.templates(number)) == 2 for number in people)
    with patch.object(due, 'reminded', side_effect=KeyboardInterrupt):
        try:
            pass_time(61)
        except KeyboardInterrupt:
            frappe.db.rollback()
            JOBS.clear()
    assert all(run_of(title, number).reminders == 1 and len(HUB.templates(number)) == 3 for number in people)
    minute()
    assert all(run_of(title, number).reminders == 2 and len(HUB.templates(number)) == 3 for number in people)
    kept = frappe.db.sql("SELECT COUNT(*) FROM `tabRelay Message` WHERE source_key LIKE %s", '%-w0-1-%')[0][0]
    assert frappe.db.sql("SELECT COUNT(DISTINCT source_key) FROM `tabRelay Message` WHERE source_key LIKE %s", '%-w0-1-%')[0][0] == kept
    print('PASS a lost Hub answer and a worker that died after the send: no second message')


def threads(*jobs):
    """Each job on its own connection, started together."""
    gate, problems = threading.Barrier(len(jobs)), []

    def work(job):
        frappe.init(SITE)
        frappe.connect()
        frappe.conf.update(CONF)
        try:
            gate.wait()
            job()
            frappe.db.commit()
        except Exception as error:
            problems.append(repr(error)[:300])
        finally:
            frappe.destroy()
    started = [threading.Thread(target=work, args=(job,)) for job in jobs]
    for thread in started:
        thread.start()
    for thread in started:
        thread.join()
    return problems


CONF = {}


def races(channel):
    """Answers arrive exactly when reminders and limits are due, with two workers at work."""
    CONF.update({key: frappe.conf.get(key) for key in ('relay_hub_account', 'relay_hub_url', 'relay_hub_token', 'relay_callback_secret')})
    people = numbers(24)
    title = campaign(channel, flow(channel, plain()), people)
    delivered()
    for stage, minutes in enumerate((31, 61, 61)):
        advance(minutes)
        answering = people[stage * 8:stage * 8 + 8]
        for number in answering:
            tap(number, 'Yes', settled=False)
        from relay_core.automation import queue
        queue.drain()
        frappe.db.commit()
        events = [kwargs['name'] for method, kwargs in JOBS if method.endswith('flows.service.process')]
        JOBS.clear()

        def answers(names):
            for name in names:
                try:
                    flows.process(name)
                except LockError:  # Another worker holds the chat: the recovery tries again.
                    frappe.db.rollback()
        problems = threads(lambda: answers(events[::2]), lambda: answers(events[1::2]), due.work, due.work)
        assert not problems, problems
        minute()
        for number in answering:
            assert outcome(title, number) == ('Completed', 'Confirmed'), (stage, outcome(title, number))
            assert len(HUB.texts(number)) == 1 and len(HUB.templates(number)) == 1 + stage, (stage, HUB.texts(number), HUB.templates(number))
    assert {outcome(title, number) for number in people} == {('Completed', 'Confirmed')}
    print('PASS 24 answers at the moment their reminder or limit is due, two workers: the answer wins, one thank you each')


def changed_flow(channel):
    """A campaign keeps its version; a new version is for new campaigns."""
    number, = numbers(1)
    name = flow(channel, plain())
    title = campaign(channel, name, [number])
    delivered()
    nodes = plain()
    nodes[1]['text'] = 'A new thank you.'
    flows.save({'nodes': nodes}, name)
    flows.publish(name)
    tap(number, 'Yes')
    assert HUB.texts(number) == ['Thank you for confirming your balance.']
    assert bulk.read(title)['flow']['newer_version']
    print('PASS a running campaign keeps the flow version it started with')


if __name__ == '__main__':
    with patches():
        try:
            number = fixtures()
            for check in (whole_example, own_document, repeated_and_crossing, choice_to_opt_out, limits, pause_and_close, failures,
                          changed_flow, races):
                if len(sys.argv) < 2 or check.__name__ in sys.argv[1:]:
                    check(number)
            print('ALL PASS')
        finally:
            frappe.db.rollback()
            frappe.destroy()
