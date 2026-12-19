"""Install Relay v3 composite database indexes and clean stale grouping indexes."""


def execute():
    from relay_core import business_groups, relay_chats, timeline
    from relay_core.relay_core.doctype.relay_message import relay_message

    relay_message.install_indexes()
    timeline.install_indexes()
    relay_chats.install_index()
    business_groups.install_all_indexes()
