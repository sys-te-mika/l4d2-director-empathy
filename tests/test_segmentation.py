import csv
import json
import tempfile
import unittest
from argparse import Namespace
from decimal import Decimal
from pathlib import Path

from scripts.compare_windows import Interval, run, validate, windows


class SegmentationTest(unittest.TestCase):
    def test_boundaries_and_unknown_time(self):
        items = [Interval(0, 4, "frustrated", "a"), Interval(4, 5, "uncertain", "b"),
                 Interval(6, 10, "non_frustrated", "c")]
        rows = list(windows(10, items, 5, 5, Decimal("0.8")))
        self.assertEqual([r[5] for r in rows], [1, 0])
        self.assertEqual([r[2]["uncertain"] for r in rows], [1, 0])
        self.assertEqual([r[2]["unannotated"] for r in rows], [0, 1])
        self.assertEqual([r[4] for r in rows], [["a"], []])

    def test_validation_collects_conflicts(self):
        items = [Interval(0, 2, "uncertain", "a"), Interval(1, 12, "unknown", "a")]
        errors = validate("source", 10, items)
        for issue in ("duplicate episode ID", "invalid bounds", "overlap", "unknown class"):
            self.assertIn(issue, errors[0])

    def test_pilot_and_all_grids(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            recordings = root / "recordings.csv"
            recordings.write_text("source_recording,participant_id,duration_sec\na,P,13\nb,Q,10\n")
            intervals = root / "intervals.csv"
            intervals.write_text("source_recording,start_sec,end_sec,state,episode_id\n"
                                 "a,1,4,frustrated,short\na,7,12,non_frustrated,negative\n")
            args = Namespace(recordings=recordings, intervals=intervals, threshold=Decimal("0.8"),
                             participant="P", output=root / "pilot")
            run(args)
            pilot = json.loads((args.output / "comparison.json").read_text())
            self.assertEqual(pilot["participant_count"], 1)
            self.assertEqual(pilot["dataset"]["seconds"]["unannotated"], 5)
            self.assertEqual(pilot["grids"]["w3_s1"]["lost_frustration_episodes"], 0)
            self.assertEqual(pilot["grids"]["w5_s2"]["lost_frustration_episodes"], 1)
            args.participant, args.output = None, root / "full"
            run(args)
            for name in ("w3_s1", "w5_s2", "w10_s5", "w10_s10"):
                with (args.output / f"{name}.csv").open(newline="") as stream:
                    rows = list(csv.DictReader(stream))
                unknown = [r for r in rows if r["participant_id"] == "Q"]
                self.assertTrue(unknown)
                self.assertTrue(all(r["label"] == "" and Decimal(r["unannotated_coverage"]) == 1
                                    for r in unknown))
                for row in rows:
                    self.assertLessEqual(Decimal(row["end_sec"]), 13 if row["participant_id"] == "P" else 10)


if __name__ == "__main__":
    unittest.main()
