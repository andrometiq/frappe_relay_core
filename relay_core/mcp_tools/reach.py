"""On which channels a person can be reached now."""
import frappe

from relay_core.mcp_tools.channel_rules import capabilities, send_tools


def endpoints_of(contact) -> list[dict]:
    """The addresses of a readable chat on the channels the user may read."""
    rows = frappe.get_all('Relay Contact Endpoint', filters={'relay_contact': contact}, fields=['channel', 'endpoint', 'verified'],
                          limit_page_length=100)
    types = channel_types({row.channel for row in rows})
    return [{'channel': row.channel, 'type': types[row.channel], 'address': row.endpoint, 'verified': bool(row.verified)}
            for row in rows if row.channel in types]


def channel_types(names) -> dict:
    """{channel name: WhatsApp, Telegram, ...} of the channels the user may read."""
    return {row.name: row.channel for row in frappe.get_list('Relay Channel', filters={'name': ['in', list(names)]},
                                                             fields=['name', 'channel'], limit_page_length=0)} if names else {}


def reachable(contact) -> list[dict]:
    """Each verified address with the customer's last message there and the tools that get through now."""
    return [{**{key: row[key] for key in ('channel', 'type', 'address')}, **state(contact, row)}
            for row in endpoints_of(contact) if row['verified']][:10]


def state(contact, row) -> dict:
    from relay_core.service_window import status
    from relay_core.timeline import page_query
    can = capabilities(row['type'])
    filters = {'relay_contact': contact, 'channel': row['channel'], 'sender_endpoint': row['address'], 'direction': 'Incoming'}
    last = next(iter(page_query(['name'], filters, 1).run(as_dict=True)), None)
    is_open = bool(last and can and (not can['reply_window_hours'] or status(contact, row['channel'], row['address'])['open']))
    send_with = send_tools(row['type'], is_open)
    if not last and can and can['email_threading']:
        send_with = ['chat_send_email']  # A new email needs no earlier one.
    return {'message': last and last['name'], 'send_with': send_with}
