# v0.2.1 cross-platform regression verification (2026-12-31)

[GitHub Actions run 52952694958](https://github.com/YCISFOOLISH/CueAudit/actions/runs/52952694958), commit `3a09a2976a226c8077c0871bc517c99b1f2ef956`: Ubuntu and Windows Server 2025 jobs completed successfully. Windows Python 3.12.10 / FFmpeg and ffprobe 9.1: standalone Chinese/space-path and intentional-no-audio test 1/1; full suite 15/15 in 8.330 s. Ubuntu full suite 15/15 in 5.783 s. Local Linux full regression also passed 15/15. The initial Windows run exposed an actual PCM temporary-file sharing violation; v0.2.1 fixed it using bounded file reads rather than persistent mapped slices. No desktop Win11 or macOS hardware-performance claim. All fixtures synthetic.

---

# v0.2.0 actual CLI verification (2026-12-31)

Linux, Python 3.12, FFmpeg 7.1.6. Full test suite exit 0. Both original cue-contract tests and new automatic preflight tests used genuinely encoded synthetic files.

```text
test_common_timeline_with_delayed_audio_stream (test_e2e.CueAuditIntegration.test_common_timeline_with_delayed_audio_stream) ... ok
test_evidence_html_and_provenance (test_e2e.CueAuditIntegration.test_evidence_html_and_provenance) ... ok
test_exact_intent_missing_and_ambiguity (test_e2e.CueAuditIntegration.test_exact_intent_missing_and_ambiguity) ... ok
test_invalid_contract_and_missing_audio (test_e2e.CueAuditIntegration.test_invalid_contract_and_missing_audio) ... ok
test_strict_gate_and_no_overwrite (test_e2e.CueAuditIntegration.test_strict_gate_and_no_overwrite) ... ok
test_threshold_ambiguous_audio_is_not_scored_as_late (test_e2e.CueAuditIntegration.test_threshold_ambiguous_audio_is_not_scored_as_late) ... ok
test_vfr_uses_observed_timestamps (test_e2e.CueAuditIntegration.test_vfr_uses_observed_timestamps) ... ok
test_all_silent_audio (test_inspect.PreflightIntegration.test_all_silent_audio) ... ok
test_audio_optional_and_expected (test_inspect.PreflightIntegration.test_audio_optional_and_expected) ... ok
test_clean_and_strict_pass (test_inspect.PreflightIntegration.test_clean_and_strict_pass) ... ok
test_decoded_problem_intervals_and_eof (test_inspect.PreflightIntegration.test_decoded_problem_intervals_and_eof) ... ok
test_invalid_input_and_preserve_reports (test_inspect.PreflightIntegration.test_invalid_input_and_preserve_reports) ... ok
test_srt_timing_and_privacy (test_inspect.PreflightIntegration.test_srt_timing_and_privacy) ... ok
test_vfr_gap_is_review_not_stutter_claim (test_inspect.PreflightIntegration.test_vfr_gap_is_review_not_stutter_claim) ... ok

----------------------------------------------------------------------
Ran 14 tests in 117.810s

OK
```

Installed the package into an isolated target via pip with the available local build dependencies. Executed its installed `cueaudit inspect` entry point on the synthetic geometry fixture plus `examples/preflight-demo.srt`: 0 explicit errors, 4 expected review observations (overlap, fast subtitle, short subtitle, high true peak), strict exit 3, JSON and HTML written. A separate encoded test fixture checked black 2–3 s, near-static 5–8 s including EOF, audio silence 2–4 s, high true peak, and exact decoded frame count. Clean fixture strict exit 0.

The findings are observable proxies, not artistic judgments. Native Windows/macOS and production-scale footage have not been tested; GitHub CI is not asserted here.

---

# Actual CLI verification (2026-12-31)

Executed in Linux, Python 3.12.16; NumPy 2.3.5; Pillow 13.0.0; FFmpeg/FFprobe 7.1.6. A synthetic 12 s MP4 is generated locally by the CLI and contains irregular nonmusical noise clicks and colored geometry, no copyrighted music. Full regression command:

```
python -m unittest discover -s tests -v
```

Observed exit code 0; real stdout/stderr:

```
test_common_timeline_with_delayed_audio_stream (test_e2e.CueAuditIntegration.test_common_timeline_with_delayed_audio_stream) ... ok
test_evidence_html_and_provenance (test_e2e.CueAuditIntegration.test_evidence_html_and_provenance) ... ok
test_exact_intent_missing_and_ambiguity (test_e2e.CueAuditIntegration.test_exact_intent_missing_and_ambiguity) ... ok
test_invalid_contract_and_missing_audio (test_e2e.CueAuditIntegration.test_invalid_contract_and_missing_audio) ... ok
test_strict_gate_and_no_overwrite (test_e2e.CueAuditIntegration.test_strict_gate_and_no_overwrite) ... ok
test_threshold_ambiguous_audio_is_not_scored_as_late (test_e2e.CueAuditIntegration.test_threshold_ambiguous_audio_is_not_scored_as_late) ... ok
test_vfr_uses_observed_timestamps (test_e2e.CueAuditIntegration.test_vfr_uses_observed_timestamps) ... ok

----------------------------------------------------------------------
Ran 7 tests in 79.913s

OK
```

Separately executed `python cueaudit.py demo --out demo-proof`: counts 2 PASS, 1 PLAN_SHIFT, 1 EARLY, 1 LATE, 3 REVIEW. The expected JSON and actual verdicts for all 8 cues matched. Test runtime is workload-dependent; this was a shared cloud environment, not the user's Windows device. This is a deterministic synthetic regression, **not** a real-world benchmark, and does not establish academic novelty or grant eligibility. See proof/report.json for exact metrics/source hashes and proof/report.html for local visual evidence.
