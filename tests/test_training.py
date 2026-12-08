import sys
import unittest
from decimal import Decimal
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from prepare_training import pair_events, resolve
from train import metrics


class TrainingTest(unittest.TestCase):
    def test_conflicting_boris_states(self):
        events = [[0, "", "non_frustrated", ""], [2, "", "frustrated", ""],
                  [4, "", "frustrated", ""], [5, "", "non_frustrated", ""]]
        items = pair_events(events, Decimal(7), "demo/observation")
        clean, conflicts = resolve(items)
        self.assertEqual([(x.start,x.end,x.state) for x in clean],
                         [(0,2,"non_frustrated"),(4,5,"non_frustrated")])
        self.assertEqual([(a,b) for a,b,_ in conflicts],[(2,4)])
        self.assertEqual(clean[0].identifier,clean[1].identifier)
        with self.assertRaises(ValueError):
            pair_events(events[:3], Decimal(7), "demo/observation")

    def test_single_class_fold_reports_specificity(self):
        rows = pd.DataFrame({"label":[0,0],"source_recording":["v","v"],"episode_id":["[]","[]"]})
        scores = metrics(rows,[0,1])
        self.assertEqual(scores["specificity"],0.5)
        self.assertIsNone(scores["recall"])
        self.assertIsNone(scores["balanced_accuracy"])
        self.assertIsNone(scores["f1"])

    def test_overlapping_windows_count_episode_once(self):
        rows = pd.DataFrame({"label":[1,1,0],"source_recording":["v"]*3,"episode_id":['["a"]','["a"]','[]']})
        scores = metrics(rows,[1,0,0])
        self.assertEqual(scores["episode_recall"],1)
        self.assertEqual(scores["eligible_episodes"],1)
        self.assertEqual(scores["recall"],0.5)
