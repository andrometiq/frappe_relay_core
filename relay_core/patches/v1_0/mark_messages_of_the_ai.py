import frappe

from relay_core.patches.v1_0 import add_automatic_to_messages


def execute():
    """Mark the messages that the AI wrote, so an old ticket that only the AI answered shows that we still owe something."""
    if frappe.conf.db_type == 'postgres':
        return
    add_automatic_to_messages.execute()  # A site that ran it before has no `by_ai` yet.
    from relay_core.permissions import SCOPED_AGENT
    agents = frappe.get_all('Has Role', filters={'role': SCOPED_AGENT, 'parenttype': 'User'}, pluck='parent')
    frappe.db.sql("""UPDATE `tabRelay Message` m JOIN `tabRelay Message Action` a ON a.request_key=m.source_key SET m.by_ai=1
        WHERE m.direction='Outgoing' AND m.by_ai=0 AND (a.owner IN %(agents)s
            OR COALESCE(JSON_VALUE(a.payload, '$.automation_run'), '') NOT IN ('', '0')
            OR COALESCE(JSON_VALUE(a.payload, '$.handoff_notice'), '') NOT IN ('', '0'))""",
                  {'agents': tuple(agents) or ('',)})
