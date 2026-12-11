// POST /functions/v1/sms-reply   (Twilio "a message comes in" webhook; verify_jwt = false)
// Every request must carry a valid X-Twilio-Signature made with our auth token.
// A household member replies to an alert: 1 = checking, 2 = false alarm (ADR-024).

import { Db } from "../_shared/db.ts";
import { handleReply } from "../_shared/replies.ts";

const db = Db.fromEnv();
const cfg = {
  authToken: Deno.env.get("TWILIO_AUTH_TOKEN") ?? "",
  accountSid: Deno.env.get("TWILIO_ACCOUNT_SID") || undefined,
  url: Deno.env.get("TWILIO_REPLY_URL") || `${Deno.env.get("SUPABASE_URL")}/functions/v1/sms-reply`,
};

Deno.serve((req) => handleReply(req, db, cfg));
