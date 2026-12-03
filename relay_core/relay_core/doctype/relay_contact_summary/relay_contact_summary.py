import frappe

from relay_core.automation.documents import InternalRecord


class RelayContactSummary(InternalRecord):
    pass


def on_doctype_update():
    frappe.db.add_unique('Relay Contact Summary', ['relay_contact', 'business_doctype', 'business_name'],
                         'relay_contact_summary_chat')
