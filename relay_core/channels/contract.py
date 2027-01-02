"""Channel contract: shared code asks a channel what it supports instead of comparing names."""

FEATURES = (
    'text', 'max_text_length', 'max_caption_length', 'media', 'max_media_bytes', 'location', 'contacts',
    'reply_quote', 'reactions', 'edits',
    'read_receipts', 'group_receipts',
    'templates', 'reply_window_hours', 'bulk_campaigns', 'forms', 'voice_calls',
    'groups', 'topics', 'email_threading', 'ai_automation', 'saved_replies', 'polls',
    'choice_buttons', 'campaign_flows',
)
ANY_FILE = '*/*'
MEGABYTE = 1024 * 1024


class Channel:
    """One messaging channel and its fixed feature list."""
    name: str = ''
    label: str = ''
    icon: str = ''
    transport: str = ''
    adapter_ready: bool = True
    configurable: bool = True
    endpoint_kind: str = ''
    human_agent_window_days: int | None = None
    features: dict = {}
    # Features that also need the Hub account flag of the same value, such as 'forms': 'flows'.
    account_flags: dict = {}

    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)
        if set(cls.features) != set(FEATURES):
            raise TypeError(f'{cls.name} must declare exactly the contract features')
        if not cls.label:
            cls.label = cls.name

    def normalize_endpoint(self, value: str) -> str:
        """Normalize a recipient/sender endpoint for this channel."""
        from relay_core.identity import normalize
        return normalize(self.name, value)

    def get_account_flags(self) -> dict:
        """Hub capability flags of the configured account."""
        raise NotImplementedError(f'{self.name} declares account flags but cannot read them')

    def get_features(self, flags: dict | None = None) -> dict:
        """Fixed features with account-gated ones switched off when the Hub flag is off."""
        if not self.account_flags:
            return dict(self.features)
        if flags is None:
            flags = self.get_account_flags()
        gated = {feature: bool(self.features[feature] and flags.get(flag)) for feature, flag in self.account_flags.items()}
        return {**self.features, **gated}

    def supports(self, feature: str, flags: dict | None = None) -> bool:
        if feature not in FEATURES:
            raise ValueError(f'Unknown channel feature: {feature}')
        return bool(self.get_features(flags)[feature])
