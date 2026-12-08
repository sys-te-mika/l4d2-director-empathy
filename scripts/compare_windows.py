"""Compare window grids on locally prepared, second-based annotation tables."""

import argparse
import csv
import json
from collections import Counter
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path


CLASSES = ("frustrated", "non_frustrated", "uncertain")
STATES = (*CLASSES, "unannotated")
GRIDS = ((3, 1), (5, 2), (10, 5), (10, 10))
ZERO = Decimal(0)


@dataclass(frozen=True)
class Interval:
    start: Decimal
    end: Decimal
    state: str
    identifier: str


def number(value):
    result = Decimal(value)
    if not result.is_finite():
        raise ValueError(f"Expected a finite number, got {value!r}")
    return result


def rows(path, required):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if not required.issubset(reader.fieldnames or ()):
            raise ValueError(f"{path} needs columns {sorted(required)}")
        for line, row in enumerate(reader, 2):
            if any(not (row[key] or "").strip() for key in required):
                raise ValueError(f"{path} line {line} has a missing required value")
            yield row


def read_tables(recording_path, interval_path):
    recordings = {}
    for row in rows(recording_path, {"source_recording", "participant_id", "duration_sec"}):
        source = row["source_recording"]
        duration = number(row["duration_sec"])
        if source in recordings or duration <= 0:
            raise ValueError(f"Duplicate recording or invalid duration for {source}")
        recordings[source] = (row["participant_id"], duration, [])
    if not recordings:
        raise ValueError("The recording table is empty")
    for row in rows(interval_path, {"source_recording", "start_sec", "end_sec", "state", "episode_id"}):
        source = row["source_recording"]
        if source not in recordings:
            raise ValueError(f"Unknown recording {source}")
        recordings[source][2].append(Interval(number(row["start_sec"]), number(row["end_sec"]),
                                              row["state"], row["episode_id"]))
    return recordings


def validate(source, duration, intervals):
    intervals.sort(key=lambda interval: interval.start)
    previous_end = ZERO
    seen = set()
    errors = []
    for item in intervals:
        problems = []
        if item.identifier in seen:
            problems.append("duplicate episode ID")
        seen.add(item.identifier)
        if item.state not in CLASSES:
            problems.append("unknown class")
        if not ZERO <= item.start < item.end <= duration:
            problems.append("invalid bounds")
        if item.start < previous_end:
            problems.append("overlap")
        previous_end = max(previous_end, item.end)
        if problems:
            errors.append(f"{source}, {item.identifier}: {', '.join(problems)}")
    return errors


def windows(duration, intervals, width, stride, threshold):
    first = 0
    start = ZERO
    while start + width <= duration:
        end = start + width
        while first < len(intervals) and intervals[first].end <= start:
            first += 1
        seconds = dict.fromkeys(CLASSES, ZERO)
        episodes = []
        i = first
        while i < len(intervals) and intervals[i].start < end:
            item = intervals[i]
            seconds[item.state] += min(end, item.end) - max(start, item.start)
            if item.state == "frustrated":
                episodes.append(item.identifier)
            i += 1
        seconds["unannotated"] = width - sum(seconds.values())
        ratios = {key: value / width for key, value in seconds.items()}
        label = ""
        reason = "insufficient_verified_coverage"
        if ratios["frustrated"] >= threshold:
            label, reason = 1, "frustration_threshold_met"
        elif ratios["non_frustrated"] >= threshold:
            label, reason = 0, "non_frustration_threshold_met"
        yield start, end, seconds, ratios, episodes, label, reason
        start += stride


def distribution(values):
    if not values:
        return None
    ordered = sorted(values)
    stats = {"min": ordered[0], "max": ordered[-1], "mean": sum(values) / len(values)}
    for percent in (10, 25, 50, 75, 90, 95):
        index = Decimal(len(values) - 1) * percent / 100
        lo = int(index)
        hi = min(lo + 1, len(values) - 1)
        stats[f"p{percent}"] = ordered[lo] + (index - lo) * (ordered[hi] - ordered[lo])
    return stats


def summarize_recordings(recordings):
    duration = sum(length for _, length, _ in recordings.values())
    intervals = [item for _, _, items in recordings.values() for item in items]
    seconds = {state: sum((x.end - x.start for x in intervals if x.state == state), ZERO)
               for state in CLASSES}
    seconds["unannotated"] = duration - sum(seconds.values())
    return {
        "recordings": len(recordings),
        "duration_sec": duration,
        "interval_counts": {state: sum(x.state == state for x in intervals) for state in CLASSES},
        "seconds": seconds,
        "fraction_of_recorded_time": {state: value / duration for state, value in seconds.items()},
        "frustration_duration_sec": distribution([x.end - x.start for x in intervals if x.state == "frustrated"]),
    }


def write_grid(path, recordings, width, stride, threshold):
    prefixes = ("frustration", "non_frustration", "uncertain", "unannotated")
    columns = ["clip_id", "participant_id", "source_recording", "start_sec", "end_sec", "duration_sec",
               *(p + "_sec" for p in prefixes), *(p + "_coverage" for p in prefixes),
               "label", "episode_id", "reason"]
    all_counts = Counter(frustrated=0, non_frustrated=0, excluded=0)
    by_person = {}
    details = {}
    with path.open("x", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(columns)
        for source, (person, duration, intervals) in recordings.items():
            counts = by_person.setdefault(person, dict.fromkeys(all_counts, 0))
            hits = {x.identifier: 0 for x in intervals if x.state == "frustrated"}
            for start, end, secs, ratios, episodes, label, reason in windows(
                    duration, intervals, width, stride, threshold):
                group = {1: "frustrated", 0: "non_frustrated", "": "excluded"}[label]
                counts[group] += 1
                all_counts[group] += 1
                if label == 1:
                    for identifier in episodes:
                        hits[identifier] += 1
                writer.writerow([f"{source}@{width}-{stride}-{start}", person, source, start, end, width,
                                 *(secs[k] for k in STATES), *(ratios[k] for k in STATES),
                                 label, json.dumps(episodes), reason])
            details[source] = hits
    episode_counts = [count for hits in details.values() for count in hits.values()]
    return {"windows": all_counts, "windows_by_participant": by_person,
            "lost_frustration_episodes": episode_counts.count(0),
            "retained_frustration_episodes": sum(count > 0 for count in episode_counts),
            "positive_windows_touching_each_episode": details}


def run(args):
    if not Decimal("0.5") < args.threshold <= 1:
        raise ValueError("Threshold must exceed 0.5 and be at most 1")
    recordings = read_tables(args.recordings, args.intervals)
    if args.participant:
        recordings = {k: v for k, v in recordings.items() if v[0] == args.participant}
        if not recordings:
            raise ValueError(f"Unknown participant {args.participant}")
    errors = [error for source, (_, duration, items) in recordings.items()
              for error in validate(source, duration, items)]
    if errors:
        raise ValueError("\n".join(errors))
    people = sorted({person for person, _, _ in recordings.values()})
    report = {"threshold": args.threshold, "participant_count": len(people),
              "dataset": summarize_recordings(recordings), "by_participant": {}, "grids": {}}
    for person in people:
        report["by_participant"][person] = summarize_recordings(
            {k: v for k, v in recordings.items() if v[0] == person})
    args.output.mkdir(parents=True, exist_ok=False)
    for width, stride in GRIDS:
        name = f"w{width}_s{stride}"
        report["grids"][name] = write_grid(args.output / f"{name}.csv", recordings, width, stride, args.threshold)
    (args.output / "comparison.json").write_text(json.dumps(report, indent=2, default=float), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--recordings", type=Path, required=True)
    parser.add_argument("--intervals", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True, help="New private output directory")
    parser.add_argument("--participant", help="Limit the pilot to one participant")
    parser.add_argument("--threshold", type=number, default=Decimal("0.8"))
    try:
        run(parser.parse_args())
    except (OSError, ValueError, InvalidOperation) as exc:
        parser.exit(1, f"{exc}\n")
