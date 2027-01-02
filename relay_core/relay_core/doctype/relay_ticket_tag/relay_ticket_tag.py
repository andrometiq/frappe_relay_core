from frappe.model.document import Document
from relay_core import ticket_settings


class RelayTicketTag(Document):
    def validate(self):
        ticket_settings.validate_tag(self)

    def on_trash(self):
        ticket_settings.block_used_setting(self)
