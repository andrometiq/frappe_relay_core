import frappe
from relay_core.automation.documents import InternalRecord


class RelayCampaign(InternalRecord):
    def autoname(self):
        """The title, or the title with a number where a renamed campaign still has that name."""
        from relay_core.campaign_drafts import free_name
        self.name = free_name(self.title)

    def before_save(self):
        self.listed_at = self.get('started_at') or self.get('listed_at') or self.creation or frappe.utils.now_datetime()


def on_doctype_update():
    # The due job finds the campaigns whose message flow is open.
    frappe.db.add_index('Relay Campaign', ['flow_state'], 'relay_campaign_flow_state')
    frappe.db.add_index('Relay Campaign', ['listed_at', 'name'], 'relay_campaign_listed')
    # The flow a message had last.
    frappe.db.add_index('Relay Campaign', ['template_name(140)'], 'relay_campaign_template')
