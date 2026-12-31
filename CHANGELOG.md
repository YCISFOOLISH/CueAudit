# Changelog

## 0.2.0

- New cue-free `inspect` command for local video preflight with black/near-static picture intervals, actual PTS gaps, silence, whole-track integrated loudness and true peak, optional SRT timing/readability, and optional required audio.
- Offline HTML and JSON review queues with source hashes, thresholds and localized intervals; no media or subtitle text exported by preflight.
- Explicit distinction between observed patterns and confirmed rule errors. Static shots, fades, intentional silence and VFR are not treated as creative faults.
- Installable console command and English/Chinese quick-start documentation.
- Encoded preflight regression tests; existing cue-contract behavior remains available.
- Contribution and issue-report guidance with privacy-conscious reproduction instructions.

## 0.1.0

- Original local cue-contract verification: intentional A/V offsets, ROI-scoped actual frame evidence, audio energy features, VFR timestamps, explicit review/abstention, reproducible synthetic suite.
