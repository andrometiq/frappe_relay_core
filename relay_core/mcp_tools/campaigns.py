"""Bulk campaigns on channels with the feature bulk_campaigns. Creating never sends; start, schedule, resume and retry need confirm."""
from relay_core.mcp_tools.registry import CONFIRM, CURSOR, NAME_FIELD, PAGE_LIMIT, PAGING, READ, SEND, WRITE, ToolError, obj, tool
from relay_core.mcp_tools.send import CHANNEL

ROWS = {'type': 'array', 'items': {'type': 'object'}, 'minItems': 1, 'maxItems': 5000,
        'description': 'One object per recipient: column -> value, with a phone column and the template fields, such as '
                       '[{"phone": "919000000001", "1": "Asha Traders", "2": "12,400"}]. A header image, video or document: a column '
                       'header_media with an https link.'}
BUTTONS = {'type': 'object', 'description': 'What each quick reply button of the template does: button text -> id of a step of the '
                                            'flow, or "STOP" to opt the number out, such as {"Yes": "confirmed", "No": "reason"}. '
                                            'Every button needs a line; flows_read shows the steps. Leave it out: the buttons lead where '
                                            'the flow says.'}
FLOW = {'type': 'string', 'minLength': 1, 'maxLength': 140, 'description': 'A flow that is on and was made for this template (flows_for_template lists them).'}
MESSAGE = {'type': 'object', 'description': 'Instead of a template: {kind: text, body} or {kind: photo|video|document, caption?}, such as {"kind": "text", "body": '
                                            '"Our shop is closed on Friday."}; text and media reach only numbers that wrote inside the reply window of the channel.'}
MAPPING = {'type': 'object', 'description': 'Optional {phone: column, fields: {template field: column}, fixed: {field: value}}, such as {"phone": "Mobile", '
                                            '"fields": {"body:1": "Shop"}, "fixed": {"body:2": "31 December"}}. Without it the phone column is found '
                                            'by name (phone, mobile, whatsapp, number) and template values by column name or left to right.'}
ROW = {'type': 'integer', 'minimum': 1, 'description': 'The person: sheet_row of campaigns_attention or campaigns_answers.'}
FLOW_ACTIONS = ('pause', 'resume', 'close')
RECIPIENT_STATUS = {'type': 'string', 'enum': ['Pending', 'Skipped', 'Queued', 'Sent', 'Delivered', 'Read', 'Failed', 'Uncertain',
                                               'Cancelled']}
ACTIONS = ('start', 'schedule', 'unschedule', 'pause', 'resume', 'cancel')
CONFIRMED = ('start', 'schedule', 'resume')
COUNTED = ('start', 'schedule')


@tool('campaigns_list', READ, obj({'query': {'type': 'string', 'maxLength': 140}, 'after': CURSOR,
                                   'status': {'type': 'string', 'enum': ['Draft', 'Scheduled', 'Running', 'Paused', 'Cancelling',
                                                                         'Completed', 'Cancelled']},
                                   'limit': PAGE_LIMIT, 'sort': {'type': 'string', 'enum': ['name', 'newest'], 'description': 'newest: the last sent or made '
                                   'first, with sent_at and now. Keep the same sort and query for the next page. Without it: by name.'}}), {
    'summary': 'List campaigns with status and counts. Communication managers only. ' + PAGING,
    'use_when': 'finding a campaign by title or status.',
    'avoid_when': 'you know the campaign name; use campaigns_read.',
    'returns': '{items: [{name, title, status, template_name, total_count, sent_count, replied_count, '
               'flow_state: Open or Paused while its message flow waits for answers, also when Completed, attention_count: people who need somebody, '
               'now with sort newest: {state, count}}], next, '
               'total: campaigns that match on all pages}.',
    'errors': '"Not permitted" for users without the manager role.'})
def campaigns_list(query='', after=None, status=None, limit=30, sort=None):
    from relay_core.campaigns import directory
    return directory(after=after, query=query, status=status, limit=limit, with_total=1, **({'sort': sort} if sort else {}))


@tool('campaigns_read', READ, obj({'name': NAME_FIELD, 'after': {'type': 'integer', 'minimum': 0}, 'status': RECIPIENT_STATUS}, ('name',)), {
    'summary': "Read one campaign's status, counts, issues and a page of 50 recipients.",
    'use_when': 'following a running campaign or checking its results.',
    'avoid_when': 'you are about to start it; use campaigns_validate.',
    'returns': '{name, status, counts: {total, skipped, queued, sent, delivered, read, failed, replied}, issues, recipients, next}. '
               'A message flow campaign also has flow: {title, mapping, state, outcomes: [{outcome, count}], questions: [{variable, label, answers: '
               '[{answer, count}]}], reminders, attention: people who need somebody, next: what is still open after the message was changed}. '
               'again: {failed, waiting}: whom campaigns_send_again can reach.',
    'errors': '"Not found" for an unknown name; "This is not a WhatsApp bulk campaign".'})
def campaigns_read(name, after=None, status=None):
    from relay_core.bulk_campaigns import read
    return read(name, after=after, status=status)


@tool('campaigns_create', WRITE, obj({'title': {'type': 'string', 'minLength': 3, 'maxLength': 100}, 'channel': CHANNEL, 'rows': ROWS,
                                      'template_name': NAME_FIELD, 'language': NAME_FIELD,
                                      'message': MESSAGE, 'mapping': MAPPING, 'reply_window_hours': {'type': 'integer', 'minimum': 1, 'maximum': 720, 'description':
                                                  'How long after the start a message counts as a reply in the campaign counts, 72 without it. It does not end a '
                                                  'flow: with a flow it grows by itself to the longest time the flow waits.'},
                                      'flow': FLOW, 'buttons': BUTTONS},
                                     ('title', 'channel', 'rows')), {
    'summary': 'Create a Draft campaign from up to 5000 rows with an approved template (or a text/media message). It never sends. '
               'The channel needs the feature bulk_campaigns (channels_list); today that is WhatsApp. With flow and buttons, each '
               'tap on a button of the template leads into the flow (feature campaign_flows).',
    'use_when': 'the user wants to message many numbers.',
    'avoid_when': 'you message one person; use chat_send_template.',
    'returns': 'the campaign as campaigns_read returns it, status Draft. Its name is the title. Counts fill in a moment later; '
               'use campaigns_validate for the recipient count.',
    'errors': '"A campaign with this title already exists"; "Template is not approved"; mapping problems name the column; '
              '"Choose what each button of the template does" lists the buttons; "The flow ... belongs to the message ..." when it was made for '
              'another template.'}, once=True)
def campaigns_create(title, channel, rows, template_name=None, language=None, message=None, mapping=None, reply_window_hours=72,
                     flow=None, buttons=None, request_key=None):
    import frappe
    from relay_core.bulk_campaigns import create_with_rows
    if buttons and not flow:
        raise ToolError('buttons needs flow: the flow that the buttons lead into')
    try:
        return create_with_rows(title, rows, message=message, template_name=template_name, language=language, mapping=mapping,
                                start=0, channel=channel, reply_window_hours=reply_window_hours,
                                **({'flow': flow, 'buttons': buttons or None} if flow else {}))
    except frappe.QueryDeadlockError:  # The same title was created at this moment; the database takes only the first.
        frappe.db.rollback()
        if not frappe.db.exists('Relay Campaign', title.strip()):
            raise
        raise ToolError('A campaign with this title already exists: it was created at this moment. Read it with campaigns_read') from None


@tool('campaigns_set_flow', WRITE, obj({'name': NAME_FIELD, 'flow': {**FLOW, 'minLength': 0, 'description': FLOW['description'] + ' "" takes the '
                                         'flow away: the campaign only sends.'}, 'buttons': BUTTONS}, ('name', 'flow')), {
    'summary': 'Choose the flow of a Draft campaign, or other buttons for it. It keeps the version that is published now. It never sends.',
    'use_when': 'the flow was changed and published after the campaign was created, a button should lead elsewhere, or a campaign that only sends '
                'should collect answers.',
    'avoid_when': 'the flow itself has to change; use flows_turn_on with campaign.',
    'returns': 'the campaign as campaigns_read returns it.',
    'errors': '"A message flow campaign needs a template with a quick reply button"; "Campaign is Running"; "The flow ... belongs to the message ..."; '
              '"Choose what each button of the template does".'})
def campaigns_set_flow(name, flow, buttons=None):
    from relay_core.campaign_flows import configure
    return configure(name, flow, buttons)


@tool('campaigns_change', WRITE, obj({'name': NAME_FIELD, 'title': {'type': 'string', 'minLength': 3, 'maxLength': 100}, 'template_name': NAME_FIELD,
                                      'language': NAME_FIELD, 'message': MESSAGE, 'reply_window_hours': {'type': 'integer', 'minimum': 1, 'maximum': 720}},
                                     ('name',)), {
    'summary': 'Change the title or the message of a Draft campaign. Answers and customers stay where they fit. It never sends.',
    'use_when': 'the user wants another name or template, or the template was changed at WhatsApp: pass the same template_name and language again.',
    'avoid_when': 'the campaign is scheduled; unschedule it first with campaigns_control.',
    'returns': 'the campaign as campaigns_read returns it, and changed: {title, template, flow: kept|usual|choose|removed, customers: kept|checking|needed, '
               'example: {person, text}}. choose: some buttons have no next step; flow.next has the values for flows_turn_on. needed: pass the '
               'customers again with campaigns_set_rows. Show the user the example, and run campaigns_validate again: the earlier count no longer holds.',
    'errors': '"Campaign is Running"; "A campaign with this title already exists"; "Template is not approved".'})
def campaigns_change(name, title=None, template_name=None, language=None, message=None, reply_window_hours=None):
    from relay_core.campaign_drafts import change
    if not (title or template_name or message or reply_window_hours):
        raise ToolError('Pass what to change: title, template_name with language, message or reply_window_hours')
    if template_name and message:
        raise ToolError('Pass either template_name or message')
    return change(name, title=title, template_name=template_name, language=language, message=message, reply_window_hours=reply_window_hours)


@tool('campaigns_set_rows', WRITE, obj({'name': NAME_FIELD, 'rows': ROWS, 'mapping': MAPPING}, ('name', 'rows')), {
    'summary': 'Replace all customers of a Draft campaign with up to 5000 new rows. It never sends.',
    'use_when': 'the list was wrong, or campaigns_change says customers: needed.',
    'avoid_when': 'you only add people; use campaigns_append.',
    'returns': 'the campaign as campaigns_read returns it. Run campaigns_validate again.',
    'errors': '"Campaign is Running"; mapping problems name the column.'})
def campaigns_set_rows(name, rows, mapping=None):
    from relay_core.campaign_drafts import set_rows
    return set_rows(name, rows, mapping=mapping)


@tool('campaigns_attention', READ, obj({'name': NAME_FIELD, 'group': {'type': 'string', 'maxLength': 80, 'description': 'One reason, to read its next page.'},
                                        'after': {'type': 'integer', 'minimum': 0}}, ('name',)), {
    'summary': 'Read who needs somebody in a message flow campaign, by reason: 50 people of each, such as not confirmed, answered late or not delivered.',
    'use_when': 'the user asks what is left to do after a campaign. Settle them one by one, then campaigns_done.',
    'avoid_when': 'you want everybody and every answer; use campaigns_answers.',
    'returns': '{total, groups: [{name, kind: result|late|undelivered, count, next, items: [{sheet_row, person, destination, outcome, note: the last answer or the '
               'reason, said: [{question, text, at}], late_answer, wrote: the newest words that need somebody, remarks: [{message, text, at}], changes: [{at, from, to}], contact: id of the chat, ticket: {name, subject, status}|null, done, again: yes|ask|no, again_note}]}]}. '
               'Next page: the same group with after = next.',
    'errors': '"Not found"; "This campaign has no message flow".'})
def campaigns_attention(name, group=None, after=0):
    from relay_core.campaign_attention import people
    return people(name, group=group, after=after)


@tool('campaigns_done', WRITE, obj({'name': NAME_FIELD, 'row': ROW, 'done': {'type': 'boolean', 'description': 'false takes it back.'}}, ('name', 'row')), {
    'summary': 'Mark what one person answered in a message flow campaign as settled, or take that back. The person gets no message.',
    'use_when': 'the user says that this person is settled.',
    'avoid_when': 'nobody looked at the answer yet.',
    'returns': '{person, total: people who still need somebody}. A newer answer brings the person back by itself.',
    'errors': '"This person is not in the campaign"; "This campaign was not sent yet".'})
def campaigns_done(name, row, done=True):
    from relay_core.campaign_attention import done as settle
    return settle(name, row, done=int(done))


@tool('campaigns_make_ticket', WRITE, obj({'name': NAME_FIELD, 'row': ROW, 'subject': {'type': 'string', 'maxLength': 140}}, ('name', 'row')), {
    'summary': 'Make a ticket from what one person answered in a message flow campaign. The person gets no message.',
    'use_when': 'the answer needs work, such as a wrong balance.',
    'avoid_when': 'campaigns_attention shows a ticket for this person already.',
    'returns': '{ticket: {name, subject, status}, made}. made false: it was there already; a repeat never makes a second one.',
    'errors': '"There is no chat with this person yet, so a ticket has nothing to belong to"; "This person is not in the campaign".'})
def campaigns_make_ticket(name, row, subject=None):
    from relay_core.campaign_attention import make_ticket
    return make_ticket(name, row, subject=subject)


@tool('campaigns_send_again', SEND, obj({'name': NAME_FIELD, 'row': ROW, 'expected_recipients': {'type': 'integer', 'minimum': 1, 'description': 'How many people '
                                         'get it: again.failed of campaigns_read, or 1 with row.'},
                                         'sure': {'type': 'boolean', 'description': 'With row, for again: ask: the first message may still arrive and the '
                                                  'user accepts that this person may get it twice.'}, 'confirm': CONFIRM}, ('name', 'expected_recipients', 'confirm')), {
    'summary': 'Send the message of a started campaign again: to one person (row), or to everybody whose message failed. Never to somebody who got it.',
    'use_when': 'the user agreed to send it again to exactly this many people.',
    'avoid_when': 'the person answered already; write in the chat with the contact of the row.',
    'returns': '{sent: how many, campaign}. A repeat sends nothing.',
    'errors': '"arguments.confirm must be true"; "<n> people would get the message again now, not <m>"; "This person got the message"; '
              '"The message was sent but not delivered yet"; "This campaign was ended".'})
def campaigns_send_again(name, expected_recipients, confirm, row=None, sure=False):
    from relay_core.campaign_again import send
    if sure and not row:
        raise ToolError('sure needs row: a message that may still arrive goes again to one person at a time')
    return send(name, expected_recipients, row=row, sure=int(sure))


@tool('campaigns_answers', READ, obj({'name': NAME_FIELD, 'after': {'type': 'integer', 'minimum': 0},
                                      'outcome': {'type': 'string', 'maxLength': 80, 'description': 'Only people with this result, such '
                                                  'as "Accepted by silence", "Waiting", "Not delivered", "Reminder not sent" or "Not sent" (the sending was stopped before).'},
                                      'variable': {'type': 'string', 'maxLength': 40, 'description': 'The question an answer belongs to; '
                                                   'use it together with answer.'},
                                      'answer': {'type': 'string', 'maxLength': 1000, 'description': 'Only people who gave this answer to the question.'},
                                      'query': {'type': 'string', 'maxLength': 140, 'description': 'Part of a name or number.'},
                                      'late': {'type': 'boolean', 'description': 'true: only people who answered after the end, differently from their result.'}}, ('name',)), {
    'summary': 'Read who answered what in a message flow campaign: a page of 50 people with result, answers and times, and the reason.',
    'use_when': 'the user asks who confirmed, who said no and why, who stayed silent, or who objected after the end (late).',
    'avoid_when': 'you only need the numbers; campaigns_read gives the count per result and per answer in flow.',
    'returns': '{name, questions: [{variable, label}], columns: {name of a value: its column in the sheet}, items: [{person, destination, outcome, answers: {variable: {text, at}}, '
               'reminders: sent, reminders_refused: not sent, reason: why it stopped or what failed, ended_at, late_answer, remarks: [{message, text, at}] of what the person wrote beside the answers, changes: [{at, from, to, outcome, answers}] of a changed answer, contact: id of the chat if there is one, values: what the row filled into the message, '
               'delivery: status of the message, document: name of its file, sheet_row, attention, done, ticket, again}], next}. Call again with after = next until it is null.',
    'errors': '"Not found"; "This campaign has no message flow".'})
def campaigns_answers(name, outcome=None, variable=None, answer=None, query='', after=0, late=False):
    from relay_core.campaign_flow_report import report
    if bool(variable) != bool(answer):
        raise ToolError('Pass variable and answer together: the question and the answer given to it')
    return report(name, outcome=outcome, variable=variable, answer=answer, query=query, after=after, late=late)


@tool('campaigns_flow_control', SEND, obj({'name': NAME_FIELD, 'action': {'type': 'string', 'enum': list(FLOW_ACTIONS)}, 'confirm': CONFIRM},
                                          ('name', 'action', 'confirm')), {
    'summary': 'Pause, resume or close the flow of a started campaign. pause stops reminders and time limits, answers still '
               'count; resume sends reminders again; close ends it for everyone who has not answered and cannot be undone.',
    'use_when': 'the user asked to hold the reminders, to go on, or to end the flow.',
    'avoid_when': 'the template is still going out and you want to stop that; use campaigns_control.',
    'returns': 'the campaign as campaigns_read returns it.',
    'errors': '"arguments.confirm must be true"; "The message flow is Paused" for a wrong step; "This campaign has no running message flow".'})
def campaigns_flow_control(name, action, confirm):
    from relay_core.campaign_flows import control
    return control(name, action)


@tool('campaigns_append', WRITE, obj({'name': NAME_FIELD, 'rows': ROWS}, ('name', 'rows')), {
    'summary': 'Add up to 5000 more rows to a Draft campaign made with campaigns_create.',
    'use_when': 'the audience has more than 5000 rows.',
    'avoid_when': 'the campaign is not Draft.',
    'returns': 'the campaign as campaigns_read returns it.',
    'errors': '"Campaign is Running"; "A campaign supports at most <n> rows".'})
def campaigns_append(name, rows):
    from relay_core.bulk_campaigns import append_rows
    return append_rows(name, rows)


CHECK_STATES = {
    'checking': 'Relay is still checking the rows. Call campaigns_validate again in a few seconds; do not start yet.',
    'not_checked': 'No rows were checked yet. Add rows, or start the check on the campaign page, then call campaigns_validate again.',
    'failed': 'The check failed: {error}',
    'nobody': 'The check is finished and no row can be sent. issues and error_rows say why.',
    'needs_flow': '{problem} Choose what each button does with campaigns_set_flow, or flows_turn_on with campaign, then call campaigns_validate again.',
    'template': '{problem}',
    'ready': 'The check is finished. Show the user recipients, skipped and issues before you start.',
    'started': 'This campaign is {status}. Use campaigns_read to follow it.'}


def check_state(campaign, recipients) -> str:
    """Where the check of the rows stands; only ready may be started."""
    if campaign['status'] == 'Importing':
        return 'checking'
    if campaign['status'] not in ('Draft', 'Scheduled'):
        return 'started'
    if (campaign.get('ready') or {}).get('state') in ('template', 'needs_flow'):
        return campaign['ready']['state']
    if campaign['last_error']:
        return 'failed'
    if not campaign['validated']:
        return 'not_checked'
    if not recipients:
        return 'nobody'
    return 'needs_flow' if campaign.get('flow') and not campaign['flow']['mapping'] else 'ready'


@tool('campaigns_validate', READ, obj({'name': NAME_FIELD}, ('name',)), {
    'summary': 'Check a campaign before sending: how many recipients will be sent, skipped rows and their reasons, and '
               'for text or media how many numbers are inside the reply window. Large lists are checked in the background: '
               'state checking means call again in a few seconds.',
    'use_when': 'always right before campaigns_control start; show the result to the user.',
    'avoid_when': 'the campaign is already running; use campaigns_read.',
    'returns': '{name, status, state: checking|not_checked|failed|nobody|needs_flow|template|ready|started, message: what it means, ready, '
               'recipients: rows that will be sent (pass as expected_recipients), skipped, issues, error_rows, window, check: pass it on to campaigns_control}.',
    'errors': '"Not found"; "Not permitted" for non-managers.'})
def campaigns_validate(name):
    from relay_core.bulk_campaigns import read, window
    from relay_core.bulk_updates import live_counts
    campaign = read(name)
    # The stored counters follow a moment after the check; a draft is counted from its rows.
    counts = live_counts(name) if campaign['status'] in ('Draft', 'Scheduled') else campaign['counts']
    if campaign['status'] == 'Importing':
        counts = {'total': 0, 'skipped': 0}  # Rows of a running check are not a result.
    recipients = counts['total']
    state = check_state(campaign, recipients)
    open_window = window(name) if campaign['operation'] != 'templates.send' else None
    return {'name': campaign['name'], 'status': campaign['status'], 'state': state,
            'message': CHECK_STATES[state].format(error=campaign['last_error'], status=campaign['status'],
                                                  problem=(campaign.get('ready') or {}).get('message') or '').strip(),
            'recipients': recipients, 'skipped': counts['skipped'],
            'ready': bool(campaign['validated'] and recipients and not campaign['last_error'] and state not in ('needs_flow', 'template')),
            'issues': campaign['issues'], 'error_rows': campaign['error_rows'], 'window': open_window,
            'last_error': campaign['last_error'], **({'check': campaign['check']} if campaign.get('check') else {})}


@tool('campaigns_control', SEND, obj({'name': NAME_FIELD, 'action': {'type': 'string', 'enum': list(ACTIONS)},
                                      'scheduled_at': {'type': 'string', 'maxLength': 40, 'description': 'For schedule: start time as '
                                                       'YYYY-MM-DD HH:MM:SS in the time zone of the site (time_zone in campaigns_read), '
                                                       'such as 2027-02-01 10:30:00. Without an offset such as Z or +05:30.'}, 'confirm': CONFIRM,
                                      'expected_recipients': {'type': 'integer', 'minimum': 1},
                                      'check': {'type': 'string', 'maxLength': 40, 'description': 'check of campaigns_validate, for start and schedule. Needed '
                                                'after the draft was changed: what was agreed to before does not count any more.'}}, ('name', 'action')), {
    'summary': 'Start, schedule, unschedule, pause, resume or cancel a campaign. Start and schedule send to real people.',
    'use_when': 'the user agreed to the count from campaigns_validate. start/schedule need confirm: true and '
                'expected_recipients; resume needs confirm: true.',
    'avoid_when': 'you have not run campaigns_validate just before.',
    'returns': 'the campaign as campaigns_read returns it.',
    'errors': '"Pass expected_recipients" when it is missing; "Recipient count changed" when it differs; "Campaign is <status>" for a wrong transition; '
              '"Relay is still checking the rows"; "Validate recipients before sending"; "This campaign was changed after you looked at it"; '
              'a template that is paused, rejected or changed, and a flow that does not belong to it.'})
def campaigns_control(name, action, scheduled_at=None, confirm=None, expected_recipients=None, check=None):
    from relay_core.bulk_campaigns import control
    if action in CONFIRMED and confirm is not True:
        raise ToolError(f'{action} sends to real people: pass confirm: true after the user agreed')
    if action in COUNTED:
        checked = campaigns_validate(name)
        if checked['state'] not in ('ready', 'started'):
            raise ToolError(checked['message'])
        recipients = checked['recipients']
        if expected_recipients is None:
            raise ToolError(f'Pass expected_recipients: {recipients}, the count of campaigns_validate, after the user agreed to it.')
        if expected_recipients != recipients:
            raise ToolError(f'Recipient count changed: the campaign now has {recipients} recipients, not '
                            f'{expected_recipients}. Run campaigns_validate and confirm again.')
    return control(name, action, scheduled_at=scheduled_at, **({'check': check, 'expected_recipients': expected_recipients} if action in COUNTED and check else {}))


@tool('campaigns_retry_failed', SEND, obj({'name': NAME_FIELD, 'confirm': CONFIRM}, ('name', 'confirm')), {
    'summary': 'Send the failed rows of a Completed campaign again. A repeat call changes nothing.',
    'use_when': 'campaigns_read shows failed rows and the user wants them sent again.',
    'avoid_when': 'the campaign is still running, or only some people should get it: campaigns_send_again names the exact count.',
    'returns': 'the campaign as campaigns_read returns it.',
    'errors': '"arguments.confirm must be true".'})
def campaigns_retry_failed(name, confirm):
    from relay_core.bulk_campaigns import retry_failed
    return retry_failed(name)
