"""Bulk campaigns on channels with the feature bulk_campaigns. Creating never sends; start, schedule, resume and retry need confirm."""
from relay_core.mcp_tools.registry import CONFIRM, CURSOR, NAME_FIELD, PAGE_LIMIT, PAGING, READ, SEND, WRITE, ToolError, obj, tool
from relay_core.mcp_tools.send import CHANNEL

ROWS = {'type': 'array', 'items': {'type': 'object'}, 'minItems': 1, 'maxItems': 5000,
        'description': 'One object per recipient: column -> value, with a phone column and the template fields, such as '
                       '[{"phone": "919000000001", "1": "Asha Traders", "2": "12,400"}]. A header image, video or document: a column '
                       'header_media with an https link.'}
BUTTONS = {'type': 'object', 'description': 'What each quick reply button of the template does: button text -> id of a step of the '
                                            'flow, or "STOP" to opt the number out, such as {"Yes": "confirmed", "No": "reason"}. '
                                            'Every button needs a line; flows_read shows the steps.'}
FLOW = {'type': 'string', 'minLength': 1, 'maxLength': 140, 'description': 'An enabled flow of this channel that starts from a campaign (flows_read: campaign true).'}
FLOW_ACTIONS = ('pause', 'resume', 'close')
RECIPIENT_STATUS = {'type': 'string', 'enum': ['Pending', 'Skipped', 'Queued', 'Sent', 'Delivered', 'Read', 'Failed', 'Uncertain',
                                               'Cancelled']}
ACTIONS = ('start', 'schedule', 'unschedule', 'pause', 'resume', 'cancel')
CONFIRMED = ('start', 'schedule', 'resume')
COUNTED = ('start', 'schedule')


@tool('campaigns_list', READ, obj({'query': {'type': 'string', 'maxLength': 140}, 'after': CURSOR,
                                   'status': {'type': 'string', 'enum': ['Draft', 'Scheduled', 'Running', 'Paused', 'Cancelling',
                                                                         'Completed', 'Cancelled']},
                                   'limit': PAGE_LIMIT}), {
    'summary': 'List campaigns with status and counts. Communication managers only. ' + PAGING,
    'use_when': 'finding a campaign by title or status.',
    'avoid_when': 'you know the campaign name; use campaigns_read.',
    'returns': '{items: [{name, title, status, template_name, total_count, sent_count, replied_count, '
               'flow_state: Open or Paused while its message flow waits for answers, also when Completed}], next, '
               'total: campaigns that match on all pages}.',
    'errors': '"Not permitted" for users without the manager role.'})
def campaigns_list(query='', after=None, status=None, limit=30):
    from relay_core.campaigns import directory
    return directory(after=after, query=query, status=status, limit=limit, with_total=1)


@tool('campaigns_read', READ, obj({'name': NAME_FIELD, 'after': {'type': 'integer', 'minimum': 0}, 'status': RECIPIENT_STATUS}, ('name',)), {
    'summary': "Read one campaign's status, counts, issues and a page of 50 recipients.",
    'use_when': 'following a running campaign or checking its results.',
    'avoid_when': 'you are about to start it; use campaigns_validate.',
    'returns': '{name, status, counts: {total, skipped, queued, sent, delivered, read, failed, replied}, issues, recipients, next}. '
               'A message flow campaign also has flow: {title, mapping, state, outcomes: [{outcome, count}], questions: [{variable, label, answers: '
               '[{answer, count}]}], reminders}.',
    'errors': '"Not found" for an unknown name; "This is not a WhatsApp bulk campaign".'})
def campaigns_read(name, after=None, status=None):
    from relay_core.bulk_campaigns import read
    return read(name, after=after, status=status)


@tool('campaigns_create', WRITE, obj({'title': {'type': 'string', 'minLength': 3, 'maxLength': 100}, 'channel': CHANNEL, 'rows': ROWS,
                                      'template_name': NAME_FIELD, 'language': NAME_FIELD,
                                      'message': {'type': 'object', 'description': 'Instead of a template: {kind: text, body} or '
                                                  '{kind: photo|video|document, caption?}, such as {"kind": "text", "body": '
                                                  '"Our shop is closed on Friday."}; text and media reach only numbers that '
                                                  'wrote inside the reply window of the channel.'},
                                      'mapping': {'type': 'object', 'description': 'Optional {phone: column, fields: {template '
                                                  'field: column}, fixed: {field: value}}, such as {"phone": "Mobile", '
                                                  '"fields": {"body:1": "Shop"}, "fixed": {"body:2": "31 December"}}. Without it the phone column is found '
                                                  'by name (phone, mobile, whatsapp, number) and template values by column name '
                                                  'or left to right.'}, 'reply_window_hours': {'type': 'integer', 'minimum': 1, 'maximum': 720, 'description':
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
              '"Choose what each button of the template does" lists the buttons.'}, once=True)
def campaigns_create(title, channel, rows, template_name=None, language=None, message=None, mapping=None, reply_window_hours=72,
                     flow=None, buttons=None, request_key=None):
    import frappe
    from relay_core.bulk_campaigns import create_with_rows
    if buttons and not flow:
        raise ToolError('buttons needs flow: the flow that the buttons lead into')
    try:
        return create_with_rows(title, rows, message=message, template_name=template_name, language=language, mapping=mapping,
                                start=0, channel=channel, reply_window_hours=reply_window_hours,
                                **({'flow': flow, 'buttons': buttons or {}} if flow else {}))
    except frappe.QueryDeadlockError:  # The same title was created at this moment; the database takes only the first.
        frappe.db.rollback()
        if not frappe.db.exists('Relay Campaign', title.strip()):
            raise
        raise ToolError('A campaign with this title already exists: it was created at this moment. Read it with campaigns_read') from None


@tool('campaigns_set_flow', WRITE, obj({'name': NAME_FIELD, 'flow': FLOW, 'buttons': BUTTONS}, ('name', 'flow', 'buttons')), {
    'summary': 'Choose another flow, or other buttons, for a Draft message flow campaign. It keeps the version that is published now. It never sends.',
    'use_when': 'the flow was changed and published after the campaign was created, or a button should lead elsewhere.',
    'avoid_when': 'the campaign was created without a flow; create a new one with campaigns_create.',
    'returns': 'the campaign as campaigns_read returns it.',
    'errors': '"This is not a message flow campaign"; "Campaign is Running"; "Choose what each button of the template does".'})
def campaigns_set_flow(name, flow, buttons):
    from relay_core.campaign_flows import configure
    return configure(name, flow, buttons)


@tool('campaigns_answers', READ, obj({'name': NAME_FIELD, 'after': {'type': 'integer', 'minimum': 0},
                                      'outcome': {'type': 'string', 'maxLength': 80, 'description': 'Only people with this result, such '
                                                  'as "Accepted by silence", "Waiting", "Not delivered", "Reminder not sent" or "Not sent".'},
                                      'variable': {'type': 'string', 'maxLength': 40, 'description': 'The question an answer belongs to; '
                                                   'use it together with answer.'},
                                      'answer': {'type': 'string', 'maxLength': 1000, 'description': 'Only people who gave this answer to the question.'},
                                      'query': {'type': 'string', 'maxLength': 140, 'description': 'Part of a name or number.'},
                                      'late': {'type': 'boolean', 'description': 'true: only people who answered after the end, differently from their result.'}}, ('name',)), {
    'summary': 'Read who answered what in a message flow campaign: a page of 50 people with result, answers and times, and the reason.',
    'use_when': 'the user asks who confirmed, who said no and why, who stayed silent, or who objected after the end (late).',
    'avoid_when': 'you only need the numbers; campaigns_read gives the count per result and per answer in flow.',
    'returns': '{name, questions: [{variable, label}], columns: {name of a value: its column in the sheet}, items: [{person, destination, outcome, answers: {variable: {text, at}}, '
               'reminders: sent, reminders_refused: not sent, reason: why it stopped or what failed, ended_at, late_answer, contact: id of the chat if there is one, values: what the row filled into the message, '
               'delivery: status of the message, document: name of its file}], next}. Call again with after = next until it is null.',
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
    'needs_flow': 'Choose what each button does with campaigns_set_flow, then call campaigns_validate again.',
    'ready': 'The check is finished. Show the user recipients, skipped and issues before you start.',
    'started': 'This campaign is {status}. Use campaigns_read to follow it.'}


def check_state(campaign, recipients) -> str:
    """Where the check of the rows stands; only ready may be started."""
    if campaign['status'] == 'Importing':
        return 'checking'
    if campaign['status'] not in ('Draft', 'Scheduled'):
        return 'started'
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
    'returns': '{name, status, state: checking|not_checked|failed|nobody|needs_flow|ready|started, message: what it means, ready, '
               'recipients: rows that will be sent (pass as expected_recipients), skipped, issues, error_rows, window}.',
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
            'message': CHECK_STATES[state].format(error=campaign['last_error'], status=campaign['status']),
            'recipients': recipients, 'skipped': counts['skipped'],
            'ready': bool(campaign['validated'] and recipients and not campaign['last_error'] and state != 'needs_flow'),
            'issues': campaign['issues'], 'error_rows': campaign['error_rows'], 'window': open_window,
            'last_error': campaign['last_error']}


@tool('campaigns_control', SEND, obj({'name': NAME_FIELD, 'action': {'type': 'string', 'enum': list(ACTIONS)},
                                      'scheduled_at': {'type': 'string', 'maxLength': 40, 'description': 'For schedule: start time as '
                                                       'YYYY-MM-DD HH:MM:SS in the time zone of the site (time_zone in campaigns_read), '
                                                       'such as 2027-02-01 10:30:00. Without an offset such as Z or +05:30.'}, 'confirm': CONFIRM,
                                      'expected_recipients': {'type': 'integer', 'minimum': 1}}, ('name', 'action')), {
    'summary': 'Start, schedule, unschedule, pause, resume or cancel a campaign. Start and schedule send to real people.',
    'use_when': 'the user agreed to the count from campaigns_validate. start/schedule need confirm: true and '
                'expected_recipients; resume needs confirm: true.',
    'avoid_when': 'you have not run campaigns_validate just before.',
    'returns': 'the campaign as campaigns_read returns it.',
    'errors': '"Pass expected_recipients" when it is missing; "Recipient count changed" when it differs; "Campaign is <status>" for a wrong transition; '
              '"Relay is still checking the rows"; "Validate recipients before sending".'})
def campaigns_control(name, action, scheduled_at=None, confirm=None, expected_recipients=None):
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
    return control(name, action, scheduled_at=scheduled_at)


@tool('campaigns_retry_failed', SEND, obj({'name': NAME_FIELD, 'confirm': CONFIRM}, ('name', 'confirm')), {
    'summary': 'Send the failed rows of a Completed campaign again. A repeat call changes nothing.',
    'use_when': 'campaigns_read shows failed rows and the user wants them sent again.',
    'avoid_when': 'the campaign is still running.',
    'returns': 'the campaign as campaigns_read returns it.',
    'errors': '"arguments.confirm must be true".'})
def campaigns_retry_failed(name, confirm):
    from relay_core.bulk_campaigns import retry_failed
    return retry_failed(name)
