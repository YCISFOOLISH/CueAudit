#!/usr/bin/env python3
"""CueAudit: a local, cue-contract-based audit of *decoded* A/V evidence.
The detectors measure observable proxies; they do not recognize semantic actions.
"""
from __future__ import annotations

import argparse
import base64
import bisect
import hashlib
import html
import io
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw

VERSION = "0.2.1"
AUDIO_BIN_S = 0.005
MAX_CUES = 500
FEATURES_V = {"luma_rise", "luma_drop", "motion_peak", "red_rise"}
FEATURES_A = {"energy_onset", "energy_peak"}

class AuditError(RuntimeError):
    pass

def run(cmd: list[str], **kwargs):
    try:
        return subprocess.run(cmd, check=True, **kwargs)
    except FileNotFoundError as e:
        raise AuditError(f"Missing executable: {cmd[0]}. Install FFmpeg and add it to PATH.") from e
    except subprocess.CalledProcessError as e:
        err = getattr(e, 'stderr', b'') or b''
        if isinstance(err, bytes): err = err.decode('utf-8', 'replace')
        raise AuditError(f"{cmd[0]} failed: {err[-1800:]}") from e

def probe(media: Path, args: list[str]) -> dict:
    return json.loads(run(['ffprobe','-v','error',*args,'-of','json',str(media)], stdout=subprocess.PIPE, stderr=subprocess.PIPE).stdout)

def sha_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open('rb') as f:
        for b in iter(lambda: f.read(1024*1024), b''): h.update(b)
    return h.hexdigest()

def number(obj: Any, label: str, lo: float, hi: float) -> float:
    if isinstance(obj, bool) or not isinstance(obj, (int,float)) or not math.isfinite(obj) or not lo <= obj <= hi:
        raise AuditError(f"{label}: expected a number in [{lo}, {hi}]")
    return float(obj)

def normalize_contract(path: Path) -> list[dict]:
    try:
        doc=json.loads(path.read_text(encoding='utf-8-sig'))
    except (OSError,ValueError) as e:
        raise AuditError(f"Cannot load cue contract: {e}") from e
    if not isinstance(doc,dict) or doc.get('schema_version')!=1:
        raise AuditError('Contract must be an object with schema_version: 1')
    raw=doc.get('cues')
    if not isinstance(raw,list) or not 1<=len(raw)<=MAX_CUES:
        raise AuditError(f"Contract requires 1..{MAX_CUES} cues")
    out=[]; ids=set()
    for i,c in enumerate(raw):
        if not isinstance(c,dict): raise AuditError(f'Cue {i} must be an object')
        cid=c.get('id'); label=c.get('label',cid)
        if not isinstance(cid,str) or not cid or len(cid)>120 or cid in ids or not isinstance(label,str):
            raise AuditError(f'Cue {i} requires a unique short text id and string label')
        ids.add(cid)
        t=number(c.get('expected_audio_s'),f'{cid}.expected_audio_s',0,24*3600)
        offset=number(c.get('intentional_offset_ms',0),f'{cid}.intentional_offset_ms',-10000,10000)
        if t+offset/1000 <0: raise AuditError(f'{cid}: planned picture time is negative')
        tol=number(c.get('tolerance_ms',40),f'{cid}.tolerance_ms',0,5000)
        plan_tol=number(c.get('plan_tolerance_ms',tol),f'{cid}.plan_tolerance_ms',0,5000)
        amb=number(c.get('ambiguity_ratio',0.85),f'{cid}.ambiguity_ratio',0.1,1)
        specs={}
        for stream,features in [('audio',FEATURES_A),('visual',FEATURES_V)]:
            s=c.get(stream)
            if not isinstance(s,dict) or s.get('feature') not in features:
                raise AuditError(f'{cid}.{stream}.feature: choose {sorted(features)}')
            spec={'feature':s['feature'],
              'window_ms':number(s.get('window_ms',200),f'{cid}.{stream}.window_ms',10,5000),
              'threshold':number(s.get('threshold',0.08),f'{cid}.{stream}.threshold',0.0001,1),
              'min_separation_ms':number(s.get('min_separation_ms',35 if stream=='audio' else 50),f'{cid}.{stream}.min_separation_ms',5,2000)}
            if stream=='visual':
                roi=s.get('roi',[0,0,1,1])
                if not isinstance(roi,list) or len(roi)!=4: raise AuditError(f'{cid}.visual.roi must be [x,y,w,h]')
                x,y,w,h=[number(v,f'{cid}.roi',0,1) for v in roi]
                if w<=0 or h<=0 or x+w>1+1e-8 or y+h>1+1e-8: raise AuditError(f'{cid}: ROI is outside frame or empty')
                spec['roi']=[x,y,w,h]
            specs[stream]=spec
        out.append({'id':cid,'label':label,'expected_audio_s':t,'intentional_offset_ms':offset,'expected_visual_s':t+offset/1000,'tolerance_ms':tol,'plan_tolerance_ms':plan_tol,'ambiguity_ratio':amb,**specs})
    return out

def choose_streams(meta: dict, vi: int|None, ai:int|None):
    stream=meta.get('streams',[])
    def choose(kind,wanted):
        found=[s for s in stream if s.get('codec_type')==kind and (kind!='video' or not s.get('disposition',{}).get('attached_pic')) and (wanted is None or s['index']==wanted)]
        if not found: raise AuditError(f'No eligible {kind} stream (stream={wanted})')
        return found[0]
    v,a=choose('video',vi),choose('audio',ai)
    for data in v.get('side_data_list',[]):
        if abs(float(data.get('rotation',0)))>0.01:
            raise AuditError('Rotated display metadata is not supported in v0.1; export an orientation-normalized copy first.')
    return v,a

def pts_list(media:Path,index:int,audio=False):
    entries='frame=best_effort_timestamp_time,pts_time,nb_samples' if audio else 'frame=best_effort_timestamp_time,pts_time,duration_time,pkt_duration_time'
    frames=probe(media,['-select_streams',str(index),'-show_frames','-show_entries',entries]).get('frames',[])
    if not frames: raise AuditError(f'No decoded frames from stream {index}')
    try:
        pts=np.array([float(f.get('best_effort_timestamp_time',f.get('pts_time'))) for f in frames],dtype=np.float64)
    except (TypeError,ValueError): raise AuditError(f'Missing decoded timestamps in stream {index}; cannot audit safely')
    if not np.all(np.isfinite(pts)) or not np.all(np.diff(pts)>0):
        raise AuditError(f'Non-monotonic or missing timestamps in stream {index}; cannot audit safely')
    return pts,frames

def time_base_seconds(s:dict)->float:
    try: n,d=map(float,s['time_base'].split('/'));return n/d
    except Exception: return 0

def choose_origin(meta:dict,vpts:np.ndarray,apts:np.ndarray)->tuple[float,str]:
    try:
        origin=float(meta.get('format',{}).get('start_time'))
        if not math.isfinite(origin): raise ValueError()
        return origin,'format.start_time (same origin for audio and picture)'
    except (TypeError,ValueError):
        return float(min(vpts[0],apts[0])),'first decoded timestamp among selected streams'

def candidates(trace: list[dict], spec:dict, ratio:float, center:float, resolution_ms:float)->dict:
    if len(trace)<2:
        return {'state':'missing','reason':'insufficient samples inside search window','candidates':[]}
    # Local maxima with strictly rising/falling evidence on at least one side.
    loc=[]
    for i,p in enumerate(trace):
        z=p['score']; prev=trace[i-1]['score'] if i else -1.;nxt=trace[i+1]['score'] if i+1<len(trace) else -1.
        if z>=spec['threshold'] and z>=prev and z>=nxt and (z>prev or z>nxt):loc.append(p)
    loc.sort(key=lambda c:(-c['score'],abs(c['t']-center),c['t']))
    picked=[]
    for x in loc:
        if all(abs(x['t']-p['t'])*1000+1e-6>=spec['min_separation_ms'] for p in picked):picked.append(x)
        if len(picked)>=8:break
    if not picked: return {'state':'missing','reason':'no local peak passed the configured absolute threshold','candidates':[]}
    p=picked[0]; candidates_out=[{k:v for k,v in x.items() if k!='_thumb'} for x in picked]
    best=candidates_out[0]
    for src,dst in zip(picked[:3],candidates_out[:3]):
        if src.get('_thumb'): dst['thumbnail_data_uri']=src['_thumb']
    if len(picked)>1 and picked[1]['score']>=picked[0]['score']*ratio:
        return {'state':'ambiguous','reason':'two separated candidates have comparable strength; manual selection needed','candidates':candidates_out}
    # If a candidate is beside the window boundary we lack a surrounding neighborhood.
    if abs(p['t']-center)*1000 > spec['window_ms']-resolution_ms*1.1:
        return {'state':'boundary','reason':'peak touches search-window boundary; widen the window or review manually','candidates':candidates_out}
    if p.get('_thumb'):
        best['thumbnail_data_uri']=p['_thumb']
    return {'state':'unique','reason':'one dominant local peak over configured threshold (heuristic, not a probability)','selected':best,'candidates':candidates_out}

def audio_features(media:Path, a:dict, apts:np.ndarray, frames:list[dict], origin:float, cues:list[dict], workdir:Path|None, threads:int):
    rate=int(a['sample_rate']); nch=int(a['channels']); ns=np.array([int(f['nb_samples']) for f in frames],dtype=np.int64)
    if np.any(ns<=0) or rate<8000 or rate>192000 or not 1<=nch<=16: raise AuditError('Unsupported native audio format')
    starts=np.r_[0,np.cumsum(ns[:-1])]/rate+apts[0]
    drift=float(np.max(np.abs(starts-apts)))
    allowed=max(2/rate,time_base_seconds(a)*1.6)
    if drift>allowed+1e-7: raise AuditError(f'Audio PTS/sample discontinuity ({drift*1000:.3f} ms). Normalize gaps in a new copy or use an audio-aware editor; v0.1 abstains.')
    n=int(ns.sum()); start=float(apts[0]-origin)
    if n*nch*4>2_000_000_000: raise AuditError('Audio decode would exceed the 2 GB v0.1 temporary-file limit. Use a short excerpt.')
    with tempfile.TemporaryDirectory(prefix='cueaudit-audio-',dir=workdir) as td:
        raw=Path(td)/'audio.f32'
        with raw.open('wb') as f:
            run(['ffmpeg','-hide_banner','-v','error','-threads',str(threads),'-i',str(media),'-map',f"0:{a['index']}",'-vn','-sn','-dn','-c:a','pcm_f32le','-f','f32le','-'],stdout=f,stderr=subprocess.PIPE)
        if raw.stat().st_size != n*nch*4:raise AuditError(f'Audio decode sample-count and timestamp count disagree: {raw.stat().st_size//(4*nch)} vs {n}; do not guess alignment')
        # Read only requested PCM bins; no lingering memmap views can lock the temp file on Windows.
        with raw.open('rb') as pcm:
            step=rate*AUDIO_BIN_S
            results={}
            for c in cues:
                spec=c['audio']; t=c['expected_audio_s']; win=spec['window_ms']/1000
                # Round boundaries separately, so 44.1 kHz remains 5ms on average.
                k0=max(0,math.floor((t-win-start)/AUDIO_BIN_S)-1)
                k1=min(math.floor((n-1)/step),math.ceil((t+win-start)/AUDIO_BIN_S)+1)
                trace=[];prev=None
                for k in range(k0,k1+1):
                    b0=round(k*step);b1=min(n,round((k+1)*step))
                    if b1<=b0:continue
                    pcm.seek(b0*nch*4)
                    chunk=pcm.read((b1-b0)*nch*4)
                    if len(chunk)!=(b1-b0)*nch*4:raise AuditError('Truncated decoded PCM while measuring features')
                    x=np.frombuffer(chunk,dtype='<f4'); rms=float(np.sqrt(np.mean(np.square(x,dtype=np.float64))))
                    tt=start+(b0+b1)/(2*rate)
                    score=None if prev is None and spec['feature']=='energy_onset' else (max(0,rms-prev) if spec['feature']=='energy_onset' else rms)
                    if score is not None and abs(tt-t)<=win+1e-9:
                        trace.append({'t':round(tt,9),'score':round(score,8),'sample_bin_start':b0,'sample_bin_end_excl':b1})
                    prev=rms
                results[c['id']]={'trace':trace,'result':candidates(trace,spec,c['ambiguity_ratio'],t,AUDIO_BIN_S*1000)}
    return results,{'stream_index':a['index'],'sample_rate_hz':rate,'channels':nch,'decoded_samples_per_channel':n,'start_s':start,'duration_s':n/rate,'audio_pts_drift_ms':drift*1000,'audio_bin_ms':AUDIO_BIN_S*1000}

def jpeg_pair(prev: bytes, cur: bytes,w:int,h:int, r:tuple[int,int,int,int])->str:
    # Include two actual decoded, downscaled frames; orange outline only annotates ROI.
    pair=Image.new('RGB',(w*2,h))
    for i,buf in enumerate([prev,cur]):
        im=Image.frombytes('RGB',(w,h),buf);d=ImageDraw.Draw(im);x,y,x2,y2=r
        d.rectangle((x,y,x2-1,y2-1),outline='#ffb15e',width=1);pair.paste(im,(i*w,0))
    bio=io.BytesIO();pair.save(bio,format='JPEG',quality=78)
    return 'data:image/jpeg;base64,'+base64.b64encode(bio.getvalue()).decode('ascii')

def read_exact(pipe,n):
    buf=bytearray()
    while len(buf)<n:
        b=pipe.read(n-len(buf))
        if not b:break
        buf.extend(b)
    return bytes(buf)

def visual_features(media:Path,v:dict, vpts:np.ndarray,origin:float,cues:list[dict],width:int,threads:int):
    real_pts=vpts-origin
    h=max(2,round(width*int(v['height'])/int(v['width'])))
    if h>width*4: raise AuditError('Extreme aspect ratio: use a normal landscape or portrait export')
    # Feature sums are computed only for cue windows; image buffers stay bounded.
    traces={c['id']:[] for c in cues}; ranges={}; add={}; remove={}; rois={}
    for c in cues:
        spec=c['visual'];t=c['expected_visual_s'];win=spec['window_ms']/1000
        lo=bisect.bisect_left(real_pts,t-win-1e-9);hi=bisect.bisect_right(real_pts,t+win+1e-9)
        ranges[c['id']]=(lo,hi); add.setdefault(lo,[]).append(c['id']);remove.setdefault(hi,[]).append(c['id'])
        x,y,a,b=spec['roi'];x0=max(0,min(width-1,int(x*width)));y0=max(0,min(h-1,int(y*h)));x1=max(x0+1,min(width,math.ceil((x+a)*width)));y1=max(y0+1,min(h,math.ceil((y+b)*h)))
        rois[c['id']]=(x0,y0,x1,y1)
    byid={c['id']:c for c in cues}; active=set(); fbytes=width*h*3;prev=None; count=0
    cmd=['ffmpeg','-hide_banner','-v','error','-threads',str(threads),'-noautorotate','-i',str(media),'-map',f"0:{v['index']}",'-an','-sn','-dn','-filter_threads','1','-vf',f'scale={width}:{h}:flags=area','-pix_fmt','rgb24','-fps_mode','passthrough','-f','rawvideo','-']
    # stderr goes to a temporary file, preventing deadlocks on a noisy decode.
    with tempfile.TemporaryFile() as err:
        p=subprocess.Popen(cmd,stdout=subprocess.PIPE,stderr=err)
        try:
            while True:
                buf=read_exact(p.stdout,fbytes)
                if not buf:break
                if len(buf)!=fbytes or count>=len(real_pts):raise AuditError('Video raw decode frame count disagrees with timestamp probe')
                for cid in remove.get(count,[]):active.discard(cid)
                for cid in add.get(count,[]):
                    if ranges[cid][0]<ranges[cid][1]:active.add(cid)
                if active and prev is not None:
                    a=np.frombuffer(prev,dtype=np.uint8).reshape(h,width,3);b=np.frombuffer(buf,dtype=np.uint8).reshape(h,width,3)
                    cache={}
                    for cid in active:
                        c=byid[cid];spec=c['visual'];r=rois[cid];key=(r,spec['feature'])
                        if key not in cache:
                            x,y,x2,y2=r; xprev=a[y:y2,x:x2].astype(np.float32)/255.;xcur=b[y:y2,x:x2].astype(np.float32)/255.;feat=spec['feature']
                            if feat=='motion_peak':score=float(np.mean(np.abs(xcur-xprev)))
                            elif feat=='red_rise':
                                rp=xprev[...,0]-(xprev[...,1]+xprev[...,2])*.5;rc=xcur[...,0]-(xcur[...,1]+xcur[...,2])*.5
                                score=float(max(0.,np.mean(rc-rp)))
                            else:
                                delta=float(np.mean((xcur-xprev)@np.array([.2126,.7152,.0722],dtype=np.float32)))
                                score=max(0.,delta if feat=='luma_rise' else -delta)
                            cache[key]=score
                        score=cache[key];entry={'t':round(float(real_pts[count]),9),'score':round(score,8),'frame_index':count,'previous_frame_index':count-1,'frame_interval_ms':round(float(real_pts[count]-real_pts[count-1])*1000,6)}
                        # Store bounded compressed evidence for threshold-crossing local maxima only.
                        # At most eight highest-scoring images per cue survive, even if a window is very busy.
                        if score>=spec['threshold']:
                            trace=traces[cid];existing=[x for x in trace if '_thumb' in x]
                            if len(existing)<8 or score>min(x['score'] for x in existing):
                                entry['_thumb']=jpeg_pair(prev,buf,width,h,r)
                                if len(existing)>=8: min(existing,key=lambda x:x['score']).pop('_thumb',None)
                        traces[cid].append(entry)
                prev=buf;count+=1
            code=p.wait()
            if code!=0:
                err.seek(0);raise AuditError(f'FFmpeg video decode failed: {err.read().decode("utf-8","replace")[-1000:]}')
        finally:
            if p.poll() is None:p.kill();p.wait()
            if p.stdout:p.stdout.close()
    if count!=len(real_pts):raise AuditError(f'Video raw frame count {count} != timestamp probe {len(real_pts)}; refuse result')
    median_ms=float(np.median(np.diff(real_pts))*1000) if count>1 else 0
    results={}
    for c in cues:
        tr=traces[c['id']];r=rois[c['id']];res=candidates(tr,c['visual'],c['ambiguity_ratio'],c['expected_visual_s'],median_ms)
        results[c['id']]={'trace':[{k:v for k,v in x.items() if k!='_thumb'} for x in tr],'result':res,'roi_scaled_xyxy':list(r)}
    return results,{'stream_index':v['index'],'source_width':int(v['width']),'source_height':int(v['height']),'analysis_width':width,'analysis_height':h,'frame_count':count,'first_frame_s':float(real_pts[0]),'last_frame_s':float(real_pts[-1]),'median_frame_interval_ms':median_ms,'min_frame_interval_ms':float(np.min(np.diff(real_pts))*1000) if count>1 else 0,'max_frame_interval_ms':float(np.max(np.diff(real_pts))*1000) if count>1 else 0,'timestamp_source':'decoded best_effort_timestamp_time, ffprobe; raw decode count verified'}

def evaluate(c,a,v):
    ar,vr=a['result'],v['result'];out={'id':c['id'],'label':c['label'],'contract':c,'audio':a,'visual':v,'status':'REVIEW','reason':'','error_ms':None,'plan_audio_error_ms':None,'plan_visual_error_ms':None,'target_visual_frame':None,'frame_error':None}
    if ar['state']!='unique' or vr['state']!='unique':
        out['reason']=f"Audio {ar['state']}; picture {vr['state']}. No unique evidence pair, so no sync verdict."
        return out
    ap=ar['selected'];vp=vr['selected'];target=ap['t']+c['intentional_offset_ms']/1000
    residual=(vp['t']-target)*1000;ae=(ap['t']-c['expected_audio_s'])*1000;ve=(vp['t']-c['expected_visual_s'])*1000
    nearest=min(v['trace'],key=lambda x:abs(x['t']-target)) if v['trace'] and v['trace'][0]['t']<=target<=v['trace'][-1]['t'] else None
    shifted=max(abs(ae),abs(ve))>c['plan_tolerance_ms']+AUDIO_BIN_S*1000
    if abs(abs(residual)-c['tolerance_ms']) < AUDIO_BIN_S*500: status='REVIEW';reason='Measured residual is near tolerance boundary at the 5 ms audio-bin resolution.'
    elif abs(residual)>c['tolerance_ms']: status='LATE' if residual>0 else 'EARLY';reason='Observed picture feature is late/early relative to observed audio plus intended offset.'
    elif shifted:status='PLAN_SHIFT';reason='Observed A/V relationship is within tolerance, but both or either event deviated from the declared plan.'
    else:status='PASS';reason='Observed A/V feature pairing and planned positions within configured tolerances.'
    out.update(status=status,reason=reason,error_ms=round(residual,3),plan_audio_error_ms=round(ae,3),plan_visual_error_ms=round(ve,3),target_visual_s=round(target,9),target_visual_frame=nearest['frame_index'] if nearest else None,frame_error=vp['frame_index']-nearest['frame_index'] if nearest else None)
    return out

def audit(media:Path,contract:Path,out:Path,width:int=192,threads:int=1,vi=None,ai=None,tempdir=None):
    if out.exists() and any(out.iterdir()):raise AuditError(f'Output directory is not empty: {out}; choose a fresh directory')
    cues=normalize_contract(contract)
    before_hash=sha_file(media); cue_hash=sha_file(contract)
    meta=probe(media,['-show_format','-show_streams']);v,a=choose_streams(meta,vi,ai)
    try:
        if float(meta.get('format',{}).get('duration',0))>5400:raise AuditError('v0.1 supports at most 90-minute exports. Use a short excerpt.')
    except (ValueError,TypeError):pass
    try:
        if int(v.get('nb_frames',0))>500_000:raise AuditError('v0.1 frame cap is 500,000. Use a short excerpt.')
    except (ValueError,TypeError):pass
    vpts,_=pts_list(media,v['index']);apts,aframes=pts_list(media,a['index'],True)
    origin,why=choose_origin(meta,vpts,apts)
    audio,am=audio_features(media,a,apts,aframes,origin,cues,tempdir,threads)
    visual,vm=visual_features(media,v,vpts,origin,cues,width,threads)
    results=[evaluate(c,audio[c['id']],visual[c['id']]) for c in cues]
    # Recheck source identity after the read passes: reports are meaningful only for these exact inputs.
    if sha_file(media)!=before_hash or sha_file(contract)!=cue_hash:raise AuditError('Input changed during audit. Refuse to certify results against a moving file.')
    counts={s:sum(r['status']==s for r in results) for s in ['PASS','PLAN_SHIFT','EARLY','LATE','REVIEW']}
    version=run(['ffmpeg','-version'],stdout=subprocess.PIPE,stderr=subprocess.PIPE).stdout.decode('utf-8','replace').splitlines()[0]
    report={'schema_version':1,'tool':'CueAudit','version':VERSION,'media_name':media.name,'media_sha256':before_hash,'contract_name':contract.name,'contract_sha256':cue_hash,'common_origin_s':origin,'origin_rule':why,'ffmpeg':version,'audio':am,'video':vm,'counts':counts,'cue_results':results,'limitations':['Checks user-defined observable proxies within declared search windows, not visual semantics or music understanding.','Peak uniqueness and thresholds are deterministic heuristics; REVIEW means unresolved.','Audio point is 5 ms bin midpoint, not true sample-level onset; picture is the displayed decoded frame, not continuous motion.','Frame offset uses nearest actual frame timestamp within visual search trace. No global BPM assumption.','No decoder capture or audio samples are exported. Thumbnails are downscaled actual frames with ROI annotation.']}
    out.mkdir(parents=True,exist_ok=True)
    (out/'report.json').write_text(json.dumps(report,indent=2,ensure_ascii=False),encoding='utf-8')
    (out/'report.html').write_text(report_html(report),encoding='utf-8')
    return report

def fmt(v):return '—' if v is None else f'{v:+.1f}' if isinstance(v,(int,float)) else str(v)
def esc(s):return html.escape(str(s),quote=True)

def plot(trace,spec,center,selected,kind):
    W,H=500,94;left=12;right=W-12;lo=center-spec['window_ms']/1000;hi=center+spec['window_ms']/1000
    peak=max([spec['threshold']]+[x['score'] for x in trace])*1.15;peak=max(.01,peak)
    def x(t):return left+(t-lo)/(hi-lo)*(right-left)
    def y(z):return 68-(z/peak)*58
    pts=' '.join(f'{x(p["t"]):.1f},{y(p["score"]):.1f}' for p in trace)
    color='#67d8af' if kind=='audio' else '#7aa8fc'
    mark=f'<line x1="{x(selected["t"]):.1f}" x2="{x(selected["t"]):.1f}" y1="4" y2="71" stroke="{color}" stroke-width="2"/>' if selected else ''
    return f'<svg viewBox="0 0 {W} {H}" role="img" aria-label="{kind} local feature evidence"><title>{kind} feature trace, not waveforms</title><path d="M12 70H488" stroke="#344958"/><path d="M12 {y(spec["threshold"]):.1f}H488" stroke="#e8b86c" stroke-dasharray="3 4"/><path d="M250 4V72" stroke="#9caebb" stroke-dasharray="2 4"/><polyline points="{pts}" fill="none" stroke="{color}" stroke-width="1.6"/>{mark}<g fill="#a9bacc" font-size="10"><text x="12" y="87">−{spec["window_ms"]:.0f} ms</text><text x="250" y="87" text-anchor="middle">plan • 0</text><text x="488" y="87" text-anchor="end">+{spec["window_ms"]:.0f} ms</text></g></svg>'

def report_html(report):
    cards=[]
    for r in report['cue_results']:
        c=r['contract'];a=r['audio'];v=r['visual'];ar=a['result'];vr=v['result'];vs=vr.get('selected',{});ap=ar.get('selected',{})
        thumb=vs.get('thumbnail_data_uri')
        image=f'<figure><img alt="Previous and event frame with annotated ROI" src="{thumb}"><figcaption>Previous frame → event frame · ROI outline · decoded evidence</figcaption></figure>' if thumb else ''.join(f'<figure><img alt="Unresolved candidate, before and during" src="{q["thumbnail_data_uri"]}"><figcaption>Unresolved candidate at {q["t"]:.4f}s · before → event</figcaption></figure>' for q in vr['candidates'][:3] if q.get('thumbnail_data_uri')) or '<p class="muted">No uniquely selected picture thumbnail.</p>'
        cols=[]
        for kind,spec,data,res,t in [('audio',c['audio'],a,ar,c['expected_audio_s']),('visual',c['visual'],v,vr,c['expected_visual_s'])]:
            cand='; '.join(f'{q["t"]:.4f}s ({q["score"]:.3f})' for q in res['candidates'][:4]) or 'None'
            cols.append(f'<section><h4>{kind.title()} · {esc(spec["feature"])} <span class="tag">{esc(res["state"])}</span></h4>{plot(data["trace"],spec,t,res.get("selected"),kind)}<div class="muted">Candidates (time / strength): {esc(cand)}</div></section>')
        cards.append(f'''<article data-state="{r['status']}"><header><div><span class="id">{esc(r['id'])}</span><h2>{esc(r['label'])}</h2></div><b class="status {r['status']}">{r['status']}</b></header><div class="smallgrid"><div><label>Observed residual</label><strong>{fmt(r['error_ms'])} ms</strong></div><div><label>Actual / target frame</label><strong>{vs.get('frame_index','—')} / {r['target_visual_frame'] if r['target_visual_frame'] is not None else '—'}</strong></div><div><label>Planned A / V deviation (ms)</label><strong>{fmt(r['plan_audio_error_ms'])} / {fmt(r['plan_visual_error_ms'])}</strong></div></div><p>{esc(r['reason'])}</p><div class="muted">Expected audio {c['expected_audio_s']:.3f}s · expected picture {c['expected_visual_s']:.3f}s · intentional offset {c['intentional_offset_ms']:+.1f}ms · tolerance ±{c['tolerance_ms']:.1f}ms · observed audio {ap.get('t','—')}s</div><div class="plots">{''.join(cols)}</div>{image}</article>''')
    counts=''.join(f'<div class="metric"><strong>{v}</strong><label class="{s}">{s}</label></div>' for s,v in report['counts'].items())
    options=''.join(f'<option value="{s}">{s}</option>' for s in report['counts'])
    return f'''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>CueAudit evidence report</title><style>
:root{{color-scheme:dark;--bg:#0e1821;--panel:#172733;--ink:#f0f6f7;--muted:#a9bacc;--line:#344958}}*{{box-sizing:border-box}}body{{margin:0;background:var(--bg);color:var(--ink);font:15px/1.5 system-ui,sans-serif}}main{{max-width:1120px;padding:38px 22px;margin:auto}}h1{{font-size:clamp(35px,5vw,58px);letter-spacing:-.06em;line-height:1;margin:7px 0 12px}}h2{{font-size:20px;margin:0}}h4{{font-size:13px;margin:0 0 8px;font-weight:600}}.eyebrow,.id,label{{color:var(--muted);font-size:11px;text-transform:uppercase;letter-spacing:.08em}}.intro{{max-width:760px;color:var(--muted)}}.metrics{{display:grid;grid-template-columns:repeat(5,1fr);gap:10px;margin:24px 0}}.metric,article{{background:var(--panel);border:1px solid var(--line);border-radius:14px;padding:19px}}.metric strong{{font-size:30px;display:block}}.metric label{{font-weight:600}}article{{margin:12px 0}}article header{{display:flex;justify-content:space-between;align-items:flex-start}}.status,.tag{{padding:4px 9px;border-radius:20px;border:1px solid currentColor;font-size:12px;white-space:nowrap}}.tag{{font-size:10px;margin-left:4px;color:#a9bacc}}.PASS{{color:#67d8af}}.REVIEW{{color:#e8b86c}}.PLAN_SHIFT{{color:#9ba9ff}}.LATE,.EARLY{{color:#ff8f87}}.smallgrid{{display:grid;grid-template-columns:repeat(3,1fr);gap:12px;margin:16px 0}}.smallgrid>div{{background:#0e1821;border-radius:8px;padding:10px}}.smallgrid strong{{display:block;font-size:19px}}.muted,figcaption{{color:var(--muted);font-size:12px}}.plots{{display:grid;grid-template-columns:repeat(2,1fr);gap:12px;margin:14px 0}}.plots section{{background:#101f29;border-radius:8px;padding:10px}}svg{{display:block;width:100%;height:auto}}figure{{margin:4px 0}}figure img{{max-width:100%;width:384px;image-rendering:auto;border-radius:6px;border:1px solid var(--line)}}.meta{{overflow-wrap:anywhere;border-top:1px solid var(--line);margin-top:24px;padding-top:12px;font-size:12px;color:var(--muted)}}select{{background:var(--panel);border:1px solid var(--line);color:var(--ink);padding:9px;border-radius:8px}}[hidden]{{display:none!important}}@media(max-width:620px){{.metrics{{grid-template-columns:repeat(2,1fr)}}.smallgrid,.plots{{grid-template-columns:1fr}}main{{padding:24px 12px}}}} </style></head><body><main><div class="eyebrow">CueAudit v{VERSION} • local evidence, not a beat generator</div><h1>Did the render hit the cue?</h1><p class="intro">Measured from decoded picture frames and audio samples, compared to declared timing intentions. Review is an honest abstention, not a failure score.</p><div class="metrics">{counts}</div><div class="intro"><b>Media:</b> {esc(report['media_name'])} • {report['video']['frame_count']} frames • {report['video']['median_frame_interval_ms']:.2f} ms median frame interval. Audio bin {report['audio']['audio_bin_ms']:.0f} ms. No audio or source media is uploaded by CueAudit.</div><p><label for="filter">Show</label> <select id="filter"><option value="ALL">All cues</option>{options}</select></p>{''.join(cards)}<div class="meta"><b>Reproducibility / limitations</b><p>Media SHA-256: {report['media_sha256']}<br>Contract SHA-256: {report['contract_sha256']}<br>Time origin {report['common_origin_s']:.6f}s — {esc(report['origin_rule'])}<br>{esc(report['ffmpeg'])}</p><ul>{''.join('<li>'+esc(s)+'</li>' for s in report['limitations'])}</ul></div></main><script>document.getElementById('filter').addEventListener('change',e=>{{document.querySelectorAll('article').forEach(a=>a.hidden=(e.target.value!=='ALL'&&e.target.value!==a.dataset.state))}})</script></body></html>'''

def fixture(out:Path):
    if out.exists() and any(out.iterdir()):raise AuditError(f'Fixture directory not empty: {out}')
    out.mkdir(parents=True,exist_ok=True)
    w,h,fps,dur=240,136,30,12;rate=48000;n=rate*dur
    # Nonmusical irregular noise clicks, not a tune or reproduction of music.
    audio_events=[1.,2.6,4.3,6.,7.6,9.12,9.27,10.7,11.3]
    rng=np.random.default_rng(42);sig=np.zeros(n,dtype=np.float32);m=round(.038*rate);noise=rng.uniform(-1,1,m).astype(np.float32)*.65
    for t in audio_events:
        k=round(t*rate);sig[k:k+m]+=noise*np.exp(-np.arange(m)/rate/.025)
    # Intentional flashes on the left. Exact PTS of draw is independently known.
    hits={30,81,126,180,185,276,321,336};right_distractors={78,228}
    media=out/'synthetic_fixture.mp4';raw=out/'test_clicks.f32'
    sig.astype('<f4').tofile(raw)
    cmd=['ffmpeg','-hide_banner','-v','error','-y','-threads','1','-f','rawvideo','-pix_fmt','rgb24','-s',f'{w}x{h}','-r',str(fps),'-i','-','-f','f32le','-ar',str(rate),'-ac','1','-i',str(raw),'-c:v','libx264','-preset','veryfast','-crf','20','-pix_fmt','yuv420p','-threads','1','-c:a','aac','-b:a','128k','-movflags','+faststart',str(media)]
    with tempfile.TemporaryFile() as err:
        p=subprocess.Popen(cmd,stdin=subprocess.PIPE,stderr=err)
        try:
            for i in range(fps*dur):
                a=np.full((h,w,3),[18,31,44],dtype=np.uint8)
                a[35:105,20:110]=[32,53,71];a[35:105,130:220]=[32,53,71]
                a[34:36,20:110]=[90,140,165];a[104:106,20:110]=[90,140,165]
                a[34:36,130:220]=[90,140,165];a[104:106,130:220]=[90,140,165]
                if i in hits:a[38:102,23:107]=[236,242,245]
                if i in right_distractors:a[38:102,133:217]=[236,242,245]
                # Small persistent motion outside cue ROI tests rejection of global distractors.
                a[120:124,10+(i%200):14+(i%200)]=[80,112,150]
                p.stdin.write(a.tobytes())
            p.stdin.close();code=p.wait()
            if code:err.seek(0);raise AuditError(err.read().decode('utf-8','replace'))
        finally:
            if p.poll() is None:p.kill();p.wait()
    raw.unlink()
    cases=[('C01','Correct cue',1.,0,'PASS'),('C02','Distractor exactly on beat, intended region late',2.6,0,'LATE'),('C03','Intentional visual lead (100 ms)',4.3,-100,'PASS'),('C04','Two comparable picture peaks',6.,0,'REVIEW'),('C05','Missing picture event; off-ROI distractor',7.6,0,'REVIEW'),('C06','Two comparable audio clicks',9.2,0,'REVIEW'),('C07','Both media events shifted 100 ms',10.6,0,'PLAN_SHIFT'),('C08','Observed picture 100 ms too early',11.3,0,'EARLY')]
    doc={'schema_version':1,'cues':[]};expected={}
    for cid,label,t,offset,status in cases:
        doc['cues'].append({'id':cid,'label':label,'expected_audio_s':t,'intentional_offset_ms':offset,'tolerance_ms':40,'plan_tolerance_ms':40,'ambiguity_ratio':.75 if cid=='C06' else .85,
             'audio':{'feature':'energy_onset','window_ms':220,'threshold':.08,'min_separation_ms':50},'visual':{'feature':'luma_rise','roi':[.09,.27,.36,.48],'window_ms':220,'threshold':.12,'min_separation_ms':70}})
        expected[cid]=status
    (out/'demo_cues.json').write_text(json.dumps(doc,indent=2),encoding='utf-8');(out/'expected.json').write_text(json.dumps(expected,indent=2),encoding='utf-8')
    return media,out/'demo_cues.json'

def main(argv=None):
    parser=argparse.ArgumentParser(prog='cueaudit',description='Local video preflight and decoded A/V cue-contract audit.')
    parser.add_argument('--version',action='version',version=f'CueAudit {VERSION}')
    commands=parser.add_subparsers(dest='command',required=True)
    a=commands.add_parser('audit');a.add_argument('--media',required=True,type=Path);a.add_argument('--cues',required=True,type=Path);a.add_argument('--out',required=True,type=Path);a.add_argument('--width',type=int,default=192);a.add_argument('--threads',type=int,default=1);a.add_argument('--video-stream',type=int);a.add_argument('--audio-stream',type=int);a.add_argument('--tempdir',type=Path);a.add_argument('--strict',action='store_true',help='Return exit code 3 if any cue is not PASS, after writing reports.')
    q=commands.add_parser('inspect',help='Scan a rendered video for common delivery review observations; no cue contract needed.')
    q.add_argument('--media',required=True,type=Path);q.add_argument('--out',required=True,type=Path)
    q.add_argument('--subtitles',type=Path,help='Optional external UTF-8 SRT.')
    q.add_argument('--video-stream',type=int);q.add_argument('--audio-stream',type=int)
    q.add_argument('--expect-audio',action='store_true');q.add_argument('--threads',type=int,default=1)
    q.add_argument('--black-s',type=float,default=.5);q.add_argument('--freeze-s',type=float,default=2.)
    q.add_argument('--silence-s',type=float,default=2.);q.add_argument('--silence-db',type=float,default=-50.)
    q.add_argument('--peak-db',type=float,default=-1.);q.add_argument('--lufs-min',type=float,default=-30.)
    q.add_argument('--lufs-max',type=float,default=-10.);q.add_argument('--min-sub-s',type=float,default=1.)
    q.add_argument('--max-cps',type=float,default=20.);q.add_argument('--gap-factor',type=float,default=3.)
    q.add_argument('--strict',action='store_true',help='Exit 3 on explicit errors or review observations after writing the report.')
    f=commands.add_parser('fixture');f.add_argument('--out',required=True,type=Path)
    d=commands.add_parser('demo');d.add_argument('--out',required=True,type=Path)
    args=parser.parse_args(argv)
    try:
        if args.command=='inspect':
            from mediaqc import inspect, QCError
            try:
                opts=vars(args).copy()
                for key in ('command','media','out','strict'):opts.pop(key)
                report=inspect(args.media,args.out,**opts)
            except QCError as exc:
                raise AuditError(str(exc)) from exc
            print(json.dumps(report['counts']));print(args.out/'report.html')
            return 3 if args.strict and any(report['counts'].values()) else 0
        if args.command=='fixture': m,c=fixture(args.out);print(f'Fixture: {m}\nCues: {c}');return 0
        if args.command=='demo':
            if args.out.exists() and any(args.out.iterdir()):raise AuditError('Demo directory must be new or empty')
            m,c=fixture(args.out/'fixture');report=audit(m,c,args.out/'report');print(json.dumps(report['counts']));print(args.out/'report'/'report.html');return 0
        if not 64<=args.width<=320 or not 1<=args.threads<=4:raise AuditError('width must be 64..320 and threads 1..4')
        report=audit(args.media,args.cues,args.out,args.width,args.threads,args.video_stream,args.audio_stream,args.tempdir)
        print(json.dumps(report['counts']));print(args.out/'report.html');return 3 if args.strict and report['counts']['PASS']!=len(report['cue_results']) else 0
    except (AuditError,ValueError,OSError) as exc:
        print(f'CueAudit error: {exc}',file=sys.stderr);return 2

if __name__=='__main__':raise SystemExit(main())
