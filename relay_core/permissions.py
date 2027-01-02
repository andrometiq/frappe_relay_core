"""Server-side Relay authorization. DocPerm decides DocType access; one row rule decides conversations."""
USER = 'Relay Communication User'
TEAM_USER = 'Relay Communication Team User'
MANAGER = 'Relay Communication Manager'
HUB_SERVICE = 'Relay Hub Service'
# An external AI's user: with Relay Communication User it manages templates, events and knowledge and reads the persona.
AI_AGENT = 'Relay AI Agent'
# Adds to a Relay user: writes management instructions and reads AI memory, without any other manager right.
AI_ADMIN = 'Relay AI Admin'
# Adds to a Relay user: creates, changes and deletes WhatsApp templates and uploads their media, and nothing else.
TEMPLATE_MANAGER = 'Relay Template Manager'
# An API reader of every conversation: it never sends or changes anything.
READ_ONLY = 'Relay Read Only'
# Marks an MCP user that answers one customer turn: its tools act only inside that turn's chat (mcp_tools.scope).
SCOPED_AGENT = 'Relay Scoped Agent'
# Only these roles change or send in Relay. Any other user, even with DocPerm read through another role, only reads.
WRITE_ROLES = frozenset({USER, TEAM_USER, MANAGER, AI_AGENT, HUB_SERVICE, 'System Manager'})
MCP_METHOD = 'relay_core.mcp.endpoint'
# Managers read every record of every enabled business type, whatever their teams. So does a pure reader (is_read_only).
ALL_RECORDS_ROLES = frozenset({MANAGER, 'System Manager'})
# Legacy team endpoints retain these roles; business access is owned by business_access.
ALL_TEAMS_ROLES = frozenset({TEAM_USER, MANAGER, 'System Manager'})


def sees_all_teams(user=None):
    import frappe
    user = user or frappe.session.user
    return user == 'Administrator' or bool(ALL_TEAMS_ROLES.intersection(frappe.get_roles(user)))


def readable_contact(name):
    """Relay roles decide who sees a conversation; the Frappe Contact is read for its name only."""
    import frappe
    from relay_core.business_access import document_name
    document_name(name)
    relay = frappe.get_doc('Relay Contact', name); relay.check_permission('read')
    return relay, frappe.get_doc('Contact', relay.contact)


def permitted_document(doctype, name, ptype='read'):
    """The document after the DocType access and document permission checks of the Relay screens."""
    import frappe
    from relay_core.business_access import document_name
    document_name(name)
    require_access(doctype, ptype)
    doc = frappe.get_doc(doctype, name)
    doc.check_permission(ptype)
    return doc


def require_administrator():
    import frappe
    if frappe.session.user != 'Administrator':
        frappe.throw('Account-wide operations require Administrator', frappe.PermissionError)


def can_write(user=None):
    import frappe
    user = user or frappe.session.user
    return user == 'Administrator' or bool(WRITE_ROLES.intersection(frappe.get_roles(user)))


def is_read_only(user=None, roles=None):
    """Holds the read-only role and no role that changes or sends anything."""
    import frappe
    user = user or frappe.session.user
    roles = set(frappe.get_roles(user) if roles is None else roles)
    return user != 'Administrator' and READ_ONLY in roles and not WRITE_ROLES.intersection(roles)


def called_method(request):
    """The whitelisted module method a request calls, resolved as Frappe's API routes resolve it."""
    import frappe
    from frappe.api import API_URL_MAP
    from werkzeug.exceptions import HTTPException
    if frappe.form_dict.cmd:
        return frappe.form_dict.cmd
    try:
        _, arguments = API_URL_MAP.bind_to_environ(request.environ).match()
    except HTTPException:
        return None
    method = (arguments.get('method') or '').split('/')[0]
    if method and arguments.get('doctype'):
        from frappe.modules.utils import load_doctype_module
        try:
            return load_doctype_module(arguments['doctype']).__name__ + '.' + method
        except (ImportError, frappe.DoesNotExistError):
            return None
    return method


def block_unpermitted_writes():
    """auth_hooks: only a Relay writer calls a Relay method with an unsafe HTTP method. The MCP endpoint checks
    each tool."""
    import frappe
    from frappe.auth import SAFE_HTTP_METHODS
    if frappe.request.method in SAFE_HTTP_METHODS or frappe.session.user == 'Guest' or can_write():
        return
    method = called_method(frappe.request) or ''
    if not method.startswith('relay_core.') or method == MCP_METHOD or is_template_request(method):
        return
    frappe.throw('Your Relay role can only read', frappe.PermissionError)


def is_template_manager(user=None):
    import frappe
    user = user or frappe.session.user
    return TEMPLATE_MANAGER in frappe.get_roles(user)


def is_template_request(method):
    """A Relay Template Manager's template change through whatsapp.execute, or its template media upload."""
    import frappe
    if not is_template_manager():
        return False
    from relay_core.whatsapp import MANAGE
    return method == 'relay_core.template_media.upload' or (
        method == 'relay_core.whatsapp.execute' and frappe.form_dict.get('operation') in MANAGE)


def can_manage(user=None):
    import frappe
    user = user or frappe.session.user
    return user == 'Administrator' or bool({MANAGER, 'System Manager'}.intersection(frappe.get_roles(user)))


def can_admin_ai(user=None):
    """Writes management instructions and reads AI memory: a manager or a Relay AI Admin."""
    import frappe
    user = user or frappe.session.user
    return can_manage(user) or AI_ADMIN in frappe.get_roles(user)


def can_configure(user=None):
    import frappe
    return frappe.has_permission('Relay Settings', 'write', user=user)


def require_access(doctype='Relay Contact', ptype='read', *, configure=False, manage=False):
    """Check DocPerm on a DocType. manage and configure name the Relay Team and Relay Settings rights."""
    import frappe
    if configure:
        doctype, ptype = 'Relay Settings', 'write'
    elif manage:
        doctype, ptype = 'Relay Team', 'write'
    if not frappe.has_permission(doctype, ptype):
        frappe.throw('Not permitted', frappe.PermissionError)
    if ptype not in ('read', 'select') and not can_write():
        frappe.throw('Your Relay role can only read', frappe.PermissionError)
    campaign = doctype in ('Relay Campaign', 'Relay Campaign Recipient')
    if (manage or campaign) and not can_manage() and not (campaign and ptype == 'read' and is_read_only()):
        frappe.throw('Only communication managers can perform this action', frappe.PermissionError)


def install_roles():
    """Run through the app installer, never from a public endpoint."""
    import frappe
    # Without desk access a Website User with the read-only role stays a Website User.
    for name in (USER, TEAM_USER, MANAGER, HUB_SERVICE, AI_AGENT, AI_ADMIN, TEMPLATE_MANAGER, READ_ONLY,
                 SCOPED_AGENT):
        if not frappe.db.exists('Role', name):
            frappe.get_doc({'doctype': 'Role', 'role_name': name,
                            'desk_access': int(name not in (HUB_SERVICE, READ_ONLY, SCOPED_AGENT))}).insert()


def sequential_name(kind):
    """Frappe series uses a transaction-locked counter, not a random hash."""
    from frappe.model.naming import make_autoname
    prefixes = {'message': 'RELAY-MSG-', 'contact': 'RELAY-CON-', 'channel': 'RELAY-CH-'}
    return make_autoname(prefixes[kind] + '.##########')


def install_core_indexes():
    """Install composite indexes across Relay conversation, presence, action, and feedback tables."""
    import frappe
    specs = (
        ('Relay Conversation Assignment', 'relay_assignment_user_contact', ['assigned_to', 'relay_contact']),
        ('Relay Conversation Assignment', 'relay_assignment_team_contact', ['team', 'relay_contact']),
        ('Relay Conversation State', 'relay_user_starred', ['user', 'starred', 'relay_contact']),
        ('Relay Conversation State', 'relay_contact_presence', ['relay_contact', 'last_seen', 'user']),
        ('Relay Business Conversation State', 'relay_business_presence', ['business_doctype', 'business_name', 'last_seen', 'user']),
        ('Relay Contact', 'relay_contact_activity', ['last_message_at', 'name']),
        ('Relay Message Action', 'relay_action_source_creation', ['source_message', 'creation']),
        ('Relay Message Action', 'relay_action_outbound', ['outbound_message']),
        ('Relay Flow Action', 'relay_flow_action_ticket_run', ['ticket', 'automation_run', 'step']),
        ('Relay Flow Action', 'relay_flow_action_ticket_status', ['ticket', 'status', 'creation']),
        ('Relay Automation Run', 'relay_automation_run_ticket', ['ticket', 'name']),
        ('Relay Message Feedback', 'relay_feedback_msg_name', ['message', 'name']),
        ('Relay Business Group Claim', 'relay_group_claim_assignee', ['assigned_to', 'business_doctype', 'grouping_field', 'group_value']),
    )
    for doctype, name, columns in specs:
        try:
            frappe.db.add_index(doctype, columns, name)
        except Exception:
            frappe.logger('relay_core').warning(
                f'Could not add index {name} on {doctype}({columns})', exc_info=True
            )


def after_migrate():
    import frappe
    install_roles()
    from relay_core.ai.skills import ensure_default
    ensure_default()
    from relay_core.timeline import install_indexes
    install_indexes()
    from relay_core.relay_core.doctype.relay_message.relay_message import install_indexes as install_message_indexes
    install_message_indexes()
    from relay_core.ai.memory import install_indexes as install_memory_indexes
    install_memory_indexes()
    frappe.db.add_index('Relay Message', ['relay_contact', 'name'], 'relay_contact_history')
    frappe.db.add_index('Relay Message', ['relay_contact', 'channel', 'name'], 'relay_channel_history')
    frappe.db.add_index('Relay Message', ['conversation_key', 'name'], 'relay_conversation_history')
    frappe.db.add_index('Relay Message', ['sender_endpoint', 'name'], 'relay_endpoint_history')
    frappe.db.add_index('Relay Flow Event', ['status','name'], 'relay_flow_pending')
    frappe.db.add_index('Relay Flow Event', ['conversation_key','status','name'], 'relay_flow_order')
    frappe.db.add_index('Relay Flow Run', ['conversation_key','status','name'], 'relay_flow_active')
    frappe.db.add_index('Relay Call', ['relay_contact','name'], 'relay_contact_calls')
    frappe.db.add_index('Relay Telegram Topic', ['channel','chat_id','name'], 'relay_telegram_topic_directory')
    frappe.db.add_index('Relay Message Action', ['owner','status','name'], 'relay_sender_pending')
    frappe.db.add_index('Relay Message Action', ['status','modified','name'], 'relay_action_recovery')
    frappe.db.add_index('Relay Message Translation', ['message','source_hash'], 'relay_translation_source')
    frappe.db.add_index('Relay Message Translation', ['status','modified'], 'relay_translation_recovery')
    frappe.db.add_index('Relay Delivery Receipt', ['message','name'], 'relay_participant_receipts')
    frappe.db.add_index('Relay Canned Reply', ['channel','published','title','name'], 'relay_saved_reply_directory')
    frappe.db.add_index('Relay Conversation State', ['last_read','relay_contact'], 'relay_reader_cursors')
    frappe.db.add_index('Relay Business Conversation State', ['business_doctype','business_name','user'], 'relay_business_state')
    frappe.db.add_index('Relay Business Conversation State', ['last_read','user'], 'relay_business_readers')
    frappe.db.add_index('Relay Message Read', ['message','user'], 'relay_message_readers')
    frappe.db.add_index('Relay Message Read', ['user','message'], 'relay_user_reads')
    frappe.db.add_index('Relay Internal Comment', ['relay_contact','name'], 'relay_comment_history')
    frappe.db.add_index('Relay Notification', ['user','name'], 'relay_user_notifications')
    frappe.db.add_index('Relay Campaign Recipient', ['campaign','status','name'], 'relay_campaign_pending')
    frappe.db.add_index('Relay Ticket Notification', ['status','next_attempt'], 'relay_ticket_pending')
    frappe.db.add_index('Relay Ticket', ['ticket_status','assigned_to'], 'relay_ticket_workload')
    frappe.db.add_index('Relay Ticket', ['business_doctype','business_name'], 'relay_ticket_record')
    frappe.db.add_index('Relay Hub Event', ['projection_status','name'], 'relay_event_projection')
    from relay_core.relay_chats import install_index as install_chat_index
    install_chat_index()
    from relay_core.tickets import install_indexes as install_ticket_indexes
    install_ticket_indexes()
    install_core_indexes()
    from relay_core.business_groups import install_all_indexes as install_group_indexes
    install_group_indexes()
    from relay_core.relay_core.doctype.relay_contact_endpoint.relay_contact_endpoint import install_indexes as install_endpoint_indexes
    install_endpoint_indexes()
    from relay_core.ticket_settings import seed_defaults
    seed_defaults()


def assignment_allowed(contact, user=None):
    """A conversation follows its Contact's configured business types."""
    import frappe
    from relay_core.business_access import person_allowed
    person = frappe.db.get_value('Relay Contact', contact, 'contact')
    return bool(person and person_allowed(person, user))


def contact_permission(doc, user=None, permission_type=None):
    return assignment_allowed(doc.name, user)


def message_permission(doc, user=None, permission_type=None):
    from relay_core.business_access import allowed, own_message, reference
    if doc.get('legacy_triage'):
        return (user or frappe.session.user) == 'Administrator'
    if own_message(doc, user):
        return True
    if not assignment_allowed(doc.relay_contact, user):
        return False
    if reference(doc):
        return allowed(doc, user)
    return True


def assignment_condition(user=None, *, message=False):
    """SQL twin of assignment_allowed, shared by inbox and message queries."""
    from relay_core.business_access import person_condition
    if message:
        return ('EXISTS (SELECT 1 FROM `tabRelay Contact` _rc WHERE _rc.name=`tabRelay Message`.relay_contact AND '
                + person_condition('_rc.contact', user) + ')')
    return person_condition('`tabRelay Contact`.contact', user)


def contact_query(user=None):
    return assignment_condition(user)


def message_query(user=None):
    """Messages of visible conversations. Triage messages stay hidden from everyone but Administrator."""
    import frappe
    if (user or frappe.session.user) == 'Administrator': return ''
    from relay_core.business_access import message_condition
    assignment = assignment_condition(user, message=True)
    business = message_condition(user)
    return f"({assignment}) AND COALESCE(`tabRelay Message`.legacy_triage,0)=0 AND ({business})"


def message_file_query(user=None):
    """Files on Relay Messages only of messages the user can list. Frappe's own File rule lists every File
    attached to a readable DocType; a direct download already checks message_permission on the message."""
    condition = message_query(user)
    if not condition: return ''
    return ("(COALESCE(`tabFile`.attached_to_doctype,'')!='Relay Message' OR `tabFile`.attached_to_name IN "
            f"(SELECT `tabRelay Message`.name FROM `tabRelay Message` WHERE {condition}))")


def require_business_assignment(contact):
    import frappe
    relay=frappe.db.get_value('Relay Contact',{'contact':contact},'name')
    if not relay or not assignment_allowed(relay):
        frappe.throw('This business contact is not assigned to you',frappe.PermissionError)


def has_app_permission():
    import frappe
    return frappe.session.user != 'Guest' and frappe.has_permission('Relay Contact', 'read')


def can_read_contact_as(name,user):
    """Check a collaboration recipient without impersonating or granting access."""
    import frappe
    if not frappe.db.get_value('User',user,'enabled'):return False
    return bool(frappe.get_doc('Relay Contact', name).has_permission('read', user=user))


def has_companies():
    """Sites without a Company DocType (no ERPNext) are one company: records keep an empty company."""
    import frappe
    return bool(frappe.db.exists('DocType', 'Company'))


def company_allowed(company, user=None):
    """Company keys are snapshots, but still require current query/document access."""
    import frappe
    user = user or frappe.session.user
    if not has_companies():
        return not company
    if not company or not frappe.has_permission('Company', 'read', user=user):
        return False
    query = frappe.qb.get_query('Company', filters={'name': company}, fields=['name'],
                                ignore_permissions=False, user=user, limit=1)
    return bool(query.run()) and frappe.permissions.has_permission('Company', 'read', frappe.get_doc('Company', company),
                                                                   user=user, print_logs=False)


def company_condition(doctype, user=None):
    import frappe
    user = user or frappe.session.user
    if user == 'Administrator':
        return '1=1'
    table = '`tab' + doctype + '`'
    legacy = f"COALESCE({table}.company,'')=''"
    if not has_companies() or not frappe.has_permission('Company', 'read', user=user):
        return legacy
    companies = frappe.qb.get_query('Company', fields=['name'], ignore_permissions=False,
                                    user=user, order_by='').get_sql()
    # Existing manual tickets predate company snapshots.
    return f"({legacy} OR {table}.company IN ({companies}))"
