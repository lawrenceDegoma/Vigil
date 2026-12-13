import { useCallback, useEffect, useState } from "react";
import { ChangeSheet, OpenButtons } from "../components/AlertActions";
import { Chevron, Disclaimer, Dock, StatusMark } from "../components/bits";
import { ClipPlayer } from "../components/ClipPlayer";
import { byTime, Rail, type RailEntry } from "../components/Rail";
import { RecordSkeleton } from "../components/Skeletons";
import type { IncidentDetail } from "../lib/api";
import { act, clipLinks, loadIncident, setPreserved } from "../lib/api";
import { ago, duration, listNames, secondsBetween, shortDate } from "../lib/format";
import type { Clip, Me } from "../lib/model";
import { lastStatusAction, STATUS_LABEL, TEXT_REPLY_NOTE } from "../lib/model";
import { href } from "../lib/route";
import { actionLine, handledBy, lasted, nameOf, nextReminder, textedEntry } from "../lib/words";
import { type HouseholdData, signalText, whenText } from "./Home";

export function useIncident(id: string, onChange: () => void) {
  const [detail, setDetail] = useState<IncidentDetail | null | undefined>(undefined);
  const [error, setError] = useState<string | null>(null);
  const reload = useCallback(async () => {
    try {
      setDetail(await loadIncident(id));
      setError(null);
    } catch (e) {
      setError((e as Error).message);
    }
  }, [id]);
  useEffect(() => {
    setDetail(undefined);
    void reload();
    const t = setInterval(() => void reload(), 30_000);
    return () => clearInterval(t);
  }, [reload]);
  const changed = useCallback(() => {
    void reload();
    onChange();
  }, [reload, onChange]);
  return { detail, error, changed };
}

// ---------------------------------------------------------------------------- admin clip tools

function AdminClipTools({ clip, me, onChange }: { clip: Clip; me: Me; onChange: () => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const kept = clip.preservedAt !== null;

  async function toggle(keep: boolean) {
    setBusy(true);
    setError(null);
    try {
      await setPreserved(clip.id, keep);
      onChange();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function download() {
    setBusy(true);
    setError(null);
    try {
      const links = await clipLinks(clip.id, true);
      for (const p of links.parts) {
        const a = document.createElement("a");
        a.href = p.url;
        a.rel = "noopener";
        document.body.appendChild(a);
        a.click();
        a.remove();
      }
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <label className="switch-row">
        <input type="checkbox" role="switch" checked={kept} disabled={busy}
          onChange={(e) => void toggle(e.target.checked)} />
        <span className="switch" aria-hidden="true" />
        <span className="lbl">
          <span>Keep past {me.retentionDays} days</span>
          <span>{kept ? "Kept" : clip.expiresAt ? `Deletes ${shortDate(clip.expiresAt, me.timezone)}` : "No expiry"}</span>
        </span>
      </label>
      <button className="text-btn" onClick={() => void download()} disabled={busy}>
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"
          strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
          <path d="M12 4v11M7 10l5 5 5-5M5 20h14" />
        </svg>
        Download
      </button>
      {error && <p className="error" role="alert">{error}</p>}
    </>
  );
}

// ---------------------------------------------------------------------------- note form

function NoteForm({ incidentId, onChange }: { incidentId: string; onChange: () => void }) {
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  return (
    <form className="stack" onSubmit={async (e) => {
      e.preventDefault();
      if (!text.trim()) return;
      setBusy(true);
      setError(null);
      try {
        await act(incidentId, "note", text.trim());
        setText("");
        onChange();
      } catch (err) {
        setError((err as Error).message);
      } finally {
        setBusy(false);
      }
    }}>
      {error && <p className="error" role="alert">{error}</p>}
      <div className="note-form">
        <input id="note-text" aria-label="Add a note" placeholder="Add a note" maxLength={1000}
          value={text} onChange={(e) => setText(e.target.value)} />
        <button className="btn" type="submit" aria-label="Save note" disabled={busy || !text.trim()}>
          {busy ? "Saving…" : "Save"}
        </button>
      </div>
    </form>
  );
}

// ---------------------------------------------------------------------------- the record

function entries(detail: IncidentDetail, data: HouseholdData, onChange: () => void): RailEntry[] {
  const { me, members, now } = data;
  const i = detail.incident;
  const out: RailEntry[] = [];
  const length = lasted(i);
  out.push({ key: "seen", at: i.startedAt, kind: "system", text: `Movement noticed${length ? `, ${length}` : ""}` });

  const texted = textedEntry(i, detail.notices, members);
  if (texted) out.push({ key: "texted", at: texted.at, kind: "system", text: texted.text });

  const rounds = new Map<number, { at: string; names: Set<string> }>();
  for (const n of detail.notices) {
    if (n.kind !== "incident_reminder" || !n.sentAt) continue;
    const r = rounds.get(n.round) ?? { at: n.sentAt, names: new Set<string>() };
    r.names.add(nameOf(members, n.memberUserId));
    if (n.sentAt < r.at) r.at = n.sentAt;
    rounds.set(n.round, r);
  }
  for (const [round, r] of rounds) {
    out.push({ key: `rem-${round}`, at: r.at, kind: "system", text: `Reminded ${listNames([...r.names])}` });
  }

  const clips = detail.clips.filter((c) => c.uploadedAt);
  clips.forEach((c, n) => {
    out.push({
      key: `clip-${c.id}`,
      at: c.uploadedAt,
      kind: "system",
      text: `Clip saved, ${duration(secondsBetween(c.startedAt, c.endedAt))}`,
      children: (
        <>
          <ClipPlayer clip={c} label={clips.length > 1 ? `Watch clip ${n + 1}` : "Watch"} />
          {me.role === "admin" && <AdminClipTools clip={c} me={me} onChange={onChange} />}
        </>
      ),
    });
  });
  if (clips.length === 0 && detail.clips.length > 0) {
    out.push({ key: "uploading", at: null, kind: "system", text: "Clip still uploading" });
  }

  for (const a of detail.actions) {
    const l = actionLine(a, members);
    const note = a.note && a.note !== TEXT_REPLY_NOTE ? a.note : undefined;
    out.push({ key: `a-${a.id}`, at: a.createdAt, kind: "person", bold: l.bold, text: l.rest, note });
  }

  const r = nextReminder(i, me.reminderRounds, me.reminderIntervalSeconds, now);
  if (r) out.push({ key: "next", at: r.at, kind: "future", text: `Reminder if nobody answers, ${r.round} of ${r.rounds}` });
  return byTime(out);
}

// ---------------------------------------------------------------------------- page

export function AlertPage({ id, data, wide = false }: { id: string; data: HouseholdData; wide?: boolean }) {
  const { me, members, now } = data;
  const tz = me.timezone;
  const { detail, error, changed } = useIncident(id, data.refresh);
  const [changing, setChanging] = useState(false);

  const nav = !wide && (
    <nav className="topbar">
      <a href={href({ name: "home" })} className="back"><Chevron dir="left" />Alerts</a>
    </nav>
  );
  const frame = wide ? "record" : "page";

  if (detail === undefined || detail === null) {
    return (
      <main className={frame}>
        {nav}
        {detail === undefined && !error
          ? <RecordSkeleton />
          : <p className="meta" style={{ marginTop: 24 }}>{error ?? "This alert isn’t available. It may have expired."}</p>}
      </main>
    );
  }

  const i = detail.incident;
  const isOpen = i.status === "open";
  const handled = lastStatusAction(detail.actions);

  return (
    <>
      <main className={frame}>
        {nav}
        {isOpen
          ? (
            <>
              <p className="flag" style={{ marginTop: wide ? 0 : 16 }}><StatusMark status="open" />Open, {i.severity}</p>
              <h1 className="headline">{signalText(i)}</h1>
              <p className="meta">{whenText(i.startedAt, tz, now)}, {ago(i.startedAt, now)}</p>
              <p className="urgent-line">Nobody is checking yet</p>
            </>
          )
          : (
            <>
              <h1 className="outcome" style={{ marginTop: wide ? 0 : 16 }}>
                <StatusMark status={i.status} />{STATUS_LABEL[i.status]}
              </h1>
              <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 12, marginTop: 6 }}>
                <span className="dim" style={{ fontSize: 17 }}>{handled ? handledBy(handled, members, tz) : ""}</span>
                <button className="btn small" aria-label="Change status" aria-expanded={changing}
                  onClick={() => setChanging(!changing)}>
                  Change
                </button>
              </div>
              {changing && (
                <ChangeSheet incidentId={i.id} current={i.status} onDone={changed} onClose={() => setChanging(false)} />
              )}
              <p style={{ margin: "24px 0 0", fontSize: 17 }}>{signalText(i)}</p>
              <p className="dim" style={{ margin: "2px 0 0", fontSize: 15 }}>
                {whenText(i.startedAt, tz, now)}{lasted(i) ? `, ${lasted(i)}` : ""}
              </p>
            </>
          )}

        <div style={{ marginTop: 16 }}>
          <Rail entries={entries(detail, data, changed)} tz={tz} />
        </div>

        {(isOpen || wide) && (
          <div style={{ marginTop: 40 }}>
            <NoteForm incidentId={i.id} onChange={changed} />
          </div>
        )}
        <div className="push" style={{ paddingTop: 36 }}><Disclaimer /></div>
      </main>

      {isOpen
        ? (
          <Dock label="Answer this alert">
            <OpenButtons incidentId={i.id} onDone={changed} second={
              <button className="btn" onClick={async () => {
                await act(i.id, "resolved").catch(() => undefined);
                changed();
              }}>
                Resolved
              </button>
            } />
          </Dock>
        )
        : !wide && (
          <Dock label="Notes">
            <NoteForm incidentId={i.id} onChange={changed} />
          </Dock>
        )}
    </>
  );
}
