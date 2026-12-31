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
