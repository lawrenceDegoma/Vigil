// Fake household for working on the portal against the LOCAL Supabase stack.
//   npm run dev:seed                  # an open alert plus a month of handled ones
//   npm run dev:seed -- --quiet       # nothing open
//   npm run dev:seed -- --offline     # the monitor stopped checking in two hours ago
// Everything here is invented: example.com users, +1555 numbers, a generated test-pattern
// clip. Refuses to run against anything but 127.0.0.1 / localhost.
// Writes apps/web/.env.development.local (gitignored; dev server only) with the local keys and a throwaway password.

import postgres from "npm:postgres@3.4.9";

const API = Deno.env.get("API_URL") ?? "";
const SERVICE = Deno.env.get("SERVICE_ROLE_KEY") ?? "";
const PUBLISHABLE = Deno.env.get("PUBLISHABLE_KEY") ?? Deno.env.get("ANON_KEY") ?? "";
const DB_URL = Deno.env.get("DB_URL") ?? "postgresql://postgres:postgres@127.0.0.1:54322/postgres";
for (const u of [API, DB_URL]) {
  const host = new URL(u.replace(/^postgresql:/, "http:")).hostname;
  if (host !== "127.0.0.1" && host !== "localhost") throw new Error(`refusing non-local target ${host}`);
}
if (!SERVICE || !PUBLISHABLE) throw new Error("run via `npm run dev:seed` (reads `supabase status`)");

const quiet = Deno.args.includes("--quiet");
const offline = Deno.args.includes("--offline");
const HOUSEHOLD = "0e000000-0000-4000-8000-00000000d0e5";
const DEVICE = "0e000000-0000-4000-8000-0000000de71c";
const EMAILS = { alex: "alex@example.com", sam: "sam@example.com", kim: "kim@example.com" };
const password = crypto.randomUUID();
const sql = postgres(DB_URL, { max: 2, onnotice: () => {} });
const admin = { apikey: SERVICE, Authorization: `Bearer ${SERVICE}` };

async function sha256(data: Uint8Array): Promise<string> {
  const d = await crypto.subtle.digest("SHA-256", data);
  return [...new Uint8Array(d)].map((b) => b.toString(16).padStart(2, "0")).join("");
}

async function user(email: string): Promise<string> {
  const old = await sql`select id from auth.users where email = ${email}`;
  for (const r of old) {
    await fetch(`${API}/auth/v1/admin/users/${r.id}`, { method: "DELETE", headers: admin }).then((x) => x.body?.cancel());
  }
  const res = await fetch(`${API}/auth/v1/admin/users`, {
    method: "POST",
    headers: { ...admin, "Content-Type": "application/json" },
    body: JSON.stringify({ email, password, email_confirm: true }),
  });
  const body = await res.json();
  if (!res.ok) throw new Error(JSON.stringify(body));
  return body.id;
}

// ---------------------------------------------------------------- reset
const oldClips = await sql`select f.storage_path from public.clip_files f
  join public.clips c on c.id = f.clip_id where c.household_id = ${HOUSEHOLD}`;
if (oldClips.length) {
  await fetch(`${API}/storage/v1/object/incident-clips`, {
    method: "DELETE",
    headers: { ...admin, "Content-Type": "application/json" },
    body: JSON.stringify({ prefixes: oldClips.map((r) => r.storage_path) }),
  }).then((x) => x.body?.cancel());
}
await sql`delete from public.households where id = ${HOUSEHOLD}`;
const alex = await user(EMAILS.alex);
const sam = await user(EMAILS.sam);
await user(EMAILS.kim); // signs in fine but belongs to no household

// ---------------------------------------------------------------- household
const now = Date.now();
const t = (secondsAgo: number) => new Date(now - secondsAgo * 1000).toISOString();
const MIN = 60, HOUR = 3600, DAY = 86400;

await sql`insert into public.households (id, name) values (${HOUSEHOLD}, 'Test home')`;
await sql`insert into public.household_settings (household_id, timezone)
          values (${HOUSEHOLD}, 'America/Los_Angeles')`;
const [mAlex] = await sql`insert into public.memberships (household_id, user_id, role, display_name)
  values (${HOUSEHOLD}, ${alex}, 'admin', 'Alex') returning id`;
const [mSam] = await sql`insert into public.memberships (household_id, user_id, role, display_name)
  values (${HOUSEHOLD}, ${sam}, 'family', 'Sam') returning id`;
const [cAlex] = await sql`insert into public.notification_contacts (membership_id, phone_e164, verified_at)
  values (${mAlex.id}, '+15555550101', now()) returning id`;
const [cSam] = await sql`insert into public.notification_contacts (membership_id, phone_e164, verified_at)
  values (${mSam.id}, '+15555550102', now()) returning id`;

const beat = offline ? t(2 * HOUR + 4 * MIN) : t(40);
await sql`insert into public.devices (id, household_id, device_key, name, subject_name, token_hash,
            last_heartbeat_at, last_status, software_version)
  values (${DEVICE}, ${HOUSEHOLD}, 'dev-livingroom', 'Living room', 'Rex',
          ${await sha256(new TextEncoder().encode(crypto.randomUUID()))}, ${beat}, 'online', '0.4.0')`;
for (const [ago, temp] of [[25 * MIN, 62.8], [10 * MIN, 63.9], [0, 64.2]] as const) {
  const at = offline ? t(2 * HOUR + 4 * MIN + ago) : t(40 + ago);
  await sql`insert into public.device_health (device_id, received_at, sent_at, camera_ok, detector_ok,
              maintenance, fps, temperature_c, payload)
    values (${DEVICE}, ${at}, ${at}, true, true, false, 14.97, ${temp},
            ${sql.json({ detector: { ok: true, rule_version: "ae6f48a3" }, camera: { ok: true } })})`;
}

// ---------------------------------------------------------------- a generated clip
const clipFile = await Deno.makeTempFile({ suffix: ".mp4" });
const ff = await new Deno.Command("ffmpeg", {
  args: ["-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=15",
    "-t", "20", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-movflags", "+faststart", clipFile],
}).output();
if (!ff.success) throw new Error(new TextDecoder().decode(ff.stderr));
const clipBytes = await Deno.readFile(clipFile);
await Deno.remove(clipFile);
const clipSha = await sha256(clipBytes);

async function clip(incident: string, startAgo: number, seconds: number, expiresInDays: number) {
  const id = crypto.randomUUID();
  const path = `${HOUSEHOLD}/${DEVICE}/${id}/part-000.mp4`;
  const up = await fetch(`${API}/storage/v1/object/incident-clips/${path}`, {
    method: "POST",
    headers: { ...admin, "Content-Type": "video/mp4" },
    body: clipBytes,
  });
  if (!up.ok) throw new Error(`upload: ${up.status} ${await up.text()}`);
  await up.body?.cancel();
  // Pre-event buffer of 20 s; never in the future (a just-opened alert's clip is still short).
  seconds = Math.min(seconds, startAgo + 10);
  const uploaded = t(Math.max(5, startAgo - seconds + 20 - 30));
  await sql`insert into public.clips (id, household_id, device_id, started_at, ended_at, bytes, sha256,
              uploaded_at, expires_at, part_count)
    values (${id}, ${HOUSEHOLD}, ${DEVICE}, ${t(startAgo + 20)}, ${t(startAgo + 20 - seconds)},
            ${clipBytes.length}, ${clipSha}, ${uploaded},
            ${new Date(now + expiresInDays * DAY * 1000).toISOString()}, 1)`;
  await sql`insert into public.clip_files (clip_id, part_index, storage_path, bytes, sha256, uploaded_at)
    values (${id}, 0, ${path}, ${clipBytes.length}, ${clipSha}, ${uploaded})`;
  await sql`insert into public.clip_incidents (clip_id, incident_id) values (${id}, ${incident})`;
}

// ---------------------------------------------------------------- incidents
interface Spec {
  ago: number;
  seconds: number;
  signal: "convulsion" | "vomiting";
  status: string;
  clip?: number; // clip length, seconds
  actions?: { after: number; who: string; action: string; note?: string }[];
}
const specs: Spec[] = [
  {
    ago: 4 * HOUR + 9 * MIN, seconds: 34, signal: "convulsion", status: "false_positive", clip: 161,
    actions: [
      { after: 2 * MIN, who: sam, action: "false_positive", note: "By text reply" },
      { after: 11 * MIN, who: alex, action: "note", note: "Watched it. Rex was scratching his ear on the rug, and Sam was right there with him." },
    ],
  },
  {
    ago: DAY + 2 * HOUR, seconds: 6, signal: "vomiting", status: "checked",
    actions: [{ after: 6 * MIN, who: alex, action: "checked" }],
  },
  {
    ago: 2 * DAY + 10 * HOUR, seconds: 31, signal: "convulsion", status: "false_positive", clip: 150,
    actions: [
      { after: 1 * MIN, who: alex, action: "acknowledged", note: "By text reply" },
      { after: 9 * MIN, who: alex, action: "false_positive" },
    ],
  },
  {
    ago: 16 * DAY + 3 * HOUR, seconds: 30, signal: "convulsion", status: "false_positive",
    actions: [{ after: 3 * MIN, who: alex, action: "false_positive", note: "By text reply" }],
  },
];
if (!quiet) specs.unshift({ ago: 3 * MIN, seconds: 38, signal: "convulsion", status: "open", clip: 154 });

for (const s of specs) {
  const id = crypto.randomUUID();
  const severity = s.signal === "convulsion" ? "urgent" : "warning";
  const alerted = t(s.ago - 25);
  const last = s.actions?.filter((a) => a.action !== "note").at(-1);
  await sql`insert into public.incidents (id, household_id, device_id, signal_type, severity, status,
              started_at, ended_at, confidence, rule_version, features, last_event_at,
              first_received_at, alerted_at, alerted_severity, status_changed_at, status_changed_by)
    values (${id}, ${HOUSEHOLD}, ${DEVICE}, ${s.signal}, ${severity}, ${s.status}, ${t(s.ago)},
            ${t(s.ago - s.seconds)}, 0.8, 'ae6f48a3', '{}'::jsonb, ${t(s.ago - s.seconds)}, ${alerted},
            ${alerted}, ${severity}, ${last ? t(s.ago - last.after) : null}, ${last?.who ?? null})`;
  for (const [contact, phone] of [[cAlex.id, "+15555550101"], [cSam.id, "+15555550102"]]) {
    await sql`insert into public.notifications (household_id, incident_id, device_id, contact_id, to_e164,
                kind, round, dedup_key, status, not_before, attempts, provider, sent_at, created_at)
      values (${HOUSEHOLD}, ${id}, ${DEVICE}, ${contact}, ${phone}, 'incident_alert', 1,
              ${`dev:${id}:${contact}`}, 'sent', ${alerted}, 1, 'mock', ${t(s.ago - 27)}, ${alerted})`;
  }
  for (const a of s.actions ?? []) {
    await sql`insert into public.incident_actions (incident_id, household_id, actor_id, action, note, created_at)
      values (${id}, ${HOUSEHOLD}, ${a.who}, ${a.action}, ${a.note ?? null}, ${t(s.ago - a.after)})`;
  }
  if (s.clip) await clip(id, s.ago, s.clip, 30 - Math.floor(s.ago / DAY));
}
await sql.end();

const envPath = new URL("../.env.development.local", import.meta.url);
await Deno.writeTextFile(
  envPath,
  [
    "# Local stack only (npm run dev:seed). Gitignored.",
    `VITE_SUPABASE_URL=${API}`,
    `VITE_SUPABASE_PUBLISHABLE_KEY=${PUBLISHABLE}`,
    "VITE_DEV_LOGIN=yes",
    `VITE_DEV_PASSWORD=${password}`,
    "",
  ].join("\n"),
  { mode: 0o600 },
);
console.log(
  `seeded: ${specs.length} alerts${quiet ? "" : " (one open)"}${offline ? ", monitor offline" : ""}; ` +
    "test users alex (admin), sam (family), kim (no household); wrote apps/web/.env.development.local",
);
