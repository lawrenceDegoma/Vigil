import { Chevron, Disclaimer, MonitorGlyph } from "../components/bits";
import { ago } from "../lib/format";
import { DEVICE_LABEL, deviceAlarming, healthIsFresh, temperatureNote, temperatureWord } from "../lib/model";
import { href } from "../lib/route";
import { type HouseholdData, whenText } from "./Home";

const WARNING: Partial<Record<string, string>> = {
  offline: "Alerts may not be working",
  degraded: "Alerts may be missed",
  maintenance: "Paused on purpose. No alerts are sent.",
};

export function MonitorPage({ data, wide = false }: { data: HouseholdData; wide?: boolean }) {
  const { monitor, now, me } = data;
  const d = monitor.device;
  const h = monitor.health;
  const fresh = healthIsFresh(h, now);
  const check = (ok: boolean | undefined) =>
    fresh && ok !== undefined ? <dd>{ok ? "ok" : <span className="amber">not ok</span>}</dd> : <dd className="dim">unknown</dd>;

  return (
    <main className={wide ? "record" : "page"}>
      {!wide && (
        <nav className="topbar">
          <a href={href({ name: "home" })} className="back"><Chevron dir="left" />Alerts</a>
        </nav>
      )}

      {!d
        ? <h1 className="state" style={{ marginTop: wide ? 0 : 40 }}>No monitor yet</h1>
        : (
          <>
            <h1 className={`state${deviceAlarming(d.status) ? " amber" : ""}`} style={{ marginTop: wide ? 0 : 40 }}>
              <MonitorGlyph status={d.status} size={30} />
              {DEVICE_LABEL[d.status]}
            </h1>
            <p className="meta" style={{ fontSize: 19 }}>
              {d.name},{" "}
              {!d.lastHeartbeatAt
                ? "no check-in yet"
                : d.status === "offline"
                ? `since ${whenText(d.lastHeartbeatAt, me.timezone, now)}`
                : `checked in ${ago(d.lastHeartbeatAt, now)}`}
            </p>
            {WARNING[d.status] && (
              <p className={d.status === "maintenance" ? "meta" : "urgent-line"} style={{ marginTop: 20, fontSize: 19 }}>
                {WARNING[d.status]}
              </p>
            )}

            <dl className="checks">
              <div><dt>Camera</dt>{check(h?.cameraOk)}</div>
              <div><dt>Detector</dt>{check(h?.detectorOk)}</div>
              <div>
                <dt>Temperature</dt>
                {fresh && h?.temperatureC != null
                  ? <dd>{Math.round(h.temperatureC)}° <span className="dim">{temperatureWord(h.temperatureC)}</span></dd>
                  : <dd className="dim">unknown</dd>}
              </div>
            </dl>
            {fresh && h?.temperatureC != null && h.temperatureC >= 70 && (
              <p className="meta" style={{ fontSize: 15 }}>{temperatureNote(h.temperatureC)}</p>
            )}
            {fresh && h?.ruleVersion && <p className="disclaimer" style={{ marginTop: 24 }}>Rules {h.ruleVersion}</p>}
          </>
        )}
      <div className="push" style={{ paddingTop: 36 }}><Disclaimer /></div>
    </main>
  );
}
