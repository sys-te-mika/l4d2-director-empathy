# Temper: a frustration-aware Director for Left 4 Dead 2

**Temper** reads your temper and tempers the game. It is part of the **EMPATHY** project, which tests whether a game can detect player frustration from a webcam and microphone, and adjust difficulty in response.

It has two parts:

1. **A detection pipeline.** It turns annotated gameplay recordings into 3-second windows, extracts face and voice features, and trains classifiers to predict "frustrated" vs. "not frustrated".
2. **Temper, an adaptive Director for Left 4 Dead 2 (L4D2).** It reads the model's scores and adjusts the game's pressure (how many common infected spawn), using rules that prevent it from reacting too often.

---

## Contents

1. [What we built](#1-what-we-built)
2. [What we reused](#2-what-we-reused)
3. [Data and privacy](#3-data-and-privacy)
4. [Quick look (no data needed)](#4-quick-look-no-data-needed)
5. [Reproducing the reported results](#5-reproducing-the-reported-results)
6. [Running Temper in L4D2](#6-running-temper-in-l4d2)
7. [Technical details](#7-technical-details)

---

## 1. What we built

Everything in this repository was written by the team, except the packages and assets listed in [section 2](#2-what-we-reused).

| Folder / file | What it does |
| --- | --- |
| `scripts/inspect_sources.py` | Lists the recordings and annotation files and checks their timing. |
| `scripts/compare_windows.py` | Compares window sizes (3, 5 and 10 s) to see how many labelled windows each one keeps. |
| `scripts/prepare_training.py` | Reads the BORIS annotations and builds the window list (the "manifest"). |
| `scripts/extract_features.py` | Extracts face features (MediaPipe) and voice features (openSMILE) for each window. |
| `scripts/train.py` | Trains and evaluates the models, holding out one participant at a time. |
| `scripts/director.py` | The Director's decision rules (persistence, cooldown, personalities). Runs as a demo, a replay or live. |
| `scripts/director_blocked.py` | Replays the held-out predictions through the Director to count how many windows the safety rules block. |
| `scripts/director_live.py` | Reads the webcam and microphone live and scores each window. |
| `scripts/director_host.py` | Background companion that connects the game menu to the Director. |
| `Start Temper Host.cmd` | Double-click launcher for the companion. |
| `integrations/l4d2/` | Game-side scripts, configs, the custom game mode and the add-on builder and installer. |
| `tests/` | Unit tests for the windowing, training and Director logic. |

---

## 2. What we reused

We did not write or modify these. Each one keeps its own licence. Check the upstream project before you redistribute anything.

| Item | Used for | Licence |
| --- | --- | --- |
| [MediaPipe](https://github.com/google-ai-edge/mediapipe) and its Face Landmarker model | Face blendshape features | Apache 2.0 |
| [openSMILE](https://github.com/audeering/opensmile) (eGeMAPSv02 feature set) | Voice features | audEERING research licence (**non-commercial use only**) |
| [scikit-learn](https://scikit-learn.org), pandas, NumPy, SciPy | Models and data handling | BSD-3-Clause |
| [FFmpeg / FFprobe](https://ffmpeg.org) | Reading and converting media | LGPL / GPL (depends on build) |
| [BORIS](https://www.boris.unito.it) | Annotating frustration episodes (the tool itself is not included) | GPL-3.0 |
| Left 4 Dead 2 (Valve) | The game. We follow the patterns of Valve's mutation scripts. The main menu is built from **your own installed copy** at install time. No Valve files are included here. | Valve / Steam terms |
| [L4D2 Community Update `scriptedmode.nut`](https://github.com/Tsuey/L4D2-Community-Update/blob/master/root/scripts/vscripts/scriptedmode.nut) | Reference for how scripted game modes work (not copied) | See upstream |

The full list of pinned Python packages is in [`requirements-training.txt`](requirements-training.txt).

**Project licence:** The code is released under the [MIT License](LICENSE). Participant recordings, annotations and survey data are not included and are not covered by this licence. Note that openSMILE's licence restricts commercial use.

---

## 3. Data and privacy

**The participant data is not in this repository and is not public.**

| Kept private (git-ignored) | Why |
| --- | --- |
| `participants/`: gameplay videos with webcam and microphone, plus BORIS annotations (~14 GB, 5 participants) | Contains faces and voices of identifiable people. |
| `results/`: manifests, features, predictions, metrics, Director logs | Derived from participant data. File names and IDs can identify sessions. |
| `models/`: the Face Landmarker file and trained models | The trained models were fitted to participant data. |

- **Consent and ethics:** As part of our data gathering consent form, we will not be publicly releasing the data of partcipants.
- **Requesting access:** The dataset will not be shared as part of the agreed terms in the consent form.
- **Survey (N = 28):** Gathered from an anonymized Google Forms survey regarding players' frustration and gameplay habits.

**When Temper runs live:**

- The webcam and microphone turn on **only** after you choose a test or enable live mode in the game. Demo and replay never open them.
- Video and audio stay in memory and are **never saved**.
- Logs in `results/director/` **are** saved. They contain model scores, the actions requested and the game's replies, but no video or audio.

---

## 4. Quick look (no data needed)

This works for anyone who clones the repository. It needs Windows, Python 3.12 and about 5 minutes.

```powershell
py -3.12 -m venv .venv
.venv/Scripts/python.exe -m pip install -r requirements-training.txt

# 1. Run the unit tests (14 tests)
.venv/Scripts/python.exe -m unittest discover -s tests -v

# 2. Watch the Director react to a scripted 20-second frustration spike
.venv/Scripts/python.exe scripts/director.py demo
```

The demo prints when the Director starts and stops helping. Example:

```
    0.0s  baseline
    5.0s  relief      <- frustration lasted 3 windows, so the Director acts
   12.0s  baseline    <- intervention ends; cooldown starts
```

To test the game companion without a camera, microphone or the game, use `.venv/Scripts/python.exe scripts/director_host.py --simulate ok --no-hijack`.

**Can't run without the private data:** `replay` mode, feature extraction, training, and the live Director (which needs a trained `models.joblib`).

---

## 5. Reproducing the reported results

These steps need the private `participants/` folder. They also need FFmpeg/FFprobe on PATH.

**Step 1: download the face model.**

```powershell
New-Item -ItemType Directory -Force models | Out-Null
Invoke-WebRequest 'https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/1/face_landmarker.task' -OutFile models/face_landmarker.task
```

Expected SHA-256: `64184e229b263107bc2b804c6625db1341ff2bb731874b0bcc2fe6544e0bc9ff`

**Step 2: build windows, extract features and train.** Use new, empty output folders each time.

```powershell
.venv/Scripts/python.exe scripts/prepare_training.py --root participants --out results/repeat-manifests --skip-project p02/PARTICIPANT02-M01.boris
.venv/Scripts/python.exe scripts/extract_features.py audio  --manifest results/repeat-manifests/w3_s1.csv --out results/repeat-features --workers 2
.venv/Scripts/python.exe scripts/extract_features.py visual --manifest results/repeat-manifests/w3_s1.csv --out results/repeat-features --workers 3
.venv/Scripts/python.exe scripts/train.py --manifest results/repeat-manifests/w3_s1.csv --features results/repeat-features --out results/repeat-training --stride 1
```

All processing stays on your machine. The original run used FFmpeg 8.1.1.

**Step 3: find each reported number.**

| Reported result | Where it comes from |
| --- | --- |
| 9,509 windows, 2,614 frustrated, 115 events | `w3_s1.csv` manifest and `metrics.csv` (rows `routed`, `pooled`) |
| Visual Random Forest **62.3%** balanced accuracy | `metrics.csv`: `visual, random_forest, matched, pooled`. Uses the **6,473 windows that have both audio and video**. On all 9,489 visual windows (`scope=available`) it is **60.1%**. |
| Audio-only 48.8–51.2% | `metrics.csv`: `modality=audio`, `participant=pooled` |
| Per-participant 49.0–54.2%, AUC 0.47–0.57 | `metrics.csv` rows for individual participants |
| ~96% of windows blocked by persistence and cooldown; triggered precision | `scripts/director_blocked.py` (see below): routed logistic profile, Merciful personality. Of **3,735** windows scoring ≥ 0.65, **157** started an intervention and **3,578 (95.8%)** were blocked (3,249 by cooldown, 329 by persistence). Triggered precision is **30.6%** (48 of 157 were labelled frustrated). |

The blocked share counts only windows that would start an intervention. Windows that keep an intervention running that has already started (659 here) are left out; counting them gives 81.4%. To recompute, run this after step 2:

```powershell
.venv/Scripts/python.exe scripts/director_blocked.py --run results/repeat-training --manifest results/repeat-manifests/w3_s1.csv
```

---

## 6. Running Temper in L4D2

You need L4D2 on Windows, the `.venv` set up as above, and the trained `results/loso-training/models.joblib` from section 5.

### Install the game files (once, with the game closed)

Set `$game` to your `left4dead2` folder (the one containing `gameinfo.txt`):

```powershell
$game = 'C:/Program Files (x86)/Steam/steamapps/common/Left 4 Dead 2/left4dead2'
.venv/Scripts/python.exe integrations/l4d2/build_addon.py
& ./integrations/l4d2/install.ps1 -GameDir $game
```

### Play

1. Double-click **Start Temper Host.cmd** and leave it running. If your game is in a different Steam library, drag the `left4dead2` folder onto it.
2. In L4D2's main menu, click **Temper Director**. A panel opens.
3. Pick a **camera**, a **microphone** and a **personality** (Neutral, Merciful, Sadistic or Extreme).
4. Click **Test camera and microphone**. The face and microphone lights show whether they work. **Stop test** turns them off.
5. Click **Start Temper Mutation**. Dead Center loads.
6. In the match, press **Crouch + Reload** to open the host panel, then choose **Enable live Director**. The camera and microphone stay off until you do this.

If the main-menu button doesn't appear (another add-on can replace the menu), use **In-game setup room (fallback)**. In that room, **Reload** moves to the next row and **Use** selects it.

For 4-player co-op, friends join the host's LAN game after the map starts. Only the host needs the camera, the companion and the model. Online matchmaking and dedicated servers are not supported.

### What each personality does

| Personality | Behaviour |
| --- | --- |
| Neutral | Never changes anything (baseline). |
| Merciful | Lowers the common-infected cap when frustration stays high. |
| Sadistic | Raises the cap by up to 6 when frustration stays low. Fewer supplies, faster hordes. Optional taunts. |
| Extreme | Like Sadistic, but raises the cap by half the baseline (max +15). |

### Safety rules

- The Director acts only after **3 frustrated windows in a row** (persistence).
- An intervention lasts up to **10 seconds**, followed by a **40-second cooldown**.
- If the game gets no update for **4 seconds**, it returns to baseline on its own.
- If the face or voice signal is lost, it returns to baseline.

### Command-line alternatives

```powershell
# In the game console: exec empathy_director_local

# Replay a held-out participant's scores into the running game (needs private results)
.venv/Scripts/python.exe scripts/director.py replay --participant p03 --seconds 20 --personality merciful --game-dir $game

# Live webcam (default) or webcam + mic
.venv/Scripts/python.exe scripts/director.py live --game-dir $game
.venv/Scripts/python.exe scripts/director.py live --profile routed-logistic --game-dir $game
```

Leave out `--game-dir` to simulate without the game. Stop with Ctrl+C.

---

## 7. Technical details

<details>
<summary><b>Annotation and windowing</b></summary>

- Annotations come from BORIS state events (single media file, zero offset, in seconds). Each media reference is matched by file name, allowing a 3-digit copy suffix and up to 50 ms duration difference.
- Labels are `frustrated`, `non_frustrated` or `uncertain`. Uncertain time and unannotated gaps don't count toward either class.
- Windows that touch contradictory annotations are excluded and logged separately.
- **Main grid:** 3-second windows, 1-second stride, at least 80% class coverage. Windows start at time zero and only full windows are used. Intervals include their start and exclude their end.
- `compare_windows.py` also compares 5/2, 10/5 and 10/10 grids (`--threshold` changes the 80% coverage). It reads two normalised CSVs:

| File | Columns |
| --- | --- |
| `data/recordings.csv` | `source_recording, participant_id, duration_sec` |
| `data/intervals.csv` | `source_recording, start_sec, end_sec, state, episode_id` |

</details>

<details>
<summary><b>Features</b></summary>

- **Visual:** frames sampled at 5 fps into a 640 × 360 canvas. MediaPipe blendshapes are summarised with 4 statistics, giving 208 features. A window needs a detected face in at least half its frames.
- **Audio:** 16 kHz mono, 88 eGeMAPSv02 functionals. A window qualifies if its loudness is at least −60 dBFS. This only rules out near-silence; it doesn't confirm that the player was speaking.
- Face coverage, loudness and clipping are saved in `quality.csv`.

</details>

<details>
<summary><b>Training and evaluation</b></summary>

- Models: class-balanced logistic regression, linear SVM and random forest, with fixed settings.
- Evaluation is leave-one-participant-out. Imputation, scaling and class weights are fitted inside each training fold only.
- `metrics.csv` reports each participant plus pooled results:
  - `scope=matched`: all modalities compared on the same windows (both audio and video available).
  - `scope=available`: each modality evaluated on every window where it is available.
  - `modality=routed`: logistic regression that uses audiovisual, visual-only or audio-only input depending on what's available. Windows with neither abstain.
- Episode recall counts an episode as detected if any of its windows is predicted frustrated.
- `models.joblib` holds the final models refitted on all participants. The held-out predictions in `out_of_fold.parquet` come from separate fits.
- **Caution:** with 5 participants and overlapping windows, pooled scores can be inflated by differences between players. Always read the per-participant results too.

</details>
