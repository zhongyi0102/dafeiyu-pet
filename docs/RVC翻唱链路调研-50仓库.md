# RVC 翻唱链路 · 50 个 GitHub 实现调研

> 采集：2026-11-28 · GitHub API 8 组关键词 × 3 页，去重后 265 个仓库
> 按「与 RVC 翻唱链路相关度 + 活跃度」筛选出 50 个

## 一、先给结论

**查了 50 个，只有 1 个真正解决了我的两个问题：`JackismyShephard/ultimate-rvc`**

它的实现推翻了我之前的判断：

| 我之前的判断 | ultimate-rvc 的实际做法 | 结论 |
|---|---|---|
| 需要 `loudnorm` 响度标准化 | **没有**，用 pydub `overlay` + 固定增益 | 我判断错了 |
| 需要 `alimiter` 限幅器 | **没有** | 我判断错了 |
| 需要 peak 归一化 | **没有**，不做归一化 | 我的 bug 正是这个 |
| 长音频要自己硬切 | 用 `librosa.effects.split` **按静音切** | 我的硬切是错的 |

## 二、关键源码（已核实）

### 混音：`core/generate/common.py` L469-507

```python
def _mix_audio(audio_track_gain_pairs, output_file, output_sr=44100, ...):
    static_ffmpeg.add_paths(weak=True)
    import pydub

    mixed_audio = reduce(
        lambda a1, a2: a1.overlay(a2),
        [
            pydub.AudioSegment.from_wav(audio_track) + gain
            for audio_track, gain in audio_track_gain_pairs
        ],
    )
    mixed_audio_resampled = mixed_audio.set_frame_rate(output_sr)
    mixed_audio_resampled.export(output_file, format=...)
```

**就这些。** pydub `overlay` 是直接采样相加，`+ gain` 是 dB 增益（默认 0）。没有响度标准化，没有限幅，没有归一化。

### 分段：`rvc/lib/tools/split_audio.py` 全文 89 行

```python
def process_audio(audio, sr=16000, silence_thresh=-60, min_silence_len=250):
    frame_length = int(min_silence_len / 1000 * sr)
    hop_length = frame_length // 2
    intervals = librosa.effects.split(
        audio,
        top_db=-silence_thresh,      # -60 dB 以下视为静音
        frame_length=frame_length,   # 250ms 帧
        hop_length=hop_length,
    )
    audio_segments = [audio[start:end] for start, end in intervals]
    return audio_segments, intervals
```

```python
def merge_audio(audio_segments_org, audio_segments_new, intervals, sr_orig, sr_new):
    # 按原音频的时间轴，把转换后的片段拼回去，静音段用零填充
    # 还会补偿转换前后时长差异（duration_diff）
```

**关键洞察**：
1. **按静音边界切**，不是按固定时长硬切 —— 硬切会切断音符，产生爆音
2. **`merge_audio` 保留原始时间轴**，静音段用零填充 —— 这样人声和伴奏天然对齐
3. 切点落在静音处，不会有我遇到的边界断裂问题

### 推理：`rvc/infer/infer.py` L302-342

```python
if split_audio:
    chunks, intervals = process_audio(audio, 16000)
    logger.info("Audio split into %d chunks for processing.", len(chunks))
else:
    chunks = [audio]

converted_chunks = []
for c in chunks:
    audio_opt = self.pipeline.pipeline(...)
    converted_chunks.append(audio_opt)

if split_audio:
    audio_opt = merge_audio(chunks, converted_chunks, intervals, ...)
```

## 三、50 个仓库清单

### 第一梯队（真正完整、活跃、可直接参考）

| # | 仓库 | ★ | 语言 | 最后提交 | License | 说明 |
|---|---|---|---|---|---|---|
| 1 | [JackismyShephard/ultimate-rvc](https://github.com/JackismyShephard/ultimate-rvc) | 346 | Python | 2026-10-11 | MIT | **★ 首选**：完整翻唱管线，含按静音分段、pydub 混音、CLI + WebUI |
| 2 | [SociallyIneptWeeb/AICoverGen](https://github.com/SociallyIneptWeeb/AICoverGen) | 1458 | Python | 2025-02-15 | MIT | 星最多，但 2025-02 后停更 |
| 3 | [ardha27/AI-Song-Cover-RVC](https://github.com/ardha27/AI-Song-Cover-RVC) | 1239 | Jupyter | 2026-05-31 | — | Colab 笔记本，非工程代码 |
| 4 | [ArkanDash/Multi-Model-RVC-Inference](https://github.com/ArkanDash/Multi-Model-RVC-Inference) | 117 | Python | 2025-10-25 | MIT | 多模型推理封装 |
| 5 | [ArkanDash/Advanced-RVC-Inference](https://github.com/ArkanDash/Advanced-RVC-Inference) | 90 | Python | 2026-11-19 | — | 上面那个的进阶版，近期活跃 |
| 6 | [mason369/AI-RVC](https://github.com/mason369/AI-RVC) | 63 | Python | 2026-11-26 | MIT | 一键 AI 翻唱，中文文档 |
| 7 | [SayanoAI/Comfy-RVC](https://github.com/SayanoAI/Comfy-RVC) | 40 | Python | 2025-10-15 | — | ComfyUI 节点形式 |
| 8 | [iFulling/xinxin-song](https://github.com/iFulling/xinxin-song) | — | Python | 2026-07 | — | 架构文档极详细，含 ADR 决策记录 |

### 第二梯队（有参考价值）

| # | 仓库 | ★ | 语言 | 最后提交 | 说明 |
|---|---|---|---|---|---|
| 9 | [JarodMica/rvc-tts-pipeline](https://github.com/JarodMica/rvc-tts-pipeline) | 150 | Python | 2024-01-25 | TTS + RVC 组合 |
| 10 | [ljy7727/ai-music-stack](https://github.com/ljy7727/ai-music-stack) | — | — | 2026 | AI 音乐工具集总说明，中文 |
| 11 | [QSCAHSVL/qingyin](https://github.com/QSCAHSVL/qingyin) | — | Python | 2026 | 卿音，本地翻唱流水线，中文 |
| 12 | [yyfabab1/voicestudio-workbench](https://github.com/yyfabab1/voicestudio-workbench) | 11 | Python | 2026-10-30 | 分离·切片·训练·合成·出片全流程 |
| 13 | [Eddycrack864/AI-Cover-Maker](https://github.com/Eddycrack864/AI-Cover-Maker) | 4 | Python | 2026-11-06 | Gradio 一键翻唱 |
| 14 | [kiurobox/python-rvc-cli](https://github.com/kiurobox/python-rvc-cli) | 4 | Python | 2025-02-05 | 简洁 CLI 封装 |
| 15 | [blane187gt/rvc_infer](https://github.com/blane187gt/rvc_infer) | 5 | Python | 2024-11-15 | 推理 wrapper |
| 16 | [nakshatra-garg/rvc-no-gui](https://github.com/nakshatra-garg/rvc-no-gui) | 5 | Python | 2025-12-09 | 无界面训练+推理 |
| 17 | [JacobLinCool/zero-rvc](https://github.com/JacobLinCool/zero-rvc) | 12 | Python | 2025-01-24 | 极简 RVC 封装 |
| 18 | [PhamHuynhAnh16/RVC-GUI](https://github.com/PhamHuynhAnh16/RVC-GUI) | 4 | Python | 2025-07-10 | GUI 封装 |
| 19 | [ArkanDash/JSON-RVC-Inference](https://github.com/ArkanDash/JSON-RVC-Inference) | 4 | Python | 2024-02-10 | JSON 配置驱动 |
| 20 | [blane187gt/pyt_rvc_infer](https://github.com/blane187gt/pyt_rvc_infer) | 2 | Python | 2024-08-12 | 轻量 wrapper |
| 21 | [UltraBpro/PBL5Real](https://github.com/UltraBpro/PBL5Real) | 2 | Python | 2024-05-01 | 最简推理 |
| 22 | [SUC-DriverOld/rvc.onnx](https://github.com/SUC-DriverOld/rvc.onnx) | 2 | Python | 2026-08-01 | RVC 转 ONNX |
| 23 | [PGRjoystick/rvc-fastapi](https://github.com/PGRjoystick/rvc-fastapi) | 2 | Python | 2024-07-15 | FastAPI 服务 |
| 24 | [moyue23/rvc-web-runtime](https://github.com/moyue23/rvc-web-runtime) | 2 | TypeScript | 2026-11-26 | 浏览器端 RVC |
| 25 | [Acelogic/Retrieval-based-Voice-Conversion-MLX](https://github.com/Acelogic/Retrieval-based-Voice-Conversion-MLX) | 32 | Python | 2026-03-05 | Apple Silicon 版 |

### 第三梯队（场景特定 / 参考价值有限）

| # | 仓库 | ★ | 语言 | 说明 |
|---|---|---|---|---|
| 26 | [InariNGT-Ofiicial/dsh-cover-pipeline](https://github.com/InariNGT-Ofiicial/dsh-cover-pipeline) | 29 | JS | DSH 插件形式 |
| 27 | [zzseki/LangBot_RVC_Music](https://github.com/zzseki/LangBot_RVC_Music) | 14 | Python | QQ 机器人插件 |
| 28 | [yeufonic/yeufonic](https://github.com/yeufonic/yeufonic) | 76 | Python | YuE2 前端 |
| 29 | [YellowPancake/AI-Magic-Music](https://github.com/YellowPancake/AI-Magic-Music) | 44 | TS | suno.ai + RVC |
| 30 | [logonod/spring-cloud-ai-music](https://github.com/logonod/spring-cloud-ai-music) | 80 | Java | Spring 微服务 |
| 31 | [yantianqi1/musicflow](https://github.com/yantianqi1/musicflow) | 38 | Python | SaaS 全链路 |
| 32 | [koharubiyori/smartSlicer](https://github.com/koharubiyori/smartSlicer) | 38 | TS | 素材采集切片 |
| 33 | [sstina/meloie](https://github.com/sstina/meloie) | 7 | Python | 实时 RVC |
| 34 | [Hina-Studio/voiceforge-ai](https://github.com/Hina-Studio/voiceforge-ai) | 5 | Dart | 跨平台三引擎 |
| 35 | [fdhxk/RVC-by-Android](https://github.com/fdhxk/RVC-by-Android) | 7 | Python | Android 离线 |
| 36 | [fdhxk/Android-RVC](https://github.com/fdhxk/Android-RVC) | 3 | Python | 同上 |
| 37 | [MercyForU/astrbot_plugin_rvc_cover](https://github.com/MercyForU/astrbot_plugin_rvc_cover) | 4 | Python | AstrBot 插件 |
| 38 | [dddqmmx/so-vits-svc-cover](https://github.com/dddqmmx/so-vits-svc-cover) | 5 | Java | so-vits 非 RVC |
| 39 | [JimmyToluene/svc-cover-pipeline](https://github.com/JimmyToluene/svc-cover-pipeline) | 3 | Python | so-vits 管线 |
| 40 | [simodai/SongTranslator](https://github.com/simodai/SongTranslator) | 5 | Jupyter | 翻译翻唱 |
| 41 | [Aurora-k-codezyy/AISing](https://github.com/Aurora-k-codezyy/AISing) | 3 | — | 妙唱桌面端 |
| 42 | [DanTangdwcyxgs/ai-singer-workbench](https://github.com/DanTangdwcyxgs/ai-singer-workbench) | 2 | Python | 训练+翻唱 |
| 43 | [yichen11818/feiyu-acappella](https://github.com/yichen11818/feiyu-acappella) | 2 | Python | B站音源→翻唱 |
| 44 | [ChronosAnanke666/cover-exe](https://github.com/ChronosAnanke666/cover-exe) | 2 | JS | 简易翻唱软件 |
| 45 | [coder-zhuzm/VCA-Studio](https://github.com/coder-zhuzm/VCA-Studio) | 2 | Python | 桌面工作台 |
| 46 | [lyq00177-arch/star-cover](https://github.com/lyq00177-arch/star-cover) | 9 | Python | 群星合唱 |
| 47 | [cayne97/Model-Workshop](https://github.com/cayne97/Model-Workshop) | 4 | — | 模型下载平台 |
| 48 | [funnydaisy/RVC-Desktop-2026](https://github.com/funnydaisy/RVC-Desktop---Retrieval-Voice-Conversion-2026) | 9 | — | 桌面版 |
| 49 | [ddddddeyrueuad/MUSIC-SKILL](https://github.com/ddddddeyrueuad/MUSIC-SKILL) | 4 | — | 音乐工具集 |
| 50 | [ExpertVagabond/ai-music-studio](https://github.com/ExpertVagabond/ai-music-studio) | 4 | Python | 本地音乐 CLI |

## 四、我这条链路的三个真实问题（对照后确认）

### 问题 1：混音时做了不该做的 peak 归一化

**我的代码**：
```python
peak = np.abs(merged).max()
if peak > 0:
    merged = merged / peak * 0.95   # ← 错
```

**ultimate-rvc**：`pydub.overlay()` 直接相加，**不做任何归一化**。

**后果**：人声峰值 0.3 被拉到 0.95，放大 3 倍（+10 dB），人声/伴奏比从 7 dB 变成 18 dB。

**正确做法**：直接相加，用 `gain`（dB）分别控制人声和伴奏，默认都是 0。

### 问题 2：按固定 20 秒硬切

**我的代码**：`CHUNK = 20 * 16000`，不管音乐在哪切。

**ultimate-rvc**：`librosa.effects.split(top_db=60)`，**只在静音处切**。

**后果**：硬切会切断音符/歌词，产生爆音；静音切不会。

### 问题 3：拼接时没保留原始时间轴

**我的代码**：`np.concatenate([o[1] for o in outs])`，直接首尾相接。

**ultimate-rvc**：`merge_audio()` 按 `intervals` 精确还原每个片段的位置，静音段补零，还补偿转换前后时长差异。

**后果**：我的拼接会累积时长偏差（15 段 × 每段几十 ms），导致人声和伴奏**逐渐错位**。

## 五、下一步

我不再给方案选项，直接说该做什么：

**改 `cover.py` 和转换脚本，三处对齐 ultimate-rvc：**

1. 混音：去掉 peak 归一化，改 pydub `overlay` + 增益（或 ffmpeg `amix normalize=0`）
2. 分段：用 `librosa.effects.split` 按静音切，替代固定 20 秒
3. 拼接：用 `merge_audio` 保留时间轴，替代 `concatenate`

这三处改完，音量失衡、边界爆音、时间错位会同时解决。

要我现在动手改吗？还是你想先看某个具体仓库的完整实现？