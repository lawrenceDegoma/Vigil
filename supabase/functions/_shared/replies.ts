// Acknowledge by text (ADR-024): verify that a request came from Twilio, parse the
// reply, and word the answer. 1 = checking (acknowledged), 2 = false alarm.

import { safeEqual } from "./auth.ts";
import { localTime } from "./messages.ts";

export type ReplyAction = "acknowledged" | "false_positive";

export interface ReplyResult {
  status: "unknown_sender" | "limited" | "not_understood" | "no_alert" | "done" | "already";
  action?: ReplyAction;
  incident_status?: string;
  started_at?: string;
  timezone?: string;
  changed?: number;
  still_open?: number;
}

export interface ReplyDb {
  ingestSmsReply(
    sid: string,
    from: string,
    action: ReplyAction | null,
    now: Date,
  ): Promise<ReplyResult>;
}

export interface ReplyConfig {
  authToken: string;
  accountSid?: string;
  /** The exact URL configured in Twilio: it is part of the signature. */
  url: string;
}

const MAX_BODY_BYTES = 16 * 1024;

/**
 * Exact matches only: "2 minutes away" must not mark a possible seizure as a
 * false alarm. Punctuation and emoji decoration ("1.", "1️⃣") are ignored.
 */
export function parseReply(body: string): ReplyAction | null {
  const text = body.toLowerCase().replace(/[^a-z0-9 ]/g, "").replace(/\s+/g, " ").trim();
  if (["1", "checking", "im checking"].includes(text)) return "acknowledged";
  if (["2", "false alarm"].includes(text)) return "false_positive";
  return null;
}

/** Opt-out, opt-in and help words belong to Twilio and the carriers; stay silent. */
export function isCarrierKeyword(body: string): boolean {
  const text = body.toLowerCase().replace(/[^a-z]/g, "");
  return [
    "stop",
    "stopall",
    "unsubscribe",
    "cancel",
    "end",
    "quit",
    "revoke",
    "optout",
    "start",
    "yes",
    "unstop",
    "help",
    "info",
  ].includes(text);
}

/** https://www.twilio.com/docs/usage/security#validating-requests */
export async function twilioSignature(
  authToken: string,
  url: string,
  params: URLSearchParams,
): Promise<string> {
  const sorted = [...params.entries()].sort(([a, x], [b, y]) =>
    a < b ? -1 : a > b ? 1 : x < y ? -1 : x > y ? 1 : 0
  );
  const data = url + sorted.map(([k, v]) => k + v).join("");
  const enc = new TextEncoder();
  const key = await crypto.subtle.importKey(
    "raw",
    enc.encode(authToken),
    { name: "HMAC", hash: "SHA-1" },
    false,
    ["sign"],
  );
  const mac = new Uint8Array(await crypto.subtle.sign("HMAC", key, enc.encode(data)));
  return btoa(String.fromCharCode(...mac));
}

/** The text to send back, or null for silence. */
export function replyText(r: ReplyResult, now: Date): string | null {
  const alert = r.started_at
    ? `the ${localTime(new Date(r.started_at), now, r.timezone ?? "UTC")} alert`
    : "the alert";
  switch (r.status) {
    case "unknown_sender":
    case "limited":
      return null;
    case "not_understood":
      return "Vigil: sorry, I didn't understand. Reply 1 if you're checking on an alert, or 2 if " +
        "it was a false alarm.";
    case "no_alert":
      return "Vigil: there's no alert from the last 24 hours to update.";
    case "already":
      return `Vigil: ${alert} was already ${
        r.incident_status === "false_positive" ? "marked as a false alarm" : "being handled"
      }. No reminders will be sent for it.`;
    case "done": {
      if (r.action === "false_positive") {
        const more = (r.still_open ?? 0) > 0
          ? " Another alert is still open: reply 1 if you're checking."
          : "";
        return `Vigil: ${alert} is marked as a false alarm. No more reminders for it.${more}`;
      }
      const which = (r.changed ?? 1) > 1 ? `all ${r.changed} open alerts are` : `${alert} is`;
      return `Vigil: thanks, ${which} marked as being checked. No more reminders. ` +
        "Reply 2 if it was a false alarm.";
    }
  }
}

function twiml(message: string | null): Response {
  const escaped = message?.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
  const inner = escaped ? `<Message>${escaped}</Message>` : "";
  return new Response(`<?xml version="1.0" encoding="UTF-8"?><Response>${inner}</Response>`, {
    status: 200,
    headers: { "Content-Type": "text/xml", "Cache-Control": "no-store" },
  });
}

function refuse(status: number): Response {
  return new Response(null, { status, headers: { "Cache-Control": "no-store" } });
}

export async function handleReply(
  req: Request,
  db: ReplyDb,
  cfg: ReplyConfig,
  now: Date = new Date(),
): Promise<Response> {
  if (req.method !== "POST") return refuse(405);
  const given = req.headers.get("x-twilio-signature") ?? "";
  // Unconfigured means nothing can be verified, so nothing is accepted.
  if (!cfg.authToken || !given) return refuse(401);
  if (Number(req.headers.get("content-length") ?? "0") > MAX_BODY_BYTES) return refuse(413);
  const raw = new Uint8Array(await req.arrayBuffer());
  if (raw.byteLength > MAX_BODY_BYTES) return refuse(413);

  const params = new URLSearchParams(new TextDecoder().decode(raw));
  if (!safeEqual(given, await twilioSignature(cfg.authToken, cfg.url, params))) return refuse(401);
  if (cfg.accountSid && params.get("AccountSid") !== cfg.accountSid) return refuse(401);

  const sid = params.get("MessageSid") ?? "";
  const from = params.get("From") ?? "";
  const body = params.get("Body") ?? "";
  if (!/^(SM|MM)[0-9a-f]{32}$/i.test(sid)) return refuse(400);
  if (!/^\+[1-9]\d{7,14}$/.test(from) || params.has("OptOutType") || isCarrierKeyword(body)) {
    return twiml(null);
  }

  try {
    return twiml(replyText(await db.ingestSmsReply(sid, from, parseReply(body), now), now));
  } catch (e) {
    console.error(`sms reply failed: ${(e as Error).message}`);
    return twiml("Vigil: that reply couldn't be saved. Please try again.");
  }
}
