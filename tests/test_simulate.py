import contextlib
import io
import json
import unittest

from audio_jitter_buffer.buffer import JitterBuffer
from audio_jitter_buffer.cli import main
from audio_jitter_buffer.simulate import make_arrivals, run


def run_cli(argv):
    out = io.StringIO()
    err = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main(argv)
    return code, out.getvalue(), err.getvalue()


class ArrivalTests(unittest.TestCase):
    def test_deterministic(self):
        self.assertEqual(make_arrivals(50, seed=4), make_arrivals(50, seed=4))

    def test_sorted_by_arrival(self):
        arrivals = make_arrivals(100, seed=5)
        times = [t for _, t in arrivals]
        self.assertEqual(times, sorted(times))

    def test_loss_reduces_packet_count(self):
        kept = make_arrivals(200, loss_rate=0.5, seed=6)
        self.assertLess(len(kept), 200)

    def test_no_loss_keeps_every_packet(self):
        kept = make_arrivals(60, loss_rate=0.0, reorder_rate=0.0, jitter_ms=0.0,
                             seed=7)
        self.assertEqual([seq for seq, _ in kept], list(range(60)))

    def test_invalid_args(self):
        with self.assertRaises(ValueError):
            make_arrivals(0)
        with self.assertRaises(ValueError):
            make_arrivals(10, loss_rate=1.0)
        with self.assertRaises(ValueError):
            make_arrivals(10, reorder_rate=1.5)


class RunTests(unittest.TestCase):
    def test_clean_stream_conceals_nothing(self):
        arrivals = make_arrivals(80, jitter_ms=0.0, loss_rate=0.0,
                                 reorder_rate=0.0, seed=8)
        stats = run(arrivals, JitterBuffer(adaptive=False))
        self.assertEqual(stats.received, 80)
        self.assertEqual(stats.played, 80)
        self.assertEqual(stats.concealed, 0)

    def test_lossy_stream_conceals_some(self):
        arrivals = make_arrivals(200, loss_rate=0.2, jitter_ms=5.0, seed=9)
        stats = run(arrivals, JitterBuffer(adaptive=False))
        self.assertGreater(stats.concealed, 0)
        self.assertLess(stats.concealed, stats.played)

    def test_reordering_does_not_lose_packets(self):
        arrivals = make_arrivals(120, jitter_ms=2.0, loss_rate=0.0,
                                 reorder_rate=0.3, seed=10)
        stats = run(arrivals, JitterBuffer(adaptive=False))
        self.assertGreater(stats.reordered, 0)
        self.assertEqual(stats.concealed, 0)
        self.assertEqual(stats.played, 120)

    def test_empty_arrivals_rejected(self):
        with self.assertRaises(ValueError):
            run([], JitterBuffer())


class CliTests(unittest.TestCase):
    def test_demo_prints_report(self):
        code, out, _ = run_cli(["demo", "--packets", "100", "--seed", "1"])
        self.assertEqual(code, 0)
        self.assertIn("sent: 100 packets", out)
        for line in ("received:", "played:", "concealed:", "reordered:",
                     "jitter estimate:", "final target delay:"):
            self.assertIn(line, out)

    def test_demo_json(self):
        code, out, _ = run_cli(["demo", "--packets", "50", "--json"])
        self.assertEqual(code, 0)
        stats = json.loads(out)
        self.assertIn("concealment_rate", stats)
        self.assertGreater(stats["received"], 0)
        self.assertLessEqual(stats["received"], 50)

    def test_demo_deterministic(self):
        _, out1, _ = run_cli(["demo", "--packets", "60", "--seed", "3"])
        _, out2, _ = run_cli(["demo", "--packets", "60", "--seed", "3"])
        self.assertEqual(out1, out2)

    def test_fixed_delay_flag(self):
        code, out, _ = run_cli(
            ["--fixed-delay", "--target-delay-ms", "80", "demo", "--packets", "40"]
        )
        self.assertEqual(code, 0)
        self.assertIn("final target delay: 80 ms", out)

    def test_bad_delay_config_fails(self):
        code, _, err = run_cli(["--min-delay-ms", "100", "--target-delay-ms", "40",
                                "demo"])
        self.assertEqual(code, 2)
        self.assertTrue(err)

    def test_zero_packets_fails(self):
        code, _, err = run_cli(["demo", "--packets", "0"])
        self.assertEqual(code, 2)
        self.assertIn("num_packets", err)


if __name__ == "__main__":
    unittest.main()
