"""Label a round of alert clips in the browser, on this machine only.

  uv run --project services/edge python scripts/experiments/seizure_research/label_round.py \
      data/private/research/clips-new/list-<date>.txt

Serves one page on 127.0.0.1: each clip, and one button per behaviour. Answers are saved
to ``data/private/research/rounds/<date>.labels.json`` at every click. The clips come in a
fixed shuffled order, and the page never says which rule fired, so the labels stay
independent of the rules. Nothing leaves this machine. Stop it with Ctrl-C.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import random
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

LABELS = {
    "scratching": "Scratching",
    "tail_wag": "Tail wagging",
    "licking_chewing": "Licking or chewing",
    "playing_walking": "Playing or moving around",
    "person": "A person, or being petted",
    "possible_seizure": "Possible seizure",
    "other": "Something else",
    "unsure": "Can't tell",
}
CHUNK = 1 << 18
PAGE = """<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Label clips</title>
<style>
:root{color-scheme:light dark}
body{font:16px/1.5 system-ui,sans-serif;max-width:720px;margin:40px auto;padding:0 20px}
video{width:100%;border-radius:8px;background:#000;margin:16px 0}
.b{display:grid;grid-template-columns:repeat(auto-fill,minmax(200px,1fr));gap:10px}
button{font:inherit;padding:12px;border:1px solid #8886;border-radius:8px;background:none;
color:inherit;cursor:pointer}
button[aria-pressed=true]{background:#2563eb;color:#fff;border-color:#2563eb}
textarea{font:inherit;width:100%;box-sizing:border-box;margin:16px 0;padding:10px;
border-radius:8px;border:1px solid #8886;background:none;color:inherit}
nav{display:flex;justify-content:space-between;gap:10px}
</style><h1>What is the dog doing?</h1>
<p id="n" role="status"></p><video id="v" controls muted playsinline></video>
<div class="b" id="b"></div>
<label>Note (optional)<textarea id="t" rows="2" maxlength="500"></textarea></label>
<nav><button id="p">Back</button><button id="x">Next</button></nav>
<script>
const D=__DATA__,$=i=>document.getElementById(i);let i=0;
const next=D.clips.findIndex(c=>!D.done[c]);if(next>0)i=next;
function show(){const c=D.clips[i],a=D.done[c]||{};
$('n').textContent=`Clip ${i+1} of ${D.clips.length}, ${Object.keys(D.done).length} labelled`;
if($('v').dataset.c!==c){$('v').src='/clip/'+c;$('v').dataset.c=c;$('t').value=a.note||''}
for(const b of $('b').children)b.setAttribute('aria-pressed',b.dataset.k===a.behavior);
$('p').disabled=i===0;$('x').disabled=i===D.clips.length-1}
async function save(k){const c=D.clips[i],a={clip:c,behavior:k,note:$('t').value};
const r=await fetch('/label',{method:'POST',headers:{'Content-Type':'application/json'},
body:JSON.stringify(a)}).catch(()=>null);
if(!r||!r.ok){$('n').textContent='Not saved. Is the program still running?';return}
D.done[c]={behavior:k,note:a.note};show()}
for(const[k,n]of Object.entries(D.labels)){const b=document.createElement('button');
b.textContent=n;b.dataset.k=k;b.onclick=()=>save(k);$('b').append(b)}
$('t').onchange=()=>{const a=D.done[D.clips[i]];if(a)save(a.behavior)};
$('p').onclick=()=>{i--;show()};$('x').onclick=()=>{i++;show()};show();
</script></html>"""


class Round:
    def __init__(self, listing: Path, rounds: Path) -> None:
        self.folder = listing.parent
        names = [ln.split()[0] for ln in listing.read_text().splitlines() if ln.strip()]
        random.Random(listing.stem).shuffle(names)
        self.clips = {f"c{i + 1}": name for i, name in enumerate(names)}
        self.out = rounds / f"{listing.stem.removeprefix('list-')}.labels.json"
        self.done: dict[str, dict[str, str]] = (
            json.loads(self.out.read_text()) if self.out.is_file() else {}
        )

    def page(self) -> bytes:
        done = {c: self.done[n] for c, n in self.clips.items() if n in self.done}
        data = json.dumps({"clips": list(self.clips), "labels": LABELS, "done": done})
        return PAGE.replace("__DATA__", data.replace("<", "\\u003c")).encode()

    def save(self, body: bytes) -> bool:
        try:
            a = json.loads(body)
            name, behavior, note = self.clips[a["clip"]], a["behavior"], str(a.get("note", ""))
        except (ValueError, KeyError, TypeError):
            return False
        if behavior not in LABELS:
            return False
        self.done[name] = {"behavior": behavior, "note": note[:500]}
        self.out.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.out.with_suffix(".tmp")
        tmp.write_text(json.dumps(dict(sorted(self.done.items())), indent=1))
        tmp.replace(self.out)
        return True


def make_server(rnd: Round, port: int) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        def _local(self) -> bool:
            """Only this page may talk to us: refuses other sites and rebound names."""
            here = f"127.0.0.1:{self.server.server_port}"  # type: ignore[attr-defined]
            origin = self.headers.get("Origin")
            ok = self.headers.get("Host") == here and origin in (None, f"http://{here}")
            if not ok:
                self.send_error(403)
            return ok

        def _send(self, body: bytes, kind: str) -> None:
            self.send_response(200)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            if not self._local():
                return
            if self.path == "/":
                self._send(rnd.page(), "text/html; charset=utf-8")
            elif (name := rnd.clips.get(self.path.removeprefix("/clip/"))) is not None:
                self._clip(rnd.folder / f"{name}-incident.mp4")
            else:
                self.send_error(404)

        def _clip(self, path: Path) -> None:
            if not path.is_file():
                self.send_error(404)
                return
            size = path.stat().st_size
            m = re.fullmatch(r"bytes=(\d+)-(\d*)", self.headers.get("Range", ""))
            first = int(m[1]) if m else 0
            last = min(int(m[2]) if m and m[2] else size - 1, size - 1)
            if first > last:
                self.send_error(416)
                return
            self.send_response(206 if m else 200)
            self.send_header("Content-Type", "video/mp4")
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(last - first + 1))
            if m:
                self.send_header("Content-Range", f"bytes {first}-{last}/{size}")
            self.end_headers()
            left = last - first + 1
            with path.open("rb") as fh:
                fh.seek(first)
                try:
                    while left > 0 and (part := fh.read(min(CHUNK, left))):
                        self.wfile.write(part)
                        left -= len(part)
                except (BrokenPipeError, ConnectionResetError):
                    pass  # the browser stops early when it seeks

        def do_POST(self) -> None:
            if not self._local():
                return
            size = int(self.headers.get("Content-Length") or 0)
            if self.path != "/label" or not 0 < size <= 10_000:
                self.send_error(400)
            elif rnd.save(self.rfile.read(size)):
                self._send(b"{}", "application/json")
            else:
                self.send_error(400)

        def log_message(self, format: str, *args: object) -> None:
            pass

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("round", type=Path)
    ap.add_argument("--port", type=int, default=8765)
    args = ap.parse_args()
    server = make_server(Round(args.round, args.round.parent.parent / "rounds"), args.port)
    print(f"Open http://127.0.0.1:{server.server_port}  (Ctrl-C to stop)", flush=True)
    with contextlib.suppress(KeyboardInterrupt):
        server.serve_forever()


if __name__ == "__main__":
    main()
