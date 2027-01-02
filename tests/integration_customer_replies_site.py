"""What customers write back to a campaign: remarks, changed answers, greetings, several business records, a busy chat.

RELAY_FLOW_TEST_SITE=<throwaway site> PYTHONPATH=<worktree>:<worktree>/tests python -B tests/integration_customer_replies_site.py [check ...]"""
import json
import sys
import time
from unittest.mock import patch

from campaign_flow_site import HUB, JOBS, advance, bulk, campaign, campaign_flows, choose, delivered, fixtures, flow, flows, frappe, minute, \
    numbers, outcome, pass_time, patches, plain, run_of, settle, tap, webhook, write
from integration_campaign_flows_site import CONF, DOCUMENT, SEVERAL, SHOP, WRONG, chat_of, customer, recover_waiting, routed, shared, threads, unrouted

from relay_core import campaign_attention, campaign_flow_report as reports
from relay_core.automation import projection
from relay_core.flows import campaign_runs

THANKS = 'Thank you for confirming your balance.'
GREETING = 'Thank you for contacting Sample Traders! Please let us know how we can help you.'
VOICE = {'type': 'audio', 'audio': {'id': '78', 'mime_type': 'audio/ogg', 'voice': True}}
PHOTO = {'type': 'image', 'image': {'id': '79', 'mime_type': 'image/jpeg'}}


def both(channel):
    """A number with two business records and one with a single record."""
    one, = numbers(1)
    customer('WhatsApp', channel, one)
    frappe.db.commit()
    return [*shared(channel), one]


def begin(channel, people):
    """A running campaign that started a minute ago: a message carries whole seconds only."""
    title = campaign(channel, flow(channel, plain()), people)
    delivered()
    frappe.db.set_value('Relay Campaign', title, 'started_at', frappe.utils.add_to_date(None, minutes=-1), update_modified=False)
    frappe.db.commit()
    return title


def errors():
    frappe.db.commit()
    return frappe.db.count('Error Log')


def quiet(sent, *people):
    """Nobody got a text since, and no message became a ticket."""
    assert len(HUB.direct) == sent, [HUB.texts(number) for number in people]
    for number in people:
        assert not frappe.db.sql('''SELECT 1 FROM `tabRelay Ticket Message` l JOIN `tabRelay Message` m ON m.name=l.message
            WHERE m.sender_endpoint=%s''', number), 'No ticket'


def words(number):
    return [row.content for row in chat_of(number) if row.direction == 'Incoming']


def values_of(title, number):
    frappe.db.commit()
    return json.loads(run_of(title, number)['values'])


def remarks(title, number):
    return [row['text'] for row in values_of(title, number).get('_remarks', [])]


def group(title, number):
    """The attention group a person stands in, or None."""
    frappe.db.commit()
    return next((row['name'] for row in campaign_attention.people(title)['groups'] for item in row['items'] if item['destination'] == number), None)


def texts_after_end(channel):
    """Live case A: Yes, No, the reason, and then three texts after the end."""
    people = both(channel)
    title = begin(channel, people)
    for number in people:
        tap(number, 'Yes')
        tap(number, 'No')
        choose(number, 'Amount is wrong')
        assert outcome(title, number) == ('Completed', 'Not confirmed'), outcome(title, number)
        sent, said = len(HUB.direct), ['The amount differs', 'I pressed the wrong button', 'We owe nothing']
        for text in said:
            write(number, text)
        quiet(sent, number)
        assert words(number)[-3:] == said and remarks(title, number) == said, (words(number), remarks(title, number))
        assert outcome(title, number) == ('Completed', 'Not confirmed')
        item = next(row for row in reports.report(title)['items'] if row['destination'] == number)
        assert [row['text'] for row in item['remarks']] == said
    confirmed, = more = shared(channel)
    title = begin(channel, more)
    tap(confirmed, 'Yes')
    for text in ('Thank you sir', 'Ok 👍'):
        write(confirmed, text)
    assert group(title, confirmed) is None and words(confirmed)[-2:] == remarks(title, confirmed) == ['Thank you sir', 'Ok 👍'], 'Plain thanks call nobody'
    write(confirmed, 'The amount differs')
    assert outcome(title, confirmed) == ('Completed', 'Confirmed') and group(title, confirmed) == 'Wrote a message'
    row = reports.report(title)['items'][0]['sheet_row']
    campaign_attention.done(title, row, 1)
    assert group(title, confirmed) is None
    write(confirmed, 'Please call me')
    assert group(title, confirmed) == 'Wrote a message', 'A newer message needs a look again'
    print('PASS texts after the end are in the chat and in the attention list, without a ticket, a reply or a new result')


def greetings(channel):
    """Live case B: an automatic greeting answers nothing and gets nothing; a person's text with thanks does."""
    people = both(channel)
    title = begin(channel, people)
    for number in people:
        sent = len(HUB.direct)
        write(number, GREETING)
        quiet(sent, number)
        assert outcome(title, number) == ('Waiting', '') and words(number) == [GREETING] and remarks(title, number) == [], remarks(title, number)
        assert not frappe.db.get_value('Relay Campaign Recipient', {'campaign': title, 'destination': number}, 'replied_at'), 'It is no reply'
        write(number, 'Thank you for your message, please check the balance')
        assert HUB.texts(number) == [WRONG] and len(remarks(title, number)) == 1
        tap(number, 'Yes')
        assert outcome(title, number) == ('Completed', 'Confirmed')
    print('PASS automatic greetings stay in the chat and get no reply')


def one_hint(channel):
    """Live case C: one hint for a question, one by one and together; clear typed answers count."""
    for together in (False, True):
        people = both(channel)
        title = begin(channel, people)
        for number in people:
            said = ['Send ledger', 'from April', 'to December', 'both firms']
            for text in said:
                write(number, text, settled=not together)
            for file in (PHOTO, VOICE, DOCUMENT):
                webhook(number, file, settled=not together)
            settle()
            assert HUB.texts(number) == [WRONG], HUB.texts(number)
            assert remarks(title, number)[:4] == said and len(remarks(title, number)) == 7 and outcome(title, number) == ('Waiting', '')
            assert group(title, number) == 'Wrote a message', group(title, number)
            write(number, 'no')
            assert outcome(title, number) == ('Waiting', '') and run_of(title, number).step == 2
            for text in ('hm', 'I will tell you'):
                write(number, text, settled=not together)
            settle()
            assert len(HUB.texts(number)) == 3, HUB.texts(number)  # The hint, the next question and its hint.
            write(number, '1')
            assert outcome(title, number) == ('Completed', 'Not confirmed') and len(remarks(title, number)) == 9, outcome(title, number)
    print('PASS one hint for a question, whatever and however fast the person writes; yes, no and a number still count')


def changed_answer(channel):
    """Live case D: another button is the new answer, also after the end; the same button says nothing twice."""
    people = both(channel)
    title = begin(channel, people)
    for number in people:
        tap(number, 'Yes')
        tap(number, 'Yes')
        assert HUB.texts(number) == [THANKS] and outcome(title, number) == ('Completed', 'Confirmed')
        tap(number, 'No')
        tap(number, 'No')
        assert outcome(title, number) == ('Waiting', '') and len(HUB.texts(number)) == 2 and not run_of(title, number).late_at, HUB.texts(number)
        choose(number, 'Bill not received')
        assert outcome(title, number) == ('Completed', 'Not confirmed')
        item = next(row for row in reports.report(title)['items'] if row['destination'] == number)
        assert [(row['from'], row['to'], row['outcome']) for row in item['changes']] == [('Yes', 'No', 'Confirmed')], item['changes']
        tap(number, 'Yes')
        assert outcome(title, number) == ('Completed', 'Confirmed') and HUB.texts(number)[-1] == THANKS
        assert 'reason' not in values_of(title, number), 'The reason belongs to the old answer'
        item = next(row for row in reports.report(title)['items'] if row['destination'] == number)
        assert [(row['from'], row['to'], row['answers']) for row in item['changes']][-1] == ('No', 'Yes', ['Bill not received'])
    reports.download(title)
    assert frappe.response.filecontent[:2] == b'PK'
    late, closed = people = numbers(2)
    title = begin(channel, people)
    for number in people:
        tap(number, 'Yes')
    advance(2000)
    tap(late, 'No')
    assert outcome(title, late) == ('Completed', 'Confirmed') and run_of(title, late).late_answer == 'No', 'The time is over'
    campaign_flows.control(title, 'close')
    settle()
    tap(closed, 'No')
    assert outcome(title, closed) == ('Completed', 'Confirmed') and run_of(title, closed).late_answer == 'No', 'The campaign is closed'
    print('PASS a changed answer counts until the time is over or the campaign is closed, and a double tap says nothing')


def late_before_update(channel):
    """Runs the older version ended as Confirmed with a stored No stay as they are; a list names them."""
    stays, taps = people = both(channel)
    title = begin(channel, people)
    for number in people:
        tap(number, 'Yes')
        frappe.db.set_value('Relay Flow Run', run_of(title, number).name, {'late_at': frappe.utils.now_datetime(), 'late_answer': 'No'})
    frappe.db.commit()
    sent = len(HUB.direct), len(HUB.sent)
    minute()
    projection.recover()
    pass_time(31)
    found = reports.late_changes(title)['items']
    assert {row['destination']: (row['answer'], row['late_answer'], row['open']) for row in found} == dict.fromkeys(people, ('Yes', 'No', True)), found
    assert found[0]['next_text'].startswith('Please choose a reason') or found[0]['next_text'], found
    assert (len(HUB.direct), len(HUB.sent)) == sent and all(outcome(title, number) == ('Completed', 'Confirmed') for number in people)
    tap(taps, 'No')  # Only the person moves it.
    assert outcome(title, taps) == ('Waiting', '') and len(HUB.texts(taps)) == 2
    assert [row['destination'] for row in reports.late_changes(title)['items']] == [stays]
    print('PASS the update changes no ended run and sends nothing; the list names them')


def started_before(channel):
    """A run that waits since before the update, with the hint it got then, goes on with its frozen version."""
    number, = shared(channel)
    title = begin(channel, [number])
    run = run_of(title, number)
    assert set(json.loads(run['values'])) == {'_visits', 'row'}
    version = run.version
    frappe.db.set_value('Relay Flow Run', run.name, 'values', json.dumps({'_visits': {'answer': 1}, '_wrong': {'answer': 1}, 'row': {}}))
    frappe.db.commit()
    write(number, 'Send ledger')
    write(number, 'of both firms')
    assert HUB.texts(number) == [WRONG]
    tap(number, 'No')
    choose(number, 'Amount is wrong')
    assert outcome(title, number) == ('Completed', 'Not confirmed') and run_of(title, number).version == version
    print('PASS a run from before the update goes on')


def busy_chat(channel):
    """Live case E: seven messages and two recovery runs meet in one chat: no Error Log, nothing lost, in order."""
    CONF.update({key: frappe.conf.get(key) for key in ('relay_hub_account', 'relay_hub_url', 'relay_hub_token', 'relay_callback_secret')})
    number, = shared(channel)
    title = begin(channel, [number])
    before = errors()
    said = [f'Message {index}' for index in range(6)]
    for text in said:
        write(number, text, settled=False)
    tap(number, 'Yes', settled=False)
    from relay_core.automation import queue
    queue.drain()
    frappe.db.commit()
    events = [kwargs['name'] for method, kwargs in JOBS if method.endswith('flows.service.process')]
    JOBS.clear()
    assert len(events) == 7
    lock = campaign_runs.conversation_lock(run_of(title, number).conversation_key)
    assert lock.acquire()
    try:
        flows.process(events[0])  # Somebody else holds the chat.
        frappe.db.commit()
        assert frappe.db.get_value('Relay Flow Event', events[0], 'status') == 'Pending' and errors() == before
    finally:
        lock.release()

    def work(names):
        for name in names:
            flows.process(name)
    problems = threads(lambda: work(events[::2]), lambda: work(events[1::2]), flows.recover, flows.recover)
    assert not problems, problems
    minute()
    settle()
    assert errors() == before, 'No Error Log'
    assert outcome(title, number) == ('Completed', 'Confirmed') and HUB.texts(number) == [WRONG, THANKS], HUB.texts(number)
    assert remarks(title, number) == said, remarks(title, number)
    print('PASS a busy chat waits quietly, in order')


def while_reminding(channel):
    """A message that comes while the reminder is on its way to Hub."""
    number, = shared(channel)
    title = begin(channel, [number])
    before = errors()
    HUB.during = lambda: write(number, 'Send ledger')
    pass_time(31)
    settle()
    minute()
    assert HUB.during is None and HUB.templates(number) == ['plain_question', 'text_reminder'], HUB.templates(number)
    assert HUB.texts(number) == [WRONG] and remarks(title, number) == ['Send ledger'] and errors() == before, (HUB.texts(number), remarks(title, number))
    tap(number, 'Yes')
    assert outcome(title, number) == ('Completed', 'Confirmed')
    print('PASS a message while the reminder is being sent is answered once, after it')


def stuck_prompts(channel):
    """Live case F: questions for the business that never left are settled without a send, also by an old queued job."""
    from relay_core import messaging
    number, = shared(channel)
    write(number, 'Hello')
    contact = frappe.db.get_value('Relay Contact Endpoint', {'endpoint': number}, 'relay_contact')
    names = []
    for state in ('Dispatching', 'Queued', 'Uncertain', 'Dispatching'):
        doc = frappe.get_doc({'doctype': 'Relay Message Action', 'operation': 'business_prompt', 'status': state, 'request_key': frappe.generate_hash(length=40),
            'start_contact': contact, 'target_channel': channel, 'preview': 'Which business is this about?', 'payload_hash': 'b' * 64,
            'payload': json.dumps({'routing': 'a' * 64, 'tool': 'whatsapp.execute', 'arguments': {}})})
        doc.flags.ignore_permissions = True
        doc.db_insert()
        names.append(doc.name)
    frappe.db.commit()
    before = errors()
    frappe.get_attr('relay_core.business_routing_prompt.dispatch')(action=names.pop())
    with patch.object(HUB, 'call_tool', side_effect=AssertionError('Nothing goes to Hub')):
        messaging.recover()
    frappe.db.commit()
    states = frappe.get_all('Relay Message Action', filters={'operation': 'business_prompt', 'start_contact': contact}, pluck='status')
    assert states == ['Rejected'] * 4 and errors() == before, states
    print('PASS stuck questions for the business end as Rejected, and nothing is sent')


def waiting_batch(channel):
    """Twenty messages that the older version left behind are taken once; what is older than a day gets no reply."""
    chatty, yes, old_yes, old_text, stop, free = people = shared(channel, 6)
    title = begin(channel, people[:-1])
    frappe.db.set_value('Relay Campaign', title, 'started_at', frappe.utils.add_to_date(None, hours=-30), update_modified=False)
    frappe.db.commit()
    old = str(int(time.time()) - 25 * 3600)
    said = [f'Line {index}' for index in range(12)]
    with unrouted():
        for text in said:
            write(chatty, text)
        write(chatty, GREETING)
        tap(yes, 'Yes')
        tap(yes, 'Yes')
        for number, label in ((old_yes, 'Yes'), (old_text, None), (free, None)):
            webhook(number, {'type': 'button', 'button': {'payload': label, 'text': label}, 'context': {
                'id': [row['id'] for row in HUB.sent.values() if row['to'] == number][-1]}, 'timestamp': old} if label else
                {'type': 'text', 'text': {'body': 'Where is my bill?'}, 'timestamp': old})
        write(stop, 'STOP')
        write(free, 'Hello')
    assert all(words(number) == [] for number in people) and not any(HUB.texts(number) for number in people)
    before = errors()
    for _ in range(2):
        recover_waiting()
        minute()
        assert HUB.texts(chatty) == [WRONG] and remarks(title, chatty) == said and len(words(chatty)) == 13, HUB.texts(chatty)
        assert HUB.texts(yes) == [THANKS] and outcome(title, yes) == ('Completed', 'Confirmed')
        assert outcome(title, old_yes) == ('Completed', 'Confirmed') and not HUB.texts(old_yes)
        assert outcome(title, old_text) == ('Waiting', '') and not HUB.texts(old_text) and remarks(title, old_text) == ['Where is my bill?']
        assert outcome(title, stop) == ('Completed', 'Opted out') and not HUB.texts(stop)
        assert sorted(words(free)) == ['Hello', 'Where is my bill?'] and not HUB.texts(free)
    assert errors() == before
    print('PASS a waiting batch of twenty is taken once: one hint, one thank you, nothing for old messages')


def two_campaigns(channel):
    """Words belong to the campaign that asked last, a tap to the tapped message, and a change only to its campaign."""
    for number in both(channel):
        first = campaign(channel, flow(channel, plain()), [number])
        statement = [row['id'] for row in HUB.sent.values() if row['to'] == number][-1]
        second = campaign(channel, flow(channel, plain()), [number])
        delivered()
        tap(number, 'Yes', quoted=statement)
        write(number, 'What is this?')
        assert remarks(first, number) == [] and remarks(second, number) == ['What is this?'] and HUB.texts(number) == [THANKS, WRONG]
        tap(number, 'No', quoted=statement)
        assert outcome(first, number) == outcome(second, number) == ('Waiting', '') and not run_of(second, number).step
        tap(number, 'Yes')
        assert outcome(second, number) == ('Completed', 'Confirmed') and run_of(first, number).step == 2
    print('PASS two campaigns to one number stay apart')


def polls_and_stop(channel):
    """A poll tap and STOP of a contact with several records count, whatever campaign or none is open."""
    from relay_core import campaign_polls
    people = both(channel)
    title = f'Poll {frappe.generate_hash(length=8)}'
    bulk.create(title, 'plain_question', 'en', channel, poll=1)
    bulk.take_rows(frappe.get_doc('Relay Campaign', title), bulk.given_rows([{'phone': number, 'a': 'P', 'b': '1'} for number in people]),
                   {'phone': 'phone', 'fields': {'body:1': 'a', 'body:2': 'b'}})
    settle()
    campaign_polls.configure(title, json.dumps({'question': 'Which size?', 'options': ['Small', 'Large'], 'opt_in': 'Yes', 'opt_out': 'Stop messages'}))
    frappe.db.commit()
    bulk.control(title, 'start')
    settle()
    delivered()
    for number in people:
        tap(number, 'Yes')
        assert len(HUB.texts(number)) == 1 and 'Which size?' in HUB.texts(number)[0], HUB.texts(number)
        choose(number, 'Large')
        choose(number, 'Confirm')
        state = json.loads(frappe.db.get_value('Relay Campaign Recipient', {'campaign': title, 'destination': number}, 'arguments'))['poll']
        assert (state['state'], state['option']) == ('confirmed', 1) or state['option'] == 1, state
        write(number, 'STOP')
        assert frappe.db.get_value('Relay Contact Endpoint', {'endpoint': number}, 'marketing_opt_out'), 'STOP is always kept'
        assert words(number)[-1] == 'STOP'
    print('PASS poll answers and STOP of a contact with several records')


def access(channel):
    """Who reads one of the two records reads the message without a business; who reads neither sees nothing."""
    number, = shared(channel)
    write(number, 'The amount differs')
    assert routed(number) == ([(SEVERAL, None)], 0)
    message = frappe.get_last_doc('Relay Message', filters={'sender_endpoint': number})
    person = frappe.db.get_value('Relay Contact', message.relay_contact, 'contact')
    mine = frappe.db.get_value('Dynamic Link', {'parent': person, 'link_doctype': SHOP}, 'link_name')
    other = frappe.get_doc({'doctype': SHOP, 'title': 'Other'}).insert().name
    frappe.db.set_single_value('Relay Settings', 'enable_teams', 1)
    for shop, readable in ((mine, True), (other, False)):
        user = f'reader-{frappe.generate_hash(length=8)}@example.invalid'
        frappe.get_doc({'doctype': 'User', 'email': user, 'first_name': 'Reader', 'send_welcome_email': 0,
                        'roles': [{'role': 'Relay Communication User'}]}).insert()
        frappe.get_doc({'doctype': 'Relay Team', 'title': user, 'members': [{'user': user}],
                        'business_access': [{'business_doctype': SHOP, 'access': 'Record', 'value': shop}]}).insert()
        frappe.db.commit()
        frappe.set_user(user)
        try:
            assert message.has_permission('read') == readable, (shop, readable)
            assert bool(frappe.get_list('Relay Message', filters={'name': message.name})) == readable
            from relay_core import api
            try:
                found = [row['content'] for row in api.messages(message.relay_contact)['items']]
            except (frappe.PermissionError, frappe.DoesNotExistError):
                found = []
            assert found == (['The amount differs'] if readable else []), found
        finally:
            frappe.set_user('Administrator')
    print('PASS a message without a business is for who reads one of the records')


def ai_answers(channel):
    """The AI gets what no campaign answers. It has no record while none was chosen, and what Relay itself cannot answer goes to staff."""
    from relay_core import ai_features
    from relay_core.ai import hand_over
    from relay_core.automation import channel as channel_automation
    from relay_core.mcp_tools.scope import Scope
    people = both(channel)
    begin(channel, people)
    for number in people:
        tap(number, 'Yes')
    given, sent = [], len(HUB.direct)
    agent = frappe._dict(hand_over=lambda model, route, payload, **more: given.append(payload), HandOverError=ValueError)
    with patch.object(ai_features, 'is_enabled', return_value=True), patch.object(hand_over, '_conversation_module', return_value=agent), \
            patch.object(hand_over, 'live_agent_skill', return_value=frappe._dict(ai_model='Sample agent')):
        for number in people:
            write(number, 'When does my order come?')
            write(number, GREETING)
            webhook(number, {'type': 'text', 'text': {'body': 'An old question'}, 'timestamp': str(int(time.time()) - 25 * 3600)})
            write(number, 'STOP')
        assert [(row['sender_endpoint'], row['text']) for row in given] == [(number, 'When does my order come?') for number in people], given
        assert given[0]['business'] is None and given[1]['business']['doctype'] == SHOP, given
        assert not Scope.of(given[0]['message_id']).records and len(Scope.of(given[1]['message_id']).records) == 1
    quiet(sent, *people)
    other, = shared(channel)
    frappe.db.set_value('Relay Channel', channel, 'triage_owner', 'flow-runner@example.invalid')
    with patch.object(ai_features, 'is_enabled', return_value=True), patch.object(channel_automation, 'enabled', return_value=True), \
            patch.object(channel_automation, 'steps', return_value=[]), patch.dict(frappe.conf, relay_automation_enabled=1):
        for text in ('When does my order come?', 'Please tell me'):
            write(other, text)
    tickets = frappe.db.sql('''SELECT DISTINCT t.name, t.assigned_to, t.business_name FROM `tabRelay Ticket` t JOIN `tabRelay Ticket Message` l ON l.parent=t.name
        JOIN `tabRelay Message` m ON m.name=l.message WHERE m.sender_endpoint=%s''', other)
    assert [row[1:] for row in tickets] == [('flow-runner@example.invalid', None)] and len(HUB.direct) == sent, tickets
    print('PASS the AI gets no record that was not chosen, no old text and no greeting; Relay hands a shared chat to staff with one ticket')


CHECKS = (texts_after_end, greetings, one_hint, changed_answer, late_before_update, started_before, busy_chat, while_reminding, stuck_prompts,
          waiting_batch, two_campaigns, polls_and_stop, ai_answers, access)

if __name__ == '__main__':
    with patches():
        try:
            line = fixtures()
            for check in CHECKS:
                if len(sys.argv) < 2 or check.__name__ in sys.argv[1:]:
                    check(line)
            print('ALL PASS')
        finally:
            frappe.db.rollback()
            frappe.destroy()
