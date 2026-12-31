"""CueAudit media preflight: decoded-stream observations, not artistic judgments."""
from __future__ import annotations

import hashlib
import html
import json
import math
import re
import statistics
import subprocess
from pathlib import Path

VERSION = "0.2.1"
NUM = r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?"

class QCError(RuntimeError):
    pass

def execute(cmd):
    try:
        # Never pass shell strings or enable remote network protocols.
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=7200)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise QCError(str(exc)) from exc
    if r.returncode:
        raise QCError(f"{cmd[0]} failed: {r.stderr[-1600:]}")
    return r

def probe(path, *args):
    return json.loads(execute(["ffprobe", "-v", "error", "-protocol_whitelist", "file,pipe", *args, "-of", "json", str(path.resolve())]).stdout)

def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()

def finite(v):
    try:
        x = float(v)
        return x if math.isfinite(x) else None
    except (TypeError, ValueError):
        return None

def stream(meta, kind, requested):
    options = [s for s in meta.get("streams", []) if s.get("codec_type") == kind and
               not (kind == "video" and s.get("disposition", {}).get("attached_pic"))]
    if requested is not None:
        options = [s for s in options if s["index"] == requested]
        if not options:
            raise QCError(f"No {kind} stream with absolute index {requested}")
    return options[0] if options else None

def frame_timeline(path, v):
    frames = probe(path, "-select_streams", str(v["index"]), "-show_frames", "-show_entries",
                   "frame=best_effort_timestamp_time,pts_time,duration_time,pkt_duration_time").get("frames", [])
    if not frames or len(frames) > 500000:
        raise QCError("No decoded video frames, or exceeds 500,000-frame cap")
    pts = [finite(f.get("best_effort_timestamp_time", f.get("pts_time"))) for f in frames]
    if any(t is None for t in pts) or any(b <= a for a, b in zip(pts, pts[1:])):
        raise QCError("Missing or non-monotone decoded picture timestamps")
    diffs = [b-a for a,b in zip(pts, pts[1:])]
    median = statistics.median(diffs) if diffs else None
    tail = finite(frames[-1].get("duration_time", frames[-1].get("pkt_duration_time")))
    if tail is None or tail <= 0:
        tail = median
    if tail is None or tail <= 0:
        raise QCError("Cannot establish last decoded frame duration")
    return pts, pts[-1]+tail, median

def scan(path, index, mode, graph, threads):
    return execute(["ffmpeg","-hide_banner","-nostats","-v","info","-xerror","-copyts",
                    "-protocol_whitelist","file,pipe","-threads",str(threads),"-i",str(path.resolve()),
                    "-map",f"0:{index}", "-an" if mode == "video" else "-vn",
                    "-filter_threads",str(threads), "-vf" if mode == "video" else "-af", graph,
                    "-f","null","-"])

def intervals(log, start, end, last=None):
    """Match chronological start/end records, including a trailing open interval."""
    event = re.compile(r"(?P<key>" + re.escape(start) + "|" + re.escape(end) + r")\s*[=:]\s*(?P<value>"+NUM+r")")
    out=[]; active=None
    for m in event.finditer(log):
        t=float(m["value"])
        if m["key"] == start:
            if active is not None:
                raise QCError(f"Unpaired interval event {start}")
            active=t
        elif active is not None:
            if t >= active:
                out.append((active,t,False))
            active=None
    if active is not None and last is not None and last >= active:
        out.append((active,last,True))
    return out

TIMECODE = re.compile(r"^(\d{2,}):([0-5]\d):([0-5]\d)[,.](\d{3})$")
def srt_seconds(value):
    m=TIMECODE.fullmatch(value)
    if not m:
        raise QCError(f"Invalid SRT timestamp: {value}")
    h,mn,s,ms=map(int,m.groups())
    return h*3600+mn*60+s+ms/1000

def read_srt(path):
    if path.stat().st_size>10_000_000:
        raise QCError("SRT exceeds 10 MB limit")
    raw=path.read_text(encoding="utf-8-sig").replace("\r\n","\n").replace("\r","\n").strip()
    if not raw:
        raise QCError("SRT is empty")
    out=[]
    for i,block in enumerate(re.split(r"\n[ \t]*\n+",raw),1):
        lines=block.splitlines()
        if lines[0].strip().isdigit(): lines=lines[1:]
        if len(lines)<2:
            raise QCError(f"Malformed SRT cue block {i}")
        m=re.fullmatch(r"\s*(\S+)\s+-->\s+(\S+)(?:\s+.*)?",lines[0])
        if not m:
            raise QCError(f"Malformed SRT time line in cue block {i}")
        # Count visible Unicode code points, excluding common markup and whitespace.
        chars=len(re.sub(r"\s+","",re.sub(r"<[^>]*>|\{\\[^}]*\}","", "\n".join(lines[1:]))))
        out.append((i,srt_seconds(m[1]),srt_seconds(m[2]),chars))
    return out

def subtitle_findings(cues, duration, min_s, max_cps, add):
    previous=None; furthest=None
    for i,a,b,n in cues:
        observed={"cue":i,"characters":n}
        if b<=a:
            add("subtitle_invalid_interval",a,b,"error",f"Cue {i} ends at or before its start.",observed);continue
        if previous is not None and a<previous:
            add("subtitle_out_of_order",a,b,"error",f"Cue {i} starts before the preceding cue.",observed)
        previous=a
        if furthest and a<furthest[0]-0.0005:
            add("subtitle_overlap",a,min(b,furthest[0]),"review",f"Cue {i} overlaps cue {furthest[1]}.",observed)
        if not furthest or b>furthest[0]:furthest=(b,i)
        if b>duration+0.05:
            add("subtitle_outside_video",a,b,"error",f"Cue {i} extends beyond picture end.",observed)
        if b-a<min_s-0.0005:
            add("subtitle_short",a,b,"review",f"Cue {i} displays for {b-a:.3f}s.",observed)
        cps=n/(b-a)
        if cps>max_cps:
            add("subtitle_fast",a,b,"review",f"Cue {i}: {cps:.1f} visible code points/s.",{**observed,"characters_per_s":round(cps,2)})

def inspect(media, out, *, subtitles=None, video_stream=None, audio_stream=None,
            expect_audio=False, threads=1, black_s=.5, freeze_s=2., silence_s=2.,
            silence_db=-50., peak_db=-1., lufs_min=-30., lufs_max=-10.,
            min_sub_s=1., max_cps=20., gap_factor=3.):
    if out.exists() and (not out.is_dir() or any(out.iterdir())):
        raise QCError("Output directory is not empty; choose a fresh directory")
    if not media.is_file() or (subtitles and not subtitles.is_file()):
        raise QCError("Media and optional SRT must be existing local files")
    limits={"threads":(threads,1,4),"black_s":(black_s,.04,60),"freeze_s":(freeze_s,.1,120),
            "silence_s":(silence_s,.1,120),"silence_db":(silence_db,-100,-10),"peak_db":(peak_db,-20,3),
            "lufs_min":(lufs_min,-70,0),"lufs_max":(lufs_max,-70,0),
            "min_sub_s":(min_sub_s,.05,30),"max_cps":(max_cps,1,100),"gap_factor":(gap_factor,1.5,50)}
    if any(not math.isfinite(x) or not lo<=x<=hi for x,lo,hi in limits.values()) or lufs_min>=lufs_max:
        raise QCError("QC thresholds outside supported range, or minimum LUFS >= maximum")
    before=digest(media); subhash=digest(subtitles) if subtitles else None
    meta=probe(media,"-show_format","-show_streams")
    fmt=meta.get("format",{})
    duration=finite(fmt.get("duration"))
    if duration is None or duration<=0 or duration>5400:
        raise QCError("Media must have known positive duration <= 90 minutes")
    v=stream(meta,"video",video_stream); a=stream(meta,"audio",audio_stream)
    if v is None:
        raise QCError("No eligible video stream")
    known=finite(v.get("nb_frames"))
    if known is not None and known>500000:raise QCError("Video exceeds 500,000-frame cap")
    pts,end,median=frame_timeline(media,v)
    origin=finite(fmt.get("start_time"))
    if origin is None: origin=min(pts[0],finite(a.get("start_time")) if a and finite(a.get("start_time")) is not None else pts[0])
    findings=[]
    def add(kind,start,end,severity,detail,evidence=None):
        findings.append({"kind":kind,"start_s":round(start,6) if start is not None else None,
                         "end_s":round(end,6) if end is not None else None,"severity":severity,
                         "detail":detail,"evidence":evidence or {}})
        if len(findings)>10000:raise QCError("More than 10,000 observations; inspect shorter excerpts")
    video=scan(media,v["index"],"video",
               f"blackdetect=d={black_s}:pic_th=0.98:pix_th=0.1,freezedetect=n=0.001:d={freeze_s},metadata=mode=print:file=-",threads)
    for kind, key, threshold in [("black","lavfi.black",black_s),("freeze","lavfi.freezedetect.freeze",freeze_s)]:
        sep="_"
        for start,stop,tail in intervals(video.stdout,key+sep+"start",key+sep+"end",end):
            if stop-start>=threshold-.00001:
                add(kind,start-origin,stop-origin,"review",
                    "Nearly black picture; may be intentional." if kind=="black" else "Near-static picture; may be intentional.",
                    {"duration_s":round(stop-start,6),"threshold_s":threshold,"open_at_eof":tail,"source":"FFmpeg filter metadata"})
    if median:
        for left,right in zip(pts,pts[1:]):
            if right-left>median*gap_factor+1e-6:
                add("frame_timestamp_gap",left-origin,right-origin,"review",
                    "Decoded frame timestamp gap; may be intentional variable frame rate.",
                    {"gap_s":round(right-left,6),"median_interval_s":round(median,6),"factor":gap_factor})
    am=None
    if a:
        audio=scan(media,a["index"],"audio",f"silencedetect=n={silence_db}dB:d={silence_s},ebur128=peak=true:framelog=quiet",threads)
        for start,stop,tail in intervals(audio.stderr,"silence_start","silence_end"):
            add("silence",start-origin,stop-origin,"review","All-channel silence; may be deliberate.",
                {"duration_s":round(stop-start,6),"threshold_db":silence_db,"source":"FFmpeg silencedetect"})
        # The final ebur128 summary, not the 100ms frame logs.
        summary=audio.stderr.rsplit("Summary:",1)[-1]
        loud=re.search(r"\bI:\s*("+NUM+r")\s*LUFS",summary)
        peak=re.search(r"\bPeak:\s*("+NUM+r"|[-+]inf)\s*dBFS",summary)
        if not loud or not peak:raise QCError("Could not read final FFmpeg EBU R128 summary")
        i=finite(loud[1]);p=finite(peak[1])
        am={"stream_index":a["index"],"codec":a.get("codec_name"),"sample_rate":a.get("sample_rate"),
            "channels":a.get("channels"),"integrated_lufs":i,"true_peak_dbtp":p,
            "true_peak_nonfinite":peak[1] if p is None else None,"source":"FFmpeg ebur128 peak=true"}
        if p is not None and p>peak_db:
            add("true_peak_high",None,None,"review",f"Whole-track true peak {p:.1f} dBTP exceeds configured {peak_db:g} dBTP.",am)
        if i is not None and not lufs_min<=i<=lufs_max:
            add("loudness_outside_range",None,None,"review",f"Whole-track integrated loudness {i:.1f} LUFS outside configured [{lufs_min:g}, {lufs_max:g}].",am)
    elif expect_audio:
        add("missing_audio",None,None,"error","Audio was explicitly required but no audio stream exists.")
    if subtitles:
        cues=read_srt(subtitles)
        subtitle_findings(cues,end-origin,min_sub_s,max_cps,add)
    else:cues=None
    if digest(media)!=before or (subtitles and digest(subtitles)!=subhash):
        raise QCError("Source changed during inspection")
    findings.sort(key=lambda f:(f["start_s"] is None, f["start_s"] or 0, f["kind"]))
    report={"tool":"CueAudit","version":VERSION,"schema_version":1,"mode":"media_preflight",
            "media_name":media.name,"media_sha256":before,"common_origin_s":origin,
            "ffmpeg":execute(["ffmpeg","-version"]).stdout.splitlines()[0],
            "video":{"stream_index":v["index"],"codec":v.get("codec_name"),"width":v.get("width"),
                     "height":v.get("height"),"decoded_frame_count":len(pts),"first_pts_s":round(pts[0]-origin,6),
                     "picture_end_s":round(end-origin,6),"median_frame_interval_s":median},
            "audio":am,"subtitles":{"name":subtitles.name,"sha256":subhash,"cue_count":len(cues)} if cues is not None else None,
            "thresholds":{k:x[0] for k,x in limits.items()},"expect_audio":expect_audio,
            "counts":{"error":sum(f["severity"]=="error" for f in findings),"review":sum(f["severity"]=="review" for f in findings)},
            "findings":findings,
            "limitations":["Review observations are not proof of defects: fades, still scenes, silence and VFR can be intentional.",
                           "No automatic semantic A/V sync or lip-sync verdict; use the existing cue-contract audit for declared sync events.",
                           "Whole selected audio stream is scanned; loudness targets are configurable, not platform compliance certification.",
                           "Only external UTF-8 SRT timing and visible code-point rate are checked; no OCR, embedded subtitles, speech alignment or translation.",
                           "Times are relative to a common container origin; report contains only source basename, hash and measurements."]}
    out.mkdir(parents=True,exist_ok=True)
    (out/"report.json").write_text(json.dumps(report,indent=2,ensure_ascii=False,allow_nan=False),encoding="utf-8")
    (out/"report.html").write_text(render_html(report),encoding="utf-8")
    return report

def render_html(r):
    e=lambda x:html.escape(str(x),quote=True)
    rows=[]
    for f in r["findings"]:
        loc="Whole track" if f["start_s"] is None else f'{f["start_s"]:.3f}–{f["end_s"]:.3f} s'
        rows.append(f'<tr><td class="{e(f["severity"])}">{e(f["severity"])}</td><td>{e(loc)}</td><td>{e(f["kind"])}</td><td>{e(f["detail"])}</td><td><code>{e(json.dumps(f["evidence"],ensure_ascii=False))}</code></td></tr>')
    audio=r["audio"]
    audio_desc=(f'{audio["integrated_lufs"]} LUFS · {audio["true_peak_dbtp"]} dBTP' if audio else "No audio stream")
    return f"""<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>CueAudit · Media preflight</title><style>
body{{font:16px/1.55 system-ui,sans-serif;background:#f5f7fb;color:#142031;margin:0;padding:32px}}main{{max-width:1150px;margin:auto}}
h1{{font-size:38px;letter-spacing:-.04em;margin:0}}.pill{{display:inline-block;background:#e6edf9;padding:5px 12px;border-radius:20px}}
.cards{{display:flex;gap:12px;flex-wrap:wrap;margin:20px 0}}.card{{background:white;border:1px solid #dfe5ec;border-radius:12px;padding:18px;flex:1;min-width:170px}}
strong{{font-size:26px;display:block}}table{{width:100%;border-collapse:collapse;background:white;table-layout:auto}}td,th{{padding:10px;text-align:left;border-bottom:1px solid #e0e5ec;vertical-align:top}}code{{overflow-wrap:anywhere;font-size:12px}}.review{{color:#865315}}.error{{color:#af2734}}.scroll{{overflow:auto}}small{{overflow-wrap:anywhere}}
</style><main><span class="pill">LOCAL · VERSION {e(r["version"])}</span><h1>Media preflight</h1><p>{e(r["media_name"])} · {r["video"]["picture_end_s"]:.3f}s · {r["video"]["decoded_frame_count"]} decoded frames</p>
<div class="cards"><div class="card"><strong>{r["counts"]["error"]}</strong>Explicit rule errors</div><div class="card"><strong>{r["counts"]["review"]}</strong>Observations to review</div><div class="card"><strong>{e(audio_desc)}</strong>Selected audio</div></div>
<p>This is a review queue, not automated artistic judgment. A clean report only means these configured checks found no observations.</p>
<h2>Findings</h2><div class="scroll"><table><thead><tr><th>Class</th><th>Time</th><th>Check</th><th>Observation</th><th>Evidence</th></tr></thead><tbody>{''.join(rows) or '<tr><td colspan="5">No observations under the configured checks.</td></tr>'}</tbody></table></div>
<h2>Scope &amp; limitations</h2><ul>{''.join('<li>'+e(x)+'</li>' for x in r["limitations"])}</ul>
<p><small>Input SHA-256: {e(r["media_sha256"])}</small></p></main></html>"""
