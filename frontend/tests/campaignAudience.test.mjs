import test from "node:test";
import assert from "node:assert/strict";
import { inputTime, recipientLabel, siteTime } from "../src/services/campaignAudience.js";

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
