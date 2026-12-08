"""Extract timestamped face features or per-window eGeMAPSv02 functionals locally."""
import argparse
import hashlib
import json
import os
import subprocess
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd


def decode(source, options):
    return ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-xerror",
            "-threads", "2", "-i", str(source), *options, "pipe:1"]


def visual(source, frames_path, windows, model, fps):
    import mediapipe as mp
    from mediapipe.tasks.python import BaseOptions, vision

    if not frames_path.exists():
        opts = vision.FaceLandmarkerOptions(base_options=BaseOptions(model_asset_path=str(model)),
                                          running_mode=vision.RunningMode.VIDEO,
                                          num_faces=1, output_face_blendshapes=True)
        width, height = 640, 360
        filters = (f"fps={fps}:start_time=0,"
                   f"scale=w='min(iw,{width})':h='min(ih,{height})':force_original_aspect_ratio=decrease,"
                   f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2")
        cmd = decode(source, ["-map","0:v:0","-vf",filters,"-threads","1","-f","rawvideo","-pix_fmt","rgb24"])
        names, samples = [], []
        with vision.FaceLandmarker.create_from_options(opts) as face, subprocess.Popen(cmd, stdout=subprocess.PIPE) as proc:
            try:
                while True:
                    raw = proc.stdout.read(width*height*3)
                    if not raw:
                        break
                    frame = mp.Image(image_format=mp.ImageFormat.SRGB,
                                     data=np.frombuffer(raw, np.uint8).reshape(height,width,3))
                    result = face.detect_for_video(frame, round(len(samples)*1000/fps))
                    scores = None
                    if result.face_blendshapes:
                        categories = result.face_blendshapes[0]
                        current = [c.category_name for c in categories]
                        if names and names != current:
                            raise ValueError("Blendshape schema changed")
                        names = current
                        scores = [c.score for c in categories]
                    samples.append(scores)
                    if len(samples) % (fps*300) == 0:
                        print(f"{source.parent.name} visual: {len(samples)//fps} s", flush=True)
            finally:
                proc.stdout.close()
            if proc.wait():
                raise RuntimeError(f"Video decoding failed: {source}")
        if not samples:
            raise ValueError(f"No frames decoded: {source}")
        matrix = np.full((len(samples), len(names)), np.nan, dtype=np.float32)
        for i, scores in enumerate(samples):
            if scores is not None:
                matrix[i] = scores
        temp = frames_path.with_suffix(".tmp.npz")
        np.savez_compressed(temp, values=matrix, names=names, fps=fps)
        os.replace(temp, frames_path)
    with np.load(frames_path) as cache:
        matrix, names = cache["values"], cache["names"]
    columns = [f"v_{name}_{stat}" for stat in ("mean","std","min","max") for name in names]
    features = []
    for row in windows.itertuples():
        block = matrix[int(np.ceil(row.start_sec*fps)):int(np.ceil(row.end_sec*fps))]
        found = block[np.isfinite(block).all(axis=1)] if len(names) else block[:0]
        coverage = len(found) / round(row.duration_sec*fps)
        if coverage >= 0.5:
            values = np.concatenate([f(found, axis=0) for f in (np.mean,np.std,np.min,np.max)])
        else:
            values = np.full(len(columns), np.nan)
        features.append([row.clip_id, coverage, *values])
    return pd.DataFrame(features, columns=["clip_id","face_coverage",*columns])


def audio(source, windows):
    import opensmile
    smile = opensmile.Smile(feature_set=opensmile.FeatureSet.eGeMAPSv02,
                            feature_level=opensmile.FeatureLevel.Functionals)
    rate = 16000
    cmd = decode(source, ["-map","0:a:0","-ac","1","-ar",str(rate),
                          "-af","aresample=async=1:first_pts=0","-f","f32le"])
    signal = np.frombuffer(subprocess.check_output(cmd), dtype="<f4")
    features = []
    for i, row in enumerate(windows.itertuples()):
        block = signal[round(row.start_sec*rate):round(row.end_sec*rate)]
        rms = float(np.sqrt(np.mean(block**2))) if block.size else 0
        db = 20*np.log10(max(rms, 1e-12))
        clip = float(np.mean(np.abs(block) >= 0.999)) if block.size else np.nan
        if len(block) == round(row.duration_sec*rate) and db >= -60:
            values = smile.process_signal(block, rate).iloc[0].to_numpy()
        else:
            values = np.full(len(smile.feature_names), np.nan)
        features.append([row.clip_id,db,clip,*values])
        if (i+1) % 500 == 0:
            print(f"{source.parent.name} audio: {i+1}/{len(windows)} windows", flush=True)
    return pd.DataFrame(features, columns=["clip_id","rms_dbfs","clipped_fraction",
                                          *["a_"+s for s in smile.feature_names]])


def extract(job):
    source, relative, group, args = job
    from importlib.metadata import version
    st = source.stat()
    signature = [relative, st.st_size, st.st_mtime_ns, args.mode,
                 hashlib.sha256(Path(__file__).read_bytes()).hexdigest()]
    if args.mode == "visual":
        signature += [args.fps, hashlib.sha256(args.model.read_bytes()).hexdigest(), version("mediapipe")]
    else:
        signature += [version("opensmile")]
    key = hashlib.sha256(json.dumps(signature).encode()).hexdigest()[:16]
    window_key = hashlib.sha256("\n".join(group.clip_id).encode()).hexdigest()[:16]
    path = args.out / f"{args.mode}-{key}-{window_key}.parquet"
    if not path.exists():
        if args.mode == "visual":
            result = visual(source, args.out/f"frames-{key}.npz", group, args.model, args.fps)
        else:
            result = audio(source, group)
        temp = path.with_suffix(".tmp.parquet")
        result.to_parquet(temp, index=False)
        os.replace(temp, path)
    print(f"Finished {args.mode} {relative}: {len(group)} windows", flush=True)
    return path


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["audio","visual"])
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--root", type=Path, default=Path("participants"))
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--model", type=Path, default=Path("models/face_landmarker.task"))
    parser.add_argument("--fps", type=int, default=5)
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--participant")
    parser.add_argument("--limit", type=int, help="First N eligible windows per recording for an audio smoke test")
    args = parser.parse_args()
    if args.fps < 1 or args.workers < 1:
        parser.error("fps and workers must be positive")
    args.out.mkdir(exist_ok=True, parents=True)
    manifest = pd.read_csv(args.manifest).dropna(subset=["label"])
    if args.participant:
        manifest = manifest[manifest.participant_id == args.participant]
    jobs = [(args.root / rel, rel, group.head(args.limit) if args.limit else group, args)
            for rel, group in manifest.groupby("source_recording")]
    if not jobs:
        parser.error("No eligible recordings")
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        files = list(pool.map(extract, jobs))
    combined = pd.concat([pd.read_parquet(p) for p in files], ignore_index=True)
    tmp = args.out / f"{args.mode}.tmp.parquet"
    combined.to_parquet(tmp, index=False)
    os.replace(tmp, args.out / f"{args.mode}.parquet")
