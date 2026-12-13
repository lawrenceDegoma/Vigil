import { type ReactNode, useState } from "react";
import { act } from "../lib/api";
import type { ActionName, IncidentStatus } from "../lib/model";
import { STATUS_LABEL } from "../lib/model";

/**
 * The answers to an open alert: one big amber button, then False alarm beside a second
 * control. "False alarm" asks once more, since it stops the reminders for everyone.
 */
export function OpenButtons(
  { incidentId, onDone, second }: { incidentId: string; onDone: () => void; second: ReactNode },
) {
  const [busy, setBusy] = useState<ActionName | null>(null);
  const [confirm, setConfirm] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function run(action: ActionName) {
    setBusy(action);
    setError(null);
    try {
      await act(incidentId, action);
      onDone();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(null);
      setConfirm(false);
    }
  }

  return (
    <div className="stack">
      {error && <p className="error" role="alert">{error}</p>}
      <button className="btn alarm" disabled={busy !== null} onClick={() => void run("acknowledged")}>
        {busy === "acknowledged" ? "Saving…" : "I’m checking"}
      </button>
      <div className="btn-row">
        {confirm
          ? (
            <>
              <button className="btn" disabled={busy !== null} onClick={() => void run("false_positive")}>
                {busy === "false_positive" ? "Saving…" : "Yes, false alarm"}
              </button>
              <button className="btn" onClick={() => setConfirm(false)}>Cancel</button>
            </>
          )
          : (
            <>
              <button className="btn" disabled={busy !== null} onClick={() => setConfirm(true)}>False alarm</button>
              {second}
            </>
          )}
      </div>
    </div>
  );
}

const CHOICES: Exclude<IncidentStatus, "open">[] = [
  "acknowledged",
  "checked",
  "resolved",
  "false_positive",
  "needs_review",
];

/** For an alert someone already handled: pick a different status. */
export function ChangeSheet(
  { incidentId, current, onDone, onClose }: {
    incidentId: string;
    current: IncidentStatus;
    onDone: () => void;
    onClose: () => void;
  },
) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  return (
    <div className="sheet" role="group" aria-label="Change status">
      {error && <p className="error" role="alert">{error}</p>}
      {CHOICES.filter((c) => c !== current).map((c) => (
        <button key={c} className="btn" disabled={busy} onClick={async () => {
          setBusy(true);
          setError(null);
          try {
            await act(incidentId, c);
            onClose();
            onDone();
          } catch (e) {
            setError((e as Error).message);
          } finally {
            setBusy(false);
          }
        }}>
          {c === "acknowledged" ? "I’m checking" : STATUS_LABEL[c]}
        </button>
      ))}
      <button className="text-btn under" style={{ alignSelf: "center" }} onClick={onClose}>Cancel</button>
    </div>
  );
}
