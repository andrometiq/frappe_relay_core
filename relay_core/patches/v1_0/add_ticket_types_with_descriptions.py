import frappe

from relay_core import ticket_settings

# Managers rename, describe and delete them in Ticket settings; no other code names a type.
TYPES = (
    ('Order', 'blue', 'The customer wants to order, change or cancel an order, or asks when an order will be ready or whether goods are available.'),
    ('Price list and catalogue', 'blue', 'The customer asks for a price list, a catalogue, product pictures or the rate of an item.'),
    ('Distributor', 'green', 'Someone wants to become a distributor, dealer or retailer, or asks which distributor serves a place.'),
    ('Scheme', 'green', 'A question about a scheme, offer, discount or target: what it is, who gets it, when it is paid or why it is missing.'),
    ('Payment and account', 'amber', 'The customer paid or will pay, sends a payment proof, or asks for a statement, balance or ledger.'),
    ('Bill mistake', 'red', 'A bill is wrong: rate, quantity, tax, discount, address or GST number on it; or the customer needs a copy of a bill.'),
    ('Dispatch', 'amber', 'Where the goods are after the bill: LR copy, transport, tracking, late or lost parcels, change of transport.'),
    ('Complaint', 'red', 'Something went wrong with goods or service: bad quality, damage, wrong or missing pieces, rude or no answer.'),
    ('Return and credit note', 'amber', 'The customer sends goods back or asks about a return, a claim or the credit note for it.'),
    ('Branding', 'green', 'Shop boards, banners, stands, samples, posters or other advertising material.'),
    ('Details change', 'gray', 'A change of the customer\'s own details: address, phone number, GST number, name, contact person or bank.'),
    ('Other', 'gray', 'Everything that no other type describes.'),
)
FALLBACK = 'Other'
# Types some sites have already. Only their empty description is filled.
KNOWN = (
    ('Employee Requirement', 'A member of staff needs something for the work: a device, access, stationery or a repair.'),
    ('Employee Query', 'A member of staff asks about the own job: salary, leave, attendance or company rules.'),
)


def execute():
    """Add types whose description tells an AI and staff when to choose them, on a site that uses ticket types.

    No ticket changes its type, and a type that exists keeps its name, colour, place and description."""
    doctype = ticket_settings.DOCTYPES['type']
    if not frappe.db.count(doctype):
        return
    for index, (label, colour, description) in enumerate(TYPES, 1):
        name = frappe.db.exists(doctype, label)
        if name:
            describe(doctype, name, description)
        else:
            frappe.get_doc({'doctype': doctype, 'label': label, 'colour': colour, 'description': description,
                            'sort_order': index}).insert(ignore_permissions=True)
    for label, description in KNOWN:
        if name := frappe.db.exists(doctype, label):
            describe(doctype, name, description)
    if not ticket_settings.fallback_type():
        frappe.db.set_value(doctype, FALLBACK, 'fallback', 1)


def describe(doctype, name, description):
    if not frappe.db.get_value(doctype, name, 'description'):
        frappe.db.set_value(doctype, name, 'description', description)
