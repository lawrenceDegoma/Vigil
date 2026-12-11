import { assert, assertEquals, assertStringIncludes } from "jsr:@std/assert@1.0.13";
import {
  handleReply,
  isCarrierKeyword,
  parseReply,
  type ReplyAction,
  type ReplyDb,
  type ReplyResult,
  replyText,
  twilioSignature,
} from "./replies.ts";

const URL_ = "https://example.test/functions/v1/sms-reply";
const TOKEN = "test-auth-token";
const ACCOUNT = "AC" + "0".repeat(32);
const now = new Date("2026-11-20T05:45:00Z"); // 9:45 PM, Nov 19, in Los Angeles
const done: ReplyResult = {
  status: "done",
  action: "acknowledged",
  incident_status: "acknowledged",
  started_at: "2026-11-20T05:41:00Z",
  timezone: "America/Los_Angeles",
  changed: 1,
  still_open: 0,
};

class FakeDb implements ReplyDb {
  calls: { sid: string; from: string; action: ReplyAction | null }[] = [];
  constructor(private result: ReplyResult | Error = done) {}
  ingestSmsReply(sid: string, from: string, action: ReplyAction | null) {
    this.calls.push({ sid, from, action });
    return this.result instanceof Error
      ? Promise.reject(this.result)
      : Promise.resolve(this.result);
  }
}

const message = (extra: Record<string, string> = {}) => ({
  MessageSid: "SM" + "a".repeat(32),
  AccountSid: ACCOUNT,
  From: "+15555550102",
  To: "+18005550100",
  Body: "1",
  ...extra,
});

async function post(
  db: ReplyDb,
  fields: Record<string, string>,
  opts: { token?: string; url?: string; signature?: string | null } = {},
) {
  const params = new URLSearchParams(fields);
  const signature = opts.signature === undefined
    ? await twilioSignature(opts.token ?? TOKEN, opts.url ?? URL_, params)
    : opts.signature;
  const headers: Record<string, string> = { "Content-Type": "application/x-www-form-urlencoded" };
  if (signature !== null) headers["X-Twilio-Signature"] = signature;
  const req = new Request(URL_, { method: "POST", headers, body: params.toString() });
  return await handleReply(req, db, { authToken: TOKEN, accountSid: ACCOUNT, url: URL_ }, now);
}

Deno.test("signature matches Twilio's published example", async () => {
  // https://www.twilio.com/docs/usage/security (example request and token)
  const params = new URLSearchParams({
    CallSid: "CA1234567890ABCDE",
    Caller: "+14158675309",
    Digits: "1234",
    From: "+14158675309",
    To: "+18005551212",
  });
  assertEquals(
    await twilioSignature("12345", "https://mycompany.com/myapp.php?foo=1&bar=2", params),
    "RSOYDt4T1cUTdK1PDd93/VVr8B8=",
  );
});

Deno.test("only exact replies count", () => {
  for (const s of ["1", " 1 ", "1.", "1!", "1️⃣", "Checking", "I'm checking"]) {
    assertEquals(parseReply(s), "acknowledged", s);
  }
  for (const s of ["2", "2.", "False alarm", "FALSE ALARM!"]) {
    assertEquals(parseReply(s), "false_positive", s);
  }
  for (
    const s of [
      "",
      "2 minutes away",
      "1 or 2?",
      "12",
      "21",
      "is this a false alarm?? not sure",
      "not a false alarm",
      "yes",
      "ok",
      "Liked “Vigil URGENT: ... Reply 1 = checking, 2 = false alarm.”",
    ]
  ) assertEquals(parseReply(s), null, s);
});

Deno.test("a signed reply is recorded and answered", async () => {
  const db = new FakeDb();
  const res = await post(db, message());
  assertEquals(res.status, 200);
  assertEquals(res.headers.get("content-type"), "text/xml");
  assertEquals(
    await res.text(),
    '<?xml version="1.0" encoding="UTF-8"?><Response><Message>Vigil: thanks, the 9:41 PM alert ' +
      "is marked as being checked. No more reminders. Reply 2 if it was a false alarm." +
      "</Message></Response>",
  );
  assertEquals(db.calls, [{
    sid: "SM" + "a".repeat(32),
    from: "+15555550102",
    action: "acknowledged",
  }]);
});

Deno.test("anything not signed by Twilio with our token is refused", async () => {
  const db = new FakeDb();
  const signed = message();
  const signature = await twilioSignature(TOKEN, URL_, new URLSearchParams(signed));
  const bad = [
    await post(db, signed, { signature: null }),
    await post(db, signed, { signature: "AAAA" }),
    await post(db, signed, { token: "another-token" }),
    await post(db, signed, { url: "https://elsewhere.test/functions/v1/sms-reply" }),
    await post(db, { ...signed, From: "+15555550999" }, { signature }), // tampered
    await post(db, { ...signed, Body: "2" }, { signature }), // tampered
    await post(db, message({ AccountSid: "AC" + "1".repeat(32) })), // another account
  ];
  for (const res of bad) {
    assertEquals(res.status, 401);
    assertEquals(await res.text(), "");
  }
  const req = new Request(URL_, {
    method: "POST",
    headers: { "X-Twilio-Signature": "AAAA" },
  });
  assertEquals((await handleReply(req, db, { authToken: "", url: URL_ }, now)).status, 401);
  assertEquals(
    (await handleReply(new Request(URL_), db, { authToken: TOKEN, url: URL_ })).status,
    405,
  );
  assertEquals((await post(db, message({ Body: "x".repeat(20_000) }))).status, 413);
  assertEquals(db.calls, []);
});

Deno.test("opt-out words and unknown senders get silence", async () => {
  const db = new FakeDb();
  for (const Body of ["STOP", "stop.", "Help", "START", "unsubscribe"]) {
    assert(isCarrierKeyword(Body));
    assertStringIncludes(await (await post(db, message({ Body }))).text(), "<Response></Response>");
  }
  await (await post(db, message({ Body: "hi", OptOutType: "STOP" }))).text();
  await (await post(db, message({ From: "12345" }))).text();
  assertEquals(db.calls, []);
  for (const status of ["unknown_sender", "limited"] as const) {
    const res = await post(new FakeDb({ status }), message());
    assertStringIncludes(await res.text(), "<Response></Response>");
  }
});

Deno.test("a failed save asks for another try and leaks nothing", async () => {
  const quiet = console.error;
  console.error = () => {};
  try {
    const res = await post(new FakeDb(new Error("db password is hunter2")), message());
    const text = await res.text();
    assertStringIncludes(text, "Please try again");
    assert(!text.includes("hunter2"));
  } finally {
    console.error = quiet;
  }
});

Deno.test("answers are plain, short and never a diagnosis", () => {
  const results: ReplyResult[] = [
    { status: "not_understood" },
    { status: "no_alert" },
    done,
    { ...done, changed: 2 },
    { ...done, action: "false_positive", incident_status: "false_positive" },
    { ...done, action: "false_positive", incident_status: "false_positive", still_open: 1 },
    { ...done, status: "already" },
    { ...done, status: "already", incident_status: "false_positive" },
  ];
  for (const r of results) {
    const m = replyText(r, now)!;
    assert(/^Vigil: [\x20-\x7e]+$/.test(m), m);
    assert(m.length <= 160, `${m.length}: ${m}`);
    assert(!/seizure|diagnos|treat/i.test(m), m);
  }
  assertStringIncludes(replyText({ ...done, changed: 2 }, now)!, "all 2 open alerts are marked");
  assertStringIncludes(
    replyText({ ...done, action: "false_positive", still_open: 1 }, now)!,
    "Another alert is still open",
  );
});
