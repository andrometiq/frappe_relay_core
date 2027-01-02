"""Channel-wise messaging and conversation metrics in bounded batched SQL queries (zero N+1)."""
import datetime

import frappe
from relay_core.channels import CHANNELS, SUPPORTED_CHANNELS
from relay_core.permissions import message_query, require_access
from relay_core.relay_chats import query as chat_query
from relay_core.settings import value as settings_value
from relay_core.timeline import timeline_sql

DEFAULT_DAYS = 30
MIN_DAYS = 1
MAX_DAYS = 365
MAX_CUSTOM_DAYS = 366


def _parse_days(days) -> int:
    if days is None or days == '':
        return DEFAULT_DAYS
    if isinstance(days, bool):
        frappe.throw('Invalid days parameter')
    try:
        parsed = int(str(days).strip())
    except (TypeError, ValueError):
        frappe.throw('Invalid days parameter')
    return max(MIN_DAYS, min(MAX_DAYS, parsed))


def _parse_date(value) -> datetime.date:
    if isinstance(value, datetime.datetime):
        return value.date()
    if isinstance(value, datetime.date):
        return value
    if not isinstance(value, str) or len(value.strip()) != 10:
        frappe.throw('Invalid date format; expected YYYY-MM-DD')
    try:
        return datetime.date.fromisoformat(value.strip())
    except ValueError:
        frappe.throw('Invalid date format; expected YYYY-MM-DD')


def resolve_date_range(days=DEFAULT_DAYS, from_date=None, to_date=None):
    """Resolve (effective_days, from_d, to_d, start_dt, end_dt) with inclusive dates and exclusive end timestamp."""
    clamped_days = _parse_days(days)
    today = frappe.utils.getdate(frappe.utils.today())
    has_from = from_date not in (None, '')
    has_to = to_date not in (None, '')

    if not has_from and not has_to:
        to_d = today
        from_d = today - datetime.timedelta(days=clamped_days - 1)
        effective_days = clamped_days
    elif has_from and not has_to:
        from_d = _parse_date(from_date)
        to_d = today
        if from_d > to_d:
            frappe.throw('from_date must be on or before to_date')
        effective_days = (to_d - from_d).days + 1
    elif not has_from and has_to:
        to_d = _parse_date(to_date)
        from_d = to_d - datetime.timedelta(days=clamped_days - 1)
        effective_days = clamped_days
    else:
        from_d = _parse_date(from_date)
        to_d = _parse_date(to_date)
        if from_d > to_d:
            frappe.throw('from_date must be on or before to_date')
        effective_days = (to_d - from_d).days + 1

    if effective_days > MAX_CUSTOM_DAYS:
        frappe.throw(f'Date range cannot exceed {MAX_CUSTOM_DAYS} days')

    start_dt = datetime.datetime.combine(from_d, datetime.time.min)
    end_dt = datetime.datetime.combine(to_d + datetime.timedelta(days=1), datetime.time.min)
    return effective_days, from_d, to_d, start_dt, end_dt


def _hub_account() -> str:
    if hasattr(frappe, 'get_cached_doc') and getattr(getattr(frappe, 'local', None), 'db', None) is not None:
        try:
            doc = frappe.get_cached_doc('Relay Settings')
            account = doc.get('hub_account')
            if account:
                return account
        except Exception:
            pass
    return settings_value('relay_hub_account') or ''


def _reply_rate(received: int, replied: int) -> float | None:
    if received <= 0:
        return None
    return round(min(100.0, (replied / received) * 100.0), 1)


@frappe.whitelist(methods=['GET'])
def summary(days=DEFAULT_DAYS, from_date=None, to_date=None):
    """Channel-wise message volume, reply rates, active/unread chats, and unreplied counts.

    Runs at most 3 core grouped SQL queries (channels, messages in range, chats joined to last_message via PRIMARY).
    """
    require_access()
    effective_days, from_d, to_d, start_dt, end_dt = resolve_date_range(days, from_date, to_date)

    # Query 1: All readable Relay Channels -> channel-doc-to-medium map + connected account counts per medium.
    hub_account = _hub_account()
    ch_rows = frappe.get_list(
        'Relay Channel',
        fields=['name', 'channel', 'account', 'enabled'],
        order_by='',
        limit_page_length=0,
    )
    channel_to_medium: dict[str, str] = {}
    accounts_by_medium: dict[str, int] = {}
    for row in ch_rows:
        medium = row.get('channel') or ''
        channel_to_medium[row.get('name')] = medium
        if row.get('enabled') and (row.get('account') or '') == hub_account:
            accounts_by_medium[medium] = accounts_by_medium.get(medium, 0) + 1

    # Query 2: Message counts in date range grouped by channel and direction.
    time_col = timeline_sql('`tabRelay Message`')
    msg_cond = message_query()
    perm_sql = f' AND ({msg_cond})' if msg_cond else ''
    msg_rows = frappe.db.sql(
        f"""SELECT `tabRelay Message`.channel, `tabRelay Message`.direction, COUNT(*) AS cnt
        FROM `tabRelay Message`
        WHERE {time_col} >= %(start)s AND {time_col} < %(end)s
          AND COALESCE(`tabRelay Message`.legacy_triage, 0) = 0{perm_sql}
        GROUP BY `tabRelay Message`.channel, `tabRelay Message`.direction""",
        {'start': start_dt, 'end': end_dt},
        as_dict=True,
    )
    received_by_medium: dict[str, int] = {}
    replied_by_medium: dict[str, int] = {}
    for row in msg_rows:
        medium = channel_to_medium.get(row.get('channel'), row.get('channel') or '')
        count = int(row.get('cnt') or 0)
        direction = row.get('direction')
        if direction == 'Incoming':
            received_by_medium[medium] = received_by_medium.get(medium, 0) + count
        elif direction == 'Outgoing':
            replied_by_medium[medium] = replied_by_medium.get(medium, 0) + count

    # Query 3: Active chat, unread chat, and unreplied counts via eq_ref PRIMARY join on last_message.
    chat_cond = chat_query()
    chat_where = f'WHERE {chat_cond}' if chat_cond else ''
    chat_rows = frappe.db.sql(
        f"""SELECT `tabRelay Chat`.last_channel,
               COUNT(*) AS open_chats,
               SUM(CASE WHEN `tabRelay Chat`.is_unread = 1 THEN 1 ELSE 0 END) AS unread_chats,
               SUM(CASE WHEN m.direction = 'Incoming' THEN 1 ELSE 0 END) AS unreplied
        FROM `tabRelay Chat`
        LEFT JOIN `tabRelay Message` m ON m.name = `tabRelay Chat`.last_message
        {chat_where}
        GROUP BY `tabRelay Chat`.last_channel""",
        as_dict=True,
    )
    open_chats_by_medium: dict[str, int] = {}
    unread_chats_by_medium: dict[str, int] = {}
    unreplied_by_medium: dict[str, int] = {}
    for row in chat_rows:
        medium = channel_to_medium.get(row.get('last_channel'), row.get('last_channel') or '')
        open_chats_by_medium[medium] = open_chats_by_medium.get(medium, 0) + int(row.get('open_chats') or 0)
        unread_chats_by_medium[medium] = unread_chats_by_medium.get(medium, 0) + int(row.get('unread_chats') or 0)
        unreplied_by_medium[medium] = unreplied_by_medium.get(medium, 0) + int(row.get('unreplied') or 0)

    channels_out = []
    for name in SUPPORTED_CHANNELS:
        ch = CHANNELS[name]
        accounts = accounts_by_medium.get(name, 0)
        received = received_by_medium.get(name, 0)
        replied = replied_by_medium.get(name, 0)
        unreplied = unreplied_by_medium.get(name, 0)
        open_chats = open_chats_by_medium.get(name, 0)
        unread_chats = unread_chats_by_medium.get(name, 0)
        channels_out.append({
            'channel': ch.name,
            'label': ch.label or ch.name,
            'connected': accounts > 0,
            'accounts': accounts,
            'received': received,
            'replied': replied,
            'unreplied': unreplied,
            'open_chats': open_chats,
            'unread_chats': unread_chats,
            'reply_rate': _reply_rate(received, replied),
        })

    return {
        'days': effective_days,
        'from_date': from_d.isoformat(),
        'to_date': to_d.isoformat(),
        'totals': {
            'received': sum(row['received'] for row in channels_out),
            'replied': sum(row['replied'] for row in channels_out),
            'unreplied': sum(row['unreplied'] for row in channels_out),
            'open_chats': sum(row['open_chats'] for row in channels_out),
            'unread_chats': sum(row['unread_chats'] for row in channels_out),
            'connected_channels': sum(1 for row in channels_out if row['connected']),
        },
        'channels': channels_out,
    }
