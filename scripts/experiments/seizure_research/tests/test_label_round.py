"""The local labelling page: serves only listed clips, only to itself, and keeps answers."""

from __future__ import annotations

import http.client
import json
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest
from label_round import Round, make_server

NAMES = ["2000-01-01-0000", "2000-01-02-0000", "2000-01-03-0000"]


@pytest.fixture
def served(tmp_path: Path) -> Iterator[tuple[Round, int]]:
    clips = tmp_path / "clips"
    clips.mkdir()
    for n in NAMES:
        (clips / f"{n}-incident.mp4").write_bytes(n.encode() * 10)
    listing = clips / "list-2000-01-04.txt"
    listing.write_text("".join(f"{n} id sha\n" for n in NAMES))
    rnd = Round(listing, tmp_path / "rounds")
    server = make_server(rnd, 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield rnd, server.server_port
    server.shutdown()
    server.server_close()


def ask(port: int, method: str, path: str, body: str | None = None, **headers: str):
    con = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    con.request(method, path, body, {k.replace("_", "-"): v for k, v in headers.items()})
    r = con.getresponse()
    return r.status, r.read(), dict(r.getheaders())


def test_page_hides_names_and_clips_support_seeking(served: tuple[Round, int]) -> None:
    rnd, port = served
    status, page, _ = ask(port, "GET", "/")
    assert status == 200 and not any(n.encode() in page for n in NAMES)  # no dates, no rules
    whole = rnd.clips["c1"].encode() * 10
    assert ask(port, "GET", "/clip/c1")[1] == whole
    status, part, head = ask(port, "GET", "/clip/c1", Range="bytes=5-9")
    assert (status, part) == (206, whole[5:10])
    assert head["Content-Range"] == f"bytes 5-9/{len(whole)}"
    assert ask(port, "GET", "/clip/../list-2000-01-04.txt")[0] == 404


def test_labels_are_saved_and_reloaded(served: tuple[Round, int], tmp_path: Path) -> None:
    rnd, port = served
    body = json.dumps({"clip": "c2", "behavior": "tail_wag", "note": "</script>"})
    assert ask(port, "POST", "/label", body)[0] == 200
    want = {rnd.clips["c2"]: {"behavior": "tail_wag", "note": "</script>"}}
    assert json.loads((tmp_path / "rounds" / "2000-01-04.labels.json").read_text()) == want
    again = Round(tmp_path / "clips" / "list-2000-01-04.txt", tmp_path / "rounds")
    assert again.done == want and again.clips == rnd.clips
    assert ask(port, "GET", "/")[1].count(b"</script>") == 1
    for bad in ('{"clip":"c9","behavior":"other"}', '{"clip":"c1","behavior":"x"}', "[]", "no"):
        assert ask(port, "POST", "/label", bad)[0] == 400


def test_other_sites_are_refused(served: tuple[Round, int]) -> None:
    _, port = served
    assert ask(port, "GET", "/", Host="evil.example")[0] == 403
    body = json.dumps({"clip": "c1", "behavior": "other"})
    assert ask(port, "POST", "/label", body, Origin="https://evil.example")[0] == 403
