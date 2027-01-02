"""What a channel can do and how an agent writes on it, in words, from the channel registry. A new channel needs no new tool."""
from relay_core.channels import CHANNELS
from relay_core.channels.contract import MEGABYTE

FILE_MB = 5  # A file travels as base64 in one MCP request of at most 7 MB.


def capabilities(channel_type) -> dict | None:
    """The registry features an agent needs, or None for a type this version does not know."""
    if channel_type not in CHANNELS:
        return None
    features = CHANNELS[channel_type].features
    limits = features['max_media_bytes'] or {}
    return {'text_characters': features['max_text_length'],
            'files_mb': {'image' if kind == 'photo' else kind: min(FILE_MB, round(limits.get(kind, FILE_MB * MEGABYTE) / MEGABYTE, 1))
                         for kind in features['media'] if kind != 'sticker'},
            'tap_buttons': features['choice_buttons'],
            **{name: features[name] for name in ('templates', 'reply_window_hours', 'bulk_campaigns', 'reactions', 'location',
                                                 'contacts', 'groups', 'topics', 'reply_quote', 'email_threading')}}


def rules(channel_type) -> list[str]:
    """The rules of the channel as sentences."""
    can = capabilities(channel_type)
    if not can:
        return []
    return [*window_rules(can),
            'Tap buttons and lists: chat_send_choices.' if can['tap_buttons'] else
            'No tap buttons: ask with chat_send_text and number the options.',
            *(['chat_send_text and chat_send_file answer in the same email thread; chat_send_email sets the subject and cc. '
               'A file needs a caption: it is the text of the mail.']
              if can['email_threading'] else []),
            *([] if can['bulk_campaigns'] else ['No bulk campaigns.'])]


def window_rules(can) -> list[str]:
    hours = can['reply_window_hours']
    if not hours:
        return ['No time limit: free text and files go out at any time to a person who has a chat here.']
    later = ('only an approved template (chat_send_template) gets through; a template also starts a chat.' if can['templates']
             else 'nothing can be sent until the customer writes again.')
    return [f'Free text, files and buttons go out only within {hours} hours of the customer\'s last message. After that {later}']


def reply_rules(channel_type) -> dict | None:
    can = capabilities(channel_type)
    return can and {'channel': channel_type, **can, 'rules': rules(channel_type)}


def send_tools(channel_type, is_open) -> list[str]:
    """The tools that reach the customer in this chat now."""
    can = capabilities(channel_type)
    if not can:
        return []
    if not is_open:
        return ['chat_send_template'] if can['templates'] else []
    return ['chat_send_text', 'chat_send_file', *(['chat_send_choices'] if can['tap_buttons'] else []),
            *(['chat_send_email'] if can['email_threading'] else [])]
