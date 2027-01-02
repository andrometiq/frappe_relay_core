"""Versioned slash-command flows with journaled input and scoped actions."""
import hashlib
import html
import json
import random
import re
import time
from contextlib import suppress
import frappe
from frappe.exceptions import QueueOverloaded
from frappe.utils.background_jobs import get_queue
from redis.exceptions import LockError
from relay_core.business_access import document_name
from relay_core.automation.queue import QUEUE, after_message_commit
from relay_core.permissions import require_access, readable_contact, can_manage
from relay_core.automation.service import internal_save, check_actor, message_hash
from relay_core.automation.provenance import context_of, conversation_key
from relay_core import features, locks
from relay_core.flows import waiting
from relay_core.flows.campaign_runs import ChannelOff
from relay_core.flows.contracts import DEFAULT_VISITS, LAST_INPUT, definition, next_step, parse_input, prompt, render, matches

COMMAND = r'/[a-z][a-z0-9_]{0,31}'
FLOW_FIELDS = {'title', 'command', 'keywords', 'channel', 'execution_user', 'business_doctype', 'enabled', 'nodes', 'template_button', 'settings', 'template_name', 'language'}
KEYWORD_CACHE = 'relay_flow_keywords'
EXIT_WORDS = {'exit', '/exit', 'cancel', '/cancel', 'stop', '/stop'}
RUN_DAYS = 7
TRIES = 8  # Tries of a step of a campaign flow that fails for an unknown reason.
RECOVER = 300  # Waiting events each recovery run queues again; two workers handle about as many in a minute.
BUSY = 30  # Queued jobs above which a run takes only this many: most waiting events have a job in the queue already.
WAIT_DAYS = 3  # How long a campaign flow waits for a channel that is off, or for Hub.
CLAIMED_TYPES = {'', None, 'text', 'image', 'video', 'audio', 'voice', 'document', 'sticker', 'location', 'contact', 'contacts'}


def digest(*parts):
    return hashlib.sha256(':'.join(str(part) for part in parts).encode()).hexdigest()


def validate_flow(doc):
    require_access(manage=True)
    if not isinstance(doc.title,str) or not 1<=len(doc.title.strip())<=140:
        frappe.throw('Flow title must contain 1–140 characters')
    if doc.command and (not isinstance(doc.command,str) or not re.fullmatch(COMMAND,doc.command)):
        frappe.throw('Choose a slash command such as /support')
    doc.keywords='\n'.join(keywords(doc.get('keywords')))
    validated=definition(doc.nodes)
    campaign=waiting.is_campaign(validated)
    if campaign and (doc.command or doc.keywords or doc.get('template_button')):
        frappe.throw('This flow starts from a campaign, so it has no command, keyword or template button')
    if not (campaign or doc.command or doc.keywords or doc.get('template_button')):
        frappe.throw('Choose a slash command, a keyword or a template button that starts the flow')
    doc.settings=json.dumps(waiting.check_settings(doc.get('settings')))
    # Imported flows may name actions their business app has not registered yet; only an enabled flow needs them.
    if doc.enabled and missing_actions(validated):
        frappe.throw('Choose an installed, replay-safe business action')
    try:check_actor(doc)
    except ValueError as error:
        raise ValueError(f'{error}. Choose who the flow runs as (execution_user): an enabled Relay Communication Manager who is not a System Manager') from error
    if (doc.business_doctype or not campaign) and not frappe.db.exists('Relay Contact Type',{'business_doctype':doc.business_doctype,'enabled':1}):
        frappe.throw('Choose a configured business type')
    from relay_core.channels import channel as channel_type
    channel=frappe.get_doc('Relay Channel',doc.channel);channel.check_permission('read')
    if channel.channel not in ('WhatsApp','Telegram','Email') or not channel.enabled:frappe.throw('Choose an enabled channel')
    if campaign and not channel_type(channel.channel).features['campaign_flows']:frappe.throw(f'{channel.channel} campaigns cannot start a message flow yet')
    check_start_template(doc,campaign)
    doc.trigger_key=digest(doc.channel,doc.command) if doc.command else None
    check_keywords(doc)
    button=doc.get('template_button') or ''
    if not isinstance(button,str) or len(button)>140:frappe.throw('Template button payload must contain at most 140 characters')
    doc.button_key=digest(doc.channel,button) if button else None
    previous=doc.get_doc_before_save()
    if (doc.published_version or '') != ((previous.published_version or '') if previous else '') and not getattr(frappe.flags,'relay_automation_internal',False):
        frappe.throw('Publish flow versions through the workflow service')
    if doc.enabled and not doc.published_version:
        frappe.throw('Publish a version before enabling the flow')


def check_start_template(doc,campaign):
    """A campaign flow names the template it starts from; any other flow names none."""
    if not campaign:
        doc.template_name=doc.language=None
    elif doc.get('template_name'):
        waiting.check_template({'name':doc.get('template_name'),'language':doc.get('language')})


def validate_compatibility(doc, nodes):
    from relay_core.automation.channel import validate_assignment, validate_skill
    from relay_core.flows.actions import definitions
    channel = frappe.get_doc('Relay Channel', doc.channel)
    if doc.get('template_button') and channel.channel != 'WhatsApp':
        frappe.throw('Template button triggers require WhatsApp')
    if problems := flow_problems(doc, nodes, channel.channel, live=True):
        frappe.throw('<br>'.join(frappe.utils.escape_html(problem) for problem in problems))
    actions = definitions(context='flow')
    for node in nodes:
        if node['kind'] == 'ai_skill':
            validate_skill(node['ai_skill'], doc.channel, doc.business_doctype)
        elif node['kind'] == 'assign':
            validate_assignment(node.get('team'), node.get('user'))
        elif node['kind'] == 'action':
            action = actions.get(node['action'])
            if not action or channel.channel not in action.get('channels', ('WhatsApp', 'Telegram', 'Email')):
                frappe.throw('Business action is unavailable on this channel')
        elif channel.channel == 'Email' and node['kind'] == 'input' and node.get('input_type') == 'content':
            if 'text' not in node.get('accept', ['text']):
                frappe.throw('Email content questions must accept text')


def flow_problems(doc, nodes, kind=None, live=False):
    """Plain sentences for what the flow's channel or its template would refuse; publishing needs none of them.
    Only `live` may ask Hub for the template."""
    from relay_core.flows import start_template
    from relay_core.channels import channel as channel_type
    features = channel_type(kind or frappe.db.get_value('Relay Channel', doc.channel, 'channel')).features
    return [error['message'] for error in start_template.errors(doc, nodes, live)] + waiting.window_problems(
        nodes, waiting.check_settings(doc.get('settings')), features) + missing_templates(nodes)


def missing_templates(nodes):
    """Sentences for templates the steps send that are not approved in Relay's copy of the template list."""
    wanted = {(spec['name'], spec['language']) for spec in waiting.templates(nodes)}
    return [f'Template {name} ({language}) is not approved.' for name, language in sorted(wanted)
            if not frappe.db.exists('Relay WhatsApp Template', {'template_name': name, 'language': language, 'status': 'APPROVED'})]


def input_value(message, node):
    data = message.get('message_data') or {}
    if isinstance(data, str):
        data = json.loads(data)
    if node.get('input_type') == 'choice' and context_of(message).get('original_message_type') == 'interactive':
        return data.get('selection_id') or message.content
    return message.content


def send_prompt(run, event, source, channel, node, values, key):
    from relay_core.flows.contracts import choice_options
    data = None
    from relay_core.channels import channel as channel_type
    if channel_type(channel.channel).features['choice_buttons'] and node['input_type'] == 'choice' and not node.get('optional'):
        options = choice_options(node['choices'])
        body = render(node['text'], values)
        if len(options) <= 10 and len(body) <= 1024 and all(len(row['label']) <= (20 if len(options) <= 3 else 24) for row in options):
            modes = values.setdefault('_interactive', {})
            if key not in modes:
                from relay_core.whatsapp import checked_client
                _, capabilities = checked_client()
                modes[key] = 'messages.interactive' in capabilities.get('operations', [])
                run.values = json.dumps(values)
                internal_save(run)
            if modes[key]:
                if run.get('campaign'):
                    from relay_core.flows.campaign_runs import choice_values
                    options = choice_values(run, options, values.get('_visits', {}).get(node['id'], 1))
                data = {'body': body, 'choices': options, 'button': node.get('button') or 'Choose'}
    send(run, event, source, channel, prompt(node, values), key, choices=data)


def run_skill(run, event, source, node, key):
    from relay_core import ai_features
    from relay_core.ai.service import select_skill
    from relay_core.automation.service import lock_contact
    if not (frappe.conf.get('relay_automation_enabled') and ai_features.is_enabled()):
        raise ValueError('AI is disabled')
    identifier = digest('flow-skill', key)
    name = frappe.db.get_value('Relay Automation Run', {'event_key': identifier}, 'name', for_update=True)
    if not name:
        contact = lock_contact(source.relay_contact)
        from relay_core.automation.contracts import event_key
        admission = frappe.db.get_value('Relay Automation Run', {'event_key': event_key(run.start_message)},
                                        ['ticket', 'ownership_generation'], as_dict=True)
        child = frappe.get_doc(dict(doctype='Relay Automation Run', event_key=identifier, message=source.name,
            message_hash=message_hash(source), execution_user=frappe.session.user, flow_run=run.name,
            generation=int(contact.automation_generation or 0), ticket=admission.ticket,
            ownership_generation=admission.ownership_generation, status='Pending'))
        select_skill(child, source, node['ai_skill'])
        internal_save(child, new=True)
        name = child.name
    child = frappe.get_doc('Relay Automation Run', name)
    if child.status in ('Completed', 'Shadow'):
        # SEARCH needs a customer confirmation; it owns the next turn.
        if child.get('search_plan') and child.stage == 'Search':
            run.status = 'Completed';internal_save(run);finish(event)
            return False
        return True
    if child.status in ('Handoff', 'Cancelled'):
        run.status = child.status;run.reason = child.reason
        internal_save(run);finish(event)
        return False
    frappe.enqueue('relay_core.automation.service.process', name=name, queue=QUEUE, enqueue_after_commit=True)
    event.next_attempt = frappe.utils.add_to_date(frappe.utils.now_datetime(), seconds=15)
    internal_save(event);frappe.db.commit()
    return False


def missing_actions(nodes):
    from relay_core.flows.actions import definitions
    registered=definitions(context='flow')
    return sorted({node['action'] for node in nodes if node['kind']=='action' and node['action'] not in registered})


def keywords(value):
    """Whole-message keywords, one per line or comma separated, compared without case."""
    if value in (None,''):return []
    if not isinstance(value,str) or len(value)>2000:frappe.throw('Keywords must contain at most 2,000 characters')
    result=[]
    for word in re.split(r'[\n,]',value):
        word=' '.join(word.split())
        if not word:continue
        if len(word)>60:frappe.throw('Each keyword must contain at most 60 characters')
        if word.casefold() not in (item.casefold() for item in result):result.append(word)
    if len(result)>20:frappe.throw('Choose at most 20 keywords')
    return result


def check_keywords(doc):
    """Two enabled flows on one channel cannot claim the same keyword."""
    if not doc.enabled or not doc.keywords:return
    mine={word.casefold() for word in keywords(doc.keywords)}
    others=frappe.get_all('Relay Flow',filters={'channel':doc.channel,'enabled':1,'name':['!=',doc.name or ''],'keywords':['is','set']},
        fields=['title','keywords'],limit_page_length=0)
    for row in others:
        clash=mine & {word.casefold() for word in keywords(row.keywords)}
        if clash:frappe.throw('Keyword {} already starts the flow {}'.format(sorted(clash)[0],row.title))


def keyword_map():
    """Enabled keywords per channel, cached until a flow changes."""
    def build():
        result={}
        for row in frappe.get_all('Relay Flow',filters={'enabled':1,'keywords':['is','set']},fields=['name','channel','keywords'],limit_page_length=0):
            for word in keywords(row.keywords):result.setdefault(row.channel,{})[word.casefold()]=row.name
        return result
    return frappe.cache.get_value(KEYWORD_CACHE,generator=build)


def clear_keywords(doc=None,method=None):
    frappe.cache.delete_value(KEYWORD_CACHE)


@frappe.whitelist(methods=['GET'])
def directory(after=None,query='',limit=30,with_total=0):
    """Flows by name, `limit` per page; `with_total` adds `total`, the flows that match `query` on every page."""
    require_access(manage=True)
    features.require('flows')
    from relay_core.api import list_count, page_size
    limit=page_size(limit)
    if not isinstance(query,str) or len(query)>80:
        frappe.throw('Invalid flow search')
    needle='%'+query.replace('\\','\\\\').replace('%','\\%').replace('_','\\_')+'%'
    or_filters=[['title','like',needle],['command','like',needle],['keywords','like',needle],['legacy_key','like',needle]]
    page={'total':list_count('Relay Flow',{},or_filters)} if frappe.utils.cint(with_total) else {}
    rows=frappe.get_list('Relay Flow',filters={'name':['>',after]} if after else {},or_filters=or_filters,
        fields=['name','title','command','keywords','template_button','channel','enabled','published_version','legacy_key','modified'],order_by='name asc',page_length=limit+1)
    return {'items':rows[:limit],'next':rows[limit-1].name if len(rows)>limit else None,
            'can_configure':can_manage(),**page}


@frappe.whitelist(methods=['GET'])
def read(name):
    document_name(name)
    require_access(manage=True)
    features.require('flows')
    doc=frappe.get_doc('Relay Flow',name);doc.check_permission('read')
    result={key:doc.get(key) for key in ('name','title','command','keywords','channel','execution_user','business_doctype','enabled','nodes','published_version','template_button','legacy_key','settings','template_name','language')}
    result['published_nodes']=None
    nodes=definition(doc.nodes)
    result['missing_actions']=missing_actions(nodes)
    result['campaign']=waiting.is_campaign(nodes)
    result['problems']=flow_problems(doc,nodes)
    result.update(set_up(doc,nodes,result['problems']))
    if doc.published_version:
        version=frappe.get_doc('Relay Flow Version',doc.published_version)
        if version.flow!=doc.name:frappe.throw('Published workflow version is invalid')
        result['published_nodes']=version.nodes
        result['published_settings']={key:version.get(key) for key in ('channel','execution_user','business_doctype','command','keywords','template_button','settings','template_name','language')}
        result['state']=flow_state(doc,version)
    return result


def set_up(doc,nodes,problems):
    """What the campaign screens show of a flow: its template, its results with their ticks, and its errors by line."""
    from relay_core.flows import start_template
    from relay_core.flows.attention import ticks
    result={'template':None,'results':[],'errors':[],'state':'Draft'}
    if not waiting.is_campaign(nodes):return result
    errors=start_template.errors(doc,nodes)
    known={error['message'] for error in errors}
    if doc.get('template_name'):result['template']=start_template.describe(doc.template_name,doc.language,doc.channel)
    return {**result,'errors':errors+[start_template.place(problem,nodes) for problem in problems if problem not in known],
            'results':[{'name':name,'attention':tick} for name,tick in ticks(nodes,waiting.check_settings(doc.get('settings'))).items()]}


VERSION_FIELDS=('nodes','channel','execution_user','business_doctype','template_button','command','keywords','settings','template_name','language')


def flow_state(doc,version):
    """Off, On, or Changed: on, with saved steps newer than the ones in use."""
    if not doc.enabled:return 'Off'
    return 'On' if all((doc.get(key) or '')==(version.get(key) or '') for key in VERSION_FIELDS) else 'Changed'


@frappe.whitelist(methods=['GET'])
def providers(query='',after=None):
    """Return enabled AI Models with enabled provider accounts."""
    require_access(manage=True)
    if not isinstance(query,str) or len(query)>80 or (after is not None and (not isinstance(after,str) or len(after)>140)):
        frappe.throw('Invalid provider search')
    accounts = frappe.get_list('AI Provider Account', filters={'enabled': 1}, pluck='name', page_length=0)
    filters={'enabled':1, 'account':['in', accounts]}
    if after:filters['name']=['>',after]
    needle='%'+query.replace('\\','\\\\').replace('%','\\%').replace('_','\\_')+'%'
    rows=frappe.get_list('AI Model',filters=filters,
        or_filters=[['model_id','like',needle],['provider','like',needle]],
        fields=['name','provider','model_id as model'],order_by='name asc',page_length=31)
    return {'items':rows[:30],'next':rows[29].name if len(rows)>30 else None}


@frappe.whitelist(methods=['GET'])
def references(kind,query=''):
    """Search runtime values accepted by flow validation."""
    require_access(manage=True)
    if not isinstance(query,str) or len(query)>80:
        frappe.throw('Invalid reference search')
    if kind=='channel':
        needle='%'+query.replace('\\','\\\\').replace('%','\\%').replace('_','\\_')+'%'
        rows=frappe.get_list('Relay Channel',filters={'enabled':1},
            or_filters=[['name','like',needle],['account','like',needle]],
            fields=['name','account'],order_by='name asc',page_length=30)
        return [{'value':row.name,'label':' · '.join(filter(None,(row.name,row.account)))} for row in rows]
    if kind in ('ai_skill','team','user'):
        from relay_core.automation.channel import references as channel_references
        return channel_references(kind,query)
    if kind not in ('execution_user','business_doctype'):
        frappe.throw('Invalid flow reference')
    from relay_core.automation.settings import reference_options
    return reference_options(kind,query)


def own_identity(doc):
    """A flow that names nobody runs as the signed-in user, never as anybody else."""
    if not doc.execution_user:doc.execution_user=frappe.session.user


@frappe.whitelist(methods=['POST'])
def save(values,name=None):
    if name is not None and name != "":
        document_name(name)
    require_access(manage=True)
    features.require('flows')
    if isinstance(values,str):values=frappe.parse_json(values)
    if not isinstance(values,dict) or set(values)-FLOW_FIELDS:frappe.throw('Invalid flow fields')
    if 'nodes' in values:values=dict(values,nodes=json.dumps(definition(values['nodes'])))
    if 'settings' in values:values=dict(values,settings=json.dumps(waiting.check_settings(values['settings'])))
    doc=frappe.get_doc('Relay Flow',name) if name else frappe.new_doc('Relay Flow')
    doc.update(values);own_identity(doc);doc.save()
    return read(doc.name)


@frappe.whitelist(methods=['POST'])
def turn_on(values,name=None,remove_unused=0):
    """Save a campaign flow, publish it and switch it on. Refused: the errors by line, with the draft kept and a version
    in use still in use."""
    require_access(manage=True)
    features.require('flows')
    return put_on(values,name,frappe.utils.cint(remove_unused))


def put_on(values,name=None,remove_unused=0,check=None,keep=True):
    """`check(nodes, settings)` raises what the campaign that wants the flow would refuse. Without `keep` a refused flow is not
    saved either: nobody asked for a draft of it."""
    from relay_core.flows import attention,start_template
    if name:document_name(name)
    if isinstance(values,str):values=frappe.parse_json(values)
    if not isinstance(values,dict) or set(values)-FLOW_FIELDS:frappe.throw('Invalid flow fields')
    values={key:value for key,value in values.items() if key!='enabled'}
    nodes=values.get('nodes')
    if isinstance(nodes,str):nodes=frappe.parse_json(nodes)
    open_buttons=unsettled(nodes)
    if open_buttons:return {'saved':False,'on':False,'errors':open_buttons,'flow':None}
    if not keep:start_template.content(values.get('template_name'),values.get('language'),values.get('channel'),live=True)  # No Hub call while the flow is open.
    try:
        if remove_unused and nodes:values=dict(values,nodes=attention.used(definition(nodes,complete=False)))
        name=save(values,name or None)['name']
    except (ValueError,frappe.ValidationError) as error:
        if isinstance(error,frappe.DoesNotExistError):raise
        frappe.db.rollback()
        return {'saved':False,'on':False,'errors':[refused(error,nodes or ())],'flow':None}
    if keep:frappe.db.commit()  # The draft is kept, whatever publishing says.
    flow=read(name);nodes=definition(flow['nodes']);errors=[]
    if not flow['campaign']:errors.append(start_template.place('This flow does not start from a campaign. Publish it under Automation'))
    elif not flow['template_name']:errors.append({'step':'','part':'template','message':'Choose the message this flow starts from.'})
    errors=errors or start_template.errors(frappe._dict(flow),nodes,live=True) or flow['errors']
    try:
        if not errors and check:check(nodes,waiting.check_settings(flow['settings']))
        if not errors:
            publish(name);set_enabled(name,1)
    except (ValueError,frappe.ValidationError) as error:
        frappe.db.rollback()
        errors=[refused(error,nodes)]
    if errors and not keep:
        frappe.db.rollback()
        return {'saved':False,'on':False,'errors':errors,'flow':None}
    return {'saved':True,'on':not errors,'errors':errors,'flow':read(name)}


def unsettled(nodes):
    """The template buttons of a draft that lead nowhere yet, each as an error."""
    first=nodes[0] if isinstance(nodes,list) and nodes and isinstance(nodes[0],dict) else {}
    rows=first.get('choices') if first.get('kind')=='template' else None
    return [{'step':first.get('id') or '','part':'buttons','button':row['label'],'message':f"The button {row['label']} has no next step."}
            for row in rows if isinstance(row,dict) and isinstance(row.get('label'),str) and not row.get('next')] if isinstance(rows,list) else []


def refused(error,nodes):
    """An exception as one error of the screen, without the message box it may have left."""
    from relay_core.flows.start_template import place
    if isinstance(error,frappe.ValidationError) and frappe.local.message_log:frappe.clear_last_message()
    text=' '.join(html.unescape(frappe.utils.strip_html(str(error).replace('<br>',' '))).split())
    return place(text or 'This could not be saved',nodes)


@frappe.whitelist(methods=['POST'])
def validate_draft(values,name=None):
    """Validate a complete AI-authored draft without writing it."""
    if name is not None and name != "":
        document_name(name)
    require_access(manage=True)
    if isinstance(values,str):values=frappe.parse_json(values)
    if not isinstance(values,dict) or set(values)-FLOW_FIELDS:frappe.throw('Invalid flow fields')
    doc=frappe.get_doc('Relay Flow',name) if name else frappe.new_doc('Relay Flow')
    if 'settings' in values:values=dict(values,settings=json.dumps(waiting.check_settings(values['settings'])))
    doc.update(values);own_identity(doc)
    validate_flow(doc)
    nodes=definition(doc.nodes)
    return {
        'valid':True,
        'name':doc.name if name else None,
        'title':doc.title,
        'command':doc.command,
        'keywords':doc.keywords,
        'channel':doc.channel,
        'execution_user':doc.execution_user,
        'business_doctype':doc.business_doctype,
        'enabled':int(doc.enabled or 0),
        'nodes':nodes,
        'template_button':doc.get('template_button') or '',
        'settings':doc.settings,
        'template_name':doc.get('template_name'),
        'language':doc.get('language'),
        # Publishing refuses these; a draft may still have them.
        'problems':flow_problems(doc,nodes),
        'times':waiting.times(nodes),
    }


@frappe.whitelist(methods=['GET'])
def defaults():
    """What a new flow starts with: the signed-in user when flows can run as them, and the channel when there is only one."""
    from relay_core.flows.trial import only_channel
    require_access(manage=True)
    features.require('flows')
    user=frappe.session.user
    try:check_actor(frappe._dict(execution_user=user))
    except ValueError:user=''
    return {'execution_user':user,'channel':only_channel('flows') or '','campaign_channel':only_channel('campaign_flows') or ''}


@frappe.whitelist(methods=['POST'])
def publish(name):
    document_name(name)
    require_access(manage=True)
    features.require('flows')
    with locks.lock('relay-flow-publish-'+name,timeout=15,blocking_timeout=3):
        doc=frappe.get_doc('Relay Flow',name);doc.check_permission('write')
        validate_compatibility(doc, definition(doc.nodes))
        data={key:doc.get(key) for key in VERSION_FIELDS}
        version=frappe.get_doc({'doctype':'Relay Flow Version','flow':doc.name,**data,
                              'definition_hash':digest(json.dumps(data,sort_keys=True))})
        internal_save(version,new=True);doc.published_version=version.name
        internal_save(doc);frappe.db.commit()
    return read(name)


@frappe.whitelist(methods=['POST'])
def set_enabled(name,enabled):
    """Enable or disable a published flow through an explicit MCP-safe action."""
    document_name(name)
    require_access(manage=True)
    features.require('flows')
    if enabled not in (0,1,False,True,'0','1'):
        frappe.throw('Enabled must be 0 or 1')
    with locks.lock('relay-flow-state-'+name,timeout=15,blocking_timeout=3):
        doc=frappe.get_doc('Relay Flow',name);doc.check_permission('write')
        doc.enabled=int(str(enabled) in ('1','True'))
        doc.save()
    return read(name)


def route(message):
    context=context_of(message)
    from relay_core.business_access import reference
    business=reference(message)
    # The business record is part of the route. A shared Contact can therefore
    # never resume a workflow that belongs to another business timeline.
    return digest(conversation_key(message.channel,message.sender_endpoint or '',context),
        *(business or ('','')))


def matching(message):
    if message.get('legacy_source') or message.direction!='Incoming' or message.message_type not in ('',None,'text'):
        return None
    context=context_of(message)
    if context.get('provider') not in ('WhatsApp','Telegram','Email'):return None
    if context.get('provider')=='WhatsApp' and context.get('original_message_type')=='button':
        data=message.get('message_data') or {}
        if isinstance(data,str):data=json.loads(data)
        payload=data.get('selection_id') if isinstance(data,dict) and data.get('selection_type')=='template_button' else None
        if isinstance(payload,str) and payload:
            return frappe.db.get_value('Relay Flow',{'button_key':digest(message.channel,payload),'enabled':1},'name')
    command=(message.content or '').strip()
    first=(command.split() or [''])[0]
    if re.fullmatch(COMMAND,first):
        return frappe.db.get_value('Relay Flow',{'trigger_key':digest(message.channel,first),'enabled':1},'name')
    return keyword_map().get(message.channel,{}).get(' '.join(command.split()).casefold())


def active(key):
    """The conversation's open run. A run left unanswered for a week no longer captures replies."""
    since=frappe.utils.add_to_date(frappe.utils.now_datetime(),days=-RUN_DAYS)
    return frappe.db.get_value('Relay Flow Run',{'conversation_key':key,'status':['in',['Running','Waiting']],
        'creation':['>',since]},'name',order_by='name desc')


def claims(message):
    """A text can start a flow; any reply a step accepts (text, media, location, contact) continues one."""
    if message.get('legacy_source') or message.direction!='Incoming' or message.message_type not in CLAIMED_TYPES:
        return False
    if not features.is_enabled('flows'):
        return False
    try:
        context=context_of(message)
    except (ValueError,TypeError):
        return False
    if context.get('provider') not in ('WhatsApp','Telegram','Email') or context.get('group_id'):return False
    if message.message_type in ('',None,'text') and matching(message):
        return True
    key=route(message)
    return bool(active(key) or frappe.db.exists('Relay Flow Event', {'conversation_key': key, 'status': 'Pending'}))


@after_message_commit
def on_message(doc,method=None):
    from relay_core.automation.service import create_run
    return create_run(doc)


def create_event(doc):
    """Internal flow intent; only the shared inbound admission calls this."""
    if frappe.db.exists('Relay Flow Event',{'message':doc.name}):return
    event=frappe.get_doc({'doctype':'Relay Flow Event','message':doc.name,'message_hash':message_hash(doc),
                          'conversation_key':route(doc),'status':'Pending'})
    internal_save(event,new=True)
    # Ahead of the answers to a campaign; process keeps the order of one person's messages.
    frappe.enqueue('relay_core.flows.service.process',name=event.name,queue=QUEUE,enqueue_after_commit=True,at_front=True)


@frappe.whitelist(methods=['POST'])
def enqueue(message):
    require_access(manage=True)
    from relay_core.messaging import readable_source
    source,_,_=readable_source(message)
    on_message(source)
    return {'event':frappe.db.get_value('Relay Flow Event',{'message':message},'name')}


def scope(run,message, *, handoff=False, late=False):
    if run.get('campaign'):
        from relay_core.flows.campaign_runs import scope as campaign_scope
        return campaign_scope(run,message,handoff=handoff,late=late)
    statuses = ('Handoff',) if handoff else ('Running', 'Waiting')
    if run.status not in statuses:
        raise ValueError('Flow is no longer active')
    flow=frappe.get_doc('Relay Flow',run.flow)
    version=frappe.get_doc('Relay Flow Version',run.version)
    if not flow.enabled or version.flow!=flow.name:
        raise ValueError('Flow was disabled or version is invalid')
    check_actor(version)
    frappe.set_user(version.execution_user)
    from relay_core.messaging import readable_source
    source,channel,context=readable_source(message.name)
    from relay_core.automation.channel import enabled
    if not enabled(channel):
        raise ValueError('Channel automation is disabled')
    if channel.channel not in ('WhatsApp','Telegram','Email') or context.get('provider')!=channel.channel or context.get('group_id'):
        raise ValueError('Flow channel is unavailable')
    if source.direction!='Incoming' or channel.name!=version.channel or route(source)!=run.conversation_key:
        raise ValueError('Flow conversation changed')
    contact,_=readable_contact(source.relay_contact)
    if source.get('ticket'):
        from relay_core.tickets import check_episode
        from relay_core.automation.contracts import event_key
        admission = frappe.db.get_value('Relay Automation Run', {'event_key': event_key(run.start_message)},
            ['ticket', 'ownership_generation'], as_dict=True)
        if not admission or admission.ticket != source.ticket:
            raise ValueError('Flow episode changed')
        check_episode(admission)
    generation = int(run.generation or 0) + int(handoff)
    if bool(contact.automation_paused) != handoff or int(contact.automation_generation or 0) != generation:
        raise ValueError('A human has taken ownership of this conversation')
    from relay_core.business_access import reference,candidates
    target=(run.get('business_doctype'),run.get('business_name')) if run.get('business_name') else reference(source)
    if not target or target not in candidates(contact.name):raise ValueError('Flow business context is missing or ambiguous')
    if target[0]!=version.business_doctype:raise ValueError('Flow business type changed')
    if source.get('business_name') and target!=(source.business_doctype,source.business_name):raise ValueError('Flow message belongs to another business')
    from relay_core.business_access import business_document
    business_document(*target)
    return version,source,channel


def run_nodes(run,version):
    """The version's steps; a campaign run answers with the buttons of its campaign's template."""
    nodes=definition(version.nodes)
    if run.get('campaign'):
        from relay_core.flows.campaign_runs import setup, with_buttons
        nodes=with_buttons(nodes,setup(run.campaign)['buttons'])
    return nodes


def send(run,event,source,channel,text,key,choices=None,late=False):
    from relay_core.messaging import send as message_send, outgoing_flow
    if run.get('campaign') and not may_write(event,source,channel,late):return
    marker = {'name': run.name, 'version': run.version, 'generation': int(run.generation or 0)}
    if run.status == 'Handoff': marker['handoff'] = True
    if run.get('campaign'): marker['campaign'] = run.campaign
    if late: marker['late'] = True
    token = outgoing_flow.set(marker)
    try:
        if channel.channel=='Email':
            from relay_core.email import send as email_send
            result=email_send([source.sender_endpoint],'Flow update',text,message=source.name,request_key=key,auto_submitted=1)
        else:
            result=message_send(source.name,'choices' if choices else 'text',choices or {'text':text},key)
    finally:
        outgoing_flow.reset(token)
    if result.get('status')!='Submitted':raise RuntimeError('Delivery not confirmed')


def may_write(event,source,channel,late=False):
    """The publish check keeps texts inside the reply window; a late job still must not end the flow over a text the channel
    refuses. An answer that waited for long counts, but gets no reply any more."""
    from relay_core.service_window import accepts_text,is_old
    return not (event and event.message and is_old(source)) and (late or accepts_text(source,channel))


class StepFailed(ValueError):
    """Its text is shown as the reason why the run ended."""


class TicketFailed(StepFailed):
    """Nobody would know that the person waits, so staff are told."""


class StepLimit(StepFailed):
    pass


def flow_ticket(run, source, text):
    """The ticket of a flow step: the chat's conversation ticket, or an ordinary one for a person without a business
    record or a channel without a company."""
    from relay_core.tickets import ensure_episode, _save_episode
    actor, subject = frappe.session.user, text[:140].strip() or 'Conversation needs a person'
    try:
        frappe.set_user('Administrator')
        try:
            ticket = ensure_episode(source, owner=actor, subject=subject, reason=text)
            ticket.subject, ticket.brief = subject, text[:500]
            _save_episode(ticket)
            follow_ticket(run, source, ticket)
            return ticket
        except (frappe.PermissionError, frappe.ValidationError, ValueError):
            return ordinary_ticket(run, source, subject, text[:500], actor)
    except (frappe.PermissionError, frappe.ValidationError, ValueError) as error:
        raise TicketFailed('The ticket could not be made: ' + frappe.utils.strip_html(str(error))[:90]) from error
    finally:
        frappe.set_user(actor)


def follow_ticket(run, source, ticket):
    """A chat flow goes on under the ticket it made, so its next text is not taken for one of an older conversation."""
    if not run.get('campaign') and run.get('start_message'):
        from relay_core.automation.contracts import event_key
        admission = frappe.db.get_value('Relay Automation Run', {'event_key': event_key(run.start_message)}, 'name')
        if admission:
            frappe.db.set_value('Relay Automation Run', admission, {'ticket': ticket.name, 'ownership_generation': ticket.generation or 0},
                                update_modified=False)


def ordinary_ticket(run, source, subject, brief, actor):
    """One ticket per run, owned by the team of the record, the hand-over owner of the site, or the run-as user."""
    from relay_core import ticket_settings, tickets
    from relay_core.business_access import reference
    key = digest('flow-ticket', run.name)
    name = frappe.db.get_value('Relay Ticket', {'request_key': key}, 'name')
    if name:
        ticket = frappe.get_doc('Relay Ticket', name, for_update=True)
        if source.name not in {row.message for row in ticket.messages}:
            ticket.append('messages', {'message': source.name})
        if ticket_settings.is_closed(ticket):
            ticket.ticket_status = ticket_settings.status_of('Open')
        ticket.subject, ticket.brief = subject, brief
        return ticket.save()
    business = reference(source) or (None, None)
    ticket = frappe.get_doc({'doctype': 'Relay Ticket', 'subject': subject, 'brief': brief, 'request_key': key,
                             'business_doctype': business[0], 'business_name': business[1], 'messages': [{'message': source.name}]})
    ticket.assigned_to = tickets.team_assignee(ticket) or tickets.fallback_assignee(ticket) or actor
    return ticket.insert()  # Its new owner gets a notice.


def tell_staff(run, reason):
    """A notice to the hand-over owner and the run-as user: this person waits and has no ticket."""
    from frappe.desk.doctype.notification_log.notification_log import make_notification_logs
    person = frappe.db.get_value('Relay Contact', run.relay_contact, 'display_name') or run.get('destination') or 'A person'
    users = {frappe.db.get_single_value('Relay Settings', 'ai_handoff_owner'),
             frappe.db.get_value('Relay Flow Version', run.version, 'execution_user')}
    users = [user for user in sorted(filter(None, users)) if frappe.db.get_value('User', user, 'enabled')]
    make_notification_logs({'type': 'Alert', 'document_type': 'Relay Contact', 'document_name': run.relay_contact,
        'from_user': 'Administrator', 'link': '/relay#/messages?contact=' + (run.relay_contact or ''),
        'subject': frappe.utils.escape_html(f'{person} waits for a person, but the flow stopped. {reason}')}, users)


def visit(run,nodes,values,index):
    """Move the run to a step and count the visit; a loop stops at the step's repeat limit."""
    run.step=index
    if index<len(nodes):
        node=nodes[index];visits=values.setdefault('_visits',{})
        visits[node['id']]=visits.get(node['id'],0)+1
        if visits[node['id']]-values.get('_visits_before',{}).get(node['id'],0)>node.get('max_visits',DEFAULT_VISITS):
            raise StepLimit('Step '+node['id']+' repeated more than '+str(node.get('max_visits',DEFAULT_VISITS))+' times')
    run.values=json.dumps(values)


def step_key(run,node,values):
    """Stable per visit, so a retry reuses its delivery and action keys but a loop gets new ones."""
    count=values.get('_visits',{}).get(node['id'],1)
    return 'flow-'+run.name+'-'+node['id']+('-'+str(count) if count>1 else '')


def complete(run,outcome=''):
    run.status='Completed';run.outcome=outcome;run.due_at=None;run.ended_at=frappe.utils.now_datetime()
    internal_save(run)
    from relay_core.flows.campaign_runs import notify
    notify(run)


def arm(run,node,settings):
    """The run waits at this step: note since when, and when its first reminder or its limit is due."""
    now=frappe.utils.now_datetime()
    run.status='Waiting';run.reminders=0;run.tries=0;run.waiting_since=now;run.due_at=waiting.next_due(node,settings,now,0)


def staff_wrote(run,message):
    """Whether a typed text may answer a person of the team, who wrote in this chat after the flow's question."""
    from relay_core.flows.campaign_runs import as_object
    from relay_core.message_display import origins
    if as_object(message.get('message_data')).get('selection_id') or not run.get('waiting_since'):return False
    rows=frappe.get_all('Relay Message',filters={'relay_contact':message.relay_contact,'channel':message.channel,'direction':'Outgoing',
        'automatic':0,'status':['!=','Failed'],'creation':['>',run.waiting_since]},pluck='name',order_by='creation desc',limit_page_length=20)
    return any(not origin['automatic'] for origin in origins(rows).values()) if rows else False


def wrong_answer(run,event,nodes,values):
    """Count a wrong answer once per message. True when the step's limit sends the run to another step or to its end."""
    node=nodes[run.step];limit=node.get('wrong')
    if not limit:return False
    counts=values.setdefault('_wrong',{});place=step_key(run,node,values)
    if values.get('_wrong_event')!=event.name:
        counts[place]=counts.get(place,0)+1;values['_wrong_event']=event.name
        run.values=json.dumps(values);internal_save(run);frappe.db.commit()
    if counts[place]<limit['limit']:return False
    if limit.get('outcome'):
        complete(run,limit['outcome']);finish(event)
        return True
    visit(run,nodes,values,waiting.position(nodes,limit['next']))
    run.status='Running';run.due_at=None;event.input_applied=1
    internal_save(run);internal_save(event);frappe.db.commit()
    return True


def hint_once(run,event,source,channel,node,values):
    """Whether this message gets the hint of its question. In a campaign a question has one, however many messages come; the
    mark is saved before the hint goes out, and names the message, so a retry sends the same one again."""
    if not run.get('campaign'):return True
    hints=values.setdefault('_hinted',{});place=step_key(run,node,values)
    if place not in hints and may_write(event,source,channel):
        hints[place]=event.name;run.values=json.dumps(values);internal_save(run);frappe.db.commit()
    return hints.get(place)==event.name


def finish(event):
    event.status='Complete';event.reason='';internal_save(event);frappe.db.commit()


def _process(event):
    # A time limit that leads to a step has no message.
    message=frappe.get_doc('Relay Message',event.message) if event.message else None
    if message and message_hash(message)!=event.message_hash:raise ValueError('Input changed after it was queued')
    if event.run:
        run=frappe.get_doc('Relay Flow Run',event.run)
    else:
        current=active(event.conversation_key)
        flow_name=None if current else matching(message)
        if flow_name:
            flow=frappe.get_doc('Relay Flow',flow_name)
            contact=frappe.get_doc('Relay Contact',message.relay_contact)
            from relay_core.business_access import reference
            target=reference(message)
            if not target:raise ValueError('Flow business context is missing or ambiguous')
            run=frappe.get_doc({'doctype':'Relay Flow Run','flow':flow_name,'version':flow.published_version,
                'conversation_key':event.conversation_key,'start_message':message.name,'last_message':message.name,
                'relay_contact':message.relay_contact,'business_doctype':target[0],'business_name':target[1],
                'generation':contact.automation_generation or 0,
                'status':'Running','step':0})
            visit(run,definition(frappe.db.get_value('Relay Flow Version',flow.published_version,'nodes')),{},0)
            internal_save(run,new=True);event.input_applied=1
        elif current:
            run=frappe.get_doc('Relay Flow Run',current)
        else:
            event.status='Rejected';event.reason='No active flow';internal_save(event);frappe.db.commit();return
        event.run=run.name;internal_save(event);frappe.db.commit()
    from relay_core.flows import campaign_runs
    if run.get('campaign') and message:
        campaign_runs.show_sent(run)
        if not event.input_applied:campaign_runs.change(run,message)
    if run.status not in ('Running','Waiting'):
        if run.get('campaign') and message:campaign_runs.late(run,event,message)
        finish(event);return
    if not message and run.get('last_message'):message=frappe.get_doc('Relay Message',run.last_message)
    version,source,channel=scope(run,message)
    run.reason=''
    nodes=run_nodes(run,version);values=json.loads(run.get('values') or '{}')
    settings=waiting.check_settings(version.get('settings'))
    if run.get('campaign') and message and not event.input_applied:campaign_runs.adopt(run,message)
    if run.status=='Waiting' and not event.input_applied and not run.get('campaign') and (message.content or '').strip().casefold() in EXIT_WORDS:
        send(run,event,source,channel,'The current flow has been closed.',step_key(run,{'id':'exit'},values))
        run.status='Cancelled';run.reason='Closed by the customer';internal_save(run);finish(event);return
    if run.status=='Waiting' and not event.input_applied:
        node=nodes[run.step]
        try:
            tapped=campaign_runs.tapped(run,message,nodes,values) if run.get('campaign') else None
            value=parse_input(node,input_value(message,node) if tapped is None else tapped,{'message_type':message.message_type,'name':message.name})
        except campaign_runs.Repeated:
            finish(event);return
        except ValueError as error:
            if run.get('campaign'):  # Staff see what the person wrote, whatever the flow does next.
                campaign_runs.remark(values,message);run.values=json.dumps(values);campaign_runs.notify(run)
            if staff_wrote(run,message):  # The text may be for them; the question stays open.
                internal_save(run);finish(event);return
            if wrong_answer(run,event,nodes,values):
                if run.status=='Running':return _steps(event,run,message,nodes,values,settings)
                return
            internal_save(run)
            text=node.get('error_text') or ('Please select one of the given options.' if node['kind']=='template' else str(error)+'\n'+prompt(node,values))
            if hint_once(run,event,source,channel,node,values):send(run,event,source,channel,text,'flow-'+event.name+'-invalid')
            finish(event);return
        values[node['variable']]=values[LAST_INPUT]=value
        if run.get('campaign'):values.setdefault('_at',{})[node['variable']]=str(frappe.utils.now_datetime())
        visit(run,nodes,values,waiting.after_answer(nodes,run.step,value));run.status='Running';run.last_message=message.name;run.due_at=None
        event.input_applied=1;internal_save(run);internal_save(event);campaign_runs.notify(run);frappe.db.commit()
    elif run.status=='Waiting':
        finish(event);return
    _steps(event,run,message,nodes,values,settings)


def _steps(event,run,message,nodes,values,settings):
    """Bound one job to five side effects. Remaining steps resume from persisted state."""
    from relay_core.flows import campaign_runs
    for _ in range(5):
        if run.step>=len(nodes):
            complete(run);finish(event);return
        version,source,channel=scope(run,message)
        node=nodes[run.step];text=render(node['text'],values);key=step_key(run,node,values)
        if node['kind']=='end':
            if text.strip():send(run,event,source,channel,text,key+'-end')
            complete(run,node.get('outcome',''));finish(event);return
        if node['kind']=='condition':
            target=node['then'] if matches(node,values) else node['otherwise']
            visit(run,nodes,values,next(index for index,item in enumerate(nodes) if item['id']==target))
            internal_save(run);frappe.db.commit();continue
        if node['kind']=='wait':
            visit(run,nodes,values,next_step(nodes,run.step))
            event.next_attempt=frappe.utils.add_to_date(frappe.utils.now_datetime(),seconds=node['seconds'])
            run.reason='Waiting until '+str(event.next_attempt);internal_save(run)
            internal_save(event);frappe.db.commit();return
        if node['kind']=='input':
            send_prompt(run,event,source,channel,node,values,key+'-prompt');arm(run,node,settings);internal_save(run);finish(event);return
        if node['kind']=='reply' and node.get('template'):
            from relay_core.flows.template_sends import deliver
            from relay_core.service_window import is_old
            taken={} if event.message and is_old(source) else deliver([(run,values,node['template'],run.campaign_recipient+'-m'+str(run.step)+'-'+str(values['_visits'][node['id']]))])
            if not any(taken.values()):run.reason='The template '+node['template']['name']+' could not be sent'
        elif node['kind']=='reply':
            send(run,event,source,channel,text,key)
        elif node['kind']=='ticket':
            flow_ticket(run, source, text)
        elif node['kind']=='assign':
            from relay_core.automation.channel import assign_conversation
            assign_conversation(source.relay_contact if source else run.relay_contact, node.get('team'), node.get('user'))
        elif node['kind']=='ai_skill':
            if not run_skill(run,event,source,node,key):return
            if node.get('on_reply','Continue')=='Stop':
                complete(run);finish(event);return
        elif node['kind']=='action':
            from relay_core.flows.actions import execute
            result=execute(run,node,values,key)
            if node.get('variable'):values[node['variable']]=result
        elif node['kind']=='topic':
            from relay_core.topics import upsert
            sources=frappe.get_all('Relay Flow Event',filters={'run':run.name,'input_applied':1},pluck='message',order_by='name asc',limit_page_length=501)
            if len(sources)>500:raise ValueError('Topic contains too many messages')
            upsert(run.relay_contact,{'title':render(node['title'],values)[:140],
                'summary':text,'category':node.get('category',''),'status':node.get('status','Open'),
                'messages':list(dict.fromkeys([run.start_message]+sources))},source='Flow',source_key=key)
        elif node['kind']=='handoff':
            ticket = flow_ticket(run, source, text)  # First, so nobody is promised a person who does not know of it.
            if text.strip():send(run,event,source,channel,text,key+'-handoff')
            from relay_core.tickets import hold_episode
            hold_episode(ticket.name)
            run.status='Handoff';run.outcome=node.get('outcome') or (campaign_runs.HANDED_OVER if run.get('campaign') else '')
            run.ended_at=frappe.utils.now_datetime();internal_save(run);campaign_runs.notify(run);finish(event)
            return
        visit(run,nodes,values,next_step(nodes,run.step));internal_save(run);frappe.db.commit()
    frappe.enqueue('relay_core.flows.service.process',name=event.name,queue=QUEUE,enqueue_after_commit=True)


def process(name):
    actor=frappe.session.user
    event=frappe.get_doc('Relay Flow Event',name)
    from relay_core.flows.campaign_runs import conversation_lock
    lock=conversation_lock(event.conversation_key)
    # Busy: the event waits in its order. Who holds the lock wakes it, and so does the recovery every minute.
    if not lock.acquire():return
    try:
        frappe.db.commit()  # A fresh snapshot sees what the last holder of the lock committed.
        event.reload()
        if event.status!='Pending':return
        if not features.is_enabled('flows'):
            event.status='Rejected';event.reason='Flows are turned off';internal_save(event);frappe.db.commit();return
        if event.next_attempt and frappe.utils.get_datetime(event.next_attempt)>frappe.utils.now_datetime():return
        first=None
        pending=frappe.get_all('Relay Flow Event',filters={'conversation_key':event.conversation_key,'status':'Pending'},fields=['name','run'],order_by='name asc',limit_page_length=100)
        for item in pending:
            # An answer to a campaign flow that has ended is recorded, so it is processed.
            if item.run and frappe.db.get_value('Relay Flow Run',{'name':item.run,'campaign':['is','not set']},'status') in ('Completed','Handoff','Cancelled','Failed'):
                finished=frappe.get_doc('Relay Flow Event',item.name);finish(finished)
                continue
            first=item.name;break
        if first!=event.name:return
        try:_persist(event)
        except ChannelOff as error:
            frappe.db.rollback();event.reload()
            if event.status == 'Complete': return
            if is_old(event):reject(event,f'{error} for more than {WAIT_DAYS} days');return
            event.reason=str(error);event.next_attempt=frappe.utils.add_to_date(frappe.utils.now_datetime(),minutes=10)
            internal_save(event);frappe.db.commit()
        except QueueOverloaded:
            frappe.db.rollback();event.reload()
            if event.status == 'Complete': return
            event.next_attempt=frappe.utils.add_to_date(frappe.utils.now_datetime(),minutes=1)
            internal_save(event);frappe.db.commit()
        except (frappe.PermissionError,frappe.ValidationError,ValueError) as error:
            frappe.db.rollback();event.reload()
            if event.status == 'Complete': return
            reject(event,str(error) if isinstance(error,StepFailed) else 'Flow, input or conversation is no longer permitted',
                   tell=isinstance(error,TicketFailed))
        except Exception as error:
            frappe.db.rollback();event.reload()
            if event.status == 'Complete': return
            # A send without a confirmation is a RuntimeError; Hub may be away for a while.
            if event.run and frappe.db.get_value('Relay Flow Run',event.run,'campaign') and (
                    is_old(event) if isinstance(error,RuntimeError) else int(event.attempts or 0)+1>=TRIES):
                frappe.log_error(title='Flow step failed')
                reject(event,'A step of the flow failed again and again. The error log has the details',tell=True);return
            event.attempts=int(event.attempts or 0)+1
            event.reason='Step not confirmed; recovery reuses the same action key'
            event.next_attempt=frappe.utils.add_to_date(frappe.utils.now_datetime(),minutes=min(60,2**min(event.attempts,6)))
            internal_save(event)
            if event.run:frappe.db.set_value('Relay Flow Run',event.run,'reason',event.reason)
            frappe.db.commit()
        finally:
            frappe.set_user(actor)
            if event.status!='Pending':wake(event.conversation_key)
    finally:
        with suppress(LockError):lock.release()


def is_old(event):
    return frappe.utils.get_datetime(event.creation)<frappe.utils.add_to_date(frappe.utils.now_datetime(),days=-WAIT_DAYS)


def reject(event,reason,tell=False):
    event.status='Rejected';event.reason=reason[:140];internal_save(event)
    if event.run:cancel_run(event.run,event.reason)
    frappe.db.commit()
    if tell and event.run:
        try:tell_staff(frappe.get_doc('Relay Flow Run',event.run),reason);frappe.db.commit()
        except Exception:
            frappe.db.rollback();frappe.log_error(title='Staff could not be told about a stopped flow')


def _persist(event):
    """Many answers at once can meet in the database; the steps resume from their saved state with the same keys."""
    actor=frappe.session.user
    for attempt in range(10):
        try:return _process(event)
        except frappe.QueryDeadlockError:
            frappe.db.rollback();frappe.set_user(actor);event.reload()
            if attempt==9 or event.status!='Pending':raise
            time.sleep(random.uniform(.02,.1)*(attempt+1))


def cancel_run(name,reason):
    from relay_core.flows import campaign_runs
    run=frappe.get_doc('Relay Flow Run',name)
    if run.get('campaign') and run.status not in ('Running','Waiting'):return  # Only its late answer was refused.
    frappe.db.set_value('Relay Flow Run',name,'reason',reason)
    campaign_runs.end(run,campaign_runs.STOPPED if run.get('campaign') else '','Cancelled')


def wake(key):
    """A reply that arrived while its conversation was busy waits in order; start it now instead of at the next recovery pass."""
    following=frappe.db.get_value('Relay Flow Event',{'conversation_key':key,'status':'Pending'},'name',order_by='name asc')
    if following:
        frappe.enqueue('relay_core.flows.service.process',name=following,queue=QUEUE,job_id='relay-flow-'+following,deduplicate=True)


def recover():
    """Queue the waiting events again. After an outage in the middle of a campaign hundreds of people wait."""
    from relay_core.flows.due import start
    start()
    rows=frappe.get_all('Relay Flow Event',filters={'status':'Pending'},
        or_filters=[['next_attempt','is','not set'],['next_attempt','<=',frappe.utils.now_datetime()]],
        pluck='name',order_by='name asc',limit_page_length=BUSY if get_queue(QUEUE).count>BUSY else RECOVER)
    for name in rows:
        try:frappe.enqueue('relay_core.flows.service.process',name=name,queue=QUEUE,job_id='relay-flow-'+name,deduplicate=True)
        except QueueOverloaded:return  # No room now; the next run goes on.


def readable_run(run):
    if run.get('campaign'):
        # The campaign page shows every recipient to a manager; a chat is shown by its contact's rules.
        from relay_core.campaigns import campaign
        campaign(run.campaign)
        return (run.get('business_doctype'),run.get('business_name'))
    readable_contact(run.relay_contact)
    from relay_core.business_access import reference
    target = (run.business_doctype, run.business_name) if run.get('business_name') else None
    if not target and run.get('start_message'):
        source = frappe.get_doc('Relay Message', run.start_message)
        source.check_permission('read')
        target = reference(source)
    if not target:
        frappe.throw('Flow business context is unavailable', frappe.PermissionError)
    from relay_core.business_access import business_document
    business_document(*target)
    return target


@frappe.whitelist(methods=['GET'])
def runs(flow,after=None,with_total=0):
    """Runs of the flow by name, 30 per page, without the runs the user cannot read. `with_total` adds `total`, every run
    of the flow: an upper bound, because the chat and record checks run per row."""
    require_access(manage=True)
    read(flow)
    rows=frappe.get_all('Relay Flow Run',filters={'flow':flow,**({'name':['>',after]} if after else {})},
        fields=['name','relay_contact','business_doctype','business_name','start_message','status','step','reason','creation','campaign','destination','outcome'],order_by='name asc',limit_page_length=31)
    items=[]
    for row in rows[:30]:
        try:readable_run(row)
        except frappe.PermissionError:continue
        row['display_name']=frappe.db.get_value('Relay Contact',row.relay_contact,'display_name')
        items.append(row)
    page={'items':items,'next':rows[29].name if len(rows)>30 else None}
    if frappe.utils.cint(with_total):page['total']=frappe.db.count('Relay Flow Run',{'flow':flow})
    return page


@frappe.whitelist(methods=['POST'])
def cancel(name):
    document_name(name)
    require_access(manage=True)
    features.require('flows')
    run=frappe.get_doc('Relay Flow Run',name);readable_run(run)
    with locks.lock('relay-flow-conversation-'+run.conversation_key,timeout=10,blocking_timeout=3):
        run.reload()
        if run.status in ('Running','Waiting'):
            run.reason='Cancelled by an agent';internal_save(run)
            from relay_core.flows import campaign_runs
            campaign_runs.end(run,campaign_runs.STOPPED if run.get('campaign') else '','Cancelled')
        frappe.db.commit()
    return {'name':name,'status':run.status}


@frappe.whitelist(methods=['GET'])
def responses(name):
    document_name(name)
    require_access(manage=True)
    run=frappe.get_doc('Relay Flow Run',name);readable_run(run)
    read(run.flow)
    values=json.loads(run.get('values') or '{}')
    version=frappe.get_doc('Relay Flow Version',run.version)
    inputs={node['variable']:node['text'] for node in definition(version.nodes) if node['kind'] in waiting.WAITING}
    return {'name':run.name,'status':run.status,'contact':run.relay_contact,'business_doctype':run.get('business_doctype'),
            'business_name':run.get('business_name'),'start_message':run.start_message,'last_message':run.last_message,
            'responses':[{'field':key,'question':inputs.get(key,key),'answer':value} for key,value in values.items() if key in inputs]}


@frappe.whitelist(methods=['POST'])
def preview_legacy(graph):
    """Review conversion only. Saving and publishing remain explicit MCP actions."""
    require_access(manage=True)
    if isinstance(graph,str):
        if len(graph)>200000:frappe.throw('Legacy graph exceeds 200,000 characters')
        graph=frappe.parse_json(graph)
    if len(json.dumps(graph))>200000:frappe.throw('Legacy graph exceeds 200,000 characters')
    from relay_core.flows.legacy_graph import convert
    from relay_core.flows.actions import definitions
    result=convert(graph)
    registered=definitions(context='flow')
    missing=sorted({node['action'] for node in result['nodes'] if node['kind']=='action' and node['action'] not in registered})
    triggers=result['triggers']
    commands=[row.get('match') for row in triggers if isinstance(row,dict) and row.get('type')=='command']
    buttons=[row.get('match') for row in triggers if isinstance(row,dict) and row.get('type')=='template_button']
    if len(commands)!=1 or len(buttons)>1 or any(not isinstance(row,dict) or row.get('type') not in ('command','template_button') for row in triggers):frappe.throw('This import requires exactly one command and at most one template button trigger')
    result['command']=commands[0]
    result['template_button']=buttons[0] if buttons else ''
    result['missing_actions']=missing
    result['warnings']=['Review channel, execution user and business type before saving.',
                        'Imported flows remain disabled until reviewed and published.']
    return result
