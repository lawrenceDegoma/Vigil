"""Micro-benchmark a prototype (see srlib/bench.py; Pi figures are estimates).

  uv run --project services/edge python scripts/experiments/seizure_research/bench_proto.py \
      --proto adr025 [--clip NAME]     # default: synthetic 384x187 frames
"""

from __future__ import annotations

import argparse

import numpy as np
from srlib.bench import benchmark, format_report
from srlib.data import get_clip
from srlib.proto import ClipContext
from srlib.runner import context, make_prototype

from vigil_edge.cli import build_config


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--proto", default="adr025")
    ap.add_argument("--clip", default=None, help="development clip to time on (first 60 s)")
    args = ap.parse_args()
    for spec in args.proto.split(","):
        proto = make_prototype(spec)
        if args.clip:
            clip = get_clip(args.clip)
            ctx = context(clip)
            frames = np.asarray(clip.gray[: round(60 * ctx.fps)])
        else:
            cfg = build_config([], ["preprocess.width=384"])
            ctx, frames = ClipContext("synthetic", "pi", (384, 187), 15.0, cfg), None
        print(format_report(benchmark(proto, ctx, frames)))


if __name__ == "__main__":
    main()
