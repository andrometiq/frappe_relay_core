import frappe
from relay_core.automation.documents import InternalRecord


class RelayCampaign(InternalRecord):
    pass


def on_doctype_update():
    # The due job finds the campaigns whose message flow is open.
    frappe.db.add_index('Relay Campaign', ['flow_state'], 'relay_campaign_flow_state')
