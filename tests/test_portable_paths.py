"""Portable path and no-audio delivery checks, using only synthetic video."""
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from test_e2e import cli, ff

class PortablePathIntegration(unittest.TestCase):
    def test_unicode_spaces_and_intentional_no_audio(self):
        with tempfile.TemporaryDirectory(prefix="cueaudit-path-") as tmp:
            root = Path(tmp) / "中文 剪辑项目"
            root.mkdir()
            media = root / "静音 测试.mp4"
            ff("-f", "lavfi", "-i", "testsrc2=size=160x96:rate=24:duration=3",
               "-c:v", "libx264", "-threads", "1", "-pix_fmt", "yuv420p", "-an", media)
            captions = root / "中文字幕.srt"
            captions.write_text("1\n00:00:00,000 --> 00:00:02,000\n原创字幕测试\n", encoding="utf-8")
            out = root / "质检 报告"
            cli("inspect", "--media", media, "--subtitles", captions, "--out", out, "--strict")
            r = json.loads((out/"report.json").read_text(encoding="utf-8"))
            self.assertEqual(r["media_name"], media.name)
            self.assertEqual(r["media_sha256"], hashlib.sha256(media.read_bytes()).hexdigest())
            self.assertEqual(r["video"]["decoded_frame_count"], 72)
            self.assertEqual(r["counts"], {"error": 0, "review": 0})
            self.assertIsNone(r["audio"])
            self.assertEqual(r["subtitles"]["cue_count"], 1)
            self.assertNotIn("原创字幕测试", (out/"report.html").read_text(encoding="utf-8"))
            required = root / "需要音轨"
            cli("inspect", "--media", media, "--out", required, "--expect-audio", "--strict", code=3)
            r = json.loads((required/"report.json").read_text(encoding="utf-8"))
            self.assertEqual(r["counts"]["error"], 1)
            self.assertEqual(r["findings"][0]["kind"], "missing_audio")

if __name__ == "__main__":
    unittest.main()
