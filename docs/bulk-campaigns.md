# Bulk campaigns

Bulk campaigns are available to Relay Communication Manager and System Manager. Template, sheet, contact-audience and JSON campaigns share `bulk_campaigns.py`; files use `campaign_media.py` and phone numbers use `bulk_sheet.sheet_phone`.

## 1. Upload

Create a campaign for an approved template (or text/media inside the reply window). Download the Excel template and fill it in: mobile numbers belong in the first column, followed by template values. New valid mobile numbers are enrolled through the existing Relay contact flow.

When the template has an image, video or document header, the Excel template has a header column, for example `Header image (file name in the ZIP or https link)`. Its `Example` sheet shows the format; imports read only the first sheet. Each row gives one of these values in the header column:

| Value | Example | Result |
| --- | --- | --- |
| A file name in the ZIP | `offer-1.jpg` | The row sends that file. Many rows can name the same file; Relay uploads it to WhatsApp once. |
| A public HTTPS link | `https://example.com/offer.jpg` | The row sends the link. WhatsApp fetches it. |

Upload one file: the sheet (`.xlsx`, `.csv` or `.tsv`), or a ZIP that contains exactly one such sheet and the header files. A sheet without a ZIP can use only links. The site's normal upload limit also applies. ZIPs are limited to 200 MiB both compressed and expanded, and 10000 entries including folders and hidden entries. Hidden files/folders and `__MACOSX` are ignored. Subfolders are flattened, and a header cell matches the file name without its folder and without case. Absolute paths, traversal, symbolic links, encrypted entries, unsupported files and duplicate flattened filenames are rejected. Nested ZIP archives are not accepted. An XLSX in the ZIP counts as a sheet, not as a header document.

Header files remain private, must be at most 10 MB (images at most 5 MB, or less when the site file size limit is lower), and must match the template's media kind and file signature. Images accept JPG/PNG, videos MP4, and documents the existing WhatsApp registry types. A link must use HTTPS on a public host, and a link whose path has a file extension must match the header type. Relay does not download links, so it cannot check their size.

Campaigns that were set up before this model, with one file for every row or with files named by mobile number, keep sending as before. The API still accepts those `header_attachment` modes (`static`, `dynamic`); the campaign page uses only the header column.

## 2. Validate

The sheet is checked as soon as its columns explain themselves; otherwise choose the columns and select **Check the customers**. This queues the existing import job; it sends no messages and uploads nothing to Hub. Every row is checked for a valid mobile number, duplicates, required values, the header file it names (in the ZIP, type, content and size) or its header link, opted-out or revoked endpoints, and (for text/media messages) an open 24-hour reply window. The enabled sending channel is checked before validation and again before sending. Invalid ZIP header files, and ZIP files that no row names, appear as file issues.

The result shows how many customers are ready and how many rows are left out. **See it** opens the first 50 of those rows and a downloadable Excel report containing all skipped/failed rows, their original row numbers, mobile numbers and friendly reasons. Unknown exceptions/provider responses are not displayed. Rows with errors are stored as Skipped; valid rows are Pending. Sending requires at least one valid row. A replacement upload invalidates earlier validation. Revalidating replaces unsent imported rows through the existing import flow.

## 3. Send

Select **Send to N customers** and confirm the number, or select **Send later**. Only validated Pending rows are admitted to Hub. Opt-outs, revoked endpoints, media availability and reply-window eligibility are checked again when sending. Skipped rows never enter the Hub batch. Progress uses the existing `relay_campaign_progress` Socket.IO event and a coalesced event-triggered read, with no polling.

Sending keeps the existing 45-second slices on the `long` queue. Each send job receives `max(600, 5 × current Pending/Queued messages)` seconds; imports keep their 1800-second timeout. Media preparation checks the deadline between files, and cancellation also checks it between chunks. A slice may finish its current bounded Hub operation and bulk admission after its deadline; Hub requests have 30-second network timeouts. The minimum 600 seconds gives room for those calls, lock acquisition and persistence. Remaining work moves to the next deduplicated slice; it does not require one worker to run the whole campaign. Hub backpressure, retry keys and scheduler recovery are unchanged.

Recipient records retain validation outcome/reason/time/user in their existing `arguments.validation`, followed by the existing Queued, Sent, Delivered, Read, Failed, Skipped or Cancelled status and reason fields. Campaign `arguments.phases` records creation, upload, validation, control, scheduled-start and completion transitions with timestamp/user. The campaign page displays this history. No new DocTypes or fields are required.

## Poll campaigns

A poll campaign sends an approved template that has at least one quick reply button, for example a utility template with the button `Vote Now`. Choose **A poll** under **What we send** when you create the campaign. The template list then shows only templates with a quick reply button. `relay_core/campaign_polls.py` owns the poll logic.

Before sending, set up the poll in part 2, **After the answer**, of the Draft campaign. The campaign cannot start until you save the poll.

| Setting | Rule |
| --- | --- |
| Opt-in button | Required. A quick reply button of the template. A tap on it opens the poll. |
| Opt-out button | Optional. Another quick reply button of the template, or none. |
| Question | Required. At most 1024 characters. |
| Options | 2-10 options, one per line, all different. Up to 3 options are sent as reply buttons of at most 20 characters. 4-10 options are sent as a list of at most 72 characters. An option longer than 24 characters shows shortened in the row title and whole in the row description. This is the `polls.prepare` limit. |
| Thank-you message | Optional. The default is "Thank you, your response is recorded." |

The template, the audience and the template values work as for any other template campaign.

What the recipient sees:

1. The recipient gets the template.
2. A tap on the opt-in button sends the question with the options.
3. A tap on an option sends "You chose: <option>" and "Confirm your answer?" with the buttons **Confirm** and **Change**.
4. **Change** sends the question again. **Confirm** records the answer as final and sends the thank-you message.
5. After the answer is final, every later tap on a poll message gets "Your response is already recorded. Thank you." The answer does not change. A tap that reaches Relay more than 24 hours late is recorded without a reply.
6. A **Confirm** tap on an older confirmation, from before a **Change**, is ignored.
7. A tap on the opt-out button sets the marketing opt-out of the number, as the `STOP` keyword does. Relay sends no reply. Later taps from that recipient on this poll get no reply.

Relay accepts a template button tap only when it quotes the campaign message that went to that number. Each poll button value names its recipient row, and Relay accepts it only from that row's number on the campaign's channel. The inbound drain runs the poll handler first. A claimed tap does not start a flow, the Relay AI, an agent hand-over or a ticket. This is true when **Enable flows** is off and when it is on. Each reply uses the message action journal with one request key for each tap, so a retried job does not send twice. A reply that meets another write in the database (deadlock or error 1020) starts again with the same key. Replies are sent as the user who started the campaign and show as automatic messages in the chat.

Each recipient row keeps its poll state in `arguments.poll`: the state (`Asked`, `Chosen`, `Confirmed` or `Opted out`), the option number, and the message and time of the last tap. The campaign page shows, for each option, the confirmed and the not confirmed answers. It also shows the people who opened the poll but did not pick an option, and the opt-outs. The counts update with the existing campaign progress event. A poll has no end time. `campaign_polls.close(name)` closes it: later taps are not recorded and are no longer claimed, so the usual automation and AI answer them like any other message. No new DocTypes or fields are required.

## Change a draft

`relay_core/campaign_drafts.py` changes a Draft campaign: its title, its message, or its customers. The name of a campaign is its first title and does not change; show `title`.

- After another message, buttons with the same text keep their next step. The campaign cannot start until every button has one.
- The customers stay when the new message needs the same values. Otherwise the same sheet is checked again, or a new one is needed.
- `read` returns `check`, a code of the message, the answers and the customers. `control` with `check` and `expected_recipients` refuses to start or schedule when one of them changed. After a change of the draft, `check` is required.
- A template that is paused, rejected, deleted or changed at WhatsApp stops the start with a plain message. Choose the message again to take its new text.

## Campaign list

`relay_core.campaigns.directory` with `sort=newest` lists all campaigns by the time they were sent, or made when they were not sent. The search finds titles and template names. The number of people who need attention is stored with the campaign.

## Message flow campaigns

A message flow campaign sends an approved template with quick reply buttons. A tap on a button leads into a published [flow](whatsapp-flows.md#start-a-flow-from-a-campaign). Part 2 of the campaign, **After the answer**, shows what follows each button, no answer and other text, and changes it there. `relay_core/campaign_flows.py` owns the set-up and the claims, `relay_core/flows/campaign_runs.py` the runs, `relay_core/campaign_flow_report.py` the report.

The flow must belong to the template of the campaign: a flow of another template is refused when you choose it and again before sending. `campaign_flows.for_template` lists the flows of a template, the usual one first. A new campaign takes the usual flow with `usual=1`.

Before sending, say for each button what happens, or **No more campaigns to this number**. A change is saved in the flow of this message, so the next campaign with the message starts with it. **Details** chooses another flow or only sending. Relay then checks the flow with this template and sheet: the steps, the values, the reply window, and that each template of the flow is approved and has only buttons the campaign knows. The campaign keeps the version of the flow that is published at this moment. Save the flow again to take a newer version.

- A run opens for each person when the provider reports the template as sent. The first waiting time starts then, and once more when the message is delivered.
- Reminder templates take their values and header file from the person's own row, unless the flow gives its own.
- Only the campaign answers a person with an open run: no other flow, AI or automation. STOP words and the opt-out button always win and end the run as **Opted out**.
- While a question with buttons waits, the exact text or number of a choice counts as the answer. Other words or a file are kept as a remark, and the person gets the hint of the step once for each question, however many messages come. Staff find the person under **Wrote a message**. A limit of wrong answers in the flow still counts every message.
- **A changed answer.** A tap on another button of the campaign question is the new answer, also after the run ended. The flow goes on from that button, and the run keeps the earlier answers. This holds until the flow is closed, the time of the question is over or the number opted out. A second tap on the same button does nothing. A tap after that time is **Answered late** and changes no result.
- **Words after the end** of a run are kept as a remark for 7 days and bring the person to staff. They change no result, and the usual automation or AI answers them. Plain thanks such as "Thank you", "ok" or a thumbs-up are kept but call nobody.
- **Automatic texts.** The greeting and the away message of a customer's own WhatsApp Business app stay in the chat. They are no answer, no remark and no reply, and nothing answers them. `relay_core/automatic_texts.py` has the two rules. A text that fits no rule counts as written by a person.
- Messages of one conversation run one after the other. A busy conversation is queued again without an Error Log.
- A contact that belongs to several business records answers like any other. When the business of the answer is not known, its message has no business, and everybody who can read the contact can read it. A typed answer counts only when it was written after the campaign started.
- A tap counts for the campaign whose message it quotes. A typed answer counts for the newest open campaign of the number. A run that staff took over does not catch typed answers.
- **Pause the reminders** stops reminders and time limits; answers still count. **End the flow** ends every open run as **Stopped** and cannot be undone. Cancelling the campaign ends its flow too. Disabling the flow stops the open runs of all its campaigns.
- Resuming the campaign also resumes its flow, unless somebody paused the flow itself.
- While the channel is off, the runs wait, for 3 days at most. When it is on again, they wait 10 more minutes, so that answers held by Hub come first.
- When Hub cannot be reached, every reminder is tried again with the same key. A reminder that fails for another reason is tried 8 times in about 2 hours, without holding the others; then its run ends as **Stopped** with the reason.
- Every stored time of a campaign, its people and its runs is the site's clock, whatever time zone the database server or the browser has. Code never writes `NOW()` there.

`relay_core/campaign_attention.py` lists the people who need somebody, by reason, with the chat and the ticket of this answer. **Done** keeps who settled it and when, and takes the person off the list. A newer answer, message or result brings the person back.

`campaign_flow_report.late_changes(name)` lists the people who tapped another button after their run had ended, while their result still stands. It only reads: for each person it gives the result, the later answer, the text that this answer leads to and whether the reply window is open.

`relay_core/campaign_again.py` sends the message again to one person, or to everybody whose message failed. A person who got the message or answered never gets it again. A message that was sent but not delivered can still arrive, so it goes again to one person at a time and only with `sure=1`.

The page of a sent campaign shows first who needs somebody, then the count for each result and the list of people, with filters and an Excel file. `Waiting`, `Not delivered`, `Reminder not sent`, `Stopped`, `Opted out` and `Not sent` (the sending was stopped before) are set by Relay; all other results are the words of the flow, in the colours its author chose. **Answered late** counts the people who answered after the end, differently from their result; it is also a filter and a column of the Excel file. What a person wrote and a changed answer stand in the person's row and in the columns **Wrote** and **Answer changed**. Each person has a link to the chat and to the file that was sent. Rows that were left out are in no result and not in this list; **Rows that were not sent** and its Excel file name them with the reason. The page updates with the existing campaign progress event, without polling.

A Draft campaign can become a poll, and a poll a plain message again: **Change** the message and choose **A poll**. The customers stay; the question is set up next.

Silence counts only when the question reached the person:

| At the time limit | Result |
|---|---|
| The campaign message is delivered or read, or the person wrote | The result or the step of the time limit |
| The campaign message failed, or is still only sent | `Not delivered` |
| The step has reminders and none of them could be sent | `Reminder not sent` |

A reminder that Hub or the provider refused is shown for its person as not sent and is not in the count of sent reminders. A person whose run was stopped has the reason beside the name.

The report names a person as in the contacts. A number without a name there gets the name from the sheet: the first column called Name, Customer name, Party, Shop or similar. The Excel file uses the column names of the sheet for the values.

A number without a chat gets one with its first answer or its first reminder. Relay then adds the campaign message with its file to that chat, at the time it was sent. Nothing is sent again, and a person who gets no reminder and never answers gets no chat. A campaign from a sheet creates the contacts at the upload, as before. A contact made in either way gets the name from the sheet; a contact that exists keeps its name.

A campaign is `Completed` when every message went out. While its flow is Open or Paused the page says how many can still answer.

`reply_window_hours` only counts replies. With a flow it grows to the longest time the flow can wait.

Measured on a laptop with a simulated Hub and 3,000 people: runs opened in 2.6 s, first reminders queued in 104 s (new numbers need a contact first), one page of the report in 0.01 s, Excel in 0.5 s.

## Local verification

`tests/test_flow_waiting.py` and `tests/test_campaign_flows.py` cover the rules of message flow campaigns. `tests/integration_campaign_flows_site.py` runs them on a throwaway site with a simulated Hub (set `RELAY_FLOW_TEST_SITE`). `tests/integration_customer_replies_site.py` does the same for what people write back: remarks, changed answers, automatic texts, several business records and waiting messages.

`tests/test_campaign_polls.py` covers the poll set-up, button and choice claims, the confirm and change steps, opt-out, counts and the admission order. `tests/test_campaign_zip_validation.py` covers archive limits and unsafe paths, validation evidence, blocked sending, timeout calculation, permissions and Excel safety. Existing campaign tests exercise missing/wrong media, duplicates, opt-outs, send batching, retries and delivery outcomes.

`FRAPPE_STREAM_LOGGING=1 ../../env/bin/python -B tests/integration_campaign_sheet_site.py` runs against the local `relay-flows-test.localhost` fixture site. It uses representative rows, private file adapters rooted in this repository, a mocked Hub, and disabled external sending; no migration or web server is started. Clearly named local test campaigns/contacts remain for inspection. It exercises ZIP → validation → error download → send → sent/failed delivery projection and phase history, plus concurrent contact enrollment.

`frontend/tests/browser/campaignScreens.mjs <build folder> <playwright module>` clicks through the built campaign and flow screens at four widths, light and dark, against made-up customers (`campaignFixture.mjs`). It starts no server and sends nothing.
