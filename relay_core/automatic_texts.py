"""Texts that the WhatsApp Business app of a customer writes by itself: its greeting and its away message.

Such a text answers nothing, so no flow, campaign or AI reacts to it; the chat still shows it. Two rules, and every other
text counts as written by a person:
1. It thanks for the contact or the message, and it also asks how to help or says that nobody is there; after thanks for
   the contact a promise to answer soon is enough. The app's own greeting and away message are of this kind.
2. It thanks only for the contact, and it came within SECONDS after a message of ours: nobody reads and types so fast.
A text with a word of the business itself, such as bill or balance, a text that quotes a message, a tap and a file are
always a person's."""
import re

import frappe

SECONDS = 15
LONGEST = 600
THANKS = r'(?:thank\s*you|thanks|thank\s+u)(?:\s+(?:so|very)\s+much)?\s+for\s+'
CONTACT = r'(?:contacting|messaging|reaching\s+(?:out|us)|getting\s+in\s+touch|writing\s+to|connecting\s+with)\b'
OPENING = re.compile(rf'{THANKS}(?:{CONTACT}|your\s+(?:message|interest|enquiry|inquiry)\b)', re.IGNORECASE)
HELP = re.compile(
    r'how\s+(?:can|may|could)\s+(?:we|i)\s+(?:help|assist|serve)|how\s+we\s+(?:can|may)\s+(?:help|assist|serve)'
    r"|(?:we\s+are|we're)\s+(?:currently\s+|presently\s+)?(?:unavailable|not\s+available|away|closed)", re.IGNORECASE)
PROMISE = re.compile(rf'{THANKS}{CONTACT}.*(?:get\s+back|respond|reply|revert)\b.*(?:soon|shortly|earliest)', re.IGNORECASE | re.DOTALL)
OWN_WORDS = re.compile(r'\b(?:balance|amount|bill|invoice|payment|paid|ledger|statement|account|difference|wrong|mistake|check|verify)', re.IGNORECASE)
ONLY_THANKS = re.compile(rf'\W*(?:(?:hi|hello|dear\s+\w+|greetings)\b\W*)?{THANKS}{CONTACT}[^,.!?\n\d]{{0,60}}[.!\s]*', re.IGNORECASE)


def is_greeting(text) -> bool:
    """The first rule, which needs only the text."""
    text = str(text or '').replace('\u2019', "'")
    return (len(text) <= LONGEST and not OWN_WORDS.search(text)
            and bool(OPENING.search(text) and HELP.search(text) or PROMISE.search(text)))


def is_automatic(message) -> bool:
    from relay_core.automation.provenance import context_of
    from relay_core.campaign_polls import as_object
    if message.direction != 'Incoming' or message.message_type not in ('', None, 'text') or not message.content:
        return False
    context = context_of(message)
    if (context.get('provider') != 'WhatsApp' or context.get('reply_to_message_id')
            or as_object(message.get('message_data')).get('selection_id')):
        return False
    return is_greeting(message.content) or (
        bool(ONLY_THANKS.fullmatch(message.content)) and not OWN_WORDS.search(message.content) and follows_ours(message))


def follows_ours(message) -> bool:
    at = frappe.utils.get_datetime(message.get('sent_at') or message.creation)
    return bool(frappe.db.exists('Relay Message', {'relay_contact': message.relay_contact, 'channel': message.channel,
        'direction': 'Outgoing', 'creation': ['between', [frappe.utils.add_to_date(at, seconds=-SECONDS), at]]}))
