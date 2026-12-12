import { useCallback, useEffect, useState } from "react";
import { AccountButton, Disclaimer, MonitorGlyph, useMedia, useNow } from "./components/bits";
import type { MonitorState } from "./lib/api";
import { LIST_DAYS, loadList, loadMe, loadMembers, loadMonitor } from "./lib/api";
import type { ListItem, Me, Member } from "./lib/model";
import { DEVICE_LABEL } from "./lib/model";
import { href, useRoute } from "./lib/route";
import { configured, redirectError, supabase } from "./lib/supabase";
import { AlertPage } from "./screens/Alert";
import { AlertList, Home, type HouseholdData, monitorSentence } from "./screens/Home";
import { MonitorPage } from "./screens/Monitor";
import { NotOnList, SignIn } from "./screens/SignIn";

type Phase =
  | { kind: "loading" }
  | { kind: "signedOut"; error: string | null }
  | { kind: "notOnList"; email: string | null }
  | { kind: "ready"; me: Me }
  | { kind: "failed"; message: string };

function initialPhase(): Phase {
  if (!redirectError) return { kind: "loading" };
  // Sign-ups are off, so a Google account that matches no invited person lands here.
  if (/signup|not allowed/i.test(`${redirectError.code} ${redirectError.description}`)) {
    return { kind: "notOnList", email: null };
  }
  return { kind: "signedOut", error: `Sign-in didn’t work: ${redirectError.description || redirectError.code}` };
}

export function App() {
  const [phase, setPhase] = useState<Phase>(initialPhase);

  useEffect(() => {
    if (!configured) return;
    let cancelled = false;
    const resolve = async (signedIn: boolean) => {
      if (!signedIn) {
        setPhase((p) => (p.kind === "notOnList" || p.kind === "signedOut" ? p : { kind: "signedOut", error: null }));
        return;
      }
      try {
        const me = await loadMe();
        if (cancelled) return;
        if (me) setPhase({ kind: "ready", me });
        else {
          const { data } = await supabase.auth.getUser();
          setPhase({ kind: "notOnList", email: data.user?.email ?? null });
        }
      } catch (e) {
        if (!cancelled) setPhase({ kind: "failed", message: (e as Error).message });
      }
    };
    const { data: sub } = supabase.auth.onAuthStateChange((event, session) => {
      if (event === "TOKEN_REFRESHED") return;
      // Run outside the auth callback (supabase-js holds a lock while it runs).
      setTimeout(() => void resolve(!!session), 0);
    });
    return () => {
      cancelled = true;
      sub.subscription.unsubscribe();
    };
  }, []);

  if (!configured) {
    return (
      <main className="page">
        <h1 className="title" style={{ marginTop: 80 }}>Not configured</h1>
        <p className="small">This build has no Supabase address. See apps/web/README.md.</p>
      </main>
    );
  }
  switch (phase.kind) {
    case "loading":
      return <main className="page" aria-busy="true"><p className="small" style={{ marginTop: 80 }}>Loading…</p></main>;
    case "signedOut":
      return <SignIn error={phase.error} />;
    case "notOnList":
      return <NotOnList email={phase.email} />;
    case "failed":
      return (
        <main className="page">
          <h1 className="title" style={{ marginTop: 80 }}>Couldn’t load Vigil</h1>
          <p className="small">{phase.message}</p>
          <button className="btn btn-quiet" style={{ marginTop: 24 }} onClick={() => window.location.reload()}>
            Try again
          </button>
          <Disclaimer />
        </main>
      );
    case "ready":
      return <Household me={phase.me} />;
  }
}

function useHousehold(me: Me) {
  const now = useNow();
  const [members, setMembers] = useState<Member[]>([]);
  const [monitor, setMonitor] = useState<MonitorState | null>(null);
  const [list, setList] = useState<ListItem[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    try {
      const [m, mon, l] = await Promise.all([
        loadMembers(me.householdId),
        loadMonitor(me.householdId),
        loadList(me.householdId, new Date()),
      ]);
      setMembers(m);
      setMonitor(mon);
      setList(l);
      setError(null);
    } catch (e) {
      setError((e as Error).message);
    }
  }, [me.householdId]);

  useEffect(() => {
    void refresh();
    const t = setInterval(() => {
      if (document.visibilityState === "visible") void refresh();
    }, 30_000);
    const onVisible = () => document.visibilityState === "visible" && void refresh();
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      clearInterval(t);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [refresh]);

  const data: HouseholdData | null = monitor && list
    ? { me, members, monitor, list, now, refresh: () => void refresh() }
    : null;
  return { data, error };
}

function Household({ me }: { me: Me }) {
  const route = useRoute();
  const wide = useMedia("(min-width: 1000px)");
  const { data, error } = useHousehold(me);

  if (!data) {
    return (
      <main className="page" aria-busy={!error}>
        <p className={error ? "error" : "small"} style={{ marginTop: 80 }}>{error ?? "Loading…"}</p>
      </main>
    );
  }

  const stale = error && (
    <p className="error" role="status" style={{ padding: "8px 22px", margin: 0 }}>
      Couldn’t refresh: {error}. Showing what was loaded before.
    </p>
  );

  if (!wide) {
    return (
      <>
        {stale}
        {route.name === "alert"
          ? <AlertPage key={route.id} id={route.id} data={data} />
          : route.name === "monitor"
          ? <MonitorPage data={data} />
          : <Home data={data} />}
      </>
    );
  }

  // Wide screens: alerts on the left, the chosen alert (or the monitor) on the right.
  const open = data.list.find((x) => x.incident.status === "open");
  const selected = route.name === "alert" ? route.id : (open ?? data.list[0])?.incident.id;
  const d = data.monitor.device;
  return (
    <div className="wide">
      {stale}
      <header className="wide-header">
        <div>
          <a href={href({ name: "home" })} className="brand" style={{ fontSize: 18 }}>Vigil</a>
          <a href={href({ name: "monitor" })}
            className={d && (d.status === "offline" || d.status === "degraded") ? "amber" : undefined}
            style={{ flex: "1 1 360px", minWidth: 0, display: "flex", alignItems: "center", gap: 10, minHeight: 44, fontSize: 16, textDecoration: "none" }}>
            {d && <MonitorGlyph status={d.status} />}
            <span style={{ fontWeight: 600 }}>{d ? DEVICE_LABEL[d.status] : "No monitor"}</span>
            <span className="dim">{monitorSentence(data.monitor, data.now).replace(/^[^,]*, /, "").replace(/\. /g, " · ").replace(/\.$/, "")}</span>
          </a>
          <span style={{ display: "flex", alignItems: "center", gap: 12 }}>
            <span className="dim" style={{ fontSize: 15 }}>
              {me.displayName} · {me.role}
            </span>
            <AccountButton me={me} />
          </span>
        </div>
      </header>
      <div className="wide-main">
        <aside>
          <AlertList data={data} selectedId={route.name === "monitor" ? undefined : selected}
            heading={`Last ${LIST_DAYS} days`} />
          <Disclaimer />
        </aside>
        {route.name === "monitor"
          ? <MonitorPage data={data} embedded />
          : selected
          ? <AlertPage key={selected} id={selected} data={data} embedded />
          : (
            <main className="detail">
              <h1 className="big" style={{ marginTop: 24 }}>No alerts</h1>
              <p className="small" style={{ fontSize: 16, marginTop: 12 }}>
                Nothing in the last {LIST_DAYS} days. When Vigil notices possible seizure-like
                movement or possible vomiting, it texts the household and the alert appears here.
              </p>
            </main>
          )}
      </div>
    </div>
  );
}
