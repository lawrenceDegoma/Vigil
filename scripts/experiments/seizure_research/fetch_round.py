"""Copy one round of alert clips from the project's private storage to this machine.

Read-only on the cloud side: it only copies files. The list comes from a read-only query
(``--sql`` prints it; run it in the Supabase SQL editor or through a read-only tool) saved
as ``data/private/research/clips-new/list-<date>.txt``, one line per clip:

  <YYYY-MM-DD-HHMM> <clip id> <sha256> [storage path]

Clips already here are not copied again. A clip whose checksum differs is reported and
must not be used. Nothing is uploaded.
"""

from __future__ import annotations

import argparse
import hashlib
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
BUCKET = "ss:///incident-clips/"
SQL = """\
select to_char(i.started_at at time zone 'America/Los_Angeles', 'YYYY-MM-DD-HH24MI')
       || ' ' || f.clip_id || ' ' || f.sha256 || ' ' || f.storage_path as line
from public.incidents i
join public.clip_incidents ci on ci.incident_id = i.id
join public.clip_files f on f.clip_id = ci.clip_id and f.part_index = 0
where i.signal_type = 'convulsion' and i.alerted_at is not null
  and f.uploaded_at is not null and i.started_at > '<last round>'
order by i.started_at;"""


def fetch(line: str, folder: Path) -> tuple[str, bool]:
    name, _clip_id, sha, *rest = line.split()
    out = folder / f"{name}-incident.mp4"
    if not out.exists():
        if not rest:
            return f"{name}: not here, and the list has no storage path", False
        cmd = ["npx", "--no-install", "supabase", "storage", "cp", BUCKET + rest[0], str(out)]
        done = subprocess.run(
            [*cmd, "--linked", "--experimental"], cwd=ROOT, capture_output=True, text=True
        )
        if done.returncode != 0 or not out.exists():
            return f"{name}: copy failed: {done.stderr.strip()[-200:]}", False
    if hashlib.sha256(out.read_bytes()).hexdigest() != sha:
        return f"{name}: CHECKSUM DIFFERS, do not use {out.name}", False
    return f"{name}: ok", True


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("round", type=Path, nargs="?")
    ap.add_argument("--sql", action="store_true", help="print the read-only query and stop")
    args = ap.parse_args()
    if args.sql or args.round is None:
        print(SQL)
        return 0
    lines = [ln for ln in args.round.read_text().splitlines() if ln.strip()]
    with ThreadPoolExecutor(4) as pool:
        results = list(pool.map(lambda ln: fetch(ln, args.round.parent), lines))
    print("\n".join(text for text, _ in results))
    return 0 if all(ok for _, ok in results) else 1


if __name__ == "__main__":
    sys.exit(main())
