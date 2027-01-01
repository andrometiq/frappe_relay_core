"""Conversation flows that start from a chat or from a campaign. Communication managers only."""
from pathlib import Path

from relay_core.mcp_tools.registry import CONFIRM, CURSOR, NAME_FIELD, PAGE_LIMIT, PAGING, READ, SEND, WRITE, ToolError, obj, tool

ACTIONS = ('publish', 'enable', 'disable')
STEPS_GUIDE = Path(__file__).parents[1] / 'flows' / 'steps_guide.md'
STEPS = {'type': 'array', 'items': {'type': 'object'}, 'minItems': 1, 'maxItems': 100,
         'description': 'The steps in order; flows_guide explains every kind.'}
SETTINGS = {'type': 'object', 'description': 'Optional {quiet_from: "21:00", quiet_to: "08:00", late_text: "reply to an answer '
                                             'after the end"}. Leave it out for none.'}
VALUES = {'type': 'object', 'description': 'The flow: {title, channel, execution_user, nodes: [steps], settings?, and for a flow '
                                           'that starts from a chat command "/orders", keywords or template_button}. A flow for a campaign has none of these '
                                           'three; its first step has kind template. flows_guide explains the steps and has a full '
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
                              'row': {'type': 'object', 'description': 'Optional values of a campaign row, such as {"body_1": "Asha Traders"}.'}}), {
    'summary': 'Play a flow with a made-up customer. Nothing is sent, saved or called.',
    'use_when': 'you want to see every message, reminder and result before publishing; try each button, silence and a wrong answer.',
    'avoid_when': 'you only want the rules checked; use flows_validate.',
    'returns': '{lines: [{from: flow|person|time|note, text, after: seconds from the start, buttons?, template?, reminder?}], status, '
               'outcome, step, next_in: seconds until the next reminder or limit, answers}.',
    'errors': 'the step that does not fit, in plain words; "Pass the name of a saved flow or its nodes".'})
def flows_try(name=None, nodes=None, settings=None, moves=(), row=None):
    from relay_core.flows import service, trial
    if not name and not nodes:
        raise ToolError('Pass the name of a saved flow or its nodes')
    if name and (nodes is None or settings is None):
        saved = service.read(name)
        nodes, settings = nodes or saved['nodes'], saved['settings'] if settings is None else settings
    return trial.run(nodes, settings=settings, moves=list(moves), row=row)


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
    'returns': 'the flow definition.',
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
    'returns': '{valid, problems: what would stop it from being published, such as a text that reaches a person who never wrote}.',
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
    'avoid_when': 'the draft was not validated.',
    'returns': 'the flow state.',
    'errors': '"arguments.confirm must be true"; the problems flows_validate lists; "Published workflow version is invalid".'})
def flows_publish(name, action, confirm):
    from relay_core.flows import service
    if action == 'publish':
        return service.publish(name)
    return service.set_enabled(name, int(action == 'enable'))
