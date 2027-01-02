// One recipient in words, and the time a campaign starts.
const OPTED_OUT = "Opted out";

export function recipientLabel(row) {
  if (row.replied_at) return "Answered";
  if (row.status === "Skipped" && row.reason === OPTED_OUT) return "Left out: wants no messages";
  return { Skipped: "Left out", Failed: "Not delivered", Pending: "Not sent yet" }[row.status] || row.status;
}

// Site time "YYYY-MM-DD HH:mm:ss" and the datetime-local input value "YYYY-MM-DDTHH:mm" hold the same wall time.
export function inputTime(value) {
  return value ? String(value).slice(0, 16).replace(" ", "T") : "";
}

export function siteTime(value) {
  return value ? `${value.replace("T", " ")}:00` : "";
}
