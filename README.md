# EMPATHY dataset preparation

## Try the local L4D2 Director

### In-game setup on Windows

1. On the host PC, double-click **Start EMPATHY Host.cmd** in the repository. Leave the window open while playing. It starts idle. For a different Steam library, drag the `left4dead2` content folder onto the launcher.
2. Select **EMPATHY Setup** in L4D2's main menu. The setup room uses Dead Center and suppresses ordinary common and special spawns. **Reload** moves to the next row and **Use** selects it. Hold each key briefly for the polling interval. **Crouch + Reload** opens or closes the panel during play.
3. On the **Personality** row press Use to cycle through Neutral, Merciful, Sadistic and Extreme. On **Camera** select index 0–3. Audio uses the host's Windows default input device.
4. Choose **Test camera + mic** and speak while facing the camera. The host sees separate face and microphone indicators for up to 20 seconds. A microphone signal means audible input. It can include background noise. **Stop devices** ends capture. Closing the panel also ends a test.
5. Select **Start Dead Center mutation**. Once loaded, open the host panel and select **Enable live Director** to start fresh capture. For four-player LAN co-op, have guests join the host's listen server after the map starts. Only the host needs the model and capture companion. The server applies pressure changes to the whole team. The setup launcher uses LAN mode; internet matchmaking and dedicated-server capture are outside this workflow.

Extreme Sadistic raises the common cap by half the baseline, capped at 15 extra commons. For example, a baseline of 30 becomes 45. Ordinary Sadistic adds six in the same situation. Both use bounded pulses and return to baseline when evidence is lost. High frustration can trigger a game-related taunt. The setup room applies no capture-driven pressure.

The main-menu resource is built from the host's installed Valve resource with one new entry. Another add-on that replaces the main menu can take precedence. The setup mutation also has a native mutation-list entry. The host can close the companion window to end capture. Physical-device access begins only after an in-game test or live request while the companion is running.

From the repository root, build the mutation add-on, then copy it and install the loose scripts and console config with the game closed. Set `$game` to the content folder containing `gameinfo.txt`. The current machine already has the integration installed.

```powershell
$game = 'D:/SteamLibrary/steamapps/common/Left 4 Dead 2/left4dead2'
.venv/Scripts/python.exe integrations/l4d2/build_addon.py
& ./integrations/l4d2/install.ps1 -GameDir $game
```

Launch L4D2 and enter `exec empathy_director_local` in the developer console. It starts Dead Center in the local EMPATHY co-op mutation. Then run a replay from PowerShell. Omitting `--game-dir` runs an accelerated simulation.

```powershell
.venv/Scripts/python.exe scripts/director.py replay --participant p03 --seconds 20 --personality merciful --game-dir $game
```

Replay uses held-out model scores. Missing predictions abstain. Merciful reduces the common-infected cap during sustained high scores. Sadistic raises it during sustained low scores and supports an optional game-related taunt with `--taunts`. Neutral maintains baseline. Default interventions require three qualifying windows and last up to ten seconds, with a forty-second cooldown. A game-side watchdog restores baseline after four seconds of game time without a fresh heartbeat. Cap changes are relative to the pre-intervention cap and limited to six common infected. Actual spawning also depends on the map and Director state.

For an opt-in webcam and microphone session, use `live --profile routed-logistic` in place of `replay --participant p03`. The default live profile, `visual-forest`, uses only the webcam. Sensor samples stay in memory. JSONL logs under `results/director/` contain model scores, selected inputs, requested actions and game acknowledgements. Stop with Ctrl+C. A replay or scripted demo does not open either device. The game integration uses the mutation's session options. [L4D2 scripted mode implementation](https://github.com/Tsuey/L4D2-Community-Update/blob/master/root/scripts/vscripts/scriptedmode.nut)

These local tools inspect source files and compare segmentation grids. They use the Python standard library. Media inspection also requires `ffprobe` on PATH. Keep recordings, annotations and participant-level outputs under the ignored `data/` or `results/` directory, or outside the repository.

## Inspect the sources

```powershell
python scripts/inspect_sources.py "D:/path/to/dataset" --output results/inventory.json
```

The inventory records relative filenames, container and stream timing, dimensions, frame rates, audio properties and available rotation metadata. It lists BORIS project files and previews the first five rows of delimited text exports. The output can contain identifiers. Additional media extensions can be supplied with `--media-extension`. Compare the two reported frame-rate fields as a first check. Establishing variable frame rate requires examining frame timestamps. Stream metadata alone cannot establish microphone quality or speech activity.

## Prepare the two input tables

Inspect the BORIS projects, exports and verification records before mapping their fields. Match each observation to a recording and participant, check the time origin and units against that recording, and resolve any conflicting labels. Keep the observer and participant-confirmed source records. Use the participant-confirmed state where available and establish which remaining annotations qualify as verified. A missing verification field warrants checking the review protocol.

The comparison tool takes UTF-8 CSVs with these **normalized** fields. This interface makes no assumptions about the original BORIS headers.

| File | Required columns | Meaning |
| --- | --- | --- |
| `data/recordings.csv` | `source_recording,participant_id,duration_sec` | One row per recording, including recordings with no verified intervals. Use a unique relative source path and a common media time origin. |
| `data/intervals.csv` | `source_recording,start_sec,end_sec,state,episode_id` | One row per resolved interval. Times are decimal seconds from recording start. Use `frustrated`, `non_frustrated` or `uncertain`. Each interval needs a stable identifier unique within its recording. |

Include only explicitly verified class intervals in the two supervised states. Preserve explicit uncertainty. Gaps remain unannotated. Complementary negatives require a documented protocol establishing the negative state over the specific reviewed time span. Overlapping intervals, invalid times, repeated identifiers and unknown classes need resolution before comparison.

## Pilot and compare

```powershell
python scripts/compare_windows.py --recordings data/recordings.csv --intervals data/intervals.csv --participant "actual-participant-id" --output results/pilot
python scripts/compare_windows.py --recordings data/recordings.csv --intervals data/intervals.csv --output results/all
python -m unittest discover -s tests -v
```

Use a fresh output directory for each run. Before the second command, inspect pilot windows against source timestamps, including class transitions, short episodes and gaps. The tool compares window/stride pairs of 3/1, 5/2, 10/5 and 10/10 seconds. Each grid starts at recording time zero and includes only full windows. Intervals use a start-inclusive, end-exclusive convention. Set `--threshold` to vary the required class coverage (default 0.8).

Each manifest includes all full windows with per-state seconds and fractions, the clip and source identifiers, intersecting frustration episode IDs as a JSON list, and the inclusion or exclusion reason. An empty label means excluded. `comparison.json` summarizes annotated and unannotated time, class counts, frustration episode duration percentiles, and class counts after windowing by participant and overall. A retained episode intersects at least one positive window. A window spanning two episodes can credit both. Use the per-episode counts to inspect whether long episodes dominate.

## Train from the participant folders

The training scripts use Python 3.12 x64, FFmpeg/FFprobe, MediaPipe Face Landmarker and openSMILE. The run used FFmpeg 8.1.1. Create a local virtual environment and install the pinned dependencies from the repository root.

```powershell
py -3.12 -m venv .venv
.venv/Scripts/python.exe -m pip install -r requirements-training.txt
New-Item -ItemType Directory -Force models | Out-Null
Invoke-WebRequest 'https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/1/face_landmarker.task' -OutFile models/face_landmarker.task
```

The Face Landmarker asset used in this run has SHA-256 `64184e229b263107bc2b804c6625db1341ff2bb731874b0bcc2fe6544e0bc9ff`. The following commands use fresh run directories. Processing stays on the local machine.

```powershell
.venv/Scripts/python.exe scripts/prepare_training.py --root participants --out results/repeat-manifests --skip-project p02/PARTICIPANT02-M01.boris
.venv/Scripts/python.exe scripts/extract_features.py audio --manifest results/repeat-manifests/w3_s1.csv --out results/repeat-features --workers 2
.venv/Scripts/python.exe scripts/extract_features.py visual --manifest results/repeat-manifests/w3_s1.csv --out results/repeat-features --workers 3
.venv/Scripts/python.exe scripts/train.py --manifest results/repeat-manifests/w3_s1.csv --features results/repeat-features --out results/repeat-training --stride 1
.venv/Scripts/python.exe -m unittest discover -s tests -v
```

The preparation step uses participant folder names for grouping and checks each BORIS media reference against the local basename and duration. It permits a three-digit copy suffix and at most 50 ms duration difference. It supports the observed single-media, zero-offset BORIS state events in seconds. The original state intervals are exported with project, observation and event-row provenance in their episode identifiers. The supplied review applies at the project level. The files have no separate participant-confirmation field. Each grid omits uncertain and gap time from binary class coverage and excludes any window touching contradictory annotations. The audit records conflicts separately. Its summaries describe the resolved interval fragments.

The primary grid uses three-second windows, one-second stride and 80% class coverage. The visual extractor samples at 5 fps on the media timeline, preserves aspect ratio in a 640 × 360 canvas and caches frame-level blendshapes. A window requires detections on at least half its expected frames. Four statistics over detected frames produce 208 features. Audio uses 16 kHz mono PCM with 88 eGeMAPSv02 functionals per window. A complete audio window with RMS of at least −60 dBFS qualifies for acoustic extraction. This gate detects near-silence and does not establish that the participant spoke. Face coverage, RMS and clipping are retained for quality reporting.

Training evaluates class-balanced logistic regression, a linear SVM and a random forest with fixed settings. Each modality trains on its eligible windows. Imputation, scaling, class weights and the majority-class baseline are fitted within each training fold. `metrics.csv` reports each participant and pooled out-of-fold performance. Use `scope=matched` to compare modalities on the same test windows. `scope=available` evaluates each modality at its own coverage. `modality=routed` uses the predefined logistic model, routing to audiovisual, visual-only or audio-only according to availability. Windows missing both modalities abstain. Undefined metrics are blank. Episode recall counts an eligible episode as detected if any intersecting positive window receives a positive prediction.

The saved `models.joblib` contains the final estimators refitted on all eligible participants, their ordered feature names and the extraction settings needed to interpret the inputs. The out-of-fold predictions in the same directory come from separate held-out fits. The manifest defines overlapping windows from a small participant cohort in a shared gameplay context. Use the participant results alongside pooled window metrics.
