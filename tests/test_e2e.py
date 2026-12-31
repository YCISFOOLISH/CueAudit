import json, os, re, subprocess, sys, tempfile, unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
PYEXE=sys.executable
CLI=ROOT/'cueaudit.py'

def cli(*args,code=0):
    p=subprocess.run([PYEXE,str(CLI),*map(str,args)],capture_output=True,text=True,cwd=ROOT)
    if p.returncode!=code: raise AssertionError(f'Expected {code}, got {p.returncode}\n{p.stdout}\n{p.stderr}')
    return p

def ff(*args):
    subprocess.run(['ffmpeg','-hide_banner','-v','error','-y','-threads','1',*map(str,args)],capture_output=True,check=True)

class CueAuditIntegration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp=tempfile.TemporaryDirectory(prefix='cueaudit-test-');cls.path=Path(cls.tmp.name);cls.demo=cls.path/'demo'
        cli('demo','--out',cls.demo)
        cls.fixture=cls.demo/'fixture'/'synthetic_fixture.mp4'; cls.contract=cls.demo/'fixture'/'demo_cues.json';cls.report=json.loads((cls.demo/'report'/'report.json').read_text(encoding='utf-8'));cls.results={r['id']:r for r in cls.report['cue_results']}
    @classmethod
    def tearDownClass(cls):cls.tmp.cleanup()
    def test_exact_intent_missing_and_ambiguity(self):
        expected=json.loads((self.demo/'fixture'/'expected.json').read_text());self.assertEqual({k:r['status'] for k,r in self.results.items()},expected)
        self.assertAlmostEqual(self.results['C01']['error_ms'],0,delta=8)
        self.assertAlmostEqual(self.results['C02']['error_ms'],100,delta=8);self.assertEqual(self.results['C02']['frame_error'],3)
        self.assertAlmostEqual(self.results['C03']['error_ms'],0,delta=8)
        self.assertEqual(self.results['C04']['visual']['result']['state'],'ambiguous')
        self.assertEqual(self.results['C05']['visual']['result']['state'],'missing')
        self.assertEqual(self.results['C06']['audio']['result']['state'],'ambiguous')
        for k in ('C04','C05','C06'):self.assertIsNone(self.results[k]['error_ms'])
        self.assertAlmostEqual(self.results['C07']['plan_audio_error_ms'],100,delta=8)
        self.assertAlmostEqual(self.results['C07']['error_ms'],0,delta=8)
        self.assertAlmostEqual(self.results['C08']['error_ms'],-100,delta=8)
    def test_evidence_html_and_provenance(self):
        report=self.report;page=(self.demo/'report'/'report.html').read_text(encoding='utf-8')
        self.assertNotIn('http://',page); self.assertNotIn('https://',page)
        self.assertIn('data:image/jpeg;base64,',page);self.assertIn('Unresolved candidate',page)
        self.assertRegex(report['media_sha256'],r'^[0-9a-f]{64}$');self.assertEqual(report['video']['frame_count'],360)
        self.assertEqual(report['video']['timestamp_source'],'decoded best_effort_timestamp_time, ffprobe; raw decode count verified')
    def test_strict_gate_and_no_overwrite(self):
        out=self.path/'strict';cli('audit','--media',self.fixture,'--cues',self.contract,'--out',out,'--strict', code=3)
        self.assertTrue((out/'report.json').exists())
        p=cli('audit','--media',self.fixture,'--cues',self.contract,'--out',out,code=2);self.assertIn('not empty',p.stderr)
    def test_invalid_contract_and_missing_audio(self):
        broken=self.path/'bad.json';data=json.loads(self.contract.read_text());data['cues'][0]['visual']['roi']=[.9,.9,.4,.4];broken.write_text(json.dumps(data))
        p=cli('audit','--media',self.fixture,'--cues',broken,'--out',self.path/'bad',code=2);self.assertIn('ROI',p.stderr)
        silent=self.path/'silent.mp4';ff('-i',self.fixture,'-map','0:v:0','-c','copy',silent)
        p=cli('audit','--media',silent,'--cues',self.contract,'--out',self.path/'silent_report',code=2);self.assertIn('audio stream',p.stderr)
    def test_vfr_uses_observed_timestamps(self):
        # Drop some frames without retiming, retaining the exact C01 C02 C03 C08 event frames.
        vfr=self.path/'vfr.mp4';ff('-i',self.fixture,'-map','0:v:0','-map','0:a:0','-vf',"select='not(eq(mod(n,7),3))'",'-fps_mode','vfr','-c:v','libx264','-preset','veryfast','-threads','1','-c:a','copy',vfr)
        out=self.path/'vfr-report';cli('audit','--media',vfr,'--cues',self.contract,'--out',out)
        r=json.loads((out/'report.json').read_text());m=r['video'];self.assertGreater(m['max_frame_interval_ms'],m['min_frame_interval_ms']*1.5)
        q={x['id']:x for x in r['cue_results']};self.assertEqual(q['C01']['status'],'PASS');self.assertAlmostEqual(q['C01']['visual']['result']['selected']['t'],1.,delta=.002)
        self.assertNotEqual(q['C01']['visual']['result']['selected']['frame_index'],30)
        self.assertEqual(q['C02']['status'],'LATE');self.assertAlmostEqual(q['C02']['visual']['result']['selected']['t'],2.7,delta=.002)
    def test_common_timeline_with_delayed_audio_stream(self):
        delay=self.path/'delay.mp4';ff('-i',self.fixture,'-itsoffset','0.12','-i',self.fixture,'-map','0:v:0','-map','1:a:0','-c','copy',delay)
        out=self.path/'delay-report';cli('audit','--media',delay,'--cues',self.contract,'--out',out)
        r=json.loads((out/'report.json').read_text());q={x['id']:x for x in r['cue_results']};self.assertEqual(q['C01']['status'],'EARLY')
        self.assertAlmostEqual(q['C01']['error_ms'],-120,delta=9)
        self.assertGreater(r['audio']['start_s'],0.08)
    def test_threshold_ambiguous_audio_is_not_scored_as_late(self):
        q=self.results['C06']; self.assertEqual(q['status'],'REVIEW');self.assertGreaterEqual(len(q['audio']['result']['candidates']),2)
        self.assertIsNone(q['frame_error']);self.assertIsNone(q['error_ms'])

if __name__=='__main__':unittest.main(verbosity=2)
