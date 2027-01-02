import test from "node:test";
import assert from "node:assert/strict";
import { applyGroupPathToSegments, audienceSummary, cleanAudience, dropContact, emptyAudience, hasAudienceChoice, inputTime, missingValues, parseCampaignGroupQuery,
  pickContact, recipientLabel, siteTime } from "../src/services/campaignAudience.js";

test("a recipient is said in plain words", () => {
  assert.equal(recipientLabel({ status: "Skipped", reason: "Opted out" }), "Left out: wants no messages");
  assert.equal(recipientLabel({ status: "Skipped", reason: "Invalid phone number" }), "Left out");
  assert.equal(recipientLabel({ status: "Failed" }), "Not delivered");
  assert.equal(recipientLabel({ status: "Read" }), "Read");
  assert.equal(recipientLabel({ status: "Read", replied_at: "2026-10-27 10:00:00" }), "Answered");
});

test("the schedule keeps the site wall time between the input and the server", () => {
  assert.equal(inputTime("2026-10-28 09:30:00"), "2026-10-28T09:30");
  assert.equal(siteTime("2026-10-28T09:30"), "2026-10-28 09:30:00");
  assert.equal(siteTime(""), "");
});

test("the choice of people sends no empty value, and nobody is chosen until somebody says who", () => {
  const audience = { ...emptyAudience(), doctype: "Customer", segments: { territory: "North", area: "" }, number: "98 76-5" };
  assert.deepEqual(cleanAudience(audience), { doctype: "Customer", number: "98765", segments: { territory: "North" } });
  assert.deepEqual(cleanAudience({ ...audience, doctype: "" }), { number: "98765" }, "A group belongs to its business type");
  assert.equal(hasAudienceChoice(emptyAudience(), false), false);
  assert.equal(hasAudienceChoice(emptyAudience(), true), true);
  assert.equal(hasAudienceChoice({ ...emptyAudience(), exclude: ["CON-1"] }, false), false, "Leaving out chooses nobody");
});

test("a person is added or left out, never both", () => {
  const added = pickContact(emptyAudience(), "CON-1", "include");
  const left = pickContact(added, "CON-1", "exclude");
  assert.deepEqual([left.include, left.exclude], [[], ["CON-1"]]);
  assert.deepEqual(dropContact(left, "CON-1", "exclude").exclude, []);
});

test("how many people fit is one plain sentence", () => {
  assert.equal(audienceSummary({ count: 0, opted_out: 0 }), "Nobody fits this choice.");
  assert.equal(audienceSummary({ count: 1, opted_out: 0 }), "1 mobile number fits.");
  assert.equal(audienceSummary({ count: 1204, opted_out: 3 }), "1,204 mobile numbers fit. 3 want no messages and are left out.");
});

test("the group of the inbox link becomes the group fields of its business type", () => {
  const link = parseCampaignGroupQuery('#/whatsapp?tab=campaigns&business_type=Customer&group_path=["North","Erode"]&group_fields=["territory","area"]');
  const type = { segments: [{ field: "area" }, { field: "territory" }] };
  assert.deepEqual(applyGroupPathToSegments(type, link.groupPath, link.groupFields), { territory: "North", area: "Erode" });
  assert.equal(parseCampaignGroupQuery("#/whatsapp?tab=campaigns"), null);
  assert.deepEqual(missingValues([{ key: "BODY:0:1", label: "Name" }], { fields: {}, fixed: {} }), ["Name"]);
});
