"""Meta Instagram Messaging API channel."""
import re
from relay_core.channels.contract import MEGABYTE, Channel

AUDIO = ['audio/mpeg', 'audio/mp4', 'audio/aac', 'audio/wav']
PHOTOS = ['image/jpeg', 'image/png', 'image/gif']
VIDEOS = ['video/mp4']


def normalize_igsid(value: str) -> str:
    """Normalize a Meta Instagram-Scoped User ID (IGSID) to its canonical numeric string."""
    if not isinstance(value, str) or not value or len(value) > 200 or any(ord(c) < 32 for c in value):
        raise ValueError('Provide a numeric Instagram IGSID')
    text = value.strip()
    if text.lower().startswith('igsid:'):
        text = text[6:].strip()
    if not re.fullmatch(r'[0-9]{1,64}', text) or int(text) <= 0:
        raise ValueError('Provide a numeric Instagram IGSID')
    return text


class Instagram(Channel):
    """Instagram Messaging API channel (Instagram-Scoped User IDs, 24h standard / 7d HUMAN_AGENT window)."""
    name = 'Instagram'
    label = 'Instagram DM'
    icon = 'instagram'
    transport = 'meta_instagram'
    adapter_ready = False
    configurable = False
    endpoint_kind = 'IGSID'
    human_agent_window_days = 7
    story_replies = True
    icebreakers = True
    features = {
        'text': True, 'max_text_length': 1000, 'max_caption_length': None,
        'media': {'photo': PHOTOS, 'video': VIDEOS, 'audio': AUDIO},
        # Meta Instagram Messaging upload limits: 8 MB photo, 25 MB video/audio.
        'max_media_bytes': {'photo': 8 * MEGABYTE, 'video': 25 * MEGABYTE, 'audio': 25 * MEGABYTE},
        'location': False, 'contacts': False, 'reply_quote': True, 'reactions': True, 'edits': False,
        'read_receipts': True, 'group_receipts': False,
        'templates': False, 'reply_window_hours': 24, 'bulk_campaigns': False, 'forms': False, 'voice_calls': False,
        'groups': False, 'topics': False, 'email_threading': False, 'ai_automation': True, 'saved_replies': True, 'polls': False,
        # Tappable answers, and message flows that start from a campaign.
        'choice_buttons': False, 'campaign_flows': False,
    }

    def normalize_endpoint(self, value: str) -> str:
        return normalize_igsid(value)
