"""Relay Chat rows: one per business record, and one per chat whose messages name no record.

The Relay Message after_insert hook keeps each row current and the operator read paths lower its shared
unread count, so the inbox list reads one table."""
import frappe

CHAT = 'Relay Chat'
CONTACT = 'Relay Contact'
FIELDS = ['name', 'last_message', 'last_message_at', 'unread_count']
PREVIEW_FIELDS = ['name', 'relay_contact', 'channel', 'direction', 'sent_at', 'creation', 'content', 'message_data',
                  'transcript', 'business_doctype', 'business_name']


def key_of(message, owners=None):
    """The (doctype, name) chat of a message: its business record, else the record that owns its contact's unstamped
    messages as in the record's thread, else its Relay Contact. Triage messages have none.

    `owners` maps a Relay Contact to that owning record, or None, when the caller has them."""
    if message.get('legacy_triage'):
        return None
    if message.get('business_doctype') and message.get('business_name'):
        return message.get('business_doctype'), message.get('business_name')
    contact = message.get('relay_contact')
    if owners is None:
        from relay_core.business_access import primary
        owners = {contact: primary(contact)}
    return owners.get(contact) or (CONTACT, contact)


def on_message(doc, method=None):
    key = key_of(doc)
    if key:
        record(key, doc)


def record(key, message):
    """Move the chat to a newer message and count an incoming live message as unread; a reply answers its thread.

    Uses an atomic INSERT ... ON DUPLICATE KEY UPDATE instead of SELECT ... FOR UPDATE so concurrent message
    inserts never serialize behind a row lock."""
    stamp = frappe.utils.get_datetime(message.get('sent_at') or message.creation)
    is_live_incoming = message.get('direction') == 'Incoming' and not message.get('legacy_source')
    _upsert_chat(key, message, stamp, is_live_incoming)
    if message.get('direction') == 'Outgoing':
        current_unread = frappe.db.get_value(CHAT, {'business_doctype': key[0], 'business_name': key[1]}, 'unread_count') or 0
        if current_unread:
            unread = unread_total(key)
            if unread < current_unread:
                _lower_unread(key, unread)


def _upsert_chat(key, message, stamp, is_live_incoming):
    """Atomically create or advance one Relay Chat row without SELECT ... FOR UPDATE."""
    now, user = frappe.utils.now_datetime(), frappe.session.user
    latest = latest_values(message, stamp)
    params = {
        'name': frappe.generate_hash(length=12),
        'creation': now,
        'modified': now,
        'owner': user,
        'modified_by': user,
        'business_doctype': key[0],
        'business_name': key[1],
        'title': (title(key) or '')[:140],
        'last_message': latest['last_message'],
        'last_message_at': latest['last_message_at'],
        'last_contact': latest['last_contact'],
        'last_channel': latest['last_channel'],
        'last_message_preview': latest['last_message_preview'],
        'unread_count': 1 if is_live_incoming else 0,
        'is_unread': 1 if is_live_incoming else 0,
    }
    if getattr(getattr(frappe, 'conf', None), 'db_type', None) == 'postgres':
        newer = (
            '("tabRelay Chat".last_message_at IS NULL '
            'OR %(last_message_at)s > "tabRelay Chat".last_message_at '
            'OR (%(last_message_at)s = "tabRelay Chat".last_message_at '
            "AND %(last_message)s > COALESCE(\"tabRelay Chat\".last_message, '')))"
        )
        unread_clause = (
            ', unread_count = COALESCE("tabRelay Chat".unread_count, 0) + 1, is_unread = 1'
            if is_live_incoming else ''
        )
        frappe.db.sql(
            f"""INSERT INTO "tabRelay Chat" (
                name, creation, modified, owner, modified_by,
                business_doctype, business_name, title,
                last_message, last_message_at, last_contact, last_channel, last_message_preview,
                unread_count, is_unread
            ) VALUES (
                %(name)s, %(creation)s, %(modified)s, %(owner)s, %(modified_by)s,
                %(business_doctype)s, %(business_name)s, %(title)s,
                %(last_message)s, %(last_message_at)s, %(last_contact)s, %(last_channel)s, %(last_message_preview)s,
                %(unread_count)s, %(is_unread)s
            )
            ON CONFLICT (business_doctype, business_name) DO UPDATE SET
                title = CASE WHEN {newer} THEN %(title)s ELSE "tabRelay Chat".title END,
                last_contact = CASE WHEN {newer} THEN %(last_contact)s ELSE "tabRelay Chat".last_contact END,
                last_channel = CASE WHEN {newer} THEN %(last_channel)s ELSE "tabRelay Chat".last_channel END,
                last_message_preview = CASE WHEN {newer} THEN %(last_message_preview)s ELSE "tabRelay Chat".last_message_preview END,
                last_message = CASE WHEN {newer} THEN %(last_message)s ELSE "tabRelay Chat".last_message END,
                last_message_at = CASE WHEN "tabRelay Chat".last_message_at IS NULL OR %(last_message_at)s > "tabRelay Chat".last_message_at THEN %(last_message_at)s ELSE "tabRelay Chat".last_message_at END{unread_clause}""",
            params,
        )
        return
    # MariaDB evaluates ON DUPLICATE KEY UPDATE assignments left-to-right; keep last_message and
    # last_message_at at the end so earlier CASE expressions inspect the pre-update values.
    newer = (
        '(last_message_at IS NULL '
        'OR %(last_message_at)s > last_message_at '
        "OR (%(last_message_at)s = last_message_at AND %(last_message)s > COALESCE(last_message, '')))"
    )
    unread_clause = ', unread_count = COALESCE(unread_count, 0) + 1, is_unread = 1' if is_live_incoming else ''
    frappe.db.sql(
        f"""INSERT INTO `tabRelay Chat` (
            name, creation, modified, owner, modified_by,
            business_doctype, business_name, title,
            last_message, last_message_at, last_contact, last_channel, last_message_preview,
            unread_count, is_unread
        ) VALUES (
            %(name)s, %(creation)s, %(modified)s, %(owner)s, %(modified_by)s,
            %(business_doctype)s, %(business_name)s, %(title)s,
            %(last_message)s, %(last_message_at)s, %(last_contact)s, %(last_channel)s, %(last_message_preview)s,
            %(unread_count)s, %(is_unread)s
        )
        ON DUPLICATE KEY UPDATE
            title = CASE WHEN {newer} THEN %(title)s ELSE title END,
            last_contact = CASE WHEN {newer} THEN %(last_contact)s ELSE last_contact END,
            last_channel = CASE WHEN {newer} THEN %(last_channel)s ELSE last_channel END,
            last_message_preview = CASE WHEN {newer} THEN %(last_message_preview)s ELSE last_message_preview END,
            last_message = CASE WHEN {newer} THEN %(last_message)s ELSE last_message END,
            last_message_at = CASE WHEN last_message_at IS NULL OR %(last_message_at)s > last_message_at THEN %(last_message_at)s ELSE last_message_at END{unread_clause}""",
        params,
    )


def _lower_unread(key, unread):
    """Atomically lower a chat's unread count without holding a prior row lock."""
    frappe.db.sql(
        """UPDATE `tabRelay Chat`
           SET unread_count = LEAST(unread_count, %(unread)s),
               is_unread = CASE WHEN LEAST(unread_count, %(unread)s) > 0 THEN 1 ELSE 0 END
           WHERE business_doctype = %(business_doctype)s
             AND business_name = %(business_name)s
             AND unread_count > %(unread)s""",
        {'business_doctype': key[0], 'business_name': key[1], 'unread': int(unread)},
    )


def newer_values(chat, key, message):
    """The row values of `message` when it is newer than the chat's last message, else none."""
    stamp = frappe.utils.get_datetime(message.get('sent_at') or message.creation)
    current = (frappe.utils.get_datetime(chat.last_message_at), chat.last_message or '') if chat.last_message_at else None
    if current is not None and (stamp, message.name) <= current:
        return {}
    return dict(latest_values(message, stamp), title=title(key))


def merge(contact, key):
    """The chat's messages now belong to record `key`, so the record's row takes over the chat's row."""
    old = frappe.db.get_value(CHAT, {'business_doctype': CONTACT, 'business_name': contact}, FIELDS, as_dict=True, for_update=True)
    if not old:
        return
    chat = locked(key)
    values = newer_values(chat, key, frappe.get_doc('Relay Message', old.last_message)) if old.last_message else {}
    unread = (chat.unread_count or 0) + (old.unread_count or 0)
    frappe.db.set_value(CHAT, chat.name, dict(values, unread_count=unread, is_unread=int(unread > 0)), update_modified=False)
    frappe.db.delete(CHAT, {'name': old.name})


def latest_values(message, stamp):
    from relay_core.inbox import directory_preview
    return {'last_message': message.name, 'last_message_at': stamp, 'last_contact': message.get('relay_contact'),
            'last_channel': message.get('channel'), 'last_message_preview': directory_preview(message)}


def locked(key):
    """The chat row of a key, created when missing, locked until the transaction ends.

    The unique (business_doctype, business_name) index makes a concurrent first message reuse the same row."""
    filters = {'business_doctype': key[0], 'business_name': key[1]}
    chat = frappe.db.get_value(CHAT, filters, FIELDS, as_dict=True, for_update=True)
    if chat:
        return chat
    insert([(*key, title(key))])
    return frappe.db.get_value(CHAT, filters, FIELDS, as_dict=True, for_update=True)


def insert(rows, values=()):
    """Insert new chat rows of (doctype, name, title, *values); `values` names the extra columns."""
    now, user = frappe.utils.now_datetime(), frappe.session.user
    frappe.db.bulk_insert(CHAT, ['name', 'creation', 'modified', 'owner', 'modified_by', 'business_doctype', 'business_name',
                                 'title', *values],
                          [(frappe.generate_hash(length=12), now, now, user, user, *row) for row in rows], ignore_duplicates=True)


def title(key):
    doctype, name = key
    if doctype == CONTACT:
        row = frappe.db.get_value(CONTACT, name, ['display_name', 'contact'], as_dict=True) or {}
        return row.get('display_name') or row.get('contact') or name
    from relay_core.business_groups import title_field
    field = title_field(doctype)
    return (frappe.db.get_value(doctype, name, field) if field != 'name' else None) or name


def mark_read(key, *, everything=False):
    """Count the chat's unread messages again after a reader stored the reads of the messages they saw.

    `everything` marks the whole chat read: the reader reads the newest message of each unread thread."""
    chat = frappe.db.get_value(CHAT, {'business_doctype': key[0], 'business_name': key[1]}, FIELDS, as_dict=True, for_update=True)
    if not chat or not chat.unread_count:
        return
    if everything:
        from relay_core.message_reads import insert_reads
        insert_reads([(thread[0], newest) for thread, (_, _, newest) in thread_unread(key).items()])
    unread = unread_total(key)
    if unread < chat.unread_count:
        frappe.db.set_value(CHAT, chat.name, {'unread_count': unread, 'is_unread': int(unread > 0)}, update_modified=False)
        changed()


def mark_unread(key):
    chat = frappe.db.get_value(CHAT, {'business_doctype': key[0], 'business_name': key[1]}, FIELDS, as_dict=True, for_update=True)
    if chat:
        frappe.db.set_value(CHAT, chat.name, {'unread_count': max(chat.unread_count or 0, 1), 'is_unread': 1},
                            update_modified=False)
        changed()


def unread_total(key):
    return sum(count for count, _, _ in thread_unread(key).values())


def thread_unread(key, contacts=None):
    """{(relay_contact, channel, endpoint): (unread count, first unread, newest unread)} of the chat's unread threads."""
    where, values = chat_condition(key)
    if contacts is None:
        contacts = (key[1],) if key[0] == CONTACT else people(where, values)
        if not contacts:
            return {}
    return unread_by_thread(where, values, contacts=contacts)


def unread_by_chat(keys):
    """thread_unread of several chats: {(doctype, name): {(relay_contact, channel, endpoint): (count, first, newest)}}.

    One query for the record chats and one for the contact chats. Each reads its own index; together in one OR they read
    the whole message table. Records of one type are one IN list, so MariaDB scans `relay_business_name` by range."""
    by_doctype = {}
    for doctype, name in dict.fromkeys(keys):
        by_doctype.setdefault(doctype, []).append(name)
    # Each message's chat: its business record, else its contact, as chat_condition splits them.
    chat = [f"IF(COALESCE(m.business_name, '')='', '{CONTACT}', m.business_doctype)",
            "IF(COALESCE(m.business_name, '')='', m.relay_contact, m.business_name)"]
    result = {}
    contacts = tuple(by_doctype.pop(CONTACT, ()))
    if contacts:
        where = "m.relay_contact IN %(names)s AND COALESCE(m.business_name, '')='' AND COALESCE(m.legacy_triage, 0)=0"
        rows = list(unread_threads(where, {'names': contacts}, chat, contacts=contacts))
    else:
        rows = []
    if by_doctype:
        parts, values = [], {}
        for index, (doctype, names) in enumerate(by_doctype.items()):
            parts.append(f'(m.business_doctype=%(doctype_{index})s AND m.business_name IN %(names_{index})s)')
            values.update({f'doctype_{index}': doctype, f'names_{index}': tuple(names)})
        where = ' OR '.join(parts)
        if contacts := people(where, values):
            rows += unread_threads(where, values, chat, contacts=contacts)
    for row in rows:
        result.setdefault((row[0], row[1]), {})[tuple(row[2:5])] = tuple(row[5:])
    return result


def people(where, values):
    """The contacts with messages in these record chats. Without them unread_threads reads every thread of the site."""
    return tuple(row[0] for row in frappe.db.sql(
        f'SELECT DISTINCT m.relay_contact FROM `tabRelay Message` m WHERE ({where}) AND m.relay_contact IS NOT NULL', values))


def unread_by_thread(where, values=None, contacts=None):
    """thread_unread of the messages matching `where`."""
    return {tuple(row[:3]): tuple(row[3:]) for row in unread_threads(where, values, contacts=contacts)}


def chat_condition(key):
    """The SQL condition, on alias m, of the messages whose incoming ones the chat's unread count covers."""
    if key[0] == CONTACT:
        return ("m.relay_contact=%(contact)s AND COALESCE(m.business_name, '')='' AND COALESCE(m.legacy_triage, 0)=0",
                {'contact': key[1]})
    return 'm.business_doctype=%(doctype)s AND m.business_name=%(name)s', {'doctype': key[0], 'name': key[1]}


def unread_threads(where, values=None, key=(), contacts=None):
    """Rows of (*key, relay_contact, channel, endpoint, unread count, first unread, newest unread) for the threads of the
    messages matching `where` (SQL on alias m) that have unread messages. `key` adds SQL columns of m to group by.

    This is the one unread rule: a thread is one contact endpoint on one channel, and its unread messages are its live
    incoming messages after the newest reply or operator read on that thread. Each thread keeps its own position, so
    reading or answering one thread never hides the unread messages of another.

    Uses Loose Index Scans (`GROUP BY x.direction, x.relay_contact, x.channel, x.sender_endpoint`) on
    `relay_dir_thread_name` to identify only threads with `MAX(Incoming) > MAX(Outgoing/Read)` in O(#threads)
    before touching `tabRelay Message` rows."""
    columns = [*key, 'm.relay_contact', 'm.channel', "COALESCE(m.sender_endpoint, '')"]
    groups = ', '.join(str(index) for index in range(1, len(columns) + 1))
    params = dict(values or {})
    contact_clause = ''
    if contacts:
        contact_list = tuple(dict.fromkeys(contacts))
        if len(contact_list) == 1 and params.get('contact') == contact_list[0]:
            contact_clause = ' AND x.relay_contact=%(contact)s'
        else:
            params['_relay_contacts'] = contact_list
            contact_clause = ' AND x.relay_contact IN %(_relay_contacts)s'
    return frappe.db.sql(f"""SELECT {', '.join(columns)}, COUNT(*), MIN(m.name), MAX(m.name)
        FROM (
            SELECT i.thread_contact, i.thread_channel, i.thread_endpoint, COALESCE(s.seen, '') AS seen
            FROM (
                SELECT relay_contact AS thread_contact, channel AS thread_channel,
                       COALESCE(sender_endpoint, '') AS thread_endpoint, MAX(max_inc) AS max_inc
                FROM (
                    SELECT x.relay_contact, x.channel, x.sender_endpoint, MAX(x.name) AS max_inc
                    FROM `tabRelay Message` x
                    WHERE x.direction='Incoming'{contact_clause}
                    GROUP BY x.direction, x.relay_contact, x.channel, x.sender_endpoint
                ) raw_inc
                GROUP BY 1, 2, 3
            ) i
            LEFT JOIN (
                SELECT thread_contact, thread_channel, COALESCE(thread_endpoint, '') AS thread_endpoint, MAX(seen) AS seen
                FROM (
                    SELECT x.relay_contact AS thread_contact, x.channel AS thread_channel,
                           x.sender_endpoint AS thread_endpoint, MAX(x.name) AS seen
                    FROM `tabRelay Message` x
                    WHERE x.direction='Outgoing'{contact_clause}
                    GROUP BY x.direction, x.relay_contact, x.channel, x.sender_endpoint
                    UNION ALL
                    SELECT x.relay_contact, x.channel, x.sender_endpoint, MAX(x.name)
                    FROM `tabRelay Message Read` r
                    JOIN `tabRelay Message` x ON x.name=r.message
                    WHERE 1=1{contact_clause}
                    GROUP BY x.relay_contact, x.channel, x.sender_endpoint
                ) seen_parts
                GROUP BY 1, 2, 3
            ) s
              ON s.thread_contact=i.thread_contact AND s.thread_channel=i.thread_channel AND s.thread_endpoint=i.thread_endpoint
            WHERE i.max_inc>COALESCE(s.seen, '')
        ) active
        JOIN `tabRelay Message` m
          ON m.direction='Incoming'
         AND m.relay_contact=active.thread_contact
         AND m.channel=active.thread_channel
         AND COALESCE(m.sender_endpoint, '')=active.thread_endpoint
         AND m.name>active.seen
        WHERE ({where}) AND (m.legacy_source IS NULL OR m.legacy_source='')
        GROUP BY {groups}""", params)


def changed():
    """A shared read state changed: counts start over and chat lists reload. The event names no chat."""
    from relay_core.queue_counts import invalidate
    invalidate()
    from relay_core.realtime import readers_changed
    readers_changed({'kind': 'chats'}, 'Relay Message')


def install_index():
    frappe.db.add_unique(CHAT, ['business_doctype', 'business_name'], 'relay_chat_record')
    for name, columns in (
        ('relay_chat_time', ['last_message_at', 'name']),
        ('relay_chat_type_time', ['business_doctype', 'last_message_at', 'name']),
        ('relay_chat_type_unread_time', ['business_doctype', 'is_unread', 'last_message_at', 'name']),
        ('relay_chat_unread_time', ['is_unread', 'last_message_at', 'name']),
        ('relay_chat_channel_time', ['last_channel', 'last_message_at', 'name']),
        ('relay_chat_contact_time', ['last_contact', 'last_message_at', 'name']),
        ('relay_chat_covering', ['business_doctype', 'business_name', 'last_channel', 'last_message_at', 'unread_count', 'is_unread']),
    ):
        try:
            frappe.db.add_index(CHAT, columns, name)
        except Exception:
            frappe.logger('relay_core').warning(f'Could not add chat index {name} on {CHAT}({columns})', exc_info=True)


def query(user=None):
    """Business types and shared unlinked chats, with scope applied before pagination."""
    from relay_core.business_access import explicit_condition, relay_user
    if not relay_user(user): return '1=0'
    table = '`tabRelay Chat`'
    records = explicit_condition(CHAT, user)
    if not records: records = '1=1'
    contacts = frappe.qb.get_query(CONTACT, fields=['name'], ignore_permissions=False, user=user, order_by='').get_sql()
    return f"({records} OR ({table}.business_doctype='{CONTACT}' AND {table}.business_name IN ({contacts})))"


def permission(doc, user=None, permission_type=None):
    """The document twin of `query`, so a chat row is never read outside the list's scope."""
    condition = query(user)
    if not condition:
        return True
    return bool(frappe.db.sql(f'SELECT 1 FROM `tabRelay Chat` WHERE name=%s AND {condition}', doc.name))


def rebuild():
    """Build every chat row from the stored messages; run again, it rewrites the same derived values.

    A chat's unread count is the sum of its threads' unread messages, by the one rule in unread_threads."""
    install_index()
    owners = unstamped_owners()
    latest = {}
    for message in latest_messages():
        key = key_of(message, owners)
        if key not in latest or message_order(message) > message_order(latest[key]):
            latest[key] = message
    unread = unread_counts(owners)
    existing = {(row.business_doctype, row.business_name): row.name
                for row in frappe.get_all(CHAT, fields=['name', 'business_doctype', 'business_name'], limit_page_length=0)}
    columns = ['last_message', 'last_message_at', 'last_contact', 'last_channel', 'last_message_preview', 'unread_count', 'is_unread']
    new = []
    for key, message in latest.items():
        values = latest_values(message, frappe.utils.get_datetime(message.sent_at or message.creation))
        values.update(unread_count=unread.get(key, 0), is_unread=int(unread.get(key, 0) > 0), title=title(key))
        if key in existing:
            frappe.db.set_value(CHAT, existing.pop(key), values, update_modified=False)
        else:
            new.append((*key, values.pop('title'), *(values[column] for column in columns)))
    if new:
        insert(new, columns)
    stale = [name for (doctype, _), name in existing.items() if doctype == CONTACT]
    if stale:
        frappe.db.delete(CHAT, {'name': ['in', stale]})
    return {'chats': len(latest), 'created': len(new), 'updated': len(latest) - len(new), 'removed': len(stale),
            'unread': sum(1 for total in unread.values() if total)}


def message_order(message):
    return frappe.utils.get_datetime(message.sent_at or message.creation), message.name


STAMPED = "COALESCE(business_doctype, '')<>'' AND COALESCE(business_name, '')<>''"
KEY_SQL = (f"CASE WHEN {STAMPED} THEN business_doctype ELSE '{CONTACT}' END, "
           f"CASE WHEN {STAMPED} THEN business_name ELSE relay_contact END")
LIVE = 'COALESCE(legacy_triage, 0)=0'
STAMPED_M = "COALESCE(m.business_doctype, '')<>'' AND COALESCE(m.business_name, '')<>''"
LIVE_M = 'COALESCE(m.legacy_triage, 0)=0'


def unstamped_owners():
    """The record that owns each contact's unstamped messages, as business_access.primary decides, or None."""
    from relay_core.business_access import primaries
    contacts = frappe.db.sql(f'SELECT DISTINCT relay_contact FROM `tabRelay Message` WHERE NOT ({STAMPED}) AND {LIVE}', pluck=True)
    return primaries(contacts)


def resolve(key, owners):
    return (owners.get(key[1]) or key) if key[0] == CONTACT else key


def latest_messages():
    """The newest message of each contact and record."""
    newest = frappe.db.sql(f"""SELECT name FROM (SELECT name, ROW_NUMBER() OVER (PARTITION BY {KEY_SQL}
        ORDER BY COALESCE(sent_at, creation) DESC, name DESC) position FROM `tabRelay Message` WHERE {LIVE}) ranked
        WHERE position=1""", pluck=True)
    return frappe.get_all('Relay Message', filters={'name': ['in', newest]}, fields=PREVIEW_FIELDS, limit_page_length=0) if newest else []


def unread_counts(owners):
    """The unread count of every chat, by the one rule in unread_threads."""
    counts = {}
    for doctype, name, *_, count, _, _ in unread_threads(LIVE_M, key=[
            f"CASE WHEN {STAMPED_M} THEN m.business_doctype ELSE '{CONTACT}' END",
            f"CASE WHEN {STAMPED_M} THEN m.business_name ELSE m.relay_contact END"]):
        key = resolve((doctype, name), owners)
        counts[key] = counts.get(key, 0) + count
    return counts
