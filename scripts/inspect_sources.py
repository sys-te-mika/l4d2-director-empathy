"""Inventory a local dataset before choosing recording and annotation mappings."""

import argparse
import csv
import json
import subprocess
from pathlib import Path


MEDIA = ".mp4 .mkv .mov .avi .webm .m4v .mts .m2ts .mpg .mpeg .wmv .flv .3gp".split()


def probe(path):
    cmd = ["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", str(path)]
    proc = subprocess.run(cmd, capture_output=True, encoding="utf-8", errors="replace")
    if proc.returncode:
        return {"error": proc.stderr.strip()}
    info = json.loads(proc.stdout)
    fields = ("index", "codec_type", "codec_name", "width", "height", "sample_aspect_ratio",
              "r_frame_rate", "avg_frame_rate", "sample_rate", "channels", "channel_layout",
              "time_base", "start_time", "duration", "side_data_list")
    streams = []
    for stream in info.get("streams", []):
        selected = {key: stream[key] for key in fields if key in stream}
        if "rotate" in stream.get("tags", {}):
            selected["rotate"] = stream["tags"]["rotate"]
        streams.append(selected)
    return {"container": {k: info["format"].get(k) for k in ("format_name", "start_time", "duration")},
            "streams": streams, "has_audio": any(s["codec_type"] == "audio" for s in streams)}


def table_preview(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        sample = stream.read(32768)
        dialect = csv.Sniffer().sniff(sample, delimiters=",\t;")
        stream.seek(0)
        reader = csv.reader(stream, dialect)
        preview = []
        for row in reader:
            preview.append(row)
            if len(preview) == 5:
                break
    return {"delimiter": dialect.delimiter, "first_rows": preview}


def inventory(root, extra_formats):
    if not root.is_dir():
        raise ValueError(f"Missing dataset directory: {root}")
    media = set(MEDIA) | {"." + value.lower().lstrip(".") for value in extra_formats}
    result = {"media": {}, "tables": {}, "boris_projects": [], "other_files": []}
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(root).as_posix()
        suffix = path.suffix.lower()
        if suffix in media:
            result["media"][rel] = probe(path)
        elif suffix in (".csv", ".tsv"):
            try:
                result["tables"][rel] = table_preview(path)
            except (csv.Error, UnicodeError) as exc:
                result["tables"][rel] = {"error": str(exc)}
        elif suffix == ".boris":
            result["boris_projects"].append(rel)
        else:
            result["other_files"].append(rel)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--output", type=Path, required=True, help="New private JSON file")
    parser.add_argument("--media-extension", action="append", default=[])
    args = parser.parse_args()
    try:
        result = inventory(args.root.resolve(), args.media_extension)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("x", encoding="utf-8") as out:
            json.dump(result, out, indent=2)
    except (OSError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")
