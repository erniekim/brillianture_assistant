import unittest

from utterance import UtteranceDetector

FRAME = b"\x00\x00" * 320  # 20 ms @ 16 kHz


def feed(detector, count, is_speech):
    events = []
    for _ in range(count):
        event = detector.process(FRAME, is_speech)
        if event:
            events.append(event)
    return events


class UtteranceDetectorTests(unittest.TestCase):
    def make(self) -> UtteranceDetector:
        return UtteranceDetector(
            frame_ms=20,
            min_speech_ms=250,
            end_silence_ms=600,
            max_utterance_ms=15000,
            pre_roll_ms=300,
        )

    def test_speech_then_silence_completes(self):
        d = self.make()
        self.assertEqual(feed(d, 10, False), [])
        self.assertEqual(feed(d, 1, True), ["start"])
        self.assertEqual(feed(d, 20, True), [])
        events = feed(d, 30, False)
        self.assertEqual(events, ["complete"])
        frames, speech_ms = d.take()
        self.assertGreater(frames[0], b"")  # frames non-empty
        self.assertGreaterEqual(speech_ms, 250)
        self.assertFalse(d.active)

    def test_short_speech_ends_but_is_short(self):
        d = self.make()
        self.assertEqual(feed(d, 1, True), ["start"])
        self.assertEqual(feed(d, 2, True), [])
        events = feed(d, 30, False)
        self.assertEqual(events, ["complete"])
        _, speech_ms = d.take()
        self.assertLess(speech_ms, 250)

    def test_max_utterance_forces_complete(self):
        d = UtteranceDetector(
            frame_ms=20,
            min_speech_ms=1,
            end_silence_ms=10_000,
            max_utterance_ms=200,
            pre_roll_ms=0,
        )
        self.assertEqual(feed(d, 1, True), ["start"])
        events = feed(d, 20, True)
        self.assertEqual(events, ["complete"])

    def test_pre_roll_included(self):
        d = self.make()
        feed(d, 5, False)
        self.assertEqual(feed(d, 1, True), ["start"])
        feed(d, 20, True)
        feed(d, 30, False)
        frames, _ = d.take()
        # 300 ms pre-roll (15 frames) + speech + trailing silence
        self.assertGreaterEqual(len(frames), 15)


if __name__ == "__main__":
    unittest.main()
