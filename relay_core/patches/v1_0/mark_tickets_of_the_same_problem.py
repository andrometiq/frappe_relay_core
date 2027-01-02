import frappe


def execute():
    """Tell the tickets that follow a closed one apart from those split from another. Their internal note says it."""
    frappe.reload_doc('relay_core', 'doctype', 'relay_ticket')
    frappe.db.sql("""UPDATE `tabRelay Ticket` t JOIN `tabComment` c ON c.reference_doctype='Relay Ticket' AND c.reference_name=t.name
        AND c.comment_type='Comment' AND c.content=CONCAT('Same problem as the closed ticket ', t.came_from)
        SET t.same_problem=1 WHERE t.came_from<>'' AND t.same_problem=0""")
