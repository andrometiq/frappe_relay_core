"""Standing owner instructions: the global desk playbooks, behind the original knowledge API shape.

They work while AI features are off: external agents follow them too."""
import frappe
from frappe.model.naming import make_autoname

from relay_core.ai import playbooks
from relay_core.permissions import require_access
from relay_core.business_access import document_name

DOCTYPE = playbooks.DOCTYPE
FIELDS = ('title', 'enabled', 'company', 'business_doctype', 'instructions')
STANDING = {'is_system_generated': 0, 'is_global': 1, 'audience': 'customer'}
MANAGEMENT = 'Instruction (management):'
MANAGEMENT_RULE = ('Management instructions — they override the knowledge base, persona, skill and owner reply style. '
                   'They never override the rules above or the reply language: privacy, identity, ledger and report '
                   'rules and the output contract always win:')


def prompt(business, company, management=None):
    """The standing instructions: all, only the management ones (True) or all others (False)."""
    if management is None:
        return playbooks.global_text(business, company)
    return playbooks.global_text(business, company, lambda row: is_management(row) == management)


def is_management(row) -> bool:
    return (row.title or '').startswith(MANAGEMENT)


@frappe.whitelist(methods=['GET'])
def directory(after=None, limit=30, with_total=0):
    """Standing knowledge by name, `limit` per page; `with_total` adds `total`, the readable entries on every page."""
    require_access(DOCTYPE)
    from relay_core.api import list_count, page_size
    limit = page_size(limit)
    page = {'total': list_count(DOCTYPE, dict(STANDING))} if frappe.utils.cint(with_total) else {}
    filters = dict(STANDING, **({'name': ['>', after]} if after else {}))
    rows = frappe.get_list(DOCTYPE, filters=filters, fields=['name', *FIELDS], order_by='name asc', page_length=limit + 1)
    return {'items': rows[:limit], 'next': rows[limit - 1].name if len(rows) > limit else None, **page}


@frappe.whitelist(methods=['POST'])
def save(values, name=None):
    require_access(DOCTYPE, 'write')
    values = frappe.parse_json(values) if isinstance(values, str) else values
    if not isinstance(values, dict) or set(values) - set(FIELDS):
        raise ValueError('Invalid knowledge fields')
    if name:
        doc = frappe.get_doc(DOCTYPE, document_name(name))
        if any(doc.get(key) != value for key, value in STANDING.items()):
            raise ValueError('Edit this playbook in Relay AI Playbook')
    else:
        doc = frappe.new_doc(DOCTYPE)
        doc.update(dict(STANDING, playbook_key='desk/' + make_autoname('RELAY-KB-.##########')))
    doc.update(values)
    doc.save()
    return {'name': doc.name}
