from frappe.model.document import Document


class RelayChat(Document):
    pass


def on_doctype_update():
    from relay_core.relay_chats import install_index
    install_index()
