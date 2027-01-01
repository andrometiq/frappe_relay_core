"""Message flow campaigns: the template's buttons lead into a published flow, and the flow's outcomes are reported here."""
import json

import frappe
from frappe import _dict

from relay_core.automation.contracts import canonical
from relay_core.campaign_polls import template_buttons
from relay_core.flows import waiting
from relay_core.flows.campaign_runs import (OPEN, RECIPIENT, RUN, STOP, as_object, open_runs,
                                            reference, run_name, slug, with_buttons)
from relay_core.flows.contracts import REFERENCE, definition, references
from relay_core.flows.waiting import template_key

QUESTION_TYPES = {'', None, 'text', 'image', 'photo', 'video', 'audio', 'voice', 'document', 'sticker', 'location', 'contact', 'contacts'}
CONTROL = {'pause': (('Open', 'Finished'), 'Paused'), 'resume': (('Paused',), 'Open'), 'close': (('Open', 'Paused', 'Finished'), 'Closed')}


def is_flow(snapshot: dict) -> bool:
    return 'flow' in snapshot


def is_ready(snapshot: dict) -> bool:
    return not is_flow(snapshot) or bool(snapshot['flow'].get('buttons'))


# Set-up

def check_buttons(snapshot: dict, nodes, buttons) -> dict:
    """Every quick reply button of the template -> a step of the flow, or STOP to opt the number out."""
    labels = template_buttons(snapshot)
    if not isinstance(buttons, dict) or set(buttons) != set(labels):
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


def published(flow: str, channel: str):
    """The published version of an enabled campaign flow on this channel."""
    row = frappe.db.get_value('Relay Flow', flow, ['name', 'title', 'enabled', 'channel', 'published_version'], as_dict=True)
    if not row or not row.published_version or not row.enabled:
        raise ValueError('Publish and enable the flow first')
    if row.channel != channel:
        raise ValueError('This flow belongs to another number')
    version = frappe.db.get_value('Relay Flow Version', row.published_version, ['name', 'flow', 'nodes', 'settings'], as_dict=True)
    nodes = definition(version.nodes)
    if version.flow != row.name or not waiting.is_campaign(nodes):
        raise ValueError('Choose a flow that starts with the answer to a template')
    return _dict(name=version.name, flow=row.name, title=row.title, nodes=nodes, settings=waiting.check_settings(version.settings))


@frappe.whitelist(methods=['GET'])
def choices(name):
    """Enabled flows this campaign can use, with their steps and the suggested meaning of each template button."""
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
        result.append({'value': version.flow, 'label': version.title, 'buttons': suggested(labels, version.nodes),
                       'steps': [{'value': node['id'], 'label': step_title(node), 'kind': node['kind']} for node in version.nodes[1:]]})
    return result


def step_title(node) -> str:
    text = ' '.join(str(node.get('outcome') or node.get('text') or node.get('title') or node['id']).split())
    return text[:60] + ('…' if len(text) > 60 else '')


@frappe.whitelist(methods=['POST'])
def configure(name, flow, buttons):
    """Choose the flow of a Draft campaign and what each template button does. The flow's current version is kept."""
    from relay_core import features, whatsapp
    from relay_core.automation.service import internal_save
    from relay_core.business_access import document_name
    from relay_core.bulk_campaigns import bulk, lock_campaign, read
    from relay_core.channels import channel
    features.require('flows')
    document_name(flow)
    doc = bulk(name, ('Draft',))
    snapshot = json.loads(doc.arguments)
    if not is_flow(snapshot):
        frappe.throw('This is not a message flow campaign')
    try:
        frappe.get_doc('Relay Flow', flow).check_permission('read')
        version = published(flow, doc.channel)
        buttons = check_buttons(snapshot, version.nodes, frappe.parse_json(buttons))
        check_flow(snapshot, version.nodes, version.settings, buttons, channel(frappe.db.get_value('Relay Channel', doc.channel, 'channel')).features)
        templates = flow_templates(doc.channel, snapshot, version.nodes, buttons)
    except whatsapp.HubError as exc:
        frappe.throw(whatsapp.failure_message(exc))
    except ValueError as exc:
        frappe.throw(frappe.utils.escape_html(str(exc)))
    lock_campaign(name)  # Hub calls stay outside the lock.
    doc = bulk(name, ('Draft',))
    snapshot = json.loads(doc.arguments)
    snapshot['flow'] = {'buttons': buttons, 'templates': templates}
    # An answer counts as a reply as long as the flow can wait.
    hours = max(doc.reply_window_hours or 0, min(720, -(-waiting.longest(version.nodes, version.settings) // 3600)))
    doc.update({'reply_window_hours': hours, 'flow': version.flow, 'flow_version': version.name, 'flow_state': 'Open', 'arguments': canonical(snapshot)})
    internal_save(doc)
    return read(name)


def check_start(doc) -> None:
    """Before sending or scheduling: the flow is on and the templates of its steps are still approved."""
    from relay_core import features
    snapshot = json.loads(doc.arguments)
    if not is_flow(snapshot):
        return
    features.require('flows')
    if not frappe.db.get_value('Relay Flow', doc.flow, 'enabled'):
        frappe.throw('The message flow of this campaign is switched off')
    nodes = with_buttons(definition(frappe.db.get_value('Relay Flow Version', doc.flow_version, 'nodes')), snapshot['flow']['buttons'])
    flow_templates(doc.channel, snapshot, nodes, snapshot['flow']['buttons'])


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
    A tap belongs to the message that was tapped. A text belongs to the person's newest open run."""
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
        row = frappe.db.get_value(RUN, run, 'campaign_recipient')
        return _dict(run=run, recipient=row, opt_out=False) if row else None
    return open_run(message) or ended_run(message)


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
        AND c.flow_state IN ('Open', 'Paused', 'Finished') ORDER BY f.waiting_since DESC LIMIT 1''',
        (message.sender_endpoint, OPEN, message.channel), as_dict=True)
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


def claims(message) -> bool:
    return claim(message) is not None


def on_message(doc, method=None) -> None:
    """Queue a claimed message for its run; runs in the inbound message transaction."""
    from relay_core import opt_out
    from relay_core.automation.queue import QUEUE
    from relay_core.automation.service import internal_save, message_hash
    if doc.direction != 'Incoming' or doc.get('legacy_source'):
        return
    found = claim(doc)
    if opt_out.choice(doc) is True or found and found.opt_out:
        if found:
            opt_out.set_choice(doc.channel, doc.sender_endpoint, True)
        if found or frappe.db.exists(RUN, {'destination': doc.sender_endpoint, 'status': ['in', OPEN]}):
            if found:
                ensure_run(found)
            frappe.enqueue('relay_core.flows.campaign_runs.stop_number', channel=doc.channel, number=doc.sender_endpoint,
                           queue=QUEUE, enqueue_after_commit=True)
        return
    if not found or frappe.db.exists('Relay Flow Event', {'message': doc.name}):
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
    open_runs(campaign_row(found.campaign), [_dict(row, age=0)])
