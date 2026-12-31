"""Real-encoded preflight regression tests; all generated signals are non-musical."""
import json, tempfile, unittest, subprocess, sys
from pathlib import Path
from test_e2e import cli, ff, ROOT

class PreflightIntegration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp=tempfile.TemporaryDirectory(prefix="cueaudit-qc-")
        cls.p=Path(cls.tmp.name)
        cls.bad=cls.p/"fixture.mp4"
        # Moving 0–2s, true black 2–3s, moving 3–5s, held red 5–8s.
        # 0–2s tone, 2–4s silence, 4–8s louder non-musical tone.
        ff("-f","lavfi","-i","testsrc2=size=160x96:rate=20:duration=2",
           "-f","lavfi","-i","color=black:size=160x96:rate=20:duration=1",
           "-f","lavfi","-i","testsrc2=size=160x96:rate=20:duration=2",
           "-f","lavfi","-i","color=red:size=160x96:rate=20:duration=3",
           "-f","lavfi","-i","sine=frequency=997:sample_rate=48000:duration=8",
           "-filter_complex","[0:v][1:v][2:v][3:v]concat=n=4:v=1:a=0[v];[4:a]volume='if(between(t,2,4),0,if(lt(t,2),1,7))':eval=frame[a]",
           "-map","[v]","-map","[a]","-c:v","libx264","-threads","1","-pix_fmt","yuv420p","-c:a","aac",cls.bad)
        cls.good=cls.p/"clean.mp4"
        ff("-f","lavfi","-i","testsrc2=size=160x96:rate=20:duration=4",
           "-f","lavfi","-i","sine=frequency=997:sample_rate=48000:duration=4",
           "-c:v","libx264","-threads","1","-pix_fmt","yuv420p","-c:a","aac",cls.good)
    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()
    def read(self,name):
        return json.loads((self.p/name/"report.json").read_text())
    def match(self,report,kind,start,end,tol=.08):
        matches=[f for f in report["findings"] if f["kind"]==kind and f["start_s"] is not None and
                 abs(f["start_s"]-start)<=tol and abs(f["end_s"]-end)<=tol]
        self.assertTrue(matches,(kind,start,end,report["findings"]))
    def test_decoded_problem_intervals_and_eof(self):
        cli("inspect","--media",self.bad,"--out",self.p/"bad","--strict","--freeze-s",1.5,
            "--silence-s",1.5,"--peak-db",-3,code=3)
        r=self.read("bad")
        self.assertEqual(r["video"]["decoded_frame_count"],160)
        self.match(r,"black",2,3)
        self.match(r,"freeze",5,8)
        self.match(r,"silence",2,4,tol=.12)
        self.assertIn("true_peak_high",{f["kind"] for f in r["findings"]})
        self.assertGreater(r["audio"]["true_peak_dbtp"],-3)
        self.assertEqual(len(r["media_sha256"]),64)
        self.assertTrue((self.p/"bad"/"report.html").is_file())
    def test_clean_and_strict_pass(self):
        cli("inspect","--media",self.good,"--out",self.p/"good","--strict")
        self.assertEqual(self.read("good")["counts"],{"error":0,"review":0})
    def test_srt_timing_and_privacy(self):
        s=self.p/"test.srt"
        s.write_text("1\n00:00:00,000 --> 00:00:02,000\nHello\n\n2\n00:00:01,900 --> 00:00:02,200\nSecret words that must not appear in reports\n\n3\n00:00:03,000 --> 00:00:09,000\nEnd\n",encoding="utf-8")
        cli("inspect","--media",self.bad,"--out",self.p/"with-srt","--subtitles",s,"--strict",code=3)
        r=self.read("with-srt")
        self.assertTrue({"subtitle_overlap","subtitle_short","subtitle_fast","subtitle_outside_video"}.issubset({f["kind"] for f in r["findings"]}))
        self.assertEqual(r["subtitles"]["cue_count"],3)
        for file in ("report.json","report.html"):
            self.assertNotIn("Secret words",(self.p/"with-srt"/file).read_text())
    def test_audio_optional_and_expected(self):
        silent=self.p/"noaudio.mp4"
        ff("-i",self.good,"-map","0:v:0","-c","copy",silent)
        cli("inspect","--media",silent,"--out",self.p/"silent","--strict")
        self.assertIsNone(self.read("silent")["audio"])
        cli("inspect","--media",silent,"--out",self.p/"expected","--expect-audio","--strict",code=3)
        self.assertEqual(self.read("expected")["counts"]["error"],1)
    def test_invalid_input_and_preserve_reports(self):
        cli("inspect","--media",self.good,"--out",self.p/"invalid","--lufs-min",-5,code=2)
        out=self.p/"nonempty";out.mkdir();(out/"keep").write_text("unchanged")
        cli("inspect","--media",self.good,"--out",out,code=2)
        self.assertEqual((out/"keep").read_text(),"unchanged")
        self.assertFalse((out/"report.json").exists())
    def test_vfr_gap_is_review_not_stutter_claim(self):
        vfr=self.p/"vfr.mkv"
        ff("-i",self.good,"-vf","select='not(between(t,1,1.5))'","-fps_mode","vfr","-c:v","libx264","-threads","1","-an",vfr)
        cli("inspect","--media",vfr,"--out",self.p/"gap")
        gaps=[f for f in self.read("gap")["findings"] if f["kind"]=="frame_timestamp_gap"]
        self.assertTrue(gaps)
        self.assertTrue(all(f["severity"]=="review" for f in gaps))
    def test_all_silent_audio(self):
        muted=self.p/"muted.mp4"
        ff("-i",self.good,"-f","lavfi","-i","anullsrc=r=48000:cl=mono","-map","0:v:0","-map","1:a:0","-c:v","copy","-c:a","aac","-t","4",muted)
        cli("inspect","--media",muted,"--out",self.p/"muted-qc","--silence-s",1)
        r=self.read("muted-qc")
        self.match(r,"silence",0,4,.1)
        self.assertIn("loudness_outside_range",{f["kind"] for f in r["findings"]})

if __name__=="__main__":unittest.main()
