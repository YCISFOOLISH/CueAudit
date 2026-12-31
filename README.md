# CueAudit · 音画契约审计器

[简体中文](README.zh-CN.md)

**Local video quality control, with an optional precise audio/visual cue-contract audit.** Inspect the actual exported file before uploading or delivering it. No API key, GPU, account, model weights, or network upload.

## Quick preflight: no cue contract needed

```shell
python -m pip install .
cueaudit inspect --media render.mp4 --out preflight
cueaudit inspect --media render.mp4 --subtitles captions.srt --expect-audio --out delivery-check --strict
```

You can also use `python cueaudit.py inspect` directly after installing `requirements.txt`. FFmpeg and ffprobe must be installed separately (6+ recommended). The output is a standalone HTML review queue and structured JSON with source SHA-256, measurements and exact time ranges. Your media and subtitle text are neither copied into the report nor uploaded.

| Automatic check | What it actually measures |
|---|---|
| Black frames | Near-black picture intervals (default ≥0.5 s) |
| Freeze candidates | Near-static decoded pictures (default ≥2 s) |
| Timing gaps | Inter-frame decoded PTS gaps >3× median interval |
| Silence | All-channel signal below −50 dB for ≥2 s |
| Audio levels | Integrated EBU R128 LUFS and true peak; configurable review ranges |
| External SRT | Overlap, ordering, invalid intervals, overrun, too-short display, visible character rate |
| Missing audio | An explicit error **only** if audio was required |

A black fade, static title, deliberate silence or VFR shot may be correct. These are **review observations, not proof of defects**. Default audio ranges are generic preflight suggestions, not platform delivery certification. A clean report means only that the configured checks found no observations. `--strict` exits 3 if any review observation or explicit rule error exists, after saving the report; use this when your production pipeline expects all findings to be reviewed. Optional parameters include `--black-s`, `--freeze-s`, `--silence-s`, `--silence-db`, `--peak-db`, `--lufs-min`, `--lufs-max`, `--min-sub-s`, `--max-cps`, `--gap-factor`, and absolute stream indices. Run `cueaudit inspect --help` for all options.

For a reproducible example, first run the existing synthetic demo, then scan its rendered file:

```shell
cueaudit demo --out demo_run
cueaudit inspect --media demo_run/fixture/synthetic_fixture.mp4 --subtitles examples/preflight-demo.srt --out preflight_demo
```

The example intentionally contains sparse clicks and static pictures, plus overlapping/fast subtitles, so multiple review observations are expected. The fixture contains no protected music.

## Advanced: verify director-defined A/V cues

A timeline marker can be perfect while the actual encoded animation is late, the wrong object flashes, or a requested anticipation is intentionally early. CueAudit asks three separate questions: **did the declared audio feature occur near the plan; did the declared picture feature occur; and did their relationship match the intentional offset?** It does not claim semantic understanding or global novelty.

| Status | Meaning |
|---|---|
| `PASS` | Both feature peaks unique; relative timing and planned placement within tolerance. |
| `LATE`/`EARLY` | Picture feature measurably late/early relative to observed audio plus the intentional offset. |
| `PLAN_SHIFT` | Pair relationship is aligned but placement differs from the original plan. |
| `REVIEW` | Missing/ambiguous/boundary evidence or tolerance uncertainty; no fabricated synchronization verdict. |

### Advanced audit quick start (Windows / Linux / macOS)

Python 3.10+ and FFmpeg 6+ with `ffmpeg` and `ffprobe` in PATH. Install NumPy and Pillow. No API key, GPU, database, external uploads or model weights. Verified on Linux and hosted Windows Server 2025 (Python 3.12, FFmpeg 9.1 on Windows): [v0.2.1 CI](https://github.com/YCISFOOLISH/CueAudit/actions/runs/52952694958) passed all 15 encoded regression tests on both operating systems, including Chinese filenames and intentionally silent media. Desktop Windows 11 installations, macOS, and production-scale media have not been independently validated. The commands below run in the directory containing `cueaudit.py`:

```shell
python -m pip install -r requirements.txt
python cueaudit.py demo --out demo_run
```

Open `demo_run/report/report.html` in any modern browser without network access; `report.json` is the machine-readable output. The demo creates a 12-second synthetic geometry video with **irregular non-musical noise clicks**. It intentionally includes late, early, missing, ambiguous, intentional lead, and jointly-shifted events. The fixture has known frame positions and the expected verdicts are in `demo_run/fixture/expected.json`. The fixture is synthetic, not a demonstration of music analysis accuracy on real audiovisual art.

Audit a render and your own JSON cue contract:

```shell
python cueaudit.py audit --media render.mp4 --cues cues.json --out my_report
python cueaudit.py audit --media render.mp4 --cues cues.json --out ci_report --strict
```

Return codes: 0 = report written; 2 = invalid input/unsupported timestamps/decode error; 3 = at least one non-PASS cue with `--strict`, report still written. Choose a **new output directory** on each run; the tool never rewrites source files. `--video-stream` and `--audio-stream` are absolute stream indices from ffprobe; otherwise first non-cover-art video and first audio stream are used. Low-resource settings: one decode thread by default, 192-pixel analysis width, `--width 64..320`, `--threads 1..4`, `--tempdir` on a disk with space. A temporary native float PCM file can be large (48 kHz stereo ≈ 23 MB/min); it is cleaned up by normal exit. 2 GB PCM, 90-minute duration and 500,000 known-frame caps. Do not equate this with a benchmark on a particular laptop.

### Cue contract example

```json
{
  "schema_version": 1,
  "cues": [{
    "id": "first-impact",
    "label": "Central red polygon expands just before the click",
    "expected_audio_s": 4.3,
    "intentional_offset_ms": -100,
    "tolerance_ms": 40,
    "plan_tolerance_ms": 40,
    "ambiguity_ratio": 0.85,
    "audio": {"feature":"energy_onset", "window_ms":220, "threshold":0.08, "min_separation_ms":50},
    "visual": {"feature":"luma_rise", "roi":[0.09,0.27,0.36,0.48], "window_ms":220, "threshold":0.12, "min_separation_ms":70}
  }]
}
```

- Time is seconds relative to the **common** container start time (fallback: earliest selected decoded stream timestamp), not separate zeroing of audio and video. Negative intentional offset means picture lead. Windows center on planned event times, not nearest global beat.
- `roi` = normalized `[left, top, width, height]` on the decoded analysis frame, from 0 to 1. It is not an object tracker. Select a region in your intended camera view, not a source layer.
- Audio features: `energy_onset` = positive difference of successive 5 ms RMS bins; `energy_peak` = bin RMS across all channels. Picture features: `luma_rise`, `luma_drop` = signed mean luminance delta (positive/negative); `motion_peak` = mean absolute RGB change; `red_rise` = increased mean red excess. Scores are in normalized signal units (screen/PCM range), **not probability**. Adjust absolute thresholds for your content, not to manufacture PASS.
- A candidate must exceed threshold; neighboring maxima are suppressed by `min_separation_ms`. Two separated comparable peaks (second/first ≥ `ambiguity_ratio`) yield REVIEW. Boundary peaks yield REVIEW. Audio/picture point estimates and local trace are reported; `frame_error` compares actual frame indices using the nearest available **actual** decoded picture timestamp in the window. VFR is not approximated by nominal FPS.
- Report hashes the original render and cue contract, checks for source changes, validates raw decoded frame count versus FFprobe decoded frame timestamp count and checks contiguous native PCM timestamps/sample-count agreement. It also offers actual downscaled current/preceding frame thumbnails with outlined ROI; ambiguous picture candidates can show multiple thumbnail pairs.

## Actual limitations

The cue-contract audit measures **observable proxies only**, not melody, mood, visual meaning, subject occlusion, artistic quality, causal sound-picture relations, or a universal beat grid. Thresholds, time windows and regions are supplied by the director; tuning may be content-specific. Continuous movement, multiple similarly strong peaks, low pixel contrast, edits that move an object outside a fixed ROI, gradual audio attacks, and transient compression can fool detectors. An observed visual frame is not a continuous-time event; one frame interval is the picture resolution, and decoded audio uses 5 ms bin midpoints. Ambiguity is a deterministic heuristic, not calibrated statistical confidence. Audio timestamp discontinuities, missing/non-monotone decoded PTS, sample-count mismatch and rotation metadata are explicitly rejected by the cue-contract audit. Audio streams must be contiguous; rotation-normalized export first. No multi-angle semantic matching, no live playback offset/hardware measurement, and no editor plugin yet. It decodes input twice for timestamp and content evidence, so it is read-only but not real-time. Thumbnails can be absent if the candidate is too weak or the bounded evidence cache discards it. Report JSON may contain visual thumbnails of your own media; share only when appropriate.

## Relationship to existing tools

The adjacent tools are real: [beat-analyser](https://github.com/GeckoKing9/beat-analyser) checks cuts against beats; [Synchformer](https://github.com/v-iashin/Synchformer) estimates relative temporal offset with learned audio-visual features; [av-sync-detector](https://github.com/boraacer/av-sync-detector) fingerprints source/output streams for transport drift; [beat-analyzer](https://github.com/yadhusnair/beat-analyzer) marks and exports audio cut points. Especially close, [SenseNova video skill guide](https://github.com/OpenSenseNova/SenseNova-Skills/blob/main/skills/sn-code-video/references/music-and-beat-sync.md) already discusses comparing a cue with the actual frame's visual peak. Those projects demonstrate prior art, not a claim that no one has implemented this. Our **distinct approach** combines a general preflight review queue with a small, explicit cue-contract verifier with ROI-scoped evidence, intentional pre/post timing, per-cue abstention, independent plan vs A/V residual, VFR-aware decoded timestamps and portable proof reports. A narrow, working tool is more credible than a novelty claim.

Future work: real accepted benchmark clips with explicit permissions; import timeline cue files; threshold robustness under compression, gradual and compound events; object masks and motion-direction detectors; repair suggestions only with evidence. For a new defect or feature request, open an Issue with a minimal synthetic reproduction, tool version, FFmpeg version, expected result and actual result. Do not include private media or credentials.

## Tests

```shell
python -m unittest discover -s tests -v
```

The preflight integration suite exercises actual encoded black intervals, end-of-file freezes, silence, true peak, clean reports, optional/required audio, VFR gaps and external subtitle checks. The original synthetic cue-contract suite covers expected signs and pass/review states, intentional leading motion, ROI distractors, plan displacement, unknown/ambiguous events, VFR (frame count differs without changing the event time), independent common stream origin on delayed audio, a strict CI gate, refusal to overwrite reports, and rejecting unsupported/missing inputs. No protected music is included. FFmpeg evidence source: [ffprobe documentation](https://ffmpeg.org/ffprobe.html), [AVFrame documentation](https://ffmpeg.org/doxygen/trunk/structAVFrame.html).

See `README.zh-CN.md` for Chinese overview. Original code is provided under MIT, third-party tools remain under their own licenses. Do not commit proprietary clips or private reports to a public repo.
