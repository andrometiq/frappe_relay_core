"""Meta Facebook Messenger Platform channel."""
import re
from relay_core.channels.contract import ANY_FILE, MEGABYTE, Channel

AUDIO = ['audio/mpeg', 'audio/mp4', 'audio/aac', 'audio/wav']
PHOTOS = ['image/jpeg', 'image/png', 'image/gif']
VIDEOS = ['video/mp4']


def normalize_psid(value: str) -> str:
    """Normalize a Meta Page-Scoped User ID (PSID) to its canonical numeric string."""
    if not isinstance(value, str) or not value or len(value) > 200 or any(ord(c) < 32 for c in value):
        raise ValueError('Provide a numeric Messenger PSID')
    text = value.strip()
    if text.lower().startswith('psid:'):
        text = text[5:].strip()
    if not re.fullmatch(r'[0-9]{1,64}', text) or int(text) <= 0:
        raise ValueError('Provide a numeric Messenger PSID')
    return text


class Messenger(Channel):
    """Facebook Messenger Platform channel (Page-Scoped User IDs, 24h standard / 7d HUMAN_AGENT window)."""
    name = 'Messenger'
    label = 'Facebook Messenger'
    icon = 'message-square'
    transport = 'meta_messenger'
    adapter_ready = False
    configurable = False
    endpoint_kind = 'PSID'
    human_agent_window_days = 7
    quick_replies = True
    features = {
        'text': True, 'max_text_length': 2000, 'max_caption_length': None,
        'media': {'photo': PHOTOS, 'video': VIDEOS, 'audio': AUDIO, 'document': [ANY_FILE]},
        # Meta Messenger Platform attachment upload limit is 25 MB across media types.
        'max_media_bytes': {'photo': 25 * MEGABYTE, 'video': 25 * MEGABYTE, 'audio': 25 * MEGABYTE,
                            'document': 25 * MEGABYTE},
        'location': False, 'contacts': False, 'reply_quote': True, 'reactions': True, 'edits': False,
        'read_receipts': True, 'group_receipts': False,
        'templates': False, 'reply_window_hours': 24, 'bulk_campaigns': False, 'forms': False, 'voice_calls': False,
        'groups': False, 'topics': False, 'email_threading': False, 'ai_automation': True, 'saved_replies': True, 'polls': False,
        # Tappable answers, and message flows that start from a campaign.
        'choice_buttons': False, 'campaign_flows': False,
    }

    def normalize_endpoint(self, value: str) -> str:
        return normalize_psid(value)
