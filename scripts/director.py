"""Run the EMPATHY Director against a local mutation or a simulation."""
import argparse
import json
import math
import os
import time
import uuid
from pathlib import Path


class Policy:
    def __init__(self, personality, *, high=.65, low=.35, persistence=3, cooldown=40, duration=10, taunts=False):
        if personality not in ("neutral","merciful","sadistic","extreme") or not 0 <= low < .5 < high <= 1:
            raise ValueError("Invalid personality or decision thresholds")
        if persistence < 1 or cooldown < 0 or duration <= 0:
            raise ValueError("Invalid policy timing")
        self.personality, self.high, self.low = personality, high, low
        self.persistence, self.cooldown, self.duration = persistence, cooldown, duration
        self.taunts = taunts
        self.candidate, self.count, self.action = None, 0, "baseline"
        self.until, self.next_allowed, self.previous = 0., 0., None

    def step(self, t, score):
        gap = self.previous is not None and (t - self.previous > 1.75 or t <= self.previous)
        self.previous = t
        if gap or score is None or not math.isfinite(score) or self.personality == "neutral":
            self.candidate, self.count, self.action = None, 0, "baseline"
            return self.action
        if self.action != "baseline":
            sustaining = score <= .5 if self.action in ("pressure","extreme_pressure") else score >= .5
            if t < self.until and sustaining:
                return self.action
            self.action = "baseline"
        target = "baseline"
        if self.personality == "merciful" and score >= self.high:
            target = "relief"
        if self.personality in ("sadistic","extreme"):
            if score <= self.low:
                target = "extreme_pressure" if self.personality=="extreme" else "pressure"
            elif score >= self.high and self.taunts:
                target = "taunt"
        self.count = self.count+1 if target == self.candidate else 1
        self.candidate = target
        if target != "baseline" and self.count >= self.persistence and t >= self.next_allowed:
            self.action, self.until = target, t+self.duration
            self.next_allowed = self.until+self.cooldown
            self.count = 0
        return self.action


class Game:
    def __init__(self, content):
        if not (content/"scripts/vscripts/empathy_director.nut").is_file():
            raise ValueError("Install the EMPATHY mutation in the specified content directory first")
        self.folder = content/"ems"
        self.folder.mkdir(exist_ok=True)
        self.session = uuid.uuid4().hex[:12]
        self.seq = 0

    def send(self, action):
        self.seq += 1
        token = f"{self.session}-{self.seq}"
        temp = self.folder/f"empathy_director_{self.session}.tmp"
        temp.write_text(f"{token} {action}",encoding="ascii")
        os.replace(temp,self.folder/"empathy_director_command.txt")
        return token

    def status(self):
        try:
            return (self.folder/"empathy_director_status.txt").read_text(encoding="ascii").strip().strip("\x00")
        except FileNotFoundError:
            return ""


def replay(args):
    import pandas as pd
    visual = args.profile == "visual-forest"
    path = args.run/("out_of_fold.parquet" if visual else "routed_predictions.parquet")
    rows = pd.read_parquet(path)
    if visual:
        rows = rows[(rows.model=="random_forest") & (rows.modality=="visual")]
    rows = rows[rows.participant_id==args.participant]
    if args.recording:
        rows = rows[rows.source_recording==args.recording]
    sources = rows.source_recording.unique()
    if len(sources) != 1:
        raise ValueError(f"Select one recording for the participant. Candidates: {list(sources)}")
    manifest = pd.read_csv(args.manifest, usecols=["source_recording","clip_id","end_sec"])
    timeline = manifest[manifest.source_recording==sources[0]].merge(
        rows[["clip_id","score","modality"]],on="clip_id",how="left",validate="one_to_one").sort_values("end_sec")
    if rows.empty or not set(rows.clip_id).issubset(set(timeline.clip_id)):
        raise ValueError("Replay manifest and predictions differ")
    for r in timeline.itertuples():
        if pd.isna(r.score):
            yield r.end_sec,None,"abstain"
        else:
            # Held-out logistic scores are decision margins. RF scores are probabilities.
            score = r.score if visual else 1/(1+math.exp(-max(-700,min(700,r.score))))
            yield r.end_sec,score,r.modality


def demo():
    for t in range(20):
        yield float(t), (.95 if 3 <= t < 12 else .05), "scripted"


def main(args):
    policy = Policy(args.personality,high=args.high,low=args.low,persistence=args.persistence,
                    cooldown=args.cooldown,duration=args.duration,taunts=args.taunts)
    sink = Game(args.game_dir) if args.game_dir else None
    if args.source == "live":
        from director_live import capture
        rows = capture(args)
    elif args.source == "replay":
        rows = replay(args)
    else:
        rows = demo()
    path = args.log or Path("results/director")/f"{args.source}-{uuid.uuid4().hex[:12]}.jsonl"
    path.parent.mkdir(parents=True,exist_ok=True)
    previous, start, first, acknowledged = None, time.monotonic(), None, False
    with path.open("x",encoding="utf-8") as log:
        try:
            for t,score,mode in rows:
                if first is None:
                    start, first = time.monotonic(), t
                if args.seconds is not None and t-first >= args.seconds:
                    break
                if sink and args.source != "live":
                    time.sleep(max(0,start+t-first-time.monotonic()))
                action = policy.step(t,score)
                status = sink.status() if sink else ""
                if sink and status.startswith(sink.session+"-"):
                    acknowledged = True
                token = sink.send(action) if sink else None
                record = dict(t=round(t,3),source=args.source,modality=mode,score=score,personality=args.personality,
                              action=action,token=token,game_status=status)
                print(json.dumps(record),file=log,flush=True)
                if action != previous:
                    print(f"{t:7.1f}s  {action}",flush=True)
                previous = action
        finally:
            if sink:
                token = sink.send("baseline")
                deadline = time.monotonic()+2
                while time.monotonic()<deadline:
                    status = sink.status()
                    if status.startswith(token+" baseline "):
                        acknowledged = True
                        break
                    time.sleep(.1)
                print(json.dumps(dict(action="baseline",event="stop",token=token,game_status=status)),file=log)
            rows.close()
    print(f"Log {path}",flush=True)
    if sink and not acknowledged:
        raise SystemExit("Commands written. No acknowledgement from a running EMPATHY mutation.")


if __name__=="__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("source",choices=["demo","replay","live"])
    p.add_argument("--personality",choices=["merciful","sadistic","extreme","neutral"],default="merciful")
    p.add_argument("--profile",choices=["visual-forest","routed-logistic"],default="visual-forest")
    p.add_argument("--game-dir",type=Path,help="Local left4dead2 content folder; omit to simulate")
    p.add_argument("--participant",help="Participant folder ID for held-out replay")
    p.add_argument("--recording",help="Source path when a participant has multiple recordings")
    p.add_argument("--manifest",type=Path,default=Path("results/training-manifests/w3_s1.csv"))
    p.add_argument("--run",type=Path,default=Path("results/loso-training"))
    p.add_argument("--face-model",type=Path,default=Path("models/face_landmarker.task"))
    p.add_argument("--camera",type=int,default=0)
    p.add_argument("--microphone",type=int,help="PortAudio input device index; defaults to the system input")
    p.add_argument("--high",type=float,default=.65)
    p.add_argument("--low",type=float,default=.35)
    p.add_argument("--persistence",type=int,default=3)
    p.add_argument("--cooldown",type=float,default=40)
    p.add_argument("--duration",type=float,default=10)
    p.add_argument("--taunts",action="store_true")
    p.add_argument("--seconds",type=float,help="Limit source duration")
    p.add_argument("--log",type=Path)
    main(p.parse_args())
