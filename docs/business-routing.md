# Business references and inbound routing

Relay stores business names as historical Data references. Relay history must not prevent a business document from being updated, cancelled, renamed, or deleted. Relay DocTypes are excluded from Frappe business delete checks. Cancel hooks extend the document's existing exemptions. Other business links still apply. Historical names do not follow a rename. Reads continue to require access to the referenced business.

`business_routing.resolve` selects the business for an incoming message. Authenticated reply context is scoped to the contact, channel, endpoint, and conversation. Without it, the single current contact link, the saved choice of staff for this conversation, or the primary link of the contact gives the business, in this order. Manager enrollment uses the same resolver. The model cannot choose the company or business record. Relay does not ask the sender.

A private message of a known contact is always stored. When no rule gives one business, its business stays empty and nothing is guessed:

| Rule | Reason |
|---|---|
| `triage_no_business` | The contact has no business record. |
| `triage_several_businesses` | The contact has several, and none is the primary one. |
| `triage_unresolved_reference` | It quotes a message that Relay does not know, such as the message of a campaign. |
| `triage_unlinked_reference`, `triage_conflicting_references` | It quotes a business that the contact left, or several. |

Staff see such a message in the chat when they can read the contact through one of its records. It opens no triage ticket. When one record is marked primary, the contact's messages without a business get it. An unknown sender, an unverified mail sender, a changed binding and a group message still go to triage.

The AI gets no record for such a message, and a [scoped agent](mcp.md#scoped-agents) has only the record that its message names, never another record of the same contact. When the Relay AI cannot answer without a record, the chat gets one staff ticket; an open ticket of the chat is enough.

Messages that an older version left `Uncategorized` are taken once by the projection recovery. A message that is older than the reply window (24 hours) is stored, and no flow, campaign, poll or AI replies to it. An answer in it still counts, and STOP is recorded.

Each projected message records its routing rule in provider context. Unresolved Hub events retain routing decisions for each message.

Relay Business Routing stores the choice of staff. Relay locks the contact before the routing row, as the inbound drain does. It does not lock the business record. Core checks the choice against current contact links and reads committed routing state after it acquires the lock. A choice can route later messages in the same batch without changing earlier messages on replay.

An older version asked the sender which business a message is about, with a `business_prompt` action. The action recovery settles each open one as `Rejected` without a call to Hub.

## Company triage and episodes

Configure one company and an eligible triage owner for each channel. Relay Settings can supply a backup owner. An unresolved sender or an ambiguous group message receives a sanitized company triage ticket from the stored Hub event and provider message key, even when no Relay Message exists. If no eligible owner is available, Core retains the source for recovery.

Enrollment checks company and business access before it creates an endpoint or projects a message. A successful enrollment attaches the message to the original ticket. An active-episode collision or changed company keeps the source in triage. Cross-company staff and guests cannot read the ticket or raw source, or bind its sender.

A resolved message enters the existing automation drain. The shared episode service assigns its ticket before event tools run. An unmatched message remains on that ticket for staff review, with its business reference retained. Replays use the original source link. Event changes do not create a second episode. Coordination uses Relay source, routing, and ticket records.

Staff takeover belongs to the episode. It stops AI for that conversation and business without pausing unrelated episodes for the same contact. A manual message uses the same ownership service. Closing alone does not resume AI. Socket.IO notifications trigger permission-checked UI reads.

## Local verification

`tests/integration_ai_events_site.py` uses signed local callbacks and independent database connections to test duplicate projection, unknown senders, a sender with a Customer and a Supplier, owner failure and recovery, enrollment replay, and company conflicts. HTTP checks cover response shape, list filtering, guest denial, cross-company denial, and refusal of internal helper methods. The fixtures contain amount 1250 and quantity 25. All inserted records are deleted after the test.

These tests intercept external transport. `tests/integration_customer_replies_site.py` covers messages of contacts with several records on a throwaway site. The current activation evidence and remaining environment checks are in [automation-queue.md](automation-queue.md).
