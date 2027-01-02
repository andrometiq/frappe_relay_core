"""Conversation flows that start from a chat or from a campaign. Communication managers only."""
from pathlib import Path

from relay_core.mcp_tools.registry import CONFIRM, CURSOR, NAME_FIELD, PAGE_LIMIT, PAGING, READ, SEND, WRITE, ToolError, obj, tool
from relay_core.mcp_tools.send import CHANNEL

ACTIONS = ('publish', 'enable', 'disable')
STEPS_GUIDE = Path(__file__).parents[1] / 'flows' / 'steps_guide.md'
STEPS = {'type': 'array', 'items': {'type': 'object'}, 'minItems': 1, 'maxItems': 100,
         'description': 'The steps in order; flows_guide explains every kind.'}
SETTINGS = {'type': 'object', 'description': 'Optional {quiet_from: "21:00", quiet_to: "08:00", late_text: "reply to an answer '
                                             'after the end", colors: {"Confirmed": "green"}, attention: {"Not confirmed": true}}: attention '
                                             'says whose answers a person has to look at. Leave it out for none.'}
VALUES = {'type': 'object', 'description': 'The flow: {title, channel, nodes: [steps], settings?, execution_user? (who it runs as; without it you, '
                                           'the signed-in user), and for a flow '
                                           'that starts from a chat command "/orders", keywords or template_button}. A flow for a campaign has none of these '
                                           'three; its first step has kind template, and template_name and language name the approved template it starts '
                                           'from: one line in choices per button. flows_guide explains the steps and has a full '
                                           'example. When you change a flow, send only the fields that change.'}
MOVES = {'type': 'array', 'maxItems': 40, 'description': 'What the made-up customer does, in order: {"answer": "Yes"} taps a button '
         'or writes, {"silence": true} waits until the next reminder or time limit. Empty shows the start.',
         'items': {'type': 'object', 'properties': {
             'answer': {'type': 'string', 'minLength': 1, 'maxLength': 1000, 'description': 'The button text or the message.'},
             'silence': {'type': 'boolean', 'const': True, 'description': 'true: nobody answers until the next reminder or limit.'}},
             'additionalProperties': False}}


@tool('flows_guide', READ, obj({'example': {'type': 'string', 'maxLength': 40, 'description': 'Name of an example to get with all its steps.'}}), {
    'summary': 'Read how the steps of a flow are written: questions, buttons, reminders, time limits, wrong answers and results.',
    'use_when': 'before you write or change a flow with flows_validate and flows_save.',
    'avoid_when': 'you already read it in this session.',
    'returns': '{guide: text, examples: [{name, title, summary}], example: {title, nodes, settings} when you named one}.',
    'errors': '"Choose one of the example flows".'})
def flows_guide(example=None):
    from relay_core.flows import examples
    return {'guide': STEPS_GUIDE.read_text(), 'examples': examples.directory(), **({'example': examples.read(example)} if example else {})}


@tool('flows_try', READ, obj({'name': NAME_FIELD, 'nodes': STEPS, 'settings': SETTINGS, 'moves': MOVES,
                              'row': {'type': 'object', 'description': 'Optional values of a campaign row, such as {"body_1": "Asha Traders"}.'},
                              'channel': {'type': 'string', 'maxLength': 140, 'description': 'With nodes: the channel whose templates the flow '
                                          'sends, so that their texts are shown. Needed only when several channels have templates; a saved flow has its own.'},
                              'template': obj({'name': NAME_FIELD, 'language': NAME_FIELD}, ('name', 'language'))}), {
    'summary': 'Play a flow with a made-up customer. Nothing is sent, saved or called.',
    'use_when': 'you want to see every message, reminder and result before publishing; try each button, silence and a wrong answer.',
    'avoid_when': 'you only want the rules checked; use flows_validate. Pass template, the campaign template you plan to send, to see its text '
                  'as the first message.',
    'returns': '{lines: [{from: flow|person|time|note, text, after: seconds from the start, buttons?, template?, reminder?}], status, '
               'outcome, step, next_in: seconds until the next reminder or limit, answers, times: for each waiting step when each reminder goes out '
               'and when it ends, counted from sending or from its question, hint?: why a template text is missing}.',
    'errors': 'the step that does not fit, in plain words; "Pass the name of a saved flow or its nodes".'})
def flows_try(name=None, nodes=None, settings=None, moves=(), row=None, channel=None, template=None):
    from relay_core.flows import service, trial
    if not name and not nodes:
        raise ToolError('Pass the name of a saved flow or its nodes')
    if name and (nodes is None or settings is None or channel is None):
        saved = service.read(name)
        nodes, settings = nodes or saved['nodes'], saved['settings'] if settings is None else settings
        channel = channel or saved.get('channel')
    if not channel and 'template' in str(nodes):
        channel = trial.only_channel()
    played = trial.run(nodes, settings=settings, moves=list(moves), row=row,
                       **({'texts': trial.known_texts(channel, nodes, template)} if channel else {}))
    unknown = sorted({line['template'] for line in played.get('lines', []) if line.get('template') and not line['text']})
    if not unknown:
        return played
    own = 'Pass template, the campaign template you plan to send, to see the first message. ' if 'campaign' in unknown and not template else ''
    return {**played, 'hint': 'Some template texts are not shown: ' + ', '.join(unknown) + '. ' + own + (
        'Pass channel, the channel that sends these templates.' if not channel else
        f'Look for these templates on channel {channel} with templates_list; only approved ones have a text.' if set(unknown) - {'campaign'} or template else '')}


@tool('flows_list', READ, obj({'query': {'type': 'string', 'maxLength': 140}, 'after': CURSOR, 'limit': PAGE_LIMIT}), {
    'summary': 'List saved conversation flows. ' + PAGING,
    'use_when': 'finding a flow to read, change or publish.',
    'avoid_when': 'the flows feature is off (settings_read).',
    'returns': '{items: flows, next, total: flows that match on all pages}.',
    'errors': '"Not permitted" for non-managers; flows feature off.'})
def flows_list(query='', after=None, limit=30):
    from relay_core.flows import service
    return service.directory(after=after, query=query, limit=limit, with_total=1)


@tool('flows_read', READ, obj({'name': NAME_FIELD}, ('name',)), {
    'summary': 'Read one flow definition and its published version.',
    'use_when': 'before you change or publish a flow.',
    'avoid_when': 'you need its runs; use flows_runs.',
    'returns': 'the flow definition. A campaign flow also has template: {name, language, status, text, buttons, problem}, state: Draft|On|Off|Changed '
               '(Changed: saved after it was turned on), results: [{name, attention}] and errors: [{step, part, button?, message}], what stops it '
               'from being turned on.',
    'errors': '"Not found"; "Not permitted" for non-managers.'})
def flows_read(name):
    from relay_core.flows import service
    return service.read(name)


@tool('flows_runs', READ, obj({'flow': NAME_FIELD, 'after': CURSOR}, ('flow',)), {
    'summary': 'Read pages of runs of one flow.',
    'use_when': 'checking whether a flow works for customers.',
    'avoid_when': 'you need the definition; use flows_read.',
    'returns': '{items: runs, next, total: every run of the flow}. total is an upper bound: it also counts runs whose '
               'chat or business record you cannot read, which items leave out.',
    'errors': '"Not found"; "Not permitted".'})
def flows_runs(flow, after=None):
    from relay_core.flows import service
    return service.runs(flow, after=after, with_total=1)


@tool('flows_validate', READ, obj({'values': VALUES, 'name': NAME_FIELD}, ('values',)), {
    'summary': 'Check a flow draft without saving it.',
    'use_when': 'before flows_save.',
    'avoid_when': 'the draft is already saved and unchanged.',
    'returns': '{valid, execution_user: who the flow runs as, problems: what would stop it from being published, such as a text that reaches a '
               'person who never wrote, times: [{step, counted_from: sending|this question, reminders: [{after: "2 hours", seconds}], end}]}. '
               'Show the user these times, not the ones in the steps.',
    'errors': '"Invalid flow fields"; the step that does not fit, in plain words.'})
def flows_validate(values, name=None):
    from relay_core.flows import service
    return service.validate_draft(values, name=name)


@tool('flows_save', WRITE, obj({'values': VALUES, 'name': NAME_FIELD}, ('values',)), {
    'summary': 'Save a flow draft. Customers see nothing until it is published and enabled.',
    'use_when': 'flows_validate passed and the user wants it kept. Without name it creates a flow: then pass a request_key, so a '
                'retry does not create a second one. With name it changes that flow.',
    'avoid_when': 'you want it live; then also use flows_publish.',
    'returns': 'the saved flow.',
    'errors': '"Invalid flow fields"; "Request key already belongs to different content"; "Not permitted".'}, once=True)
def flows_save(values, name=None, request_key=None):  # run_once keeps the key; old clients may leave it out.
    from relay_core.flows import service
    return service.save(values, name=name)


@tool('flows_publish', SEND, obj({'name': NAME_FIELD, 'action': {'type': 'string', 'enum': list(ACTIONS)}, 'confirm': CONFIRM},
                                 ('name', 'action', 'confirm')), {
    'summary': 'Publish a saved flow, or enable or disable its published version. A live flow answers customers. disable is the '
               'safe direction: it sends nothing and ends the open runs, also those of running campaigns.',
    'use_when': 'the user explicitly asked to make the flow live (publish, then enable) or to stop it (disable).',
    'avoid_when': 'the draft was not validated; or the flow starts from a campaign: flows_turn_on saves, publishes and enables it in one call.',
    'returns': 'the flow state.',
    'errors': '"arguments.confirm must be true"; the problems flows_validate lists; "Published workflow version is invalid".'})
def flows_publish(name, action, confirm):
    from relay_core.flows import service
    if action == 'publish':
        return service.publish(name)
    return service.set_enabled(name, int(action == 'enable'))


@tool('flows_for_template', READ, obj({'channel': CHANNEL, 'template_name': NAME_FIELD, 'language': NAME_FIELD}, ('channel', 'template_name', 'language')), {
    'summary': 'What can follow the answer to a template: the flows made for it, the usual one first, and the start of a new one.',
    'use_when': 'the user wants to send a template and collect the answers, before campaigns_create or flows_turn_on.',
    'avoid_when': 'the template has no quick reply buttons; it can only be sent.',
    'returns': '{template: {name, language, status, text, buttons, fields, problem}, can_flow, why_not, flows: [{name, title, state, usual, language, '
               'same_language, times, results, errors}], new: values for flows_turn_on with one line per button, or null}. A flow serves every language '
               'of its template that has the same buttons.',
    'errors': '"Not found" for an unknown channel; "Not permitted" for non-managers.'})
def flows_for_template(channel, template_name, language):
    from relay_core.campaign_flows import for_template
    return for_template(channel, template_name, language)


@tool('flows_turn_on', SEND, obj({'values': VALUES, 'name': NAME_FIELD, 'campaign': {**NAME_FIELD, 'description': 'A Draft campaign that takes the flow '
                                  'at once. Its channel and template are used, so values needs neither.'},
                                  'remove_unused': {'type': 'boolean', 'description': 'true takes out steps that no button, limit or step leads to any more.'},
                                  'confirm': CONFIRM}, ('values', 'confirm')), {
    'summary': 'Save a campaign flow, publish it and turn it on, in one call. It sends nothing by itself: people get it only from a campaign. '
               'Campaigns that are already running keep the version they started with.',
    'use_when': 'the user agreed to the flow that flows_try showed. Without name a new flow is made; with name that one is changed.',
    'avoid_when': 'the user wants to keep a draft only; use flows_save.',
    'returns': '{saved, on, errors: [{step, part, number?, button?, message}], flow, campaign?}. When on is false, '
               'a version in use stays in use; correct what errors names. saved true: the draft is kept, call again with name = flow.name. saved false '
               '(always so with campaign): nothing was saved, call again with the same arguments.',
    'errors': '"arguments.confirm must be true"; "Invalid flow fields"; "This flow belongs to the message <template>".'})
def flows_turn_on(values, confirm, name=None, campaign=None, remove_unused=False):
    from relay_core import campaign_flows
    from relay_core.flows import service
    if campaign:
        return campaign_flows.turn_on(campaign, values, flow=name, remove_unused=int(remove_unused))
    return service.turn_on(values, name=name, remove_unused=int(remove_unused))
