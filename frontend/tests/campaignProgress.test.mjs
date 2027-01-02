import test from "node:test";
import assert from "node:assert/strict";
import { applyProgress, approvedTemplates, shownCounters, campaignMessage, mergeCampaign, messageTypes, missingMapping, percent, placeholders, pollOptions, quickReplies, windowNotice } from "../src/services/campaignProgress.js";

test("progress events merge counters only for the open campaign", () => {
  const campaign = { name: "Winter launch Oct 2026", status: "Running", counts: { total: 5000, sent: 10 } };
  const next = applyProgress(campaign, { name: "Winter launch Oct 2026", status: "Completed", counts: { sent: 4990, read: 12 } });
  assert.deepEqual(next.counts, { total: 5000, sent: 4990, read: 12 });
  assert.equal(next.status, "Completed");
  assert.equal(applyProgress(campaign, { name: "Another campaign", counts: { sent: 1 } }), campaign);
  assert.equal(percent(2500, 5000), 50);
  assert.equal(percent(1, 0), 0);
});

test("mapping reports missing values", () => {
  const fields = [{ key: "header_media", label: "Header image URL" }, { key: "body:name", label: "Body value name" }];
  assert.deepEqual(missingMapping(fields, {}), ["Phone number"]);
  assert.deepEqual(missingMapping(fields, { phone: "Mobile", fields: { "body:name": "Name" }, fixed: { header_media: " " } }), ["Header image URL"]);
  assert.deepEqual(missingMapping(fields, { phone: "Mobile", fields: { "body:name": "Name" }, fixed: { header_media: "https://cdn.example/a.jpg" } }), []);
});

test("a progress re-read refreshes errors and issues but keeps rows paged past the first page", () => {
  const rows = (count) => Array.from({ length: count }, (_, index) => ({ sheet_row: index + 2 }));
  const fresh = { name: "Winter launch Oct 2026", last_error: "Hub rejected this operation: queue is full", issues: [{ reason: "Opted out", count: 3 }], recipients: rows(50), next: 51 };
  assert.equal(mergeCampaign({ name: "Winter launch Oct 2026", recipients: rows(20) }, fresh), fresh);
  const paged = mergeCampaign({ name: "Winter launch Oct 2026", recipients: rows(100), next: 101 }, fresh);
  assert.equal(paged.last_error, fresh.last_error);
  assert.deepEqual(paged.issues, fresh.issues);
  assert.equal(paged.recipients.length, 100);
  assert.equal(paged.next, 101);
  const other = { name: "Another campaign" };
  assert.equal(mergeCampaign(other, fresh), other);
});

test("approved templates are read across every Hub page", async () => {
  const pages = {
    "": { data: [{ name: "a", status: "APPROVED" }, { name: "b", status: "PENDING" }], paging: { cursors: { after: "p2" }, has_more: true } },
    p2: { data: [{ name: "c", status: "APPROVED" }], paging: { cursors: { after: "p3" }, has_more: false } },
  };
  const seen = [];
  const rows = await approvedTemplates(async (after) => { seen.push(after); return pages[after]; });
  assert.deepEqual(rows.map((row) => row.name), ["a", "c"]);
  assert.deepEqual(seen, ["", "p2"]);
});

test("text and media campaigns follow the registry kinds and fill sheet columns", () => {
  assert.deepEqual(messageTypes(["photo", "voice", "document"]).map((row) => row.value), ["template", "poll", "text", "photo", "document"]);
  assert.deepEqual(campaignMessage("text", " Hi {{Name}} "), { kind: "text", body: "Hi {{Name}}" });
  assert.deepEqual(campaignMessage("photo", ""), { kind: "photo", caption: "" });
  assert.deepEqual(placeholders("Hi {{Name}}, order {{ Order No }} for {{Name}}"), ["Name", "Order No"]);
  assert.deepEqual(placeholders(""), []);
});

test("a poll campaign maps quick reply buttons and takes one option per line", () => {
  const template = { components: [{ type: "BODY", text: "Hi" }, { type: "BUTTONS", buttons: [
    { type: "QUICK_REPLY", text: "Vote Now" }, { type: "URL", text: "Visit" }, { type: "QUICK_REPLY", text: "Opt out" }] }] };
  assert.deepEqual(quickReplies(template), ["Vote Now", "Opt out"]);
  assert.deepEqual(quickReplies({ components: [{ type: "BODY", text: "Hi" }] }), []);
  assert.deepEqual(pollOptions(" Small \n\nLarge\n "), ["Small", "Large"]);
});

test("the reply window preflight counts numbers and warns about the rest", () => {
  assert.equal(windowNotice(null), "");
  assert.equal(windowNotice({ open: 3, closed: 0 }), "3 of 3 people wrote to you in the last 24 hours and will get this message.");
  assert.match(windowNotice({ open: 0, closed: 4 }), /^None of these 4 people .* Use an approved template instead\.$/);
  assert.match(windowNotice({ open: 1, closed: 1200 }), /^1 of 1,201 people.*The other 1,200 will be skipped\. Use an approved template to reach everyone\.$/);
});

test("a draft shows only the people count and any skipped rows; a started campaign shows every counter", () => {
  assert.deepEqual(shownCounters("Draft", { total: 4, skipped: 0 }).map(([key]) => key), ["total"]);
  assert.deepEqual(shownCounters("Draft", { total: 4, skipped: 6 }).map(([key]) => key), ["total", "skipped"]);
  assert.equal(shownCounters("Running", { total: 4 }).length, 8);
});
