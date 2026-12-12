import { useCallback, useEffect, useState } from "react";
import { ChangeStatus, OpenButtons } from "../components/AlertActions";
import { Chevron, Disclaimer, StatusMark } from "../components/bits";
import { ClipPlayer } from "../components/ClipPlayer";
import type { IncidentDetail } from "../lib/api";
import { act, clipLinks, loadIncident, setPreserved } from "../lib/api";
import {
  ago,
  clock,
  clockFace,
  dayHeading,
  dayLabel,
  duration,
  listNames,
  secondsBetween,
  shortDate,
} from "../lib/format";
import type { Clip, Me, Member } from "../lib/model";
import {
  isExperimental,
  lastStatusAction,
  signalLabel,
  STATUS_LABEL,
  visibleNotes,
} from "../lib/model";
import { href } from "../lib/route";
import { actionLine, lasted, nameOf, outcome, reminderLine, textedLine } from "../lib/words";
import type { HouseholdData } from "./Home";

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
  const expiry = clip.expiresAt
    ? `Deleted automatically on ${shortDate(clip.expiresAt, me.timezone)}`
    : "No expiry set";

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
    <section aria-label="Only admins" className="stack"
      style={{ gap: 14, marginTop: 34, paddingTop: 22, borderTop: "1px solid var(--line)" }}>
      <h2 className="eyebrow">Only admins</h2>
      <label className="switch-row">
        <span className="grow">
          <b>Keep past {me.retentionDays} days</b>
          <span>{kept ? "Kept until you turn this off" : expiry}</span>
        </span>
        <input type="checkbox" role="switch" checked={kept} disabled={busy}
          onChange={(e) => void toggle(e.target.checked)} />
        <span className="switch" aria-hidden="true" />
      </label>
      <button className="tile-btn" onClick={() => void download()} disabled={busy}>
        <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"
          strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
          <path d="M12 4v11M7 10l5 5 5-5M5 20h14" />
        </svg>
        <span className="grow">Download clip</span>
        <span className="meta">MP4</span>
      </button>
      {error && <p className="error" role="alert">{error}</p>}
      <p className="small" style={{ fontSize: 14 }}>
        Family members can watch clips here but can’t download or keep them. Anyone watching can
        still record their screen.
      </p>
    </section>
  );
}

// ---------------------------------------------------------------------------- notes

function Notes(
  { detail, members, me, onChange }: {
    detail: IncidentDetail;
    members: Member[];
    me: Me;
    onChange: () => void;
  },
) {
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const notes = visibleNotes(detail.actions);
  const now = new Date();
  return (
    <section id="notes" aria-label="Notes" className="stack" style={{ gap: 14, marginTop: 34 }}>
      <h2 className="eyebrow">Notes</h2>
      {notes.map((n) => (
        <div className="note" key={n.id}>
          <span className="small" style={{ fontSize: 14 }}>
            {nameOf(members, n.actorId)} · {clock(n.createdAt, me.timezone)}
            {dayLabel(n.createdAt, me.timezone, now) === "today"
              ? ""
              : `, ${dayLabel(n.createdAt, me.timezone, now)}`}
          </span>
          <p>{n.note}</p>
        </div>
      ))}
      <form className="stack" style={{ gap: 8, marginTop: 6 }} onSubmit={async (e) => {
        e.preventDefault();
        if (!text.trim()) return;
        setBusy(true);
        setError(null);
        try {
          await act(detail.incident.id, "note", text.trim());
          setText("");
          onChange();
        } catch (err) {
          setError((err as Error).message);
        } finally {
          setBusy(false);
        }
      }}>
        <label htmlFor="note-text" className="small">Add a note</label>
        <textarea id="note-text" rows={3} maxLength={1000} placeholder="What did you see?"
          value={text} onChange={(e) => setText(e.target.value)} />
        {error && <p className="error" role="alert">{error}</p>}
        <button className="btn btn-cream" type="submit" disabled={busy || !text.trim()}
          style={{ height: 56, fontSize: 18 }}>
          {busy ? "Saving…" : "Save note"}
        </button>
      </form>
    </section>
  );
}

// ---------------------------------------------------------------------------- timeline

interface Entry {
  at: string;
  bold?: string;
  text: string;
}

function timeline(detail: IncidentDetail, members: Member[]): Entry[] {
  const i = detail.incident;
  const out: Entry[] = [];
  const length = lasted(i);
  out.push({ at: i.startedAt, text: `Movement noticed${length ? `, lasted ${length}` : ""}` });
  const first = detail.notices.filter((n) => n.kind === "incident_alert" && n.sentAt);
  if (first.length) {
    out.push({
      at: first.map((n) => n.sentAt!).sort()[0]!,
      text: `Texted ${listNames(first.map((n) => nameOf(members, n.memberUserId)))}`,
    });
  } else if (i.alertedAt) {
    out.push({ at: i.alertedAt, text: "Household texted" });
  }
  const rounds = new Map<number, { at: string; names: Set<string> }>();
  for (const n of detail.notices) {
    if (n.kind !== "incident_reminder" || !n.sentAt) continue;
    const r = rounds.get(n.round) ?? { at: n.sentAt, names: new Set<string>() };
    r.names.add(nameOf(members, n.memberUserId));
    if (n.sentAt < r.at) r.at = n.sentAt;
    rounds.set(n.round, r);
  }
  for (const r of rounds.values()) out.push({ at: r.at, text: `Reminder texted to ${listNames([...r.names])}` });
  for (const c of detail.clips) {
    if (c.uploadedAt) {
      out.push({ at: c.uploadedAt, text: `Clip saved, ${duration(secondsBetween(c.startedAt, c.endedAt))}` });
    }
  }
  for (const a of detail.actions) {
    const l = actionLine(a, members);
    out.push({ at: a.createdAt, bold: l.bold || undefined, text: l.rest });
  }
  return out.sort((a, b) => a.at.localeCompare(b.at));
}

// ---------------------------------------------------------------------------- page

export function AlertPage(
  { id, data, embedded = false }: { id: string; data: HouseholdData; embedded?: boolean },
) {
  const { me, members, now } = data;
  const { detail, error, changed } = useIncident(id, data.refresh);
  const device = data.monitor.device;

  const nav = !embedded && (
    <nav className="topbar">
      <a href={href({ name: "home" })} className="back"><Chevron dir="left" /><span>All alerts</span></a>
      <span className="topbar-note">
        {me.role === "admin" ? `${me.displayName} · admin` : device?.name ?? ""}
      </span>
    </nav>
  );

  if (detail === undefined || detail === null) {
    return (
      <main className={embedded ? "detail" : "page"}>
        {nav}
        <p className="small" style={{ marginTop: 40 }}>
          {error ?? (detail === null ? "This alert isn’t available. It may have expired." : "Loading…")}
        </p>
      </main>
    );
  }

  const i = detail.incident;
  const tz = me.timezone;
  const isOpen = i.status === "open";
  const face = clockFace(i.startedAt, tz);
  const length = lasted(i);
  const handled = lastStatusAction(detail.actions);
  const clips = detail.clips.filter((c) => c.uploadedAt);
  const pendingClip = detail.clips.some((c) => !c.uploadedAt);
  const texted = textedLine(i, detail.notices, members, tz);
  const reminder = reminderLine(i, me.reminderRounds, me.reminderIntervalSeconds, now);

  return (
    <main className={embedded ? "detail" : "page"}>
      {nav}

      <div className="stack" style={{ gap: 12, marginTop: 24 }}>
        <span className={`flag${isOpen ? " hot" : ""}`}>
          <StatusMark status={i.status} />
          {isOpen ? `Open · ${i.severity} · ${clock(i.startedAt, tz)}` : STATUS_LABEL[i.status]}
        </span>
        <h1 className="title" style={{ fontSize: isOpen ? 34 : 30 }}>
          {signalLabel(i.signalType)}
          {isExperimental(i.signalType) ? " (experimental)" : ""}
        </h1>
        {isOpen && (
          <p className="lede">
            {length ? `Lasted ${length} · ` : ""}
            {ago(i.startedAt, now)}
          </p>
        )}
      </div>

      {!isOpen && (
        <div className="stack" style={{ gap: 6, marginTop: 24 }}>
          <span style={{ display: "flex", alignItems: "baseline", gap: 10 }}>
            <span className="huge">{face.time}</span>
            <span className="dim" style={{ fontSize: 24 }}>{face.suffix}</span>
          </span>
          <span className="lede">
            {dayHeading(i.startedAt, tz, now)}
            {length ? ` · lasted ${length}` : ""}
          </span>
        </div>
      )}

      <div className="stack" style={{ gap: 8, marginTop: 24 }}>
        {isOpen
          ? (
            <>
              <span className="strong-line amber">Nobody is checking yet</span>
              {(texted || reminder) && (
                <span className="small" style={{ fontSize: 16 }}>
                  {[texted, reminder].filter(Boolean).join(" ")}
                </span>
              )}
            </>
          )
          : handled && (() => {
            const o = outcome(handled, members, tz);
            return (
              <>
                <span className="strong-line">{o.line}</span>
                {o.sub && <span className="small" style={{ fontSize: 16 }}>{o.sub}</span>}
              </>
            );
          })()}
      </div>

      <div className="stack" style={{ marginTop: 24 }}>
        {clips.map((c, n) => (
          <ClipPlayer key={c.id} clip={c} label={clips.length > 1 ? `Watch clip ${n + 1}` : "Watch the clip"} />
        ))}
        {clips.length === 0 && (
          <p className="small" style={{ fontSize: 16 }}>
            {pendingClip
              ? "The clip is still uploading from the monitor. Check back in a minute."
              : "No clip for this alert."}
          </p>
        )}
        {!isOpen && <ChangeStatus incidentId={i.id} current={i.status} onDone={changed} />}
        <a href="#timeline" className="small" style={{ minHeight: 44, display: "flex", alignItems: "center" }}
          onClick={(e) => {
            e.preventDefault();
            document.getElementById("timeline")?.scrollIntoView({ behavior: "smooth" });
          }}>
          Timeline and notes
        </a>
      </div>

      {isOpen && (
        <div style={{ marginTop: 18 }}>
          <OpenButtons incidentId={i.id} onDone={changed} extra={
            <div className="btn-row">
              <button className="link-btn" onClick={async () => {
                await act(i.id, "resolved").catch(() => undefined);
                changed();
              }}>
                Resolved
              </button>
              <button className="link-btn" onClick={() =>
                document.getElementById("note-text")?.focus()}>
                Add a note
              </button>
            </div>
          } />
        </div>
      )}

      {me.role === "admin" && clips.map((c) => <AdminClipTools key={c.id} clip={c} me={me} onChange={changed} />)}

      <Notes detail={detail} members={members} me={me} onChange={changed} />

      <section id="timeline" aria-label="What happened" style={{ marginTop: 34 }}>
        <h2 className="eyebrow" style={{ marginBottom: 6 }}>What happened</h2>
        <ol className="timeline">
          {timeline(detail, members).map((e, n) => (
            <li key={n}>
              <span>{clockFace(e.at, tz).time}</span>
              <span>
                {e.bold && <strong>{e.bold}</strong>}
                {e.bold && e.text ? " " : ""}
                {e.text}
              </span>
            </li>
          ))}
        </ol>
        {me.role !== "admin" && (
          <p className="small" style={{ fontSize: 14, marginTop: 12 }}>
            Text-message details are shown to the admin only.
          </p>
        )}
      </section>

      <Disclaimer />
    </main>
  );
}
