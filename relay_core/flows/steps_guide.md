# How to write a flow

A flow for flows_validate and flows_save: `{"title": "Balance confirmation", "channel": "<name from channels_list>", "nodes": [...], "settings": {...}}`. `execution_user` is who the flow runs as. Without it that is you, the signed-in user; the result shows it. It must be a Relay Communication Manager who is not a System Manager.

A flow is a list of steps (`nodes`). Each step has an `id` (small letters, digits, `_`), a `kind` and mostly a `text`. Steps run in order; `next` names another step to go on with.

## Kinds
- `input` asks a question and waits: `text`, `variable` (the name of the answer), `input_type` (`text`, `number`, `email`, `date`, `choice`, `multi_choice`, `content` for a file or photo), `choices` for a choice, `button` for the title of a long list.
- `template` is only the first step of a flow that starts from a campaign. It waits for a tap on a button of the campaign's template: `variable`, `choices: [{"label": "Yes", "next": "confirmed"}]`, one line for every button. `"next": "STOP"` opts the number out. The flow's `template_name` and `language`, beside `nodes`, name that template; a campaign with another template refuses the flow. The other languages of the template can use it when their buttons are the same.
- `reply` sends `text`. In a campaign flow it can send a `template` instead.
- `condition` goes to `then` or `otherwise` by `variable`, `operator` (`eq`, `ne`, `contains`, `is_set`, `gt`, `gte`, `lt`, `lte`) and `value`.
- `wait` waits `seconds`. `handoff` gives the chat to a person. `end` ends the flow; its `text` may be empty.
- `action`, `assign`, `ticket`, `topic`, `ai_skill` need the features of the site; flows_validate says what is missing. AI steps are not allowed in a campaign flow.

## Waiting steps (`input` and `template`)
All of this is optional, except that every waiting step of a campaign flow needs a `timeout`.
- `reminders`: up to 5, `[{"after": 30, "unit": "minutes", "text": "..."}]`. Instead of `text`: `"template": {"name": "...", "language": "en", "values": {}}`; empty values are taken from the campaign message. `unit` is `minutes`, `hours` or `days`. Each time counts from the message before it, not from the start. "Remind 2 and 5 hours after sending, end after 24 hours" is written 2, 3 and 19: `"reminders": [{"after": 2, ...}, {"after": 3, ...}], "timeout": {"after": 19, ...}`. flows_validate and flows_try return `times`, counted from sending; check them.
- `timeout`: when it is over after the last reminder: `{"after": 1, "unit": "hours", "outcome": "Accepted by silence"}` ends the flow with that result, `"next": "step_id"` in place of `outcome` goes to a step.
- `error_text`: the reply to an answer that does not fit, such as "Please select one of the given options." The flow keeps waiting, and nothing else answers.
- `wrong`: `{"limit": 3, "outcome": "Unclear answer"}` or `"next"` after that many wrong answers. Without it there is no limit.

## Results
`outcome` on an `end` or `handoff` step, on a `timeout` and on `wrong` is the word the report counts, such as "Confirmed". You choose the words.

## Values in texts
`{{reason}}` inserts an answer. In a campaign flow `{{row.body_1}}` inserts value 1 of the template's text from the person's row.

## Settings of the flow
`{"quiet_from": "21:00", "quiet_to": "08:00"}`: no reminder goes out in these hours, it moves to their end. `late_text` answers a person who replies after the end. `"colors": {"Confirmed": "green", "Not confirmed": "orange"}` gives a result its colour in the report: gray, green, orange, red or blue. All are off without a value. `"attention": {"Not confirmed": true, "Confirmed": false}` says whose answers a person has to look at. Without it that is every orange or red result, and Answered late, Not delivered, Reminder not sent, Stopped and Handed over.

## The reply window
Where the channel has one (WhatsApp: 24 hours after the person last wrote), a text reaches only people who wrote inside it. A reminder before the first answer, or a long time after it, must be an approved template. flows_validate names each step where this goes wrong.

## Order of work
1. flows_validate, then flows_try with every button, with silence, and with a wrong answer.
2. flows_save with a request_key. Show the user the steps in plain words.
3. flows_publish with action publish, then enable, after the user's yes.
4. For a campaign: flows_turn_on in place of 2 and 3, then campaigns_create with template, rows and `flow` (its `reply_window_hours` only counts replies and follows the flow's own times); then campaigns_validate and campaigns_control as for every campaign. campaigns_read counts the results, campaigns_attention lists who needs somebody, campaigns_answers everybody.
5. A campaign keeps the version of the flow it was set up with; a later change does not reach it. Disabling the flow ends its open runs.
