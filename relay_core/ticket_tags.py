"""Ticket comments and notifications. Assignees and mentioned users get Frappe notifications."""
import html
import frappe
from relay_core.permissions import require_access
from relay_core.api import validate_reference
from relay_core.inbound import retry_callback

MAX_MENTIONS = 10
COMMENT_KEY_SECONDS = 86400


def user_list(values, limit=MAX_MENTIONS):
    values = frappe.parse_json(values) if isinstance(values, str) else values or []
    if (not isinstance(values, list) or len(values) > limit
            or any(not isinstance(user, str) or not user or len(user) > 140 for user in values)
            or len(set(values)) != len(values)):
        frappe.throw(f'Choose at most {limit} distinct colleagues')
    return values


def can_follow(ticket, user):
    """An enabled Relay user who can read every message linked to the ticket."""
    from relay_core.tickets import permission
    if not user or user == 'Guest' or not frappe.db.get_value('User', user, 'enabled'):
        return False
    return frappe.has_permission('Relay Contact', 'read', user=user) and bool(permission(ticket, user))


def message_business(names):
    """The one business record of all messages, stored or their contact's primary one, when the caller can read it."""
    from relay_core.business_access import _is_real_db, allowed_types, primaries, reference
    unique = list(dict.fromkeys(names))
    if _is_real_db() and len(unique) > 1:
        rows = frappe.get_all(
            'Relay Message', filters={'name': ['in', unique]},
            fields=['name', 'relay_contact', 'business_doctype', 'business_name', 'legacy_triage'],
            order_by='', limit_page_length=len(unique),
        )
        if len(rows) == len(unique):
            unstamped_contacts = [r.relay_contact for r in rows if not r.get('legacy_triage') and not (r.get('business_doctype') and r.get('business_name'))]
            owners = primaries(unstamped_contacts) if unstamped_contacts else {}
            targets = set()
            for r in rows:
                if r.get('legacy_triage'):
                    targets.add(None)
                elif r.get('business_doctype') and r.get('business_name'):
                    targets.add((r.business_doctype, r.business_name))
                else:
                    targets.add(owners.get(r.relay_contact))
        else:
            targets = {reference(frappe.get_doc('Relay Message', name)) for name in unique}
    else:
        targets = {reference(frappe.get_doc('Relay Message', name)) for name in unique}
    if len(targets) != 1:
        frappe.throw('Select messages from the same business record')
    target = targets.pop()
    if not target:
        return None, None
    if target[0] not in allowed_types():
        frappe.throw('You cannot read the business record', frappe.PermissionError)
    return target


def on_update(doc):
    """Notify a new assignee and newly mentioned people. Internal episode transitions stay silent."""
    from relay_core.tickets import _episode_transition
    if _episode_transition.get() is doc:
        return
    previous = doc.get_doc_before_save()
    assignee = doc.get('assigned_to')
    actor = frappe.utils.get_fullname(frappe.session.user)
    if assignee and assignee != (previous.get('assigned_to') if previous else None):
        notify(doc, [assignee], 'Assignment', f'{actor} assigned you a ticket')
    known = {row.user for row in previous.get('watchers') or []} if previous else set()
    mentioned = [row.user for row in doc.get('watchers') or [] if row.user not in known]
    if mentioned:
        notify(doc, mentioned, 'Mention', f'{actor} mentioned you on a ticket')


def notify(doc, users, kind, action):
    """Write a Notification Log and send a live notice to each user who can still read the ticket."""
    from frappe.desk.doctype.notification_log.notification_log import make_notification_logs
    actor = frappe.session.user
    users = [user for user in dict.fromkeys(users) if user != actor and can_follow(doc, user)]
    if not users:
        return []
    make_notification_logs({'type': kind, 'document_type': 'Relay Ticket', 'document_name': doc.name,
        'from_user': actor, 'link': '/relay#/tickets?ticket=' + doc.name,
        'subject': f'{html.escape(action)}: <b>{html.escape(doc.subject)}</b>'}, users)
    for user in users:
        frappe.publish_realtime('relay_ticket_notice', {'ticket': doc.name, 'subject': doc.subject,
            'action': action, 'kind': kind}, user=user, after_commit=True)
    return users


def locked_ticket(name, permission):
    require_access()
    validate_reference(name, 'TKT')
    doc = frappe.get_doc('Relay Ticket', name, for_update=True)
    doc.check_permission(permission)
    return doc


@frappe.whitelist(methods=['GET'])
def comments(name):
    from relay_core.tickets import read
    read(name)
    rows = frappe.get_all('Comment', filters={'reference_doctype': 'Relay Ticket', 'reference_name': name,
        'comment_type': 'Comment'}, fields=['name', 'content', 'owner', 'creation'],
        order_by='creation desc', limit_page_length=100)
    authors = list(dict.fromkeys(row.owner for row in rows if row.owner))
    from relay_core.business_access import _is_real_db
    if authors and _is_real_db():
        full_names = dict(frappe.get_all('User', filters={'name': ['in', authors]},
                                         fields=['name', 'full_name'], as_list=True, order_by='', limit_page_length=len(authors)))
        get_name = lambda u: full_names.get(u) or u
    else:
        get_name = frappe.utils.get_fullname
    return [{'name': row.name, 'body': html.unescape(row.content or ''), 'author': row.owner,
             'author_name': get_name(row.owner), 'creation': row.creation}
            for row in reversed(rows)]


@frappe.whitelist(methods=['POST'])
@retry_callback
def add_comment(name, body, mentions=None, request_key=None):
    """Mentioned users must read the ticket; they get a notification. A repeated request key adds nothing."""
    if not isinstance(body, str) or not 1 <= len(body.strip()) <= 4000:
        frappe.throw('Comment must contain 1–4000 characters')
    users = user_list(mentions)
    if request_key is None:
        insert_comment(name, body, users)
        return comments(name)
    from relay_core import locks
    from relay_core.messaging import request_hash
    # Comment is a Frappe DocType, so the used key lives in the cache for the retry window.
    seen = 'relay-ticket-comment:' + request_hash(request_key)
    with locks.lock(seen, timeout=30, blocking_timeout=10):
        if not frappe.cache.get_value(seen):
            insert_comment(name, body, users)
            frappe.db.commit()
            frappe.cache.set_value(seen, 1, expires_in_sec=COMMENT_KEY_SECONDS)
    return comments(name)


def insert_comment(name, body, users):
    """Every reader comments; mentioning colleagues needs write, so mentioned people cannot mention others."""
    # An AI that answers customers comments only in the chat it was called for, which the write check knows.
    doc = locked_ticket(name, 'write' if users or 'Relay Scoped Agent' in frappe.get_roles() else 'read')
    watching = watch(doc, users)
    if any(not can_follow(doc, user) for user in users):
        frappe.throw('A mentioned colleague cannot access this conversation', frappe.PermissionError)
    frappe.get_doc({'doctype': 'Comment', 'comment_type': 'Comment', 'reference_doctype': 'Relay Ticket',
        'reference_name': doc.name, 'content': html.escape(body.strip()), 'comment_email': frappe.session.user,
        'comment_by': frappe.utils.get_fullname(frappe.session.user)}).insert(ignore_permissions=True)
    from relay_core.realtime import changed
    changed(doc)
    notify(doc, [user for user in users if user not in watching], 'Mention',
           f'{frappe.utils.get_fullname(frappe.session.user)} mentioned you on a ticket')


def watch(doc, users):
    """On a ticket without a chat, mentioned users who cannot read it become its watchers, so they read it as
    people mentioned at creation do. Saving the ticket notifies them. Returns the added users."""
    if doc.get('messages') or not doc.get('business_name'):
        return []
    added = [user for user in users if not can_follow(doc, user)]
    if added:
        for user in added:
            doc.append('watchers', {'user': user})
        doc.save()
    return added
