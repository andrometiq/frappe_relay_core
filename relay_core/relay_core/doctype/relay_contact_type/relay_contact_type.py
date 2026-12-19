import re

import frappe
from frappe.model.document import Document
from relay_core.permissions import require_access

class RelayContactType(Document):
    def validate(self):
        require_access(manage=True)
        configure = validate_configuration_access(self)
        validate_business_doctype(self.business_doctype)
        users = [row.user for row in self.get('users') or []]
        if len(users) != len(set(users)):
            frappe.throw('Each user can be assigned only once per business type.')
        rows = self.get('grouping_fields') or []
        if len(rows) > 6:
            frappe.throw('Choose at most six grouping fields.')
        seen = set()
        for row in rows:
            field = frappe.get_meta(self.business_doctype).get_field(row.fieldname)
            if not _is_grouping_field(field) or row.fieldname in seen:
                frappe.throw(
                    f"Choose distinct available grouping fields from {frappe.bold(self.business_doctype)}."
                )
            if isinstance(row.priority, bool) or not str(row.priority).isdigit() or int(row.priority) < 1:
                frappe.throw('Grouping priority must be a positive integer.')
            seen.add(row.fieldname)
        validate_profile_fields(self)
        from relay_core.business_lookup import configuration
        configuration(self)
        # After editing the table, clearing its last row must mean no grouping.
        if configure:
            self.grouping_field = ''

    def on_update(self):
        from relay_core.business_access import clear_enabled_business_types_cache
        from relay_core.queue_counts import invalidate
        clear_enabled_business_types_cache()
        invalidate()
        # Each level groups a direct business field; the chat join already has a unique record index.
        # MariaDB index DDL commits implicitly and can block Save on large tables; finish saving
        # the configuration first, then reconcile indexes asynchronously on the long worker queue.
        if getattr(getattr(frappe, 'flags', None), 'in_test', False) in (True, 1):
            from relay_core.business_groups import install_indexes
            frappe.db.after_commit.add(lambda: install_indexes(self.business_doctype, config=self))
            return
        frappe.enqueue(
            'relay_core.business_groups.install_indexes',
            doctype=self.business_doctype,
            queue='long',
            enqueue_after_commit=True,
        )

    def on_trash(self):
        from relay_core.business_access import clear_enabled_business_types_cache
        from relay_core.queue_counts import invalidate
        clear_enabled_business_types_cache()
        invalidate()


def _is_grouping_field(field):
    return bool(
        field
        and field.fieldtype in ("Link", "Select", "Data")
        and not field.permlevel
        and not field.hidden
    )


def validate_profile_fields(doc):
    from relay_core.business_types import MAX_PROFILE_FIELDS, is_profile_field
    fields = [row.fieldname for row in doc.get('profile_fields') or []]
    if len(fields) > MAX_PROFILE_FIELDS:
        frappe.throw(f'Choose at most {MAX_PROFILE_FIELDS} profile fields.')
    meta = frappe.get_meta(doc.business_doctype)
    if len(set(fields)) != len(fields) or not all(is_profile_field(meta.get_field(field)) for field in fields):
        frappe.throw(f"Choose distinct available profile fields from {frappe.bold(doc.business_doctype)}.")


def validate_configuration_access(doc):
    """Managers may change only assignments and profile fields, including through Desk/resource saves."""
    if frappe.session.user == 'Administrator' or 'System Manager' in frappe.get_roles():
        return True
    previous = None if doc.is_new() else doc.get_doc_before_save()
    fields = ('business_doctype', 'enabled', 'label', 'grouping_field')
    groups = lambda value: [(row.fieldname, row.priority) for row in value.get('grouping_fields') or []]
    if (not previous or any(doc.get(field) != previous.get(field) for field in fields)
            or groups(doc) != groups(previous)):
        frappe.throw('Only System Manager can configure business types; managers may edit users only', frappe.PermissionError)
    return False


def validate_business_doctype(doctype):
    meta = frappe.get_meta(doctype)
    if (meta.issingle or meta.istable or meta.module in ('Core', 'Integrations', 'Email')
            or doctype in ('User', 'Role', 'Has Role', 'DocType', 'DocPerm', 'Custom DocPerm', 'User Permission')
            or re.search(r'token|key|password|secret', doctype, re.IGNORECASE)):
        frappe.throw('Choose a business DocType with non-security records')
