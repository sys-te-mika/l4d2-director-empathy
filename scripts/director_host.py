"""EMPATHY companion for Left 4 Dead 2.

Bridges the native main-menu setup screen and the empathy_director mutation to local
capture. Devices stay closed until the host selects Test or Enable live Director.

  Menu -> companion : a menu button runs `echo EMPATHY_CMD ...;condump`; we read the dump.
  Companion -> menu : the menu's wait loop re-executes cfg/empathy_live.cfg, which we write.
  Mutation <-> us   : ems/empathy_host_request.txt and ems/empathy_host_reply.txt.
"""
import argparse
import json
import math
import multiprocessing as mp
import os
import re
import socket
import subprocess
import sys
import time
import uuid
from pathlib import Path
from queue import Empty, Full

ROOT = Path(__file__).resolve().parents[1]
PERSONALITIES = ("neutral", "merciful", "sadistic", "extreme")
MODES = ("off", "test", "live", "new")   # new: a freshly loaded chapter asking whether to resume live
METER = 10                       # segments in the menu's level meter
METER_FLOOR, METER_TOP = -70.0, -20.0
TEST_SECONDS = 30
MENU_IDLE_SECONDS = 180          # the menu loop stops after this long without a menu click
CARRY_SECONDS = 90               # live consent and the capture survive a chapter load this long
SCENARIOS = ("ok", "nocamera", "noface", "quiet", "nomic", "nodevices")
SCORES = ("low", "high", "none", "lowthennone")
LOCK_PORT = 47616


# ---------------------------------------------------------------- game discovery

def steam_libraries():
    roots = []
    if os.name == "nt":
        import winreg
        for hive, key, value in ((winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam", "SteamPath"),
                                 (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam", "InstallPath")):
            try:
                with winreg.OpenKey(hive, key) as k:
                    roots.append(Path(winreg.QueryValueEx(k, value)[0]))
            except OSError:
                pass
    libraries = []
    for steam in roots:
        vdf = steam/"steamapps/libraryfolders.vdf"
        try:
            text = vdf.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        libraries += [Path(p.replace("\\\\", "\\")) for p in re.findall(r'"path"\s+"([^"]+)"', text)]
        libraries.append(steam)
    return libraries


def find_game(explicit=None):
    """Return the left4dead2 content folder (the one containing gameinfo.txt)."""
    candidates = []
    if explicit:
        explicit = Path(explicit)
        candidates += [explicit, explicit/"left4dead2"]
    candidates += [lib/"steamapps/common/Left 4 Dead 2/left4dead2" for lib in steam_libraries()]
    for c in candidates:
        if (c/"gameinfo.txt").is_file():
            return c.resolve()
    raise SystemExit("Could not find Left 4 Dead 2. Pass the left4dead2 folder as an argument.")


def game_running():
    if os.name != "nt":
        return False
    out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq left4dead2.exe", "/NH"], capture_output=True,
                         text=True, creationflags=0x08000000).stdout
    return "left4dead2.exe" in out.lower()


# ---------------------------------------------------------------- devices (enumeration never opens a device)

def enumerate_devices(ffmpeg="ffmpeg"):
    cameras = []
    try:
        out = subprocess.run([ffmpeg, "-hide_banner", "-list_devices", "true", "-f", "dshow", "-i", "dummy"],
                             capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20,
                             creationflags=0x08000000 if os.name == "nt" else 0).stderr
        index = 0
        for name, kind in re.findall(r'\]\s+"([^"]+)"\s+\((video|audio|none)\)', out):
            if kind == "audio":
                continue
            if kind == "video":
                cameras.append({"name": name, "index": index})
            index += 1
    except (OSError, subprocess.SubprocessError):
        pass
    if not cameras:
        cameras = [{"name": f"Camera {i}", "index": i} for i in range(2)]
    microphones = [{"name": "Windows default input", "hostapi": None}]
    try:
        import sounddevice as sd
        apis = sd.query_hostapis()
        api = next((i for i, a in enumerate(apis) if a["name"] == "Windows DirectSound"), None)
        found = [d["name"] for d in sd.query_devices()
                 if d["max_input_channels"] > 0 and (api is None or d["hostapi"] == api)
                 and "primary sound capture" not in d["name"].lower()]
        rank = lambda n: (0 if re.search(r"micro|headset|mic\b|mic ", n, re.I) else 1)
        for name in sorted(dict.fromkeys(found), key=rank)[:5]:
            microphones.append({"name": name, "hostapi": "Windows DirectSound"})
    except Exception:
        pass
    return {"cameras": cameras[:4], "microphones": microphones}


def microphone_index(entry):
    """Resolve a saved microphone (by name) to the current PortAudio index; None = Windows default."""
    if not entry or entry.get("hostapi") is None:
        return None
    import sounddevice as sd
    apis = sd.query_hostapis()
    for i, d in enumerate(sd.query_devices()):
        if (d["max_input_channels"] > 0 and d["name"] == entry["name"]
                and apis[d["hostapi"]]["name"] == entry["hostapi"]):
            return i
    raise RuntimeError(f"Microphone not found: {entry['name']}")


def meter_level(db):
    if db is None or not math.isfinite(db):
        return 0
    return max(0, min(METER, round((db-METER_FLOOR)/(METER_TOP-METER_FLOOR)*METER)))


# ---------------------------------------------------------------- capture workers (separate process)

def quiet_worker(root=ROOT):
    """Run capture politely beside the game: below-normal priority, small thread pools, crash traces."""
    for var in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS",
                "VECLIB_MAXIMUM_THREADS"):
        os.environ[var] = "2"
    if os.name == "nt":
        import ctypes
        ctypes.windll.kernel32.SetPriorityClass(ctypes.windll.kernel32.GetCurrentProcess(), 0x4000)
    import faulthandler
    path = root/"results/director/capture-errors.log"
    path.parent.mkdir(parents=True, exist_ok=True)
    stream = open(path, "a", encoding="utf-8", buffering=1)
    print(time.strftime("%H:%M:%S ")+f"capture process {os.getpid()} started", file=stream)
    sys.stderr = stream
    if sys.stdout is None:
        sys.stdout = stream
    faulthandler.enable(stream)


def _put(queue, item):
    try:
        queue.put_nowait(item)
    except Full:
        try:
            queue.get_nowait()
        except Empty:
            pass
        try:
            queue.put_nowait(item)
        except Full:
            pass


class Preview:
    """Small always-on-top window shown only during a device test. Frames are never stored."""
    NAME = "EMPATHY camera test - not recorded"

    def __init__(self, enabled):
        self.enabled, self.created, self.dismissed = enabled, False, False

    def show(self, frame, face_box, cam, mic, level, simulated=False):
        if not self.enabled or self.dismissed:
            return
        import cv2
        import numpy as np
        if frame is None:
            img = np.full((225, 400, 3), 32, np.uint8)
            cv2.putText(img, "SIMULATED - no camera used" if simulated else "No camera image", (20, 115),
                        cv2.FONT_HERSHEY_SIMPLEX, .6, (200, 200, 200), 1, cv2.LINE_AA)
        else:
            h, w = frame.shape[:2]
            img = cv2.flip(cv2.resize(frame, (400, max(1, round(400*h/w)))), 1)   # mirror like a mirror
        h, w = img.shape[:2]
        if face_box is not None:
            x0, y0, x1, y1 = face_box
            cv2.rectangle(img, (round((1-x1)*w), round(y0*h)), (round((1-x0)*w), round(y1*h)), (80, 220, 80), 2)
        cam_text = {"face": "Face detected", "noface": "Camera on - no face detected",
                    "unavailable": "Camera unavailable", "opening": "Opening camera..."}.get(cam, cam)
        mic_text = {"signal": "Mic hears you", "quiet": "Mic quiet", "unavailable": "Mic unavailable",
                    "opening": "Opening microphone..."}.get(mic, mic)
        bar = np.zeros((54, w, 3), np.uint8)
        colour = (80, 220, 80) if cam == "face" else (60, 160, 230) if cam == "noface" else (70, 70, 230)
        cv2.putText(bar, cam_text, (8, 20), cv2.FONT_HERSHEY_SIMPLEX, .55, colour, 1, cv2.LINE_AA)
        db = "" if level is None else f" ({round(level)} dB)"
        cv2.putText(bar, mic_text+db, (8, 44), cv2.FONT_HERSHEY_SIMPLEX, .5, (220, 220, 220), 1, cv2.LINE_AA)
        filled = meter_level(level) if mic in ("quiet", "signal") else 0
        for i in range(METER):
            x = w-12-(METER-i)*13
            cv2.rectangle(bar, (x, 32), (x+9, 46), (80, 220, 80) if i < filled else (70, 70, 70), -1)
        img = np.vstack([img, bar])
        if not self.created:
            cv2.namedWindow(self.NAME, cv2.WINDOW_AUTOSIZE)
            cv2.imshow(self.NAME, img)
            cv2.waitKey(1)
            cv2.setWindowProperty(self.NAME, cv2.WND_PROP_TOPMOST, 1)
            width = 1920
            if os.name == "nt":
                import ctypes
                width = ctypes.windll.user32.GetSystemMetrics(0)
                game = ctypes.windll.user32.FindWindowW(None, "Left 4 Dead 2 - Direct3D 9")
            cv2.moveWindow(self.NAME, width-w-40, 40)
            if os.name == "nt" and game:
                ctypes.windll.user32.SetForegroundWindow(game)    # keep the game focused
            self.created = True
        cv2.imshow(self.NAME, img)
        cv2.waitKey(1)
        if cv2.getWindowProperty(self.NAME, cv2.WND_PROP_VISIBLE) < 1:
            self.dismissed = True          # the player closed it; the test itself keeps running

    def close(self):
        if self.created:
            import cv2
            cv2.destroyAllWindows()


def simulated_worker(kind, personality, scenario, scores, queue, preview=False):
    quiet_worker()
    from director import Policy
    cam = {"nocamera": "unavailable", "nodevices": "unavailable", "noface": "noface"}.get(scenario, "face")
    mic = {"quiet": "quiet", "nomic": "unavailable", "nodevices": "unavailable"}.get(scenario, "signal")
    policy, start = Policy(personality, taunts=True), time.monotonic()
    queue.put(("baseline", "opening", "opening", None))
    window = Preview(preview and kind == "test")
    time.sleep(.6)
    t = 0
    while True:
        time.sleep(.25 if kind == "test" else 1.0)
        t += 1
        level = {"signal": -32+8*math.sin(t), "quiet": -66.0}.get(mic)
        action = "baseline"
        if kind == "live":
            elapsed = time.monotonic()-start
            score = {"low": .1, "high": .9, "none": None}.get(scores, .1 if elapsed < 8 else None)
            if cam != "face" and mic != "signal":
                score = None
            action = policy.step(float(t), score)
        _put(queue, (action, cam, mic, level))
        window.show(None, None, cam, mic, level, simulated=True)


def test_worker(camera, microphone, face_model, queue, preview=True):
    """Open the selected devices and report immediate, separate feedback."""
    quiet_worker()
    import numpy as np
    cam_state, mic_state, level = "opening", "opening", [None]
    queue.put(("baseline", cam_state, mic_state, None))
    cam = face = stream = None
    window, frame, box = Preview(preview), None, None
    try:
        import sounddevice as sd

        def callback(data, frames, clock, status):
            level[0] = 20*math.log10(max(float(np.sqrt(np.mean(data[:, 0]**2))), 1e-12))
        try:
            stream = sd.InputStream(device=microphone_index(microphone), channels=1, samplerate=16000,
                                    dtype="float32", blocksize=1600, callback=callback)
            stream.start()
            mic_state = "quiet"
        except Exception as exc:
            print(f"Microphone unavailable: {exc}", flush=True)
            mic_state = "unavailable"
        import cv2
        cv2.setNumThreads(1)
        cam = cv2.VideoCapture(camera["index"], cv2.CAP_DSHOW)
        if cam.isOpened():
            import mediapipe as mpipe
            from mediapipe.tasks.python import BaseOptions, vision
            face = vision.FaceLandmarker.create_from_options(vision.FaceLandmarkerOptions(
                base_options=BaseOptions(model_asset_path=str(face_model)),
                running_mode=vision.RunningMode.VIDEO, num_faces=1))
            cam_state = "noface"
        else:
            cam_state = "unavailable"
        start, last_face = time.monotonic(), 0.0
        while True:
            now = time.monotonic()
            if face is not None:
                ok, frame = cam.read()
                if not ok:
                    cam_state, frame = "unavailable", None
                elif now-last_face >= .2:
                    last_face = now
                    rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                    result = face.detect_for_video(mpipe.Image(image_format=mpipe.ImageFormat.SRGB, data=rgb),
                                                   round((now-start)*1000))
                    cam_state = "face" if result.face_landmarks else "noface"
                    box = None
                    if result.face_landmarks:
                        xs = [p.x for p in result.face_landmarks[0]]
                        ys = [p.y for p in result.face_landmarks[0]]
                        box = (min(xs), min(ys), max(xs), max(ys))
            if mic_state != "unavailable":
                mic_state = "signal" if level[0] is not None and level[0] >= -60 else "quiet"
            _put(queue, ("baseline", cam_state, mic_state, level[0]))
            window.show(frame, box if cam_state == "face" else None, cam_state, mic_state, level[0])
            time.sleep(.05)
    finally:
        window.close()
        if face is not None:
            face.close()
        if cam is not None:
            cam.release()
        if stream is not None:
            stream.close()


def live_worker(root, personality, camera, microphone, queue):
    quiet_worker(root)
    from types import SimpleNamespace
    import cv2
    cv2.setNumThreads(1)
    from director import Policy
    from director_live import capture
    status = ["opening", "opening", None]

    def update(cam, mic, level):
        status[:] = [cam, mic, level]
    try:
        args = SimpleNamespace(run=root/"results/loso-training", face_model=root/"models/face_landmarker.task",
                               profile="routed-logistic", camera=camera["index"],
                               microphone=microphone_index(microphone), device_status=update)
        policy = Policy(personality, taunts=True)
        queue.put(("baseline", "opening", "opening", None))
        for t, score, _ in capture(args):
            _put(queue, (policy.step(t, score), *status))
    except Exception as exc:
        print(f"Capture unavailable: {exc}", flush=True)
        queue.put(("baseline", "unavailable", "unavailable", None))
        time.sleep(3600)


# ---------------------------------------------------------------- protocol helpers

def read_request(path):
    """Mutation heartbeat: '<token> <seq> <off|test|live|new> <personality>'."""
    try:
        fields = path.read_bytes().rstrip(b"\0\r\n ").decode("ascii").split()
    except (OSError, UnicodeError):
        return None
    if len(fields) != 4:
        return None
    token, seq, mode, personality = fields
    if not (token.isdecimal() and seq.isdecimal() and mode in MODES and personality in PERSONALITIES):
        return None
    return token, seq, mode, personality


def parse_menu_command(text):
    """Return the last EMPATHY_CMD in a console dump as (verb, argument)."""
    found = None
    for line in text.splitlines():
        parts = line.strip().split()
        if len(parts) >= 2 and parts[0] == "EMPATHY_CMD":
            found = (parts[1], parts[2] if len(parts) > 2 else "")
    return found


def write_atomic(path, text):
    tmp = path.with_name(path.name+f".{os.getpid()}.tmp")
    tmp.write_text(text, encoding="ascii", errors="replace")
    for _ in range(20):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:        # the game may be reading the file this instant
            time.sleep(.01)
    tmp.unlink(missing_ok=True)


def menu_cfg(state, loop):
    """The cfg the menu's wait loop executes: status lights, meter and persisted selections."""
    lines = [f'alias empathy_next "{"empathy_tick" if loop else ""}"']
    lit = lambda name, on: lines.append(f"setinfo {name} {1 if on else 0}")
    lit("empathy_ok", state.get("online", False))
    lit("empathy_testing", state["capture"] == "test")
    cam, mic = state["cam"], state["mic"]
    lit("empathy_cam_on", cam in ("noface", "face"))
    lit("empathy_cam_fail", cam == "unavailable")
    lit("empathy_face", cam == "face")
    lit("empathy_mic_on", mic in ("quiet", "signal"))
    lit("empathy_mic_fail", mic == "unavailable")
    lit("empathy_mic_hear", mic == "signal")
    filled = meter_level(state["level"]) if mic in ("quiet", "signal") else 0
    for i in range(1, METER+1):
        lit(f"empathy_meter_{i}", i <= filled)
    if not state.get("online"):
        return "\n".join(lines)+"\n"      # offline: leave the player's selections untouched
    lines.append(f"setinfo empathy_personality {state['personality']}")
    for p in PERSONALITIES:
        lit(f"empathy_p_{p}", p == state["personality"])
    for i in range(state["n_cameras"]):
        lit(f"empathy_cam_sel_{i}", i == state["camera"])
    for i in range(state["n_microphones"]):
        lit(f"empathy_mic_sel_{i}", i == state["microphone"])
    return "\n".join(lines)+"\n"


def write_offline(cfg):
    state = {"online": False, "capture": "off", "cam": "off", "mic": "off", "level": None}
    write_atomic(cfg/"empathy_live.cfg", menu_cfg(state, False))


# ---------------------------------------------------------------- companion

class Companion:
    def __init__(self, content, root=ROOT, simulate=None, scores="lowthennone", hijack=True, log=print,
                 preview=True):
        self.content, self.root, self.simulate, self.scores = content, root, simulate, scores
        self.preview = preview
        self.hijack, self.log = hijack, log
        self.ems, self.cfg = content/"ems", content/"cfg"
        self.ems.mkdir(exist_ok=True)
        devices = self.ems/"empathy_devices.json"
        self.devices = (json.loads(devices.read_text(encoding="utf-8")) if devices.exists()
                        else {"cameras": [{"name": "Camera 0", "index": 0}],
                              "microphones": [{"name": "Windows default input", "hostapi": None}]})
        self.settings = {"personality": "neutral", "camera": 0, "microphone": 0}
        try:
            saved = json.loads((self.ems/"empathy_companion.json").read_text(encoding="utf-8"))
            self.select("personality", saved.get("personality"), save=False)
            self.select("camera", str(saved.get("camera")), save=False)
            self.select("microphone", str(saved.get("microphone")), save=False)
        except (OSError, ValueError):
            pass
        self.proc = self.queue = None
        self.capture = "off"           # off | test | live
        self.capture_key = None
        self.status = ("off", "off", None)
        self.action = "baseline"
        self.crashes, self.retry_at = [], 0.0
        self.test_until = 0.0
        self.menu_loop_until = 0.0
        self.booted_for = None         # game session the menu loop was started for
        self.last_cfg = None
        self.request_seen = -100.0
        self.live_consent = False      # the host enabled live and has not stopped it this campaign
        self.started = False
        self.born = time.monotonic()
        self.serial = 0
        self.game_seen = False
        self.game_gone_since = None
        self.session_log = None
        self.request_path = self.ems/"empathy_host_request.txt"
        self.reply_path = self.ems/"empathy_host_reply.txt"
        # A heartbeat left from an earlier session only counts once it changes.
        self.request_prev = read_request(self.request_path)
        self.save()

    # -- selections
    def select(self, what, value, save=True):
        if what == "personality" and value in PERSONALITIES:
            self.settings["personality"] = value
        elif what in ("camera", "microphone") and value is not None and str(value).isdecimal():
            limit = len(self.devices["cameras" if what == "camera" else "microphones"])
            if int(value) < limit:
                self.settings[what] = int(value)
        else:
            return False
        if save:
            self.save()
        return True

    def save(self):
        write_atomic(self.ems/"empathy_companion.json", json.dumps(self.settings))
        write_atomic(self.ems/"empathy_host_settings.txt", self.settings["personality"])

    # -- capture process
    def start_capture(self, kind, personality):
        key = (kind, personality, self.settings["camera"], self.settings["microphone"])
        if self.proc is not None and self.capture_key == key and self.proc.is_alive():
            return
        now = time.monotonic()
        if self.proc is not None and self.capture_key == key:          # the worker died by itself
            self.crashes.append(now)
            self.log(f"{kind} capture process exited unexpectedly (exit code {self.proc.exitcode}); "
                     "see results/director/capture-errors.log")
            self.stop_capture()
            self.retry_at = now+5
        if now < self.retry_at:
            return
        self.crashes = [t for t in self.crashes if now-t < 300]
        if len(self.crashes) >= 3:
            if self.status != ("unavailable", "unavailable", None):
                self.log("capture keeps failing; not restarting it. Select Stop, then Enable to retry.")
            self.status, self.action = ("unavailable", "unavailable", None), "baseline"
            return
        self.stop_capture()
        camera = self.devices["cameras"][self.settings["camera"]]
        microphone = self.devices["microphones"][self.settings["microphone"]]
        self.queue = mp.Queue(maxsize=4)
        if self.simulate:
            target, args = simulated_worker, (kind, personality, self.simulate, self.scores, self.queue,
                                              self.preview)
        elif kind == "test":
            target, args = test_worker, (camera, microphone, self.root/"models/face_landmarker.task", self.queue,
                                         self.preview)
        else:
            target, args = live_worker, (self.root, personality, camera, microphone, self.queue)
        self.proc = mp.Process(target=target, args=args, daemon=True)
        self.proc.start()
        self.capture, self.capture_key, self.status = kind, key, ("opening", "opening", None)
        self.action = "baseline"
        self.log(f"{kind} started: {personality}, camera '{camera['name']}', microphone '{microphone['name']}'"
                 + (f" [simulated: {self.simulate}]" if self.simulate else ""))

    def stop_capture(self):
        if self.proc is not None:
            if self.proc.is_alive():
                self.proc.terminate()
            self.proc.join(5)
            self.queue.close()
            self.log(f"{self.capture} stopped; devices released")
        self.proc = self.queue = self.capture_key = None
        self.capture, self.status, self.action = "off", ("off", "off", None), "baseline"

    def drain(self):
        """Latest (action, cam, mic, level) from the worker, or None."""
        latest = None
        while self.queue is not None:
            try:
                latest = self.queue.get_nowait()
            except (Empty, OSError, ValueError):
                break
        if latest:
            self.action, self.status = latest[0], latest[1:]
        return latest

    # -- menu side
    def handle_menu_dumps(self):
        for dump in sorted(self.content.glob("condump*.txt")):
            try:
                text = dump.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            command = parse_menu_command(text)
            if command is None or not text.rstrip().splitlines()[-1].strip().startswith(("EMPATHY_CMD", "Dumped")):
                continue       # not one of ours; leave the player's own dumps alone
            try:
                dump.unlink()
            except OSError:
                continue
            if self.started or command[0] in ("personality", "camera", "microphone"):
                self.menu_command(*command)
            else:
                self.log(f"ignored stale menu request from before the companion started: {command[0]}")
        self.started = True

    def menu_command(self, verb, arg):
        self.log(f"menu: {verb} {arg}".rstrip())
        self.menu_loop_until = time.monotonic()+MENU_IDLE_SECONDS
        if verb == "start":
            self.live_consent = False          # every new start needs a fresh Enable live
        if self.in_match():
            return
        if verb in ("personality", "camera", "microphone"):
            if self.select(verb, arg) and verb != "personality" and self.capture == "test":
                self.start_capture("test", self.settings["personality"])
        elif verb == "test":
            self.start_capture("test", self.settings["personality"])
            self.test_until = time.monotonic()+TEST_SECONDS
        elif verb in ("stop", "start", "leave"):
            self.stop_capture()
            if verb == "start":
                self.menu_loop_until = 0.0
        elif verb == "hello":
            pass

    def boot_menu_loop(self):
        exe = self.content.parent/"left4dead2.exe"
        self.log("starting the menu status loop in the running game")
        if self.hijack and exe.exists():
            subprocess.Popen([str(exe), "-hijack", "+exec", "empathy_menu_boot"],
                             creationflags=0x08000000 if os.name == "nt" else 0)

    def menu_state(self):
        return {"online": True, "capture": self.capture, "cam": self.status[0], "mic": self.status[1],
                "level": self.status[2], "personality": self.settings["personality"],
                "camera": self.settings["camera"], "microphone": self.settings["microphone"],
                "n_cameras": len(self.devices["cameras"]), "n_microphones": len(self.devices["microphones"])}

    def write_menu(self, loop):
        text = menu_cfg(self.menu_state(), loop)
        if text != self.last_cfg:
            write_atomic(self.cfg/"empathy_live.cfg", text)
            self.last_cfg = text

    def write_offline(self):
        write_offline(self.cfg)

    # -- match side
    def in_match(self):
        return time.monotonic()-self.request_seen < 6

    def handle_request(self, now):
        request = read_request(self.request_path)
        if request is None:
            # The game rewrites the file in place, so a read can catch it empty. That is not the
            # end of the match: keep the capture running and answer on the next good read.
            return self.in_match()
        if request != self.request_prev:
            self.request_prev = request
            if request:
                if not self.in_match():
                    self.log(f"mutation heartbeat: {request[2]} {request[3]}")
                self.request_seen = now
        if not self.in_match() or not request:
            return False
        token, _, mode, personality = request
        if mode == "off":
            self.crashes, self.retry_at = [], 0.0
            if self.live_consent:
                self.log("live Director stopped by the host")
            self.live_consent = False
            if self.capture != "off":
                self.stop_capture()       # releases any preflight test as the match starts
        elif mode == "new":
            pass                          # a chapter just loaded: keep the capture until it answers
        else:
            if mode == "live" and not self.live_consent:
                self.log("live Director enabled by the host")
                self.live_consent = True
            self.start_capture(mode, personality)
        latest = self.drain()
        action = self.action if mode == "live" else "baseline"     # the worker reports once per window
        cam, mic, level = self.status
        resume = int(mode == "new" and self.live_consent)
        self.serial += 1
        reply = (f"{token} {self.serial} {action} {cam} {mic} {-99 if level is None else round(level)} "
                 f"{resume}")
        write_atomic(self.reply_path, reply)
        if mode == "live" and latest:
            self.log_live(personality, latest)
        return True

    def log_live(self, personality, latest):
        if self.session_log is None:
            path = self.root/f"results/director/host-{uuid.uuid4().hex[:12]}.jsonl"
            path.parent.mkdir(parents=True, exist_ok=True)
            self.session_log = path.open("x", encoding="utf-8")
        action, cam, mic, level = latest
        print(json.dumps(dict(t=round(time.time(), 2), personality=personality, action=action, camera=cam,
                              microphone=mic, simulated=self.simulate)), file=self.session_log, flush=True)

    # -- main loop
    def step(self, now, running):
        self.handle_menu_dumps()
        matched = self.handle_request(now)
        if matched:
            self.booted_for = None
            self.write_menu(loop=False)
            return
        loading = self.live_consent and now-self.request_seen < CARRY_SECONDS
        if self.live_consent and not loading:
            self.log("no mutation heartbeat; live Director consent expired")
            self.live_consent = False
        if self.capture == "live" and not loading:
            self.stop_capture()           # match ended or companion lost the heartbeat
        if self.capture == "test" and now >= self.test_until:
            self.stop_capture()
        self.drain()
        # Only the main menu needs the status loop: never start it inside a match. A fresh companion
        # first watches the mutation heartbeat long enough to know there is no match running.
        if running and not loading and self.booted_for is None and now-self.request_seen > 15 and now-self.born > 7:
            self.booted_for = now
            self.menu_loop_until = now+MENU_IDLE_SECONDS
            self.write_menu(loop=True)
            self.boot_menu_loop()
        self.write_menu(loop=running and now < self.menu_loop_until)

    def run(self, exit_with_game=True):
        self.log(f"EMPATHY companion ready for {self.content}. Devices stay off until you select Test or "
                 "Enable live Director.")
        last_check, running = 0.0, False
        try:
            while True:
                now = time.monotonic()
                if now-last_check > 2:
                    last_check, running = now, game_running()
                    if running:
                        self.game_seen, self.game_gone_since = True, None
                    else:
                        self.booted_for = None
                        self.live_consent = False
                        self.game_gone_since = self.game_gone_since or now
                        if exit_with_game and self.game_seen and now-self.game_gone_since > 20:
                            self.log("game closed; companion exiting")
                            return
                self.step(now, running)
                time.sleep(.1)
        finally:
            self.stop_capture()
            self.write_offline()
            if self.session_log:
                self.session_log.close()


def serve(content, simulate, scores, hijack, exit_with_game, logfile, preview=True):
    stream = open(logfile, "a", encoding="utf-8", buffering=1) if logfile else None

    if stream:                      # pythonw has no console: everything goes to the log file
        sys.stdout = sys.stderr = stream

    def log(msg):
        print(time.strftime("%H:%M:%S ")+msg, flush=True)
    Companion(content, simulate=simulate, scores=scores, hijack=hijack, log=log,
              preview=preview).run(exit_with_game)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("content", nargs="?", help="left4dead2 folder; found through Steam when omitted")
    parser.add_argument("--simulate", choices=SCENARIOS, help="fake devices; never opens a camera or microphone")
    parser.add_argument("--scores", choices=SCORES, default="lowthennone", help="simulated live model scores")
    parser.add_argument("--no-hijack", action="store_true", help="do not start the menu loop in the running game")
    parser.add_argument("--stay", action="store_true", help="keep running after the game closes")
    parser.add_argument("--no-preview", action="store_true", help="no camera preview window during a test")
    parser.add_argument("--list-devices", action="store_true", help="print device names without opening them")
    args = parser.parse_args(argv)
    if args.list_devices:
        print(json.dumps(enumerate_devices(), indent=2))
        return
    content = find_game(args.content)
    lock = socket.socket()
    try:
        lock.bind(("127.0.0.1", LOCK_PORT))
    except OSError:
        print("The EMPATHY companion is already running.")
        return
    logfile = ROOT/"results/director/companion.log" if sys.executable.lower().endswith("pythonw.exe") else None
    if logfile:
        logfile.parent.mkdir(parents=True, exist_ok=True)
    # A guardian process marks the menu offline even if the companion itself crashes.
    child = mp.Process(target=serve, args=(content, args.simulate, args.scores, not args.no_hijack,
                                           not args.stay, logfile, not args.no_preview))
    child.start()
    try:
        child.join()
    except KeyboardInterrupt:
        child.terminate()
        child.join()
    finally:
        write_offline(content/"cfg")


if __name__ == "__main__":
    main()
