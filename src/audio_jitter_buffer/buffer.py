"""Adaptive jitter buffer for streaming audio packets.

Packets arrive over a network that reorders, delays and drops them. A jitter
buffer holds each packet until its playout slot, hands frames out in sequence
order, and fills gaps with concealment frames instead of stalling.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional

SILENCE = b""


@dataclass
class Packet:
    """One audio packet as received."""

    seq: int
    payload: bytes
    arrival_ms: float

    @property
    def size(self) -> int:
        return len(self.payload)


@dataclass
class Frame:
    """One playout slot, filled or concealed."""

    seq: int
    payload: Optional[bytes]
    concealed: bool
    late_arrivals: int = 0

    def to_dict(self) -> dict:
        return {
            "seq": self.seq,
            "concealed": self.concealed,
            "bytes": 0 if self.payload is None else len(self.payload),
        }


@dataclass
class JitterStats:
    """Counters for one buffer session."""

    received: int = 0
    played: int = 0
    concealed: int = 0
    late: int = 0
    duplicates: int = 0
    reordered: int = 0
    jitter_ms: float = 0.0
    target_delay_ms: float = 0.0

    @property
    def concealment_rate(self) -> float:
        total = self.played + self.concealed
        return self.concealed / total if total else 0.0

    def to_dict(self) -> dict:
        return {
            "received": self.received,
            "played": self.played,
            "concealed": self.concealed,
            "late": self.late,
            "duplicates": self.duplicates,
            "reordered": self.reordered,
            "jitter_ms": self.jitter_ms,
            "target_delay_ms": self.target_delay_ms,
            "concealment_rate": self.concealment_rate,
        }


class JitterBuffer:
    """Holds packets until their playout slot and emits frames in order.

    Timing model: packet `seq` plays at
    `playout_start_ms + (seq - first_seq) * packet_ms`.
    The buffer starts on the first `pop_ready` call that has a packet.

    Adaptive mode: the target delay follows the measured interarrival jitter
    (RFC 3550 style smoothing), clamped to [min_delay_ms, max_delay_ms].
    """

    def __init__(
        self,
        packet_ms: float = 20.0,
        target_delay_ms: float = 60.0,
        min_delay_ms: float = 20.0,
        max_delay_ms: float = 200.0,
        adaptive: bool = True,
        jitter_gain: float = 2.0,
        smooth: float = 16.0,
    ) -> None:
        if packet_ms <= 0:
            raise ValueError("packet_ms must be positive")
        if not 0 <= min_delay_ms <= target_delay_ms <= max_delay_ms:
            raise ValueError("need 0 <= min_delay_ms <= target_delay_ms <= max_delay_ms")
        if jitter_gain <= 0:
            raise ValueError("jitter_gain must be positive")
        if smooth < 1:
            raise ValueError("smooth must be >= 1")

        self.packet_ms = float(packet_ms)
        self.target_delay_ms = float(target_delay_ms)
        self.min_delay_ms = float(min_delay_ms)
        self.max_delay_ms = float(max_delay_ms)
        self.adaptive = adaptive
        self.jitter_gain = float(jitter_gain)
        self.smooth = float(smooth)

        self._packets: Dict[int, Packet] = {}
        self._first_seq: Optional[int] = None
        self._next_seq: Optional[int] = None
        self._playout_start_ms: Optional[float] = None
        self._prev_arrival: Optional[float] = None
        self._prev_seq: Optional[int] = None
        self._started = False
        self.stats = JitterStats(target_delay_ms=self.target_delay_ms)

    # ---------------------------------------------------------------- input

    def push(self, seq: int, payload: bytes, arrival_ms: float) -> bool:
        """Accept a packet. Returns True if it will be played, False if dropped.

        Dropped means: a duplicate of a packet already held, or a packet whose
        playout slot already passed (late).
        """
        if seq < 0:
            raise ValueError("seq must be >= 0")
        self.stats.received += 1

        if seq in self._packets:
            self.stats.duplicates += 1
            return False

        if self._started and self._next_seq is not None and seq < self._next_seq:
            self.stats.late += 1
            return False

        if self._prev_seq is not None and seq < self._prev_seq:
            self.stats.reordered += 1

        self._update_jitter(seq, arrival_ms)
        self._packets[seq] = Packet(seq=seq, payload=payload, arrival_ms=arrival_ms)

        if self._first_seq is None or seq < self._first_seq:
            self._first_seq = seq
        return True

    def _update_jitter(self, seq: int, arrival_ms: float) -> None:
        """RFC 3550 interarrival jitter, using seq * packet_ms as send time."""
        if self._prev_arrival is None or self._prev_seq is None:
            self._prev_arrival = arrival_ms
            self._prev_seq = seq
            return
        arrival_delta = arrival_ms - self._prev_arrival
        send_delta = (seq - self._prev_seq) * self.packet_ms
        deviation = abs(arrival_delta - send_delta)
        self.stats.jitter_ms += (deviation - self.stats.jitter_ms) / self.smooth
        self._prev_arrival = arrival_ms
        self._prev_seq = seq
        self._apply_delay()

    def _apply_delay(self) -> None:
        if not self.adaptive:
            self.stats.target_delay_ms = self.target_delay_ms
            return
        wanted = self.stats.jitter_ms * self.jitter_gain
        self.target_delay_ms = min(self.max_delay_ms, max(self.min_delay_ms, wanted))
        self.stats.target_delay_ms = self.target_delay_ms

    # --------------------------------------------------------------- output

    def playout_time(self, seq: int) -> float:
        """Wall time at which `seq` is due, in ms. Raises before start."""
        if self._playout_start_ms is None or self._first_seq is None:
            raise RuntimeError("buffer has not started; call pop_ready() first")
        return self._playout_start_ms + (seq - self._first_seq) * self.packet_ms

    def pop_ready(self, now_ms: float) -> List[Frame]:
        """Return every frame due at or before now_ms, in sequence order.

        A missing packet becomes a concealed frame only if a later packet has
        already arrived; otherwise the stream is simply not there yet and the
        buffer waits rather than inventing silence.
        """
        if not self._packets and not self._started:
            return []

        if not self._started:
            if not self._packets:
                return []
            self._started = True
            self._next_seq = min(self._packets)
            self._first_seq = self._next_seq
            self._playout_start_ms = now_ms + self.target_delay_ms

        frames: List[Frame] = []
        assert self._next_seq is not None
        while self.playout_time(self._next_seq) <= now_ms:
            seq = self._next_seq
            packet = self._packets.pop(seq, None)
            if packet is not None:
                frames.append(Frame(seq=seq, payload=packet.payload, concealed=False))
                self.stats.played += 1
            else:
                highest = max(self._packets) if self._packets else None
                if highest is None:
                    break  # nothing buffered: wait for more input
                frames.append(Frame(seq=seq, payload=None, concealed=True))
                self.stats.concealed += 1
            self._next_seq = seq + 1
        return frames

    def pending(self) -> int:
        return len(self._packets)

    def buffered_ms(self, now_ms: float) -> float:
        """How far ahead of the playout clock the buffer is running."""
        if not self._started or self._next_seq is None or not self._packets:
            return 0.0
        return max(0.0, self.playout_time(max(self._packets) + 1) - now_ms)
