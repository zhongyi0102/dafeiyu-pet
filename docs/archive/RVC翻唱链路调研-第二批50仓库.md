# RVC 翻唱链路 · 第二批 50 个 GitHub 实现

> 采集：2026-11-28 · 补充调研
> 上一批 50 个见 `RVC翻唱链路调研-50仓库.md`

## 一、本轮核心发现

**音质问题的根源不在混音链路，而在 RVC 引擎本身。**

频谱实测（同一段 18 秒人声）：

| 输入 | 低频 | **中频** | 高频 | peak | RMS |
|---|---|---|---|---|---|
| 原曲该段 | 91.9% | **7.9%** | 0.3% | 0.283 | -24.2 dB |
| RVC 官方参数 rms=1.0 | 97.4% | **2.3%** | 0.3% | 0.861 | -12.5 dB |
| RVC 我的参数 rms=0.25 | 95.6% | **3.0%** | 1.4% | 0.374 | -21.5 dB |
| 整曲干净转换 | 93.9% | **5.1%** | 1.0% | 0.442 | -21.0 dB |

**结论**：无论怎么调 `rms_mix` / `protect`，RVC 都会把中频压掉一半以上。这是模型结构性损失，链路层修不了。

我此前两次误判，这里纠正：
- ~~「二次转换导致失真」~~ → 实测二次转换前后频谱几乎一致（5.1% vs 5.5%）
- ~~「需要 loudnorm + alimiter」~~ → ultimate-rvc 官方混音根本不使用这两者

## 二、真正对症的项目：so-vits-svc

| 项 | 值 |
|---|---|
| 仓库 | [svc-develop-team/so-vits-svc](https://github.com/svc-develop-team/so-vits-svc) |
| 星标 | **28023 ★**（RVC 的 80 倍） |
| 分支 | `4.1-Stable` |
| 最近更新 | 2023-11 |
| License | **AGPL-3.0**（注意：传染性许可） |

### 关键差异

| | RVC | so-vits-svc |
|---|---|---|
| 设计目标 | **语音转换**（Speech） | **歌声转换**（Singing） |
| 声码器 | HiFiGAN（固定） | **NSF-HiFiGAN**（保留谐波） |
| 后处理 | 无 | **`modules/enhancer.py` 谐波增强器** |
| 中频保留 | 丢失 50%+ | 保留 |

### 核心实现：`modules/enhancer.py`

```python
class Enhancer:
    def __init__(self, enhancer_type, enhancer_ckpt, device=None):
        if enhancer_type == 'nsf-hifigan':
            self.enhancer = NsfHifiGAN(enhancer_ckpt, device=self.device)

    def enhance(self, audio, sample_rate, f0, hop_size,
                adaptive_key=0, silence_front=0):
        # 用 f0 音高曲线驱动 NSF-HiFiGAN 重建谐波
        # adaptive_key 支持变调，silence_front 处理前导静音
        ...
```

**它需要 f0 音高曲线**，而 RVC 推理时本来就会算 rmvpe 的 f0，所以可以直接复用。

## 三、第二批 50 个仓库清单

### A 类专业引擎（6 个）

| # | 仓库 | ★ | 语言 | 更新 | License | 说明 |
|---|---|---|---|---|---|---|
| 1 | [svc-develop-team/so-vits-svc](https://github.com/svc-develop-team/so-vits-svc) | 28023 | Python | 2023-11 | AGPL-3.0 | **★首选**：专为歌声设计，含 NSF-HiFiGAN 增强器 |
| 2 | [malihamza/singing-voice-studio](https://github.com/malihamza/singing-voice-studio) | 3 | Python | 2026-10 | GPL-3.0 | 本地歌声转换 + 训练 |
| 3 | [saeidfarzizadeh/AI-Singer-RVC](https://github.com/saeidfarzizadeh/AI-Singer-RVC) | 1 | Python | 2026-09 | none | 端到端歌声转换管线 |
| 4 | [nogyanaman/Voice-Cloner](https://github.com/nogyanaman/Voice-Cloner) | 1 | Python | 2025-11 | none | GPU 加速 RVC 工具箱 |
| 5 | [maxoperator/multi-voice-tts-rvc](https://github.com/maxoperator/multi-voice-tts-rvc) | 0 | Python | 2026-06 | none | 多语音 TTS+RVC 桌面程序 |
| 6 | [ColbyStarr/vocalbook](https://github.com/ColbyStarr/vocalbook) | 3 | Python | 2025-04 | none | 文本转高质量演唱 |

### B 类一键翻唱工具（12 个）

| # | 仓库 | ★ | 语言 | 更新 | License | 说明 |
|---|---|---|---|---|---|---|
| 7 | [DS-shenshen/dsh-song-cover-kit](https://github.com/DS-shenshen/dsh-song-cover-kit) | 0 | Python | 2026-11 | MIT | RVC + demucs + 混音，中文 |
| 8 | [ViviBeri/OneClick-AI-Cover](https://github.com/ViviBeri/OneClick-AI-Cover) | 0 | Python | 2026-11 | MIT | Windows 优先 |
| 9 | [stevenbakerb93-bot/rvc-cover-kit](https://github.com/stevenbakerb93-bot/rvc-cover-kit) | 1 | Python | 2026-11 | NOASSERTION | 分离+转换+混音 |
| 10 | [Alpharceus/project-orpheus](https://github.com/Alpharceus/project-orpheus) | 1 | Python | 2026-11 | MIT | Windows 本地音乐工作站 |
| 11 | [Eddycrack864/AI-Cover-Maker](https://github.com/Eddycrack864/AI-Cover-Maker) | 4 | Python | 2026-11 | MIT | Gradio 一键翻唱 |
| 12 | [mason369/AI-RVC](https://github.com/mason369/AI-RVC) | 63 | Python | 2026-11 | MIT | 中文一键翻唱 |
| 13 | [lilongzhan/song-cover](https://github.com/lilongzhan/song-cover) | 0 | Python | 2026-11 | none | QQ音乐解密→UVR→RVC |
| 14 | [LYnini752/local-voice-cover](https://github.com/LYnini752/local-voice-cover) | 0 | Python | 2026-11 | none | 参考音频驱动 |
| 15 | [code-sohail01/AI-Singing-Voice-Studio](https://github.com/code-sohail01/AI-Singing-Voice-Studio) | 0 | Python | 2026-11 | none | 分离+转换 |
| 16 | [Z-V-I/ai-cover](https://github.com/Z-V-I/ai-cover) | 0 | Python | 2026-10 | none | 在线 AI 翻唱 |
| 17 | [waterss45/ai-cover](https://github.com/waterss45/ai-cover) | 0 | Python | 2026-10 | none | Codex skill 形式 |
| 18 | [tignioj/RVC-AI-Cover-Service](https://github.com/tignioj/RVC-AI-Cover-Service) | 1 | Python | 2026-08 | none | AstrBot 后端服务 |

### C 类工作台 / GUI（10 个）

| # | 仓库 | ★ | 语言 | 更新 | License | 说明 |
|---|---|---|---|---|---|---|
| 19 | [xudongdai-ai/murphy-voice-studio](https://github.com/xudongdai-ai/murphy-voice-studio) | 0 | Python | 2026-10 | none | 本地 AI 演唱工作室 |
| 20 | [coder-zhuzm/VCA-Studio](https://github.com/coder-zhuzm/VCA-Studio) | 2 | Python | 2026-07 | none | 桌面级翻唱工作台 |
| 21 | [RoUchiha/voice-cover-studio](https://github.com/RoUchiha/voice-cover-studio) | 0 | Python | 2026-07 | none | 声音克隆+翻唱 |
| 22 | [hangedcat/Voice-Studio](https://github.com/hangedcat/Voice-Studio) | 0 | Python | 2026-10 | none | 歌声转换 |
| 23 | [vGuNfnxXLJ/AI-Audio-Voice-Conversion-Pipeline-System](https://github.com/vGuNfnxXLJ/AI-Audio-Voice-Conversion-Pipeline-System) | 0 | Python | 2026-04 | none | GUI 音频处理系统 |
| 24 | [SanjeetKotarya/VoiceClone](https://github.com/SanjeetKotarya/VoiceClone) | 0 | Python | 2025-08 | none | 浏览器端 |
| 25 | [kinetune/n8n-nodes-kinetune](https://github.com/kinetune/n8n-nodes-kinetune) | 0 | TypeScript | 2026-11 | none | n8n 节点 |
| 26 | [ouor/rvc-webgpu](https://github.com/ouor/rvc-webgpu) | 1 | TypeScript | 2026-11 | none | 浏览器 GPU 推理 |
| 27 | [dynamohum/YuE2gen-studio](https://github.com/dynamohum/YuE2gen-studio) | 9 | Python | 2026-09 | none | YuE2 翻唱前端 |
| 28 | [dcvizcayno/Music-Studio-Ver-0.1](https://github.com/dcvizcayno/Music-Studio-Ver-0.1) | 0 | TypeScript | 2026-10 | none | Apple Silicon YuE2 |

### D 类管线 / API（10 个）

| # | 仓库 | ★ | 语言 | 更新 | License | 说明 |
|---|---|---|---|---|---|---|
| 29 | [JarodMica/rvc-tts-pipeline](https://github.com/JarodMica/rvc-tts-pipeline) | 150 | Python | 2024-01 | none | TTS+RVC 管线 |
| 30 | [izaqyos/ai-voice-cover](https://github.com/izaqyos/ai-voice-cover) | 0 | Python | 2026-03 | none | 声音克隆管线 |
| 31 | [merenceleby/VoiceCoverAI](https://github.com/merenceleby/VoiceCoverAI) | 0 | Python | 2026-02 | none | 端到端转换 |
| 32 | [JKevinXu/ai-voice-cover-mvp](https://github.com/JKevinXu/ai-voice-cover-mvp) | 0 | Python | 2026-05 | none | 同意授权制 MVP |
| 33 | [JimmyToluene/svc-cover-pipeline](https://github.com/JimmyToluene/svc-cover-pipeline) | 3 | Python | 2026-07 | none | SynthV+so-vits |
| 34 | [WangPochard/ai-singing-svc](https://github.com/WangPochard/ai-singing-svc) | 0 | Jupyter | 2026-06 | none | so-vits 管线 |
| 35 | [thienphule-cyber/PolyCover-AI](https://github.com/thienphule-cyber/PolyCover-AI) | 0 | Python | 2026-09 | none | 多语言歌曲本地化 |
| 36 | [nekoNetrunner/myvoice-ai-singer-applio](https://github.com/nekoNetrunner/myvoice-ai-singer-applio) | 0 | Svelte | 2026-08 | none | Demucs + 前端 |
| 37 | [VitorPietrobom/covr](https://github.com/VitorPietrobom/covr) | 0 | — | 2026-03 | none | 自动化翻唱管线 |
| 38 | [metarya07/novel-reader-voice-engine](https://github.com/metarya07/novel-reader-voice-engine) | 0 | Python | 2026-09 | none | 情感 RVC 语音 |

### E 类工具 / 辅助（12 个）

| # | 仓库 | ★ | 语言 | 更新 | License | 说明 |
|---|---|---|---|---|---|---|
| 39 | [nullHawk/custom-RVC](https://github.com/nullHawk/custom-RVC) | 1 | Python | 2026-04 | none | 自定义训练+推理 |
| 40 | [tothepoweroftom/RVC-inference](https://github.com/tothepoweroftom/RVC-inference) | 0 | — | 2024-01 | none | 高性能推理 |
| 41 | [ZygoteCode/RvcWavAudioCompressor](https://github.com/ZygoteCode/RvcWavAudioCompressor) | 0 | C# | 2025-04 | none | WAV 压缩 |
| 42 | [shmizi/music-in-parts](https://github.com/shmizi/music-in-parts) | 0 | JavaScript | 2026-11 | none | 分轨工具 |
| 43 | [wongchunhoi9/reaper-inference-review](https://github.com/wongchunhoi9/reaper-inference-review) | 1 | Lua | 2026-11 | none | REAPER A/B 对比 |
| 44 | [shahyarmalik/Tagit](https://github.com/shahyarmalik/Tagit) | 0 | C++ | 2026-08 | none | 音乐元数据 |
| 45 | [WhiskeyCoder/Audiobook-Builder-Applio](https://github.com/WhiskeyCoder/Audiobook-Builder-Applio) | 0 | Python | 2025-08 | none | 有声书生成 |
| 46 | [NachaFromMars/ai-songwriter](https://github.com/NachaFromMars/ai-songwriter) | 1 | JavaScript | 2026-06 | none | Suno 生成 |
| 47 | [MahdeenSky/SoftVC-VITS-MusicSingerChanger](https://github.com/MahdeenSky/SoftVC-VITS-MusicSingerChanger) | 14 | Jupyter | 2023-04 | none | SoftVC 歌手替换 |
| 48 | [self-destruction/AiAutoCover](https://github.com/self-destruction/AiAutoCover) | 17 | Jupyter | 2024-03 | none | Colab 无 UI |
| 49 | [qianyi-duan2023/Sovits-AI-voice](https://github.com/qianyi-duan2023/Sovits-AI-voice-for-Lin-Manuel-Miranda) | 0 | — | 2023-05 | none | 特定角色模型 |
| 50 | [DJDeborah/ai-fundamental](https://github.com/DJDeborah/ai-fundamental) | 0 | Python | 2026-10 | none | Transformer 教学 |

## 四、两条可选路线

### 路线 A：继续用 RVC，接受中频损失

| 优点 | 代价 |
|---|---|
| 已有 1000 轮训练好的模型 | 中频丢 50%，听感偏闷 |
| 链路已修好（音量/对齐/分段） | 换素材也救不回来 |

### 路线 B：切 so-vits-svc

| 优点 | 代价 |
|---|---|
| 歌声专用，保留谐波 | **AGPL-3.0 传染性许可** |
| 28023★，生态成熟 | 需重训模型（4-12 小时） |
| 含 NSF-HiFiGAN 增强器 | 仓库 2023-11 后停更 |
| | 依赖比 RVC 更重 |

### 折中：保留 RVC，加 NSF-HiFiGAN 后处理

用 so-vits-svc 的 `enhancer.py` 给 RVC 输出做谐波增强。需要：
- `nsf_hifigan` 权重（约 60 MB）
- rmvpe 的 f0 曲线（RVC 推理时已算出）

这条路能保住现有模型，只补后处理。

## 五、我建议先验证什么

**不是继续找项目，而是先做一次 A/B 对比**：

1. 拿同一段 18 秒人声
2. 跑 RVC 原始输出
3. 跑 RVC + NSF-HiFiGAN 增强
4. 用频谱和耳朵同时判断中频是否回来了

如果增强有效 → 保留 RVC，加一层后处理
如果无效 → 只能换 so-vits-svc 重训

**要我直接做这个 A/B 验证吗？** 这比再翻 50 个仓库更能确定方向。
