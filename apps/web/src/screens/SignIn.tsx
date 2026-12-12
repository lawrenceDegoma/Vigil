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
      <span className="small">Local test stack only</span>
      <button onClick={() => void as("alex@example.com")}>Test admin (Alex)</button>
      <button onClick={() => void as("sam@example.com")}>Test family (Sam)</button>
      <button onClick={() => void as("kim@example.com")}>Not on the list (Kim)</button>
    </div>
  );
}

export function SignIn({ error }: { error?: string | null }) {
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(error ?? null);

  async function google() {
    setBusy(true);
    setMessage(null);
    const { error } = await supabase.auth.signInWithOAuth({
      provider: "google",
      options: { redirectTo: returnUrl(), queryParams: { prompt: "select_account" } },
    });
    if (error) {
      setBusy(false);
      setMessage(error.message);
    }
  }

  return (
    <main className="page">
      <div className="stack" style={{ gap: 16, marginTop: "18vh" }}>
        <svg width="40" height="40" viewBox="0 0 14 14" aria-hidden="true">
          <circle cx="7" cy="7" r="5.5" fill="none" stroke="currentColor" strokeWidth="1" />
          <circle cx="7" cy="7" r="2" fill="currentColor" />
        </svg>
        <h1 className="huge" style={{ margin: 0 }}>Vigil</h1>
        <p className="lede" style={{ maxWidth: 300, fontSize: 20, lineHeight: 1.4 }}>
          Alerts and clips from your home monitor.
        </p>
      </div>
      <div className="stack push-down" style={{ gap: 16, paddingTop: 40 }}>
        {message && <p className="error" role="alert">{message}</p>}
        <button className="btn btn-cream tall" onClick={() => void google()} disabled={busy}>
          <GoogleMark />
          <span>{busy ? "Opening Google…" : "Continue with Google"}</span>
        </button>
        <p className="small" style={{ fontSize: 16, textAlign: "center" }}>
          Invite only. Use the Google account your household admin added.
        </p>
        <DevLogin onError={setMessage} />
        <Disclaimer className="disclaimer" />
      </div>
    </main>
  );
}

export function NotOnList({ email }: { email: string | null }) {
  const signOut = () => void supabase.auth.signOut();
  return (
    <main className="page">
      <header className="topbar"><span className="brand">Vigil</span></header>
      <div className="stack" style={{ gap: 18, marginTop: 64 }}>
        <h1 style={{ margin: 0, fontSize: 40, fontWeight: 300, lineHeight: 1.05, letterSpacing: "-0.02em" }}>
          This Google account isn’t on the list.
        </h1>
        <p className="lede" style={{ fontSize: 18, lineHeight: 1.45 }}>
          Vigil is invite-only. If you should have access, ask whoever set it up at home to add this
          address.
        </p>
      </div>
      {email && (
        <div className="stack" style={{
          gap: 4, marginTop: 34, padding: "16px 0", borderTop: "1px solid var(--line)",
          borderBottom: "1px solid var(--line)",
        }}>
          <span className="small" style={{ fontSize: 14 }}>Signed in as</span>
          <span className="strong-line" style={{ overflowWrap: "anywhere" }}>{email}</span>
        </div>
      )}
      <div className="stack push-down" style={{ paddingTop: 40 }}>
        <button className="btn btn-cream tall" onClick={() => {
          void supabase.auth.signOut().then(() =>
            supabase.auth.signInWithOAuth({
              provider: "google",
              options: { redirectTo: returnUrl(), queryParams: { prompt: "select_account" } },
            })
          );
        }}>
          Use another account
        </button>
        {email && <button className="btn btn-quiet" onClick={signOut}>Sign out</button>}
        <Disclaimer />
      </div>
    </main>
  );
}
