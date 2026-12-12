import { type ReactNode, useState } from "react";
import { act } from "../lib/api";
import type { ActionName, IncidentStatus } from "../lib/model";
import { STATUS_LABEL } from "../lib/model";

/**
 * The two big buttons for an open alert. "False alarm" asks once more, since it stops
 * the reminders for everyone.
 */
export function OpenButtons(
  { incidentId, onDone, extra }: {
    incidentId: string;
    onDone: () => void;
    extra?: ReactNode;
  },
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
      <button className="btn btn-alarm" disabled={busy !== null} onClick={() => void run("acknowledged")}>
        {busy === "acknowledged" ? "Saving…" : "I’m checking"}
      </button>
      {confirm
        ? (
          <div className="btn-row">
            <button className="btn btn-quiet tall" disabled={busy !== null}
              onClick={() => void run("false_positive")}>
              {busy === "false_positive" ? "Saving…" : "Yes, false alarm"}
            </button>
            <button className="btn btn-quiet tall" style={{ background: "transparent" }}
              onClick={() => setConfirm(false)}>
              Cancel
            </button>
          </div>
        )
        : (
          <button className="btn btn-quiet tall" disabled={busy !== null} onClick={() => setConfirm(true)}>
            False alarm
          </button>
        )}
      {extra}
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
export function ChangeStatus(
  { incidentId, current, onDone }: { incidentId: string; current: IncidentStatus; onDone: () => void },
) {
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  if (!open) {
    return (
      <button className="btn btn-quiet" style={{ height: 52, borderRadius: 6, fontSize: 17 }}
        onClick={() => setOpen(true)}>
        Change status
      </button>
    );
  }
  return (
    <div className="sheet" role="group" aria-label="Change status">
      {error && <p className="error" role="alert">{error}</p>}
      {CHOICES.filter((c) => c !== current).map((c) => (
        <button key={c} disabled={busy} onClick={async () => {
          setBusy(true);
          setError(null);
          try {
            await act(incidentId, c);
            setOpen(false);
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
      <button style={{ background: "transparent" }} onClick={() => setOpen(false)}>Cancel</button>
    </div>
  );
}
