"""Ticket statuses, types and tags. Managers configure them, staff add tags. Each status is of type Open or Closed."""
import frappe
from relay_core.business_access import document_name

STATUS_TYPES = ('Open', 'Closed')
DOCTYPES = {'status': 'Relay Ticket Status', 'type': 'Relay Ticket Type', 'tag': 'Relay Ticket Tag'}
TAG_ROWS = 'Relay Ticket Tag Link'
LABEL_LENGTH = {'status': 60, 'type': 60, 'tag': 40}
DESCRIPTION_LENGTH = 300
TICKET_FIELDS = {'status': 'ticket_status', 'type': 'ticket_type'}
# 0 and empty never open a closed ticket again: a site that never chose keeps its closed tickets closed.
REOPEN_DAYS = ('0', '1', '3', '7', '14', '30')
NEW_SITE_REOPEN_DAYS = '3'
DEFAULT_STATUSES = (('Open', 'blue', 10), ('Closed', 'gray', 20))


def _kind(kind):
    if kind not in DOCTYPES:
        frappe.throw('Invalid ticket setting')
    return DOCTYPES[kind]


def seed_defaults():
    """Create the Open and Closed statuses when the site has no status of that type yet."""
    doctype = DOCTYPES['status']
    for label, colour, order in DEFAULT_STATUSES:
        if not frappe.db.exists(doctype, {'state': label}) and not frappe.db.exists(doctype, label):
            frappe.get_doc({'doctype': doctype, 'label': label, 'state': label, 'colour': colour,
                            'sort_order': order}).insert(ignore_permissions=True)


def install_defaults():
    """The rules of a new site. An update changes nothing on a site that never chose."""
    frappe.db.set_single_value('Relay Settings', 'ticket_reopen_days', NEW_SITE_REOPEN_DAYS)


def status_of(status_type):
    """The first status of that type: new tickets start in the Open one, Close moves to the Closed one."""
    rows = frappe.get_all(DOCTYPES['status'], filters={'state': status_type}, pluck='name',
                          order_by='sort_order asc, name asc', limit_page_length=1)
    if not rows:
        frappe.throw(f'Add a ticket status of type {status_type} in Ticket settings')
    return rows[0]


def type_names():
    """The configured ticket type names, in their sort order."""
    return frappe.get_all(DOCTYPES['type'], pluck='name', order_by='sort_order asc, name asc', limit_page_length=0)


def types_for_ai():
    """The types an AI chooses from, as {name, description, fallback}: those with a description, or all when none has one."""
    rows = frappe.get_all(DOCTYPES['type'], fields=['name', 'description', 'fallback'], order_by='sort_order asc, name asc', limit_page_length=0)
    described = [row for row in rows if (row.description or '').strip()]
    return [{'name': row.name, 'description': row.description or '', 'fallback': bool(row.fallback)} for row in described or rows]


def fallback_type():
    """The type for a request that fits no other, or None when no type is marked."""
    return frappe.db.get_value(DOCTYPES['type'], {'fallback': 1}, 'name')


def tag_names():
    """The labels of the tags that are on, by name."""
    return frappe.get_all(DOCTYPES['tag'], filters={'enabled': 1}, pluck='name', order_by='name asc', limit_page_length=0)


def status_names():
    """The configured statuses as {name, state}, in their sort order."""
    return frappe.get_all(DOCTYPES['status'], fields=['name', 'state'], order_by='sort_order asc, name asc', limit_page_length=0)


def check_type(name):
    """An unknown ticket type fails with the valid names, so a caller can pick one."""
    names = type_names()
    if name not in names:
        frappe.throw(f'Unknown ticket type "{name}". Use one of: {", ".join(names) or "(none configured)"}')
    return name


def is_closed(doc):
    return frappe.db.get_value(DOCTYPES['status'], doc.get('ticket_status'), 'state') == 'Closed'


def apply(doc):
    """A ticket without a status starts in the first Open status."""
    if not doc.get('ticket_status'):
        doc.ticket_status = status_of('Open')


def reopen_days():
    """A ticket closed at most this many days ago opens again when its customer writes; 0 is off."""
    return int(frappe.db.get_single_value('Relay Settings', 'ticket_reopen_days') or 0)


def agents_take():
    """Whether a person who is no manager may take a ticket without an owner. The setting is the exception, so it starts as yes."""
    return not frappe.db.get_single_value('Relay Settings', 'ticket_owner_by_managers')


ROW_FIELDS = {'status': ['sort_order', 'state'], 'type': ['sort_order', 'description', 'fallback'], 'tag': ['enabled']}


def _rows(kind, manager):
    doctype = DOCTYPES[kind]
    order = 'label asc' if kind == 'tag' else 'sort_order asc, name asc'
    rows = frappe.get_all(doctype, fields=['name', 'label', 'colour', *ROW_FIELDS[kind]], order_by=order, limit_page_length=0)
    if manager:
        used = _used_tags() if kind == 'tag' else _used_values(TICKET_FIELDS[kind])
        for row in rows:
            row['tickets'] = int(used.get(row['name'], 0))
    return rows


def _used_values(field):
    return {row[field]: row.tickets for row in frappe.get_all('Relay Ticket', filters={field: ['is', 'set']},
            fields=[field, {'COUNT': 'name', 'as': 'tickets'}], group_by=field)}


def _used_tags():
    return {row.tag: row.tickets for row in frappe.get_all(TAG_ROWS, filters={'parenttype': 'Relay Ticket'},
            fields=['tag', {'COUNT': 'name', 'as': 'tickets'}], group_by='tag')}


@frappe.whitelist(methods=['GET'])
def read():
    """Statuses, types and tags in one call: every Relay user reads them; the counts and edit rights are for managers."""
    from relay_core.permissions import require_access
    require_access('Relay Ticket', 'read')
    manager = bool(frappe.has_permission(DOCTYPES['status'], 'write'))
    return {'can_manage': manager, 'status_types': list(STATUS_TYPES), 'reopen_days': reopen_days(),
            'agents_take': agents_take(),
            'can_create_tags': can_create_tags(),
            'statuses': _rows('status', manager), 'types': _rows('type', manager), 'tags': _rows('tag', manager)}


def can_create_tags():
    """Staff add tags while they work. An AI that answers customers uses the existing ones, so the list stays short."""
    from relay_core.permissions import AI_AGENT, SCOPED_AGENT
    return bool(frappe.has_permission(DOCTYPES['tag'], 'create')) and not {AI_AGENT, SCOPED_AGENT} & set(frappe.get_roles())


def _require_manager(kind):
    if not frappe.has_permission(_kind(kind), 'write'):
        frappe.throw('Not permitted', frappe.PermissionError)


@frappe.whitelist(methods=['POST'])
def save(kind, label, name=None, colour=None, state=None, description=None, fallback=None, enabled=None):
    """Add a value, or change one: a new `label` renames it everywhere it is used. Staff add tags; the rest is for managers."""
    document_name(label)
    doctype = _kind(kind)
    if not (kind == 'tag' and not name and can_create_tags()):
        _require_manager(kind)
    label = ' '.join(label.split()) if isinstance(label, str) else ''
    if not label or len(label) > LABEL_LENGTH[kind]:
        frappe.throw(f'Name must contain 1–{LABEL_LENGTH[kind]} characters')
    if name is not None and name != '':
        document_name(name)
    if name:
        if name != label:
            frappe.rename_doc(doctype, name, label)
        doc = frappe.get_doc(doctype, label)
    else:
        doc = frappe.new_doc(doctype)
        doc.label = label
        if kind != 'tag':
            doc.sort_order = (frappe.db.sql(f'select coalesce(max(sort_order), 0) from `tab{doctype}`')[0][0] or 0) + 10
    if colour is not None:
        doc.colour = colour
    if state is not None and kind == 'status':
        doc.state = state
    if kind == 'type' and description is not None:
        doc.description = description
    if kind == 'type' and fallback is not None:
        doc.fallback = frappe.utils.cint(fallback)
    if kind == 'tag' and enabled is not None:
        doc.enabled = frappe.utils.cint(enabled)
    doc.save()
    if kind == 'status':
        from relay_core.tickets import clear_status_names_cache
        clear_status_names_cache()
    return read()


@frappe.whitelist(methods=['POST'])
def save_reopen_days(days):
    """Set how long after its closing a ticket opens again when the customer writes."""
    _require_manager('status')
    if str(days) not in REOPEN_DAYS:
        frappe.throw('Choose one of the offered numbers of days')
    frappe.db.set_single_value('Relay Settings', 'ticket_reopen_days', str(days))
    return read()


@frappe.whitelist(methods=['POST'])
def save_agents_take(allowed):
    """Let everyone take tickets without an owner, or managers only."""
    _require_manager('status')
    if str(allowed) not in ('0', '1'):
        frappe.throw('Choose yes or no')
    frappe.db.set_single_value('Relay Settings', 'ticket_owner_by_managers', 1 - int(allowed))
    return read()


@frappe.whitelist(methods=['POST'])
def remove(kind, name):
    """Delete a value that no ticket uses."""
    _require_manager(kind)
    frappe.delete_doc(_kind(kind), name)
    if kind == 'status':
        from relay_core.tickets import clear_status_names_cache
        clear_status_names_cache()
    return read()


@frappe.whitelist(methods=['POST'])
def reorder(kind, names):
    """Set the sort order of a list from the order of `names`."""
    _require_manager(kind)
    if kind == 'tag':
        frappe.throw('Tags are listed by name')
    doctype = _kind(kind)
    names = frappe.parse_json(names) if isinstance(names, str) else names
    if not isinstance(names, list) or sorted(names) != sorted(frappe.get_all(doctype, pluck='name')):
        frappe.throw('Send every value once')
    for index, name in enumerate(names):
        document_name(name)
        if frappe.db.get_value(doctype, name, 'sort_order') != (index + 1) * 10:
            doc = frappe.get_doc(doctype, name)
            doc.sort_order = (index + 1) * 10
            doc.save()
    return read()


def _keep_one_of_type(status_type, name):
    if not frappe.db.count(DOCTYPES['status'], {'state': status_type, 'name': ['!=', name]}):
        frappe.throw(f'Keep at least one status of type {status_type}')


def validate_status(doc):
    """A status that tickets use keeps its type, and each type keeps at least one status."""
    from relay_core.tickets import clear_status_names_cache
    clear_status_names_cache()
    previous = doc.get_doc_before_save()
    if not previous or doc.state == previous.state:
        return
    used = frappe.db.count('Relay Ticket', {'ticket_status': doc.name})
    if used:
        frappe.throw(f'{used} tickets use this status. Create a new status instead.')
    _keep_one_of_type(previous.state, doc.name)


def validate_type(doc):
    doc.description = ' '.join((doc.get('description') or '').split())
    if len(doc.description) > DESCRIPTION_LENGTH:
        frappe.throw(f'Description must contain at most {DESCRIPTION_LENGTH} characters')


def keep_one_fallback(doc):
    """The type marked last is the only one for everything else."""
    if doc.get('fallback'):
        frappe.db.set_value(DOCTYPES['type'], {'fallback': 1, 'name': ['!=', doc.name]}, 'fallback', 0)


def validate_tag(doc):
    """Insert through Desk or the API follows the same label rule as `save`."""
    label = ' '.join((doc.label or '').split())
    if not label or len(label) > LABEL_LENGTH['tag']:
        frappe.throw(f'Name must contain 1–{LABEL_LENGTH["tag"]} characters')


def block_used_setting(doc):
    """A value that tickets use is never deleted."""
    kind = next(key for key, value in DOCTYPES.items() if value == doc.doctype)
    used = (frappe.db.exists(TAG_ROWS, {'tag': doc.name}) if kind == 'tag'
            else frappe.db.exists('Relay Ticket', {TICKET_FIELDS[kind]: doc.name}))
    if used:
        frappe.throw(f'Tickets use "{doc.name}", so it cannot be deleted.' + (' Switch it off instead.' if kind == 'tag' else ''))
    if kind == 'status':
        _keep_one_of_type(doc.state, doc.name)
        from relay_core.tickets import clear_status_names_cache
        clear_status_names_cache()
