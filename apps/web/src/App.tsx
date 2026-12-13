import { useCallback, useEffect, useState } from "react";
import { Disclaimer, Foot, useMedia, useNow, WIDE } from "./components/bits";
import { HomeSkeleton } from "./components/Skeletons";
import type { MonitorState } from "./lib/api";
import { loadList, loadMe, loadMembers, loadMonitor } from "./lib/api";
import type { ListItem, Me, Member } from "./lib/model";
import { href, useRoute } from "./lib/route";
import { configured, redirectError, supabase } from "./lib/supabase";
import { AlertPage } from "./screens/Alert";
import { AlertDays, Home, type HouseholdData, MonitorLink } from "./screens/Home";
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
        <h1 className="headline" style={{ marginTop: 80 }}>Not configured</h1>
        <p className="meta">This build has no Supabase address. See apps/web/README.md.</p>
      </main>
    );
  }
  switch (phase.kind) {
    case "loading":
      return <HomeSkeleton />;
    case "signedOut":
      return <SignIn error={phase.error} />;
    case "notOnList":
      return <NotOnList email={phase.email} />;
    case "failed":
      return (
        <main className="page">
          <h1 className="headline" style={{ marginTop: 80 }}>Couldn’t load Vigil</h1>
          <p className="meta">{phase.message}</p>
          <div className="stack push" style={{ paddingTop: 40 }}>
            <button className="btn" onClick={() => window.location.reload()}>Try again</button>
            <Disclaimer />
          </div>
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
  const wide = useMedia(WIDE);
  const { data, error } = useHousehold(me);

  if (!data) {
    return error
      ? (
        <main className="page">
          <h1 className="headline" style={{ marginTop: 80 }}>Couldn’t load alerts</h1>
          <p className="meta">{error}</p>
        </main>
      )
      : <HomeSkeleton />;
  }

  const stale = error && <p className="error" role="status" style={{ paddingTop: 8 }}>Couldn’t refresh. Showing what was loaded before.</p>;

  if (!wide) {
    return (
      <>
        {stale && <div style={{ maxWidth: 520, margin: "0 auto", padding: "0 24px" }}>{stale}</div>}
        {route.name === "alert"
          ? <AlertPage key={route.id} id={route.id} data={data} />
          : route.name === "monitor"
          ? <MonitorPage data={data} />
          : <Home data={data} />}
      </>
    );
  }

  // Wide screens: the list on the left, the chosen alert (or the monitor) in the middle,
  // and the answers to an open alert on the right.
  const open = data.list.find((x) => x.incident.status === "open");
  const selected = route.name === "alert" ? route.id : (open ?? data.list[0])?.incident.id;
  return (
    <div className="wide">
      <aside className="list">
        <header className="topbar" style={{ minHeight: 80 }}>
          <a href={href({ name: "home" })} className="brand">Vigil</a>
        </header>
        {stale}
        <MonitorLink data={data} />
        <nav aria-label="Alerts" style={{ marginTop: 36 }}>
          <AlertDays data={data} selectedId={route.name === "monitor" ? undefined : selected} />
        </nav>
        <Foot me={me} className="foot push" />
      </aside>
      {route.name === "monitor"
        ? <MonitorPage data={data} wide />
        : selected
        ? <AlertPage key={selected} id={selected} data={data} wide />
        : <main className="record" />}
    </div>
  );
}
