import { createClient, type SupabaseClient } from "@supabase/supabase-js";

// Read any sign-in error Supabase put in the URL before the client tidies the URL up.
// With sign-ups disabled, a Google account that matches no invited user comes back as
// error_code=signup_disabled.
function readRedirectError(): { code: string; description: string } | null {
  const q = new URLSearchParams(window.location.search);
  const h = new URLSearchParams(window.location.hash.replace(/^#/, ""));
  const err = q.get("error") ?? h.get("error");
  if (!err) return null;
  return {
    code: q.get("error_code") ?? h.get("error_code") ?? err,
    description: q.get("error_description") ?? h.get("error_description") ?? "",
  };
}

export const redirectError = readRedirectError();
if (redirectError) {
  window.history.replaceState(null, "", window.location.pathname);
}

const url = import.meta.env.VITE_SUPABASE_URL as string | undefined;
const key = import.meta.env.VITE_SUPABASE_PUBLISHABLE_KEY as string | undefined;

export const configured = Boolean(url && key);

export const supabase: SupabaseClient = createClient(
  url ?? "http://invalid.localhost",
  key ?? "missing",
  {
    auth: {
      flowType: "pkce",
      detectSessionInUrl: true,
      persistSession: true,
      autoRefreshToken: true,
    },
  },
);

/** Where Google should send people back to: this page, without any route or query. */
export function returnUrl(): string {
  return window.location.origin + window.location.pathname;
}
