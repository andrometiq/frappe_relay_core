"""The owner's balance confirmation as a message flow campaign, on a real database with a simulated Hub.

RELAY_FLOW_TEST_SITE=<throwaway site> PYTHONPATH=<worktree>:<worktree>/tests python -B tests/integration_campaign_flows_site.py"""
import sys
import threading
from unittest.mock import patch

from redis.exceptions import LockError

from campaign_flow_site import ACCOUNT, HUB, JOBS, SITE, advance, bulk, campaign, campaign_flows, choose, delivered, due, examples, fixtures, flow, flows, \
    frappe, minute, numbers, outcome, patches, pass_time, plain, run_of, settle, tap, webhook, write

from relay_core import campaign_flow_report as reports
from relay_core.flows import campaign_runs

WRONG = 'Please select one of the given options.'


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
        'Confirmed': 1, 'Not confirmed': 1, 'Not sent': 1}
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


if __name__ == '__main__':
    with patches():
        try:
            number = fixtures()
            for check in (whole_example, own_document, repeated_and_crossing, choice_to_opt_out, limits, pause_and_close, failures,
                          changed_flow, by_mcp, chat_history, own_account, chat_flows, races):
                if len(sys.argv) < 2 or check.__name__ in sys.argv[1:]:
                    check(number)
            print('ALL PASS')
        finally:
            frappe.db.rollback()
            frappe.destroy()
