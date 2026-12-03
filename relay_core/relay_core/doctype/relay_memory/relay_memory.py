import frappe

from relay_core.automation.documents import InternalRecord


class RelayMemory(InternalRecord):
    pass


def on_doctype_update():
    frappe.db.add_unique('Relay Memory', ['relay_contact', 'business_doctype', 'business_name', 'level', 'period_start'],
                         'relay_memory_chat')
    frappe.db.add_index('Relay Memory', ['level', 'period_end'], 'relay_memory_roll')
