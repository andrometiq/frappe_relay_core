app_name = "relay_core"
app_title = "Relay Core"
app_publisher = "Andrometiq"
app_description = "Multi-channel business communication"
app_email = "support@andrometiq.com"
app_license = "MIT"
before_install = "relay_core.permissions.install_roles"
after_migrate = ["relay_core.permissions.after_migrate", "relay_core.ai.capabilities.sync", "relay_core.ai.playbooks.sync"]
after_install = ["relay_core.permissions.after_migrate", "relay_core.ticket_settings.install_defaults"]
on_login = "relay_core.login.use_site_scoped_boot_cache"
# Runs once the request user is known: only a Relay writer calls a Relay method that changes anything.
auth_hooks = ["relay_core.permissions.block_unpermitted_writes"]

# Off until explicitly configured on an isolated/validated site.
doc_events = {"Relay Message": {"after_insert": ["relay_core.opt_out.on_message", "relay_core.inbox.message_created", "relay_core.relay_chats.on_message", "relay_core.translations.on_message", "relay_core.voice_transcripts.on_message", "relay_core.received_media.on_message", "relay_core.flows.service.on_message", "relay_core.automation.service.on_message", "relay_core.email_preferences.on_message", "relay_core.ai.hand_over.on_message", "relay_core.ticket_chat.on_message"]}, "Relay Hub Event": {"after_insert": "relay_core.automation.projection.on_event"}, "Relay Ticket": {"on_update": "relay_core.ticket_notifications.on_update"}}
# Every job returns at once while no Relay Hub is configured.
scheduler_events = {
    "cron": {
        "* * * * *": [f"relay_core.scheduled_jobs.{job}" for job in (
            "recover_automation", "recover_projection", "recover_ticket_notifications", "recover_tickets", "recover_flows",
            "recover_messages", "recover_learning", "recover_summaries", "recover_campaigns",
            "recover_translations", "recover_voice_transcripts", "recover_feedback_transcripts",
            "recover_business_events")],
        "*/5 * * * *": ["relay_core.scheduled_jobs.reap_expired_claims"],
        "*/10 * * * *": ["relay_core.scheduled_jobs.sync_whatsapp_templates",
                         "relay_core.scheduled_jobs.summarise_recent_contacts"],
        "0 2 * * *": ["relay_core.scheduled_jobs.summarise_contacts_daily"],
    },
    "hourly": ["relay_core.scheduled_jobs.expire_approvals", "relay_core.scheduled_jobs.recover_received_media"],
    "daily": ["relay_core.scheduled_jobs.refresh_whatsapp_billing", "relay_core.scheduled_jobs.sync_channels",
              "relay_core.scheduled_jobs.purge_ai_payloads", "relay_core.scheduled_jobs.sync_ai_knowledge",
              "relay_core.scheduled_jobs.purge_ai_memory",
              # Phones written without a Contact save (db.set_value, SQL) reach the index here.
              "relay_core.scheduled_jobs.rebuild_phone_index"],
}

permission_query_conditions = {'Relay Contact':'relay_core.permissions.contact_query', 'Relay Message':'relay_core.permissions.message_query', 'Relay Ticket':'relay_core.tickets.query_condition'}
has_permission = {'Relay Contact':'relay_core.permissions.contact_permission', 'Relay Message':'relay_core.permissions.message_permission', 'Relay Ticket':'relay_core.tickets.permission'}
has_permission['Relay Message Action'] = 'relay_core.business_access.action_permission'
permission_query_conditions['Relay Message Action'] = 'relay_core.business_access.action_query'

app_home = "/relay"
add_to_apps_screen = [{"name":"relay_core","title":"Relay Core",
    "logo":"/assets/relay_core/images/relay.svg","route":"/relay",
    "has_permission":"relay_core.permissions.has_app_permission"}]

# Registered adapters are explicit; case definitions remain Desk configuration.
from relay_core.flows.retailer import ACTION as _retailer_action
relay_flow_actions = {'retailer.create_follow_up': _retailer_action}
from relay_core.ai.actions import REPLY as _reply_action
relay_flow_actions['reply'] = _reply_action
# AI capability packs: a dotted path per app, because get_hooks would merge nested dict values into lists.
relay_ai_capabilities = 'relay_core.ai.builtin_capabilities.CAPABILITIES'
relay_ai_capability_prefix = 'erpnext'
# AI code tools: dotted paths to @relay_tool functions of the declaring app, e.g. ['acme_app.relay.tools.open_orders'].
relay_ai_tools = ['relay_core.ai.knowledge_base.retriever.search_knowledge', 'relay_core.ai.playbooks.load_playbook',
                  'relay_core.ai.fact_memory.remember', 'relay_core.ai.ticket_memory.my_tickets']
# Sender user: an app maps a verified sender to its Frappe User with dotted paths in `relay_contact_user`, each called as
# fn(contact=<Relay Contact>, channel='WhatsApp'|'Telegram'|'Email', endpoint=<verified endpoint>) -> User name or None.
# App tools run as that user when there is one. Relay Core declares no resolver, so by default there is no user.

# Realtime invalidations contain no record payload; browser reads recheck permissions.
from relay_core.realtime import RESOURCES as _realtime_resources
for _doctype in _realtime_resources:
    _events = doc_events.setdefault(_doctype, {})
    for _event in ('on_update', 'on_trash'):
        _existing = _events.get(_event, [])
        if isinstance(_existing, str): _existing = [_existing]
        _events[_event] = [*_existing, 'relay_core.realtime.changed']

doc_events.setdefault('Prepared Report', {})['on_update'] = 'relay_core.prepared_reports.notify'
doc_events.setdefault('Prepared Report', {})['on_trash'] = 'relay_core.prepared_reports.cleanup'
has_permission['Prepared Report'] = 'relay_core.prepared_reports.permission'
has_permission['File'] = 'relay_core.prepared_reports.file_permission'
permission_query_conditions['File'] = 'relay_core.permissions.message_file_query'

from relay_core.saved_reply_actions import NOTE_ACTION as _saved_note_action
relay_saved_reply_actions = {'relay.add_internal_note': _saved_note_action}

doc_events["Relay Message"]["before_insert"] = "relay_core.business_access.associate"
doc_events['Contact'] = {event: 'relay_core.contact_lifecycle.' + event
                         for event in ('on_update', 'on_trash', 'before_rename', 'after_rename')}
_phone_index = 'relay_core.relay_core.doctype.relay_phone_index.relay_phone_index.'
doc_events['Contact']['on_update'] = [doc_events['Contact']['on_update'], _phone_index + 'sync']
doc_events['Contact']['after_delete'] = _phone_index + 'remove'
doc_events['Contact']['after_rename'] = [doc_events['Contact']['after_rename'], _phone_index + 'rename']

from relay_core.business_references import RELAY_DOCTYPES as _relay_doctypes
ignore_links_on_delete = list(_relay_doctypes)

required_apps = ["frappe_tools"]
doc_events['*'] = {event: 'relay_core.business_events.on_event' for event in ('after_insert', 'on_submit', 'on_cancel')}

has_permission['Relay Channel Preference'] = 'relay_core.channel_preferences.permission'
permission_query_conditions['Relay Channel Preference'] = 'relay_core.channel_preferences.query'
has_permission['Relay Chat Folder'] = 'relay_core.chat_folders.permission'
permission_query_conditions['Relay Chat Folder'] = 'relay_core.chat_folders.query'
has_permission['Relay Chat'] = 'relay_core.relay_chats.permission'
permission_query_conditions['Relay Chat'] = 'relay_core.relay_chats.query'

# Configured Relay Document Actions add a "Send on WhatsApp" button to their desk forms.
boot_session = ["relay_core.document_actions.boot_session", "relay_core.whatsapp_redirects.boot_session"]
app_include_js = ["/assets/relay_core/js/document_actions.js", "/assets/relay_core/js/whatsapp_redirects.js"]

# Old /whatsapp links open /relay once WhatsApp Core is switched off or removed.
page_renderer = ["relay_core.whatsapp_redirects.WhatsAppRedirectPage"]

# A Relay AI Event rebuilds its memory when one of its attachments is added, changed or removed.
doc_events['File'] = {event: 'relay_core.ai.event_memory.on_file_change' for event in ('on_update', 'after_delete')}
# Each Relay AI Event is one knowledge source; its chunks follow the event.
doc_events.setdefault('Relay AI Event', {}).update(
    {event: 'relay_core.ai.knowledge_base.ingest.on_event_change' for event in ('on_update', 'on_trash')})

# A deleted User takes their Relay profile with them, so the profile's link never blocks the delete.
doc_events.setdefault('User', {})['on_trash'] = 'relay_core.user_profiles.on_user_trash'
# Keep the cached realtime reader lists aligned whenever user roles change.
doc_events['User']['after_insert'] = 'relay_core.realtime.clear_readers_cache'
doc_events['User']['on_update'] = 'relay_core.realtime.clear_readers_cache'
doc_events['Has Role'] = {event: 'relay_core.realtime.clear_readers_cache' for event in ('after_insert', 'on_update', 'on_trash')}

# Cover generic Desk/REST access as well as the dedicated AI APIs. Events, their builds and playbooks (the
# knowledge base) stay open while AI is off: staff and external agents use them; only the model work is gated.
for _doctype in ('Relay AI Skill', 'Relay AI Knowledge',
                 'Relay Memory', 'Relay AI Provider', 'Relay Learned Procedure', 'Relay Automation Policy',
                 'Relay Conversation Summary', 'Relay Message Translation',
                 'Relay AI Knowledge Base', 'Relay AI Knowledge Source', 'Relay AI Knowledge Chunk', 'Relay AI Memory',
                 'Relay Contact Summary'):
    has_permission[_doctype] = 'relay_core.ai_features.document_permission'
    permission_query_conditions[_doctype] = 'relay_core.ai_features.query_condition'
    doc_events.setdefault(_doctype, {})['validate'] = 'relay_core.ai_features.validate_document'

# frappe.clear_cache() (migrate, install, site setup) deletes every site-scoped key. relay_core.locks keys and the
# bulk refresh marks keep theirs so running jobs never lose a lock across a migrate or cache clear.
persistent_cache_keys = ['relay-lock:*', 'relay-bulk-dirty', 'relay-ticket-comment:*', 'relay-ticket-draft:*']
