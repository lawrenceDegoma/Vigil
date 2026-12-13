import { OpenButtons } from "../components/AlertActions";
import { Dock, Foot, MonitorGlyph, PlayIcon, StatusMark } from "../components/bits";
import { Rail, type RailEntry } from "../components/Rail";
import type { MonitorState } from "../lib/api";
import { LIST_DAYS } from "../lib/api";
import { ago, clock, dayHeading, dayLabel } from "../lib/format";
import type { ListItem, Me, Member } from "../lib/model";
import { DEVICE_LABEL, deviceAlarming, isExperimental, signalLabel, STATUS_LABEL } from "../lib/model";
import { href } from "../lib/route";
import { lasted, nameOf, nextReminder, textedEntry } from "../lib/words";

export interface HouseholdData {
  me: Me;
  members: Member[];
  monitor: MonitorState;
  list: ListItem[];
  now: Date;
  refresh: () => void;
}

export function signalText(i: ListItem["incident"]): string {
  return `${signalLabel(i.signalType)}${isExperimental(i.signalType) ? " (experimental)" : ""}`;
}

/** "9:58 pm" today, "Thu Dec 10, 9:58 pm" on other days. */
export function whenText(iso: string, tz: string, now: Date): string {
  const day = dayLabel(iso, tz, now);
  return day === "today" ? clock(iso, tz) : `${dayHeading(iso, tz, now)}, ${clock(iso, tz)}`;
}

// ---------------------------------------------------------------------------- the list, by day

function byDay(list: ListItem[], tz: string, now: Date): { day: string; items: ListItem[] }[] {
  const out: { day: string; items: ListItem[] }[] = [];
  for (const item of list) {
    const day = dayHeading(item.incident.startedAt, tz, now);
    const last = out[out.length - 1];
    if (last?.day === day) last.items.push(item);
    else out.push({ day, items: [item] });
  }
  return out;
}

function AlertRow({ item, data, selected }: { item: ListItem; data: HouseholdData; selected?: boolean }) {
  const i = item.incident;
  const open = i.status === "open";
  const who = item.lastStatusAction ? nameOf(data.members, item.lastStatusAction.actorId) : null;
  return (
    <a href={href({ name: "alert", id: i.id })} className={`row${open ? " hot" : ""}`}
      aria-current={selected ? "true" : undefined}>
      <span className="t">{clock(i.startedAt, data.me.timezone)}</span>
      <span className="w">
        {open
          ? <span><StatusMark status="open" />Nobody is checking yet</span>
          : <span><b>{STATUS_LABEL[i.status]}</b>{who ? ` by ${who}` : ""}</span>}
        <span className="sub">{signalText(i)}</span>
      </span>
    </a>
  );
}

/** Alerts grouped under day headings. `hero` (phone home) is drawn in full instead of as a row. */
export function AlertDays(
  { data, hero, selectedId }: { data: HouseholdData; hero?: ListItem; selectedId?: string },
) {
  const days = byDay(data.list, data.me.timezone, data.now);
  if (days.length === 0) {
    return (
      <>
        <h1 className="headline" style={{ marginTop: 24 }}>No alerts</h1>
        <p className="meta">Last {LIST_DAYS} days</p>
      </>
    );
  }
  return (
    <>
      {days.map(({ day, items }, n) => (
        <section key={day} aria-label={day}>
          <h2 className={`day${n === 0 ? " first" : ""}`}>{day}</h2>
          {items.map((item) =>
            item === hero
              ? <OpenHero key={item.incident.id} item={item} data={data} />
              : <AlertRow key={item.incident.id} item={item} data={data} selected={item.incident.id === selectedId} />
          )}
        </section>
      ))}
    </>
  );
}

// ---------------------------------------------------------------------------- the open alert, in full

/** What the home screen knows without loading the alert: noticed, texted, next reminder. */
function heroEntries(item: ListItem, data: HouseholdData): RailEntry[] {
  const i = item.incident;
  const length = lasted(i);
  const out: RailEntry[] = [
    { key: "seen", at: i.startedAt, kind: "system", text: `Movement noticed${length ? `, ${length}` : ""}` },
  ];
  const texted = textedEntry(i, [], data.members);
  if (texted) out.push({ key: "texted", at: texted.at, kind: "system", text: texted.text });
  const r = nextReminder(i, data.me.reminderRounds, data.me.reminderIntervalSeconds, data.now);
  if (r) {
    out.push({ key: "next", at: r.at, kind: "future", text: `Reminder if nobody answers, ${r.round} of ${r.rounds}` });
  }
  return out;
}

function OpenHero({ item, data }: { item: ListItem; data: HouseholdData }) {
  const i = item.incident;
  const tz = data.me.timezone;
  return (
    <section aria-label="Open alert" style={{ marginTop: 20, marginBottom: 28 }}>
      <p className="flag"><StatusMark status="open" />Open, {i.severity}</p>
      <h1 className="headline">
        <a href={href({ name: "alert", id: i.id })}>{signalText(i)}</a>
      </h1>
      <p className="meta">{whenText(i.startedAt, tz, data.now)}, {ago(i.startedAt, data.now)}</p>
      <p className="urgent-line">Nobody is checking yet</p>
      <Rail entries={heroEntries(item, data)} tz={tz} />
    </section>
  );
}

// ---------------------------------------------------------------------------- monitor

function seenText(m: MonitorState, tz: string, now: Date): string {
  const d = m.device!;
  if (!d.lastHeartbeatAt) return "no check-in yet";
  return d.status === "offline"
    ? `since ${whenText(d.lastHeartbeatAt, tz, now)}`
    : `checked in ${ago(d.lastHeartbeatAt, now)}`;
}

/** The monitor in one line: glyph, state, where and when. Links to the monitor page. */
export function MonitorLink({ data }: { data: HouseholdData }) {
  const d = data.monitor.device;
  if (!d) {
    return (
      <a href={href({ name: "monitor" })} className="monitor-link">
        <MonitorGlyph status="unknown" />
        <span className="lbl"><span>No monitor yet</span></span>
      </a>
    );
  }
  return (
    <a href={href({ name: "monitor" })} className={`monitor-link${deviceAlarming(d.status) ? " alarm" : ""}`}>
      <MonitorGlyph status={d.status} />
      <span className="lbl">
        <span>{DEVICE_LABEL[d.status]}</span>
        <span>{d.name}, {seenText(data.monitor, data.me.timezone, data.now)}</span>
      </span>
    </a>
  );
}

function MonitorChip({ data }: { data: HouseholdData }) {
  const d = data.monitor.device;
  if (!d) return null;
  return (
    <a href={href({ name: "monitor" })} className={`chip${deviceAlarming(d.status) ? " alarm" : ""}`}>
      <MonitorGlyph status={d.status} size={16} />
      {DEVICE_LABEL[d.status]}
    </a>
  );
}

// ---------------------------------------------------------------------------- home (phone)

export function Home({ data }: { data: HouseholdData }) {
  const open = data.list.find((x) => x.incident.status === "open");
  return (
    <>
      <main className="page">
        <header className="topbar">
          <a href={href({ name: "home" })} className="brand">Vigil</a>
          {open && <MonitorChip data={data} />}
        </header>
        <AlertDays data={data} hero={open} />
        <Foot me={data.me} className="foot push" />
      </main>
      <Dock label={open ? "Answer the open alert" : "Monitor"}>
        {open
          ? (
            <OpenButtons incidentId={open.incident.id} onDone={data.refresh} second={
              <a className="btn" href={href({ name: "alert", id: open.incident.id })}>
                {open.hasClip ? <><PlayIcon size={18} />Watch clip</> : "Details"}
              </a>
            } />
          )
          : <MonitorLink data={data} />}
      </Dock>
    </>
  );
}
