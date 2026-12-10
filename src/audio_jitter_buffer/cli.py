"""Command line: simulate a lossy stream through the buffer and report."""

from __future__ import annotations

import argparse
import json
import sys
from typing import List, Optional

from .buffer import JitterBuffer
from .simulate import make_arrivals, run


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="audio-jitter-buffer",
        description="Adaptive jitter buffer for streaming audio packets.",
    )
    parser.add_argument("--packet-ms", type=float, default=20.0)
    parser.add_argument("--target-delay-ms", type=float, default=60.0)
    parser.add_argument("--min-delay-ms", type=float, default=20.0)
    parser.add_argument("--max-delay-ms", type=float, default=200.0)
    parser.add_argument(
        "--fixed-delay",
        action="store_true",
        help="disable adaptive delay and hold target-delay-ms fixed",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    demo = sub.add_parser("demo", help="simulate a jittery, lossy stream")
    demo.add_argument("--packets", type=int, default=500)
    demo.add_argument("--jitter-ms", type=float, default=15.0)
    demo.add_argument("--base-delay-ms", type=float, default=40.0)
    demo.add_argument("--reorder-rate", type=float, default=0.05)
    demo.add_argument("--loss-rate", type=float, default=0.03)
    demo.add_argument("--seed", type=int, default=1)
    demo.add_argument("--json", action="store_true")
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)

    try:
        buffer = JitterBuffer(
            packet_ms=args.packet_ms,
            target_delay_ms=args.target_delay_ms,
            min_delay_ms=args.min_delay_ms,
            max_delay_ms=args.max_delay_ms,
            adaptive=not args.fixed_delay,
        )
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2

    if args.command != "demo":
        print(f"unknown command: {args.command}", file=sys.stderr)
        return 2

    try:
        arrivals = make_arrivals(
            num_packets=args.packets,
            packet_ms=args.packet_ms,
            base_delay_ms=args.base_delay_ms,
            jitter_ms=args.jitter_ms,
            reorder_rate=args.reorder_rate,
            loss_rate=args.loss_rate,
            seed=args.seed,
        )
        stats = run(arrivals, buffer)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(stats.to_dict(), indent=2))
        return 0

    sent = args.packets
    print(f"sent: {sent} packets ({args.packet_ms:.0f} ms each, synthetic)")
    print(f"received: {stats.received}")
    print(f"played: {stats.played}")
    print(f"concealed: {stats.concealed} ({100 * stats.concealment_rate:.1f}% of played slots)")
    print(f"late: {stats.late}")
    print(f"duplicates: {stats.duplicates}")
    print(f"reordered: {stats.reordered}")
    print(f"jitter estimate: {stats.jitter_ms:.1f} ms")
    print(f"final target delay: {stats.target_delay_ms:.0f} ms")
    return 0


if __name__ == "__main__":
    sys.exit(main())
