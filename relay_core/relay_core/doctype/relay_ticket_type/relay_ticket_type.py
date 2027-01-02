from frappe.model.document import Document
from relay_core import ticket_settings


class RelayTicketType(Document):
    def validate(self):
        ticket_settings.validate_type(self)

    def on_update(self):
        ticket_settings.keep_one_fallback(self)

    def on_trash(self):
        ticket_settings.block_used_setting(self)
