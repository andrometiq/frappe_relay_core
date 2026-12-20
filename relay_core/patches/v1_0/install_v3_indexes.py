"""Install Relay v3 composite database indexes and clean stale grouping indexes."""


def execute():
    from relay_core import business_groups, permissions, relay_chats, tickets, timeline
    from relay_core.relay_core.doctype.relay_message import relay_message

    relay_message.install_indexes()
    timeline.install_indexes()
    relay_chats.install_index()
    tickets.install_indexes()
    permissions.install_core_indexes()
    business_groups.install_all_indexes()
