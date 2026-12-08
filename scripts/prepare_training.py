"""Build training manifests from zero-offset, single-media BORIS state observations."""
import argparse
import csv
import json
import re
from decimal import Decimal as D
from pathlib import Path

from compare_windows import CLASSES, Interval, summarize_recordings, write_grid, GRIDS
from inspect_sources import inventory


def csv_file(path, header, rows):
    with path.open("x", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream)
        writer.writerow(header)
        writer.writerows(rows)


def pair_events(events, duration, project):
    opened, items = {}, []
    for i, event in enumerate(events, 1):
        time, subject, state, modifiers = event[:4]
        if state not in CLASSES or not 0 <= time <= duration:
            raise ValueError(f"Unexpected event in {project}, row {i}")
        key = subject, state, modifiers
        if key in opened:
            start, first = opened.pop(key)
            if start >= time:
                raise ValueError(f"Invalid interval in {project}, row {i}")
            items.append(Interval(start, time, state, f"{project}:{first}"))
        else:
            opened[key] = time, i
    if opened or len({e[1] for e in events}) > 1:
        raise ValueError(f"Unpaired events or multiple subjects in {project}")
    return items


def resolve(items):
    clean, conflicts = [], []
    points = sorted({t for x in items for t in (x.start, x.end)})
    for start, end in zip(points, points[1:]):
        active = [x for x in items if x.start <= start < x.end]
        if len(active) == 1:
            x = active[0]
            clean.append(Interval(start, end, x.state, x.identifier))
        elif active:
            conflicts.append((start, end, [x.identifier for x in active]))
    return clean, conflicts


def prepare(args):
    sources = inventory(args.root, [])
    recordings, raw_rows, conflicts, origins = {}, [], {}, {}
    for source, info in sources["media"].items():
        recordings[source] = (Path(source).parent.as_posix(), D(info["container"]["duration"]), [])
    for project in sources["boris_projects"]:
        if project in args.skip_project:
            continue
        d = json.loads((args.root / project).read_text(encoding="utf-8-sig"), parse_float=D)
        if d["time_format"] != "s" or any(b["type"] != "State event" for b in d["behaviors_conf"].values()):
            raise ValueError(f"Unsupported BORIS format in {project}")
        for obs_id, obs in d["observations"].items():
            if not obs["events"]:
                continue
            (player, ref), = [(p, f) for p, files in obs["file"].items() for f in files]
            if obs["time offset"] or obs["media_info"]["offset"][player]:
                raise ValueError(f"Media offset requires review in {project}")
            name = Path(ref.replace(chr(92), "/")).name
            candidates = [k for k in recordings if Path(k).parent == Path(project).parent and
                          (Path(k).name == name or re.sub(r"-\d{3}(?=\.[^.]+$)", "", Path(k).name) == name)]
            if len(candidates) != 1:
                raise ValueError(f"Ambiguous or missing media for {project}: {candidates}")
            source, = candidates
            person, duration, _ = recordings[source]
            if source in origins or abs(duration - obs["media_info"]["length"][ref]) > D("0.05"):
                raise ValueError(f"Duplicate observation or duration mismatch for {source}")
            items = pair_events(obs["events"], duration, f"{Path(project).stem}/{obs_id}")
            clean, conflicts[source] = resolve(items)
            origins[source] = [project, obs_id]
            raw_rows.extend((source, x.start, x.end, x.state, x.identifier) for x in items)
            recordings[source] = (person, duration, clean)
    args.out.mkdir(parents=True, exist_ok=False)
    csv_file(args.out/"raw_intervals.csv", ["source_recording","start_sec","end_sec","state","episode_id"], raw_rows)
    audit = {"inventory": sources, "references": origins, "skipped_projects": args.skip_project,
             "conflicts": conflicts, "without_project": sorted(set(recordings)-set(origins)), "grids": {}}
    audit["by_participant"] = {person: summarize_recordings({k:v for k,v in recordings.items() if v[0]==person})
                               for person in sorted({v[0] for v in recordings.values()})}
    for width, stride in GRIDS:
        grid = f"w{width}_s{stride}"
        path = args.out / f"{grid}.csv"
        write_grid(path, recordings, width, stride, args.threshold)
        with path.open(newline="", encoding="utf-8") as stream:
            rows = list(csv.DictReader(stream))
        hits = set()
        counts = {"positive": 0, "negative": 0, "excluded": 0}
        for row in rows:
            a, b = D(row["start_sec"]), D(row["end_sec"])
            overlap = sum((min(b,y)-max(a,x) for x,y,_ in conflicts.get(row["source_recording"], [])
                           if a < y and x < b), D(0))
            row["conflict_sec"] = overlap
            row["conflict_coverage"] = overlap / width
            if overlap:
                gap = D(row["unannotated_sec"]) - overlap
                row.update(label="", reason="contradictory_annotations", unannotated_sec=gap,
                           unannotated_coverage=gap/width)
            counts[{"1":"positive","0":"negative","":"excluded"}[row["label"]]] += 1
            if row["label"] == "1":
                hits.update((row["source_recording"], e) for e in json.loads(row["episode_id"]))
        if rows:
            with path.open("w", newline="", encoding="utf-8") as stream:
                writer = csv.DictWriter(stream, fieldnames=rows[0].keys())
                writer.writeheader()
                writer.writerows(rows)
        audit["grids"][grid] = {**counts, "retained_frustration_episodes":len(hits)}
    for person, report in audit["by_participant"].items():
        conflict = sum((b-a for k,spans in conflicts.items() if recordings[k][0]==person for a,b,_ in spans),D(0))
        report["seconds"]["unannotated"] -= conflict
        report["seconds"]["conflict"] = conflict
        report["fraction_of_recorded_time"] = {k: v/report["duration_sec"] for k,v in report["seconds"].items()}
    (args.out/"audit.json").write_text(json.dumps(audit, indent=2, default=float), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("participants"))
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--skip-project", action="append", default=[], help="Relative BORIS path to omit")
    parser.add_argument("--threshold", type=D, default=D("0.8"))
    args = parser.parse_args()
    if not D(".5") < args.threshold <= 1:
        parser.error("threshold must be in (0.5, 1]")
    prepare(args)
