"""Count how often the Director's safety rules block an intervention.

Every held-out recording is replayed through director.Policy with its default
settings. A window "wants to act" when its score crosses the personality's
threshold (>= high for Merciful, <= low for Sadistic). Windows that only keep an
intervention running that has already started are counted separately and left
out. A window that wants to act is either:

  triggered  - it starts a new intervention;
  blocked    - persistence or cooldown stops it.

Triggered precision is the share of triggered windows labelled frustrated.
"""
import argparse
import math
from pathlib import Path

import pandas as pd

from director import Policy

PROFILES = ("routed-logistic", "visual-forest")
PERSONALITIES = ("merciful", "sadistic")


def load(run, profile):
    if profile == "visual-forest":
        rows = pd.read_parquet(run/"out_of_fold.parquet")
        return rows[(rows.model == "random_forest") & (rows.modality == "visual")]
    return pd.read_parquet(run/"routed_predictions.parquet")


def to_probability(score, profile):
    # Same conversion as director.replay: logistic scores are decision margins.
    if pd.isna(score):
        return None
    if profile == "visual-forest":
        return float(score)
    return 1/(1+math.exp(-max(-700, min(700, score))))


def evaluate(rows, manifest, profile, personality):
    c = dict(windows=0, wanted=0, sustained=0, triggered=0, blocked=0,
             blocked_persistence=0, blocked_cooldown=0, triggered_frustrated=0, wanted_frustrated=0)
    for recording, group in rows.groupby("source_recording"):
        timeline = manifest[manifest.source_recording == recording].merge(
            group[["clip_id", "score", "label"]], on="clip_id", how="left",
            validate="one_to_one").sort_values("end_sec")
        policy = Policy(personality)
        for r in timeline.itertuples():
            score = to_probability(r.score, profile)
            before, next_allowed = policy.action, policy.next_allowed
            action = policy.step(r.end_sec, score)
            if score is None:
                continue
            c["windows"] += 1
            wants = score >= policy.high if personality == "merciful" else score <= policy.low
            if not wants:
                continue
            if before != "baseline" and action == before:
                c["sustained"] += 1
                continue
            frustrated = int(r.label == 1)
            c["wanted"] += 1
            c["wanted_frustrated"] += frustrated
            if action != "baseline" and action != before:
                c["triggered"] += 1
                c["triggered_frustrated"] += frustrated
            else:
                c["blocked"] += 1
                c["blocked_cooldown" if r.end_sec < next_allowed else "blocked_persistence"] += 1
    ratio = lambda a, b: a/b if b else float("nan")
    c["blocked_share"] = ratio(c["blocked"], c["wanted"])
    c["blocked_share_incl_sustained"] = ratio(c["blocked"], c["wanted"]+c["sustained"])
    c["triggered_precision"] = ratio(c["triggered_frustrated"], c["triggered"])
    c["wanted_precision"] = ratio(c["wanted_frustrated"], c["wanted"])
    return c


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--run", type=Path, default=Path("results/loso-training"))
    p.add_argument("--manifest", type=Path, default=Path("results/training-manifests/w3_s1.csv"))
    p.add_argument("--out", type=Path, help="Optional CSV output path")
    args = p.parse_args()
    manifest = pd.read_csv(args.manifest, usecols=["source_recording", "clip_id", "end_sec"])
    results = []
    for profile in PROFILES:
        rows = load(args.run, profile)
        for personality in PERSONALITIES:
            results.append(dict(profile=profile, personality=personality,
                                **evaluate(rows, manifest, profile, personality)))
    table = pd.DataFrame(results)
    if args.out:
        table.to_csv(args.out, index=False)
    show = table[["profile", "personality", "wanted", "triggered", "blocked", "blocked_persistence",
                  "blocked_cooldown", "sustained", "blocked_share", "triggered_precision"]]
    print(show.to_string(index=False, float_format=lambda x: f"{x:.1%}"))


if __name__ == "__main__":
    main()
