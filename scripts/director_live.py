"""Local, transient webcam and optional microphone inference for the Director."""
import os
import time
from collections import deque
from contextlib import ExitStack
from threading import Lock

import joblib
import numpy as np
import pandas as pd


class AudioBuffer:
    """Recent microphone blocks on the time.monotonic() clock.

    Blocks are placed by counting samples from an anchor, so consecutive blocks are contiguous
    whatever the callback jitter. Some Windows host APIs report inputBufferAdcTime as 0, which made
    the old per-block timestamps land seconds in the past and every window come back empty. The
    anchor is reset after an overflow or when the count drifts 100 ms from the receipt time.
    """
    def __init__(self, rate):
        self.rate = rate
        self.blocks = deque()
        self.lock = Lock()
        self.anchor = None
        self.count = 0

    def callback(self, data, frames, clock, status):
        now = time.monotonic()
        received = now-frames/self.rate          # approximate start of this block
        with self.lock:
            expected = None if self.anchor is None else self.anchor+self.count/self.rate
            if status or expected is None or abs(expected-received) > .1:
                self.blocks.clear()
                self.anchor, self.count, expected = received, 0, received
            self.blocks.append((expected,data[:,0].copy()))
            self.count += frames
            while self.blocks and self.blocks[0][0] < now-8:
                self.blocks.popleft()

    def window(self, end, seconds):
        samples = np.full(round(seconds*self.rate),np.nan,dtype=np.float32)
        with self.lock:
            blocks = list(self.blocks)
        for t,block in blocks:
            offset = round((t-end+seconds)*self.rate)
            left,right = max(0,offset),min(len(samples),offset+len(block))
            if left < right:
                samples[left:right] = block[left-offset:right-offset]
        # PortAudio callback receipt has jitter. Small timestamp rounding gaps can
        # be interpolated; larger discontinuities, including missing tails, abstain.
        good = np.flatnonzero(np.isfinite(samples))
        if not len(good) or good[0]>self.rate*.005 or len(samples)-1-good[-1]>self.rate*.005:
            return None
        if len(good)>1 and np.diff(good).max()>self.rate*.005:
            return None
        return np.interp(np.arange(len(samples)),good,samples[good]).astype(np.float32)


def visual_values(samples, expected, coverage):
    found = [row for row in samples if row]
    if len(found) < expected*coverage or not found:
        return {}
    names = list(found[0])
    matrix = np.array([[row[n] for n in names] for row in found],dtype=np.float32)
    return {f"v_{n}_{stat}":float(v) for stat,func in
            (("mean",np.mean),("std",np.std),("min",np.min),("max",np.max))
            for n,v in zip(names,func(matrix,axis=0))}


def predict(bundle, profile, visual, audio):
    if profile=="visual-forest":
        if not visual:
            return None,"abstain"
        mode,key = "visual","visual_random_forest"
    else:
        mode = "audiovisual" if audio and visual else "audio" if audio else "visual" if visual else "abstain"
        if mode=="abstain":
            return None,mode
        key = mode+"_logistic"
    entry = bundle["estimators"][key]
    features = {**visual,**audio}
    frame = pd.DataFrame([[features[n] for n in entry["features"]]],columns=entry["features"]).replace(
        [np.inf,-np.inf],np.nan)
    index = list(entry["model"].classes_).index(bundle["positive_label"])
    return float(entry["model"].predict_proba(frame)[0,index]),mode


def capture(args):
    import cv2
    import mediapipe as mp
    from mediapipe.tasks.python import BaseOptions, vision

    bundle = joblib.load(args.run/"models.joblib")
    seconds,fps,stride = bundle["window_sec"],bundle["face_fps"],bundle["stride_sec"]
    rate = bundle["audio_rate"]
    with ExitStack() as stack:
        # DirectShow indices match the names the companion enumerates for the menu.
        cam = cv2.VideoCapture(args.camera, cv2.CAP_DSHOW) if os.name == "nt" else cv2.VideoCapture(args.camera)
        stack.callback(cam.release)
        face = None
        if cam.isOpened():
            face = stack.enter_context(vision.FaceLandmarker.create_from_options(vision.FaceLandmarkerOptions(
                base_options=BaseOptions(model_asset_path=str(args.face_model)),
                running_mode=vision.RunningMode.VIDEO,num_faces=1,output_face_blendshapes=True)))
        mic,smile = None,None
        if args.profile=="routed-logistic":
            import sounddevice as sd
            import opensmile
            buf = AudioBuffer(rate)
            try:
                stack.enter_context(sd.InputStream(device=args.microphone,channels=1,samplerate=rate,
                                                   dtype="float32",blocksize=320,callback=buf.callback))
                mic = buf
            except sd.PortAudioError as exc:
                print(f"Microphone unavailable: {exc}",flush=True)
            if mic:
                smile = opensmile.Smile(feature_set=opensmile.FeatureSet.eGeMAPSv02,
                                        feature_level=opensmile.FeatureLevel.Functionals)
        if not face and not mic:
            raise RuntimeError("No usable capture device for the selected profile")
        # Index features by the actual sampling slot. Slow reads leave missed slots empty.
        start = time.monotonic()
        next_slot, next_end = 0, seconds
        slots = {}
        while True:
            time.sleep(max(0,start+next_slot/fps-time.monotonic()))
            ok,image = cam.read() if face else (False,None)
            now = time.monotonic()
            slot = int((now-start)*fps)
            if ok:
                h,w = image.shape[:2]
                scale = min(1.,640/w,360/h)
                image = cv2.resize(image,(max(1,round(w*scale)),max(1,round(h*scale))))
                h,w = image.shape[:2]
                canvas = np.zeros((360,640,3),dtype=np.uint8)
                y,x = (360-h)//2,(640-w)//2
                canvas[y:y+h,x:x+w] = cv2.cvtColor(image,cv2.COLOR_BGR2RGB)
                result = face.detect_for_video(mp.Image(image_format=mp.ImageFormat.SRGB,data=canvas),
                                               round((now-start)*1000))
                if result.face_blendshapes:
                    slots[slot] = {c.category_name:c.score for c in result.face_blendshapes[0]}
            next_slot = slot+1
            # Give the audio callback 100 ms to deliver the tail of this window.
            if now-start < next_end+.1:
                continue
            end = next_end + int((now-start-next_end-.1)//stride)*stride
            first,last = round((end-seconds)*fps),round(end*fps)
            visual = visual_values([slots.get(i) for i in range(first,last)],last-first,bundle["face_min_coverage"])
            slots = {i:row for i,row in slots.items() if i>=first}
            audio = {}
            signal = mic.window(start+end,seconds) if mic else None
            if signal is not None and 20*np.log10(max(float(np.sqrt(np.mean(signal**2))),1e-12))>=bundle["audio_min_dbfs"]:
                values = smile.process_signal(signal,rate).iloc[0]
                if np.isfinite(values).any():
                    audio = {"a_"+name:float(value) for name,value in values.items()}
            score,mode = predict(bundle,args.profile,visual,audio)
            if hasattr(args,"device_status"):
                face_status = "face" if visual else "noface" if face else "unavailable"
                level = None
                if signal is not None:
                    level = 20*np.log10(max(float(np.sqrt(np.mean(signal[-rate//2:]**2))),1e-12))
                mic_status = ("unavailable" if not mic else "opening" if signal is None
                              else "signal" if level >= bundle["audio_min_dbfs"] else "quiet")
                args.device_status(face_status,mic_status,level)
            if time.monotonic()-start-end > stride:
                score,mode = None,"abstain"
            yield end,score,mode
            next_end = end+stride
