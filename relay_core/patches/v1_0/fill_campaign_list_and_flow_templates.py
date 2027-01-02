import json

import frappe

CAMPAIGN = 'Relay Campaign'


def execute():
    """Campaign flows get the template of the newest campaign that used them, and campaigns their place in the list and the
    number of people who need attention. Only empty values are filled, so a second run changes nothing."""
    for doctype in (CAMPAIGN, 'Relay Campaign Recipient', 'Relay Flow', 'Relay Flow Version'):
        frappe.reload_doc('relay_core', 'doctype', frappe.scrub(doctype))
    frappe.db.sql(f'UPDATE `tab{CAMPAIGN}` SET listed_at=COALESCE(started_at, creation) WHERE listed_at IS NULL')
    renew_queued()
    fill_templates()
    from relay_core.campaign_attention import store
    for name in frappe.get_all(CAMPAIGN, filters={'flow_version': ['is', 'set'], 'started_at': ['is', 'set']}, pluck='name', limit_page_length=0):
        try:
            store(name)
        except (ValueError, frappe.ValidationError):  # A flow that does not open any more has no list either.
            frappe.log_error(title='Campaign without a readable flow')


def renew_queued():
    """Rows that wait at the Hub had the database's clock. Where that is another one than the site's they would look too old
    (or too new) now, so their hours with the Hub count from here."""
    now = frappe.utils.now_datetime()
    if abs((frappe.db.sql('SELECT NOW()')[0][0] - now).total_seconds()) > 60:
        frappe.db.sql("UPDATE `tabRelay Campaign Recipient` SET modified=%s WHERE status='Queued' AND modified NOT BETWEEN %s AND %s",
                      (now, frappe.utils.add_to_date(now, minutes=-5), now))


def fill_templates():
    from relay_core.campaign_flows import adopt
    rows = frappe.get_all(CAMPAIGN, filters={'flow': ['is', 'set'], 'template_name': ['is', 'set']},
                          fields=['name', 'flow', 'template_name', 'language'], order_by='creation desc', limit_page_length=0)
    newest = {}
    for row in rows:
        newest.setdefault(row.flow, row)
    for flow, row in newest.items():
        # Its published version only: an older one may belong to a campaign with another template.
        found = frappe.db.get_value('Relay Flow', flow, ['name as flow', 'published_version as name', 'template_name'], as_dict=True)
        buttons = (json.loads(frappe.db.get_value(CAMPAIGN, row.name, 'arguments') or '{}').get('flow') or {}).get('buttons') or {}
        if found and found.name and buttons:
            adopt(found, row.template_name, row.language, buttons)
