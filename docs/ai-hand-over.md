# Relay AI hand-over contract (v1)

Relay can give a whole chat to an agent runtime instead of answering it with Relay AI. Relay posts each new inbound customer message to the agent once. The agent answers through the Relay MCP.

## Setup

- Install frappe_tools and turn on Relay AI features (`enable_ai_features` in Relay Settings).
- In frappe_tools, create an AI Provider Account for the agent runtime (its Base URL and shared secret) and an AI Model on that account. A model is a conversation agent when the model and its account are enabled and the provider takes a hand-over.
- Create a Relay AI skill for the channel and business type, with that AI Model, Mode Automatic (Live). The agent's MCP login is a Relay user with the Relay AI Agent role.

Relay finds the skill the same way Relay AI does: the enabled skills of the message's channel for its business type, plus the channel's default skill, in name order. The first Live skill whose AI Model is a conversation agent takes the message. When no such skill applies, Relay AI answers as usual. A message with no business record goes to the channel's enabled default skill. While a message goes to an agent, the Relay automation (flows, channel steps, Relay AI) and email auto-reply rules do not reply to it.

## Request

- One background job per message on the `short` queue (job id `relay-ai-hand-over:<message_id>`), queued right after the message commits, calls frappe_tools `hand_over(<skill AI Model>, "relay", body)`. frappe_tools posts to `<Base URL>/relay` with `Content-Type: application/json`.
- `X-Hub-Signature-256: sha256=<hex HMAC-SHA256(secret, raw body)>` (same scheme as GitHub webhooks). The secret is the account's shared secret in frappe_tools.
- `X-Relay-Delivery: <message_id>`. Relay posts a message at most once: the job that takes the message keeps a claim for 2 days, and a retried or second job of that message does not post. The inbound drain queues the job again only when no job took the message. The agent can still dedupe on this header.
- Timeout 10 s. 2xx = accepted; redirects are not followed. On a timeout, connection error or non-2xx answer Relay writes one Error Log (`Relay AI hand-over failed`) and does not try again. Retries and chats left unanswered are the agent's job.
- The job checks the message again before it posts: a chat staff took over in the meantime is not sent.

## Body

```json
{
  "version": 1,
  "site": "relay.example.com",
  "message_id": "RELAY-MSG-0000123456",
  "chat": "RELAY-CON-0000001234",
  "contact": "RELAY-CON-0000001234",
  "contact_name": "Display name",
  "channel": "WhatsApp",
  "text": "message text, or Relay's voice transcript, or a caption",
  "transcript": "Relay's voice transcript, or empty",
  "transcript_status": "Pending | Completed | Failed | Unavailable, or empty",
  "message_type": "text | image | audio | video | document | sticker | location | ...",
  "has_media": true,
  "business": {"doctype": "Customer", "doctype_label": "Customer", "name": "CUST-0001"},
  "timestamp": "2026-11-25T10:50:52Z",
  "selection_id": "size-m",
  "selection_type": "button_reply | list_reply | template_button",
  "relay_channel": "RELAY-CH-0001",
  "media": {"id": "provider media id", "mime_type": "image/jpeg", "filename": "photo.jpg", "file_size": 12345},
  "caption": "caption of a picture, video or document, or empty",
  "sender_endpoint": "919876543210",
  "linked_user": {"name": "user@example.com", "full_name": "User Name"}
}
```

- `chat` is the Relay Contact id (`RELAY-CON-##########`), the same value as `contact`. Relay has no separate chat id: one chat is one Relay Contact. Pass it as `contact` to `reply_context`, `messages_list`, `chat_claim`, `chat_release` and `chat_mark_read`. `chat_send_text` does not take the chat: it takes `message` = the `message_id` of this body (a `RELAY-MSG-##########`) plus a unique `request_key`, and sends the reply to that message's contact and channel.
- Relay does not send a message of a chat staff took over: the Relay automation's rule (the contact's automation is paused, or the active episode ticket is held with AI off), except a pause made by an active MCP chat claim and a ticket held by the reply of a user with the Relay AI Agent role. A staff reply never opens a ticket. When a staff reply finds an active episode ticket, it holds that ticket. A staff reply alone does not stop the hand-over: the agent reads the recent messages and decides whether the staff conversation is still going on. The Relay automation instead treats a chat as taken over when, with no held or resumed episode ticket, the newest outgoing message that a person sent in the last 24 hours is from staff (not Administrator, not a Relay AI Agent user); automatic sends do not count. Such a message follows the staff path. If the hand-over check itself errors, the automation and email rule treat the message as Relay's and log `Relay AI hand-over check failed`.
- Relay does not send group chats (WhatsApp group, Telegram group, supergroup or channel), outgoing messages, imported history, system events, opt-out or opt-in keyword messages (STOP, START), or automatic email (auto-submitted or unauthenticated). Reactions and status updates are not new messages, so they are never sent. When Automation test contacts (`automation_test_contacts`) is set, Relay sends only the messages of those contacts.
- A voice note goes at once; Relay never waits for its own transcript. When Relay already has one, `transcript` holds it (and `text` too); else `transcript` is empty and the agent transcribes the audio itself.
- `contact_name` is empty when the display name is a phone number or contains an email address.
- The body carries what the agent would otherwise read with `messages_read_one` before it acts, so the agent does not need that read. `relay_channel` is the Relay Channel id. `media` is the media details Relay recorded (ids, `mime_type`, `filename`, `file_size`, `width`, `height`, `duration`, `voice`), or null when the message has no media. `sender_endpoint` is the sender as Relay recorded it (the same value as `messages_read_one` `sender_endpoint`: a WhatsApp number, a Telegram user id or an email address). `linked_user` is the User the site maps the verified sender to (the same value as `messages_read_one` `linked_user`), or null. Older agents ignore these fields; the other fields do not change.
- No secrets in the body. Media bytes are not sent. The agent sees a picture through the Relay MCP `messages_media_read` with the default format (an MCP image block), and reads a voice note's audio with `format: base64` (at most 3.75 MB).
- `selection_id` and `selection_type` are present only when the customer tapped a reply button, a list row or a template quick reply button. `selection_id` is the `id` the choice had in `chat_send_choices` (or the template button payload), and `text` is the choice title. Older messages without a stored type send `interactive`.
- The agent reads a document's text with the Relay MCP `messages_document_read`, which also returns the fields of a location or contact card message.
- `business` is the business record linked to this message (Relay links it on receipt), or null when the message has none.
- A number with a marketing opt-out (after STOP) still sends its later, non-keyword messages: the opt-out covers campaigns only, the same rule as the Relay automation.

## Replies

The agent replies, claims chats, adds staff notes and creates tickets through the Relay MCP (`/api/method/relay_core.mcp.endpoint`, logged in as the agent's Relay user). `reply_context` returns `taken_over` (true when staff took the chat over, by the rule above): the agent then sends nothing and releases the chat.

The agent's `chat_send_text` passes `message` (the newest customer message), `after_message` (the newest message it read) and a `request_key` unique to that reply. Relay keys a send by user and `request_key`, so a send repeated with the same key returns the first send, and a send after a newer message is refused with "Chat changed". When the agent cannot answer, it adds a staff note on the chat (`chat_comment_add`).

## Staff instruction (Reply with AI)

Staff can ask the agent to act in a chat with "Reply with AI" in the composer or in the ticket panel. Staff write a free-form instruction and attach files of any type. Relay saves the instruction as an internal note with `ai_instruction` set and keeps the files as private Files on that note. Relay then hands the chat to the agent once per note.

| Item | Behaviour |
| --- | --- |
| Shown when | AI features are on, the contact is allowed by Automation test contacts, the user can write, the chat's newest customer message has a Live conversation-agent skill, the chat is not a group, no person holds an MCP chat claim, and the channel is enabled. When the 24-hour window is closed, the text update template must also be set in Relay Settings. `messaging.reply_window` returns `ai_reply: true` then. `GET relay_core.ai_reply.availability(contact)` returns `{available, reason, window_open}`; the ticket panel shows `reason` on a disabled button. |
| Upload | `POST relay_core.ai_reply.upload(contact, filename, content_base64)` keeps one file (at most 10 MB) for the next request. Upload each file with its own call. A request takes any number of files; the dialog uploads 3 at a time. |
| Request | `POST relay_core.ai_reply.request(contact, body, request_key, files, business_doctype?, business_name?, ticket?)` saves the note with its uploaded files and queues the hand-over. A repeated `request_key` returns the same note and does not hand it over again. With `ticket`, the user must be able to edit the ticket and its first message must be in this chat. The note then takes the ticket's business record when none is given, and the ticket gets one comment "Asked the AI to reply" with the instruction and the file names. |
| Job | Job id `relay-ai-staff-instruction:<note>`, once per note. It does not check the staff takeover and it never changes the chat's pause. |
| Body | The body of the chat's newest customer message, plus `staff_instruction: {comment, body, author, author_name, created, files: [{file, file_name, content_type, size}], ticket}`. `ticket` is the ticket the request came from, else null. Use it as the `reference` of `chat_send_update_template`. |
| Files in the notes panel | `collaboration.comments` returns `ai_instruction` and `files` for each note. `GET relay_core.ai_reply.file(name, download?)` opens or downloads a note file after the note's read check. |
| Header | `X-Relay-Delivery: <note name>` (`RELAY-NOTE-##########`), so the agent can tell it from the customer message hand-over of the same `message_id`. |

`reply_context` returns the newest 10 instructions of the chat as `staff_instructions`, so later turns remember them. The agent sends their files with `chat_send_staff_file` while the window is open. When the window is closed it sends `chat_send_update_template`: the approved template that Relay Settings names for the file kind (text, document, image or video header), with the file in the header. Set the templates under **Reply with AI** in Relay Settings.

Each update template has exactly three body variables, in this order:

| Variable | Value |
| --- | --- |
| `{{1}}` | Customer name: `customer_name` when the agent passes it, else the Relay Contact display name, else the Frappe Contact name, else "Customer". |
| `{{2}}` | Reference: `reference` when the agent passes it, else the chat's newest ticket (`TKT-#####`). When the chat has no ticket, the tool refuses with "This chat has no ticket: pass reference"; the agent then passes the order, invoice or document number of the update, or creates a ticket with `tickets_create` first. |
| `{{3}}` | The update `text`. |

Relay replaces line breaks, tabs and repeated spaces in the three values with one space, because WhatsApp refuses them in template variables. Example: the templates `ticket_update_v1` (text), `ticket_update_pdf_v1` (document), `ticket_update_image_v1` (image) and `ticket_update_video_v1` (video) read "Hello {{1}}, Here is the resolution we have taken for your ticket #{{2}}: {{3}} ...".

## Draft for a ticket

The server can write a draft answer for a ticket. No screen uses these calls now. The AI only writes a text, and a person reads it and sends it. A draft does not use the hand-over, because the playbook of the agent sends what it writes. Relay makes one plain AI call without tools, as it does for the chat summaries; a Genie account gets it at `POST <Base URL>/provider`. The run has no way to send, and it writes no Relay document.

| Item | Behaviour |
| --- | --- |
| State | `GET relay_core.ticket_drafts.read(name)` returns `{available, reason, draft}`. `draft` is the user's own newest draft of the ticket, `{id, status, text, error, seconds}` with the status Writing, Ready or Failed, or null. |
| Start | `POST relay_core.ticket_drafts.start(name, draft, hint?)` returns the draft. `draft` is a key of 16 to 96 characters that the caller makes. The same key never asks twice, and while one draft is written no second one starts. The user must be able to edit the ticket. |
| Cancel | `POST relay_core.ticket_drafts.cancel(name, draft)` drops it. A text that comes later is thrown away. |
| Live update | `relay_changed` with `{kind: "ticket_draft", ticket}` to the user who asked. The caller then reads the state once. |
| Time | 90 seconds for the whole run, at most 60 for the AI. The draft stays 30 minutes in the cache. |
| What the AI gets | Subject, what is needed, facts without the mark "note", the newest 20 messages of this problem, the hint, the persona and the knowledge. While the chat has other open tickets, only messages that this ticket links. No internal notes, comments, summary, or other tickets. Emails and phone numbers are masked. |
| Needs | A Live conversation-agent skill for the chat, and an AI Model with input and output costs whose account answers single calls: the memory model of Relay Settings, or else the model of the skill. When it does not answer, the draft fails with a message and nothing is sent. |
