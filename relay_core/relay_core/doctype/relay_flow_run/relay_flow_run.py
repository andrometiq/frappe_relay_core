import frappe
from relay_core.automation.documents import InternalRecord

class RelayFlowRun(InternalRecord):
    pass


def on_doctype_update():
    # Every incoming WhatsApp message looks up the active run of its conversation.
    frappe.db.add_index('Relay Flow Run', ['conversation_key', 'status'], 'relay_flow_run_conversation')
    frappe.db.add_index('Relay Flow Run', ['flow', 'name'], 'relay_flow_run_flow')
    # Due reminders and limits, the campaign report, and a text that belongs to a person's open campaign run.
    frappe.db.add_index('Relay Flow Run', ['status', 'due_at'], 'relay_flow_run_due')
    frappe.db.add_index('Relay Flow Run', ['campaign', 'status'], 'relay_flow_run_campaign')
    frappe.db.add_index('Relay Flow Run', ['destination', 'status'], 'relay_flow_run_destination')
