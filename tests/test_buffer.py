import unittest

from audio_jitter_buffer.buffer import Frame, JitterBuffer, Packet


def make_buffer(**kwargs):
    defaults = dict(
        packet_ms=20.0,
        target_delay_ms=40.0,
        min_delay_ms=20.0,
        max_delay_ms=200.0,
        adaptive=False,
    )
    defaults.update(kwargs)
    return JitterBuffer(**defaults)


class ValidationTests(unittest.TestCase):
    def test_packet_ms_must_be_positive(self):
        with self.assertRaises(ValueError):
            JitterBuffer(packet_ms=0)

    def test_delay_ordering_enforced(self):
        with self.assertRaises(ValueError):
            JitterBuffer(min_delay_ms=100, target_delay_ms=50)
        with self.assertRaises(ValueError):
            JitterBuffer(target_delay_ms=300, max_delay_ms=200)

    def test_bad_gain_and_smooth(self):
        with self.assertRaises(ValueError):
            JitterBuffer(jitter_gain=0)
        with self.assertRaises(ValueError):
            JitterBuffer(smooth=0)

    def test_negative_seq_rejected(self):
        buf = make_buffer()
        with self.assertRaises(ValueError):
            buf.push(-1, b"x", 0.0)


class PushTests(unittest.TestCase):
    def test_push_accepts_new_packet(self):
        buf = make_buffer()
        self.assertTrue(buf.push(0, b"abcd", 0.0))
        self.assertEqual(buf.stats.received, 1)
        self.assertEqual(buf.pending(), 1)

    def test_duplicate_rejected(self):
        buf = make_buffer()
        buf.push(3, b"a", 0.0)
        self.assertFalse(buf.push(3, b"a", 1.0))
        self.assertEqual(buf.stats.duplicates, 1)
        self.assertEqual(buf.pending(), 1)

    def test_reordering_counted(self):
        buf = make_buffer()
        buf.push(0, b"a", 0.0)
        buf.push(2, b"c", 1.0)
        buf.push(1, b"b", 2.0)
        self.assertEqual(buf.stats.reordered, 1)

    def test_late_packet_dropped_after_start(self):
        buf = make_buffer()
        for seq in (0, 1, 2):
            buf.push(seq, b"x", 0.0)
        buf.pop_ready(0)
        buf.pop_ready(40)  # plays seq 0, next_seq becomes 1
        self.assertFalse(buf.push(0, b"x", 41.0))
        self.assertEqual(buf.stats.late, 1)

    def test_packet_before_start_is_not_late(self):
        buf = make_buffer()
        buf.push(5, b"a", 0.0)
        buf.push(3, b"b", 1.0)  # earlier seq, but playout has not started
        self.assertEqual(buf.stats.late, 0)
        self.assertEqual(buf.pending(), 2)


class PlayoutTests(unittest.TestCase):
    def test_empty_buffer_returns_nothing(self):
        self.assertEqual(make_buffer().pop_ready(1000.0), [])

    def test_nothing_due_before_delay(self):
        buf = make_buffer()
        buf.push(0, b"a", 0.0)
        self.assertEqual(buf.pop_ready(0), [])  # slot is at 0 + 40 ms
        self.assertEqual(buf.pop_ready(39.9), [])

    def test_in_order_playout(self):
        buf = make_buffer()
        for seq in (0, 1, 2):
            buf.push(seq, b"x", 0.0)
        buf.pop_ready(0)
        self.assertEqual([f.seq for f in buf.pop_ready(40)], [0])
        self.assertEqual([f.seq for f in buf.pop_ready(60)], [1])
        frames = buf.pop_ready(100)  # 80 and 100 both due
        self.assertEqual([f.seq for f in frames], [2])
        self.assertEqual(buf.stats.played, 3)

    def test_multiple_frames_in_one_call(self):
        buf = make_buffer()
        for seq in range(5):
            buf.push(seq, b"x", 0.0)
        buf.pop_ready(0)
        frames = buf.pop_ready(200)
        self.assertEqual([f.seq for f in frames], [0, 1, 2, 3, 4])

    def test_missing_packet_concealed_when_later_packet_arrived(self):
        buf = make_buffer()
        buf.push(0, b"a", 0.0)
        buf.push(2, b"c", 0.0)  # seq 1 lost
        buf.pop_ready(0)
        buf.pop_ready(40)  # seq 0
        [frame] = buf.pop_ready(60)
        self.assertTrue(frame.concealed)
        self.assertIsNone(frame.payload)
        self.assertEqual(frame.seq, 1)
        self.assertEqual(buf.stats.concealed, 1)
        [last] = buf.pop_ready(80)
        self.assertFalse(last.concealed)
        self.assertEqual(last.seq, 2)

    def test_no_concealment_when_stream_has_not_advanced(self):
        buf = make_buffer()
        buf.push(0, b"a", 0.0)
        buf.pop_ready(0)
        buf.pop_ready(40)  # seq 0 played
        # nothing else buffered: wait instead of inventing silence
        self.assertEqual(buf.pop_ready(1000), [])
        self.assertEqual(buf.stats.concealed, 0)

    def test_concealment_rate(self):
        buf = make_buffer()
        buf.push(0, b"a", 0.0)
        buf.push(2, b"c", 0.0)
        buf.pop_ready(0)
        buf.pop_ready(100)
        self.assertAlmostEqual(buf.stats.concealment_rate, 1 / 3)

    def test_playout_time_requires_start(self):
        buf = make_buffer()
        with self.assertRaises(RuntimeError):
            buf.playout_time(0)

    def test_playout_time_offsets(self):
        buf = make_buffer()
        for seq in (0, 1, 2):
            buf.push(seq, b"x", 0.0)
        buf.pop_ready(0)
        self.assertAlmostEqual(buf.playout_time(0), 40.0)
        self.assertAlmostEqual(buf.playout_time(3), 100.0)

    def test_buffered_ms(self):
        buf = make_buffer()
        for seq in range(5):
            buf.push(seq, b"x", 0.0)
        buf.pop_ready(0)
        # highest buffered slot ends at 40 + 5*20 = 140 ms
        self.assertAlmostEqual(buf.buffered_ms(40.0), 100.0)

    def test_buffered_ms_zero_when_empty(self):
        self.assertEqual(make_buffer().buffered_ms(10.0), 0.0)


class AdaptiveTests(unittest.TestCase):
    def test_fixed_mode_keeps_target(self):
        buf = make_buffer(adaptive=False, target_delay_ms=60.0)
        for seq, arrival in enumerate([0.0, 30.0, 45.0, 90.0]):
            buf.push(seq, b"x", arrival)
        self.assertAlmostEqual(buf.stats.target_delay_ms, 60.0)

    def test_adaptive_measures_jitter(self):
        buf = make_buffer(adaptive=True, target_delay_ms=60.0, min_delay_ms=20.0)
        arrivals = [0.0, 60.0, 80.0, 170.0]  # very uneven spacing
        for seq, arrival in enumerate(arrivals):
            buf.push(seq, b"x", arrival)
        self.assertGreater(buf.stats.jitter_ms, 0.0)
        self.assertGreaterEqual(buf.stats.target_delay_ms, buf.min_delay_ms)
        self.assertLessEqual(buf.stats.target_delay_ms, buf.max_delay_ms)

    def test_adaptive_clamps_to_max(self):
        buf = make_buffer(
            adaptive=True, target_delay_ms=40.0, min_delay_ms=20.0,
            max_delay_ms=50.0, jitter_gain=100.0,
        )
        for seq, arrival in enumerate([0.0, 500.0, 510.0]):
            buf.push(seq, b"x", arrival)
        self.assertAlmostEqual(buf.stats.target_delay_ms, 50.0)

    def test_steady_stream_keeps_jitter_low(self):
        buf = make_buffer(adaptive=True, target_delay_ms=60.0, min_delay_ms=20.0)
        for seq in range(20):
            buf.push(seq, b"x", seq * 20.0)
        self.assertLess(buf.stats.jitter_ms, 1.0)


class FrameTests(unittest.TestCase):
    def test_to_dict(self):
        frame = Frame(seq=4, payload=b"abcd", concealed=False)
        self.assertEqual(frame.to_dict(), {"seq": 4, "concealed": False, "bytes": 4})
        hidden = Frame(seq=5, payload=None, concealed=True)
        self.assertEqual(hidden.to_dict()["bytes"], 0)

    def test_packet_size(self):
        self.assertEqual(Packet(seq=1, payload=b"abc", arrival_ms=0.0).size, 3)

    def test_stats_to_dict(self):
        buf = make_buffer()
        buf.push(0, b"a", 0.0)
        data = buf.stats.to_dict()
        self.assertEqual(data["received"], 1)
        self.assertEqual(data["concealed"], 0)
        self.assertIn("concealment_rate", data)


if __name__ == "__main__":
    unittest.main()
