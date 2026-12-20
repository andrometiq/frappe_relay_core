"""Install the Relay v3 core, ticket, timeline, message, and chat composite indexes."""


def execute():
    from relay_core.patches.v1_0.install_v3_indexes import execute as install_all

    install_all()
