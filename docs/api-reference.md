# Core API and MCP reference

Paths below are Frappe methods. Ordinary methods return a Frappe `message`
envelope. The MCP endpoint returns JSON-RPC directly; the sticker route returns
binary bytes. See [authentication](authentication.md) before calling any route.

## Conversation methods

| Method | HTTP | Arguments | Result |
| --- | --- | --- | --- |
| `relay_core.api.contacts` | GET | `query='', before=None, after=None, limit=50` | `items, previous, next` |
| `relay_core.api.messages` | GET/POST | `contact, before=None, after=None, channel=None, limit=50` (at most 200), `with_total=0` | `items, has_more, first, last`, and `total` with `with_total=1` |
| `relay_core.api.channel_settings` | GET/POST | `name` | Channel name/provider/account/enabled only |
| `relay_core.api.update_channel` | POST | `name, account, enabled=0` | Updated channel summary; System Manager |
| `relay_core.messaging.send` | POST | `message, kind, data, request_key` | `action, status, message` |
| `relay_core.messaging.sticker` | GET | `message` | Authenticated sticker bytes |

Prefix each method with `/api/method/`. Contact pages cap at 50; message pages cap
at 100. Use either `before` or `after`, not both. Relay record references use
their full sequential names, for example `RELAY-CON-0000000001`.

Contact search uses bound database subsequence matching on display name and
record name. It does not load all records into the browser or implement typo
correction.

The typed-send `kind` is `text`, `sticker`, `reaction`, `location`, or
`contact`. Extra top-level content keys and caller-supplied routing overrides are
rejected. Nested contact-card data is normalized to supported fields.
See [message examples and statuses](messaging.md).

## WhatsApp queue and administration

| Method | Arguments |
| --- | --- |
| `relay_core.whatsapp.send` | `message` |
| `relay_core.whatsapp.enqueue` | `messages`, 1–50 items |
| `relay_core.whatsapp.execute` | `operation, arguments=None, contact=None, business_doctype=None, business_name=None` |
| `relay_core.whatsapp.deliveries` | `after='', cancel_id=None` |
| `relay_core.whatsapp.business_contacts` | `doctype, name, after=None` |
| `relay_core.whatsapp.conversation` | `contact, business_doctype, business_name, after=None, before=None` |

These methods are POST, except `business_contacts` also accepts GET.
The business-contact list supports several Contacts for one business record.

Each queue item has `key`, `operation`, `arguments`, and the business record
and Contact required by that operation. Core resolves direct-message telephone
numbers from the Contact. Reuse queue keys after uncertain admission.

```json
{
  "messages": [{
    "key": "example-order-ack-001",
    "operation": "messages.send",
    "arguments": {"body": "Your request has been received."},
    "contact": "<Contact name>",
    "business_doctype": "Customer",
    "business_name": "<Customer name>"
  }]
}
```

This example requires an enabled Customer Relay Contact Type and permission to
both records. Group administration and account-wide delivery management require
manager access. Provider operation details belong in
[Hub's reference](https://github.com/andrometiq/relay_hub/tree/develop/docs).

## Send to a phone number

These POST methods send one WhatsApp message to a phone number through the same action journal as the inbox. The message shows in the contact timeline. Use the number with its country code.

| Method | Arguments |
| --- | --- |
| `relay_core.messaging_api.send_text` | `number, body, key=None, business_doctype=None, business_name=None` |
| `relay_core.messaging_api.send_media` | `number, media_url, media_type, caption=None, filename=None, key=None, business_doctype=None, business_name=None` |
| `relay_core.messaging_api.send_template` | `number, template, language, params=None, header_media_url=None, key=None, business_doctype=None, business_name=None` |
| `relay_core.messaging_api.send_messages` | `items`, 1–100 objects of `{type: text \| media \| template, number, ...}` |
| `relay_core.messaging_api.send_status` (GET) | `batch` from `send_messages` |

- `send_text`, `send_media` and `send_template` send at once and return `action, status, message, number, contact, key`.
- `send_messages` checks each item at once (access, number, reply window and template values) and returns `batch` and `results`, one per item. An accepted item has `index`, `ok: true`, `status: Pending`, `number`, `contact` and `key`. A refused item has `index`, `ok: false` and `error`. A refused item does not stop the others. The accepted items go to one background job on the long queue. `batch` is empty when no item is accepted.
- `send_status` returns `results` for the accepted items of your batch, for 24 hours. Each result has `index`, `key` and `status`: `Pending` before the job sends it, `Failed` with an `error`, or the send status (`Dispatching`, `Queued`, `Submitted`, `Uncertain` or `Rejected`) with `action` and `message`. Only the user who sent the batch can read it.
- A repeat with the same `key` is the same message. Without `key`, the key comes from the number, the content and the current 10-minute period. A double click is sent once, and the same content later is sent again. Give a `key` to make a retry safe after 10 minutes.
- A retry of the same `send_messages` request gets the same `batch` and does not queue a second job. Each item's key makes a rerun of the job safe.
- Text and media go only inside the 24-hour reply window. Outside it, the send fails with "Outside the 24-hour reply window". Use a template.
- `media_type` is `image`, `video`, `audio` or `document`. `media_url` must be an HTTPS link. Only a document takes `filename`.
- `params` is an object of named values (or field keys such as `button:0`), or a list of every value in template order. `header_media_url` fills an image, video or document header.
- The number must be the main mobile number of a verified Contact that you can access. Without `business_doctype` and `business_name`, the send uses the Contact's primary (or only) business record.
- An unknown number gets a new Contact linked to `business_doctype` and `business_name`. Only a Relay Communication Manager can do this.

```json
{"number": "+919876543210", "template": "order_ready", "language": "en", "params": ["SO-25"], "key": "so-25-ready"}
```

## Campaigns from rows

These POST methods create a bulk WhatsApp campaign from JSON rows instead of a sheet. They require write access on Relay Campaign (Relay Communication Manager). The rows go through the same checks and send job as sheet rows.

| Method | Arguments |
| --- | --- |
| `relay_core.bulk_campaigns.create_with_rows` | `title, rows, message=None, template_name=None, language=None, mapping=None, start=0, channel=None, reply_window_hours=72, flow=None, buttons=None` |
| `relay_core.bulk_campaigns.append_rows` | `name, rows`; only for a Draft campaign made with rows |
| `relay_core.bulk_campaigns.read` (GET) | `name, after=None, status=None` |

- `rows` is a list of 1–5000 objects of column name to value. Use `append_rows` for more rows, up to 100,000 for each campaign.
- Give `template_name` and `language` for an approved template, or `message` for text or media, for example `{"kind": "photo", "caption": "Hi {{name}}"}`.
- Without `mapping`, columns match by name as for a sheet: `phone` (or `mobile`, `number`), the template value names, `media_url` for a media message, and `header_media` (or `image url`) for a template media header. Positional template values take the other columns in order.
- A row with an invalid number, a missing value, a link that is not HTTPS, a number that is already in the campaign, or an opted-out number is Skipped with the reason.
- Over MCP a request holds at most 1 MiB, so send a long list in more calls.
- `flow` and `buttons` make it a [message flow campaign](bulk-campaigns.md#message-flow-campaigns), for example `{"Yes": "confirmed", "No": "reason", "Stop": "STOP"}`. Every quick reply button of the template needs a step or `STOP`.
- `start=1` starts sending after the rows are added. Otherwise start it with `relay_core.bulk_campaigns.control` and `action=start`.

```json
{"title": "October offer", "template_name": "winter_offer", "language": "en", "start": 1,
 "rows": [{"phone": "+919876543210", "customer_name": "Asha", "header_media": "https://cdn.example/asha.jpg"}]}
```

Message flow campaigns also have these methods. They need a Relay Communication Manager and **Enable flows**.

| Method | Arguments |
| --- | --- |
| `relay_core.campaign_flows.choices` (GET) | `name`: the flows this campaign can use, with steps and suggested buttons |
| `relay_core.campaign_flows.configure` | `name, flow, buttons=None`; only for a Draft campaign. Without `buttons` they lead where the flow says; an empty `flow` only sends |
| `relay_core.campaign_flows.for_template` (GET) | `channel, template_name, language`: the template, its flows with the usual one first, and the values of a new flow |
| `relay_core.campaign_flows.turn_on` | `name, values, flow=None, remove_unused=0`: save, publish and turn on the flow, and use it for this Draft campaign. Refused: nothing is saved |
| `relay_core.flows.service.turn_on` | `values, name=None, remove_unused=0`: the same without a campaign; returns `saved`, `on`, `errors`, `flow` |
| `relay_core.campaign_drafts.change` | `name, title=None, template_name=None, language=None, message=None, reply_window_hours=None, poll=None`; only for a Draft campaign, also without a flow. `poll=1` makes it a poll, `poll=0` a message without one |
| `relay_core.campaign_drafts.set_rows` | `name, rows, mapping=None`: replace the customers of a Draft campaign |
| `relay_core.campaign_attention.people` (GET) | `name, group=None, after=0`: who needs somebody, by reason |
| `relay_core.campaign_attention.done` | `name, row, done=1`; `done=0` takes it back |
| `relay_core.campaign_attention.make_ticket` | `name, row, subject=None`: a ticket with this person's answers; a second call returns the same ticket |
| `relay_core.campaign_again.send` | `name, expected, row=None, sure=0`: send the message again to one person or to all failed ones |
| `relay_core.campaign_flows.control` | `name, action`: `pause`, `resume` or `close` |
| `relay_core.campaign_flow_report.report` (GET) | `name, outcome=None, variable=None, answer=None, query='', after=0, late=0`: 50 people a page; `late=1`: only late answers |
| `relay_core.campaign_flow_report.download` (GET) | the same filters; an Excel file |
| `relay_core.campaign_flow_report.document` (GET) | `name, row`: the file that went to the person of a sheet row |
| `relay_core.flows.trial.run` | `nodes, settings=None, moves='[]', row=None, texts=None`: play a flow without sending |
| `relay_core.flows.service.defaults` (GET) | `execution_user`, `channel`, `campaign_channel` for a new flow; empty when there is no single choice |
| `relay_core.flows.examples.directory`, `read` (GET), `add` | the ready examples; `add` saves one as a draft that is off |

## MCP

POST `/api/method/relay_core.mcp.endpoint`. Supported protocol methods:
`initialize`, `notifications/initialized`, `ping`, `tools/list`,
and `tools/call`.

Initialize:

```json
{
  "jsonrpc": "2.0",
  "id": 1,
  "method": "initialize",
  "params": {
    "protocolVersion": "2025-06-18",
    "capabilities": {},
    "clientInfo": {"name": "relay-example", "version": "1"}
  }
}
```

Discover the exact argument schemas:

```json
{"jsonrpc":"2.0","id":2,"method":"tools/list","params":{}}
```

Call a typed reply:

```json
{
  "jsonrpc": "2.0",
  "id": 3,
  "method": "tools/call",
  "params": {
    "name": "relay.messaging.send",
    "arguments": {
      "message": "RELAY-MSG-0000000001",
      "kind": "text",
      "data": {"text": "We received your request."},
      "request_key": "test-reply-001"
    }
  }
}
```

| Tools | Purpose |
| --- | --- |
| `relay.messaging.send` | Typed reply/reaction bound to a readable source message |
| `relay.messages.send`, `relay.messages.bulk` | Durable WhatsApp queue admission |
| `relay.whatsapp.execute`, `relay.deliveries.list` | WhatsApp operations and delivery management |
| `relay.whatsapp.send_text`, `relay.whatsapp.send_media`, `relay.whatsapp.send_template`, `relay.whatsapp.send_messages`, `relay.whatsapp.send_status` | [Send to a phone number](#send-to-a-phone-number) |
| `relay.campaigns.create`, `relay.campaigns.append`, `relay.campaigns.read` | [Campaigns from rows](#campaigns-from-rows); manager only |
| `relay.telegram.send`, `relay.telegram.groups`, `relay.telegram.execute` | Verified Telegram sends and manager group operations |
| `relay.email.send` | Account-level email send with CC/BCC; does not yet enforce Contact recipient lookup |
| `relay.contacts.list`, `relay.conversation.read` | Business-contact lookup and WhatsApp history |
| `relay.tickets.create`, `relay.tickets.read`, `relay.tickets.update_status` | Ticket creation/read/status; status updates do not send notifications |
| `relay.automation.enqueue`, `relay.automation.runs`, `relay.automation.takeover` | Configured automation and human control |
| `relay.flows.providers`, `relay.flows.references`, `relay.flows.actions` | Discover AI Models and permission-safe workflow inputs |
| `relay.flows.generate`, `relay.flows.validate`, `relay.flows.save` | Generate, dry-validate, and persist an AI-authored disabled draft |
| `relay.flows.publish`, `relay.flows.set_enabled` | Publish an immutable workflow version, then explicitly activate or disable it |
| `relay.flows.list`, `relay.flows.read`, `relay.flows.runs`, `relay.flows.cancel` | Inspect definitions and permission-checked executions |

Relay includes a read-only workflow viewer for definitions and execution history,
but no frontend editor. An MCP client discovers
the installed action schemas and valid runtime references, generates or authors
a bounded draft, validates it without a write, saves it disabled, publishes an
immutable version, and activates it explicitly. Generation never publishes,
enables, or executes a workflow.

`relay.telegram.execute` is an alias for the group-operation facade, not arbitrary
Telegram API execution. MCP preserves Core's role/document checks; it cannot call
arbitrary Python functions.

For contacts linked to multiple businesses, creation requests must carry the
active `business_doctype` and `business_name`: top-level arguments for
`relay_core.collaboration.add` and `relay_core.cases.create_manual`, and fields
inside `values` for `relay_core.topics.save`. Message references must belong to
that same business. A note reply can inherit its authorized parent's business
when no explicit pair is supplied. Unreferenced notes, manual cases and empty
topics require the active pair; the server never chooses among shared businesses.

## AI service health

`GET relay_core.ai.remote.site.health` returns the bench AI service status for the current site: heartbeat, this site's stream backlog and in-flight requests. It requires write access to Relay Settings. See [Bench AI service](ai-service.md#check-the-service).

## Errors and limits

Unknown methods, extra arguments, invalid references, and permission failures
are rejected. MCP returns sanitized JSON-RPC errors; callers must inspect
`error` or tool error results rather than rely on HTTP status alone.
Core MCP request bodies cap at 1 MiB; supported group-photo MCP calls allow up to
7 MiB to carry bounded base64 content. These are MCP-specific limits, not a
blanket limit for every whitelisted REST method. Sticker bytes cap at 2 MiB;
signed callback bodies have their own 2 MiB limit.

A remote error or timeout may happen after provider acceptance. Follow the
[retry contract](messaging.md#retry-safely); do not turn every error into a fresh send.

## Site connection settings

| Method | Route | Access |
| --- | --- | --- |
| GET | `/api/method/relay_core.settings.connection` | Relay user/manager or System Manager |
| POST | `/api/method/relay_core.settings.save_connection` | System Manager only; session CSRF required |

Read returns `url`, `account`, `token_configured`, `callback_configured`, and
`can_configure`. Save accepts `url`, `account`, optional `token` and optional
`callback_secret`; blank secrets preserve existing values. Before saving, Core
calls Hub `account.get` and verifies the token account and canonical Frappe site
origin. Tokens therefore need `account:read`. The callback signing secret must
contain 32–512 printable characters when supplied. Values are stored in the
`Relay Settings` Single DocType, with encrypted Frappe Password fields.

`POST relay_core.onboarding.api.disconnect_hub` (System Manager, `confirm=1`) calls Hub `site.disconnect`, then clears the saved token and callback secret and opens Get started again. It returns `disconnected` and `site_config_token` (true when an operator token in the site config stays).

## Channel setup

The WhatsApp Account tab and the Telegram and Email tabs in Settings use these methods. The Hub keeps every credential and the two-step PIN. Core does not keep, log or return a bot token or a password. For `connect`, `channel` is the provider (`Telegram` or `Email`). For the other methods, `channel` is a Relay Channel name of this site's Hub account. Hub refusals come back as plain errors.

| Method | Route | Access |
| --- | --- | --- |
| GET | `relay_core.channels_api.accounts` (`channel=WhatsApp`, `Telegram` or `Email`) | Manager or System Manager |
| POST | `relay_core.channels_api.connect` (`channel=Telegram` or `Email`, `values`, `secrets`) | System Manager |
| POST | `relay_core.channels_api.check` (`repair`, default 1) | System Manager |
| POST | `relay_core.channels_api.save_settings` (`settings`, `secrets`) | System Manager |
| POST | `relay_core.channels_api.remove` (`confirm=1`) | System Manager |
| GET | `relay_core.channels_api.number_profile` | Manager or System Manager |
| POST | `relay_core.channels_api.check_number` (`repair`, default 1) | System Manager |
| POST | `relay_core.channels_api.save_number_settings` (`settings` with `enabled`, `templates`, `sync_metadata`) | System Manager |
| POST | `relay_core.channels_api.set_default` | System Manager |
| POST | `relay_core.channels_api.reset_pin` | System Manager |
| POST | `relay_core.channels_api.remove_number` (`confirm=1`) | System Manager |
| POST | `relay_core.channels_api.save_number_profile` (`profile`, optional `photo_base64`, `photo_type`) | System Manager |

`accounts` returns `accounts` (each with `name`, `label`, `address`, `enabled`, `is_default`, `coexistence` and the Hub `health`) and `can_configure`. It reads the health of all the provider's channels in one Hub `channels.health` call; an older Hub without that tool is asked once per channel. The Account cards reload on `channels` events at most once a second. A WhatsApp `health` also has `metadata`, the Meta sync state and profile that the card shows; for an older Hub without it the card asks `account.metadata` once per number that is on. The Hub `health` has `admin_off` set when a Hub admin turned the channel off; the card then disables the on switch and says that only the Relay provider can turn it on. Changes send the `relay_changed` event with kind `channels` to the Relay Channel room. Each provider is one module in `relay_core.channel_setup`. `check`, `save_settings` and `remove` find the module from the Relay Channel. `check_number`, `save_number_settings` and `remove_number` stay for WhatsApp clients.

| Provider | `connect` values | `save_settings` keys |
| --- | --- | --- |
| Telegram | `bot_token`, optional `label` | `enabled`, `label`, `bot_token` (same bot only) |
| Email | `from`, `host`, `password`, optional `label`, `port`, `username`, `imap_host`, `imap_port`, `imap_username`, `imap_password`, `imap_folder`, `trusted_authserv_id`, `trusted_dsn_domain` | `enabled`, `label` and the server keys of `connect` |

Send `bot_token`, `password` and `imap_password` in `secrets`, for example `{"channel": "Telegram", "values": {"label": "Acme Textiles"}, "secrets": {"bot_token": "..."}}`. Frappe masks a field of that name in a developer-mode traceback, and Core keeps each one masked until it writes the Hub request. Core still reads them from `values` or `settings` for older pages. Core sends a token or a password to the Hub only over HTTPS, or over plain HTTP to a Hub on the same machine (127.0.0.1 or ::1). Otherwise it refuses with the error code `insecure_hub`. The Hub refuses mail servers on private addresses and limits connects and checks per site. Telegram messages reach Relay only through the Hub's HTTPS webhook.

## Access

| Method | Route | Access |
| --- | --- | --- |
| GET | `/api/method/relay_core.access.directory` | Any Relay user; managers read everyone, others read only themselves |
| GET | `/api/method/relay_core.access.user_options` | Communication Manager or System Manager |
| POST | `/api/method/relay_core.access.save` | Communication Manager or System Manager; session CSRF required |

`directory` returns `can_edit`, `items`, `teams` and `business_types`. Each item has `user`, `full_name`, `image`,
`role` (`User`, `Manager`, `System Manager` or empty), `team_user`, `teams`, `business_types` and `role_locked` (why
the role cannot change here, or empty). `user_options` takes `query` and returns up to 20 enabled staff users as
`value` and `label`. `save` takes `user` and any of `role` (`User`, `Manager` or empty), `team_user` (0 or 1),
`teams` and `business_types` (lists of names); parts left out stay unchanged. It changes only the three Relay roles,
refuses the caller's own role and users with a role profile, and returns the saved item. A user who is not a manager
gets 403.

## Workspace directories

- `GET relay_core.telegram.group_chats`: manager-only verified Telegram group
  directory for the configured account. `limit` is 1–50 (default 30), and `after`
  is the prior `next` endpoint cursor. Returns `items`, `next`, `configured`.
- `GET relay_core.api.business_types`: configured business DocTypes the caller can read.
- `GET relay_core.tickets.directory`: newest tickets first, `limit` per page (1–200, default 30); `with_total=1` adds
  `total`, the tickets that match the filters on all pages. Each row has `modified` and `contact_title`,
  the name of the first linked message's contact, empty when the caller cannot read that message or contact.
  It and `relay_core.tickets.dashboard` leave out episode tickets that AI still owns (`ai_disabled` 0 with an
  `active_scope_key`).
  Optional filters: `created_after` and `created_before` (datetimes) bound the creation time; `resolved_after` and
  `resolved_before` (both required) keep the tickets closed in that time; `group` with a `business_type` keeps the
  records whose first grouping field has that value (`''` is not set); `ticket_type` is one name or a JSON list of names;
  `tags` is a JSON list of labels, and a ticket must have every one. Each row has `need`, `facts` as `[{text, note}]` (`note`:
  from an internal note) and `tags` as `[{name, label, colour}]`.
- One ticket is for one problem; a chat may have several open tickets. `POST relay_core.ticket_problems.*`:
  `update_need(name, need, facts)`, `update_tags(name, tags)` (an unknown label becomes a new tag when the user may add tags),
  `split(name, messages, subject, ticket_type, request_key)` gives messages to a new ticket (`came_from` is the old one). A new
  `request_key` per tap allows a third problem of the same message; the same key never makes a second ticket. A customer's message
  stays in the old ticket too when it would otherwise have none,
  `add_messages(name, messages)` links messages of the chat, and `keep(messages, ..., ticket, request_key)` files one problem
  for an AI: it makes a ticket, adds to the open one, opens the closed one again or makes one that follows it (`same_problem`).
  `waiting_for` is `us` (default) or `customer`. An owner who cannot have the ticket is left out, and an internal note says so.
- `reply` (`needed` or `waiting`) of a ticket: an answer of a person settles it. An answer of the AI settles it only when the AI set
  `waiting_for` to `customer`. `waiting_since` is the first request without such an answer.
- `GET relay_core.tickets.tab_counts(query, ticket_type, tags, business_type, assigned_to)` returns `needs_reply`, `waiting`, `mine`
  and `unassigned` of the open tickets under the filters of the list. An empty list is no filter.
- When a customer writes to a closed ticket of a chat that an AI answers, the AI decides and calls `tickets_checked`. A server job
  opens the ticket again after 5 minutes when the AI did neither that nor a person answered.
- The login of the AI that answers customers changes tickets only with the signed chat of its proxy, on every route.
- `GET relay_core.ticket_chat.read` leaves out messages that only another ticket of the chat links, marks each message with
  `unmatched` when several tickets are open and none links it, and lists `other_tickets`. An unmatched message waits for an
  answer in every open ticket of the chat.
- `GET relay_core.tickets.dashboard`: open-ticket counts for the sidebar and dashboard, including `ticket_types`.
- `GET relay_core.ticket_dashboard.metrics`: `period` is `today`, `7d` (default), `30d` or `custom` with `start` and
  `end` dates (at most 92 days, ending by today in system time). Returns `range` (with the system `today`), `totals`
  (created, resolved, average first response and resolution in seconds), `people` (open, open more than 2 days, oldest,
  resolved and response figures per assignee), `groups` (open and created tickets by business type, group and ticket
  type) and `messages` (chats that need a reply, wait on the customer or are unread, by business type and group). Each
  count equals the ticket list or inbox that its filters give, under the same permissions. Tickets of business types the
  user cannot browse are one group with `linked` false and no list. First-response averages have no list.
- `GET relay_core.inbox.directory` and `GET relay_core.queue_counts.read` with `rows='business'` take `reply`
  (`needed`: the last message is incoming; `waiting`: it is outgoing and the chat has an open ticket that the user
  reads) and `group`
  (with a `business_type`). Contact rows refuse both.
- `GET relay_core.api.business_records`: `doctype` and optional `query`; returns
  up to 30 permission-filtered record names. Unconfigured DocTypes are rejected.
- `relay_core.api.messages` additionally accepts `sender_endpoint` to narrow
  history to one group/chat while preserving Contact and channel permissions.
