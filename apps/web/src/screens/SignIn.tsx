import { useState } from "react";
import { Disclaimer } from "../components/bits";
import { returnUrl, supabase } from "../lib/supabase";

function GoogleMark() {
  return (
    <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4"
      strokeLinecap="round" aria-hidden="true">
      <path d="M20 12.2A8 8 0 1 1 17.4 6.1" />
      <path d="M20 12h-7" />
    </svg>
  );
}

function google() {
  return supabase.auth.signInWithOAuth({
    provider: "google",
    options: { redirectTo: returnUrl(), queryParams: { prompt: "select_account" } },
  });
}

// Local development only: the seeded fake users of `npm run dev:seed`. Vite removes this
// branch from real builds (import.meta.env.DEV is false), and vite.config.ts refuses to
// build with VITE_DEV_LOGIN set.
const devLogin = import.meta.env.DEV && import.meta.env.VITE_DEV_LOGIN === "yes";

function DevLogin({ onError }: { onError: (m: string) => void }) {
  if (!devLogin) return null;
  const as = async (email: string) => {
    const { error } = await supabase.auth.signInWithPassword({
      email,
      password: String(import.meta.env.VITE_DEV_PASSWORD ?? ""),
    });
    if (error) onError(error.message);
  };
  return (
    <div className="sheet" aria-label="Local test sign-in">
      <span className="dim" style={{ fontSize: 14 }}>Local test stack only</span>
      <button className="btn" onClick={() => void as("alex@example.com")}>Test admin (Alex)</button>
      <button className="btn" onClick={() => void as("sam@example.com")}>Test family (Sam)</button>
      <button className="btn" onClick={() => void as("kim@example.com")}>Not on the list (Kim)</button>
    </div>
  );
}

export function SignIn({ error }: { error?: string | null }) {
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(error ?? null);

  async function start() {
    setBusy(true);
    setMessage(null);
    const { error } = await google();
    if (error) {
      setBusy(false);
      setMessage(error.message);
    }
  }

  return (
    <main className="page" style={{ paddingBottom: 32 }}>
      <div style={{ marginTop: "20vh" }}>
        <svg width="40" height="40" viewBox="0 0 14 14" aria-hidden="true">
          <circle cx="7" cy="7" r="5.5" fill="none" stroke="currentColor" strokeWidth="1" />
          <circle cx="7" cy="7" r="2" fill="currentColor" />
        </svg>
        <h1 className="wordmark">Vigil</h1>
      </div>
      <div className="stack push" style={{ gap: 24, paddingTop: 40 }}>
        {message && <p className="error" role="alert">{message}</p>}
        <button className="btn cream" onClick={() => void start()} disabled={busy}>
          <GoogleMark />
          {busy ? "Opening Google…" : "Continue with Google"}
        </button>
        <DevLogin onError={setMessage} />
        <Disclaimer />
      </div>
    </main>
  );
}

export function NotOnList({ email }: { email: string | null }) {
  return (
    <main className="page" style={{ paddingBottom: 32 }}>
      <header className="topbar"><span className="brand">Vigil</span></header>
      <h1 className="headline" style={{ marginTop: 56, fontSize: 36 }}>This Google account isn’t on the list</h1>
      {email && <p className="meta" style={{ overflowWrap: "anywhere" }}>{email}</p>}
      <p className="meta" style={{ marginTop: 20 }}>Ask whoever set up Vigil to add it.</p>
      <div className="stack push" style={{ paddingTop: 40 }}>
        <button className="btn cream" onClick={() => void supabase.auth.signOut().then(google)}>
          Use another account
        </button>
        {email && <button className="btn" onClick={() => void supabase.auth.signOut()}>Sign out</button>}
        <Disclaimer />
      </div>
    </main>
  );
}
