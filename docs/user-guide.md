# Relay Core user guide

This guide is for owners, managers and staff who use Relay at `/relay` on your Frappe site. It tells you where to go, what to add, and what happens after you add it. Read part 1 to 3 once. Then use part 4 to 6 as a catalog when you need a page, a task or an answer.

Contents:

1. [What Relay Core is](#1-what-relay-core-is)
2. [Words used in this guide](#2-words-used-in-this-guide)
3. [Roles: who sees what](#3-roles-who-sees-what)
4. [Page by page catalog](#4-page-by-page-catalog)
5. [Recipes: step by step tasks](#5-recipes-step-by-step-tasks)
6. [What happens if](#6-what-happens-if)

## 1. What Relay Core is

Relay Core is the team inbox for WhatsApp inside your Frappe site.

Customers write to your business WhatsApp number. The separate Relay Hub service receives the message and passes it to Relay Core.

Relay Core shows the message in the Inbox of the staff who are allowed to see that customer.

When staff reply, the reply goes out from the same business number that the customer wrote to.

Relay Core also sends approved templates, bulk campaigns and automatic messages when a business document changes, such as an order confirmation when a Sales Order is submitted.

```text
Customer phone
     |  writes on WhatsApp
     v
Meta WhatsApp  --->  Relay Hub (holds the WhatsApp account and keys)
                          |  signed callback
                          v
                     Relay Core inbox at /relay (your Frappe site)
                          |  staff reply, template, campaign or business event
                          v
                     Relay Hub  --->  Meta  --->  Customer phone
                     (same business number the customer wrote to)
```

Relay always shows WhatsApp. Telegram and Email show when the Hub links an enabled bot or mailbox to this site. A first message from a private Telegram chat, or from an email address that the receiving mail server authenticated and that no Contact has, makes a new unlinked contact and shows under Chats > Not linked. Mail from an address that a Contact already has waits in Contacts > New senders until a manager links it.

## 2. Words used in this guide

| Word | Meaning |
| --- | --- |
| Channel | One business WhatsApp number that the Hub connects to this site. Relay creates the channel list from the Hub. You do not type numbers in by hand. |
| Contact | A person, from the standard Frappe Contact list. Relay links the contact's verified WhatsApp number to it. A contact is linked to one or more business records, such as a Customer or a Supplier. |
| Conversation | All messages between one contact and your business number. It shows as one row in the Inbox. |
| Business type users | Staff assigned to a business record type across every channel. |
| Folder | A personal label to sort your own Inbox, such as "Follow up". Only you see your folders. |
| Ticket | A to-do item made from a chat, with a subject, type, status, owner and comments. |
| Template | A message that Meta approved in advance. Only a template can start a chat or reach a customer after the 24-hour reply window closes. |
| 24-hour reply window | WhatsApp lets you send free text and media only within 24 hours after the customer's last message. After that, you must send a template. |
| Campaign | One message sent to many numbers at once, now or at a set time. |
| Business event | A rule that sends a template automatically when a document is created, submitted or cancelled. |
| Document action | A "Send on WhatsApp" button on a Desk form, such as a Sales Order, that sends a template and an optional PDF. |
| Saved reply | A ready text that staff insert into a reply with one click. |
| Hub key | The Hub URL, Hub account name and Hub API token. They let Relay Core talk to Relay Hub. The Hub administrator gives them to you. |
| Callback secret | A long shared password. The Hub signs every message it sends to Core with it. Core rejects a message with a wrong signature. The same value must be in Core and in the Hub. |

## 3. Roles: who sees what

Give staff a Relay role in Desk. Configure their business types in Settings > Business types and users.

| Role | Access |
| --- | --- |
| Relay Communication User | Assigned enabled business types, plus shared unlinked contacts and chats. |
| Relay Communication Manager | Every enabled business type, bulk campaigns and business type assignments. |
| Relay AI Agent | For an external AI user, together with Relay Communication User: WhatsApp templates, AI events and the knowledge base, and reading the persona. See `integrations/agent-skill/relay/`. |
| Relay Template Manager | An add-on role: create, change and delete WhatsApp templates and upload their header media, in the app and through MCP. It gives no other change right. With Relay Read Only or Relay Communication User the user also reads and lists templates. |
| System Manager | Everything above, plus setup and channel configuration. |
| Relay Hub Service | Hub callbacks only. |

Contact/Customer read permissions are not needed inside Relay. Desk permissions remain unchanged.
Teams and group claims do not grant access. The legacy Team User role alone grants no business scope.
See [Business type access](business-access.md) for the current rule.

The Send on WhatsApp button shows for the roles set on each action. When the Roles table is empty, every Relay user who can read the document sees it.

AI is off by default. While "Enable AI features" is off, Relay shows no AI skills page, no conversation summary, no translation and no AI controls on tickets. The knowledge base, AI events, business events, templates and campaigns still work.

## 4. Page by page catalog

The left menu is a narrow rail. Point at it to see the names. On a phone, the menu is a bar at the bottom of the screen.

![Relay menu](images/guide/nav.png)

The top bar has the conversation search (Ctrl K), the "Live" badge and the bell. "Live" means updates arrive at once. If it shows another word, refresh the page. The bell lists your notifications. A small card also appears at the top right when someone assigns you a ticket or tags you.

At the bottom of the menu, "Frappe Desk" opens Desk, and the arrow button signs you out.

### 4.1 Inbox

Who: every Relay role.

![Inbox with an open conversation](images/guide/chat.png)

Left side, from top to bottom:

| Item | What it does |
| --- | --- |
| Filter icon | "Businesses" shows the list by business record, so you see all contacts of one customer together. Managers also get "Unlinked senders". |
| Plus button | Opens "New conversation". Pick a contact, then send a message or an approved template. |
| WhatsApp chip | Shows WhatsApp chats. Email and Telegram show "soon". |
| Number filter | Shows only when the site has two or more WhatsApp numbers. Pick one number to see only its chats. |
| Mine | Conversations assigned directly to you. |
| Unassigned | Conversations with no team and no person. |
| All | Every conversation you can see. |
| Unread | Conversations with new customer messages. |
| Folders row | Your personal folders with counts. Click a folder to filter. The folder-plus button makes a new folder. The "..." button renames or deletes the selected folder. |
| Conversation row | Name, time, last message, folder, business record and assignee. Right-click a row for "Move to folder" and "Remove from folder". |

Conversation header, right side:

| Button | What it does |
| --- | --- |
| Viewing | Shows other staff who have this chat open, so two people do not reply at once. |
| Business access | Managers assign users to business types in Settings. |
| Ticket | Opens "Create ticket" for this chat. |
| "..." menu | Star conversation, Mark read, Move to folder, Remove from folder, Delivery failures and retry, Internal notes, Cases, Topics, Business context, Search conversation. Conversation summary shows only when AI is on. |

![Organize conversation dialog](images/guide/assign.png)

Chat details panel ("Details" in the chat header, or the chat name): the Tickets part shows the 10 newest tickets of the chat with subject, owner, date and status. Click a ticket to open it. Click "Tickets" or "View all" to open all tickets of the chat. That list loads 20 more tickets as you scroll. Filter it by status, assigned person and type, or type words that must all be in the subject or the description. Saved numbers and number choices per record are on the Contacts page, not in the chat panel.

Message menu (point at a message):

| Item | What it does |
| --- | --- |
| Message info | Shows sent, delivered and read times. |
| Download attachment | Saves the file. |
| Discuss internally | Opens an internal note on this message. The customer never sees it. |
| Create ticket | Opens "Create ticket" with this message quoted. |
| Feedback | Opens a box under any message: a customer message, a staff or Relay AI reply, or an automatic send. Write text, record a voice note, or add images and files, then select Save. Every user who can send in the chat can give feedback. Every user who can read the chat sees it under the message. Feedback on a Relay AI reply becomes a learned fact. Feedback on a staff reply sends that staff member a notification. Other feedback is only kept. |
| React / Clear reaction | Sends or removes an emoji reaction. |

Reply box:

| Item | What it does |
| --- | --- |
| Reply tab | Write a normal reply. Enter sends. |
| Internal note tab | Write a note for staff only. Mentioned colleagues get a notification. |
| Reply with AI (the sparkles button beside the message box, the "+" menu, or the closed-window box) | Tell the AI agent what to do in this chat and attach files of any type, for example "Ticket closed, share the attached document and ask if they need anything else". The AI replies as your salesperson: normal messages and the files while the 24-hour window is open, approved update templates when it is closed. If you do not say what to do next, the AI decides. The instruction stays as an internal note that the AI remembers. It shows only when AI is on for the chat. |
| Template tab | Opens the template picker. Use it when the reply window is closed. |
| Paperclip | Adds a photo, video, audio, document, location or contact card. A file can be up to 10 MB, or less when the site file size limit is lower. WhatsApp photos can be up to 5 MB and stickers up to 500 KB. The picker shows the limit. It is off when the reply window is closed. |
| Smiley | Inserts an emoji. |
| Lightning | Opens saved replies. |
| "24 h window open · N h left" | Time left to send free text. When it closes, the box says "The WhatsApp reply window is closed" and offers "Use an approved template". |
| Number name next to Send | The business number the reply goes out from. It is the number the customer wrote to. |

What happens after you send: the message shows at once with one tick. The ticks change when WhatsApp reports sent, delivered and read. If sending fails, the message shows as failed. Open "..." > "Delivery failures and retry" to see why.

New conversation dialog:

![New conversation dialog](images/guide/newconv.png)

Search a contact. Relay lists the contact's verified numbers under "Send through". If the reply window is open you can choose "Message". If it is closed, only "Approved template" is possible. Click "Load approved templates", pick one and fill each variable box.

### 4.2 Tickets

Who: every Relay role.

![Tickets list](images/guide/tickets.png)

| Item | What it does |
| --- | --- |
| Sidebar views | All tickets, Open, Assigned to me, Unassigned, Resolved and one Open view per business type. Each view shows its count. On a phone, the button above the list opens the views. |
| Stat cards | Open, Unassigned, Resolved today and Oldest open. Click a card to show those tickets. |
| Filter tickets, status | Search the subject, or show only one status. |
| Ticket list | Newest first. Each row shows the contact, the linked record, the assignee, the status and when the ticket last changed. |
| Dashboard | Open and closed ticket counts, tickets per person and tickets per type. |
| Ticket settings | Managers add, rename, colour, sort and delete statuses, types and tags. Each status is of type Open or Closed. A status, type or tag that tickets use cannot be deleted. Each type has a description; the AI chooses among the types that have one. One type can be marked for everything else. |
| Ticket row | Opens the ticket in a dialog. |

Ticket dialog:

| Item | What it does |
| --- | --- |
| Status | Changes the status. |
| Contact, Open chat | The contact the ticket came from, and a link to the chat. |
| Linked records | The business records linked to that contact. |
| Created | Who made the ticket, and when. |
| Assigned to | Managers change the owner. The new owner gets a notification. |
| To answer, Waiting for customer | A ticket stays under To answer while we still owe something, also when the AI wrote that we will send it. It goes to Waiting for customer when a person answered, or when the AI asked the customer something it needs. |
| Title, What is needed | The AI that answers the customer reads both. Put internal things into a fact with a lock or a comment. |
| Comments, Add comment | Internal discussion. Pick colleagues in the mention box to notify them. On a ticket without a chat, you can mention any Relay user, and that user can then open the ticket. On a ticket with a chat, only users who can read the chat show. |
| Write it with AI | The AI writes a draft into the answer box. Nothing goes to the customer until you press Send. Text that you typed before tells the AI what to say; the draft then waits beside it, and you use it, add it below yours or throw it away. "Cancel" stops it. The AI reads only the messages and facts of this ticket. It does not get internal notes or facts that only the team knows, and it cannot look up orders or invoices. When the AI cannot write now, the button is off; point at it to see why. It shows only when AI is on. |
| Close ticket | Sets the first status of type Closed. |

The Tickets page, its counts and the open-ticket counts in the inbox do not show a conversation that the AI still answers. That conversation shows here when the AI hands it to staff or when staff take over its ticket. A staff reply in the chat does not create a ticket. It keeps the AI and the automation silent in that chat for 24 hours.

One ticket is for one problem. When a customer writes about two problems, the AI makes two tickets, and news about a problem goes into its ticket. A message that Relay cannot match shows in every open ticket of that chat until someone answers the customer or says which ticket it belongs to. Use Split to move messages about another problem to a new ticket.

While staff hold a chat, the built-in assistant does not read new messages, so it cannot sort them into tickets.

You cannot make a ticket from the Tickets page. You make it from a chat (see recipe 5.7).

Relay also makes a ticket by itself called "Incoming conversation needs triage" when an unknown number writes, if the channel has a Company and a Triage owner in Desk. The triage owner gets it.

### 4.3 Contacts & Links

Who: every Relay role can view. Managers and System Managers can add.

![Contacts](images/guide/contacts.png)

| Item | What it does | Who |
| --- | --- | --- |
| Search | Finds contacts by name. | All |
| Contact row | Opens the contact details on the right. | All |
| New contact | Asks Name, WhatsApp number with country code, WhatsApp channel and "Link to" a business record. Saves a Frappe Contact and marks the number as a verified WhatsApp identity. | Manager, System Manager |
| New Contact in Desk | Opens the standard Desk form. | Users with Desk rights |
| Unlinked / ambiguous senders tab | Messages from numbers Relay does not know, or from numbers linked to more than one business. Click "Link sender" or "Choose business", pick the contact and the business record, then "Link sender and load history". The old messages then appear in the Inbox. | Manager, System Manager |

Contact details show:

| Part | What it does |
| --- | --- |
| Channel identities | The verified WhatsApp numbers of the person. "Revoke identity" stops matching that number to this person. |
| Contact and business links | The Customer or Supplier records of the person. "Link a business record" adds one. "Remove" deletes the link. When there are several, the primary record shows in the chat header. |
| Business channel preferences | Consent and priority per business. Only a System Manager can change consent. |

What breaks if you change it: if you remove or change a number on the Contact in Desk, messages from the old number stop going to this person at once. They go to Unlinked senders until you link them again.

### 4.4 WhatsApp

Who: every Relay role sees the WhatsApp page. Some tabs are for managers only. The Templates page has its own sidebar; the other tabs show the Hub account and "Connected" or "Needs setup".

#### Templates

Who: all can view. Managers and System Managers can create, edit and delete.

![Templates list](images/guide/templates.png)

| Item | What it does |
| --- | --- |
| Sidebar | Status views (All, Approved, In review, Rejected, Paused or turned off) and categories, each with a count. It also lists the WhatsApp numbers and links to Forms, Billing and Account. |
| Sync with Meta | Reads the template list again from the Hub. |
| Create template | Opens the template editor in a side panel. |
| Filter by name or text, Language | Filters the list. |
| Template row | Opens the template in a side panel: status, "Reason from Meta" for a rejected template, quality, category, language, header, body with its variables marked, footer, buttons and a WhatsApp preview. "Edit" and "Delete template" change or delete it. |

Template editor:

![New template editor](images/guide/newtemplate.png)

| Field | What to put |
| --- | --- |
| Template name | Lower case words joined by underscores, such as `order_confirmation`. |
| Language | The language of the text. |
| Category | Utility for order and account messages. Marketing for offers. Authentication for login codes. |
| Parameters | Named, such as `{{customer_name}}`, or Numbered, such as `{{1}}`. |
| Header | None, text or media. |
| Message body | The text, up to 1024 characters. Put text before and after each variable. |
| Footer | Optional short text without variables. |
| Review examples | A sample value for each variable. Meta reads them during review. |
| Buttons | Optional: website link, phone call, quick reply, copy code and others. |
| Preview | Shows the message as WhatsApp shows it, with your unsaved values and examples. |
| Send to Meta for approval | Sends the template to Meta. |

What happens after you submit: the status is PENDING. Meta decides, usually within minutes, sometimes later. The list then shows APPROVED or REJECTED. Only APPROVED templates appear in pickers, campaigns, business events and document actions.

What breaks if you delete it: Delete removes the template from Meta. Business events and Send on WhatsApp buttons that use it stop sending.

#### Bulk campaigns

Who: Manager and System Manager.

![Campaign list](images/guide/campaigns.png)

The list shows each campaign with its status and "Sent / replied" counts. "New campaign" starts one. See recipe 5.5.

![New campaign](images/guide/newcampaign.png)

| Status | Meaning | Buttons |
| --- | --- | --- |
| Draft | Created, recipients can still change. | Start sending, Cancel campaign |
| Scheduled | Waits for the start time. | Send now, Unschedule, Cancel campaign |
| Running | Sending now. | Pause, Cancel campaign |
| Paused | Stopped for now. | Resume, Cancel campaign |
| Completed, Cancelled | Finished. | None |

The campaign page shows Recipients, Waiting, Sent, Delivered, Read, Replied, Failed and Skipped, a "Rows not sent" list with reasons, and a recipients table you can filter.

#### Forms

Who: Manager and System Manager. This tab lists WhatsApp Forms (Meta Flows) that belong to your WhatsApp account. You make the forms in Meta. Relay shows them so staff can send a published form from a chat.

#### Billing

Who: Manager and System Manager.

![Billing](images/guide/billing.png)

Pick Month or Year and a period. The cards show all messages, free replies (inside 24 hours), paid messages and the amount to pay. The amount includes the service charge that a System Manager sets in Settings. Each number has a statement, and "By template" shows the cost per template.

Meta sends no cost for a WhatsApp account that a partner bills (a BSP). For those messages, Relay uses the rate per category that a System Manager sets in Settings > Billing. The amount is the rate × the number of messages. Relay does not add the service charge to a set rate. The statement shows "Set rate" under these rates. If a category has no rate, the line shows "Rate not set", the amount leaves out those messages, and a warning shows above the bill. Service replies stay free until you set a rate for them. Messages with a cost from Meta, also a cost of 0, use Meta's cost and the service charge as before.

#### Account

Shows each WhatsApp number of this site: its connection state, whether Meta sends its messages to Relay, the last message from Meta, the verified name, the quality rating and the messaging limit. The page updates by itself when a number changes. A System Manager also sets up each number here. See [5.12 Set up WhatsApp from Relay Core](#512-set-up-whatsapp-from-relay-core). Managers see the same page without the controls.

### 4.5 Business events

Who: Manager and System Manager.

![Business events](images/guide/events.png)

A business event rule sends a template when a document changes. "New event rule" opens the form. A new rule starts disabled. The chips filter All, Enabled and Disabled.

![New event rule form](images/guide/newrule.png)

| Field | What to put |
| --- | --- |
| Title | A clear name, such as "Sales Order confirmation". |
| Business type | The DocType of the customer side, such as `Customer`. |
| Channel | The WhatsApp number that sends. |
| Enabled | Tick to make the rule live. A rule can be saved disabled before its template is approved. |
| Source DocType | The document that triggers it, such as `Sales Order`. |
| Event | On submit, When created or On cancel. |
| Recipient business field | The field on the document that links to the business type, such as `customer`. It must be a Link field to that business type. |
| Approved WhatsApp template | Type part of the template name and pick it from the list. Each row shows the name, the language, the status and the sending number. Approved templates show first. With a fixed Channel, the list shows only the templates of that number. |
| Use this business/person's consent and channel priorities | Leave off for a fixed WhatsApp number. Recipient choices and PDFs need it off. |
| Explicit Contact | One contact to send to. Needed when several people are linked to the business and Recipients is left on "The only linked contact". |
| Template parameters in order | One document field per line, for `{{1}}`, `{{2}}` and so on, such as `customer_name`, `name`, `grand_total`. `items_summary` gives each item with its quantity and unit. |
| Condition (optional) | A short rule on `doc`, such as `doc.grand_total > 0`. The rule sends only when it is true. |
| Recipients | The only linked contact (default), Primary contact, All business contacts (every WhatsApp number of every contact), or Document contact field. |
| Contact field | With "Document contact field", the field name, such as `contact_person`. |
| Attach PDF | No PDF, Print Format of the document, or a Report. |
| Print format, Report, Report filters | Which print format or report. Report filters is JSON with `{{doc.field}}` values, such as `{"customer": "{{doc.customer}}"}`. |
| File name | Such as `Order_{{doc.name}}.pdf`. |
| User email (Run-as user) | A user with the Relay Communication Manager role. Relay reads the document and sends as this user. |
| Live message preview | Shows how the text will look. |
| Save | Saves the rule. Relay checks the fields and lists any problem above the Save button. |

What happens after you save an enabled rule: the next matching document sends the template after the document is saved. If the template has a document header, the PDF goes in the header. If not, the PDF follows as a separate document message. The sent message shows in the customer's chat with the PDF.

What breaks if it fails: the document still saves. Relay never blocks a submit because of a message. The failure goes to the Desk Error Log as "Relay business event failed".

### 4.6 Send on WhatsApp button (Desk forms)

Who sets it up: Manager or System Manager, in Desk at Relay Document Action. Who uses it: the roles in its Roles table, or every Relay user who can read the document when the table is empty.

![Relay Document Action form in Desk](images/guide/docaction.png)

| Field | What to put |
| --- | --- |
| Action Name | A unique name. Other apps call the action by this name. |
| Enabled | Tick to show the button. |
| Document Type | The form that gets the button, such as `Sales Order`. |
| Button Label | Default "Send on WhatsApp". |
| Show Button on Form | Untick to hide the button but keep the action for other apps. |
| Business Field, Business DocType | The field that links to the customer, such as `customer` and `Customer`. Use `name` when the document is the customer itself. |
| WhatsApp Channel, Template | The sending number and an approved template. |
| Template Variables | Document fields for `{{1}}`, `{{2}}`, as a list, such as `["customer_name", "name"]`. |
| URL Button Variables | Document fields for the changing part of each link button. |
| Recipients, Contact Field | Primary contact, All business contacts or Document contact field. |
| Attach PDF, Print Format, Report, Report Filters, File Name | Same as in business events. |
| Roles | Who sees the button. |

What happens: after you save the action and reload Desk, the button shows on saved documents of that type. The button opens a dialog with the filled template, the PDF name and the contacts with their numbers. Tick the contacts and click "Send". A green note says how many numbers got it. A list shows any number that failed and why.

### 4.7 Access

Who: every Relay role. Managers and System Managers change access; other users see only their own.

Open it from Settings > People > Access.

| Item | What it does |
| --- | --- |
| Access table | One row per person with a Relay role or System Manager: role, teams and business types. Managers and System Managers see every business type, so the table says All. |
| Search, Role, Team, Business type | Filters the table. |
| Add user | Pick a staff user and give them a Relay role. |
| Row | Opens the side panel. Role is No access, User or Manager. Team User lets a person filter chats by every team. Teams are Relay Team members. Business types are Relay Contact Type users. Save sends only what you changed. |
| What each role can do | The rights of User, Team User and Manager in Relay. |

You cannot change your own role. A person whose roles come from a role profile keeps them; change the profile in Desk. Website users cannot get Relay access.

### 4.8 Settings & Setup

Who: Manager and System Manager. Connection changes require System Manager.

![Settings and setup](images/guide/settings.png)

The Settings sidebar has these pages: Setup checklist; Channels (WhatsApp numbers, Telegram, Email); People (Access, Business types); Messages (Quick replies, Ticket statuses and types, Features); Account (Billing, Hub connection). On a phone, the button above the page opens the list.

The setup checklist shows what is ready: Hub binding, Callback signing secret, WhatsApp channel, Business types and grouping, Contacts and links, and Callback processing and recovery. Click a row to go to that step.

Hub connection:

| Field | Where the value comes from |
| --- | --- |
| Hub MCP URL | The Hub administrator. It ends with `/mcp`, such as `https://hub.example.com/mcp`. |
| Hub account | The account name of this site in the Hub. |
| Replace API token | The Hub API token for this account. It must include `account:read`. Leave blank to keep the saved one. |
| Replace callback signing secret | A random text of 32 to 512 characters. Put the same text in the Hub. Leave blank to keep the saved one. |
| Save connection | Checks with the Hub that the account belongs to this site URL, then saves and reads the channel list. |
| Verify saved connection | Checks the saved values again. |

![Settings, lower part](images/guide/settings2.png)

| Item | What it does |
| --- | --- |
| Enable AI features | Shows or hides the AI skills, summaries, translations and AI controls. Off by default. The knowledge base and AI events stay. |
| WhatsApp billing: Service charge (%) | Added to Meta's price on the Billing page. |
| WhatsApp billing: Rates per category | Charge per message in ₹ for Marketing, Utility, Authentication and Service replies. Used only when Meta sends no cost. Use 0 to 100 with at most 4 decimals; leave blank for "Rate not set". Only a System Manager can change it. API: `relay_core.billing.get_category_rates` and `save_category_rates`. |
| Channel readiness | The numbers the Hub gave to this site and whether each is enabled. |
| Disconnect from Relay Hub | Ends this site's link to the Hub after you confirm. See [5.12](#512-set-up-whatsapp-from-relay-core). |
| WhatsApp numbers | Opens WhatsApp > Account, where a System Manager sets up each number. |
| Configure business types and grouping | Opens Relay Contact Type in Desk: which DocTypes are customers (such as Customer, Supplier) and the grouping field. |
| Review endpoint bindings | Opens the list of verified numbers in Desk. |
| Telegram tab | Shows when Telegram is on. A System Manager connects and manages bots here. See [5.13](#513-set-up-telegram-and-email-from-relay-core). |
| Email tab | Shows when Email is on. A System Manager connects and manages mailboxes here. See [5.13](#513-set-up-telegram-and-email-from-relay-core). |
| Saved replies tab | Lists saved replies. "Create in Desk" and "Edit in Desk" open the Relay Canned Reply form. Tick "Published" so staff see it. |

More switches are only in Desk at Relay Settings:

![Relay Settings in Desk](images/guide/desksettings.png)

| Field | What it does |
| --- | --- |
| Send WhatsApp read receipts | When staff read a chat, the customer sees blue ticks. On by default. |
| Show WhatsApp typing indicator | The customer sees "typing" while staff type. On by default. |
| Opt-out keywords | One per line. Default STOP and UNSUBSCRIBE. |
| Opt-in keywords | One per line. Default START. |

### 4.9 Activity & Health

Who: System Manager.

![Activity and health](images/guide/activity.png)

| Part | What it tells you |
| --- | --- |
| Live updates | Live means the browser gets updates at once. |
| Failed messages | Count of recent outgoing failures. |
| Recovery scheduling | Active means the Frappe scheduler runs the Relay repair jobs. |
| Callback receipt and projection | When Core last got a message from the Hub, and any failed or waiting events. "Review callback" opens one event in Desk. |
| Failed outgoing messages | The last 50 failures. Click one to open its chat. |
| Delivery & uncertain sends tab | Sends where the result is not known. You can record the result or cancel the delivery. It also has "Check WhatsApp sync" for the number profile and template sync. |

## 5. Recipes: step by step tasks

### 5.1 First setup (owner or IT, System Manager)

The Relay provider links your site to the Hub once. After that, you do the rest in Relay:

1. Open `/relay`. Click **Get started**.
2. Follow the steps. **Connect to Relay** links the site. If Relay asks for a setup code, enter the setup code or setup link that your Relay provider gave you.
3. In the **WhatsApp number** step, pick a new number, a WhatsApp Business app number or a number on another provider. A Meta window opens. Sign in to Meta and follow it.
4. When the number shows in the step, finish Get started. Then open WhatsApp > Account and follow [5.12](#512-set-up-whatsapp-from-relay-core).

You never type a Meta token, a Hub token or a PIN. The Hub keeps them.

#### Manual setup (advanced)

Use this only when your Relay provider tells you to.

1. Ask the Hub administrator for four things: the Hub MCP URL, the Hub account name, a Hub API token with `account:read`, and confirmation that the Hub has your site URL. The site URL in the Hub must be the same as the site's `host_name`.
2. Make a callback secret: a random text of at least 32 characters. Keep it in your password manager.
3. In Desk, make an API user for the Hub. Open User > New. Use an email such as `relay-hub@yourcompany.com`. Give it only the role Relay Hub Service. Save. Open Settings > API Access > Generate Keys. Copy the API key and API secret.
4. Give the Hub administrator the API key, the API secret, the callback secret and your site URL. The Hub sends callbacks to `/api/method/relay_core.inbound.receive` on your site.
5. In `/relay`, open Settings & Setup. Fill Hub MCP URL, Hub account, Replace API token and Replace callback signing secret. Click "Save connection". Then click "Verify saved connection".
6. Check the WhatsApp channel card says "Ready". Open Relay Channel in Desk and set a Company and a Triage owner on each number.
7. Click "Configure business types and grouping". Add an enabled Relay Contact Type for Customer (and Supplier if needed). Optional: set a Grouping Field, such as territory.
8. Send a WhatsApp message from your own phone to the business number. Open Activity & Health and check "Latest authenticated callback" shows a recent time. Open the Inbox or Contacts > Unlinked senders to see the message.

What happens: Core reads the list of numbers from the Hub and makes one channel per number. New messages arrive in seconds.

### 5.2 Give a staff member access (Manager or System Manager)

1. Open Settings > People > Access and click "Add user", or click the person's row.
2. Choose the User role, add each business type they should handle and click "Save".

They see those enabled types across all channels, plus unlinked senders. Managers
and System Managers see every enabled type without being listed. No Contact or
Customer Desk read permission is required for Relay chats.

### 5.3 Reply to a customer (all staff)

1. Open the Inbox. Click the conversation.
2. Look at the hint next to the smiley: "24 h window open · N h left".
3. If the window is open, type in the Reply box and press Enter, or click Send. Use the paperclip for a file and the lightning for a saved reply.
4. If the window is closed, click "Use an approved template" or the Template tab. Pick the template, fill the variables, click "Send message".
5. To answer a specific message, point at it and use Reply. To talk with colleagues without the customer, use the Internal note tab.

What happens: the reply goes from the same business number the customer wrote to. Ticks show delivery and read status.

### 5.4 Create and submit a template (Manager or System Manager)

1. Open WhatsApp > Templates > New template.
2. Fill Template name, Language, Category and Parameters.
3. Write the Message body. Add a header, footer or buttons if needed.
4. Fill a sample value for each variable under Review examples.
5. Click "Submit for review".
6. Wait. Click Refresh later. The status changes from PENDING to APPROVED or REJECTED.

Tips: do not start or end the body with a variable. Do not put an offer in a Utility template. Meta rejects both.

### 5.5 Run a bulk campaign (Manager or System Manager)

1. Open WhatsApp > Bulk campaigns > New campaign.
2. Type a Title. If you have several numbers, pick the WhatsApp number.
3. Pick the Message type. Use "Template" to reach everyone. Text, Photo, Video and Document reach only numbers that wrote to you in the last 24 hours.
4. Pick the Approved template, or write the text. In text you can use `{{column}}` to fill a value from a sheet column.
5. Click "Create campaign". The campaign opens as a Draft.
6. Under "1. Upload or choose recipients", choose "Relay contacts" or "Upload sheet".
7. With Relay contacts: filter by Tag, Linked to (business type and its segments), Number contains, and Last message from and to. The line under the filters shows how many numbers match. Use "Add a contact" and "Remove" for single people. Under Message values, pick a contact or record field for each template variable, or type the same value for all. Click "Validate".
8. With a file: download the Excel template and fill it in, keeping mobile numbers in the first column. For a template with a media header, put a file name from the ZIP or an https link in the header column of each row; rows can reuse a file name. Upload `.xlsx`, `.csv`, `.tsv`, or a ZIP with exactly one sheet and the header files. Map the remaining values and click "Validate". Review the ready/error counts and download the Excel error report if needed. Nothing is sent during validation.
9. Once at least one row is ready, under "3. Send", choose "Send now" and click "Start sending", or choose "Schedule at", pick the start time and click "Schedule".
10. Watch the counters. Use Pause, Resume or Cancel campaign if needed.

See [Bulk campaigns](bulk-campaigns.md) for ZIP limits, validation, sending and logs.

What happens: numbers that opted out are skipped and show "Skipped: opted out". Replies to the campaign come into the normal Inbox and count as Replied. Adding recipients again replaces only the rows not sent yet.

### 5.6 Set up an order confirmation business event (Manager or System Manager)

1. Make sure a Utility template is APPROVED, for example body "Hi {{1}}, your order {{2}} for {{3}} is confirmed." with a Document header if you want the PDF in the header.
2. In Desk, open Relay Business Event Rule > New (or use Business events > New event rule in `/relay`).
3. Title: `Sales Order confirmation`. Business type: `Customer`. Channel: your WhatsApp number.
4. Source DocType: `Sales Order`. Event: On submit. Recipient business field: `customer`.
5. Template: search and pick the approved template.
6. Template parameters, one per line: `customer_name`, `name`, `grand_total`.
7. Recipients: Primary contact. Attach PDF: Print Format. Print format: your Sales Order print format. File name: `Order_{{doc.name}}.pdf`.
8. Run-as user: a user with Relay Communication Manager.
9. Tick Enabled. Save.
10. Submit a test Sales Order for a customer whose primary contact has your own number. Check your phone and the customer's chat in the Inbox.

If nothing arrives, open Desk > Error Log and search "Relay business event failed".

### 5.7 Use folders (all staff)

1. In the Inbox, click the folder-plus button in the Folders row. Type a name, such as "Follow up". Click "Create folder".
2. To file a chat, right-click its row, or open it and use "..." > "Move to folder". Pick a folder, or type a new name and click "Create and move".
3. Click a folder in the Folders row to see only its chats. Click it again to see all.
4. To rename or delete, select the folder and use its "..." button.

Only you see your folders. A chat can be in one of your folders at a time. Deleting a folder keeps its chats in your Inbox.

### 5.8 Raise a ticket (all staff)

![Create ticket dialog](images/guide/ticket.png)

1. Open the chat. Click "Ticket" in the header, or point at a message and click "Create ticket".
2. Check the Subject. Write what must happen in Description.
3. Pick a Type, if your site has types.
4. In "Assign to", search a colleague. Leave it empty to give the ticket to the team of its business record.
5. Click "Create ticket". A note says "Ticket created" with "Open ticket".

What happens: the ticket links to the chat and its business record, and starts in the first status of type Open. The assignee gets a notification in the bell and a card on screen. When "Assign to" is empty and Teams are on, the ticket goes to a member of a team that picks its business record or the group of the record. Teams with All records and teams without business rows are not used. A team that picks the record wins over a team that picks its group, then teams and members go by name. AI agents, managers, read-only and disabled users are skipped. When no member fits, the ticket goes to the AI handoff owner of Relay Settings, if that person can read the chat; else it stays unassigned. This applies to every new ticket without an owner, also one that the AI agent creates. When the chat has no business record (for example a new number), the ticket has no business record. Only people who can read this chat see the ticket. Only colleagues who can read this chat show in the search. In the ticket dialog, use comments with mentions to discuss, change the status, and "Close ticket" when done.

### 5.9 Opt-outs (System Manager sets keywords, nothing to do for staff)

1. The default opt-out words are STOP and UNSUBSCRIBE. The default opt-in word is START. Change them in Desk > Relay Settings > Marketing opt-out, one word per line.
2. When a customer sends exactly one of these words, in any case, Relay marks that number as opted out or back in.

What happens: an opted-out number is skipped in every bulk campaign. The keyword message gets no automatic reply. Staff can still chat with the customer, and business events still send.

### 5.10 Import old WhatsApp Core messages (IT, server command)

Run this on the server in the bench folder. Always try a dry run first.

```sh
bench --site <your-site> relay-import-whatsapp-core \
  --source-db <old_database_name> \
  --source-password-file <file_with_db_password> \
  --source-site-label sales.example.com \
  --dry-run
```

| Option | Meaning |
| --- | --- |
| `--source-db` | The old site's database. Leave it out to read the WhatsApp Core tables of this same site. |
| `--source-host`, `--source-port`, `--source-user` | Where the old database is. The user defaults to `root`. |
| `--source-password-file` | A file with the database password. Or set `RELAY_SOURCE_DB_PASSWORD`. |
| `--source-site-label` | A fixed name for the old site. Required. It marks every imported message. |
| `--channel OLD=NEW` | Maps an old WhatsApp number to a Relay channel. Repeat it for each number. |
| `--files-dir` | The old private files folder. Media found there is copied. When the source is the same site, media found at their own URL on the site are copied too. |
| `--batch` | Messages per insert. Default 2000. |
| `--dry-run` | Counts only. Writes nothing. |
| `--undo` | Deletes everything that the import with this label created. |
| `--team` | Gives this Relay Team every imported chat that has no assignment yet. |

Steps:

1. Run with `--dry-run`. Read the counts.
2. Run again without `--dry-run`.
3. Open a few old customers in the Inbox and check the history.

What happens: each old chat is matched to a Relay contact by phone number and to the Relay channel of its number. A second run skips messages already imported and updates changed statuses. Imported messages never trigger automatic replies or opt-outs.

Imported chats use the same business type access rule as live chats. Unlinked chats are shared. The legacy assignment command below is retained for compatibility and does not grant visibility:

```sh
bench --site <your-site> relay-assign-imported-chats --source-site-label sales.example.com --team <Relay Team>
```

### 5.11 Troubleshooting

Messages are not arriving:

1. Activity & Health: is "Latest authenticated callback" recent? If not, the Hub cannot reach Core. Check the Hub has the right site URL, API key and secret of the Relay Hub Service user, and the same callback secret as Core.
2. Is the sender new? Look in Contacts > Unlinked / ambiguous senders and link the sender.
3. Does "Channel setup required" show there? Open WhatsApp > Account, turn the number on and click **Check connection**.
4. Recovery scheduling must say Active. If not, ask IT to start the Frappe scheduler and workers.
5. A staff member does not see a chat? Check their Relay role and their assignment to the enabled business type in Settings.

You cannot send:

1. The reply box says the window is closed: send an approved template.
2. The paperclip is grey: the window is closed. A file over the limit that the picker shows gets a message that names the limit.
3. "No verified channel is available for this contact": add the number with Contacts > New contact, or link the sender from Unlinked senders.
4. The message shows failed: open "..." > "Delivery failures and retry", or Activity & Health > Failed outgoing messages.
5. Campaign rows show "Skipped": read the reason. "opted out" means the customer sent STOP.

A template was rejected:

1. Open WhatsApp > Templates and click the template. Read "Reason from Meta".
2. Fix the cause: wrong category, a variable at the start or end, missing samples, or a promotion in a Utility template.
3. Click "Edit", change it and click "Submit changes", or make a new template with a new name.

### 5.12 Set up WhatsApp from Relay Core

Who: System Manager. Managers can see the state but cannot change it.

Open WhatsApp > Account. Each number shows a card. Do these tasks there:

| Task | What to do | What happens |
| --- | --- | --- |
| Add a number | Click **Add another number** (or **Connect WhatsApp**) and follow the Meta window. | The Hub connects the number. It shows on this page in a few seconds. |
| Check a number | Click **Check connection**. | The Hub asks Meta about the number and subscribes Meta's messages to Relay again if they stopped. The card shows the result and the time of the check. |
| Connect a number again | When the card says **Connect again** or **Removed by Meta**, click **Connect again** and follow the Meta window. | Meta gives Relay new access. The number keeps its chats. |
| Turn a number on or off | Use **Number is on**. | When off, Relay does not send or receive on it. When you turn it on, Relay checks it at once. |
| Templates and sync | Use **Message templates** and **Hourly Meta sync**. | Templates turns template and form management on for the number. Sync reads quality, limits and templates from Meta every hour. |
| Make a number the default | Click **Make default**. | New chats and API sends use this number when nothing else picks one. |
| Edit the profile | Click **Edit profile**. Change About, Description, Address, Email, Websites, Business category or the photo (JPEG or PNG, up to 5 MB). Click **Save profile**. | Customers see the new profile in WhatsApp. Only the fields you changed are sent. |
| Reset the PIN | Click **Reset PIN** and confirm. | The Hub sets a new two-step PIN on the number and keeps it. Nobody needs to know it. WhatsApp Business app numbers do not have this button. |
| Remove a number | Click **Remove number** and confirm. | Relay stops using the number and deregisters it, so it can move to another provider. The chats stay in Relay. |
| Disconnect the site | In Settings, click **Disconnect from Relay Hub** and confirm. | The Hub revokes this site's key. All numbers stop. Chats, contacts and settings stay. To link again, get a new setup code from your Relay provider. |

Errors show on the card or at the top of the page in plain words, such as "Meta no longer gives Relay access to this number. Connect it again."

These tasks are not on this page:

| Task | Where |
| --- | --- |
| Change the display name | Meta WhatsApp Manager. Meta reviews each name change. |
| WhatsApp groups and calls | Not available in this version. |
| Email and Telegram accounts | Settings > Telegram and Settings > Email. See [5.13](#513-set-up-telegram-and-email-from-relay-core). |

### 5.13 Set up Telegram and Email from Relay Core

Who: System Manager. Managers can see the state but cannot change it.

Open Settings > Telegram or Settings > Email. The tab shows only when the channel is on for this site. Each bot or mailbox shows a card. The card updates by itself when something changes.

| Task | What to do | What happens |
| --- | --- | --- |
| Connect a bot | In Telegram, make a bot with @BotFather and copy its token. Paste the token in **Bot token** and click **Connect bot**. | The Hub checks the token with Telegram, keeps it and tells Telegram to send the bot's messages to Relay. Relay never shows the token again. |
| Connect a mailbox | Enter the mailbox address, the SMTP server and the password, and the IMAP values when they are different. Click **Connect mailbox**. Use an app password when your mail provider has one. | The Hub signs in to SMTP and IMAP first. It keeps nothing when the sign-in fails. Relay never shows a password again. |
| Check | Click **Check connection** (bot) or **Check sign-in** (mailbox). | The Hub checks the bot with Telegram and registers its webhook again when it stopped, or it signs in to the mail server. No mail is sent or read. |
| Turn on or off | Use **Bot is on** or **Mailbox is on**. | When off, Relay does not send or receive on it. |
| Make default | Click **Make default**. | New chats use this bot or mailbox when nothing else picks one. |
| Change | Click **Rename or new token** (bot) or **Change settings** (mailbox). Leave a password field blank to keep the saved one. | A new bot token must belong to the same bot. The Hub signs in with new mailbox settings before it saves them. |
| Remove | Click **Remove bot** or **Remove mailbox** and confirm. | The Hub deletes the token or the passwords, and the bot's webhook. The chats stay in Relay. |

Notes:

- Telegram needs the Hub to have a public HTTPS address. Relay does not read Telegram by polling.
- The Hub does not connect to mail servers on private network addresses.
- Too many connects or checks in one hour are refused for a short time. Wait and try again.

## 6. What happens if

| If you... | Then... |
| --- | --- |
| delete a folder | Its chats stay in your Inbox without a folder. Other people are not affected. |
| remove a user from a business type | A Communication User loses access to that type. |
| give someone Relay Communication Manager | They see every enabled type and can prepare bulk campaigns. |
| turn off "Enable AI features" | AI pages and buttons hide and AI background work stops. Inbox, templates, campaigns, business events, the knowledge base and AI events keep working. |
| change the callback secret only in Core | The Hub's messages are rejected and no new messages arrive. Put the same secret in the Hub. |
| save a wrong Hub URL, token or account | Save connection checks with the Hub first. It shows an error and keeps the old values. |
| delete a template | Meta removes it. Rules and buttons that use it stop sending until you pick another template. |
| a customer sends STOP | The number is skipped in campaigns. You can still chat with them. They send START to opt back in. |
| a business event fails | The document still saves. The reason goes to Desk > Error Log. |
| you disable a business event rule | Nothing sends for new documents. Messages already sent stay. |
| you reply after 24 hours | Free text is blocked. Only an approved template can go out. |
| you cancel a running campaign | Rows not yet sent stop. Messages already sent stay sent. |
| you import campaign recipients again | Rows not yet sent are replaced. Sent rows stay. |
| you change or remove a number on a Contact in Desk | Messages from the old number stop going to that person at once and wait in Unlinked senders. |
| you click "Revoke identity" on a contact | That number is no longer matched to the person. New messages from it go to Unlinked senders. |
| the Hub disables a number | The next sync with the Hub disables that channel in Core. |
| you run the old message import twice | Messages already imported are skipped. Use `--undo` with the same label to remove an import. |
| two staff open the same chat | Each sees "N viewing" and who is typing, so only one replies. |
