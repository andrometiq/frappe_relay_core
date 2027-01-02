"""Scheduler entry points. Each job returns at once on a site that has no Relay Hub."""
from collections.abc import Callable
import hashlib

import frappe
from relay_core import ai_features

RECOVERY_COOLDOWN_SECONDS = 90
RECOVERY_JITTER_SECONDS = 60
RUNNING_LEASE_SECONDS = 55
# Records that are open work of a job whose run may find nothing to do yet: a reminder that is due in a minute, a planned
# campaign, a ticket that waits for the AI. While one exists the job runs every minute.
OPEN_WORK = {
    'relay_core.flows.service.recover': (
        ('Relay Flow Run', {'status': 'Waiting', 'due_at': ['is', 'set']}),
        ('Relay Campaign', {'flow_state': ['in', ['Open', 'Paused']]}),
        ('Relay Flow Event', {'status': 'Pending'})),
    'relay_core.campaigns.recover': (
        ('Relay Campaign', {'status': ['in', ['Scheduled', 'Importing', 'Running', 'Cancelling']]}),),
    'relay_core.ticket_chat.recover': (('Relay Ticket', {'asked_again': ['is', 'set']}),),
}


def is_hub_configured() -> bool:
    return bool(frappe.conf.get('relay_hub_url') or frappe.db.get_single_value('Relay Settings', 'hub_url'))


def _recovery_cooldown(method: str) -> int:
    """Base cooldown plus deterministic per-job jitter so idle per-minute checks stagger instead of herding."""
    configured = frappe.conf.get('relay_recovery_cooldown_seconds')
    base = RECOVERY_COOLDOWN_SECONDS if configured is None else max(int(configured), 0)
    if base <= 0:
        return 0
    jitter = int(hashlib.sha256(method.encode()).hexdigest()[:4], 16) % RECOVERY_JITTER_SECONDS
    return base + jitter


def _had_work(result) -> bool:
    """Whether a recovery job explicitly reported active work (keeps next-minute polling hot when draining)."""
    if not result:
        return False
    if isinstance(result, dict):
        return any(_had_work(value) for value in result.values())
    if isinstance(result, (list, tuple, set)):
        return any(_had_work(value) for value in result)
    if isinstance(result, (int, float)):
        return result > 0
    return True


def has_open_work(method: str) -> bool:
    return any(frappe.db.exists(doctype, filters) for doctype, filters in OPEN_WORK.get(method, ()))


def _cache():
    cache = getattr(frappe, 'cache', None)
    return cache if cache is not None and hasattr(cache, 'get_value') and hasattr(cache, 'set_value') else None


def when_hub_configured(method: str, ai: bool = False, recovery: bool = False) -> Callable[[], None]:
    def job():
        if not is_hub_configured() or (ai and not ai_features.is_enabled()):
            return
        cache = _cache() if recovery else None
        idle_key = f'relay-sched-idle:{method}'
        run_key = f'relay-sched-run:{method}'
        cooldown = _recovery_cooldown(method) if recovery else 0
        leased = False
        if cache is not None:
            try:
                if cooldown and cache.get_value(idle_key):
                    return
                if hasattr(cache, 'set') and hasattr(cache, 'make_key'):
                    if not cache.set(cache.make_key(run_key), '1', nx=True, ex=RUNNING_LEASE_SECONDS):
                        return
                    leased = True
            except Exception:
                cache = None
        try:
            result = frappe.get_attr(method)()
        finally:
            if leased and cache is not None:
                try:
                    cache.delete_value(run_key)
                except Exception:
                    pass
        if cache is not None and cooldown and not _had_work(result) and not has_open_work(method):
            try:
                cache.set_value(idle_key, 1, expires_in_sec=cooldown)
            except Exception:
                pass

    job.__doc__ = f'Run {method} when a Relay Hub is configured.'
    return job


recover_automation = when_hub_configured('relay_core.automation.service.recover', recovery=True)
recover_projection = when_hub_configured('relay_core.automation.projection.recover', recovery=True)
recover_ticket_notifications = when_hub_configured('relay_core.ticket_notifications.recover', recovery=True)
recover_tickets = when_hub_configured('relay_core.ticket_chat.recover', recovery=True)
recover_flows = when_hub_configured('relay_core.flows.service.recover', recovery=True)
recover_messages = when_hub_configured('relay_core.messaging.recover', recovery=True)
recover_learning = when_hub_configured('relay_core.learning.service.recover', ai=True, recovery=True)
recover_summaries = when_hub_configured('relay_core.summaries.recover', ai=True, recovery=True)
recover_campaigns = when_hub_configured('relay_core.campaigns.recover', recovery=True)
recover_translations = when_hub_configured('relay_core.translations.recover', ai=True, recovery=True)
recover_voice_transcripts = when_hub_configured('relay_core.voice_transcripts.recover', ai=True, recovery=True)
recover_feedback_transcripts = when_hub_configured('relay_core.message_feedback.recover', ai=True, recovery=True)
recover_business_events = when_hub_configured('relay_core.business_events.recover', recovery=True)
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

