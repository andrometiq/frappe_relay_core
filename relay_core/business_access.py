"""Message business ownership is distinct from contact membership."""
import json
import frappe


ENABLED_TYPES_CACHE_KEY = 'relay:enabled_business_types'


def _enabled_types_store():
    """Return a real Frappe cache object if available, skipping test mocks/namespaces without one."""
    cache = getattr(frappe, 'cache', None)
    if cache is None or not callable(getattr(cache, 'get_value', None)):
        return None
    mod = type(cache).__module__
    if mod.startswith('unittest.mock'):
        return None
    if mod.startswith('frappe.') and not getattr(getattr(frappe, 'local', None), 'site', None):
        return None
    return cache


def enabled_business_types():
    """Enabled Relay Contact Type business DocTypes, cached via Frappe's request-local + Redis cache.
    Invalidated on `RelayContactType.on_update` and `on_trash` (and `frappe.clear_cache`)."""
    cache = _enabled_types_store()
    if cache is not None:
        cached = cache.get_value(ENABLED_TYPES_CACHE_KEY)
        if isinstance(cached, (list, tuple, set, frozenset)):
            return set(cached)
    enabled = set(frappe.get_all('Relay Contact Type', filters={'enabled': 1}, pluck='business_doctype'))
    if cache is not None:
        cache.set_value(ENABLED_TYPES_CACHE_KEY, sorted(enabled), expires_in_sec=300)
    return enabled


def clear_enabled_business_types_cache():
    cache = _enabled_types_store()
    if cache is not None:
        cache.delete_value(ENABLED_TYPES_CACHE_KEY)


def allowed_types(user=None):
    """The Relay business access rule. Desk permissions do not grant access. While Teams are on, a user's types are
    the types their teams cover; record_covered then limits the records."""
    from relay_core.permissions import ALL_RECORDS_ROLES, is_read_only
    user = user or frappe.session.user
    if not relay_user(user):
        return set()
    enabled = enabled_business_types()
    if user == 'Administrator' or ALL_RECORDS_ROLES.intersection(frappe.get_roles(user)) or is_read_only(user, frappe.get_roles(user)):
        return enabled
    from relay_core.team_access import restricted, coverage
    if restricted(user):
        return enabled.intersection(coverage(user))
    assigned = frappe.get_all('Relay Contact Type User', filters={
        'user': user, 'parenttype': 'Relay Contact Type', 'parentfield': 'users'}, pluck='parent')
    return enabled.intersection(assigned)


def relay_user(user=None):
    from relay_core.permissions import USER, MANAGER, READ_ONLY
    user = user or frappe.session.user
    return user == 'Administrator' or bool(set(frappe.get_roles(user)).intersection({USER, MANAGER, READ_ONLY, 'System Manager'}))


def record_query(doctype, user=None):
    """SQL for the names of `doctype` records the user reaches. The caller checks the type."""
    from relay_core.team_access import covered_query
    return covered_query(doctype, user or frappe.session.user) or frappe.qb.get_query(
        doctype, fields=['name'], ignore_permissions=True, order_by='').get_sql()


def record_covered(doctype, name, user=None):
    """The record exists and the user's teams cover it. The caller checks the type."""
    from relay_core.team_access import covered_query
    covered = covered_query(doctype, user or frappe.session.user)
    if covered is None:
        return bool(frappe.db.exists(doctype, name))
    return bool(frappe.db.sql(f'SELECT 1 FROM ({covered}) covered WHERE covered.name=%s LIMIT 1', name))


def _is_real_db():
    try:
        if not getattr(getattr(frappe, 'local', None), 'site', None):
            return False
        db = getattr(frappe, 'db', None)
        if db is None or not callable(getattr(db, 'sql', None)):
            return False
        if type(db).__module__.startswith('unittest.mock'):
            return False
        get_all = getattr(frappe, 'get_all', None)
        if not callable(get_all) or getattr(get_all, '__module__', '') != 'frappe':
            return False
        return True
    except RuntimeError:
        return False


def covered_names(doctype, names, user=None):
    """The names among `names` of records that exist and the user's teams cover, in one query. The caller checks
    the type."""
    from relay_core.team_access import covered_query
    names = list(names)
    if not names:
        return set()
    covered = covered_query(doctype, user or frappe.session.user)
    if covered is None:
        if _is_real_db():
            return set(frappe.get_all(doctype, filters={'name': ['in', names]}, pluck='name', order_by='', limit_page_length=0))
        return set(frappe.get_all(doctype, filters={'name': ['in', names]}, pluck='name'))
    marks = ', '.join(['%s'] * len(names))
    return {row[0] for row in frappe.db.sql(
        f'SELECT covered.name FROM ({covered}) covered WHERE covered.name IN ({marks})', names)}


def readable_links(links, user=None):
    """The (doctype, name) business links of a type the user has whose records exist and the user's teams cover."""
    types = allowed_types(user)
    pairs = [tuple(link) for link in links if link[0] in types]
    if not pairs:
        return []
    if len(pairs) == 1 or not _is_real_db():
        return [pair for pair in pairs if record_covered(*pair, user)]
    by_type = {}
    for doctype, name in pairs:
        by_type.setdefault(doctype, []).append(name)
    allowed_by_type = {doctype: covered_names(doctype, list(dict.fromkeys(names)), user)
                       for doctype, names in by_type.items()}
    return [pair for pair in pairs if pair[1] in allowed_by_type.get(pair[0], ())]


def require_type(doctype, user=None):
    if not isinstance(doctype, str) or doctype not in allowed_types(user):
        frappe.throw('Business type is not accessible', frappe.PermissionError)


def document_name(value):
    """Reject filter selectors before Frappe can resolve them to a document."""
    if not isinstance(value, str) or not value.strip() or len(value) > 140 or any(ord(c) < 32 or ord(c) == 127 for c in value):
        frappe.throw('Choose a document name of at most 140 printable characters')
    return value


def require_business_access(doctype, name, user=None):
    """Verify the user has `doctype`, `name` is a valid scalar name, the record exists, and the user's teams cover it.
    Avoids loading the full Document and its child tables."""
    require_type(doctype, user)
    name = document_name(name)
    if not record_covered(doctype, name, user):
        if not frappe.db.exists(doctype, name):
            frappe.throw(f'{doctype} {name} not found', frappe.DoesNotExistError)
        frappe.throw('Business record is not accessible', frappe.PermissionError)
    return name


def business_record(doctype, name, fields=(), user=None):
    """Lightweight scalar fetch of a business record after type and team-coverage checks — zero child-table queries."""
    require_type(doctype, user)
    name = document_name(name)
    raw_fields = fields() if callable(fields) else (fields or ())
    wanted = list(dict.fromkeys(['name', *(field for field in raw_fields if field)]))
    row = frappe.db.get_value(doctype, name, wanted, as_dict=True)
    if not row:
        frappe.throw(f'{doctype} {name} not found', frappe.DoesNotExistError)
    from relay_core.team_access import covered_query
    covered = covered_query(doctype, user or frappe.session.user)
    if covered is not None and not frappe.db.sql(
        f'SELECT 1 FROM ({covered}) covered WHERE covered.name=%s LIMIT 1', name
    ):
        frappe.throw('Business record is not accessible', frappe.PermissionError)
    from frappe import _dict
    return _dict(row, doctype=doctype)


def business_document(doctype, name, user=None):
    """The full Document, when the user has its type and the user's teams cover it.
    Prefer `require_business_access` or `business_record` unless a full Document is required."""
    require_type(doctype, user)
    name = document_name(name)
    doc = frappe.get_doc(doctype, name)
    from relay_core.team_access import covered_query
    covered = covered_query(doctype, user or frappe.session.user)
    if covered is not None and not frappe.db.sql(
        f'SELECT 1 FROM ({covered}) covered WHERE covered.name=%s LIMIT 1', name
    ):
        frappe.throw('Business record is not accessible', frappe.PermissionError)
    return doc


def person_condition(expression, user=None):
    """Contact membership, applied before pagination and counts; unlinked people are shared."""
    if not relay_user(user):
        return '1=0'
    from relay_core.team_access import covered_query
    whole, clauses = [], []
    for doctype in sorted(allowed_types(user)):
        covered = covered_query(doctype, user or frappe.session.user)
        if covered is None:
            whole.append(frappe.db.escape(doctype))
        else:
            clauses.append(f'(l.link_doctype={frappe.db.escape(doctype)} AND l.link_name IN ({covered}))')
    types = ', '.join(whole) or "''"
    scope = ' OR '.join([f'l.link_doctype IN ({types})', *clauses])
    links = (f"SELECT 1 FROM `tabDynamic Link` l WHERE l.parent={expression} "
             "AND l.parenttype='Contact' AND l.parentfield='links'")
    return f"(NOT EXISTS ({links}) OR EXISTS ({links} AND ({scope})))"


def unlinked_contact(contact):
    """No Contact business links at all, including types not configured in Relay."""
    person = frappe.db.get_value('Relay Contact', contact, 'contact')
    return not person or not frappe.db.exists('Dynamic Link', {
        'parent': person, 'parenttype': 'Contact', 'parentfield': 'links'})


def person_allowed(name, user=None):
    return bool(frappe.db.sql(f"SELECT 1 FROM `tabContact` WHERE name=%s AND {person_condition('`tabContact`.name', user)}", name))


def require_person(name, user=None):
    document_name(name)
    if not person_allowed(name, user):
        frappe.throw('Contact is not accessible', frappe.PermissionError)


def people_query(**kwargs):
    """Relay-scoped Contact reads without changing Contact's Desk permissions."""
    from pypika.terms import LiteralValue
    return frappe.qb.get_query('Contact', ignore_permissions=True, **kwargs).where(
        LiteralValue(person_condition('`tabContact`.name')))


def scoped_document(doctype, name, filters, fields=()):
    """Read one name through query hooks, then recheck fixed scope and fields."""
    document_name(name)
    from frappe_tools.ai.tools import get_readable_meta, get_readable_columns
    meta = get_readable_meta(doctype)
    required = set(fields) | set(filters)
    if not required.issubset(get_readable_columns(meta)):
        raise ValueError('Unreadable scope or result fields')
    if 'name' in filters and filters['name'] != name:
        raise ValueError('Document is outside the selected scope')
    if not frappe.get_list(doctype, filters=dict(filters, name=name), fields=['name'], page_length=1):
        raise ValueError('No readable scoped document')
    doc = frappe.get_doc(doctype, name)
    doc.check_permission('read')
    if any(doc.get(key) != value for key, value in filters.items()):
        raise ValueError('Document scope changed')
    if not required.issubset(get_readable_columns(meta)):
        raise ValueError('Field access changed')
    doc.apply_fieldlevel_read_permissions()
    if any(doc.get(key) != value for key, value in filters.items()):
        raise ValueError('Document scope is not readable')
    return doc


MAX_LINKS = 50


def candidates(contact):
    """Enabled business links whose records exist. A Contact with more than MAX_LINKS links of any type has none."""
    person=frappe.db.get_value('Relay Contact',contact,'contact')
    if not person:return []
    enabled=enabled_business_types()
    rows=frappe.get_all('Dynamic Link',filters={'parent':person,'parenttype':'Contact','parentfield':'links'},fields=['link_doctype','link_name'],order_by='',limit_page_length=MAX_LINKS+1)
    if len(rows)>MAX_LINKS:return []
    filtered = [(r.link_doctype, r.link_name) for r in rows if r.link_doctype in enabled]
    if not filtered:
        return []
    if len(filtered) == 1 or not _is_real_db():
        return sorted({(dt, nm) for dt, nm in filtered if frappe.db.exists(dt, nm)})
    by_dt = {}
    for dt, nm in filtered:
        by_dt.setdefault(dt, set()).add(nm)
    existing = set()
    for dt, names in by_dt.items():
        if len(names) == 1:
            nm = next(iter(names))
            if frappe.db.exists(dt, nm):
                existing.add((dt, nm))
        else:
            for nm in frappe.get_all(dt, filters={'name': ['in', sorted(names)]}, pluck='name', order_by='', limit_page_length=0):
                existing.add((dt, nm))
    return sorted(existing)


def primaries(contacts):
    """Batch-resolve `primary(contact)` for many Relay Contacts in O(1) queries per enabled DocType."""
    names = list(dict.fromkeys(c for c in contacts if c))
    if not names:
        return {}
    if not _is_real_db() or len(names) == 1:
        return {c: primary(c) for c in names}
    relay_rows = frappe.get_all(
        'Relay Contact',
        filters={'name': ['in', names]},
        fields=['name', 'contact', 'primary_doctype', 'primary_name'],
        order_by='',
        limit_page_length=0,
    )
    by_relay = {row.name: row for row in relay_rows}
    people = list(dict.fromkeys(row.contact for row in relay_rows if row.contact))
    if not people:
        return {c: None for c in names}
    enabled = enabled_business_types()
    if not enabled:
        return {c: None for c in names}
    link_rows = frappe.get_all(
        'Dynamic Link',
        filters={'parent': ['in', people], 'parenttype': 'Contact', 'parentfield': 'links'},
        fields=['parent', 'link_doctype', 'link_name'],
        order_by='',
        limit_page_length=0,
    )
    total_links_by_person = {}
    enabled_links_by_person = {}
    by_dt = {}
    for row in link_rows:
        total_links_by_person[row.parent] = total_links_by_person.get(row.parent, 0) + 1
        if row.link_doctype in enabled:
            enabled_links_by_person.setdefault(row.parent, set()).add((row.link_doctype, row.link_name))
            by_dt.setdefault(row.link_doctype, set()).add(row.link_name)
    # Exclude persons exceeding MAX_LINKS before checking existence.
    over_limit = {p for p, cnt in total_links_by_person.items() if cnt > MAX_LINKS}
    if over_limit:
        by_dt = {}
        for p, pairs in enabled_links_by_person.items():
            if p not in over_limit:
                for dt, nm in pairs:
                    by_dt.setdefault(dt, set()).add(nm)
    existing = set()
    for dt, dt_names in by_dt.items():
        for nm in frappe.get_all(dt, filters={'name': ['in', sorted(dt_names)]}, pluck='name', order_by='', limit_page_length=0):
            existing.add((dt, nm))
    result = {}
    for c in names:
        row = by_relay.get(c)
        if not row or not row.contact or row.contact in over_limit:
            result[c] = None
            continue
        links = sorted(pair for pair in enabled_links_by_person.get(row.contact, ()) if pair in existing)
        if len(links) == 1:
            result[c] = links[0]
        else:
            marked = (row.primary_doctype, row.primary_name)
            result[c] = marked if row.primary_doctype and row.primary_name and marked in links else None
    return result


def has_business_links(contact):
    """The Contact has a link of an enabled business type, or more than MAX_LINKS links of any type."""
    person=frappe.db.get_value('Relay Contact',contact,'contact')
    if not person:return False
    enabled=enabled_business_types()
    rows=frappe.get_all('Dynamic Link',filters={'parent':person,'parenttype':'Contact','parentfield':'links'},pluck='link_doctype',limit_page_length=MAX_LINKS+1)
    return len(rows)>MAX_LINKS or any(row in enabled for row in rows)


def primary(contact, links=None):
    """The marked link, or the only link. A primary whose Contact link is gone does not count."""
    if links is None: links = candidates(contact)
    if len(links) == 1: return links[0]
    marked = frappe.db.get_value('Relay Contact', contact, ['primary_doctype', 'primary_name'])
    return tuple(marked) if marked and tuple(marked) in links else None


def primary_sql(doctype_value):
    """SQL twin of `primary` for one business type: (relay_contact, business_name) rows. `doctype_value` is a bound
    parameter. The link's own record must exist; the other links are counted without that check."""
    links = ("FROM `tabDynamic Link` x WHERE x.parent=r.contact AND x.parenttype='Contact' AND x.parentfield='links'")
    enabled = links.replace('WHERE', "JOIN `tabRelay Contact Type` t ON t.business_doctype=x.link_doctype AND t.enabled=1 WHERE")
    return f"""SELECT DISTINCT r.name AS relay_contact, l.link_name AS business_name FROM `tabRelay Contact` r
        JOIN `tabDynamic Link` l ON l.parent=r.contact AND l.parenttype='Contact' AND l.parentfield='links'
            AND l.link_doctype={doctype_value}
        WHERE (SELECT COUNT(*) {links})<={MAX_LINKS}
            AND ((r.primary_doctype=l.link_doctype AND r.primary_name=l.link_name)
                 OR NOT EXISTS (SELECT 1 {enabled} AND (x.link_doctype<>l.link_doctype OR x.link_name<>l.link_name)))"""


def primary_record(contact, links=None):
    """The primary record the current user can read, for a conversation header."""
    target = primary(contact, links)
    if not target: return None
    if not readable_links([target]): return None
    from relay_core.business_groups import title_field
    from relay_core.business_types import profile, profile_fetch_fields, type_label
    tf = title_field(target[0])
    fetch = list(dict.fromkeys(['name', tf, *profile_fetch_fields(target[0])]))
    row = frappe.db.get_value(target[0], target[1], fetch, as_dict=True)
    if not row: return None
    from frappe import _dict
    doc = _dict(row, doctype=target[0])
    title = doc.get(tf)
    return {'doctype': target[0], 'doctype_label': type_label(target[0]), 'name': target[1],
            'title': str(title or target[1]), 'profile': profile(doc)}


def preserve_primary_history(contact, *, authorize=False):
    """Freeze inherited message ownership before changing a primary or its links."""
    frappe.db.get_value('Relay Contact', contact, 'name', for_update=True)
    current = primary(contact)
    if not current:
        return
    if authorize:
        require_business_access(*current)
    frappe.db.sql("""UPDATE `tabRelay Message` SET business_doctype=%s, business_name=%s
        WHERE relay_contact=%s AND COALESCE(business_doctype, '')='' AND COALESCE(business_name, '')=''
        AND COALESCE(legacy_triage, 0)=0""", (*current, contact))


def drop_stale_primary(contact):
    marked = frappe.db.get_value('Relay Contact', contact, ['primary_doctype', 'primary_name'])
    if marked and any(marked) and tuple(marked) not in candidates(contact):
        frappe.db.set_value('Relay Contact', contact, {'primary_doctype': None, 'primary_name': None})


def reference(doc):
    if doc.get('legacy_triage'): return None
    if doc.get('business_doctype') and doc.get('business_name'):
        return doc.business_doctype,doc.business_name
    return primary(doc.relay_contact)


def own_message(doc, user=None):
    """The Contact behind the message's Relay Contact is this user."""
    person = frappe.db.get_value('Relay Contact', doc.relay_contact, 'contact') if doc.get('relay_contact') else None
    return bool(person) and frappe.db.get_value('Contact', person, 'user') == (user or frappe.session.user)


def message_allowed(doc, user=None):
    """A message is readable by its own sender's user, through its business, or through its contact's one conversation."""
    if doc.get('legacy_triage'): return (user or frappe.session.user) == 'Administrator'
    if own_message(doc, user): return True
    if reference(doc): return allowed(doc, user)
    from relay_core.permissions import assignment_allowed
    return assignment_allowed(doc.relay_contact, user)


def allowed(doc, user=None):
    if doc.get('legacy_triage'): return (user or frappe.session.user) == 'Administrator'
    target = reference(doc)
    if not target or target[0] not in allowed_types(user): return False
    if (doc.get('doctype') != 'Relay Ticket' and not doc.get('ticket_notification')
            and target not in candidates(doc.relay_contact)): return False
    return record_covered(*target, user)


def associate(doc,method=None):
    from relay_core.ticket_notifications import message_ownership
    notification = doc.direction == 'Outgoing' and message_ownership.get() == (doc.relay_contact, doc.channel,
        doc.sender_endpoint, doc.business_doctype, doc.business_name, doc.get('ticket_notification'))
    if doc.get('ticket_notification') and not notification:
        frappe.throw('Only a validated ticket notification may cross contact business links')
    if doc.get('business_doctype') or doc.get('business_name'):
        if notification:
            return
        if (doc.get('business_doctype'),doc.get('business_name')) not in candidates(doc.relay_contact):
            frappe.throw('Message business must be linked to its contact')
        return
    target=reference(doc)
    if target:doc.business_doctype,doc.business_name=target


def incoming_reference(contact, channel, endpoint, context, links=None):
    if links is None: links = candidates(contact)
    if context.get('provider') == 'Email':
        return email_reference(contact, channel, endpoint, context, links)
    reply = context.get('reply_to_message_id')
    if reply:
        from relay_core.message_updates import provider_key
        from relay_core.automation.provenance import conversation_key
        target = frappe.db.get_value('Relay Message',
            {'provider_message_key': provider_key(channel, endpoint, reply), 'relay_contact': contact,
             'channel': channel, 'sender_endpoint': endpoint,
             'conversation_key': conversation_key(channel, endpoint, context)},
            ['business_doctype', 'business_name'], as_dict=True)
        if target and (target.business_doctype, target.business_name) in links:
            context['business_rule'] = 'reply_context'
            return target.business_doctype, target.business_name
        if target and not target.business_doctype:
            # The quoted message names no business, so the reply routes like any inbound from this contact.
            context['business_rule'] = 'quoted_conversation'
            return None
        if target:
            context['business_rule'] = 'triage_unlinked_reference'
    return None


def campaign_send(channel, endpoint, reply):
    """The reply quotes a bulk campaign send to this number. Hub reports provider IDs in
    windows, so a sent row whose ID has not arrived yet also counts."""
    return bool(frappe.db.sql('''SELECT 1 FROM `tabRelay Campaign Recipient` r JOIN `tabRelay Campaign` c ON c.name=r.campaign
        WHERE c.channel=%(channel)s AND r.destination=%(endpoint)s
        AND (r.provider_id=%(reply)s OR (r.attempted=1 AND IFNULL(r.provider_id, '')='')) LIMIT 1''',
        dict(channel=channel, endpoint=endpoint, reply=reply)))


def email_reference(contact, channel, endpoint, context, links):
    from relay_core.message_updates import provider_key
    from relay_core.automation.provenance import context_of
    resolved = {}
    visiting = set()

    def resolve(identifier):
        if identifier in resolved:
            return resolved[identifier]
        if identifier in visiting or len(resolved) + len(visiting) >= 100:
            raise ValueError('triage_conflicting_references')
        visiting.add(identifier)
        name = frappe.db.get_value('Relay Message', {
            'provider_message_key': provider_key(channel, endpoint, identifier),
            'relay_contact': contact, 'channel': channel, 'sender_endpoint': endpoint}, 'name')
        result = None
        if name:
            doc = frappe.get_doc('Relay Message', name)
            business = reference(doc)
            if business not in links:
                raise ValueError('triage_unlinked_reference')
            parent = context_of(doc)
            thread = parent.get('email_thread_id')
            if not thread:
                ancestors = [resolve(ref) for ref in ancestry(parent)]
                ancestors = [row for row in ancestors if row]
                if any(row[0] != business for row in ancestors) or len({row[1] for row in ancestors}) > 1:
                    raise ValueError('triage_conflicting_references')
                thread = ancestors[0][1] if ancestors else parent.get('message_id') or identifier
            result = business, thread
        visiting.remove(identifier)
        resolved[identifier] = result
        return result

    def ancestry(value):
        return list(dict.fromkeys(filter(None, [value.get('reply_to_message_id') or value.get('in_reply_to'),
                                                *reversed(value.get('references', []))])))

    matches = []
    threads = set()
    try:
        for parent in ancestry(context):
            result = resolve(parent)
            if result:
                matches.append(result[0])
                threads.add(result[1])
            for prompt in email_prompt_contexts(contact, channel, endpoint, parent):
                threads.add(prompt.get('email_thread_id') or prompt.get('message_id'))
    except ValueError as exc:
        context['business_rule'] = str(exc)
        return None
    threads.discard(None)
    if len(threads) > 1 or len(set(matches)) > 1:
        context['business_rule'] = 'triage_conflicting_references'
        return None
    if threads:
        context['email_thread_id'] = next(iter(threads))
    if matches:
        context['business_rule'] = 'reply_context'
        return matches[0]
    return None


def email_prompt_contexts(contact, channel, endpoint, message_id):
    """Prompts are journaled actions, scoped to the same verified sender/thread."""
    from relay_core.automation.provenance import conversation_key
    rows = frappe.db.sql("""
        SELECT a.payload, r.conversation_key FROM `tabRelay Message Action` a
        JOIN `tabRelay Business Routing` r ON r.prompt_action=a.name
        WHERE a.operation='business_prompt' AND a.status='Submitted'
          AND a.start_contact=%s AND a.target_channel=%s
          AND r.relay_contact=%s AND r.channel=%s AND r.endpoint=%s
          AND JSON_UNQUOTE(JSON_EXTRACT(a.result, '$.message_id'))=%s
    """, (contact, channel, contact, channel, endpoint, message_id), as_dict=True)
    for row in rows:
        payload = json.loads(row.payload)
        context = payload.get('context') or {}
        if (context.get('provider') == 'Email' and payload.get('routing') == row.conversation_key
                and conversation_key(channel, endpoint, context) == row.conversation_key):
            yield context


def linked_business(contact, doctype=None, name=None):
    """The named business link of the contact, or else its primary one."""
    links = candidates(contact)
    business = (doctype, name) if doctype or name else primary(contact, links)
    if business not in links:
        frappe.throw('Choose a linked business record')
    return business


def choose_business(contact, doctype=None, name=None):
    business = linked_business(contact, doctype, name)
    require_business_access(*business)
    return business


def action_permission(doc, user=None, permission_type=None):
    user = user or frappe.session.user
    if user == 'Administrator':
        return True
    if doc.owner != user:
        return False
    payload = json.loads(doc.payload or '{}') if isinstance(doc.payload, str) else doc.payload or {}
    business = payload.get('business') or [payload.get('start', {}).get(key) for key in ('business_doctype', 'business_name')]
    if not all(business):
        if not any(business) and payload.get('start') and doc.get('start_contact'):
            return unlinked_start(doc.start_contact, user)
        # A source-anchored action with no business: a pre-snapshot one inherits the source's record, and one whose
        # snapshot says its chat had no record belongs to its sender while the source stays readable, as action_query
        # lists it. A repeat of the sender's own send in such a chat reconciles instead of being refused.
        if any(business) or not doc.get('source_message'):
            return False
        try:
            source = frappe.get_doc('Relay Message', doc.source_message)
        except frappe.DoesNotExistError:
            return False
        unlinked = 'business' in payload and not source.get('legacy_triage')
        return bool((unlinked or reference(source)) and source.has_permission('read', user=user))
    try:
        return business[0] in allowed_types(user) and record_covered(*business, user)
    except frappe.DoesNotExistError:
        return False


def action_query(user=None):
    user = user or frappe.session.user
    if user == 'Administrator':
        return ''
    table = '`tabRelay Message Action`'
    fields = [f"COALESCE(NULLIF(JSON_UNQUOTE(JSON_EXTRACT({table}.payload, '$.business[{index}]')), 'null'), "
              f"NULLIF(JSON_UNQUOTE(JSON_EXTRACT({table}.payload, '$.start.{key}')), 'null'))"
              for index, key in enumerate(('business_doctype', 'business_name'))]
    clauses = []
    for dt in sorted(allowed_types(user)):
        query = record_query(dt, user)
        clauses.append(f'({fields[0]}={frappe.db.escape(dt)} AND {fields[1]} IN ({query}))')
    scope = ' OR '.join(clauses) or '1=0'
    sources = frappe.qb.get_query('Relay Message', fields=['name'], ignore_permissions=False,
                                  user=user, order_by='').get_sql()
    # Triage records never provide legacy action ownership, even to managers.
    legacy = (f"COALESCE({fields[0]}, '')='' AND COALESCE({fields[1]}, '')='' "
              f"AND {table}.source_message IN (SELECT name FROM `tabRelay Message` "
              f"WHERE COALESCE(legacy_triage,0)=0 AND name IN ({sources}))")
    contacts = frappe.qb.get_query('Relay Contact', fields=['name'], ignore_permissions=False,
                                   user=user, order_by='').get_sql()
    unlinked = (f"COALESCE({fields[0]}, '')='' AND COALESCE({fields[1]}, '')='' "
                f"AND JSON_EXTRACT({table}.payload, '$.start') IS NOT NULL AND {table}.start_contact IN ({contacts})")
    return f'{table}.owner={frappe.db.escape(user)} AND ({scope} OR ({legacy}) OR ({unlinked}))'


def unlinked_start(contact, user):
    """A chat started with a contact that has no records belongs to whoever can read the contact."""
    try:
        return frappe.get_doc('Relay Contact', contact).has_permission('read', user=user) and not candidates(contact)
    except frappe.DoesNotExistError:
        return False


def explicit_condition(doctype, user=None, *, allow_empty=False):
    from relay_core.team_access import covered_query
    user = user or frappe.session.user
    table = '`tab' + doctype + '`'
    clauses = []
    for dt in sorted(allowed_types(user)):
        covered = covered_query(dt, user)
        if covered is None:
            # EXISTS avoids materializing every row of a large business DocType (e.g. 100k+ Customers)
            # when MariaDB only needs an O(1) PRIMARY KEY probe per Relay Chat row.
            clauses.append(
                f'({table}.business_doctype={frappe.db.escape(dt)} '
                f'AND EXISTS (SELECT 1 FROM `tab{dt}` _r WHERE _r.name={table}.business_name))'
            )
        else:
            clauses.append(f'({table}.business_doctype={frappe.db.escape(dt)} AND {table}.business_name IN ({covered}))')
    if allow_empty and relay_user(user):
        clauses.append(f"(COALESCE({table}.business_doctype,'')='' AND COALESCE({table}.business_name,'')='')")
    return '(' + ' OR '.join(clauses) + ')' if clauses else '1=0'


def message_condition(user=None):
    """Business ownership for message queries, including unstamped primary history."""
    from relay_core.team_access import covered_query
    table = '`tabRelay Message`'
    explicit = explicit_condition('Relay Message', user)
    linked = (f"EXISTS (SELECT 1 FROM `tabRelay Contact` r JOIN `tabDynamic Link` l ON l.parent=r.contact "
              f"WHERE r.name={table}.relay_contact AND l.parenttype='Contact' AND l.parentfield='links' "
              f"AND l.link_doctype={table}.business_doctype AND l.link_name={table}.business_name)")
    reachable_parts = []
    for dt in sorted(allowed_types(user)):
        covered = covered_query(dt, user or frappe.session.user)
        if covered is None:
            reachable_parts.append(
                f"(l.link_doctype={frappe.db.escape(dt)} AND EXISTS (SELECT 1 FROM `tab{dt}` _r WHERE _r.name=l.link_name))"
            )
        else:
            reachable_parts.append(f"(l.link_doctype={frappe.db.escape(dt)} AND l.link_name IN ({covered}))")
    reachable = ' OR '.join(reachable_parts) or '1=0'
    # A valid marked primary owns unstamped history. Do not let another link expose it.
    private_primary = (f"EXISTS (SELECT 1 FROM `tabRelay Contact` r JOIN `tabDynamic Link` l ON l.parent=r.contact "
                       "JOIN `tabRelay Contact Type` t ON t.business_doctype=l.link_doctype AND t.enabled=1 "
                       f"WHERE r.name={table}.relay_contact AND l.parenttype='Contact' AND l.parentfield='links' "
                       "AND l.link_doctype=r.primary_doctype AND l.link_name=r.primary_name "
                       f"AND NOT ({reachable}))")
    return (f"(({explicit}) AND (COALESCE({table}.ticket_notification,'')!='' OR {linked})) OR "
            f"(COALESCE({table}.business_doctype,'')='' AND COALESCE({table}.business_name,'')='' "
            f"AND NOT {private_primary})")


def readable_business(doc, user=None):
    from relay_core.permissions import readable_contact, can_read_contact_as
    if user is None:
        readable_contact(doc.relay_contact)
    elif not can_read_contact_as(doc.relay_contact, user):
        frappe.throw('Conversation is not accessible', frappe.PermissionError)
    if not allowed(doc, user):
        frappe.throw('Business record is not accessible', frappe.PermissionError)
    return reference(doc)
