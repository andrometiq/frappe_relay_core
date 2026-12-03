"""Permission-filtered WhatsApp timeline for one business record."""
import hashlib
import json
import frappe
from relay_core.permissions import require_access, readable_contact
from relay_core.api import page_size, validate_reference
from relay_core.business_access import require_type, business_document, allowed_types
from relay_core.conversation_state import fresh_write
from relay_core.message_reads import insert_reads
from relay_core import locks


def check_type(doctype):
    require_access()
    require_type(doctype)


def state_key(doctype, name, user=None):
    identity=json.dumps([user or frappe.session.user,doctype,name],separators=(',',':'))
    return hashlib.sha256(identity.encode()).hexdigest()


def validate_state(doc):
    require_access()
    if doc.user!=frappe.session.user or doc.owner!=frappe.session.user:
        frappe.throw('Business conversation state belongs to its user',frappe.PermissionError)
    check_type(doc.business_doctype)
    business_document(doc.business_doctype, doc.business_name)
    if doc.state_key!=state_key(doc.business_doctype,doc.business_name):
        frappe.throw('Invalid business conversation state key')
    if doc.last_read:
        page=messages(doc.business_doctype,doc.business_name,names=[doc.last_read],limit=1)
        if not page['items']:
            frappe.throw('Read position belongs to another business conversation',frappe.PermissionError)


def _state(doctype,name,*,create=False,lock=False):
    key=state_key(doctype,name)
    state_name=frappe.db.get_value('Relay Business Conversation State',{'state_key':key},'name',for_update=lock)
    if state_name:return frappe.get_doc('Relay Business Conversation State',state_name)
    if not create:return None
    return frappe.get_doc({'doctype':'Relay Business Conversation State','state_key':key,
        'user':frappe.session.user,'business_doctype':doctype,'business_name':name})


def _position(value):
    raw=json.loads(value) if isinstance(value,str) else (value or {})
    return raw if isinstance(raw,dict) else {}


def _assert_messages(doctype,name,names):
    if isinstance(names,str):names=frappe.parse_json(names)
    if not isinstance(names,list) or not names or len(names)>50 or any(not isinstance(item,str) for item in names):
        frappe.throw('Choose between 1 and 50 visible messages')
    unique=list(dict.fromkeys(names))
    page=messages(doctype,name,names=unique,limit=len(unique))
    rows={row['name']:row for row in page['items']}
    if set(rows)!=set(unique):
        frappe.throw('A message belongs to another business conversation',frappe.PermissionError)
    return unique,rows


def changed(doctype,name,kind='reads',messages=None,receipt=False,change=None):
    from relay_core.realtime import conversation_event
    frappe.publish_realtime('relay_changed',conversation_event(kind,messages,receipt,change),doctype=doctype,docname=name,after_commit=True)


@frappe.whitelist(methods=['GET'])
def view_state(doctype,name):
    check_type(doctype);business_document(doctype, name)
    state=_state(doctype,name)
    if not state:return {}
    position=_position(state.chat_view)
    if position.get('name'):
        try:_assert_messages(doctype,name,[position['name']])
        except (frappe.PermissionError,frappe.ValidationError):return {}
    return dict(position,last_read=state.last_read)


@frappe.whitelist(methods=['POST'])
def save_view(doctype,name,message,offset=0,at_bottom=0):
    check_type(doctype);business_document(doctype, name)
    validate_reference(message,'MSG');_assert_messages(doctype,name,[message])
    try:offset=float(offset)
    except (ValueError,TypeError):frappe.throw('Invalid viewport offset')
    if not -2000<=offset<=2000 or str(at_bottom) not in ('0','1'):
        frappe.throw('Invalid viewport position')
    key=state_key(doctype,name)
    def write():
        state=_state(doctype,name,create=True,lock=True)
        state.chat_view=json.dumps({'name':message,'offset':offset,'atBottom':str(at_bottom)=='1'})
        state.last_seen=frappe.utils.now_datetime()
        state.save(ignore_permissions=True);frappe.db.commit()
    with locks.lock('relay-business-inbox-'+key,timeout=10,blocking_timeout=3):
        fresh_write(write)
    return {'saved':True}


@frappe.whitelist(methods=['POST'])
def mark_visible(doctype,name,messages,last_read=None):
    check_type(doctype);business_document(doctype, name)
    names,rows=_assert_messages(doctype,name,messages)
    if last_read is not None and last_read not in names:frappe.throw('Read cursor must be visible')
    key=state_key(doctype,name)
    def write():
        state=_state(doctype,name,create=True,lock=True)
        if last_read and (not state.last_read or last_read>state.last_read):state.last_read=last_read
        state.last_seen=frappe.utils.now_datetime();state.save(ignore_permissions=True)
        if insert_reads([(rows[message]['relay_contact'],message) for message in names]):changed(doctype,name)
        from relay_core.relay_chats import mark_read
        mark_read((doctype,name))
        frappe.db.commit()
        return state.last_read
    with locks.lock('relay-business-inbox-'+key,timeout=15,blocking_timeout=3):
        cursor=fresh_write(write)
    return {'marked':names,'last_read':cursor}


@frappe.whitelist(methods=['GET'])
def presence(doctype,name):
    check_type(doctype);business_document(doctype, name)
    cutoff=frappe.utils.add_to_date(frappe.utils.now_datetime(),seconds=-90)
    rows=frappe.get_all('Relay Business Conversation State',filters={'business_doctype':doctype,'business_name':name,
        'last_seen':['>',cutoff]},fields=['user'],order_by='last_seen desc',limit_page_length=11)
    users=[]
    for row in rows:
        if row.user==frappe.session.user or not frappe.db.get_value('User',row.user,'enabled'):continue
        if doctype not in allowed_types(row.user):continue
        users.append({'name':row.user,'full_name':frappe.db.get_value('User',row.user,'full_name'),
            'typing':bool(frappe.cache.get_value('relay-business-typing-'+state_key(doctype,name,row.user)))})
    return {'users':users[:10]}


@frappe.whitelist(methods=['POST'])
def typing(doctype,name,contact,active=1,message=None):
    """Publish an agent typing state inside one permission-checked business room."""
    check_type(doctype);business_document(doctype, name)
    if str(active) not in ('0','1','True','False'):
        frappe.throw('Invalid typing state')
    readable_contact(contact)
    from relay_core.business_access import candidates,reference
    if (doctype,name) not in candidates(contact):
        frappe.throw('Contact is not linked to this business conversation',frappe.PermissionError)
    if message:
        validate_reference(message,'MSG')
        source=frappe.get_doc('Relay Message',message);source.check_permission('read')
        if source.relay_contact!=contact or reference(source)!=(doctype,name):
            frappe.throw('Typing source belongs to another business conversation',frappe.PermissionError)
    key='relay-business-typing-'+state_key(doctype,name)
    if str(active) in ('1','True'):
        frappe.cache.set_value(key,True,expires_in_sec=8)
    else:
        frappe.cache.delete_value(key)
    changed(doctype,name,'presence')
    if message and str(active) in ('1','True'):
        from relay_core import whatsapp_presence
        from relay_core.messaging import readable_source
        try:
            _,channel,context=readable_source(message)
            if whatsapp_presence.direct_channel(channel,context):whatsapp_presence.typing(contact,channel.name)
        except Exception:frappe.log_error('WhatsApp typing indicator was not queued')
    return {'ok':True}


def _linked_contacts(doctype, name, query='', limit=31):
    if not isinstance(query,str) or len(query)>80 or any(ord(c)<32 for c in query):
        frappe.throw('Invalid contact search')
    filters=[['Dynamic Link','link_doctype','=',doctype],['Dynamic Link','link_name','=',name]]
    options={}
    if query.strip():
        pattern='%'+query.strip().replace('\\','\\\\').replace('%','\\%').replace('_','\\_')+'%'
        options['or_filters']=[['Contact',field,'like',pattern]
            for field in ('name','full_name','mobile_no','phone','email_id')]
    return frappe.get_all('Contact', filters=filters,
        fields=['name','full_name','mobile_no','phone','email_id'], order_by='name asc',
        page_length=limit, distinct=True, **options)


@frappe.whitelist(methods=['GET'])
def context(doctype,name):
    check_type(doctype);doc=business_document(doctype, name)
    from relay_core.business_groups import title_field
    title=doc.get(title_field(doctype)) or name
    contacts=_linked_contacts(doctype,name,limit=101)
    from relay_core.business_groups import configuration
    fields = configuration(doctype)
    from relay_core.business_types import profile, type_label
    return {'name':name,'title':title,'doctype':doctype,'doctype_label':type_label(doctype),'profile':profile(doc),
            'grouping_value':doc.get(fields[0]) if fields else '',
            'groups': [{'fieldname': field, 'value': doc.get(field) or ''} for field in fields],
            'contact_count':min(len(contacts),100),'contact_count_limited':len(contacts)>100}


@frappe.whitelist(methods=['GET'])
def records(doctype, query='', after=None, limit=30, with_total=0):
    """Records of `doctype` the user reaches whose name matches `query`; `with_total` adds `total` on every page."""
    check_type(doctype)
    limit=page_size(limit)
    if not isinstance(query,str) or len(query)>80 or any(ord(c)<32 for c in query):
        frappe.throw('Invalid business record search')
    if after is not None and (not isinstance(after,str) or len(after)>140):
        frappe.throw('Invalid business record cursor')
    pattern='%'+query.replace('\\','\\\\').replace('%','\\%').replace('_','\\_')+'%'
    from pypika.terms import LiteralValue
    from relay_core.business_access import record_query
    reached=LiteralValue(f'`tab{doctype}`.name IN ({record_query(doctype)})')
    page={}
    if frappe.utils.cint(with_total):
        from relay_core.queue_counts import count
        page['total']=count(frappe.qb.get_query(doctype,filters=[['name','like',pattern]],fields=['name'],order_by='').where(reached))
    filters=[['name','like',pattern]]
    if after:filters.append(['name','>',after])
    rows=frappe.qb.get_query(doctype,filters=filters,fields=['name'],order_by='name asc',limit=limit+1).where(reached).run(as_dict=True)
    return {'items':rows[:limit], 'next':rows[limit-1].name if len(rows)>limit else None, **page}


def timeline_scope(doctype, name):
    """(linked Relay Contacts query, Relay Message condition) of the record's timeline.

    Only this business's messages belong in its timeline. Messages without a business
    belong here only for contacts whose only or primary link is this record."""
    relay=frappe.qb.DocType('Relay Contact');link=frappe.qb.DocType('Dynamic Link')
    linked=(frappe.qb.from_(relay).join(link).on(relay.contact==link.parent).select(relay.name)
            .where((link.parenttype=='Contact') & (link.parentfield=='links') &
                   (link.link_doctype==doctype) & (link.link_name==name)))
    message=frappe.qb.DocType('Relay Message')
    unstamped=message.business_name.isnull() | (message.business_name=='')
    scope=((message.business_doctype==doctype)&(message.business_name==name)) | (unstamped & message.relay_contact.isin(
        resolved_contacts(doctype,name,linked) or ['']))
    return linked,scope


def resolved_contacts(doctype, name, linked):
    from relay_core.business_access import primary
    return [row[0] for row in linked.limit(500).run() if primary(row[0]) == (doctype, name)]


@frappe.whitelist(methods=['GET'])
def messages(doctype, name, before=None, after=None, channel=None, limit=50, from_date=None, to_date=None, medium=None, names=None, query=None, since=None,
             sender_endpoint=None):
    """One page of the record's timeline; `channel` and `sender_endpoint` keep one thread."""
    check_type(doctype)
    if not isinstance(name,str) or not name or len(name)>140:
        frappe.throw('Choose a business record')
    business_document(doctype, name)
    if sum(bool(value) for value in (before, after, since)) > 1:frappe.throw('Choose one message cursor')
    for value,prefix in ((before,'MSG'),(after,'MSG'),(since,'MSG'),(channel,'CH')):
        if value is not None:validate_reference(value,prefix)
    if isinstance(limit,bool) or not str(limit).isdigit() or not 1<=int(limit)<=100:
        frappe.throw('Message limit must be between 1 and 100')
    limit=int(limit)
    linked,scope=timeline_scope(doctype,name)
    message=frappe.qb.DocType('Relay Message')
    filters={}
    if channel:filters['channel']=channel
    if sender_endpoint is not None:
        if not isinstance(sender_endpoint,str) or not 1<=len(sender_endpoint)<=200 or any(ord(c)<32 for c in sender_endpoint):
            frappe.throw('Invalid conversation endpoint')
        filters['sender_endpoint']=sender_endpoint
    if query is not None:
        if not isinstance(query,str) or len(query)>100 or any(ord(c)<32 for c in query):frappe.throw('Invalid message search')
    if names is not None:
        names=frappe.parse_json(names) if isinstance(names,str) else names
        if not isinstance(names,list) or not 1<=len(names)<=50:frappe.throw('Refresh between 1 and 50 messages')
        for item in names:validate_reference(item,'MSG')
        filters['name']=['in',names]
    fields=['name','relay_contact','channel','content','direction','status','creation','sent_at','provider_context',
            'message_type','message_data','reactions','edited_at','transcript','transcript_status','delivery_error','provider_id','sender_endpoint','send_group','legacy_author']
    # Frappe applies role/user permissions and the assignment query hook before LIMIT.
    from relay_core.timeline import page_query
    query=page_query(fields,filters,limit+1,before,since or after,ingestion=bool(since),search=query or '')
    if from_date is not None or to_date is not None:
        from relay_core.prepared_reports import date_range
        from pypika.functions import Coalesce
        start, end = date_range(from_date, to_date)
        timestamp = Coalesce(message.sent_at, message.creation)
        query = query.where((timestamp >= start) & (timestamp < end))
    if medium not in (None, '', 'WhatsApp', 'Telegram', 'Email'):frappe.throw('Unsupported business inbox channel')
    channels=frappe.qb.DocType('Relay Channel')
    available=frappe.qb.from_(channels).select(channels.name)
    if medium:available=available.where(channels.channel==medium)
    query=query.where(message.channel.isin(available))
    watermark = []
    if not since and names is None:
        watermark = (page_query(['name'],filters,1,ingestion=True).where(message.relay_contact.isin(linked)).where(scope)
            .where(message.channel.isin(available)).run(as_dict=True))
    rows=query.where(message.relay_contact.isin(linked)).where(scope).run(as_dict=True)
    more=len(rows)>limit;page=rows[:limit]
    if not after and not since:page.reverse()
    readable={};items=[];channel_docs={}
    for row in page:
        if row.relay_contact not in readable:
            try:
                contact,_=readable_contact(row.relay_contact)
                readable[row.relay_contact]={
                    'label': contact.display_name or contact.name,
                    'frappe_contact': contact.contact or '',
                }
            except frappe.PermissionError:
                readable[row.relay_contact]=None
        if readable[row.relay_contact] is None:continue
        if row.channel not in channel_docs:
            channel_docs[row.channel] = frappe.get_doc('Relay Channel', row.channel)
            channel_docs[row.channel].check_permission('read')
        identity=readable[row.relay_contact]
        items.append(dict(row,contact_label=identity['label'],frappe_contact=identity['frappe_contact']))
    from relay_core.endpoint_labels import contact_titles
    renamed=contact_titles({name:identity['label'] for name,identity in readable.items() if identity})
    for item in items:
        item['contact_label']=renamed.get(item['relay_contact']) or item['contact_label']
    from relay_core.message_display import add_senders, decorate_messages
    add_senders(decorate_messages(items, channel_docs))
    cursor = page[-1].name if since and page else since if since else watermark[0].name if watermark else 'RELAY-MSG-0000000000'
    return {'items':items,'has_more':more,'ingestion_cursor':cursor,'first':page[0].name if page else None,'last':page[-1].name if page else None}


@frappe.whitelist(methods=['GET'])
def message_context(doctype,name,message,limit=25):
    validate_reference(message,'MSG')
    if isinstance(limit,bool) or not str(limit).isdigit() or not 1<=int(limit)<=50:frappe.throw('Context limit must be between 1 and 50')
    limit=int(limit)
    target=messages(doctype,name,names=[message],limit=1)
    if not target['items']:frappe.throw('Message is not available in this business conversation',frappe.PermissionError)
    older=messages(doctype,name,before=message,limit=limit)
    newer=messages(doctype,name,after=message,limit=limit)
    items=older['items']+target['items']+newer['items']
    return {'items':items,'first':items[0]['name'],'last':items[-1]['name'],
            'has_more':older['has_more'],'has_newer':newer['has_more'],'anchor':message}


@frappe.whitelist(methods=['GET'])
def contacts(doctype, name, query=''):
    check_type(doctype)
    business_document(doctype, name)
    rows=_linked_contacts(doctype,name,query,31)
    from relay_core.contacts import contact_emails
    from relay_core.identity import phone_number
    from relay_core.conversation_start import numbers_held_elsewhere
    emails=contact_emails([row.name for row in rows[:30] if not row.email_id])
    phones={row.name:(row.mobile_no or row.phone or '').strip() for row in rows[:30]}
    elsewhere=numbers_held_elsewhere({name:{phone_number(phone)}-{None} for name,phone in phones.items() if phone})
    result=[]
    for row in rows[:30]:
        phone=phones[row.name]
        email=row.email_id or emails.get(row.name,'')
        result.append({'value':row.name,'label':row.full_name or row.name,'phone':phone,'email':email,
                       'description':' · '.join(value for value in (phone,email) if value),'has_phone':bool(phone),
                       'number_elsewhere':row.name in elsewhere})
    return {'items':result,'has_more':len(rows)>30}
