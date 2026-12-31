# CueAudit 音画契约审计器

**v0.2：从音画契约审计扩展为本地视频交付质检。** 不需要先编写 cue JSON 就能检查已导出的 MP4/MKV 等视频；仍保留原有精确音画契约功能。

```shell
python -m pip install .
cueaudit inspect --media render.mp4 --out qc_report
cueaudit inspect --media render.mp4 --subtitles captions.srt --expect-audio --out delivery_report --strict
```

FFmpeg/ffprobe 必须已安装。也可在安装 requirements.txt 后运行 `python cueaudit.py inspect`。输出独立 HTML 和 JSON，注明视频哈希、实际帧时间与待复核区间。源视频与字幕正文不复制、不上传。

- 黑画面（默认 ≥0.5 秒）、近乎静止画面（≥2 秒）。
- 实际解码帧时间戳间隔异常（超过中位间隔 3 倍，仅供复核，不能把 VFR 判断成卡顿）。
- 静音区间（默认低于 −50 dB 且 ≥2 秒）、整轨综合响度 LUFS、真实峰值 dBTP。
- 外部 UTF-8 SRT：时间倒序、重叠、超出正片、过短和字符阅读速率。
- 只有明确要求音频时，无音轨才记为错误。

黑帧、静止、静音都可能是创作意图；报告只提供可观测证据，不宣称是缺陷。默认阈值不是平台标准，可自行配置。 `--strict` 在报告写完后对任何待复核项或明确规则错误返回 3；一般模式返回 0。真实音画同步仍用已有 `audit --cues`，不会从静音或镜头变化猜测口型、歌词或音乐节奏。

**体验：** `cueaudit demo --out demo_run` 后运行 `cueaudit inspect --media demo_run/fixture/synthetic_fixture.mp4 --subtitles examples/preflight-demo.srt --out preflight_demo`。此演示是合成素材，故意存在静止、稀疏点击及快字幕问题；不是商业项目实测。

## 高级：原音画契约审计


**不是自动剪辑，也不是普通节拍检测器。** 动画导演提前声明哪段声音对应哪一处画面变化、是否提前蓄力或延后收势。工具从导出的真实 MP4 中读实际解码帧与音频采样，并检验局部信号是否和这个“契约”一致。没有确定证据就写 `REVIEW`，不强行猜一个卡点。

例如：画面中央红色多边形应在声音瞬态前 100 毫秒发生有效明度变化；另一个区域在同一时刻闪烁并不能算正确。程序输出每个事件的真实时间、帧差、计划偏移、候选分值、局部曲线以及真实解码邻帧图。允许故意提前；避免只看渲染代码或时间轴标记就说合格。

## 使用

准备 Python 3.10+、PATH 中的 FFmpeg/FFprobe（建议 FFmpeg 6+）、安装两个轻量依赖：

```sh
python -m pip install -r requirements.txt
python cueaudit.py demo --out demo_run
```

打开 `demo_run/report/report.html` 全离线查看结果。测试片用不规则**非音乐**合成噪声点击和几何闪光，已知真值；不会合成或复现歌曲。用真实视频时自行提供 JSON 契约（可从 `demo_run/fixture/demo_cues.json` 改），再运行：

```sh
python cueaudit.py audit --media render.mp4 --cues cues.json --out my_report
```

本工具只读原视频、不会上传内容、不会修改文件。默认 CPU 单线程、缩小至 192 像素宽分析。可使用 `--tempdir` 选择空间充足的磁盘，PCM 临时文件正常结束后清理。v0.2.1 已在 Linux 和 GitHub Windows Server 2025 环境各通过全部15项实码回归测试（含中文路径/无音轨视频），[实际 CI 记录](https://github.com/YCISFOOLISH/CueAudit/actions/runs/52952694958)。尚未在普通桌面 Win11、macOS 或低配置实机上完成独立性能测试。

## 契约含义

- `expected_audio_s`：相对共同媒体起点的计划音频时间；`intentional_offset_ms`：画面相对音频的有意时间差（负值代表提前）。
- `audio.feature`：`energy_onset`（5ms RMS 正变化）或 `energy_peak`（RMS峰）。
- `visual.feature`：`luma_rise`（明度升）、`luma_drop`（明度降）、`motion_peak`（相邻帧像素差）、`red_rise`（红色优势增加）。`roi`：归一化的 x/y/宽/高。
- `window_ms`：在计划位置的左右搜索窗；`threshold`：绝对代理特征阈值；`min_separation_ms`：不同候选最小间隔。`ambiguity_ratio` 区分多解。
- `tolerance_ms`：相对音画特征误差容限；`plan_tolerance_ms`：实际与导演计划的容限。结果 `PASS`、`EARLY`、`LATE`、`PLAN_SHIFT` 或 `REVIEW`。只有候选唯一且不触边界时才给时间误差。毫秒量不是语义事件的真实精度；视频是一帧一帧显示、音频以 5ms 分箱观测。

## 与已有项目区别及诚实边界

已核查多个项目，其中 [beat-analyser](https://github.com/GeckoKing9/beat-analyser) 已检查剪切点与节拍对齐，[SenseNova 技能文档](https://github.com/OpenSenseNova/SenseNova-Skills/blob/main/skills/sn-code-video/references/music-and-beat-sync.md) 已明确提出 cue 与成片峰值对比，且 [Synchformer](https://github.com/v-iashin/Synchformer) 可估计音画偏移。不能声称全球首创。该原型尝试把导演级“契约”与局部显式代理测量、故意提前/延后、歧义弃权、计划偏差区分、可审计报告组合成便于复用的独立轻量工具。后续需要真实授权样片、对照基准、失败案例和实际用户反馈，而非仅为了申领 Codex Pro 制造虚假开源项目。

限制：未能自动理解物体语义、音乐乐句或电影审美；遮挡、低对比、复杂剪切、低音量、渐变攻击和视频压缩都可能使结果不可靠。判据不是经过校准的置信概率。音频时码断裂、旋转元数据、缺失时间戳、无音轨拒绝出结论。输入不被修改，报告中的缩略图来自实际输入；公开前须检查版权与隐私。详细算法和CLI参数见 `README.md`。

## 回归测试

```sh
python -m unittest discover -s tests -v
```

已准备覆盖故意错位、旁路闪光、真实容器时戳、可变帧率、音轨起点偏移、强制审核退出码和异常输入的端到端测试。请以打包中的真实测试报告为准，不把合成用例当真实艺术视频的泛化证明。
