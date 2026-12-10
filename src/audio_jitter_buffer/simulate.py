"""Synthetic network conditions for the demo.

Made-up numbers: arrival jitter is Gaussian with an optional extra burst,
reordering swaps neighbouring packets, and loss drops packets outright. Real
networks are burstier and more correlated than this.
"""

from __future__ import annotations

import random
from typing import List, Tuple

from .buffer import JitterBuffer, JitterStats

# seq -> arrival time in ms
Arrivals = List[Tuple[int, float]]


def make_arrivals(
    num_packets: int = 500,
    packet_ms: float = 20.0,
    base_delay_ms: float = 40.0,
    jitter_ms: float = 15.0,
    reorder_rate: float = 0.05,
    loss_rate: float = 0.03,
    seed: int = 1,
) -> Arrivals:
    """Build (seq, arrival_ms) pairs for a simulated stream."""
    if num_packets <= 0:
        raise ValueError("num_packets must be positive")
    if not 0.0 <= reorder_rate < 1.0:
        raise ValueError("reorder_rate must be in [0, 1)")
    if not 0.0 <= loss_rate < 1.0:
        raise ValueError("loss_rate must be in [0, 1)")

    rng = random.Random(seed)
    arrivals: Arrivals = []
    for seq in range(num_packets):
        if rng.random() < loss_rate:
            continue
        send_ms = seq * packet_ms
        delay = base_delay_ms + rng.gauss(0.0, jitter_ms)
        arrivals.append((seq, send_ms + max(0.0, delay)))

    # reorder: swap arrival times of neighbouring surviving packets
    for i in range(len(arrivals) - 1):
        if rng.random() < reorder_rate:
            a, b = arrivals[i], arrivals[i + 1]
            arrivals[i] = (a[0], b[1])
            arrivals[i + 1] = (b[0], a[1])

    arrivals.sort(key=lambda item: item[1])
    return arrivals


def run(
    arrivals: Arrivals,
    buffer: JitterBuffer,
    tail_ms: float = 1000.0,
) -> JitterStats:
    """Push every arrival, draining due frames as time advances."""
    if not arrivals:
        raise ValueError("no arrivals to play")

    now = 0.0
    for seq, arrival_ms in arrivals:
        now = max(now, arrival_ms)
        buffer.push(seq, bytes([seq % 256]) * 4, now)
        buffer.pop_ready(now)

    # let the buffer drain whatever is still queued
    deadline = now + tail_ms
    while buffer.pending() and now <= deadline:
        now += buffer.packet_ms
        buffer.pop_ready(now)
    return buffer.stats
