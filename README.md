# audio-jitter-buffer

An adaptive jitter buffer for streaming audio packets. Packets arrive over a
network that reorders, delays and drops them; this holds each one until its
playout slot, hands frames out in sequence order, and fills gaps with
concealment frames instead of stalling the pipeline.

Built for voice-agent and real-time ASR (Automatic Speech Recognition) / TTS
(Text To Speech) pipelines, where a stalled stream costs more than a 20 ms
silence.

Pure Python standard library. No dependencies, no audio codecs: it works on
packet payloads as opaque bytes.

## How it works

Every packet has a sequence number and an arrival time. The buffer computes a
playout clock:

```
slot(seq) = playout_start + (seq - first_seq) * packet_ms
```

- A packet that arrives before its slot is held and played on time.
- A packet that arrives after its slot passed is counted **late** and dropped.
- A packet missing at its slot becomes a **concealed** frame (payload `None`),
  but only if a later packet has already arrived. If nothing else is buffered,
  the buffer waits rather than inventing silence, so a slow producer does not
  turn into a gap-filling loop.
- Duplicates are rejected; out-of-order arrivals are counted as **reordered**.

Delay adapts to the network. The buffer smooths interarrival jitter the way
RTP does (RFC 3550), then sets its target delay to `jitter * gain`, clamped to
`[min_delay_ms, max_delay_ms]`. Set `adaptive=False` to hold a fixed delay.

## Quickstart

```python
from audio_jitter_buffer import JitterBuffer

buf = JitterBuffer(packet_ms=20, target_delay_ms=60)

# network thread
buf.push(seq=1042, payload=opus_frame, arrival_ms=now_ms)

# playout thread, every few ms
for frame in buf.pop_ready(now_ms):
    if frame.concealed:
        player.write_silence(frame.seq)      # or run packet loss concealment
    else:
        player.write(frame.payload)
```

`push()` returns `False` for duplicates and late packets, so you can log them
without re-checking the counters.

## Install

The package uses a `src/` layout, so `python -m audio_jitter_buffer` only works once it is on the path. From the repository root:

```bash
pip install -e .
```

## Run it

Simulate a jittery, lossy stream and print the report:

```bash
python -m audio_jitter_buffer demo --packets 500 --seed 1
```

```
sent: 500 packets (20 ms each, synthetic)
received: 487
played: 486
concealed: 13 (2.6% of played slots)
late: 1
duplicates: 0
reordered: 102
jitter estimate: 15.7 ms
final target delay: 31 ms
```

Compare against a fixed delay, and get machine-readable output:

```bash
python -m audio_jitter_buffer --fixed-delay --target-delay-ms 80 demo --packets 500
python -m audio_jitter_buffer demo --packets 500 --json
```

Global flags: `--packet-ms`, `--target-delay-ms`, `--min-delay-ms`,
`--max-delay-ms`, `--fixed-delay`. Demo flags: `--packets`, `--jitter-ms`,
`--base-delay-ms`, `--reorder-rate`, `--loss-rate`, `--seed`.

## API

- `JitterBuffer(packet_ms, target_delay_ms, min_delay_ms, max_delay_ms, adaptive, jitter_gain, smooth)`
- `push(seq, payload, arrival_ms) -> bool`
- `pop_ready(now_ms) -> list[Frame]` — `Frame(seq, payload, concealed)`
- `playout_time(seq) -> float`, `pending() -> int`, `buffered_ms(now_ms) -> float`
- `stats` — `JitterStats` with received, played, concealed, late, duplicates,
  reordered, jitter estimate, target delay, and `concealment_rate`

## Limits, honestly

- The demo's network model is synthetic: Gaussian jitter with an independent
  loss and swap probability. Real networks have bursts and correlated loss, so
  the demo's concealment rates are not predictions of any real link.
- Concealed frames are empty payloads. There is no packet loss concealment
  (PLC) here; interpolation or Opus PLC is the caller's job. The buffer tells
  you exactly where the gaps are.
- Delay adaptation is one-sided: it raises the target when jitter rises and
  lowers it when jitter falls, using the smoothed estimate only. It does not
  detect spikes early or re-buffer after a stall.
- The playout clock assumes constant packet duration (`packet_ms`). Variable
  frame sizes need one buffer per stream, or a different timing model.
- A packet that arrives just after its slot is counted late even if the frame
  could still be used for concealment quality; it is dropped by design.

## Tests

```bash
pip install pytest
pytest -q
```

## License

MIT. See [LICENSE](LICENSE).
