"""Payload-free invalidation; clients refetch through permission-checked APIs."""
import secrets
from contextlib import contextmanager
from contextvars import ContextVar
import frappe

incoming_batch = ContextVar('relay_incoming_batch', default=None)

RESOURCES = {
    'Relay Channel': 'channel_automation',
    'Relay AI Skill': 'skills', 'Relay Business Event Rule': 'business_events',
    'Relay Business Event Delivery': 'business_events',
    'Relay Message': 'messages', 'Relay Contact': 'contacts',
    'Relay Hub Event': 'incoming', 'Relay Ticket': 'tickets',
    'Relay Campaign': 'campaigns', 'Relay Campaign Recipient': 'campaigns',
    'Relay Conversation Summary': 'reports', 'Relay Notification': 'notifications',
    'Relay Case': 'cases', 'Relay Flow': 'flows', 'Relay Flow Run': 'flows',
    'Relay Automation Run': 'automation_runs', 'Relay Flow Action': 'flow_actions',
    'Relay Message Action': 'message_actions',
    'Relay Ticket Status': 'tickets', 'Relay Ticket Type': 'tickets', 'Relay Ticket Tag': 'tickets',
}
# Sends and automation steps are frequent; only a ticket screen that shows the record re-reads.
TICKET_RECORDS = frozenset({'Relay Automation Run', 'Relay Flow Action', 'Relay Message Action'})


def changed(doc, method=None, messages=None, receipt=False):
    """`receipt` marks a delivery status change only, so lists and counts can skip it."""
    if doc.doctype == 'Relay Hub Event':
        return incoming_changed()
    kind = RESOURCES.get(doc.doctype)
    if not kind:
        return
    if doc.doctype == 'Relay Notification':
        # Only its user reads a notification; agents cannot join the Relay Notification doctype room.
        # Without a user, publish_realtime would send to the whole site.
        if doc.get('user'):
            frappe.publish_realtime('relay_changed', {'kind': kind}, user=doc.user, after_commit=True)
        return
    if doc.doctype in TICKET_RECORDS:
        if has_ticket(doc):
            readers_changed({'kind': 'tickets'}, 'Relay Ticket')
        return
    if doc.doctype == 'Relay Message':
        messages = messages or [doc.name]
    change = new_change() if messages else None
    # No document IDs, message text, addresses or identities in shared events.
    # Conversation rooms are permission checked, so they name the changed messages for a re-read of only those.
    readers_changed(conversation_event(kind, receipt=receipt, change=change), 'Relay Ticket' if kind == 'tickets' else doc.doctype)
    if doc.doctype == 'Relay Business Event Delivery' or doc.doctype == 'Relay Message' and doc.get('ticket'):
        readers_changed({'kind': 'tickets'}, 'Relay Ticket')
    contact = doc.get('relay_contact')
    if contact:
        contact_changed(contact, kind, messages, receipt, change)
    if doc.get('business_doctype') and doc.get('business_name'):
        from relay_core.business_inbox import changed as business_changed
        business_changed(doc.business_doctype,doc.business_name,kind,messages,receipt,change)


def has_ticket(doc):
    """A ticket shows its automation runs, flow actions and the sends of its messages or notices."""
    if doc.doctype != 'Relay Message Action':
        return bool(doc.get('ticket'))
    try:
        payload = frappe.parse_json(doc.get('payload') or '{}')
    except ValueError:
        payload = None
    if isinstance(payload, dict) and (payload.get('ticket') or payload.get('delivery_episodes')):
        return True
    return bool(doc.get('source_message') and frappe.db.get_value('Relay Message', doc.source_message, 'ticket'))


COUNTED_KINDS = frozenset({'messages', 'reads', 'contacts', 'permissions'})


def new_change():
    """A random key that one message change carries in each room it is sent to. A chat list that gets it also from
    the open conversation's room knows the change is in that conversation; it is no document ID."""
    return secrets.token_hex(8)


def conversation_event(kind, messages=None, receipt=False, change=None):
    event = {'kind': kind, 'messages': sorted(set(messages))} if messages else {'kind': kind}
    if messages or change:
        event['change'] = change or new_change()
    return dict(event, receipt=1) if receipt else event


def contact_changed(contact, kind='messages', messages=None, receipt=False, change=None):
    if kind in COUNTED_KINDS and not receipt:
        from relay_core.queue_counts import invalidate
        invalidate()
    frappe.publish_realtime('relay_changed', conversation_event(kind, messages, receipt, change),
        doctype='Relay Contact', docname=contact, after_commit=True)


@contextmanager
def one_incoming_change():
    """Send the triage-list invalidation once for a projection batch, after its last event."""
    token = incoming_batch.set(False)
    try:
        yield
    finally:
        changed = incoming_batch.get()
        incoming_batch.reset(token)
    if changed:
        incoming_changed()


def incoming_changed():
    if incoming_batch.get() is not None:
        incoming_batch.set(True)
        return
    # Triage access does not grant REST access to raw Hub event payloads.
    readers_changed({'kind': 'incoming'}, 'Relay Team', 'write')


READERS_CACHE_PREFIX = 'relay:realtime_readers:'
READERS_CACHE_TTL = 60


def _cache_store():
    """Return a real Frappe cache object if bound and available, skipping mocks or unbound test contexts."""
    try:
        if not getattr(getattr(frappe, 'local', None), 'site', None):
            return None
        cache = getattr(frappe, 'cache', None)
        if cache is None or not callable(getattr(cache, 'get_value', None)):
            return None
        if type(cache).__module__.startswith('unittest.mock'):
            return None
        return cache
    except RuntimeError:
        return None


def _local_state():
    """Return frappe.local when bound to a site, else None."""
    try:
        local = getattr(frappe, 'local', None)
        if local is None or not getattr(local, 'site', None):
            return None
        return local
    except RuntimeError:
        return None


def _clear_emitted():
    local = _local_state()
    if local is not None and hasattr(local, '_relay_realtime_emitted'):
        local._relay_realtime_emitted = None


def _coalesce_key(event, doctype, ptype):
    """Return a hashable deduplication key for payload-free invalidations without a unique `change` token."""
    if not isinstance(event, dict) or 'change' in event or 'messages' in event:
        return None
    return (doctype, ptype, tuple(sorted((key, repr(value)) for key, value in event.items())))


def _seen_in_request(event, doctype, ptype):
    """Coalesce duplicate payload-free invalidations within the same Frappe transaction/request."""
    key = _coalesce_key(event, doctype, ptype)
    if key is None:
        return False
    local = _local_state()
    if local is None:
        return False
    emitted = getattr(local, '_relay_realtime_emitted', None)
    if emitted is None:
        emitted = set()
        local._relay_realtime_emitted = emitted
        try:
            db = getattr(frappe, 'db', None)
            if db is not None:
                if hasattr(db, 'after_commit') and callable(getattr(db.after_commit, 'add', None)):
                    db.after_commit.add(_clear_emitted)
                if hasattr(db, 'after_rollback') and callable(getattr(db.after_rollback, 'add', None)):
                    db.after_rollback.add(_clear_emitted)
        except RuntimeError:
            pass
    if key in emitted:
        return True
    emitted.add(key)
    return False


def eligible_users(doctype, ptype='read'):
    """Sorted list of users whose roles grant `ptype` on `doctype`, cached in frappe.local + Redis (60s TTL)."""
    cache_key = f'{READERS_CACHE_PREFIX}{doctype}:{ptype}'
    local = _local_state()
    local_map = None
    if local is not None:
        local_map = getattr(local, '_relay_realtime_readers', None)
        if local_map is None:
            local_map = {}
            local._relay_realtime_readers = local_map
        cached_local = local_map.get(cache_key)
        if isinstance(cached_local, list):
            return cached_local
    cache = _cache_store()
    if cache is not None:
        cached = cache.get_value(cache_key)
        if isinstance(cached, list):
            if local_map is not None:
                local_map[cache_key] = cached
            return cached
    from frappe.permissions import get_doctype_roles
    users = frappe.get_all(
        'Has Role',
        filters={'parenttype': 'User', 'role': ['in', get_doctype_roles(doctype, ptype)]},
        pluck='parent',
        distinct=True,
    )
    resolved = sorted(set(users) | {'Administrator'})
    if cache is not None:
        cache.set_value(cache_key, resolved, expires_in_sec=READERS_CACHE_TTL)
    if local_map is not None:
        local_map[cache_key] = resolved
    return resolved


def clear_readers_cache(doc=None, method=None):
    """Invalidate cached realtime reader lists when User or Has Role changes."""
    local = _local_state()
    if local is not None and hasattr(local, '_relay_realtime_readers'):
        local._relay_realtime_readers.clear()
    cache = _cache_store()
    if cache is not None and callable(getattr(cache, 'delete_keys', None)):
        cache.delete_keys(f'{READERS_CACHE_PREFIX}*')


def readers_changed(event, doctype, ptype='read'):
    """Send a shared event to the user room of each user whose roles give `ptype` on `doctype`.

    Every user joins their own room on connect. A site may refuse whole-DocType rooms to some users, and a list
    in such a room then never updates. The event names no record; each screen re-reads through its checked API."""
    if _seen_in_request(event, doctype, ptype):
        return
    for user in eligible_users(doctype, ptype):
        frappe.publish_realtime('relay_changed', event, user=user, after_commit=True)
