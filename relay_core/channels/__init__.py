"""Channel registry: the one place that maps a channel name to its features."""
from relay_core.channels.contract import Channel
from relay_core.channels.email import Email
from relay_core.channels.instagram import Instagram
from relay_core.channels.messenger import Messenger
from relay_core.channels.telegram import Telegram
from relay_core.channels.whatsapp import WhatsApp

CHANNELS = {item.name: item() for item in (WhatsApp, Telegram, Email, Messenger, Instagram)}
SUPPORTED_CHANNELS = ('WhatsApp', 'Email', 'Telegram', 'Messenger', 'Instagram')


def channel(name: str) -> Channel:
    if name not in CHANNELS:
        raise ValueError(f'Unknown channel: {name}')
    return CHANNELS[name]


def enabled() -> list[Channel]:
    """The always-on channels, plus any channel once the Hub links an enabled account to this site."""
    from relay_core.settings import ENABLED_CHANNELS
    on = set(ENABLED_CHANNELS) | linked()
    return [item for name, item in CHANNELS.items() if name in on]


def linked() -> set[str]:
    import frappe
    from relay_core.settings import value
    return set(frappe.get_all('Relay Channel', pluck='channel', distinct=True, filters={
        'enabled': 1, 'account': value('relay_hub_account') or '', 'channel': ['in', list(CHANNELS)]}))


def catalog(accounts_by_medium: dict[str, list[dict]] | None = None,
            features_by_medium: dict[str, dict] | None = None) -> list[dict]:
    """All supported channels in canonical order with live connection status, accounts, transport and features."""
    if accounts_by_medium is None:
        from relay_core.hub_channels import site_channels_by_medium
        accounts_by_medium = site_channels_by_medium()
    provided_features = features_by_medium or {}
    entries = []
    for name in SUPPORTED_CHANNELS:
        ch = CHANNELS[name]
        accounts = list(accounts_by_medium.get(name) or [])
        if name in provided_features:
            feats = provided_features[name]
        elif ch.account_flags and not accounts:
            feats = ch.get_features({})
        else:
            feats = ch.get_features()
        entries.append({
            'name': ch.name,
            'label': ch.label or ch.name,
            'icon': ch.icon,
            'connected': bool(accounts),
            'account_count': len(accounts),
            'accounts': accounts,
            'configurable': bool(ch.configurable),
            'adapter_ready': bool(ch.adapter_ready),
            'transport': ch.transport,
            'features': feats,
        })
    return entries
