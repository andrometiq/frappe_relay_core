"""One business decision per authenticated conversation, independent of channel."""
import hashlib

import frappe
from relay_core.automation.provenance import conversation_key, is_private
from relay_core.automation.service import internal_save
from relay_core.business_access import candidates, incoming_reference, primary

# The sender is known and the business is not: a private message with one of these rules is stored without a business.
REFERENCES = ('triage_unresolved_reference', 'triage_unlinked_reference', 'triage_conflicting_references')
UNKNOWN_BUSINESS = ('triage_no_business', 'triage_several_businesses', *REFERENCES)


def resolve(contact, channel, endpoint, context, event, override=None):
    key = hashlib.sha256((channel + ':' + endpoint).encode()).hexdigest()
    binding = frappe.db.get_value('Relay Contact Endpoint', {'endpoint_key': key, 'verified': 1},
                                  ['name', 'relay_contact'], as_dict=True, for_update=True)
    if not binding or binding.relay_contact != contact:
        return None, 'triage_unverified'
    # Contact before routing, as the drain and episode admission lock them; the reverse order deadlocks (1213).
    frappe.db.get_value('Relay Contact', contact, 'name', for_update=True)
    links = candidates(contact)
    if override is not None and tuple(override) not in links:
        raise ValueError('Choose a linked business record')
    if (override is None and context.get('provider') == 'Email'
            and context.get('authentication', {}).get('status') != 'pass'):
        return None, 'triage_unverified_sender'
    business = incoming_reference(contact, channel, endpoint, context, links=links)
    state_key = conversation_key(channel, endpoint, context)
    name = frappe.db.get_value('Relay Business Routing', {'conversation_key': state_key}, 'name', for_update=True)
    state = frappe.get_doc('Relay Business Routing', name, for_update=True) if name else frappe.get_doc({
        'doctype': 'Relay Business Routing', 'conversation_key': state_key, 'relay_contact': contact,
        'channel': channel, 'endpoint': endpoint,
    })
    if state.relay_contact != contact:
        return None, 'triage_binding_changed'
    rule = context.pop('business_rule', None)
    if override is not None:
        business, rule = tuple(override), 'manager'
    elif business:
        rule = rule or 'reply_context'
    elif links and rule in REFERENCES:
        pass  # It quotes a message of a business this contact left, or of more than one: no other business is assumed.
    elif links and context.get('reply_to_message_id') and rule != 'quoted_conversation' and (len(links) > 1 or not is_private(context)):
        rule = 'triage_unresolved_reference'
    elif len(links) == 1:
        business, rule = links[0], 'single_link'
    elif (state.business_doctype, state.business_name) in links and state.selected_at and (
            frappe.utils.get_datetime(event.creation) > frappe.utils.get_datetime(state.selected_at)):
        business, rule = (state.business_doctype, state.business_name), 'conversation'
    elif marked := primary(contact, links):
        business, rule = marked, 'primary_link'
    else:
        rule = 'triage_several_businesses' if links else 'triage_no_business'
    if rule == 'manager':
        state.business_doctype, state.business_name = business
        state.selected_at = frappe.utils.now_datetime()
    state.rule = rule
    internal_save(state, new=not name)
    return business, rule
