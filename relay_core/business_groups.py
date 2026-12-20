"""Read-time business grouping. Relay type access applies before counts and pagination."""
import hashlib
import json
import re
import frappe
from frappe import _dict
from relay_core.business_inbox import check_type
from relay_core.permissions import require_access

PAGE = 30
BROWSE_CACHE_SECONDS = 15
GROUP_SCAN_LIMIT = 500


def configuration(doctype, config=None):
    """The single reader of configured levels, including the one-release scalar fallback.

    No permission checks here: permission predicates themselves use this configuration.
    Public callers check the business type before querying its records.
    """
    config = config if config is not None else frappe.get_cached_doc('Relay Contact Type', doctype)
    rows = config.get('grouping_fields') or []
    fields = [row.get('fieldname') for row in sorted(rows, key=lambda row: (int(row.get('priority') or 0), int(row.get('idx') or 0)))]
    if not fields and config.get('grouping_field'):
        fields = [config.get('grouping_field')]
    from relay_core.relay_core.doctype.relay_contact_type.relay_contact_type import _is_grouping_field
    meta = frappe.get_meta(doctype)
    if len(fields) > 6 or len(set(fields)) != len(fields) or any(not _is_grouping_field(meta.get_field(field)) for field in fields):
        frappe.throw('Business grouping configuration is invalid')
    return fields


def validate_text(value):
    if not isinstance(value, str) or len(value) > 140 or any(ord(c) < 32 for c in value):
        frappe.throw('Invalid group or search value')
    return value


def key(doctype, field, value):
    return hashlib.sha256(json.dumps([doctype, field, value]).encode()).hexdigest()


GROUP_INDEX_PREFIXES = ('relay_group_', 'relay_grp_pfx_')


def _desired_indexes(fields):
    """Minimal non-redundant InnoDB indexes for configured grouping fields.

    When 2+ fields are configured, a single composite index on `fields[:5]` (5 columns stays
    within InnoDB's 3072-byte utf8mb4 key limit) serves `fields[0]` and every progressive
    prefix `(f1, ..., fk)` via InnoDB's leftmost-prefix rule. Single-column indexes are kept
    on `fields[1:]` for standalone filters (campaign segments, ad-hoc `group_path`, and an
    optional 6th field); when 1 field is configured, its single-column index is created.
    """
    specs = []
    if len(fields) >= 2:
        prefix = list(fields[:5])
        composite = 'relay_grp_pfx_' + hashlib.sha256(','.join(prefix).encode()).hexdigest()[:12]
        specs.append((composite, prefix))
        single_fields = fields[1:]
    else:
        single_fields = fields
    for field in single_fields:
        index = 'relay_group_' + hashlib.sha256(field.encode()).hexdigest()[:12]
        specs.append((index, [field]))
    return specs


def _drop_stale_indexes(doctype, desired):
    """Drop stale `relay_group_*` / `relay_grp_pfx_*` indexes on `doctype`; never touch other indexes."""
    if getattr(getattr(frappe, 'conf', None), 'db_type', None) == 'postgres':
        return
    table = identifier('tab' + doctype)
    try:
        rows = frappe.db.sql(f'SHOW INDEX FROM {table}', as_dict=True) or []
    except Exception:
        frappe.logger('relay_core').warning(
            f'Could not inspect existing group indexes on {doctype}', exc_info=True)
        return
    if not isinstance(rows, (list, tuple)):
        return
    existing = list(dict.fromkeys(
        row.get('Key_name') for row in rows
        if isinstance(row, dict) and isinstance(row.get('Key_name'), str)
    ))
    for name in existing:
        if name.startswith(GROUP_INDEX_PREFIXES) and name not in desired:
            try:
                frappe.db.sql(f'ALTER TABLE {table} DROP INDEX {identifier(name)}')
            except Exception:
                frappe.logger('relay_core').warning(
                    f'Could not drop stale group index {name} on {doctype}', exc_info=True)


def install_indexes(doctype, config=None):
    fields = configuration(doctype, config=config)
    specs = _desired_indexes(fields)
    desired = {name for name, _ in specs}
    failed = False
    for index, columns in specs:
        try:
            frappe.db.add_index(doctype, columns, index)
        except Exception:
            failed = True
            frappe.logger('relay_core').warning(
                f'Could not add group index {index} on {doctype}({columns})', exc_info=True)
    if not failed:
        _drop_stale_indexes(doctype, desired)


def install_all_indexes():
    """Ensure grouping indexes exist on every configured Relay Contact Type (safe to call on after_migrate)."""
    if not frappe.db.exists('DocType', 'Relay Contact Type'):
        return
    for name in frappe.get_all('Relay Contact Type', pluck='name'):
        try:
            doc = frappe.get_doc('Relay Contact Type', name)
            install_indexes(doc.business_doctype, config=doc)
        except Exception:
            frappe.logger('relay_core').warning(f'Could not install grouping indexes for {name}', exc_info=True)


def tree_doctype(doctype, fieldname):
    """Return the linked DocType name when `fieldname` on `doctype` links to an `is_tree` DocType, else None."""
    if not fieldname:
        return None
    meta = frappe.get_meta(doctype)
    df = meta.get_field(fieldname) if meta else None
    if not df or getattr(df, 'fieldtype', None) != 'Link' or not getattr(df, 'options', None):
        return None
    try:
        target_meta = frappe.get_meta(df.options)
    except Exception:
        return None
    return df.options if getattr(target_meta, 'is_tree', 0) in (1, True) else None


def tree_bounds(link_doctype, value):
    """Return `(lft, rgt)` ints for a NestedSet node, or None if unavailable."""
    if not link_doctype or not value:
        return None
    row = frappe.db.get_value(link_doctype, value, ['lft', 'rgt'], as_dict=True)
    if not isinstance(row, dict):
        return None
    lft, rgt = row.get('lft'), row.get('rgt')
    if lft is None or rgt is None:
        return None
    return int(lft), int(rgt)


def tree_descendants(link_doctype, value):
    """Return all descendant names of `value` (including `value`) in a NestedSet DocType."""
    if not value:
        return []
    bounds = tree_bounds(link_doctype, value)
    if bounds is None:
        return [value]
    lft, rgt = bounds
    names = frappe.get_all(
        link_doctype,
        filters={'lft': ['>=', lft], 'rgt': ['<=', rgt]},
        pluck='name',
        limit_page_length=0,
    )
    return names or [value]


def group_filters(field, value, doctype=None):
    if value == '__all__':
        return []
    if not field:
        if value:
            frappe.throw('This business type has no grouping field')
        return []
    if not value:
        return [[field, 'is', 'not set']]
    if doctype:
        link_dt = tree_doctype(doctype, field)
        if link_dt:
            descendants = tree_descendants(link_dt, value)
            return [[field, 'in', descendants]] if len(descendants) > 1 else [[field, '=', descendants[0]]]
    return [[field, '=', value]]


def path_values(path, fields):
    path = frappe.parse_json(path) if isinstance(path, str) else ([] if path is None else path)
    if not isinstance(path, list) or len(path) > len(fields):
        frappe.throw('Invalid grouping path')
    for value in path:
        validate_text(value)
    return path


def parse_group_path(doctype, group=None, group_path=None):
    """Normalize legacy scalar `group` or multi-level `group_path` (`[{field, value}, ...]`) into validated
    `(fieldname, value)` pairs against `doctype`'s configured grouping fields."""
    if group is not None and group_path is not None:
        frappe.throw('Use either group or group_path, not both')
    fields = configuration(doctype)
    if group_path is not None:
        if isinstance(group_path, str):
            try:
                raw = frappe.parse_json(group_path)
            except (TypeError, ValueError):
                frappe.throw('Invalid grouping path')
        else:
            raw = group_path
        if not isinstance(raw, list) or len(raw) > len(fields):
            frappe.throw('Invalid grouping path')
        configured = set(fields)
        seen = set()
        pairs = []
        for entry in raw:
            if not isinstance(entry, dict) or set(entry) != {'field', 'value'}:
                frappe.throw('Invalid grouping path')
            field, value = entry['field'], entry['value']
            if not isinstance(field, str) or field not in configured or field in seen:
                frappe.throw('Invalid grouping path')
            validate_text(value)
            seen.add(field)
            pairs.append((field, value))
        return pairs
    if group is not None:
        validate_text(group)
        field = next(iter(fields), '')
        if not field:
            frappe.throw('This business type has no grouping field')
        return [(field, group)]
    return []


def field_condition(doctype, record, field, value):
    """PyPika criterion matching `record[field]` to `value` ('' is not set), expanding NestedSet trees."""
    if not value:
        return record[field].isnull() | (record[field] == '')
    link_dt = tree_doctype(doctype, field)
    bounds = tree_bounds(link_dt, value) if link_dt else None
    if bounds is not None:
        lft, rgt = bounds
        if rgt <= lft + 1:
            return record[field] == value
        tree = frappe.qb.DocType(link_dt)
        return record[field].isin(
            frappe.qb.from_(tree).select(tree.name).where((tree.lft >= lft) & (tree.rgt <= rgt))
        )
    return record[field] == value


def group_records(doctype, value=None, group_path=None):
    """A query for the `doctype` records matching scalar `value` (first grouping field) or multi-level `group_path`
    (`[{field, value}, ...]`, where '' is not set and NestedSet Link fields expand to descendants).
    The caller checks the type."""
    pairs = parse_group_path(doctype, group=value, group_path=group_path)
    if not pairs:
        frappe.throw('Choose a group value or grouping path')
    record = frappe.qb.DocType(doctype)
    query = frappe.qb.from_(record).select(record.name)
    for field, val in pairs:
        query = query.where(field_condition(doctype, record, field, val))
    return query


def page_start(start):
    if isinstance(start, bool) or not str(start).isdigit() or not 0 <= int(start) <= 100000:
        frappe.throw('Invalid page')
    return int(start)


def identifier(value):
    # Identifiers come only from configured DocTypes and validated metadata.
    return '`' + value.replace('`', '``') + '`'


def title_field(doctype):
    meta = frappe.get_meta(doctype)
    field = meta.get_field(meta.title_field) if meta.title_field else None
    return meta.title_field if field and not field.hidden and not field.permlevel else 'name'


def bound_query(query, values, prefix):
    """Keep QB parameters separate and escape percent literals in raw permission hooks."""
    sql, parameters = query.walk()
    values.update({prefix + name: value for name, value in parameters.items()})
    return re.sub(r'%\(([^)]+)\)s|%',
                  lambda match: '%(' + prefix + match[1] + ')s' if match[1] in parameters else match[0].replace('%', '%%'), sql)


def record_scope(doctype, values, prefix='record_'):
    """Relay business scope, or the existing Relay document/channel query hooks."""
    from relay_core.business_access import require_type, people_query
    from relay_core.team_access import covered_query
    if doctype == 'Contact':
        query = people_query(fields=['name'], order_by='')
    elif doctype in ('Relay Message', 'Relay Contact', 'Relay Channel'):
        query = frappe.qb.get_query(doctype, fields=['name'], ignore_permissions=False, order_by='')
    else:
        require_type(doctype)
        covered = covered_query(doctype, frappe.session.user)
        if covered is not None:
            # Raw SQL runs with named values, so its percent signs are doubled.
            return covered.replace('%', '%%')
        query = frappe.qb.get_query(doctype, fields=['name'], ignore_permissions=True, order_by='')
    return bound_query(query, values, prefix)


def message_scope(values, prefix='message_'):
    # Check the contact and channel too, as the business thread does before displaying a message.
    messages = record_scope('Relay Message', values, prefix)
    contacts = record_scope('Relay Contact', values, prefix + 'contact_')
    channels = record_scope('Relay Channel', values, prefix + 'channel_')
    return f"m.name IN ({messages}) AND m.relay_contact IN ({contacts}) AND m.channel IN ({channels})"


def _unrestricted_scope_sql(doctype, sql):
    """True when `record_scope()` returned an unconditional `SELECT name FROM tab<doctype>` with no filter."""
    table = identifier('tab' + doctype)
    normalized = ' '.join(sql.split())
    return normalized in (
        f'SELECT `name` FROM {table}',
        f'SELECT name FROM {table}',
        f'SELECT {table}.`name` FROM {table}',
        f'SELECT {table}.name FROM {table}',
    )


def _where_sql(conditions):
    return (' WHERE ' + ' AND '.join(conditions)) if conditions else ''


def _and_sql(conditions):
    return (' AND ' + ' AND '.join(conditions)) if conditions else ''


def _bucket_in_sql(col, vals, values, param):
    """Sargable SQL predicate matching `col` against normalized bucket values ('' matches NULL or '')."""
    non_empty = tuple(v for v in vals if v)
    has_empty = '' in vals
    parts = []
    if non_empty:
        values[param] = non_empty
        parts.append(f'{col} IN %({param})s')
    if has_empty:
        parts.append(f"({col} IS NULL OR {col}='')")
    return '(' + ' OR '.join(parts) + ')' if parts else '1=0'


def _bucket_not_in_sql(col, vals, values, param):
    """Sargable SQL predicate excluding normalized bucket values ('' excludes NULL and '')."""
    non_empty = tuple(v for v in vals if v)
    has_empty = '' in vals
    if has_empty and non_empty:
        values[param] = non_empty
        return f"({col} IS NOT NULL AND {col}<>'' AND {col} NOT IN %({param})s)"
    if has_empty:
        return f"({col} IS NOT NULL AND {col}<>'')"
    if non_empty:
        values[param] = non_empty
        return f"({col} IS NULL OR {col} NOT IN %({param})s)"
    return ''


def _max_activity(first, second):
    if first is None:
        return second
    if second is None:
        return first
    return first if first >= second else second


def _merge_group_rows(rows):
    """Collapse NULL and '' raw group values into the single '' ('Not set') bucket."""
    merged = {}
    for row in rows:
        value = row.get('raw_value') or ''
        entry = merged.get(value)
        if entry is None:
            merged[value] = _dict(
                value=value,
                record_count=int(row.get('record_count') or 0),
                unread=int(row.get('unread') or 0),
                unread_records=int(row.get('unread_records') or 0),
                last_activity=row.get('last_activity'),
            )
        else:
            entry['record_count'] += int(row.get('record_count') or 0)
            entry['unread'] += int(row.get('unread') or 0)
            entry['unread_records'] += int(row.get('unread_records') or 0)
            entry['last_activity'] = _max_activity(entry['last_activity'], row.get('last_activity'))
    return merged


def _format_rows(rows, field=''):
    for row in rows:
        for metric in ('unread', 'unread_records', 'record_count', 'contact_count'):
            if metric in row:
                row[metric] = int(row.get(metric) or 0)
        if field:
            row['label'] = row['value'] or 'Not set'
    return rows


def aggregate(doctype, fields, path, query='', start=0, *, records=False, totals=False, after=None,
              group_search=False, contact_search=False, channels=None, business_name=None, contacts=False, newest_first=False):
    """Group or record tiles with counts. `newest_first` orders tiles by newest readable activity, then by label."""
    validate_text(query)
    offset = page_start(start)
    tf = title_field(doctype)
    title = 'b.' + identifier(tf)
    values = {'doctype': doctype, 'query': '%' + query.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_') + '%', 'start': offset}
    scope_sql = record_scope(doctype, values)
    conditions = [] if _unrestricted_scope_sql(doctype, scope_sql) else [f'b.name IN ({scope_sql})']
    for index, value in enumerate(path):
        column = 'b.' + identifier(fields[index])
        if value:
            link_dt = tree_doctype(doctype, fields[index])
            bounds = tree_bounds(link_dt, value) if link_dt else None
            if bounds is not None:
                lft, rgt = bounds
                if rgt <= lft + 1:
                    conditions.append(f'{column}=%(level{index})s')
                    values[f'level{index}'] = value
                else:
                    conditions.append(
                        f"{column} IN (SELECT name FROM {identifier('tab' + link_dt)} "
                        f"WHERE lft>=%(level{index}_lft)s AND rgt<=%(level{index}_rgt)s)"
                    )
                    values[f'level{index}_lft'] = lft
                    values[f'level{index}_rgt'] = rgt
            else:
                conditions.append(f'{column}=%(level{index})s')
                values[f'level{index}'] = value
        else:
            conditions.append(f"({column} IS NULL OR {column}='')")
    field = fields[len(path)] if not records and not totals and len(path) < len(fields) else ''
    col = f'b.{identifier(field)}' if field else 'b.name'
    bucket = f"COALESCE({col}, '')" if field else 'b.name'
    if query:
        search = f'b.name LIKE %(query)s OR {title} LIKE %(query)s'
        if group_search:
            # Non-empty `query` never matches '', so raw `col` is equivalent to COALESCE(col, '') and avoids wrapping the column.
            search = f'{col} LIKE %(query)s'
        elif contact_search:
            people = record_scope('Contact', values, 'search_contact_')
            search += f""" OR EXISTS (SELECT 1 FROM `tabDynamic Link` l JOIN `tabContact` p ON p.name=l.parent
                WHERE l.parenttype='Contact' AND l.parentfield='links' AND l.link_doctype=%(doctype)s
                  AND l.link_name=b.name AND p.name IN ({people})
                  AND (p.name LIKE %(query)s OR p.full_name LIKE %(query)s OR p.mobile_no LIKE %(query)s
                       OR p.phone LIKE %(query)s OR p.email_id LIKE %(query)s))"""
        conditions.append('(' + search + ')')
    if business_name:
        validate_text(business_name)
        conditions.append('b.name=%(business_name)s')
        values['business_name'] = business_name
    if after is not None:
        validate_text(after)
        # Since `after >= ''` and NULL > str is UNKNOWN, `col > %(after)s` is identical to `COALESCE(col, '') > %(after)s` and sargable.
        conditions.append(f'{col}>%(after)s')
        values['after'] = after
    table = identifier('tab' + doctype)
    newest_first = newest_first and not contacts and not totals
    label = 'b.name' if tf == 'name' else f"COALESCE(NULLIF({title}, ''), b.name)"
    label_order = 'b.name ASC' if tf == 'name' else f'{label} ASC, b.name ASC'

    if not contacts:
        cscope = chat_scope(values, 'activity_')
        if totals:
            return _aggregate_totals(table, conditions, values, cscope, channels)
        if field:
            return _aggregate_groups(table, col, field, conditions, values, cscope, channels, offset, after, newest_first)
        return _aggregate_records(table, label, label_order, conditions, values, cscope, channels, offset, newest_first)

    # Contacts mode (`contacts=True`): count unique readable Frappe Contacts linked to matching business records.
    limit = '' if totals else ' LIMIT 31 OFFSET %(start)s'
    if not field and not totals:
        page = frappe.db.sql(f'SELECT b.name FROM {table} b{_where_sql(conditions)} ORDER BY b.name ASC{limit}', values, as_dict=True)
        if not page:
            return []
        values['page'] = tuple(row['name'] for row in page)
        conditions = ['b.name IN %(page)s']
        limit = ''
    selection = '' if totals else (f'{bucket} AS value, ' if field else f'b.name, {label} AS label, ')
    grouping = '' if totals else (' GROUP BY ' + bucket + (', ' + title if not field and tf != 'name' else ''))
    order = '' if totals else (' ORDER BY value ASC' if field else ' ORDER BY b.name ASC')
    people = record_scope('Contact', values, 'count_contact_')
    joins = f"""LEFT JOIN `tabDynamic Link` l ON l.link_doctype=%(doctype)s AND l.link_name=b.name
        AND l.parenttype='Contact' AND l.parentfield='links'
        LEFT JOIN `tabContact` p ON p.name=l.parent AND p.name IN ({people})"""
    metrics = 'COUNT(DISTINCT p.name) AS contact_count, 0 AS unread, 0 AS unread_records, NULL AS last_activity'
    rows = frappe.db.sql(f"""SELECT {selection}COUNT(DISTINCT b.name) AS record_count, {metrics}
        FROM {table} b {joins}{_where_sql(conditions)}{grouping}{order}{limit}""", values, as_dict=True)
    return _format_rows(rows, field)


def _aggregate_totals(table, conditions, values, cscope, channels):
    """Totals for one business type: separate index-only count from Relay Chat activity scan."""
    if channels is not None:
        if cscope == '1=0' or not channels:
            return [_dict(record_count=0, unread=0, unread_records=0, last_activity=None)]
        values['channels'] = tuple(channels)
        rows = frappe.db.sql(f"""SELECT COUNT(*) AS record_count,
                COALESCE(SUM(activity.unread_count), 0) AS unread,
                COALESCE(SUM(CASE WHEN activity.unread_count>0 THEN 1 ELSE 0 END), 0) AS unread_records,
                MAX(activity.last_message_at) AS last_activity
            FROM `tabRelay Chat` activity
            INNER JOIN {table} b ON b.name=activity.business_name
            WHERE activity.business_doctype=%(doctype)s AND activity.last_channel IN %(channels)s
              AND {cscope}{_and_sql(conditions)}""", values, as_dict=True)
        return _format_rows(rows)

    count_rows = frappe.db.sql(f'SELECT COUNT(*) AS record_count FROM {table} b{_where_sql(conditions)}', values, as_dict=True)
    record_count = int((count_rows[0]['record_count'] if count_rows else 0) or 0)
    if not record_count or cscope == '1=0':
        return [_dict(record_count=record_count, unread=0, unread_records=0, last_activity=None)]
    act = frappe.db.sql(f"""SELECT COALESCE(SUM(activity.unread_count), 0) AS unread,
            COALESCE(SUM(CASE WHEN activity.unread_count>0 THEN 1 ELSE 0 END), 0) AS unread_records,
            MAX(activity.last_message_at) AS last_activity
        FROM `tabRelay Chat` activity
        INNER JOIN {table} b ON b.name=activity.business_name
        WHERE activity.business_doctype=%(doctype)s AND {cscope}{_and_sql(conditions)}""", values, as_dict=True)[0]
    return [_dict(
        record_count=record_count,
        unread=int(act.get('unread') or 0),
        unread_records=int(act.get('unread_records') or 0),
        last_activity=act.get('last_activity'),
    )]


def _aggregate_groups(table, col, field, conditions, values, cscope, channels, offset, after, newest_first):
    """Group tiles: avoid 100k-row LEFT JOIN by combining a covering index GROUP BY with a Relay Chat-driven scan."""
    if channels is not None:
        if cscope == '1=0' or not channels:
            return []
        values['channels'] = tuple(channels)
        raw = frappe.db.sql(f"""SELECT {col} AS raw_value, COUNT(*) AS record_count,
                COALESCE(SUM(activity.unread_count), 0) AS unread,
                COALESCE(SUM(CASE WHEN activity.unread_count>0 THEN 1 ELSE 0 END), 0) AS unread_records,
                MAX(activity.last_message_at) AS last_activity
            FROM `tabRelay Chat` activity
            INNER JOIN {table} b ON b.name=activity.business_name
            WHERE activity.business_doctype=%(doctype)s AND activity.last_channel IN %(channels)s
              AND {cscope}{_and_sql(conditions)}
            GROUP BY {col}""", values, as_dict=True)
        merged = list(_merge_group_rows(raw).values())
        return _format_rows(_sort_and_slice_groups(merged, offset, newest_first), field)

    if not newest_first:
        # Alphabetical / keyset directory order: index-order GROUP BY with LIMIT, then activity for <= 31 buckets only.
        values['group_limit'] = PAGE + (2 if after is None else 1)
        raw_counts = frappe.db.sql(f"""SELECT {col} AS raw_value, COUNT(*) AS record_count
            FROM {table} b{_where_sql(conditions)}
            GROUP BY {col} ORDER BY {col} ASC LIMIT %(group_limit)s OFFSET %(start)s""", values, as_dict=True)
        if not raw_counts:
            return []
        merged = _merge_group_rows(raw_counts)
        ordered = sorted(merged.values(), key=lambda r: (r['value'].lower(), r['value']))[:PAGE + 1]
        if cscope != '1=0':
            _attach_group_activity(table, col, conditions, values, cscope, ordered)
        return _format_rows(ordered, field)

    # Activity-first (`newest_first=True`, main `browse()` tiles):
    # Step 1: Aggregate active chats driven by `tabRelay Chat` (touches only active chats, not 100k+ inactive records).
    active = {}
    if cscope != '1=0':
        raw_act = frappe.db.sql(f"""SELECT {col} AS raw_value,
                COALESCE(SUM(activity.unread_count), 0) AS unread,
                COALESCE(SUM(CASE WHEN activity.unread_count>0 THEN 1 ELSE 0 END), 0) AS unread_records,
                MAX(activity.last_message_at) AS last_activity
            FROM `tabRelay Chat` activity
            INNER JOIN {table} b ON b.name=activity.business_name
            WHERE activity.business_doctype=%(doctype)s AND {cscope}{_and_sql(conditions)}
            GROUP BY {col}""", values, as_dict=True)
        active = _merge_group_rows(raw_act)

    dated_keys = [k for k, v in active.items() if v['last_activity'] is not None]
    dated_keys.sort(key=lambda k: (k.lower(), k))
    dated_keys.sort(key=lambda k: active[k]['last_activity'], reverse=True)

    # Fast path for high-cardinality fields when active groups already fill the requested page.
    if len(dated_keys) >= offset + PAGE + 1:
        page_keys = dated_keys[offset:offset + PAGE + 1]
        page_rows = [active[k] for k in page_keys]
        _attach_group_counts(table, col, conditions, values, page_rows)
        return _format_rows(page_rows, field)

    # Standard path: covering index GROUP BY on `tab<DocType>` (zero join, zero temp table).
    values['group_scan_limit'] = GROUP_SCAN_LIMIT
    raw_counts = frappe.db.sql(f"""SELECT {col} AS raw_value, COUNT(*) AS record_count
        FROM {table} b{_where_sql(conditions)}
        GROUP BY {col} ORDER BY {col} ASC LIMIT %(group_scan_limit)s""", values, as_dict=True)

    if len(raw_counts) < GROUP_SCAN_LIMIT:
        # Complete group set retrieved in a single covering index scan.
        merged = _merge_group_rows(raw_counts)
        for k, act_row in active.items():
            if k in merged:
                merged[k]['unread'] = act_row['unread']
                merged[k]['unread_records'] = act_row['unread_records']
                merged[k]['last_activity'] = act_row['last_activity']
        return _format_rows(_sort_and_slice_groups(list(merged.values()), offset, True), field)

    # Ultra-high-cardinality fallback (>= 500 distinct values and page extends past dated active groups):
    # Take the dated active slice (if any) and fill the remainder from an indexed NOT IN scan.
    page_rows = [active[k] for k in dated_keys[offset:offset + PAGE + 1]]
    if page_rows:
        _attach_group_counts(table, col, conditions, values, page_rows)
    need = (PAGE + 1) - len(page_rows)
    if need > 0:
        inactive_offset = max(0, offset - len(dated_keys))
        excl = _bucket_not_in_sql(col, dated_keys, values, 'excl_groups')
        inactive_conds = [*conditions, excl] if excl else list(conditions)
        values['need_groups'] = need + 1
        values['inactive_group_offset'] = inactive_offset
        raw_inactive = frappe.db.sql(f"""SELECT {col} AS raw_value, COUNT(*) AS record_count
            FROM {table} b{_where_sql(inactive_conds)}
            GROUP BY {col} ORDER BY {col} ASC LIMIT %(need_groups)s OFFSET %(inactive_group_offset)s""", values, as_dict=True)
        merged_inactive = _merge_group_rows(raw_inactive)
        for k, row in merged_inactive.items():
            if k in active:
                row['unread'] = active[k]['unread']
                row['unread_records'] = active[k]['unread_records']
                row['last_activity'] = active[k]['last_activity']
        ordered_inactive = sorted(merged_inactive.values(), key=lambda r: (r['value'].lower(), r['value']))[:need]
        page_rows.extend(ordered_inactive)
    return _format_rows(page_rows, field)


def _sort_and_slice_groups(rows, offset, newest_first):
    if not newest_first:
        rows.sort(key=lambda r: (r['value'].lower(), r['value']))
        return rows[offset:offset + PAGE + 1]
    dated = [r for r in rows if r['last_activity'] is not None]
    undated = [r for r in rows if r['last_activity'] is None]
    dated.sort(key=lambda r: (r['value'].lower(), r['value']))
    dated.sort(key=lambda r: r['last_activity'], reverse=True)
    undated.sort(key=lambda r: (r['value'].lower(), r['value']))
    return (dated + undated)[offset:offset + PAGE + 1]


def _attach_group_counts(table, col, conditions, values, rows):
    keys = [r['value'] for r in rows]
    pred = _bucket_in_sql(col, keys, values, 'page_groups')
    raw = frappe.db.sql(f"""SELECT {col} AS raw_value, COUNT(*) AS record_count
        FROM {table} b{_where_sql([*conditions, pred])}
        GROUP BY {col}""", values, as_dict=True)
    counts = _merge_group_rows(raw)
    for row in rows:
        row['record_count'] = counts.get(row['value'], {}).get('record_count', 0)


def _attach_group_activity(table, col, conditions, values, cscope, rows):
    keys = [r['value'] for r in rows]
    pred = _bucket_in_sql(col, keys, values, 'page_groups')
    raw = frappe.db.sql(f"""SELECT {col} AS raw_value,
            COALESCE(SUM(activity.unread_count), 0) AS unread,
            COALESCE(SUM(CASE WHEN activity.unread_count>0 THEN 1 ELSE 0 END), 0) AS unread_records,
            MAX(activity.last_message_at) AS last_activity
        FROM `tabRelay Chat` activity
        INNER JOIN {table} b ON b.name=activity.business_name
        WHERE activity.business_doctype=%(doctype)s AND {cscope}{_and_sql([*conditions, pred])}
        GROUP BY {col}""", values, as_dict=True)
    act = _merge_group_rows(raw)
    for row in rows:
        found = act.get(row['value'])
        if found:
            row['unread'] = found['unread']
            row['unread_records'] = found['unread_records']
            row['last_activity'] = found['last_activity']


def _aggregate_records(table, label, label_order, conditions, values, cscope, channels, offset, newest_first):
    """Leaf record tiles: drive from `tabRelay Chat` first when activity-sorted to avoid 100k-row LEFT JOIN filesorts."""
    if channels is not None:
        if cscope == '1=0' or not channels:
            return []
        values['channels'] = tuple(channels)
        order = f'activity.last_message_at IS NULL, activity.last_message_at DESC, {label_order}' if newest_first else 'b.name ASC'
        rows = frappe.db.sql(f"""SELECT b.name, {label} AS label, 1 AS record_count,
                COALESCE(activity.unread_count, 0) AS unread,
                CASE WHEN activity.unread_count>0 THEN 1 ELSE 0 END AS unread_records,
                activity.last_message_at AS last_activity
            FROM `tabRelay Chat` activity
            INNER JOIN {table} b ON b.name=activity.business_name
            WHERE activity.business_doctype=%(doctype)s AND activity.last_channel IN %(channels)s
              AND {cscope}{_and_sql(conditions)}
            ORDER BY {order} LIMIT {PAGE + 1} OFFSET %(start)s""", values, as_dict=True)
        return _format_rows(rows)

    if newest_first:
        # Phase 1: Records with readable chat activity (ordered newest-first via `relay_chat_type_time`).
        active_rows = []
        if cscope != '1=0':
            # When unrestricted on `b`, probe the (offset + PAGE)-th chat timestamp from `relay_chat_type_time`
            # so MariaDB only joins and sorts the tiny slice `>= cutoff_at` instead of every active chat in the DB.
            cutoff_cond = ''
            if not conditions:
                values['cutoff_offset'] = offset + PAGE
                probe = frappe.db.sql(f"""SELECT activity.last_message_at FROM `tabRelay Chat` activity
                    WHERE activity.business_doctype=%(doctype)s AND activity.last_message_at IS NOT NULL
                      AND {cscope}
                    ORDER BY activity.last_message_at DESC LIMIT 1 OFFSET %(cutoff_offset)s""", values, as_dict=True)
                if probe and probe[0].get('last_message_at') is not None:
                    values['cutoff_at'] = probe[0]['last_message_at']
                    cutoff_cond = ' AND activity.last_message_at>=%(cutoff_at)s'
            active_rows = frappe.db.sql(f"""SELECT b.name, {label} AS label, 1 AS record_count,
                    COALESCE(activity.unread_count, 0) AS unread,
                    CASE WHEN activity.unread_count>0 THEN 1 ELSE 0 END AS unread_records,
                    activity.last_message_at AS last_activity
                FROM `tabRelay Chat` activity
                INNER JOIN {table} b ON b.name=activity.business_name
                WHERE activity.business_doctype=%(doctype)s AND activity.last_message_at IS NOT NULL
                  AND {cscope}{cutoff_cond}{_and_sql(conditions)}
                ORDER BY activity.last_message_at DESC, {label_order}
                LIMIT {PAGE + 1} OFFSET %(start)s""", values, as_dict=True)
            if cutoff_cond and len(active_rows) <= PAGE:
                # Rare orphaned chat row fell out of the INNER JOIN; re-run without cutoff for exact pagination.
                active_rows = frappe.db.sql(f"""SELECT b.name, {label} AS label, 1 AS record_count,
                        COALESCE(activity.unread_count, 0) AS unread,
                        CASE WHEN activity.unread_count>0 THEN 1 ELSE 0 END AS unread_records,
                        activity.last_message_at AS last_activity
                    FROM `tabRelay Chat` activity
                    INNER JOIN {table} b ON b.name=activity.business_name
                    WHERE activity.business_doctype=%(doctype)s AND activity.last_message_at IS NOT NULL
                      AND {cscope}{_and_sql(conditions)}
                    ORDER BY activity.last_message_at DESC, {label_order}
                    LIMIT {PAGE + 1} OFFSET %(start)s""", values, as_dict=True)
            if len(active_rows) > PAGE:
                return _format_rows(active_rows)

        # Phase 2: Fill remaining page slots from records without readable chat activity.
        if cscope == '1=0':
            active_total = 0
        elif offset == 0 or active_rows:
            active_total = offset + len(active_rows)
        else:
            cnt = frappe.db.sql(f"""SELECT COUNT(*) AS total
                FROM `tabRelay Chat` activity
                INNER JOIN {table} b ON b.name=activity.business_name
                WHERE activity.business_doctype=%(doctype)s AND activity.last_message_at IS NOT NULL
                  AND {cscope}{_and_sql(conditions)}""", values, as_dict=True)
            active_total = int((cnt[0]['total'] if cnt else 0) or 0)

        need = (PAGE + 1) - len(active_rows)
        inactive_offset = max(0, offset - active_total)
        values['need_records'] = need
        values['inactive_record_offset'] = inactive_offset
        inactive_conds = list(conditions)
        if cscope != '1=0':
            inactive_conds.append(
                f"NOT EXISTS (SELECT 1 FROM `tabRelay Chat` activity WHERE activity.business_doctype=%(doctype)s "
                f"AND activity.business_name=b.name AND activity.last_message_at IS NOT NULL AND {cscope})"
            )
        inactive_rows = frappe.db.sql(f"""SELECT b.name, {label} AS label, 1 AS record_count,
                0 AS unread, 0 AS unread_records, NULL AS last_activity
            FROM {table} b{_where_sql(inactive_conds)}
            ORDER BY {label_order} LIMIT %(need_records)s OFFSET %(inactive_record_offset)s""", values, as_dict=True)
        return _format_rows(active_rows + inactive_rows)

    # Name-ordered leaf pagination (legacy `records()` picker): find the 31 PKs first, then fetch metrics by PK only.
    page = frappe.db.sql(f'SELECT b.name FROM {table} b{_where_sql(conditions)} ORDER BY b.name ASC LIMIT {PAGE + 1} OFFSET %(start)s', values, as_dict=True)
    if not page:
        return []
    values['page'] = tuple(row['name'] for row in page)
    rows = frappe.db.sql(f"""SELECT b.name, {label} AS label, 1 AS record_count,
            COALESCE(activity.unread_count, 0) AS unread,
            CASE WHEN activity.unread_count>0 THEN 1 ELSE 0 END AS unread_records,
            activity.last_message_at AS last_activity
        FROM {table} b
        LEFT JOIN `tabRelay Chat` activity ON activity.business_doctype=%(doctype)s
          AND activity.business_name=b.name AND {cscope}
        WHERE b.name IN %(page)s
        ORDER BY b.name ASC""", values, as_dict=True)
    return _format_rows(rows)


def chat_scope(values, prefix='chat_'):
    """Permission scope for `tabRelay Chat` rows joined to already-scoped business records.

    `aggregate()` already enforces business-type and team record coverage on `b.name` via `record_scope(doctype)`.
    Here we additionally enforce Relay Chat access (`relay_chats.query()` != '1=0') and Relay Channel permissions,
    avoiding the old `if not chat_query():` bug that bypassed `tabRelay Chat` and full-scanned `tabRelay Message`."""
    from relay_core.relay_chats import query as chat_query
    if (chat_query() or '').strip() == '1=0':
        return '1=0'
    channels = record_scope('Relay Channel', values, prefix + 'channel_')
    if _unrestricted_scope_sql('Relay Channel', channels):
        return '1=1'
    return f"((activity.last_channel IS NULL OR activity.last_channel='') OR activity.last_channel IN ({channels}))"


def activity(values):
    """Join and newest-time expression for per-record unread counts and newest readable activity and its channel."""
    scope = chat_scope(values, 'activity_')
    return (f'LEFT JOIN `tabRelay Chat` activity ON activity.business_doctype=%(doctype)s '
            f'AND activity.business_name=b.name AND {scope}',
            'MAX(activity.last_message_at)')


def readable_condition(values):
    return f"COALESCE(m.legacy_triage, 0)=0 AND {message_scope(values)}"


def newest_activity(values, records=None, readable=None):
    """(business_name, last_message_at, last_channel) of each %(doctype)s record's newest readable chat."""
    scope = chat_scope(values, 'newest_')
    return (f'SELECT activity.business_name, activity.last_message_at, activity.last_channel '
            f'FROM `tabRelay Chat` activity WHERE activity.business_doctype=%(doctype)s AND {scope}')


def owned_messages(condition, records=None):
    """Messages of %(doctype)s records that match `condition`, with their record: the named one, else the record that
    owns the contact's messages without one, as in the record's thread and Relay Chat. `records` (SQL) limits the records;
    each half applies it to its own column, as a filter over the union is not pushed down."""
    from relay_core.timeline import timeline_sql
    only = f' AND m.business_name IN {records}' if records else ''
    return f"""SELECT m.business_name, {timeline_sql('m')} AS message_at, m.channel, m.name FROM `tabRelay Message` m
            WHERE m.business_doctype=%(doctype)s AND COALESCE(m.business_name, '')<>'' AND {condition}{only}
        UNION ALL {contact_messages(condition, records)}"""


def contact_messages(condition, records=None):
    """The messages without a record that `owned_messages` gives to the record that owns their contact."""
    from relay_core.business_access import primary_sql
    from relay_core.timeline import timeline_sql
    only = f' AND linked.business_name IN {records}' if records else ''
    return f"""SELECT linked.business_name, {timeline_sql('m')} AS message_at, m.channel, m.name FROM `tabRelay Message` m
            JOIN ({primary_sql('%(doctype)s')}) linked ON linked.relay_contact=m.relay_contact
            WHERE (COALESCE(m.business_doctype, '')='' OR COALESCE(m.business_name, '')='') AND {condition}{only}"""


def _browse_cache_key(doctype, path, path_fields, query, offset, channels, business_type, business_name, contacts):
    """Per-user generation-keyed Redis cache key for browse() tiles, or None when cache is mocked/unavailable."""
    from relay_core.queue_counts import GENERATION_KEY
    cache = getattr(frappe, 'cache', None)
    if cache is None:
        return None
    generation = cache.get_value(GENERATION_KEY)
    if not isinstance(generation, (str, type(None))):
        return None
    scope = json.dumps([
        doctype or '', path, path_fields, query, offset,
        channels, business_type or '', business_name or '', int(bool(contacts)),
    ])
    digest = hashlib.sha256(scope.encode()).hexdigest()
    return f'relay-group-browse:{generation or ""}:{frappe.session.user}:{digest}'


@frappe.whitelist(methods=['GET'])
def browse(doctype=None, path=None, query='', start=0, medium=None, channel=None, channels=None,
           business_type=None, business_name=None, contacts=0, path_fields=None):
    """Type tiles, then one configured level at a time, then paginated record tiles.

    The query searches the shown level: type labels, group values or record titles.
    """
    require_access()
    validate_text(query)
    offset = page_start(start)
    from relay_core.inbox_filters import channel_names, business_filter
    business_filter(business_type, business_name)  # Validate the same filters as Inbox counts.
    channels = channel_names(medium, channel, channels)
    if str(contacts) not in ('0', '1'):
        frappe.throw('Invalid contacts option')
    options = dict(channels=channels, business_name=business_name, contacts=str(contacts) == '1')
    if business_type == 'none' or (doctype and business_type and doctype != business_type):
        return {'items': [], 'next': None, 'kind': 'type', 'fields': []}
    if doctype:
        check_type(doctype)
        fields = configuration(doctype)
        resolved_path = current_path(path, path_fields, fields)
    else:
        fields = []
        resolved_path = None
    cache_key = _browse_cache_key(
        doctype, resolved_path, fields[:len(resolved_path)] if resolved_path is not None else None,
        query, offset, channels, business_type, business_name, options['contacts'],
    )
    if cache_key:
        cached = frappe.cache.get_value(cache_key)
        if isinstance(cached, dict):
            return cached
    if not doctype:
        from relay_core.business_types import list_types
        items = []
        for config in list_types():
            if not config.enabled:
                continue
            dt, label = config.business_doctype, config.label or config.business_doctype
            if (business_type and dt != business_type) or not matches(query, label, dt):
                continue
            counts = aggregate(dt, configuration(dt), [], totals=True, **options)[0]
            if (business_name or channels is not None) and not counts['record_count']:
                continue
            items.append(dict(counts, kind='type', doctype=dt, label=label))
        if options['contacts'] and matches(query, 'Not linked'):
            from relay_core.contacts import unlinked_people
            from relay_core.business_access import people_query
            count = people_query(fields=[{'COUNT': 'name', 'as': 'total'}], filters=[unlinked_people()]).run(as_dict=True)[0]['total']
            items.append({'kind': 'unlinked', 'label': 'Not linked', 'contact_count': int(count)})
        result = {'items': items, 'next': None, 'kind': 'type', 'fields': []}
    else:
        level = fields[len(resolved_path)] if len(resolved_path) < len(fields) else None
        kind = 'group' if level else 'record'
        rows = aggregate(doctype, fields, resolved_path, query, offset, group_search=bool(level), newest_first=True, **options)
        result = {'items': [dict(row, kind=kind, doctype=doctype, field=level) for row in rows[:PAGE]],
                  'next': offset + PAGE if len(rows) > PAGE else None, 'kind': kind,
                  'path': resolved_path, 'path_fields': fields[:len(resolved_path)],
                  'fields': [{'fieldname': field, 'label': frappe.get_meta(doctype).get_field(field).label or field,
                              'is_tree': bool(tree_doctype(doctype, field))} for field in fields]}
    if cache_key:
        frappe.cache.set_value(cache_key, result, expires_in_sec=BROWSE_CACHE_SECONDS)
    return result


def matches(query, *labels):
    return any(query.strip().lower() in label.lower() for label in labels)


def current_path(path, path_fields, fields):
    """A path saved under other grouping fields restarts at the type level instead of filtering the wrong field."""
    if path_fields is None:
        return path_values(path, fields)
    path_fields = frappe.parse_json(path_fields) if isinstance(path_fields, str) else path_fields
    if not isinstance(path_fields, list) or not all(isinstance(field, str) for field in path_fields):
        frappe.throw('Invalid grouping path')
    path = frappe.parse_json(path) if isinstance(path, str) else (path or [])
    if not isinstance(path, list) or len(path) != len(path_fields) or path_fields != fields[:len(path)]:
        return []
    return path_values(path, fields)


@frappe.whitelist(methods=['GET'])
def directory(doctype, query='', after=None, include_all=0, path=None, start=0):
    """Compatibility adapter for team pickers; counts use the same aggregation as tiles."""
    check_type(doctype)
    fields = configuration(doctype)
    selected = path_values(path, fields)
    validate_text(query)
    if str(include_all) not in ('0', '1'):
        frappe.throw('Invalid directory option')
    if len(selected) == len(fields):
        return {'field': '', 'items': [{'value': '', 'label': 'All records'}], 'next': None}
    rows = aggregate(doctype, fields, selected, query, start, after=after, group_search=True)
    page = rows[:PAGE]
    next_value = page[-1]['value'] if len(rows) > PAGE else None
    if str(include_all) == '1' and after is None and not query:
        page.insert(0, {'value': '__all__', 'label': 'All teams'})
    return {'field': fields[len(selected)], 'items': page, 'next': next_value}


@frappe.whitelist(methods=['GET'])
def records(doctype, group='', query='', start=0, path=None):
    """Legacy team records and record pickers, backed by the tile query."""
    check_type(doctype)
    fields = configuration(doctype)
    validate_text(group)
    selected = path_values(path, fields) if path is not None else ([group] if fields and group != '__all__' else [])
    rows = aggregate(doctype, fields, selected, query, start, records=True, contact_search=True)
    enrich_records(doctype, rows[:PAGE])
    field = fields[0] if fields else ''
    owner = frappe.db.get_value('Relay Business Group Claim', key(doctype, field, group), 'assigned_to') if rows else None
    return {'items': rows[:PAGE], 'next': int(start) + PAGE if len(rows) > PAGE else None,
            'assigned_to': owner, 'user': frappe.session.user}


def enrich_records(doctype, rows):
    """Restore Teams previews with page-wide queries, under the thread's permissions."""
    if not rows:
        return
    values = {'doctype': doctype, 'names': tuple(row['name'] for row in rows)}
    permitted = message_scope(values, 'preview_')
    latest = frappe.db.sql(f"""SELECT business_name, content FROM (
        SELECT m.business_name, m.content, ROW_NUMBER() OVER (PARTITION BY m.business_name
            ORDER BY COALESCE(m.sent_at, m.creation) DESC, m.name DESC) AS position
        FROM `tabRelay Message` m WHERE m.business_doctype=%(doctype)s AND m.business_name IN %(names)s
          AND COALESCE(m.legacy_triage, 0)=0 AND {permitted}) ranked WHERE position=1""", values, as_dict=True)
    people = record_scope('Contact', values, 'description_')
    linked = frappe.db.sql(f"""SELECT DISTINCT l.link_name, p.name, p.full_name FROM `tabDynamic Link` l
        JOIN `tabContact` p ON p.name=l.parent WHERE l.parenttype='Contact' AND l.parentfield='links'
          AND l.link_doctype=%(doctype)s AND l.link_name IN %(names)s AND p.name IN ({people})
        ORDER BY p.name""", values, as_dict=True)
    descriptions = {}
    for person in linked:
        descriptions.setdefault(person['link_name'], []).append(person['full_name'] or person['name'])
    from relay_core.summaries import business_previews
    summaries = business_previews(doctype, values['names'])
    messages = {row['business_name']: row['content'] for row in latest}
    for row in rows:
        names = descriptions.get(row['name'], [])[:3]
        row.update(last_message=(messages.get(row['name']) or '')[:240], summary=summaries.get(row['name'], '')[:500],
                   description='Contact: ' + ', '.join(names) if names else '')


def ticket_values(tickets, business_type=None):
    """One batched UNION query for a page, even when tickets span several business types."""
    grouped = {}
    for ticket in tickets:
        if ticket.get('business_doctype') and ticket.get('business_name'):
            grouped.setdefault(ticket['business_doctype'], set()).add(ticket['business_name'])
    columns = configuration(business_type) if business_type else []
    queries, values = [], {}
    from relay_core.business_access import allowed_types
    visible = allowed_types() if grouped else set()
    for index, (doctype, names) in enumerate(grouped.items()):
        if doctype not in visible:
            continue
        fields = columns if doctype == business_type else []
        pairs = ', '.join(f"{frappe.db.escape(field)}, COALESCE(b.{identifier(field)}, '')" for field in fields)
        title = 'b.' + identifier(title_field(doctype))
        scope_sql = record_scope(doctype, values, f'ticket{index}_')
        scope_clause = '' if _unrestricted_scope_sql(doctype, scope_sql) else f' AND b.name IN ({scope_sql})'
        queries.append(f"""SELECT %(type{index})s AS business_doctype, b.name AS business_name,
            COALESCE(NULLIF({title}, ''), b.name) AS business_title, JSON_OBJECT({pairs}) AS group_values
            FROM {identifier('tab' + doctype)} b
            WHERE b.name IN %(names{index})s{scope_clause}""")
        values.update({f'type{index}': doctype, f'names{index}': tuple(sorted(names))})
    found = frappe.db.sql(' UNION ALL '.join(queries), values, as_dict=True) if queries else []
    by_record = {(row['business_doctype'], row['business_name']): row for row in found}
    for ticket in tickets:
        row = by_record.get((ticket.get('business_doctype'), ticket.get('business_name')), {})
        ticket['business_title'] = row.get('business_title') or ''
        ticket['group_values'] = frappe.parse_json(row.get('group_values') or '{}')
    return [{'fieldname': field, 'label': frappe.get_meta(business_type).get_field(field).label or field} for field in columns]


@frappe.whitelist(methods=['POST'])
def claim(doctype, group='', release=False):
    require_access();check_type(doctype);field=next(iter(configuration(doctype)), '');validate_text(group)
    if group=='__all__':frappe.throw('Choose one business team')
    if not frappe.get_all(doctype,filters=group_filters(field,group,doctype=doctype),fields=['name'],page_length=1):
        frappe.throw('No accessible records in this group',frappe.PermissionError)
    name=key(doctype,field,group)
    # The unique claim identity makes concurrent creation safe; row lock serialises transitions.
    if not frappe.db.exists('Relay Business Group Claim',name):
        frappe.db.savepoint('relay_group_create')
        try:
            frappe.get_doc({'doctype':'Relay Business Group Claim','claim_key':name,'business_doctype':doctype,'grouping_field':field,'group_value':group}).insert(ignore_permissions=True)
        except frappe.DuplicateEntryError:
            frappe.db.rollback(save_point='relay_group_create')
    owner=frappe.db.get_value('Relay Business Group Claim',name,'assigned_to',for_update=True)
    if owner and owner!=frappe.session.user:
        frappe.throw('This group is already handled by another user')
    if release not in (False,True,0,1):frappe.throw('Invalid release action')
    frappe.db.set_value('Relay Business Group Claim',name,'assigned_to',None if release else frappe.session.user)
    return {'assigned_to':None if release else frappe.session.user}


def responsible(contact, user):
    from relay_core.business_access import candidates
    links = candidates(contact)
    if not links:
        return False
    by_dt = {}
    for dt, name in links:
        by_dt.setdefault(dt, []).append(name)
    claim_keys = []
    for dt, names in by_dt.items():
        field = next(iter(configuration(dt)), '')
        if not field:
            claim_keys.append(key(dt, '', ''))
        elif len(names) == 1:
            value = frappe.db.get_value(dt, names[0], field)
            claim_keys.append(key(dt, field, value or ''))
        else:
            fetched = dict(frappe.get_all(dt, filters={'name': ['in', names]}, fields=['name', field], as_list=True, order_by='', limit_page_length=0))
            for name in names:
                claim_keys.append(key(dt, field, fetched.get(name) or ''))
    unique_keys = list(dict.fromkeys(claim_keys))
    if len(unique_keys) == 1:
        return frappe.db.get_value('Relay Business Group Claim', unique_keys[0], 'assigned_to') == user
    return bool(frappe.get_all('Relay Business Group Claim', filters={'name': ['in', unique_keys], 'assigned_to': user},
                               pluck='name', order_by='', limit_page_length=1))


def responsibility_condition(user, contact_expression):
    from relay_core.business_access import enabled_business_types
    clauses = []
    for dt in sorted(enabled_business_types()):
        field = next(iter(configuration(dt)), '')
        meta = frappe.get_meta(dt)
        if field and (not meta.get_field(field) or meta.get_field(field).fieldtype not in ('Link', 'Select', 'Data')):
            continue
        business = frappe.qb.DocType(dt)
        link = frappe.qb.DocType('Dynamic Link')
        relay = frappe.qb.DocType('Relay Contact')
        claim = frappe.qb.DocType('Relay Business Group Claim')
        from pypika.functions import Coalesce
        from pypika.terms import LiteralValue
        query = (frappe.qb.from_(relay)
                 .join(link).on((link.parent == relay.contact) & (link.parenttype == 'Contact') & (link.parentfield == 'links'))
                 .join(business).on((business.name == link.link_name) & (link.link_doctype == dt))
                 .join(claim).on((claim.business_doctype == dt) & (claim.grouping_field == field)
                                 & (claim.group_value == (Coalesce(business[field], '') if field else '')))
                 .select(1)
                 .where((relay.name == LiteralValue(contact_expression)) & (claim.assigned_to == user)))
        clauses.append('EXISTS (' + query.get_sql() + ')')
    return '(' + ' OR '.join(clauses) + ')' if clauses else '1=0'
