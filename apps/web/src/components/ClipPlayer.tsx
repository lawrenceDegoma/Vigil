import { useState } from "react";
import { clipLinks } from "../lib/api";
import { mediaLength, secondsBetween } from "../lib/format";
import type { Clip } from "../lib/model";
import { PlayIcon } from "./bits";

type State =
  | { kind: "idle" }
  | { kind: "loading" }
  | { kind: "playing"; urls: string[]; index: number; retried: boolean }
  | { kind: "error"; message: string };

/**
 * Nothing loads until the button is tapped, so no video lights up a dark room by itself.
 * Links last five minutes; if one expires mid-watch, it is fetched again once.
 */
export function ClipPlayer({ clip, label = "Watch" }: { clip: Clip; label?: string }) {
  const [state, setState] = useState<State>({ kind: "idle" });
  const length = mediaLength(secondsBetween(clip.startedAt, clip.endedAt));

  async function start(index = 0, retried = false) {
    setState({ kind: "loading" });
    try {
      const links = await clipLinks(clip.id);
      setState({ kind: "playing", urls: links.parts.map((p) => p.url), index, retried });
    } catch (e) {
      setState({ kind: "error", message: (e as Error).message });
    }
  }

  if (state.kind === "playing") {
    const many = state.urls.length > 1;
    return (
      <div className="player">
        <video
          key={state.urls[state.index]}
          src={state.urls[state.index]}
          controls
          autoPlay
          playsInline
          preload="metadata"
          controlsList="nodownload"
          onContextMenu={(e) => e.preventDefault()}
          onEnded={() => {
            if (state.index + 1 < state.urls.length) setState({ ...state, index: state.index + 1 });
          }}
          onError={() => {
            if (!state.retried) void start(state.index, true);
            else setState({ kind: "error", message: "The clip didn’t load. Try again." });
          }}
        />
        {many && <span className="dim" style={{ fontSize: 14 }}>Part {state.index + 1} of {state.urls.length}</span>}
      </div>
    );
  }

  return (
    <div className="player">
      <button className="btn" onClick={() => void start()} disabled={state.kind === "loading"}>
        <PlayIcon />
        <span className="grow">{state.kind === "loading" ? "Loading…" : label}</span>
        <span className="len">{length}</span>
      </button>
      {state.kind === "error" && <p className="error" role="alert">{state.message}</p>}
    </div>
  );
}
