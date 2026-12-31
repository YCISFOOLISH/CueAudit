# Contributing to CueAudit

CueAudit turns observable media features into a review queue. We welcome reports of false positives, missed observations, interoperability problems, and ideas from real delivery workflows.

## Report a problem

Include the CueAudit version, OS, Python and FFmpeg versions, command/options (remove private file names), expected behavior, and observed behavior. If possible, create a small **synthetic or explicitly shareable** reproducer. Do not upload unpublished client footage, personal information, credentials, or confidential subtitle text.

If a shot is deliberately static, black, silent or variable frame rate, a review observation is not automatically a bug. Describe why the configured threshold is unsuitable.

## Develop and verify

```sh
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v
python cueaudit.py demo --out demo_run
python cueaudit.py inspect --media demo_run/fixture/synthetic_fixture.mp4 --out preflight_demo
```

Preserve read-only input behavior, deterministic measurements, bounded resource use and offline HTML/JSON evidence. Add a reproducible regression test for new checks or fixes. Use original synthetic non-musical fixtures; no protected or private media in the repository. State the actual environments tested and limits of evidence.

Versioned JSON formats should remain compatible or be explicitly documented. A missing signal should not be turned into a confident creative or synchronization verdict.
