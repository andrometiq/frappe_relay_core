"""The owner's balance confirmation as a message flow campaign, on a real database with a simulated Hub.

RELAY_FLOW_TEST_SITE=<throwaway site> PYTHONPATH=<worktree>:<worktree>/tests python -B tests/integration_campaign_flows_site.py"""
import json
import sys
import threading
import time
from unittest.mock import patch

from redis.exceptions import LockError

from campaign_flow_site import ACCOUNT, DB_ZONE, HUB, JOBS, SITE, SITE_ZONE, advance, bulk, campaign, campaign_flows, choose, delivered, due, examples, fixtures, flow, flows, \
    frappe, minute, numbers, outcome, patches, pass_time, plain, run_of, settle, tap, webhook, write

from relay_core import campaign_flow_report as reports
from relay_core.flows import campaign_runs

WRONG = 'Please select one of the given options.'
SEVERAL, QUOTED = 'triage_several_businesses', 'triage_unresolved_reference'  # The second: a quote that Relay cannot place.


def whole_example(channel):
    yes, no, silent, half, wrong, stop, lost = people = numbers(7)
    title = campaign(channel, flow(channel, plain(), examples.read('balance_confirmation')['settings']), people)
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
    tap(yes, 'Yes')  # The same answer again is no late answer, and another one is.
    assert not run_of(title, yes).late_at
    tap(yes, 'No')
    late = reports.report(title, late=1)['items']
    assert {row['destination']: row['late_answer'] for row in late} == {yes: 'No', silent: 'No'} and all(row['contact'] for row in late), late
    tap(yes, 'Yes')  # Back to the answer that counts.
    assert [row['destination'] for row in reports.report(title, late=1)['items']] == [silent]
    found = reports.report(title)
    assert {row['destination']: row['outcome'] for row in found['items']} == {
        yes: 'Confirmed', no: 'Not confirmed', silent: 'Accepted by silence', half: 'Not confirmed', wrong: 'Confirmed',
        stop: 'Opted out', lost: 'Not delivered'}
    row = next(row for row in found['items'] if row['destination'] == no)
    assert row['answers']['reason']['text'] == 'Bill not received' and row['answers']['reason']['at']
    flow_state = frappe.db.get_value('Relay Campaign', title, 'flow_state')
    assert flow_state == 'Finished', flow_state
    summary = campaign_flows.control(title, 'close')['flow']
    assert (summary['late'], summary['late_answers']) == (1, [{'answer': 'No', 'count': 1}]), summary
    assert summary['colors'] == {'Confirmed': 'green', 'Not confirmed': 'orange'}, summary['colors']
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
    rows = {row['destination']: row for row in reports.report(title)['items']}
    assert {number: row['document'] for number, row in rows.items()} == {number: number + '.pdf' for number in people}
    for number in people:
        sent = reports.document(title, rows[number]['sheet_row'])
        assert sent.data == pdf(number) and sent.headers['Content-Type'] == 'application/pdf', number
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
    tap(one, 'Yes')  # The other button of the same question is the new answer.
    assert outcome(first, one) == ('Completed', 'Confirmed') and len(HUB.texts(one)) == questions + 1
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
    nodes[0]['choices'].append({'label': 'Stop messages', 'next': 'STOP'})
    flows.save({'nodes': nodes}, name)
    flows.publish(name)
    tap(number, 'Yes')
    assert HUB.texts(number) == ['Thank you for confirming your balance.']
    assert bulk.read(title)['flow']['newer_version']
    print('PASS a running campaign keeps the flow version it started with')


def by_mcp(channel):
    """An AI client does the whole job with the MCP tools; sending needs the user's yes and the count."""
    import relay_core.mcp_tools  # noqa: F401
    from relay_core.mcp_tools import registry

    def call(tool, refused=None, **arguments):
        result = registry.call(tool, arguments)
        text = result['content'][0]['text']
        if result['isError']:
            frappe.db.rollback()  # As the endpoint does.
        else:
            frappe.db.commit()
        assert result['isError'] == bool(refused) and (not refused or refused in text), (tool, text)
        return result['structuredContent']
    yes, no = people = numbers(2)
    assert 'reminders' in call('flows_guide', example='balance_confirmation')['guide']
    key, nodes = frappe.generate_hash(length=12), plain()
    values = {'title': 'By MCP ' + key, 'channel': channel, 'execution_user': 'flow-runner@example.invalid', 'nodes': nodes}
    late = [{'after': 30, 'unit': 'minutes', 'text': 'Please answer'}]
    assert 'has not written yet' in call('flows_validate', values={**values, 'nodes': [{**nodes[0], 'reminders': late}, *nodes[1:]]})['problems'][0]
    assert call('flows_validate', values=values)['problems'] == []
    assert call('flows_try', nodes=nodes, moves=[{'silence': True}] * 3)['outcome'] == 'Accepted by silence'
    name = call('flows_save', values=values, request_key=key)['name']
    assert call('flows_save', values=values, request_key=key)['name'] == name and frappe.db.count('Relay Flow', {'title': values['title']}) == 1
    call('flows_save', name=name, values={'settings': {'late_text': 'This is closed.'}})
    assert call('flows_try', name=name, moves=[{'answer': 'Yes'}, {'answer': 'hm'}])['lines'][-1]['text'] == 'This is closed.'
    call('flows_publish', 'confirm', name=name, action='publish')
    for action in ('publish', 'enable'):
        call('flows_publish', name=name, action=action, confirm=True)
    title, rows = 'By MCP ' + key, [{'phone': number, 'Shop': 'Shop ' + number[-3:], 'Balance': '1,000'} for number in people]
    rows.append({'phone': '12', 'Shop': 'No number', 'Balance': '0'})
    draft = {'title': title, 'channel': channel, 'rows': rows, 'template_name': 'plain_question', 'language': 'en', 'flow': name}
    call('campaigns_create', 'Yes, No, Stop messages', **draft)
    assert not frappe.db.exists('Relay Campaign', title)
    buttons = {'Yes': 'confirmed', 'No': 'reason', 'Stop messages': 'STOP'}
    assert call('campaigns_create', **draft, buttons=buttons)['status'] == 'Draft'
    checked = call('campaigns_validate', name=title)  # Before any background job ran.
    assert (checked['state'], checked['recipients'], checked['skipped']) == ('ready', 2, 1), checked
    frappe.db.set_value('Relay Campaign', title, 'status', 'Importing')
    frappe.db.commit()
    assert call('campaigns_validate', name=title)['state'] == 'checking'
    call('campaigns_control', 'still checking', name=title, action='start', confirm=True, expected_recipients=2)
    frappe.db.set_value('Relay Campaign', title, 'status', 'Draft')
    frappe.db.commit()
    call('campaigns_set_flow', name=title, flow=name, buttons={**buttons, 'Stop messages': 'thanks'})
    settle()
    call('campaigns_control', 'confirm: true', name=title, action='start', expected_recipients=2)
    call('campaigns_control', 'now has 2 recipients', name=title, action='start', confirm=True, expected_recipients=3)
    assert not any(HUB.templates(number) for number in people)
    call('campaigns_control', name=title, action='start', confirm=True, expected_recipients=call('campaigns_validate', name=title)['recipients'])
    settle()
    delivered(only=people)
    tap(yes, 'Yes')
    tap(no, 'No')
    choose(no, 'Amount is wrong')
    found = call('campaigns_answers', name=title, variable='reason', answer='Amount is wrong')['items']
    assert [(row['destination'], row['outcome']) for row in found] == [(no, 'Not confirmed')]
    assert {row['outcome']: row['count'] for row in call('campaigns_read', name=title)['flow']['outcomes']} == {
        'Confirmed': 1, 'Not confirmed': 1}, 'Who was left out has no result'
    call('campaigns_flow_control', 'confirm', name=title, action='close')
    call('campaigns_flow_control', name=title, action='close', confirm=True)
    call('campaigns_answers', 'no message flow', name=campaign_without_flow(channel))
    print('PASS the whole job by MCP: guide, check, try, save once, publish, campaign, start with a yes, answers, close')


def own_account(channel):
    """A new flow without a run-as user runs as the signed-in user; the texts and times of the templates are shown."""
    from relay_core.mcp_tools.flows import flows_save, flows_try, flows_validate
    values = {'title': 'Own ' + frappe.generate_hash(length=8), 'channel': channel, 'nodes': plain()}
    try:
        flows_validate(values)
        raise AssertionError('Administrator cannot run a flow')
    except Exception as error:
        assert 'execution_user' in str(error), error
    frappe.set_user('flow-runner@example.invalid')
    try:
        assert flows.defaults()['execution_user'] == 'flow-runner@example.invalid' and flows.defaults()['campaign_channel'] == channel
        checked = flows_validate(values)
        assert checked['execution_user'] == 'flow-runner@example.invalid' and checked['times'][0]['end']['after'], checked
        assert flows_save(values)['execution_user'] == 'flow-runner@example.invalid'
        played = flows_try(nodes=values['nodes'], template={'name': 'plain_question', 'language': 'en'}, moves=[{'silence': True}],
                           row={'body_1': 'Asha'})
        texts = [line['text'] for line in played['lines'] if line.get('template')]
        assert texts == ['Dear Asha, your balance is [body_2].', 'Please answer, Asha.'], texts
    finally:
        frappe.set_user('Administrator')
    long = plain()
    long[0]['timeout'] = {'after': 5, 'unit': 'days', 'outcome': 'Accepted by silence'}
    title = campaign(channel, flow(channel, long), numbers(1), start=False)['name']
    assert frappe.db.get_value('Relay Campaign', title, 'reply_window_hours') > 120
    print('PASS a flow runs as its maker, the trial shows the template texts, and the reply window covers the whole flow')


def chat_of(number):
    """What staff read in the chat, oldest first; [] without a chat."""
    contact = frappe.db.get_value('Relay Contact Endpoint', {'endpoint': number}, 'relay_contact')
    return frappe.db.sql('''SELECT name, direction, content, status, source_key, provider_id, automatic FROM `tabRelay Message` WHERE relay_contact=%s
        ORDER BY COALESCE(sent_at, creation), name''', contact, as_dict=True) if contact else []


def chat_history(channel):
    """A number without a chat: the message and its PDF join the chat at the first answer or reminder, once, and nothing is sent again."""
    from relay_core import attachments
    answers, silent, stops, never = people = numbers(4)
    files = []
    for number in people:
        file = frappe.get_doc({'doctype': 'File', 'file_name': number + '.pdf', 'is_private': 1, 'content': pdf(number)}).insert()
        files.append({'file_url': file.file_url, 'filename': number + '.pdf'})
    frappe.db.commit()
    title = 'Campaign chat ' + answers
    bulk.create_with_rows(title, [{'phone': number, 'name': 'P' + number[-3:], 'amount': '5'} for number in people],
        template_name='balance_statement', language='en', channel=channel, flow=flow(channel, plain('balance_reminder')),
        mapping={'phone': 'phone', 'fields': {'body:1': 'name', 'body:2': 'amount'}, 'header_attachment': {'mode': 'dynamic', 'files': files}},
        buttons={'Yes': 'confirmed', 'No': 'reason'})
    settle()
    bulk.control(title, 'start')
    settle()
    delivered()
    assert not any(chat_of(number) for number in people), 'Sending opens no chat'
    messages = len(HUB.sent)
    tap(answers, 'No')
    tap(answers, 'No')
    first, no = chat_of(answers)[:2]
    asked = 'Dear P%s, your balance is 5.'
    assert (first.direction, first.content, first.status) == ('Outgoing', asked % answers[-3:], 'Delivered') and first.provider_id, first
    assert no.direction == 'Incoming' and [row.content for row in chat_of(answers)].count(first.content) == 1, chat_of(answers)
    assert {row.direction: row.automatic for row in chat_of(answers)} == {'Outgoing': 1, 'Incoming': 0}, 'The campaign message and the flow\'s texts are marked'
    write(stops, 'STOP')
    assert [row.content for row in chat_of(stops)][:2] == [asked % stops[-3:], 'STOP'], chat_of(stops)
    assert not chat_of(silent) and not chat_of(never) and len(HUB.sent) == messages, 'Nothing is sent again'
    pass_time(31)
    rows = chat_of(silent)
    assert [row.content for row in rows] == [asked % silent[-3:], 'Reminder for P%s.' % silent[-3:]], rows
    assert all(row.automatic for row in rows), rows
    for row in rows + [first]:
        number = answers if row is first else silent
        assert attachments.read(row.name).data == pdf(number), 'The PDF opens from the chat'
    row = frappe.db.get_value('Relay Campaign Recipient', {'campaign': title, 'destination': answers}, 'name')
    frappe.db.set_value('Relay Campaign Recipient', row, 'request_key', row + '-retry1')  # Sent again after this message.
    assert attachments.read(first.name).data == pdf(answers), 'The first message of a retried row keeps its PDF'
    print('PASS the message, its PDF and the reminders are in a chat that opened later, in order and once')


def clocks(channel):
    """The database's clock may be in another time zone than the site's: every wait keeps its length and every shown time is right."""
    frappe.db.set_single_value('System Settings', 'time_zone', 'Asia/Kolkata')  # With +00:00 the pair of the real server.
    frappe.db.commit()
    frappe.clear_cache()
    assert frappe.utils.get_system_timezone() == 'Asia/Kolkata'
    for zone in ('+00:00', '-11:00', '+13:00'):
        frappe.db.sql('SET time_zone=%s', zone)
        try:
            ahead = (frappe.db.sql('SELECT NOW()')[0][0] - frappe.utils.now_datetime()).total_seconds() / 3600
            assert round(ahead, 1) == {'+00:00': -5.5, '-11:00': -16.5, '+13:00': 7.5}[zone], (zone, ahead)
            quiet, lost = numbers(2)
            title = campaign(channel, flow(channel, plain()), [quiet, lost])
            now = frappe.utils.now_datetime()
            delivered(only=[quiet])
            assert abs((run_of(title, quiet).waiting_since - now).total_seconds()) < 60, (zone, run_of(title, quiet).waiting_since, now)
            delivered('sent', only=[lost])
            delivered('failed', only=[lost])
            assert abs((run_of(title, lost).ended_at - now).total_seconds()) < 60, (zone, run_of(title, lost).ended_at, now)
            bulk.retry_failed(title)
            settle()
            delivered(only=[lost])
            waiting = run_of(title, lost)
            assert waiting.status == 'Waiting' and abs((waiting.waiting_since - now).total_seconds()) < 60, (zone, waiting)
            pass_time(28)
            assert HUB.templates(quiet) == ['plain_question'], (zone, 'too early')
            pass_time(3)
            assert HUB.templates(quiet) == ['plain_question', 'text_reminder'], (zone, 'too late')
            pass_time(61)
            assert outcome(title, quiet) == ('Waiting', ''), zone
            pass_time(61)
            assert outcome(title, quiet) == ('Completed', 'Accepted by silence'), (zone, outcome(title, quiet))
            closed, = numbers(1)
            title = campaign(channel, flow(channel, plain()), [closed])
            delivered(only=[closed])
            campaign_flows.control(title, 'close')
            settle()
            assert abs((run_of(title, closed).ended_at - frappe.utils.now_datetime()).total_seconds()) < 60, zone
            write(closed, 'Hello')
            reply = frappe.db.get_value('Relay Campaign Recipient', {'campaign': title, 'destination': closed}, 'replied_at')
            assert reply and abs((reply - frappe.utils.now_datetime()).total_seconds()) < 60, (zone, reply)
        finally:
            frappe.db.sql('SET time_zone=%s', DB_ZONE or 'SYSTEM')
    frappe.db.set_single_value('System Settings', 'time_zone', SITE_ZONE or 'Asia/Kolkata')
    frappe.db.commit()
    frappe.clear_cache()
    print('PASS a database clock in UTC with the site in Asia/Kolkata, and one 16 hours behind and 7 hours ahead: same waits, right times')


def one_bad_batch(channel):
    """A campaign whose reminders fail does not hold the others, one bad row does not hold its campaign, and a bad run stops with a reason."""
    from relay_core.flows import template_sends
    bad, mixed, good = [numbers(3) for _ in range(3)]
    titles = [campaign(channel, flow(channel, plain()), people) for people in (bad, mixed, good)]
    delivered()
    real, broken = template_sends.deliver_campaign, {*bad, mixed[1]}

    def deliver(hub, doc, group):
        if broken & {run.destination for run, *_ in group}:
            raise KeyError('Synthetic bad row')
        return real(hub, doc, group)
    sync, lost = campaign_runs.sync, []

    def follow(name):
        if name == titles[2] and not lost:
            lost.append(name)
            raise KeyError('Synthetic campaign that cannot be followed')
        return sync(name)
    with patch.object(template_sends, 'deliver_campaign', side_effect=deliver), patch.object(campaign_runs, 'sync', side_effect=follow):
        pass_time(31)
        assert all(len(HUB.templates(number)) == 2 for number in (*good, mixed[0], mixed[2])), 'The others go out in the same minute'
        assert {run_of(titles[0], number).tries for number in bad} == {1} and outcome(titles[0], bad[0]) == ('Waiting', '')
        for _ in range(due.TRIES):
            pass_time(140)
    assert all(outcome(titles[0], number) == ('Cancelled', 'Stopped') and len(HUB.templates(number)) == 1 for number in bad), outcome(titles[0], bad[0])
    rows = {row['destination']: row for row in reports.report(titles[1])['items']}
    assert 'failed 8 times' in rows[mixed[1]]['reason'] and rows[mixed[0]]['outcome'] == 'Accepted by silence', rows
    print('PASS a bad campaign or row does not hold the others; it stops after a few tries with a reason in the report')


def real_silence(channel):
    """Silence counts only for a delivered message, and only when a reminder went out."""
    fine, offline, refused, later, half, wrote = people = numbers(6)
    title = campaign(channel, flow(channel, plain()), people)
    delivered('sent')
    delivered(only=[fine, refused, later, half])
    write(wrote, 'What is this?')  # Who writes got the message, also without a receipt.
    HUB.refuse |= {refused}
    pass_time(31)
    delivered('failed', only=[key for key, row in HUB.sent.items() if '-w0-1-1' in key and row['to'] in (later, half)])
    pass_time(61)
    delivered('failed', only=[key for key, row in HUB.sent.items() if '-w0-1-2' in key and row['to'] == later])
    pass_time(61)
    HUB.refuse.clear()
    rows = {row['destination']: row for row in reports.report(title)['items']}
    found = {number: (rows[number]['outcome'], rows[number]['reminders'], rows[number]['reminders_refused']) for number in people}
    assert found == {fine: ('Accepted by silence', 2, 0), offline: ('Not delivered', 2, 0), refused: ('Reminder not sent', 0, 2),
                     later: ('Reminder not sent', 0, 2), half: ('Accepted by silence', 1, 1), wrote: ('Accepted by silence', 2, 0)}, found
    assert 'not delivered in time' in rows[offline]['reason'] and 'No reminder' in rows[refused]['reason'], rows[offline]
    flow_report = bulk.read(title)['flow']
    assert (flow_report['reminders'], flow_report['reminders_refused']) == (7, 5), flow_report
    delivered('failed', only=[offline])  # The failure comes late: a retry still opens the run again.
    bulk.retry_failed(title)
    settle()
    delivered(only=[offline])
    assert outcome(title, offline) == ('Waiting', ''), outcome(title, offline)
    print('PASS silence after an undelivered message or without any reminder is not an acceptance; refused reminders are shown, not counted')


def channel_off(channel):
    """A channel that is off for a moment holds the runs; after days it ends them with a reason."""
    short, tapped, long = numbers(3)
    first, second = [campaign(channel, flow(channel, plain()), people) for people in ([short, tapped], [long])]
    delivered()
    frappe.db.set_value('Relay Channel', channel, 'enabled', 0)
    pass_time(31)
    pass_time(31)
    assert outcome(first, short) == ('Waiting', '') and len(HUB.templates(short)) == 1 and run_of(first, short).held_since
    frappe.db.set_value('Relay Channel', channel, 'enabled', 1)
    campaign_flows.control(second, 'pause')
    pass_time(11)
    assert len(HUB.templates(short)) == 1, 'Answers that waited in Hub come first'
    tap(tapped, 'Yes')
    pass_time(11)
    assert len(HUB.templates(short)) == 2 and outcome(first, tapped) == ('Completed', 'Confirmed') and not run_of(first, short).held_since
    campaign_flows.control(first, 'close')
    campaign_flows.control(second, 'resume')
    frappe.db.set_value('Relay Channel', channel, 'enabled', 0)
    pass_time(60)
    frappe.db.set_value('Relay Flow Run', run_of(second, long).name, 'held_since', frappe.utils.add_days(frappe.utils.now_datetime(), -4))
    pass_time(60)
    frappe.db.set_value('Relay Channel', channel, 'enabled', 1)
    frappe.db.commit()
    assert outcome(second, long) == ('Cancelled', 'Stopped') and 'off for more than 3 days' in run_of(second, long).reason, run_of(second, long)
    print('PASS a channel that is off holds the runs, lets waiting answers in first, and ends them only after days')


def quiet_and_pause(channel):
    """A late limit that writes waits for the end of the quiet hours; a flow paused by hand stays paused when the campaign goes on."""
    nodes = plain()
    nodes[0].update(reminders=[], timeout={'after': 1, 'unit': 'hours', 'next': 'last'})
    nodes += [{'id': 'last', 'kind': 'reply', 'template': {'name': 'text_reminder', 'language': 'en', 'values': {}}, 'next': 'silent'},
              {'id': 'silent', 'kind': 'end', 'outcome': 'Accepted by silence'}]
    clock = lambda minutes: frappe.utils.add_to_date(frappe.utils.now_datetime(), minutes=minutes).strftime('%H:%M')
    number, = numbers(1)
    title = campaign(channel, flow(channel, nodes, {'quiet_from': clock(-5), 'quiet_to': clock(120)}), [number])
    delivered()
    frappe.db.set_value('Relay Flow Run', run_of(title, number).name, 'due_at', frappe.utils.now_datetime())  # As after a resume.
    minute()
    due_at = run_of(title, number).due_at
    assert len(HUB.templates(number)) == 1 and due_at.strftime('%H:%M') == clock(120), due_at
    person, other = numbers(2)
    hand, whole = [campaign(channel, flow(channel, plain()), [one]) for one in (person, other)]
    campaign_flows.control(hand, 'pause')
    for name in (hand, whole):
        frappe.db.set_value('Relay Campaign', name, 'status', 'Running')
        bulk.control(name, 'pause')
        bulk.control(name, 'resume')
    states = [frappe.db.get_value('Relay Campaign', name, 'flow_state') for name in (hand, whole)]
    assert states == ['Paused', 'Open'], states
    campaign_flows.control(hand, 'resume')
    bulk.control(hand, 'pause')
    bulk.control(hand, 'resume')
    assert frappe.db.get_value('Relay Campaign', hand, 'flow_state') == 'Open'
    settle()
    print('PASS a limit that writes respects the quiet hours; a flow paused by hand stays paused when its campaign goes on')


def person_needed(channel):
    """A new number without a business record gets an ordinary ticket before the promise; without a ticket nobody is promised anything."""
    from relay_core.flows import service
    nodes = plain()
    nodes[1:2] = [{'id': 'confirmed', 'kind': 'ticket', 'text': 'Call back {{row.body_1}}', 'next': 'thankyou'}]
    nodes[-1] = {'id': 'thanks', 'kind': 'handoff', 'text': 'A colleague will write to you.'}
    nodes.append({'id': 'thankyou', 'kind': 'end', 'text': 'Noted.', 'outcome': 'Confirmed'})
    hand, asks, unlucky = people = numbers(3)
    title = campaign(channel, flow(channel, nodes), people)
    delivered()
    order, real_send, real_ticket = [], service.send, service.flow_ticket
    with patch.object(service, 'send', side_effect=lambda *args, **more: (order.append(args[4]), real_send(*args, **more))[1]), \
            patch.object(service, 'flow_ticket', side_effect=lambda *args: (order.append('ticket'), real_ticket(*args))[1]):
        tap(hand, 'No')
        order.clear()
        choose(hand, 'Amount is wrong')
    assert order == ['ticket', 'A colleague will write to you.'], order
    assert outcome(title, hand) == ('Handoff', 'Handed over') and HUB.texts(hand)[-1] == 'A colleague will write to you.'
    tap(asks, 'Yes')
    assert outcome(title, asks) == ('Completed', 'Confirmed') and HUB.texts(asks) == ['Noted.']
    for number, subject in ((hand, 'A colleague will write to you.'), (asks, 'Call back Person ' + asks[-3:])):
        contact = frappe.db.get_value('Relay Contact Endpoint', {'endpoint': number}, 'relay_contact')
        rows = frappe.db.sql("""SELECT DISTINCT t.name, t.subject, t.assigned_to FROM `tabRelay Ticket` t JOIN `tabRelay Ticket Message` l ON l.parent=t.name
            JOIN `tabRelay Message` m ON m.name=l.message WHERE m.relay_contact=%s""", contact, as_dict=True)
        assert [(row.subject, row.assigned_to) for row in rows] == [(subject, 'flow-runner@example.invalid')], rows
        assert frappe.db.exists('Notification Log', {'document_name': rows[0].name, 'for_user': 'flow-runner@example.invalid'}), 'Its owner is told'
    tap(unlucky, 'No')
    with patch.object(service, 'ordinary_ticket', side_effect=ValueError('Synthetic refusal')):
        choose(unlucky, 'Amount is wrong')
    run = run_of(title, unlucky)
    assert (run.status, run.outcome) == ('Cancelled', 'Stopped') and 'A colleague will write to you.' not in HUB.texts(unlucky), (run, HUB.texts(unlucky))
    row = next(row for row in reports.report(title)['items'] if row['destination'] == unlucky)
    assert row['reason'] == 'The ticket could not be made: Synthetic refusal', row
    assert frappe.db.exists('Notification Log', {'document_type': 'Relay Contact', 'document_name': run.relay_contact, 'for_user': 'flow-runner@example.invalid'})
    print('PASS a person without a business record gets a ticket before the promise; without a ticket there is no promise and staff are told')


def staff_writes(channel):
    """After a person of the team wrote, a typed text gets no wrong-answer text and does not count; taps, answers and reminders go on."""
    from relay_core import messaging
    nodes = plain()
    nodes[0]['wrong'] = {'limit': 2, 'outcome': 'Unclear answer'}
    thanks, silent, alone = people = numbers(3)
    title = campaign(channel, flow(channel, nodes), people)
    delivered()

    def staff(number, text):
        source = frappe.get_last_doc('Relay Message', filters={'sender_endpoint': number, 'direction': 'Incoming'}).name
        with patch.object(messaging, 'require_reply_window'):
            assert messaging.send_one(source, 'text', {'text': text}, 'staff-' + frappe.generate_hash(length=12))['status'] == 'Submitted'
        frappe.db.commit()
    for number in people:
        write(number, 'Hello, who is this?')
        assert HUB.texts(number) == [WRONG], HUB.texts(number)
    for number in (thanks, silent):
        staff(number, 'This is Ravi from accounts.')
        for text in ('Thank you Ravi', 'I will look at it'):
            write(number, text)
        assert HUB.texts(number) == [WRONG, 'This is Ravi from accounts.'] and outcome(title, number) == ('Waiting', ''), HUB.texts(number)
    write(alone, 'Hm')
    assert outcome(title, alone) == ('Completed', 'Unclear answer'), 'Without staff the limit counts as before'
    pass_time(31)
    assert all(HUB.templates(number)[-1] == 'text_reminder' for number in (thanks, silent)), 'Reminders go on'
    tap(thanks, 'No')
    write(thanks, 'Something else')
    assert HUB.texts(thanks)[-1] != 'This is Ravi from accounts.' and len(HUB.texts(thanks)) == 4, HUB.texts(thanks)
    choose(thanks, 'Amount is wrong')
    assert outcome(title, thanks) == ('Completed', 'Not confirmed')
    pass_time(61)
    pass_time(61)
    assert outcome(title, silent) == ('Completed', 'Accepted by silence')
    print('PASS a text to staff gets no wrong-answer text; taps, answers, reminders and the limit go on')


def poll_rush(channel):
    """Many people tap a poll button together: every reply goes out, once, also when the jobs meet in the database."""
    from relay_core import campaign_polls
    CONF.update({key: frappe.conf.get(key) for key in ('relay_hub_account', 'relay_hub_url', 'relay_hub_token', 'relay_callback_secret')})
    met, rollback = [], type(frappe.local.db).rollback
    for _ in range(4):
        people = numbers(8)
        for number in people:
            write(number, 'Hi')
        names = [frappe.db.get_value('Relay Message', {'sender_endpoint': number, 'direction': 'Incoming'}, 'name') for number in people]
        frappe.db.commit()

        def noted(*args, **kwargs):
            met.append(1)
            return rollback(*args, **kwargs)
        with patch.object(type(frappe.local.db), 'rollback', noted):
            problems = threads(*[lambda name=name: campaign_polls.send_reply(name, 'text', {'text': 'Question ' + name}, 'flow-runner@example.invalid')
                                 for name in names])
        frappe.db.commit()
        assert not problems, problems
        assert [HUB.texts(number) for number in people] == [['Question ' + name] for name in names]
        kept = [frappe.db.count('Relay Message', {'sender_endpoint': number, 'direction': 'Outgoing', 'automatic': 1}) for number in people]
        assert kept == [1] * 8, kept
    print(f'PASS 32 poll replies by 8 workers at once: each goes out once ({len(met)} met in the database and were repeated)')


def sheet_names(channel):
    """The report, its search and the Excel file use the sheet's names of people and columns."""
    from io import BytesIO
    from openpyxl import load_workbook
    number, plain_one = people = numbers(2)
    title = 'Names ' + number
    bulk.create_with_rows(title, [{'phone': number, 'Customer name': 'Āsha Traders', 'Dues': '5'}, {'phone': plain_one, 'Customer name': '', 'Dues': '6'}],
        template_name='text_reminder', language='en', channel=channel, flow=flow(channel, plain()),
        mapping={'phone': 'phone', 'fields': {'body:1': 'Dues'}}, buttons={'Yes': 'confirmed', 'No': 'reason'})
    settle()
    bulk.control(title, 'start')
    settle()
    delivered()
    for answered in (False, True):  # With the answer the number becomes a contact that is named by its number.
        rows = reports.report(title)
        assert [(row['person'], row['destination']) for row in rows['items']] == [('Āsha Traders', number), (None, plain_one)], rows['items']
        assert rows['columns'] == {'body_1': 'Dues'} and [row['destination'] for row in reports.report(title, query='asha tr')['items']] == [number]
        if not answered:
            tap(number, 'Yes')
    reports.download(title)
    head = [cell.value for cell in next(load_workbook(BytesIO(frappe.response.filecontent)).active.iter_rows())]
    assert 'Dues' in head and 'body_1' not in head, head
    print('PASS the report finds and shows the names and columns of the sheet')


def campaign_without_flow(channel):
    return bulk.create('Plain ' + frappe.generate_hash(length=8), 'plain_question', 'en', channel)['name']


SHOP = 'Relay Flow Shop'


def customer(kind, channel, address):
    """A person with a business record and one chat on the channel."""
    from frappe.permissions import add_permission
    add_permission('Contact', 'Relay Communication Manager', 0)
    if not frappe.db.exists('DocType', SHOP):
        frappe.get_doc({'doctype': 'DocType', 'name': SHOP, 'module': 'Custom', 'custom': 1, 'autoname': 'hash',
                        'fields': [{'fieldname': 'title', 'label': 'Title', 'fieldtype': 'Data'}],
                        'permissions': [{'role': 'Relay Communication Manager', 'read': 1}, {'role': 'System Manager', 'read': 1, 'write': 1, 'create': 1}]}).insert()
        frappe.get_doc({'doctype': 'Relay Contact Type', 'business_doctype': SHOP, 'enabled': 1, 'label': SHOP}).insert(ignore_permissions=True)
    shop = frappe.get_doc({'doctype': SHOP, 'title': 'Shop ' + address}).insert()
    person = frappe.get_doc({'doctype': 'Contact', 'first_name': kind + ' ' + address, 'links': [{'link_doctype': SHOP, 'link_name': shop.name}]}).insert()
    contact = frappe.get_doc({'doctype': 'Relay Contact', 'contact': person.name, 'display_name': person.first_name}).insert(ignore_permissions=True).name
    frappe.get_doc({'doctype': 'Relay Contact Endpoint', 'channel': channel, 'relay_contact': contact, 'endpoint': address, 'verified': 1}).insert(ignore_permissions=True)

    def say(text):
        mark = str(next(MARK))
        context = {'provider': kind, 'message_id': int(mark) if kind == 'Telegram' else f'<{mark}@example.test>',
                   **({'chat_id': int(address), 'chat_type': 'private'} if kind == 'Telegram' else {'subject': 'Size', 'email_thread_id': f'<{address}>'} if kind == 'Email' else {})}
        doc = frappe.get_doc({'doctype': 'Relay Message', 'relay_contact': contact, 'channel': channel, 'direction': 'Incoming', 'content': text,
                        'message_type': 'text', 'status': 'Sent', 'sender_endpoint': address, 'provider_context': frappe.as_json(context),
                        'sent_at': frappe.utils.now_datetime(), 'business_doctype': SHOP, 'business_name': shop.name}).insert(ignore_permissions=True)
        flows.create_event(doc)  # Admission needs an ERP company, which this site has not; the engine starts here.
        settle()
    return contact, say


MARK = iter(range(int(frappe.generate_hash(length=6), 16), 10 ** 12))


def chat_flows(whatsapp_channel):
    """A flow a person starts in a chat uses the same reminders, limits and results on every channel; an old flow waits as before."""
    sent = []
    for kind in ('WhatsApp', 'Telegram', 'Email'):
        channel = whatsapp_channel if kind == 'WhatsApp' else frappe.get_doc(
            {'doctype': 'Relay Channel', 'channel': kind, 'account': ACCOUNT, 'enabled': 1}).insert().name
        command, saved = '/size' + str(next(MARK)), []
        ask = {'id': 'ask', 'kind': 'input', 'text': 'Which size?', 'variable': 'size', 'input_type': 'choice', 'choices': ['Small', 'Large']}
        new = {**ask, 'error_text': WRONG, 'reminders': [{'after': 10, 'unit': 'minutes', 'text': 'Still there?'}],
               'timeout': {'after': 20, 'unit': 'minutes', 'outcome': 'No size'}}
        people = [customer(kind, channel, str(next(MARK)) + ('@example.test' if kind == 'Email' else '')) for _ in range(3)]
        for trigger, steps in ((command, [new, {'id': 'end', 'kind': 'end', 'text': 'Size {{size}} it is.', 'outcome': 'Size given'}]),
                               (command + '_old', [ask, {'id': 'end', 'kind': 'end', 'text': 'Thanks.'}])):
            saved.append(flows.save({'title': trigger, 'channel': channel, 'execution_user': 'flow-runner@example.invalid', 'command': trigger,
                                     'business_doctype': SHOP, 'nodes': steps})['name'])
            flows.publish(saved[-1])
            flows.set_enabled(saved[-1], 1)

        def keep(run, event, source, channel, text, key, choices=None, late=False):
            sent.append((run.relay_contact, text))
        with patch.object(flows, 'send', side_effect=keep):
            (answers, first), (silent, second), (old, third) = people
            texts = lambda contact: [text for who, text in sent if who == contact]  # noqa: E731
            first(command)
            second(command)
            third(command + '_old')
            first('huge')
            assert texts(answers)[-1] == WRONG, (kind, sent)
            pass_time(11)
            assert texts(answers)[-1] == texts(silent)[-1] == 'Still there?' and len(texts(old)) == 1, (kind, sent)
            first('Large')
            assert texts(answers)[-1] == 'Size Large it is.', (kind, sent)
            pass_time(21)
        runs = frappe.get_all('Relay Flow Run', filters={'flow': ['in', saved]}, fields=['relay_contact', 'status', 'outcome'])
        assert {row.relay_contact: (row.status, row.outcome or '') for row in runs} == {
            answers: ('Completed', 'Size given'), silent: ('Completed', 'No size'), old: ('Waiting', '')}, (kind, runs)
    print('PASS chat flows on WhatsApp, Telegram and Email with a reminder and a limit, and an old flow beside them that waits as before')


def shared(channel, count=1):
    """Numbers whose Contact belongs to two business records, without a primary."""
    people = numbers(count)
    for number in people:
        contact, _ = customer('WhatsApp', channel, number)
        person = frappe.get_doc('Contact', frappe.db.get_value('Relay Contact', contact, 'contact'))
        person.append('links', {'link_doctype': SHOP, 'link_name': frappe.get_doc({'doctype': SHOP, 'title': 'Second ' + number}).insert().name})
        person.save()
    frappe.db.commit()
    return people


def routed(number):
    """(rule, business) of each stored message of the person, and the questions which business it is about."""
    rows = frappe.get_all('Relay Message', filters={'sender_endpoint': number, 'direction': 'Incoming'},
                          fields=['provider_context', 'business_name'], order_by='name asc')
    asked = frappe.db.count('Relay Message Action', {'operation': 'business_prompt', 'start_contact': frappe.db.get_value(
        'Relay Contact Endpoint', {'endpoint': number}, 'relay_contact')})
    return [(json.loads(row.provider_context).get('business_rule'), row.business_name) for row in rows], asked


def with_details():
    """No, then a reason, then a text or a file."""
    nodes = plain()
    nodes.insert(3, {'id': 'details', 'kind': 'input', 'text': 'Please send the details.', 'variable': 'details', 'input_type': 'content',
                     'timeout': {'after': 1, 'unit': 'hours', 'outcome': 'Not confirmed'}})
    return nodes


DOCUMENT = {'type': 'document', 'document': {'id': '77', 'mime_type': 'application/pdf', 'filename': 'bill.pdf'}}


def shared_contact(channel):
    """A Contact of two customers: every answer counts, no customer is guessed, and nobody is asked which one it is."""
    yes, text, file, reminded, early, stops = people = shared(channel, 6)
    normal, = numbers(1)
    customer('WhatsApp', channel, normal)
    title = campaign(channel, flow(channel, with_details()), [*people, normal])
    delivered()
    tap(yes, 'Yes')
    assert outcome(title, yes) == ('Completed', 'Confirmed') and HUB.texts(yes) == ['Thank you for confirming your balance.'], outcome(title, yes)
    for number in (text, file):
        tap(number, 'No')
        choose(number, 'Amount is wrong')
        assert outcome(title, number) == ('Waiting', '') and HUB.texts(number)[-1].startswith('Please send the details.'), HUB.texts(number)
    write(text, 'Bill 12 is missing')
    webhook(file, DOCUMENT)
    for number in (text, file):
        assert outcome(title, number) == ('Completed', 'Not confirmed') and len(HUB.texts(number)) == 3, (outcome(title, number), HUB.texts(number))
    found = {row['destination']: row['answers'] for row in reports.report(title)['items']}
    assert found[text]['reason']['text'] == 'Amount is wrong' and found[text]['details']['text'] == 'Bill 12 is missing', found[text]
    pass_time(31)
    assert HUB.templates(reminded)[-1] == HUB.templates(early)[-1] == 'text_reminder'
    tap(early, 'Yes')  # Hub has not reported the reminder yet.
    delivered()
    tap(reminded, 'Yes')  # On the reminder's own button.
    for number in (reminded, early):
        assert outcome(title, number) == ('Completed', 'Confirmed') and len(HUB.texts(number)) == 1, (outcome(title, number), HUB.texts(number))
    write(stops, 'STOP')
    assert outcome(title, stops) == ('Completed', 'Opted out') and not HUB.texts(stops)
    for number in people:
        rows, asked = routed(number)
        assert rows and {row[0] for row in rows} <= {SEVERAL, QUOTED} and not any(row[1] for row in rows) and not asked, (rows, asked)
        name = frappe.db.get_value('Relay Message', {'sender_endpoint': number, 'direction': 'Incoming'}, 'name')
        assert frappe.get_doc('Relay Message', name).has_permission('read', user='flow-runner@example.invalid')
    tap(normal, 'Yes')
    rows, asked = routed(normal)
    assert outcome(title, normal) == ('Completed', 'Confirmed') and rows[0][0] == 'single_link' and rows[0][1] and not asked, rows
    print('PASS a contact of two customers: Yes, No with reason and details or file, a reminder button, STOP; one customer as before')


def shared_campaigns(channel):
    """Two customers of one number, one campaign each: the tapped message says which one is answered."""
    number, = shared(channel)
    first = campaign(channel, flow(channel, plain()), [number])
    statement = [row['id'] for row in HUB.sent.values() if row['to'] == number][-1]
    second = campaign(channel, flow(channel, plain()), [number])
    delivered()
    tap(number, 'No', quoted=statement)
    assert outcome(first, number) == outcome(second, number) == ('Waiting', '') and run_of(first, number).step == 2 and not run_of(second, number).step
    tap(number, 'Yes')
    assert outcome(second, number) == ('Completed', 'Confirmed') and outcome(first, number) == ('Waiting', '')
    choose(number, 'Bill not received')
    assert outcome(first, number) == ('Completed', 'Not confirmed') and outcome(second, number) == ('Completed', 'Confirmed')
    assert {row[0] for row in routed(number)[0]} <= {SEVERAL, QUOTED}
    print('PASS two campaigns for two customers to one number, with different answers')


def unrouted():
    """Messages of a shared contact stay Uncategorized, as the older version left them."""
    from relay_core import business_routing
    return patch.object(business_routing, 'resolve', return_value=(None, 'triage_prompt_pending'))


def recover_waiting():
    """The recovery takes 20 waiting events a minute, and a site can hold some of earlier runs."""
    from relay_core.automation import projection
    for _ in range(frappe.db.count('Relay Hub Event', {'projection_status': 'Uncategorized'}) // 20 + 1):
        projection.recover()
    settle()


def waiting_answers(channel):
    """Answers that the older version left Uncategorized are counted once by the recovery job."""
    yes, twice, no, late_yes, late_no = people = shared(channel, 5)
    title = campaign(channel, flow(channel, plain()), people)
    delivered()

    def button(number, label, **more):
        quoted = [row['id'] for row in HUB.sent.values() if row['to'] == number][-1]
        return webhook(number, {'type': 'button', 'button': {'payload': label, 'text': label}, 'context': {'id': quoted}, **more})
    old = str(int(time.time()) - 25 * 3600)
    with unrouted():
        waiting = [button(yes, 'Yes'), button(twice, 'Yes'), button(twice, 'Yes'), button(no, 'No'),
                   button(late_yes, 'Yes', timestamp=old), button(late_no, 'No', timestamp=old)]
    events = frappe.get_all('Relay Hub Event', filters={'account': ACCOUNT, 'projection_status': 'Uncategorized'}, fields=['name', 'routing_decisions'])
    events = [row.name for row in events if set(json.loads(row.routing_decisions or '{}')) & set(waiting)]
    assert len(events) == 6 and not any(HUB.texts(number) for number in people)
    assert all(outcome(title, number) == ('Waiting', '') and routed(number)[0] == [] for number in people)
    for _ in range(2):
        recover_waiting()
        assert {frappe.db.get_value('Relay Hub Event', name, 'projection_status') for name in events} == {'Projected'}
        for number in (yes, twice):
            assert outcome(title, number) == ('Completed', 'Confirmed') and HUB.texts(number) == ['Thank you for confirming your balance.'], HUB.texts(number)
        assert outcome(title, no) == ('Waiting', '') and run_of(title, no).step == 2 and len(HUB.texts(no)) == 1, HUB.texts(no)
        assert outcome(title, late_yes) == ('Completed', 'Confirmed') and run_of(title, late_no).step == 2, 'An old answer counts'
        assert not HUB.texts(late_yes) and not HUB.texts(late_no), 'WhatsApp takes no text after 24 hours'
    pass_time(31)
    pass_time(61)
    assert outcome(title, late_no) == ('Completed', 'Reminder not sent') and not HUB.texts(late_no), outcome(title, late_no)
    print('PASS waiting answers count once after the update; after 24 hours they count without a reply')


def shared_other(channel):
    """A message of a shared contact that no campaign waits for is in the chat, without a business, a question or a reply."""
    never, ended, before = shared(channel, 3)
    with unrouted():
        old = webhook(before, {'type': 'text', 'text': {'body': 'Where is my order?'}, 'timestamp': str(int(time.time()) - 3600)})
    title = campaign(channel, flow(channel, with_details()), [ended, before])
    delivered()
    tap(ended, 'Yes')
    tap(before, 'No')
    choose(before, 'Amount is wrong')
    recover_waiting()
    assert run_of(title, before).step == 3 and len(HUB.texts(before)) == 2, 'A text from before the campaign is no answer'
    assert frappe.db.exists('Relay Message', {'provider_id': old})
    sent = len(HUB.direct)
    for number in (never, ended):
        identifier = write(number, 'When does my order come?')
        rows, asked = routed(number)
        decisions = frappe.get_last_doc('Relay Hub Event', filters={'account': ACCOUNT, 'payload': ['like', f'%{identifier}%']})
        assert decisions.projection_status == 'Projected' and json.loads(decisions.routing_decisions) == {identifier: SEVERAL}
        assert rows[-1] == (SEVERAL, None) and not asked and 'When does my order come?' in [row.content for row in chat_of(number)], (rows, asked)
    assert len(HUB.direct) == sent and outcome(title, ended) == ('Completed', 'Confirmed')
    print('PASS other messages of a shared contact are in the chat without a business, a question or a reply')


if __name__ == '__main__':
    with patches():
        try:
            number = fixtures()
            for check in (whole_example, own_document, repeated_and_crossing, choice_to_opt_out, limits, pause_and_close, failures,
                          changed_flow, by_mcp, chat_history, own_account, clocks, one_bad_batch, real_silence, channel_off, quiet_and_pause,
                          person_needed, staff_writes, poll_rush, sheet_names, chat_flows, shared_contact, shared_campaigns,
                          waiting_answers, shared_other, races):
                if len(sys.argv) < 2 or check.__name__ in sys.argv[1:]:
                    check(number)
            print('ALL PASS')
        finally:
            frappe.db.rollback()
            frappe.destroy()
