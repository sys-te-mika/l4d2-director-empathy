import sys
import unittest
import tempfile
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from director import Policy
import time
from director_host import read_request, parse_menu_command, Companion, CARRY_SECONDS


class DirectorTest(unittest.TestCase):
    def test_extreme_uses_its_own_pulse_and_releases_on_missing_signal(self):
        p = Policy("extreme",persistence=2,taunts=True)
        self.assertEqual([p.step(i,s) for i,s in enumerate([.1,.1,.45,None,.9,.9])],
                         ["baseline","extreme_pressure","extreme_pressure","baseline","baseline","baseline"])
        self.assertEqual(Policy("extreme",persistence=1,taunts=True).step(0,.9),"taunt")

    def test_game_requests_require_known_fields(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"request.txt"
            path.write_bytes(b"123 11 test extreme\x00")
            self.assertEqual(read_request(path),("123","11","test","extreme"))
            path.write_bytes(b"124 1 new neutral")
            self.assertEqual(read_request(path),("124","1","new","neutral"))
            for raw in [b"123 11 test extreme 5",b"123 11 unknown extreme",b"x 11 live extreme",b"",b"\xff"]:
                path.write_bytes(raw)
                self.assertIsNone(read_request(path))

    def test_menu_command_is_the_last_one_in_the_dump(self):
        dump = "junk\nEMPATHY_CMD camera 1\nEMPATHY_CMD personality extreme\n"
        self.assertEqual(parse_menu_command(dump),("personality","extreme"))
        self.assertIsNone(parse_menu_command("nothing here"))

    def test_live_carries_over_a_chapter_load_until_stopped(self):
        with tempfile.TemporaryDirectory() as d:
            content = Path(d)/"left4dead2"
            (content/"cfg").mkdir(parents=True)
            c = Companion(content, root=Path(d), hijack=False, log=lambda *_: None)
            calls = []
            c.start_capture = lambda kind, personality: (calls.append(kind), setattr(c, "capture", kind))
            c.stop_capture = lambda: (calls.append("stop"), setattr(c, "capture", "off"))
            c.drain = lambda: None
            def beat(token, seq, mode):
                c.request_path.write_text(f"{token} {seq} {mode} extreme", encoding="ascii")
                c.step(time.monotonic(), True)
                return c.reply_path.read_text(encoding="ascii").split()
            self.assertEqual(beat(1, 1, "new")[-1], "0")          # first chapter: live stays off
            beat(1, 2, "live")
            self.assertTrue(c.live_consent)
            c.request_seen -= 30                                    # a 30 s chapter load
            c.step(time.monotonic(), True)
            self.assertEqual(c.capture, "live")                     # capture kept loaded
            self.assertEqual(beat(2, 1, "new")[-1], "1")          # next chapter resumes
            beat(2, 2, "live")
            beat(2, 3, "off")                                       # host stops live
            self.assertEqual(c.capture, "off")
            self.assertEqual(beat(3, 1, "new")[-1], "0")
            beat(3, 2, "live")
            c.request_seen -= CARRY_SECONDS+1                       # game gone too long
            c.step(time.monotonic(), True)
            self.assertFalse(c.live_consent)
            self.assertEqual(c.capture, "off")
            beat(4, 1, "live")
            c.menu_command("start", None)                           # a new start needs a new opt-in
            self.assertEqual(beat(5, 1, "new")[-1], "0")

    def test_audio_window_survives_zero_adc_clock_and_jitter(self):
        import random
        from types import SimpleNamespace
        from unittest import mock
        import numpy as np
        import director_live
        rate, frames, clock = 16000, 320, SimpleNamespace(inputBufferAdcTime=0.0, currentTime=12345.0)
        buf, now, rng = director_live.AudioBuffer(rate), [100.0], random.Random(1)
        with mock.patch.object(director_live.time, "monotonic", lambda: now[0]):
            for i in range(250):                       # 5 s of 20 ms blocks, delivered up to 30 ms late
                now[0] = 100.0+(i+1)*frames/rate+rng.uniform(0, .03)
                buf.callback(np.full((frames, 1), .1, dtype=np.float32), frames, clock, None)
            window = buf.window(now[0]-.2, 3.0)
            self.assertIsNotNone(window)
            self.assertEqual(len(window), 3*rate)
            now[0] += 1.0                              # a 1 s stall: the buffer re-anchors
            buf.callback(np.zeros((frames, 1), dtype=np.float32), frames, clock, None)
            self.assertEqual(len(buf.blocks), 1)

    def test_neutral_and_missing_evidence(self):
        neutral = Policy("neutral")
        self.assertEqual([neutral.step(i,.99) for i in range(10)],["baseline"]*10)
        p = Policy("merciful")
        self.assertEqual([p.step(i,s) for i,s in enumerate([.8,.8,.8,.56,None,.9])],
                         ["baseline","baseline","relief","relief","baseline","baseline"])

    def test_gap_and_cooldown(self):
        p = Policy("sadistic",duration=2,cooldown=5)
        actions = [p.step(i,.1) for i in [0,1,8,9,10,11,12,13,14,15,16,17,18]]
        self.assertEqual(actions[5],"pressure")
        self.assertEqual(actions[7:12],["baseline"]*5)
        self.assertEqual(actions[-1],"pressure")

    def test_taunt_requires_opt_in(self):
        for opt,expected in [(False,"baseline"),(True,"taunt")]:
            policy = Policy("sadistic",persistence=1,taunts=opt)
            self.assertEqual(policy.step(0,.95),expected)
