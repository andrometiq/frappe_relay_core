"""Telegram choices, reply ownership and topic isolation through signed ingress."""
from unittest.mock import patch
import frappe
from channel_site_fixtures import init
from channel_identity_fixtures import scenario, configured, endpoint, incoming, telegram_raw
from relay_core import messaging, whatsapp
from relay_core.automation import projection

init()
try:
    fixture = scenario()
    with configured(fixture), patch.object(whatsapp, 'client') as client:
        binding = endpoint(fixture, 'Telegram', '9555000456'); frappe.db.commit()
        def receive(number, body, chat=9555000456, **kwargs):
            return incoming(fixture, 'Telegram', str(chat), body,
                raw=telegram_raw(chat, number, body, **kwargs), identifier=str(number))[0]
        def stored(number):
            return frappe.get_doc('Relay Message', {'channel': binding.channel, 'provider_id': str(number)})
        # Two businesses and no primary: every message is in the chat, no business is guessed and nobody is asked.
        for number in range(520, 532):
            assert receive(number, 'Pending quantity ' + str(number)).projection_status == 'Projected'
            assert not stored(number).business_name
        first = receive(501, 'Order quantity 25')
        assert 'triage_several_businesses' in first.routing_decisions and not stored(501).business_name
        client.return_value.call_tool.assert_not_called()
        assert not frappe.db.exists('Relay Message Action', {'operation': 'business_prompt', 'target_channel': binding.channel})
        # A group stays with triage until staff choose; replies to that message follow, another topic does not.
        endpoint(fixture, 'Telegram', '-9555000456')
        frappe.db.set_value('Relay Channel', binding.channel, {'triage_owner': fixture.actor, 'company': frappe.get_all('Company', pluck='name', limit=1)[0]}); frappe.db.commit()
        unassigned = receive(506, 'Group quantity 50', chat=-9555000456, topic=7)
        assert unassigned.projection_status == 'Uncategorized'
        projection.project(unassigned.name, business_overrides={'506': ('Supplier', fixture.supplier.name)})
        frappe.db.commit()
        reply = receive(507, 'Reply quantity 75', chat=-9555000456, topic=7, reply=506)
        assert 'reply_context' in reply.routing_decisions
        assert stored(507).business_name == fixture.supplier.name
        wrong_topic = receive(508, 'Different topic', chat=-9555000456, topic=8, reply=506)
        assert wrong_topic.projection_status == 'Uncategorized'
        print('PASS Telegram messages without a guessed business, a choice of staff, group triage and reply/topic isolation')
finally:
    from channel_identity_fixtures import cleanup
    if "fixture" in globals(): cleanup(fixture)
    frappe.destroy()
