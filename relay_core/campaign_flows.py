"""Message flow campaigns: the template's buttons lead into a published flow, and the flow's outcomes are reported here."""
import json

import frappe
from frappe import _dict

from relay_core.automation.contracts import canonical
from relay_core.campaign_polls import template_buttons
from relay_core.flows import attention, start_template, waiting
from relay_core.flows.campaign_runs import (NOT_DELIVERED, OPEN, OPTED_OUT, RECIPIENT, RUN, STOP, as_object, open_runs,
                                            reference, run_name, slug, with_buttons)
from relay_core.flows.contracts import REFERENCE, definition, references
from relay_core.flows.waiting import template_key

QUESTION_TYPES = {'', None, 'text', 'image', 'photo', 'video', 'audio', 'voice', 'document', 'sticker', 'location', 'contact', 'contacts'}
REMARK_DAYS = 7
CONTROL = {'pause': (('Open', 'Finished'), 'Paused'), 'resume': (('Paused',), 'Open'), 'close': (('Open', 'Paused', 'Finished'), 'Closed')}


def is_flow(snapshot: dict) -> bool:
    return 'flow' in snapshot


def is_ready(snapshot: dict) -> bool:
    return not is_flow(snapshot) or bool(snapshot['flow'].get('buttons'))


# Set-up

def not_ready(doc, snapshot: dict) -> str:
    """Why the answers are not settled yet, '' when they are."""
    if is_ready(snapshot):
        return ''
    plan = next_values(doc, snapshot)
    if not plan:
        return 'Choose the message flow and what each button does before sending'
    missing = plan['unsettled']
    if not missing:
        return 'Save what happens after the answer first.'
    return ('1 button has' if len(missing) == 1 else f'{len(missing)} buttons have') + f" no next step: {', '.join(missing)}."


def next_values(doc, snapshot: dict) -> dict | None:
    """After a change of the message: the steps of before with the new buttons, and the buttons that have no step yet."""
    source = (snapshot.get('flow') or {}).get('from')
    version = frappe.db.get_value('Relay Flow Version', source, ['flow', 'nodes', 'settings', 'execution_user', 'template_name'],
                                  as_dict=True) if source and not is_ready(snapshot) else None
    if not version:
        return None
    nodes, labels = definition(version.nodes), template_buttons(snapshot)
    leads = suggested(labels, nodes)
    before = [{'label': row['label'], 'next': row['next'], 'title': step_title(next(node for node in nodes if node['id'] == row['next'])),
               'result': attention.result_of(nodes, row['next'])} for row in nodes[0]['choices'] if row['next'] != STOP]
    nodes[0]['choices'] = [{'label': label, 'next': step} for label, step in leads.items()]
    own = version.template_name == doc.template_name
    return {'flow': version.flow if own else '', 'unsettled': [label for label, step in leads.items() if not step], 'before': before,
            'values': {'title': frappe.db.get_value('Relay Flow', version.flow, 'title') if own else plain_title(doc.template_name),
                       'channel': doc.channel, 'template_name': doc.template_name, 'language': doc.language,
                       'execution_user': version.execution_user, 'nodes': nodes, 'settings': waiting.check_settings(version.settings)}}


def plain_title(template: str) -> str:
    return ' '.join(template.split('_')).strip().capitalize()[:140] or template[:140]


def check_buttons(snapshot: dict, nodes, buttons) -> dict:
    """Every quick reply button of the template -> a step of the flow, or STOP to opt the number out."""
    labels = template_buttons(snapshot)
    if not isinstance(buttons, dict) or set(buttons) != set(labels) or not all(buttons.values()):
        raise ValueError('Choose what each button of the template does: ' + ', '.join(labels))
    steps = {node['id'] for node in nodes[1:]}
    if any(step != STOP and step not in steps for step in buttons.values()):
        raise ValueError('A template button must lead to a step of this flow')
    if all(step == STOP for step in buttons.values()):
        raise ValueError('At least one template button must lead to a step of this flow')
    return {label: buttons[label] for label in labels}


def check_flow(snapshot: dict, nodes, settings: dict, buttons: dict, features: dict) -> None:
    """The flow with this template's buttons and this sheet's values: every rule of publishing holds again."""
    mapped = definition(json.loads(json.dumps(with_buttons(nodes, buttons))), complete=False)
    if problems := waiting.window_problems(mapped, settings, features):
        raise ValueError(' '.join(problems))
    known = {slug(field) for field in snapshot['fields'] if not field.get('media')}
    wanted = {path.split('.')[1] for node in mapped if 'row' in references(node)
              for path in REFERENCE.findall(json.dumps(node, ensure_ascii=False)) if path.startswith('row.')}
    if missing := sorted(wanted - known):
        raise ValueError(f"The flow uses {', '.join(missing)}, which this campaign does not have. It has: "
                         + (', '.join(sorted(known)) or 'no values'))


def check_template(snapshot: dict, template: dict, spec: dict, labels=None) -> None:
    """A template of the flow can be filled from its own values and the campaign's row, and its buttons are known."""
    name, own = spec['name'], {field['key']: field for field in snapshot['fields']}
    for field in template['fields']:
        if field.get('media'):
            if own.get('header_media', {}).get('media') != field['media']:
                raise ValueError(f"Template {name} has a {field['media']} header, but the campaign template has none of that kind")
        elif field['key'] not in (spec.get('values') or {}) and field['key'] not in own:
            raise ValueError(f"Template {name} needs a value for {field['label']}")
    if labels is not None and (unknown := [label for label in template_buttons(template) if label not in labels]):
        raise ValueError(f"Template {name} has the button {unknown[0]}, which the campaign template does not have")


def flow_templates(channel: str, snapshot: dict, nodes, buttons: dict) -> dict:
    """Content of every template the flow sends, read from Hub so only approved ones pass."""
    from relay_core import whatsapp
    from relay_core.bulk_campaigns import approved_template, template_snapshot
    found = {}
    start = [template_key(reminder['template']) for reminder in nodes[0].get('reminders', [])]
    for spec in waiting.templates(nodes):
        key = template_key(spec)
        if key not in found:
            hub, _ = whatsapp.checked_client()
            found[key] = template_snapshot(approved_template(hub, spec['name'], spec['language'], channel))
        check_template(snapshot, found[key], spec, buttons if key in start else None)
    return found


def suggested(labels, nodes) -> dict:
    """The flow's own button of the same name decides first."""
    known = {row['label'].casefold(): row['next'] for row in nodes[0]['choices']}
    return {label: known.get(label.casefold(), '') for label in labels}


def other_template(version, template_name: str, labels) -> str:
    """Why this flow cannot follow that template, '' when it can. The other languages of a template share its flow
    while their buttons are the same; a flow from before templates were stored has none yet."""
    if not version.template_name:
        return ''
    if version.template_name != template_name:
        return (f'The flow {version.title} belongs to the message {version.template_name}, but this campaign sends {template_name}. '
                f'Choose a flow made for {template_name}, or change the message of the campaign to {version.template_name}.')
    own = [row['label'] for row in version.nodes[0]['choices']]
    if not start_template.same(labels, own):
        return (f"The message {template_name} has the buttons {', '.join(labels) or 'none'}, but the flow {version.title} has {', '.join(own)}. "
                'Say what each button of the message does and save it again.')
    return ''


def adopt(version, template_name: str, language: str, buttons: dict) -> None:
    """A flow from before templates were stored belongs to the template of the first campaign that takes it, with the
    meaning that campaign gave its buttons, such as one more that opts out."""
    if version.template_name:
        return
    for doctype, name in (('Relay Flow', version.flow), ('Relay Flow Version', version.name)):
        nodes = json.loads(frappe.db.get_value(doctype, name, 'nodes'))
        values = {'template_name': template_name, 'language': language}
        if waiting.is_campaign(nodes) and {step for step in buttons.values() if step != STOP} <= {node['id'] for node in nodes[1:]}:
            own = [row['label'] for row in nodes[0]['choices'] if row['label'] in buttons]  # Their order stays.
            nodes[0]['choices'] = [{'label': label, 'next': buttons[label]} for label in dict.fromkeys([*own, *buttons])]
            values['nodes'] = json.dumps(nodes)
        frappe.db.set_value(doctype, name, values, update_modified=False)


def published(flow: str, channel: str):
    """The published version of an enabled campaign flow on this channel."""
    row = frappe.db.get_value('Relay Flow', flow, ['name', 'title', 'enabled', 'channel', 'published_version'], as_dict=True)
    if not row or not row.published_version or not row.enabled:
        raise ValueError('Publish and enable the flow first')
    if row.channel != channel:
        raise ValueError('This flow belongs to another number')
    version = frappe.db.get_value('Relay Flow Version', row.published_version, ['name', 'flow', 'nodes', 'settings', 'template_name', 'language'],
                                  as_dict=True)
    nodes = definition(version.nodes)
    if version.flow != row.name or not waiting.is_campaign(nodes):
        raise ValueError('Choose a flow that starts with the answer to a template')
    return _dict(name=version.name, template_name=version.template_name, language=version.language, flow=row.name, title=row.title, nodes=nodes, settings=waiting.check_settings(version.settings))


@frappe.whitelist(methods=['GET'])
def choices(name):
    """Enabled flows this campaign can use: made for its template, or for none yet. Each with their steps and the suggested meaning of each template button."""
    from relay_core import features
    from relay_core.bulk_campaigns import bulk
    features.require('flows')
    doc = bulk(name)
    labels, result = template_buttons(json.loads(doc.arguments)), []
    for row in frappe.get_list('Relay Flow', filters={'enabled': 1, 'channel': doc.channel, 'published_version': ['is', 'set'],
                               'nodes': ['like', '%"template"%']}, pluck='name', order_by='title asc', page_length=100):
        try:
            version = published(row, doc.channel)
        except ValueError:
            continue
        if other_template(version, doc.template_name, labels):
            continue
        result.append({'value': version.flow, 'label': version.title, 'buttons': suggested(labels, version.nodes),
                       'steps': [{'value': node['id'], 'label': step_title(node), 'kind': node['kind']} for node in version.nodes[1:]]})
    return result


def step_title(node) -> str:
    text = ' '.join(str(node.get('outcome') or node.get('text') or node.get('title') or node['id']).split())
    return text[:60] + ('…' if len(text) > 60 else '')


def start_values(channel: str, template_name: str, language: str, labels) -> dict:
    """A new flow for a template: one result per button, and a result for no answer. The manager writes the rest."""
    steps = [{'id': f'answer_{number}', 'kind': 'end', 'text': '', 'outcome': label[:80]} for number, label in enumerate(labels, start=1)]
    first = {'id': 'answer', 'kind': 'template', 'variable': 'answer', 'choices': [
        {'label': label, 'next': step['id']} for label, step in zip(labels, steps, strict=True)],
        'timeout': {'after': 1, 'unit': 'days', 'outcome': 'No answer'}}
    return {'title': plain_title(template_name), 'channel': channel, 'template_name': template_name, 'language': language,
            'execution_user': frappe.session.user, 'nodes': [first, *steps], 'settings': {}}


def made_for(channel: str, template_name: str) -> list:
    """The campaign flows of a template, the one used last in a campaign first, then the newest."""
    rows = frappe.get_list('Relay Flow', filters={'channel': channel, 'template_name': template_name}, page_length=50, order_by='modified desc',
                           fields=['name', 'title', 'language', 'enabled', 'published_version', 'nodes', 'modified'])
    last = frappe.get_all('Relay Campaign', filters={'channel': channel, 'template_name': template_name, 'flow': ['in', [row.name for row in rows] or ['']]},
                          pluck='flow', order_by='creation desc', limit_page_length=1)
    return sorted(rows, key=lambda row: row.name not in last)


def usual(channel: str, template_name: str, labels) -> str | None:
    """The flow a new campaign with this template takes by itself: the first one that is on and has its buttons."""
    for row in made_for(channel, template_name):
        try:
            version = published(row.name, channel)
        except ValueError:
            continue
        if not other_template(version, template_name, labels):
            return row.name
    return None


@frappe.whitelist(methods=['GET'])
def for_template(channel, template_name, language):
    """What can follow the answer to a template: its flows, the usual one first, and the start of a new one."""
    from relay_core import features
    from relay_core.flows.service import read as read_flow
    from relay_core.permissions import require_access
    require_access('Relay Campaign')
    features.require('flows')
    try:
        waiting.check_template({'name': template_name, 'language': language})
    except ValueError as error:
        frappe.throw(str(error))
    frappe.get_doc('Relay Channel', channel).check_permission('read')
    known = start_template.content(template_name, language, channel, live=True)
    template = start_template.describe(template_name, language, channel, known)
    labels, rows, first = template['buttons'], made_for(channel, template_name), usual(channel, template_name, template['buttons'])
    flows = [{**{key: flow[key] for key in ('name', 'title', 'state', 'language', 'results', 'errors')}, 'usual': flow['name'] == first,
              'same_language': flow['language'] == language, 'times': waiting.times(definition(flow['nodes'])), 'modified': row.modified}
             for row in rows for flow in [read_flow(row.name)]]
    why = template['problem'] or ('' if labels else 'This message has no reply buttons, so it can only be sent.')
    return {'template': template, 'can_flow': bool(labels), 'why_not': why, 'flows': sorted(flows, key=lambda flow: not flow['usual']),
            'new': start_values(channel, template_name, language, labels) if labels else None}


@frappe.whitelist(methods=['POST'])
def configure(name, flow, buttons=None):
    """Choose the flow of a Draft campaign and what each template button does; without `buttons` what the flow says.
    The flow's current version is kept. An empty flow: the campaign only sends."""
    from relay_core.bulk_campaigns import read
    if flow:
        choose(name, flow, frappe.parse_json(buttons) if buttons not in (None, '') else None)
    else:
        only_send(name)
    return read(name)


def draft(name):
    """A Draft campaign whose template can lead into a flow."""
    from relay_core.bulk_campaigns import bulk
    doc = bulk(name, ('Draft',))
    snapshot = json.loads(doc.arguments)
    if 'poll' in snapshot or not template_buttons(snapshot):
        frappe.throw('A message flow campaign needs a template with a quick reply button')
    return doc, snapshot


def only_send(name) -> None:
    from relay_core.automation.service import internal_save
    from relay_core.bulk_campaigns import bulk, lock_campaign
    lock_campaign(name)
    doc = bulk(name, ('Draft',))
    snapshot = json.loads(doc.arguments)
    if snapshot.pop('flow', None) is None:
        return
    doc.update({'flow': None, 'flow_version': None, 'flow_state': '', 'arguments': canonical(snapshot)})
    internal_save(doc)


def fitted(doc, snapshot: dict, nodes, settings: dict, buttons: dict) -> dict:
    """The templates the flow sends in this campaign; ValueError when a button, a value or a template does not fit."""
    from relay_core import whatsapp
    from relay_core.channels import channel
    check_flow(snapshot, nodes, settings, buttons, channel(frappe.db.get_value('Relay Channel', doc.channel, 'channel')).features)
    try:
        return flow_templates(doc.channel, snapshot, nodes, buttons)
    except whatsapp.HubError as exc:
        raise ValueError(whatsapp.failure_message(exc)) from exc


def choose(name, flow, buttons=None, changed=False) -> None:
    from relay_core import features
    from relay_core.automation.service import internal_save
    from relay_core.business_access import document_name
    from relay_core.bulk_campaigns import lock_campaign
    features.require('flows')
    document_name(flow)
    doc, snapshot = draft(name)
    try:
        frappe.get_doc('Relay Flow', flow).check_permission('read')
        version = published(flow, doc.channel)
        if problem := other_template(version, doc.template_name, template_buttons(snapshot)):
            raise ValueError(problem)
        buttons = check_buttons(snapshot, version.nodes, suggested(template_buttons(snapshot), version.nodes) if buttons is None else buttons)
        templates = fitted(doc, snapshot, version.nodes, version.settings, buttons)
    except ValueError as exc:
        frappe.throw(frappe.utils.escape_html(str(exc)))
    lock_campaign(name)  # Hub calls stay outside the lock.
    message, (doc, snapshot) = snapshot.get('template'), draft(name)
    if snapshot.get('template') != message:
        frappe.throw('The message of this campaign was changed at this moment. Look at it again.')
    adopt(version, doc.template_name, doc.language, buttons)
    snapshot['flow'] = {'buttons': buttons, 'templates': templates}
    if changed:
        snapshot['changed'] = True
    # An answer counts as a reply as long as the flow can wait.
    hours = max(doc.reply_window_hours or 0, min(720, -(-waiting.longest(version.nodes, version.settings) // 3600)))
    doc.update({'reply_window_hours': hours, 'flow': version.flow, 'flow_version': version.name, 'flow_state': 'Open', 'arguments': canonical(snapshot)})
    internal_save(doc)


@frappe.whitelist(methods=['POST'])
def turn_on(name, values, flow=None, remove_unused=0):
    """Save what happens after the answer and use it: save the flow, publish it, switch it on and take it for this Draft.
    Refused: the errors by line, and nothing is saved."""
    from relay_core import features, locks
    from relay_core.bulk_campaigns import read
    from relay_core.flows.service import put_on
    features.require('flows')
    doc, _ = draft(name)
    if isinstance(values, str):
        values = frappe.parse_json(values)
    if not isinstance(values, dict):
        frappe.throw('Invalid flow fields')
    with locks.lock('relay-campaign-flow:' + name, timeout=60, blocking_timeout=30):
        frappe.db.commit()  # A second click sees the flow the first one made.
        doc, snapshot = draft(name)
        values = {**values, 'channel': doc.channel, 'template_name': doc.template_name, 'language': doc.language}
        flow = flow or doc.flow or None
        if flow:
            own = frappe.db.get_value('Relay Flow', flow, ['template_name', 'language', 'channel'], as_dict=True)
            if own and (own.channel != doc.channel or own.template_name not in (None, '', doc.template_name)):
                frappe.throw(f'This flow belongs to the message {own.template_name}. Save a new one for {doc.template_name}.')
            if own and own.template_name:  # Another language of the same message: the flow keeps the one it was made for.
                values['language'] = own.language

        def check(nodes, settings):
            labels = template_buttons(snapshot)
            fitted(doc, snapshot, nodes, settings, check_buttons(snapshot, nodes, suggested(labels, nodes)))
        result = put_on(values, flow, frappe.utils.cint(remove_unused), check, keep=False)
        if result['on']:
            choose(name, result['flow']['name'], changed=True)
            frappe.db.commit()
    return {**result, **({'campaign': read(name)} if result['on'] else {})}


def check_start(doc, template=None) -> None:
    """Before sending or scheduling: the flow is on, belongs to the message as it is now, and the templates of its steps are
    still approved. `template` is the message as Hub has it at this moment."""
    from relay_core import features
    snapshot = json.loads(doc.arguments)
    if not is_flow(snapshot):
        return
    features.require('flows')
    flow = frappe.db.get_value('Relay Flow', doc.flow, ['enabled', 'title'], as_dict=True)
    if not flow or not flow.enabled:
        frappe.throw('The message flow of this campaign is switched off')
    version = frappe.db.get_value('Relay Flow Version', doc.flow_version, ['nodes', 'template_name'], as_dict=True)
    if version.template_name and version.template_name != doc.template_name:
        frappe.throw(frappe.utils.escape_html(f'The flow {flow.title} belongs to the message {version.template_name}, but this campaign sends '
                                              f'{doc.template_name}. Choose what happens after the answer again.'))
    if template and is_changed(snapshot, template, started=bool(doc.started_at)):
        frappe.throw('The message was changed at WhatsApp after this campaign was set up. Choose the message again and check the customers.'
                     if not doc.started_at else 'The message was changed at WhatsApp: its buttons or values are not the same any more. Make a new campaign.')
    buttons = check_buttons(snapshot, nodes := definition(version.nodes), snapshot['flow']['buttons'])
    flow_templates(doc.channel, snapshot, with_buttons(nodes, buttons), buttons)


def is_changed(snapshot: dict, template: dict, started=False) -> bool:
    """Whether the message at WhatsApp is not the one that was set up. After the start only its buttons and values count."""
    from relay_core.bulk_campaigns import template_snapshot
    now = template_snapshot(template)
    if started:
        return ([field['key'] for field in now['fields']] != [field['key'] for field in snapshot['fields']]
                or not start_template.same(template_buttons(now), template_buttons(snapshot)))
    return shape(now['template']) != shape(snapshot['template'])


def shape(template: dict) -> str:
    """The parts a person gets. The examples carry links that change with every read."""
    def bare(value):
        if isinstance(value, dict):
            return {key: bare(item) for key, item in value.items() if key != 'example'}
        return [bare(item) for item in value] if isinstance(value, list) else value
    return canonical(bare(template.get('components') or []))


# Pause, resume and close

def on_control(doc, action: str) -> None:
    """Pause, resume or cancel of the whole campaign moves its flow too; the caller saves the campaign."""
    if not doc.get('flow_state'):
        return
    step = {'pause': 'pause', 'resume': 'resume', 'cancel': 'close'}.get(action)
    if step == 'resume' and doc.get('flow_hand_paused'):
        return  # Somebody paused the flow itself; only they resume it.
    if step and doc.flow_state in CONTROL[step][0]:
        move(doc, step)


def move(doc, action: str) -> None:
    now, paused = frappe.utils.now_datetime(), doc.flow_paused_at
    doc.flow_state = CONTROL[action][1]
    doc.flow_paused_at = now if action == 'pause' else None
    if action == 'resume' and paused:
        # Each open wait goes on with the time it had left.
        frappe.db.sql(f'''UPDATE `tab{RUN}` SET due_at=TIMESTAMPADD(MICROSECOND,
            TIMESTAMPDIFF(MICROSECOND, GREATEST(%s, waiting_since), %s), due_at)
            WHERE campaign=%s AND status='Waiting' AND due_at IS NOT NULL''', (paused, now, doc.name))
    if action == 'close':
        frappe.enqueue('relay_core.flows.campaign_runs.close_runs', campaign=doc.name, queue='long', enqueue_after_commit=True)


@frappe.whitelist(methods=['POST'])
def control(name, action):
    """Pause or resume the reminders and time limits of a started campaign, or close its flow for good."""
    from relay_core import locks
    from relay_core.automation.service import internal_save
    from relay_core.bulk_campaigns import bulk, lock_campaign, phase, read
    from relay_core.bulk_updates import changed
    if action not in CONTROL:
        frappe.throw('Invalid message flow action')
    with locks.lock('relay-bulk-control:' + name, timeout=30):
        lock_campaign(name)
        doc = bulk(name)
        if not doc.get('flow_state') or not doc.started_at:
            frappe.throw('This campaign has no running message flow')
        if doc.flow_state not in CONTROL[action][0]:
            frappe.throw(f'The message flow is {doc.flow_state}')
        move(doc, action)
        doc.flow_hand_paused = int(action == 'pause')
        phase(doc, {'pause': 'Flow paused', 'resume': 'Flow resumed', 'close': 'Flow closed'}[action])
        internal_save(doc)
        changed(name)
    return read(name)


# Incoming messages

def claim(message) -> _dict | None:
    """The run an incoming message belongs to, as its name and recipient row; None leaves the message to the others.
    A tap belongs to the message that was tapped. A text or a file belongs to the person's newest open run, else as a remark
    to the run that ended last (`ended`)."""
    if message.get('legacy_source') or message.direction != 'Incoming' or message.message_type not in QUESTION_TYPES:
        return None
    from relay_core import features
    if not features.is_enabled('flows'):
        return None
    from relay_core.opt_out import is_keyword
    from relay_core.channels import CHANNELS
    context = as_object(message.get('provider_context'))
    kind = CHANNELS.get(context.get('provider'))
    if not kind or not kind.features['campaign_flows'] or context.get('group_id') or not message.sender_endpoint or is_keyword(message):
        return None
    found = reference(message)
    if found:
        return claimed_row(message, found[0], found[2])
    if message.get('name') and (run := frappe.db.get_value('Relay Flow Event', {'message': message.name}, 'run')):
        # Already taken: the run may have ended with this message.
        row = frappe.db.get_value(RUN, run, ['campaign_recipient', 'ended_at'], as_dict=True)
        ended = bool(row and row.ended_at and row.ended_at <= message.creation)
        return _dict(run=run, recipient=row.campaign_recipient, opt_out=False, ended=ended) if row and row.campaign_recipient else None
    return open_run(message) or ended_run(message) or remarked_run(message)


def ended_run(message) -> _dict | None:
    """A tap on a template Hub has not reported yet, after the flow ended: the newest run that sent a reminder with that button."""
    data = as_object(message.get('message_data'))
    if data.get('selection_type') != 'template_button':
        return None
    rows = frappe.get_all(RUN, filters={'destination': message.sender_endpoint, 'campaign': ['is', 'set'], 'reminders_sent': ['>', 0]},
                          fields=['name', 'campaign_recipient', 'campaign'], order_by='creation desc', limit_page_length=3)
    for row in rows:
        campaign = frappe.db.get_value('Relay Campaign', row.campaign, ['channel', 'arguments'], as_dict=True)
        buttons = (json.loads(campaign.arguments or '{}').get('flow') or {}).get('buttons') or {}
        if campaign.channel == message.channel and data.get('text') in buttons:
            return _dict(run=row.name, recipient=row.campaign_recipient, opt_out=buttons[data['text']] == STOP)
    return None


def claimed_row(message, recipient: str, answer) -> _dict | None:
    row = frappe.db.get_value(RECIPIENT, recipient, ['name', 'campaign', 'destination'], as_dict=True)
    if not row or row.destination != message.sender_endpoint:
        return None
    campaign = frappe.db.get_value('Relay Campaign', row.campaign, ['channel', 'arguments', 'flow_version'], as_dict=True)
    if not campaign or campaign.channel != message.channel or not campaign.flow_version:
        return None
    buttons = (json.loads(campaign.arguments or '{}').get('flow') or {}).get('buttons') or {}
    opt_out = isinstance(answer, str) and buttons.get(answer) == STOP
    return _dict(run=run_name(row.name), recipient=row.name, campaign=row.campaign, opt_out=opt_out)


def open_run(message) -> _dict | None:
    """The newest open campaign run of the number, unless an ordinary flow asked later or staff took the chat over."""
    rows = frappe.db.sql(f'''SELECT f.name, f.campaign_recipient, f.waiting_since, f.generation FROM `tab{RUN}` f
        JOIN `tabRelay Campaign` c ON c.name=f.campaign WHERE f.destination=%s AND f.status IN %s AND c.channel=%s
        AND c.flow_state IN ('Open', 'Paused', 'Finished') AND c.started_at<=%s ORDER BY f.waiting_since DESC LIMIT 1''',
        (message.sender_endpoint, OPEN, message.channel, written_at(message)), as_dict=True)
    if not rows:
        return None
    from relay_core.flows.service import active, route
    other = active(route(message))
    if other and frappe.db.get_value(RUN, other, 'modified') > rows[0].waiting_since:
        return None
    contact = frappe.db.get_value('Relay Contact', message.relay_contact, ['automation_paused', 'automation_generation'], as_dict=True)
    if contact and contact.automation_paused and (contact.automation_generation or 0) != (rows[0].generation or 0):
        return None
    return _dict(run=rows[0].name, recipient=rows[0].campaign_recipient, opt_out=False)


def remarked_run(message) -> _dict | None:
    """The run that ended last for this number, for a while after its end: what the person writes now may be about it."""
    if as_object(message.get('message_data')).get('selection_id'):
        return None
    from relay_core.flows.service import claims as flow_claims
    if flow_claims(message):
        return None
    at = written_at(message)
    rows = frappe.db.sql(f'''SELECT f.name, f.campaign_recipient FROM `tab{RUN}` f JOIN `tabRelay Campaign` c ON c.name=f.campaign
        WHERE f.destination=%s AND f.status NOT IN %s AND COALESCE(f.outcome, '') NOT IN %s AND c.channel=%s AND c.flow_state!='Closed'
        AND c.started_at<=%s AND f.ended_at>=%s ORDER BY f.ended_at DESC LIMIT 1''', (message.sender_endpoint, OPEN, (OPTED_OUT, NOT_DELIVERED),
        message.channel, at, frappe.utils.add_days(at, -REMARK_DAYS)), as_dict=True)
    return _dict(run=rows[0].name, recipient=rows[0].campaign_recipient, opt_out=False, ended=True) if rows else None


def written_at(message):
    """A message can wait in Hub or for its business: one from before the campaign says nothing about it."""
    # WhatsApp gives whole seconds.
    return frappe.utils.add_to_date(frappe.utils.get_datetime(message.get('sent_at') or message.get('creation')), seconds=1)


def claims(message) -> bool:
    """Whether only the campaign answers the message. After the end of the run its remark is for the others too."""
    found = claim(message)
    return bool(found) and not found.ended


def on_message(doc, method=None) -> None:
    """Queue a claimed message for its run; runs in the inbound message transaction."""
    from relay_core import automatic_texts, opt_out
    from relay_core.automation.queue import QUEUE
    from relay_core.automation.service import internal_save, message_hash
    if doc.direction != 'Incoming' or doc.get('legacy_source'):
        return
    found = claim(doc)
    if opt_out.choice(doc) is True and not opt_out.is_overtaken(doc) or found and found.opt_out:
        if found:
            opt_out.set_choice(doc.channel, doc.sender_endpoint, True)
        if found or frappe.db.exists(RUN, {'destination': doc.sender_endpoint, 'status': ['in', OPEN]}):
            if found:
                ensure_run(found)
            frappe.enqueue('relay_core.flows.campaign_runs.stop_number', channel=doc.channel, number=doc.sender_endpoint,
                           queue=QUEUE, enqueue_after_commit=True)
        return
    if not found or frappe.db.exists('Relay Flow Event', {'message': doc.name}) or automatic_texts.is_automatic(doc):
        return
    ensure_run(found)
    event = frappe.get_doc({'doctype': 'Relay Flow Event', 'message': doc.name, 'message_hash': message_hash(doc),
                            'conversation_key': frappe.db.get_value(RUN, found.run, 'conversation_key'), 'run': found.run,
                            'status': 'Pending'})
    internal_save(event, new=True)
    frappe.enqueue('relay_core.flows.service.process', name=event.name, queue=QUEUE, enqueue_after_commit=True)


def ensure_run(found) -> None:
    """A tap can arrive before Hub reports that its message was sent; then the tap opens the run."""
    if frappe.db.exists(RUN, found.run):
        return
    from relay_core.flows.campaign_runs import campaign_row
    row = frappe.db.get_value(RECIPIENT, found.recipient, ['name', 'destination', 'arguments', 'status'], as_dict=True)
    open_runs(campaign_row(found.campaign), [_dict(row, modified=frappe.utils.now_datetime())])
