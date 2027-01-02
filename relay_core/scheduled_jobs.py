"""Scheduler entry points. Each job returns at once on a site that has no Relay Hub."""
from collections.abc import Callable

import frappe
from relay_core import ai_features


def is_hub_configured() -> bool:
    return bool(frappe.conf.get('relay_hub_url') or frappe.db.get_single_value('Relay Settings', 'hub_url'))


def when_hub_configured(method: str, ai: bool = False) -> Callable[[], None]:
    def job():
        if is_hub_configured() and (not ai or ai_features.is_enabled()):
            frappe.get_attr(method)()

    job.__doc__ = f'Run {method} when a Relay Hub is configured.'
    return job


recover_automation = when_hub_configured('relay_core.automation.service.recover')
recover_projection = when_hub_configured('relay_core.automation.projection.recover')
recover_ticket_notifications = when_hub_configured('relay_core.ticket_notifications.recover')
recover_tickets = when_hub_configured('relay_core.ticket_chat.recover')
recover_flows = when_hub_configured('relay_core.flows.service.recover')
recover_messages = when_hub_configured('relay_core.messaging.recover')
recover_learning = when_hub_configured('relay_core.learning.service.recover', ai=True)
recover_summaries = when_hub_configured('relay_core.summaries.recover', ai=True)
recover_campaigns = when_hub_configured('relay_core.campaigns.recover')
recover_translations = when_hub_configured('relay_core.translations.recover', ai=True)
recover_voice_transcripts = when_hub_configured('relay_core.voice_transcripts.recover', ai=True)
recover_feedback_transcripts = when_hub_configured('relay_core.message_feedback.recover', ai=True)
recover_business_events = when_hub_configured('relay_core.business_events.recover')
recover_received_media = when_hub_configured('relay_core.received_media.recover')
sync_whatsapp_templates = when_hub_configured('relay_core.whatsapp_templates.sync')
refresh_whatsapp_billing = when_hub_configured('relay_core.billing.refresh_configured')
sync_channels = when_hub_configured('relay_core.channel_sync.sync')
summarise_recent_contacts = when_hub_configured('relay_core.ai.contact_summary.run', ai=True)
summarise_contacts_daily = when_hub_configured('relay_core.ai.contact_summary.run_daily', ai=True)
expire_approvals = when_hub_configured('relay_core.flows.actions.expire_approvals', ai=True)
purge_ai_payloads = when_hub_configured('relay_core.ai.minimise.purge_ai_payloads')
sync_ai_knowledge = when_hub_configured('relay_core.ai.knowledge_base.ingest.sync_due', ai=True)
purge_ai_memory = when_hub_configured('relay_core.ai.fact_memory.purge_pending', ai=True)
rebuild_phone_index = when_hub_configured('relay_core.relay_core.doctype.relay_phone_index.relay_phone_index.rebuild')
reap_expired_claims = when_hub_configured('relay_core.mcp_tools.coordination.reap_expired_claims')

