import { Chevron, Disclaimer, MonitorGlyph } from "../components/bits";
import { ago, clock, dayLabel } from "../lib/format";
import type { DeviceStatus } from "../lib/model";
import {
  DEVICE_LABEL,
  DEVICE_MEANING,
  deviceAlarming,
  healthIsFresh,
  temperatureNote,
  temperatureWord,
} from "../lib/model";
import { href } from "../lib/route";
import type { HouseholdData } from "./Home";

const ORDER: DeviceStatus[] = ["online", "degraded", "offline", "maintenance", "unknown"];

export function MonitorPage({ data, embedded = false }: { data: HouseholdData; embedded?: boolean }) {
  const { monitor, now, me } = data;
  const d = monitor.device;
  const h = monitor.health;
  const fresh = healthIsFresh(h, now);
  const when = (iso: string) => {
    const day = dayLabel(iso, me.timezone, now);
    return `${clock(iso, me.timezone)}${day === "today" ? "" : `, ${day}`}`;
  };

  return (
    <main className={embedded ? "detail" : "page"}>
      {!embedded && (
        <nav className="topbar">
          <a href={href({ name: "home" })} className="back"><Chevron dir="left" /><span>Alerts</span></a>
          <span className="topbar-note">{d?.name ?? ""}</span>
        </nav>
      )}

      {!d
        ? <p className="small" style={{ marginTop: 40 }}>No monitor is connected to this household yet.</p>
        : (
          <>
            <header className={`stack${deviceAlarming(d.status) ? " amber" : ""}`} style={{ gap: 10, marginTop: 28 }}>
              <MonitorGlyph status={d.status} size={40} />
              <h1 style={{ margin: 0, fontSize: 72, fontWeight: 300, lineHeight: 0.95, letterSpacing: "-0.04em" }}>
                {DEVICE_LABEL[d.status]}
              </h1>
              <p className="lede">
                {d.lastHeartbeatAt
                  ? `Last check-in ${ago(d.lastHeartbeatAt, now)}, at ${when(d.lastHeartbeatAt)}`
                  : "No check-in received yet"}
              </p>
            </header>

            {d.status === "maintenance" && (
              <section className="paused" style={{ marginTop: 24 }}>
                <span className="strong-line">Monitoring paused (maintenance)</span>
                <span className="small">
                  Someone paused Vigil on the Pi. It isn’t watching and won’t send alerts until it’s
                  resumed.
                </span>
              </section>
            )}

            <section aria-label="Checks" className="checks" style={{ marginTop: 34 }}>
              <div className="check-row">
                <span className="k"><b>Camera</b><span>{fresh ? (h!.cameraOk ? "Frames arriving" : "No frames") : "No recent report"}</span></span>
                <span className="v">{fresh ? (h!.cameraOk ? "ok" : "not ok") : "–"}</span>
              </div>
              <div className="check-row">
                <span className="k"><b>Detector</b><span>{fresh ? (h!.detectorOk ? "Analysing frames" : "Not analysing") : "No recent report"}</span></span>
                <span className="v">{fresh ? (h!.detectorOk ? "ok" : "not ok") : "–"}</span>
              </div>
              {fresh && h!.temperatureC != null && (
                <div className="check-row" style={{ gridTemplateColumns: "1fr" }}>
                  <div style={{ display: "grid", gridTemplateColumns: "minmax(0,1fr) auto", alignItems: "center", columnGap: 12 }}>
                    <span className="k">
                      <b>Temperature</b>
                      <span>Running {temperatureWord(h!.temperatureC)}</span>
                    </span>
                    <span className="v">{Math.round(h!.temperatureC)}°</span>
                  </div>
                  <p className="small" style={{ marginTop: 8 }}>{temperatureNote(h!.temperatureC)}</p>
                </div>
              )}
            </section>

            <p className="small" style={{ marginTop: 24, fontSize: 16 }}>
              A check-in only proves the Pi is running. The camera and detector are checked on their
              own, so a running Pi with a failed camera shows Degraded.
            </p>

            <section aria-label="What each state means" style={{ marginTop: 34 }}>
              <h2 className="eyebrow" style={{ marginBottom: 6 }}>What each state means</h2>
              <ul className="legend">
                {ORDER.map((s) => (
                  <li key={s} className={deviceAlarming(s) ? "" : undefined}>
                    <span style={{ color: "var(--ink)" }}><MonitorGlyph status={s} size={24} /></span>
                    <span>
                      <b>{DEVICE_LABEL[s]}</b>
                      {s === d.status && <b className="now"> · now</b>}
                      <span>
                        {DEVICE_MEANING[s]}
                        {s === "offline" ? " The admin gets a text." : ""}
                      </span>
                    </span>
                  </li>
                ))}
              </ul>
            </section>

            {fresh && h!.ruleVersion && (
              <p className="small" style={{ marginTop: 24, fontSize: 13 }}>Detection rules {h!.ruleVersion}</p>
            )}
          </>
        )}
      <Disclaimer />
    </main>
  );
}
