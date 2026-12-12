import { readFileSync } from "node:fs";

export function localEnv(): Record<string, string> {
  const out: Record<string, string> = {};
  for (const line of readFileSync(new URL("../.env.development.local", import.meta.url), "utf8").split("\n")) {
    const m = /^([A-Z_]+)=(.*)$/.exec(line);
    if (m) out[m[1]!] = m[2]!;
  }
  return out;
}

export async function token(email: string): Promise<string> {
  const env = localEnv();
  const res = await fetch(`${env.VITE_SUPABASE_URL}/auth/v1/token?grant_type=password`, {
    method: "POST",
    headers: { apikey: env.VITE_SUPABASE_PUBLISHABLE_KEY!, "Content-Type": "application/json" },
    body: JSON.stringify({ email, password: env.VITE_DEV_PASSWORD }),
  });
  const body = await res.json() as { access_token?: string };
  if (!body.access_token) throw new Error(`sign-in failed for ${email}`);
  return body.access_token;
}

export async function rest(path: string, jwt: string | null, init: RequestInit = {}) {
  const env = localEnv();
  return fetch(`${env.VITE_SUPABASE_URL}${path}`, {
    ...init,
    headers: {
      apikey: env.VITE_SUPABASE_PUBLISHABLE_KEY!,
      ...(jwt ? { Authorization: `Bearer ${jwt}` } : {}),
      "Content-Type": "application/json",
      ...(init.headers ?? {}),
    },
  });
}
