"""Per-user read positions, folders and stars with business/assignment checks."""
import hashlib
import json
import frappe
from relay_core import features
from relay_core.permissions import require_access, readable_contact
from relay_core.api import page_size, validate_reference


def state_key(contact, user=None):
    return hashlib.sha256(((user or frappe.session.user)+':'+contact).encode()).hexdigest()


def validate_state(doc):
    require_access()
    if doc.user != frappe.session.user or doc.owner != frappe.session.user:
        frappe.throw('Conversation state belongs to its user', frappe.PermissionError)
    readable_contact(doc.relay_contact)
    previous = doc.get_doc_before_save()
    if doc.get('chat_views') != (previous.get('chat_views') if previous else None):
        frappe.throw('Chat positions are maintained by the inbox service', frappe.PermissionError)
    if (bool(doc.get('exact_reads')) != bool(previous.get('exact_reads') if previous else False) or (doc.get('read_baseline') or '') != (previous.get('read_baseline') or '' if previous else '')) and not getattr(frappe.flags,'relay_read_write',False):
        frappe.throw('Read evidence is maintained by the inbox service', frappe.PermissionError)
    if doc.state_key != state_key(doc.relay_contact): frappe.throw('Invalid conversation state key')
    if doc.folder:
        from relay_core.chat_folders import own_folder
        own_folder(doc.folder)
    if doc.last_read:
        validate_reference(doc.last_read,'MSG')
        message=frappe.get_doc('Relay Message',doc.last_read);message.check_permission('read')
        if message.relay_contact!=doc.relay_contact: frappe.throw('Read position belongs to another contact')
        previous=doc.get_doc_before_save()
        if previous and previous.last_read and previous.last_read>doc.last_read: doc.last_read=previous.last_read


@frappe.whitelist(methods=['POST'])
def update(contact, last_read=None, starred=None, folder=None):
    """Save the read cursor, star and folder of the session user's chat; called on every scroll and chat switch."""
    require_access(); readable_contact(contact)
    values={}
    if last_read is not None:
        validate_reference(last_read,'MSG')
        marker=frappe.get_doc('Relay Message',last_read);marker.check_permission('read')
        if marker.relay_contact!=contact:frappe.throw('Read position belongs to another contact')
        if not marker.get('legacy_source'):values['last_read']=last_read
    if starred is not None:
        if str(starred) not in ('0','1','True','False'): frappe.throw('Invalid starred flag')
        values['starred']=int(str(starred) in ('1','True'))
    if folder is not None:
        features.require('folders')
        if folder:
            from relay_core.chat_folders import own_folder
            own_folder(folder)
        values['folder']=folder or None
    from relay_core.conversation_state import fresh_write, save_state
    fresh_write(lambda: save_state(contact, values))
    return read(contact)


@frappe.whitelist(methods=['GET'])
def read(contact):
    require_access();readable_contact(contact)
    state=frappe.db.get_value('Relay Conversation State',{'state_key':state_key(contact)},['last_read','starred','folder','last_seen'],as_dict=True) or {}
    unread=unread_count(contact)
    assignment=frappe.db.get_value('Relay Conversation Assignment',{'relay_contact':contact},['team','assigned_to','assigned_by'],as_dict=True) or {}
    return dict(state, unread=unread, unread_more=False, assignment=assignment, can_assign=frappe.has_permission('Relay Conversation Assignment', 'write'))


MODES = ('all', 'unread', 'read', 'unlinked')
ROWS = ('contact', 'business')


@frappe.whitelist(methods=['GET'])
def directory(query='', before=None, after=None, starred=0, folder='', mode='all', team=None, medium=None, since=None, channel=None,
              channels=None, business_type=None, business_name=None, rows='contact', assigned=None, limit=30, with_total=0,
              reply=None, group=None, group_path=None):
    """Filter before pagination and expose only accessible conversation previews.

    `since` returns only conversations active at or after that time, so a live client can update the changed rows.
    `channels` narrows the list to some Relay Channels, such as WhatsApp numbers; `channel` is the one-channel form.
    `business_type` and `business_name` keep the chats of one business type or record; `none` keeps chats without one.
    Read keeps the chats without unread incoming messages for the session user; Unlinked keeps chats without a business record.
    `assigned='me'` keeps the chats assigned to the session user.
    `limit` sets the rows of a page, 1 to 200 (a `rows='business'` page keeps at most 100); it defaults to 30.
    `with_total` adds `total` to a contact page: the chats that match the filters and query on every page.
    A search matches every word of the name in any order, or a mobile number or email of the chat.
    `rows='business'` gives the Relay Chat rows: one per readable business record and one per chat whose messages name
    no record. Star, folder and team keep the rows whose last writer is such a chat. Its cursor is opaque and it pages
    forward only. Only these rows take `reply` (`needed`: the last message is incoming; `waiting`: it is outgoing and the
    chat has an open ticket) and `group` (the records of `business_type` whose first grouping field has that value)."""
    require_access()
    if not isinstance(query,str) or len(query)>80 or any(ord(c)<32 for c in query) or not isinstance(folder,str) or len(folder)>140 or bool(before)+bool(after)+bool(since)>1:
        frappe.throw('Invalid conversation search')
    if str(starred) not in ('0','1') or mode not in MODES or rows not in ROWS or rows=='business' and before or assigned not in (None,'','me'):
        frappe.throw('Invalid conversation filter')
    if rows=='contact' and (reply or group is not None or group_path is not None):
        frappe.throw('Invalid conversation filter')
    limit=page_size(limit)
    from pypika import Order
    from pypika.functions import Coalesce
    from relay_core.inbox_filters import business_filter, channel_names as chosen_channels
    contact=frappe.qb.DocType('Relay Contact')
    channel_names=chosen_channels(medium, channel, channels)
    business=business_filter(business_type, business_name)
    if rows=='business':
        if channel_names==[]:return {'items':[],'previous':None,'next':None}
        from relay_core import inbox_records
        return inbox_records.page(query=query, mode=mode, after=after, since=activity_time(since) if since else None,
                                  channels=channel_names, business_type=business_type, business_name=business_name,
                                  contacts=chosen_contacts(starred, folder, team, assigned), limit=limit, reply=reply,
                                  group=group, group_path=group_path)
    activity=Coalesce(contact.last_message_at,contact.creation)
    search=frappe.qb.get_query('Relay Contact',fields=['name','contact','display_name','last_message_at','creation'],filters={},
                               ignore_permissions=False,order_by='')
    search=filtered_contacts(search, channel_names, business, mode)
    search=chosen_states(search, starred, folder, team, assigned)
    if query.strip():
        from relay_core.inbox_records import contact_search
        search=search.where(contact_search(query))
    total=None
    if frappe.utils.cint(with_total):
        from relay_core.queue_counts import count
        total=count(search) if channel_names!=[] else 0
    if before or after:
        cursor=before or after;validate_reference(cursor,'CON');anchor,_=readable_contact(cursor)
        stamp=anchor.last_message_at or anchor.creation
        condition=((activity>stamp)|((activity==stamp)&(contact.name>cursor))) if before else ((activity<stamp)|((activity==stamp)&(contact.name<cursor)))
        search=search.where(condition)
    if since:
        search=search.where(activity>=activity_time(since))
    search=search.orderby(activity,order=Order.asc if before else Order.desc).orderby(contact.name,order=Order.asc if before else Order.desc)
    rows=search.limit(limit+1).run(as_dict=True) if channel_names!=[] else [];more=len(rows)>limit;page=rows[:limit]
    if before:page.reverse()
    items=directory_items(page,channel_names)
    result={'items':items,'previous':{'before':page[0].name} if page and (more if before else bool(after)) else None,
            'next':{'after':page[-1].name} if page and (bool(before) if before else more) else None}
    if total is not None:result['total']=total
    return result


def chosen_contacts(starred=0, folder='', team=None, assigned=None):
    """The visible chats in the user's folder, starred, of a team or assigned to the user; None when no such filter is set."""
    if not (folder or str(starred)=='1' or team or assigned):return None
    search=frappe.qb.get_query('Relay Contact',fields=['name'],ignore_permissions=False,order_by='')
    return [row[0] for row in chosen_states(search, starred, folder, team, assigned).run()]


def chosen_states(search, starred=0, folder='', team=None, assigned=None):
    """Keep the chats in the user's folder, starred chats, the chats assigned to a readable team or, with `assigned='me'`, to the user."""
    from pypika.terms import ExistsCriterion
    contact=frappe.qb.DocType('Relay Contact');saved=frappe.qb.DocType('Relay Conversation State')
    if folder: features.require('folders')
    if folder or str(starred)=='1':
        states=frappe.qb.from_(saved).select(1).where((saved.user==frappe.session.user)&(saved.relay_contact==contact.name))
        if folder:states=states.where(saved.folder==folder)
        if str(starred)=='1':states=states.where(saved.starred==1)
        search=search.where(ExistsCriterion(states))
    if team:
        if not isinstance(team,str) or len(team)>140:frappe.throw('Invalid team')
        from relay_core.teams import readable_filter_team
        readable_filter_team(team)
        assignment=frappe.qb.DocType('Relay Conversation Assignment')
        search=search.where(ExistsCriterion(frappe.qb.from_(assignment).select(1).where((assignment.relay_contact==contact.name)&(assignment.team==team))))
    if assigned:
        assignment=frappe.qb.DocType('Relay Conversation Assignment')
        search=search.where(ExistsCriterion(frappe.qb.from_(assignment).select(1).where((assignment.relay_contact==contact.name)&(assignment.assigned_to==frappe.session.user))))
    return search


def filtered_contacts(query, channels=None, business=None, mode='all'):
    """Narrow a Relay Contact query to the chosen channels, business record and read state.

    Unread and Read split the chats on unread incoming messages of the session user on those channels;
    Unlinked keeps the chats whose Frappe Contact links to no enabled business type."""
    from pypika.terms import ExistsCriterion
    contact=frappe.qb.DocType('Relay Contact')
    if channels:
        from relay_core.inbox_filters import channel_contacts
        endpoints=frappe.qb.DocType('Relay Contact Endpoint')
        query=query.where(ExistsCriterion(channel_contacts(channels).where(endpoints.relay_contact==contact.name)))
    if business is not None:
        query=query.where(business)
    if mode=='unlinked':
        links=frappe.qb.DocType('Dynamic Link');types=frappe.qb.DocType('Relay Contact Type')
        linked=(frappe.qb.from_(links).join(types).on((types.business_doctype==links.link_doctype)&(types.enabled==1))
                .select(1).where((links.parent==contact.contact)&(links.parenttype=='Contact')&(links.parentfield=='links')))
        query=query.where(contact.contact.isnull()|~ExistsCriterion(linked))
    if mode in ('unread','read'):
        message=frappe.qb.DocType('Relay Message')
        unseen=_unread_query(['relay_contact']).where(message.relay_contact==contact.name)
        if channels:unseen=unseen.where(message.channel.isin(channels))
        query=query.where(ExistsCriterion(unseen) if mode=='unread' else ~ExistsCriterion(unseen))
    return query


def activity_time(value):
    try:
        if not isinstance(value,str) or len(value)>32: raise ValueError
        return frappe.utils.get_datetime(value)
    except (TypeError, ValueError):
        frappe.throw('Invalid conversation activity time')


PREVIEW_FIELDS = ['name','relay_contact','content','message_data','transcript','channel','creation','sent_at','business_doctype','business_name']


def directory_items(rows, channels=None):
    """Previews, reads, unread counts and assignments for one page in a fixed number of queries.

    Rows come from the Relay Contact permission query, and every lookup here runs under the
    Relay Message and Relay Channel permission queries."""
    names=[row.name for row in rows]
    if not names: return []
    from relay_core.api import business_types
    configured=set(business_types())
    providers=dict(frappe.get_list('Relay Channel',fields=['name','channel'],as_list=True,order_by='',limit_page_length=0))
    from relay_core.contacts import linked_contacts
    linked = linked_contacts(names)
    latest=latest_messages(names,channels)
    states={row.relay_contact:row for row in frappe.get_all('Relay Conversation State',
        filters={'state_key':['in',[state_key(name) for name in names]]},fields=['relay_contact','starred','folder',*READ_FIELDS],order_by='')}
    unread=unread_counts({name:read_position(states.get(name)) for name in names},channels)
    from relay_core.endpoint_labels import contact_titles
    renamed=contact_titles({row.name:row.get('display_name') for row in rows})
    assignments={row.relay_contact:{'team':row.team,'assigned_to':row.assigned_to,'assigned_by':row.assigned_by} for row in frappe.get_all(
        'Relay Conversation Assignment',filters={'relay_contact':['in',names]},fields=['relay_contact','team','assigned_to','assigned_by'],order_by='')}
    items=[]
    for row in rows:
        last=latest.get(row.name) or {}
        if last.get('channel') not in providers: last={}
        state=states.get(row.name) or {}
        business=({'doctype':last['business_doctype'],'name':last['business_name']}
                  if last.get('business_doctype') in configured and last.get('business_name') else None)
        items.append(dict(row,**({'display_name':renamed[row.name]} if row.name in renamed else {}),unlinked=row.name not in linked,provider=providers.get(last.get('channel')),channel=last.get('channel'),business=business,assignment=assignments.get(row.name,{}),id=row.name,
                          starred=state.get('starred',0),folder=state.get('folder',''),
                          latest_preview=directory_preview(last),latest_at=last.get('sent_at') or last.get('creation'),
                          unread=unread.get(row.name,0),unread_more=False))
    return items


def latest_messages(contacts, channels=None):
    """The newest readable message of each conversation: one indexed LIMIT 1 lookup per contact in one statement."""
    if channels is not None and not channels: return {}
    from relay_core.timeline import page_query
    message=frappe.qb.DocType('Relay Message')
    base=page_query(PREVIEW_FIELDS,{'channel':['in',channels]} if channels is not None else {},1)
    parts=[base.where(message.relay_contact==contact) for contact in contacts]
    union=parts[0]
    for part in parts[1:]: union=union*part  # UNION ALL keeps each part's ORDER BY and LIMIT.
    return {row.relay_contact:row for row in union.run(as_dict=True)}


def directory_preview(message, limit=200):
    """Use the thread's plain text, with legacy content decoded for text rendering, up to `limit` characters."""
    from relay_core.message_display import business_choice_label
    label = business_choice_label(message)
    if label:
        return label
    from relay_core.messaging import object_value
    from relay_core.message_types import preview
    data = object_value(message.get('message_data') or {})
    if data.get('kind') and message.get('transcript'):
        return (preview(data) + ': ' + message['transcript'])[:limit]
    if data.get('kind'):
        return preview(data)[:limit]
    # Older messages have only sanitized HTML content. Decode after stripping tags;
    # API consumers must render this plain-text preview as text, never as HTML.
    from html import unescape
    from frappe.utils import strip_html
    return unescape(strip_html(message.get('content') or ''))[:limit]


@frappe.whitelist(methods=['GET'])
def presence(contact):
    require_access();relay,_=readable_contact(contact)
    cutoff=frappe.utils.add_to_date(frappe.utils.now_datetime(),seconds=-90)
    rows=frappe.get_all('Relay Conversation State',filters={'relay_contact':contact,'last_seen':['>',cutoff]},fields=['user'],order_by='last_seen desc',limit_page_length=11)
    candidates=[row.user for row in rows if row.user!=frappe.session.user]
    if not candidates:
        return {'users':[]}
    enabled_users={row.name:row.full_name for row in frappe.get_all(
        'User',filters={'name':['in',list(dict.fromkeys(candidates))],'enabled':1},
        fields=['name','full_name'],order_by='',limit_page_length=len(candidates))}
    users=[]
    for user in candidates:
        if user in enabled_users and relay.has_permission('read', user=user):
            users.append({'name':user,'full_name':enabled_users[user],'typing':bool(frappe.cache.get_value('relay-typing-'+state_key(contact,user)))})
            if len(users)>=10:break
    return {'users':users}


def message_created(doc, method=None):
    """Maintain the directory activity marker under the same insertion transaction."""
    contact=frappe.db.get_value('Relay Contact',doc.relay_contact,['last_message_at','last_message'],as_dict=True,for_update=True)
    if not contact:return
    stamp=frappe.utils.get_datetime(doc.get('sent_at') or doc.creation)
    old=frappe.utils.get_datetime(contact.last_message_at) if contact.last_message_at else None
    if old is None or stamp>old or stamp==old and doc.name>(contact.last_message or ''):
        frappe.db.set_value('Relay Contact',doc.relay_contact,{'last_message_at':stamp,'last_message':doc.name},update_modified=False)


def rebuild_activity(contact):
    """Bounded per-contact repair for upgrades; reads the latest historical message."""
    require_access(configure=True)
    from relay_core.timeline import page_query
    rows=page_query(['name','relay_contact','sent_at','creation'],{'relay_contact':contact},1).run(as_dict=True)
    if rows:message_created(rows[0])


@frappe.whitelist(methods=['POST'])
def typing(contact, active=1, message=None):
    if str(active) not in ('0','1','True','False'):
        frappe.throw('Invalid typing state')
    return show_typing(contact, str(active) in ('1','True'), message)


def show_typing(contact, active=True, message=None):
    """Show staff that the user types in the chat and, for a source message, show the customer the provider indicator.
    Provider failures never raise: the indicator is ephemeral."""
    require_access(); readable_contact(contact)
    target=whatsapp_channel=channel=None
    if message:
        from relay_core.messaging import readable_source
        source,channel,context=readable_source(message)
        if source.relay_contact!=contact:frappe.throw('Typing source belongs to another contact',frappe.PermissionError)
        from relay_core.whatsapp_presence import direct_channel
        whatsapp_channel=direct_channel(channel,context)
        if channel.channel=='Telegram' and context.get('provider')=='Telegram' and str(context.get('chat_id'))==source.sender_endpoint:
            from relay_core.automation.provenance import integer
            target={'chat_id':integer(context.get('chat_id')),'message_thread_id':integer(context['message_thread_id'],positive=True) if context.get('message_thread_id') else 0}
            target_key='relay-provider-typing:'+channel.name+':'+str(target['chat_id'])+':'+str(target['message_thread_id'])
    key = 'relay-typing-' + state_key(contact)
    if active:
        frappe.cache.set_value(key, True, expires_in_sec=8)
    else:
        frappe.cache.delete_value(key)
    from relay_core.realtime import contact_changed
    contact_changed(contact, 'presence')
    shown=False
    if target and active:
        # A shared NX lease coalesces agents and browser tabs for this destination.
        if frappe.cache.set(frappe.cache.make_key(target_key),'1',nx=True,ex=4):
            from relay_core import whatsapp
            from relay_core.hub_channels import hub_arguments
            try:whatsapp.client().call_tool('telegram.typing',hub_arguments(channel,target));shown=True
            except Exception:pass  # Ephemeral feedback must never block composing or retry.
    if whatsapp_channel and active:
        from relay_core import whatsapp_presence
        try:shown=bool(whatsapp_presence.typing(contact,whatsapp_channel))
        except Exception:frappe.log_error('WhatsApp typing indicator was not queued')
    return {'ok': True, 'shown': shown, 'channel': channel.channel if channel else None}


READ_FIELDS = ['exact_reads','last_read','read_baseline']


def read_position(state):
    """Messages after this name are unread: the exact-read baseline, else the legacy cursor."""
    state = state or {}
    return (state.get('read_baseline') if state.get('exact_reads') == 1 else state.get('last_read')) or ''


def _unread_query(fields, contact=None, position=None):
    """Unread incoming messages of the current user. For one contact the read position is a literal,
    so the relay_unread_messages index seeks straight to the unread rows."""
    query=unread_base(fields)
    if contact:
        if position is None:
            position=read_position(frappe.db.get_value('Relay Conversation State',{'state_key':state_key(contact)},READ_FIELDS,as_dict=True))
        return contact_unread(query,contact,position)
    from pypika.functions import Coalesce
    message=frappe.qb.DocType('Relay Message');saved=frappe.qb.DocType('Relay Conversation State')
    query=query.left_join(saved).on((saved.relay_contact==message.relay_contact)&(saved.user==frappe.session.user))
    legacy=(Coalesce(saved.exact_reads,0)==0)&(message.name>Coalesce(saved.last_read,''))
    exact=(saved.exact_reads==1)&(message.name>Coalesce(saved.read_baseline,''))
    return query.where(legacy|exact)


def unread_base(fields):
    """Readable incoming live messages the user has not read individually."""
    message=frappe.qb.DocType('Relay Message');evidence=frappe.qb.DocType('Relay Message Read')
    query=frappe.qb.get_query('Relay Message',fields=fields,filters={'direction':'Incoming','legacy_source':['is','not set']},
                              ignore_permissions=False,order_by='')
    # Anti-join on the unique (user, message) read: one index probe per message.
    query=query.left_join(evidence).on((evidence.message==message.name)&(evidence.user==frappe.session.user))
    return query.where(evidence.name.isnull())


def contact_unread(base, contact, position):
    message=frappe.qb.DocType('Relay Message')
    return base.where(message.relay_contact==contact).where(message.name>position)


def unread_counts(positions, channels=None):
    """Unread message count per contact for a page: one seek per contact from its read position, in one statement."""
    if not positions or channels is not None and not channels: return {}
    from pypika.functions import Count
    message=frappe.qb.DocType('Relay Message')
    base=unread_base(['relay_contact'])
    if channels is not None: base=base.where(message.channel.isin(channels))
    union=None
    for contact,position in positions.items():
        unseen=contact_unread(base,contact,position).as_('unseen')
        part=frappe.qb.from_(unseen).select(unseen.relay_contact,Count('*')).groupby(unseen.relay_contact)
        union=part if union is None else union*part
    return {contact:int(total) for contact,total in union.run()}


def unread_count(contact, channel=None, channels=None):
    from pypika.functions import Count
    query = _unread_query(['name'], contact)
    if channel:
        query = query.where(frappe.qb.DocType('Relay Message').channel == channel)
    if channels is not None:
        query = query.where(frappe.qb.DocType('Relay Message').channel.isin(channels))
    return int(frappe.qb.from_(query.as_('unseen')).select(Count('*')).run()[0][0])


@frappe.whitelist(methods=['GET'])
def view_state(contact, channel=None):
    require_access(); readable_contact(contact)
    raw = frappe.db.get_value('Relay Conversation State', {'state_key':state_key(contact)}, 'chat_views')
    views = json.loads(raw) if isinstance(raw, str) else (raw or {})
    if channel is None: channel=views.get('_active','')
    if channel:
        validate_reference(channel, 'CH')
        frappe.get_doc('Relay Channel', channel).check_permission('read')
    state = {'channel': channel, 'first_unread': first_unread(contact, channel)}
    position = views.get(channel or 'combined') or {}
    if position.get('name'):
        doc = frappe.get_doc('Relay Message', position['name']); doc.check_permission('read')
        frappe.get_doc('Relay Channel', doc.channel).check_permission('read')
        if doc.relay_contact == contact and (not channel or doc.channel == channel):
            state.update(position)
    return state


def first_unread(contact, channel=None):
    """Oldest unread message in thread order, where the conversation opens."""
    from relay_core.timeline import timeline_time
    message = frappe.qb.DocType('Relay Message')
    query = _unread_query(['name'], contact)
    if channel:
        query = query.where(message.channel == channel)
    rows = query.orderby(timeline_time()).orderby(message.name).limit(1).run()
    return rows[0][0] if rows else None


@frappe.whitelist(methods=['POST'])
def save_view(contact, message, channel='', offset=0, at_bottom=0):
    require_access(); readable_contact(contact); validate_reference(message, 'MSG')
    doc = frappe.get_doc('Relay Message', message); doc.check_permission('read')
    frappe.get_doc('Relay Channel', doc.channel).check_permission('read')
    if doc.relay_contact != contact or channel and doc.channel != channel:
        frappe.throw('Chat position belongs to another conversation', frappe.PermissionError)
    try: offset = float(offset)
    except (ValueError, TypeError): frappe.throw('Invalid viewport offset')
    if not -2000 <= offset <= 2000 or str(at_bottom) not in ('0','1'):
        frappe.throw('Invalid viewport position')
    view = {'name':message,'offset':offset,'atBottom':str(at_bottom)=='1'}
    from relay_core.conversation_state import fresh_write, save_chat_view
    fresh_write(lambda: save_chat_view(contact, channel, view))
    return {'saved':True}

