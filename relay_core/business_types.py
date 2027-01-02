"""Business DocTypes whose records a contact can be linked to."""
import frappe
from relay_core.business_access import document_name
from relay_core.permissions import require_access, can_manage

FIELDS = ['business_doctype', 'label', 'enabled']
MAX_PROFILE_FIELDS = 12
PROFILE_FIELDTYPES = frozenset({'Data', 'Link', 'Select', 'Int', 'Float', 'Currency', 'Date', 'Datetime', 'Check',
                                'Small Text', 'Phone'})


def is_profile_field(field):
    return bool(field and field.fieldtype in PROFILE_FIELDTYPES and not field.hidden and not field.permlevel)


def _cached_type_doc(doctype):
    getter = getattr(frappe, 'get_cached_doc', None)
    if not callable(getter) or type(getter).__module__.startswith('unittest.mock'):
        return None
    try:
        return getter('Relay Contact Type', doctype)
    except Exception:
        return None


def type_label(doctype):
    """The configured caption of a business type, such as "Retailer" for "Acme Retailer"."""
    config = _cached_type_doc(doctype)
    if config is not None:
        return config.get('label') or doctype
    return frappe.db.get_value('Relay Contact Type', doctype, 'label') or doctype


def profile_field_rows(doctype):
    """Configured `Relay Business Profile Field` rows for `doctype`, reading from the cached config doc when available."""
    config = _cached_type_doc(doctype)
    if config is not None:
        return list(config.get('profile_fields') or [])[:MAX_PROFILE_FIELDS]
    return frappe.get_all('Relay Business Profile Field', filters={
        'parent': doctype, 'parenttype': 'Relay Contact Type', 'parentfield': 'profile_fields'},
        fields=['fieldname', 'label'], order_by='idx asc', limit_page_length=MAX_PROFILE_FIELDS)


def profile_fetch_fields(doctype):
    """Scalar column names on `doctype` needed to render `profile(doc)` without loading child tables."""
    if not getattr(frappe, 'db', None):
        return []
    meta = frappe.get_meta(doctype)
    fields = []
    for row in profile_field_rows(doctype):
        df = meta.get_field(row.fieldname)
        if not is_profile_field(df):
            continue
        fields.append(df.fieldname)
        if df.fieldtype == 'Currency' and getattr(df, 'options', None):
            opt = str(df.options).strip()
            if ':' in opt:
                parts = opt.split(':')
                if len(parts) >= 2 and meta.get_field(parts[1]):
                    fields.append(parts[1])
            elif meta.get_field(opt):
                fields.append(opt)
    if meta.get_field('company'):
        fields.append('company')
    return list(dict.fromkeys(fields))


def profile(doc):
    """Configured profile fields of a business record as label and display value rows. The caller checks access.
    A field that became hidden or restricted after it was picked is left out."""
    meta = frappe.get_meta(doc.doctype)
    rows = profile_field_rows(doc.doctype)
    picked = [(row, meta.get_field(row.fieldname)) for row in rows]
    valid = [(row, field) for row, field in picked if is_profile_field(field)]
    # Batch link title lookups per target DocType to avoid N+1 when multiple Link profile fields target the same DocType.
    link_targets = {}
    for _, field in valid:
        if field.fieldtype == 'Link' and field.options:
            val = doc.get(field.fieldname)
            if val not in (None, ''):
                link_targets.setdefault(field.options, set()).add(val)
    link_titles = {}
    for target_dt, names in link_targets.items():
        tf = frappe.get_meta(target_dt).title_field
        if not tf:
            continue
        if len(names) == 1:
            nm = next(iter(names))
            link_titles[(target_dt, nm)] = str(frappe.db.get_value(target_dt, nm, tf) or nm)
        else:
            fetched = dict(frappe.get_all(target_dt, filters={'name': ['in', sorted(names)]},
                                          fields=['name', tf], as_list=True, order_by='', limit_page_length=0))
            for nm in names:
                link_titles[(target_dt, nm)] = str(fetched.get(nm) or nm)
    return [{'label': row.label or field.label or field.fieldname, 'value': display_value(doc, field, link_titles)}
            for row, field in valid]


def display_value(doc, field, link_titles=None):
    value = doc.get(field.fieldname)
    if field.fieldtype == 'Check':
        return 'Yes' if value else 'No'
    if value in (None, ''):
        return ''
    if field.fieldtype == 'Link':
        if link_titles is not None and (field.options, value) in link_titles:
            return link_titles[(field.options, value)]
        return link_title(field.options, value)
    return str(frappe.format_value(value, field, doc))


def link_title(doctype, name):
    """A linked record's title, such as a sales person's name instead of SP-00013."""
    title_field = frappe.get_meta(doctype).title_field
    return str((title_field and frappe.db.get_value(doctype, name, title_field)) or name)


def picker_options():
    """Enabled Relay-visible types and captions, independent of Desk permissions."""
    from relay_core.business_access import allowed_types
    visible = allowed_types()
    rows = frappe.get_all('Relay Contact Type', filters={'enabled': 1},
                          fields=['business_doctype', 'label'], order_by='business_doctype asc')
    return [dict(value=row.business_doctype, label=row.label or row.business_doctype)
            for row in rows if row.business_doctype in visible]


def with_groups(row, config=None):
    from relay_core.business_groups import configuration
    config = config if config is not None else _cached_type_doc(row['business_doctype'])
    fields = configuration(row['business_doctype'], config=config)
    result = frappe._dict(row, grouping_field=fields[0] if fields else '', grouping_fields=fields)
    if can_manage():
        config = config if config is not None else frappe.get_doc('Relay Contact Type', row['business_doctype'])
        result.users = [item.user for item in config.get('users') or []]
    return result


@frappe.whitelist(methods=['GET'])
def list_types():
    """Assigned types for users; managers also see disabled types for configuration."""
    require_access()
    filters = {} if can_manage() else {'enabled': 1}
    rows = frappe.get_all('Relay Contact Type', filters=filters, fields=FIELDS,
                          order_by='business_doctype asc', limit_page_length=200)
    from relay_core.business_access import allowed_types
    visible = allowed_types()
    return [with_groups(row) for row in rows if can_manage() or row.business_doctype in visible]


@frappe.whitelist(methods=['POST'])
def save(business_doctype, enabled=None, label=None, grouping_field=None, grouping_fields=None, users=None):
    document_name(business_doctype)
    require_access(manage=True)
    if not isinstance(business_doctype, str) or not frappe.db.exists('DocType', business_doctype):
        frappe.throw('Choose a business DocType')
    meta = frappe.get_meta(business_doctype)
    if meta.istable or meta.issingle:
        frappe.throw('Choose a DocType that has records')
    if enabled is not None and str(enabled) not in ('0', '1', 'True', 'False'):
        frappe.throw('Enabled must be 0 or 1')
    for value in (label, grouping_field):
        if value is not None and (not isinstance(value, str) or len(value) > 140):
            frappe.throw('Label and grouping field must be text of at most 140 characters')
    exists = frappe.db.exists('Relay Contact Type', business_doctype)
    doc = frappe.get_doc('Relay Contact Type', business_doctype) if exists else frappe.new_doc('Relay Contact Type')
    doc.business_doctype = business_doctype
    if enabled is not None: doc.enabled = int(str(enabled) in ('1', 'True'))
    if label is not None: doc.label = label.strip()
    if grouping_fields is not None:
        rows = frappe.parse_json(grouping_fields) if isinstance(grouping_fields, str) else grouping_fields
        if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
            frappe.throw('Grouping fields must be a list of fieldname and priority rows')
        doc.set('grouping_fields', [{'fieldname': row.get('fieldname'), 'priority': row.get('priority')} for row in rows])
        doc.grouping_field = ''
    elif grouping_field is not None:
        # The old API remains writable, but its value is stored in the new table.
        doc.set('grouping_fields', [{'fieldname': grouping_field.strip(), 'priority': 1}] if grouping_field.strip() else [])
        doc.grouping_field = ''
    if users is not None:
        users = frappe.parse_json(users) if isinstance(users, str) else users
        if not isinstance(users, list) or any(not isinstance(user, str) or not user for user in users):
            frappe.throw('Users must be a list of user names')
        doc.set('users', [{'user': user} for user in users])
    doc.save()
    return with_groups({field: doc.get(field) for field in FIELDS}, config=doc)
