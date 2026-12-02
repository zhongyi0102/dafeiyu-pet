# RVC 语音质量问题 · GitHub 50 项目调研

> 调研时间：2026-11-29
> 目的：解决桌宠 RVC 链路「说了一段但听不清」的问题
> 已定位的三层根因：
> 1. **0-50Hz 次声波噪声占 39.6%**（官方会滤除 <50Hz，我们没做）
> 2. **音节起伏 CV = 0.24**（正常 0.5-1.5，声音糊成一片）
> 3. **`index_rate=0.0`**（特征检索完全关闭，无法还原细节）

---

## 一、RVC 本体与官方更新（最直接）

| # | 项目 | 关键点 | 与本问题的关系 |
|---|---|---|---|
| 1 | [RVC-Project/Retrieval-based-Voice-Conversion-WebUI](https://github.com/RVC-Project/Retrieval-based-Voice-Conversion-WebUI) | 官方仓库 | 基准 |
| 2 | [官方 1.1.230416 Changelog](https://newreleases.io/project/github/RVC-Project/Retrieval-based-Voice-Conversion-WebUI/release/1.1.230416) | **「训练推理均对 <50Hz 的频段进行滤波过滤」** | ✅ **直接命中根因 1** |
| 3 | [官方 2.0.230528 Changelog](https://newreleases.io/project/github/RVC-Project/Retrieval-based-Voice-Conversion-WebUI/release/2.0.230528) | 特征检索增加时序维度、pre-kmeans、PCAR 降维 | 检索机制演进，说明 index 很重要 |
| 4 | [官方 2.3.260718 Changelog](https://newreleases.io/project/github/RVC-Project/Retrieval-based-Voice-Conversion-WebUI/release/2.3.260718) | 环境修复、编码问题 | 依赖维护 |
| 5 | [官方 Changelog_EN](https://github.com/davidhefan/Retrieval-based-Voice-Conversion-WebUI/blob/main/Changelog_EN.md) | pyworld 最低音高 80→50Hz | 低频处理细节 |
| 6 | [官方 Data Preprocessing 文档](https://deepwiki.com/RVC-Project/Retrieval-based-Voice-Conversion-WebUI/4.1-data-preprocessing) | 预处理流程含高通滤波 | **实现参考** |
| 7 | [RVC 官方文档站 context7](https://context7.com/rvc-project/retrieval-based-voice-conversion) | CLI 参数完整说明 | 参数含义 |
| 8 | [模型采样率配置 v1/v2](https://opendeep.wiki/RVC-Project/Retrieval-based-Voice-Conversion-WebUI/configuration-sample-rate-configs) | latent 帧率固定 100 帧/秒 | 理解 40k/48k 差异 |
| 9 | [音高提取算法报告](https://zread.ai/RVC-Project/Retrieval-based-Voice-Conversion/9-pitch-extraction-algorithms) | **f0_min=50Hz, f0_max=1100Hz 硬编码，无法配置** | 音高范围限制 |
| 10 | [RVC 中文 README（韩/法镜像）](https://raw.githubusercontent.com/CaoMeiYouRen/Retrieval-based-Voice-Conversion-WebUI/refs/heads/main/docs/README.ko.han.md) | 多语言文档 | 备查 |

---

## 二、RVC 推理实现（服务器/API 层）

| # | 项目 | 关键点 | 与本问题的关系 |
|---|---|---|---|
| 11 | [arot-devs/RVC-inference-a](https://github.com/arot-devs/RVC-inference-a) | 高性能 RVC 推理，支持多实例，内存/性能优化 | **多实例避免崩溃** |
| 12 | [BVX99/RVC_V2](https://github.com/BVX99/RVC_V2) | HTTP 请求驱动的 RVC，含 index 接口 | **服务器架构参考** |
| 13 | [daswer123/rvc-python](https://github.com/daswer123/rvc-python) | pip 可装的 RVC Python 封装 | **参数暴露完整** |
| 14 | [rvc-inferpy (PyPI)](https://pypi.org/project/rvc-inferpy/0.5.4/) | 参数说明清晰 | 参数语义 |
| 15 | [rei-koshka/rvc-api-docker](https://github.com/rei-koshka/rvc-api-docker) | Docker 化 RVC API | 部署隔离 |
| 16 | [RvcPyInfer (PyPI)](https://pypi.org/project/RvcPyInfer/0.1.0/) | **ONNX 推理**，支持 CPU/CUDA/DirectML/OpenVINO，兼容 .index | **绕开 torch 崩溃** |
| 17 | [tts-with-rvc-onnx](https://pypi.org/project/tts-with-rvc-onnx/0.1.10/) | TTS+RVC ONNX 一体化 | 端到端方案 |
| 18 | [w-okada/voice-changer](https://github.com/w-okada/voice-changer) | 21,336★，实时变声 | **参数实践最多** |
| 19 | [w-okada Pitch Extraction 文档](https://deepwiki.com/w-okada/voice-changer/4.3-pitch-extraction) | 音高提取子系统设计 | 算法选择 |
| 20 | [Mandeep2731/voice-changer-deiteris](https://github.com/Mandeep2731/voice-changer-deiteris) | 实时变声 fork | 部署经验 |

---

## 三、参数与音质调优（核心）

| # | 项目 | 关键点 | 与本问题的关系 |
|---|---|---|---|
| 21 | [CrispStrobe/CrispASR 分析](https://github.com/CrispStrobe/CrispASR/commit/2a16e177abedc9fe4b1d7) | **`protect` 默认 0.33，用于混合 index 前特征** | ✅ **protect 机制原理解释** |
| 22 | [LaynzID12 RVC_V2_Huggingface app.py](https://huggingface.co/spaces/LaynzID12/RVC_V2_Huggingface_Version/blame/ad2a21b6fa) | **「保护清辅音和呼吸声，防止电音撕裂，拉满 0.5」** | ✅ **protect 调参依据** |
| 23 | [helios0l/RVC_HF app.py](https://huggingface.co/spaces/helios0l/RVC_HF/blob/83ae2d2ee5ab) | index_rate 默认值与 UI 绑定 | 参数默认值 |
| 24 | [smjain/Advanced-RVC-Inference](https://huggingface.co/spaces/smjain/Advanced-RVC-Inference/blob/9db8a10/infer.py) | `vc.pipeline()` 完整调用 | **调用链参考** |
| 25 | [混音教学第六课 · RVC 全界面详解](https://gitcode.csdn.net/69e4a0f50a2f6a37c5a0dc9c.html) | 破音、电音、沙哑全解析 | **故障映射表** |
| 26 | [RVC 语音抖动抑制 · 共振峰平滑](https://blog.csdn.net/weixin_30820933/article/details/158529980) | 共振峰平滑、基频后处理 | ✅ **抖动/糊声对策** |
| 27 | [RVC 进阶用法 · 响度归一化](https://blog.csdn.net/weixin_36427956/article/details/158552865) | **「训练音频音量必须一致」** | ✅ **根因：素材响度不一致** |
| 28 | [RVC V2 训练优化问答](https://ask.csdn.net/questions/8366571) | 数据质量、过拟合、高低频丢失 | 问题清单 |
| 29 | [官方 wiki 对照实验](https://github.com/RVC-Project/Retrieval-based-Voice-Conversion-WebUI/wiki/对照实验) | 参数对照实验记录 | 实验方法 |

---

## 四、TTS → RVC 流水线（我们的链路形态）

| # | 项目 | 关键点 | 与本问题的关系 |
|---|---|---|---|
| 30 | [MarkMLCode/rvc-tts-pipeline](https://github.com/MarkMLCode/rvc-tts-pipeline) | **140★，TTS 用 RVC 提升音质和克隆** | ✅ **完全同构的链路** |
| 31 | [diodiogod/tts-audio-suite](https://github.com/diodiogod/tts-audio-suite) | ComfyUI 集成 RVC/Chatterbox/F5-TTS | 多引擎编排 |
| 32 | [TTS-Audio-Suite v4.2.0 发布说明](https://newreleases.io/project/github/diodiogod/TTS-Audio-Suite/release/v4.2.0) | RVC 音色转换 + 人声分离 | 功能边界 |
| 33 | [yash2code/tts-audio-suite](https://github.com/yash2code/tts-audio-suite) | 多语言高质量 TTS+VC 节点 | UI 参考 |
| 34 | [TTS-Audio-Suite RVC 集成总结](https://github.com/diodiogod/tts-audio-suite/blob/97a105b/docs/RVC/RVC_INTEGRATION_SUMMARY.md) | RVC 集成实现细节 | **集成模式** |
| 35 | [JarodMica/audiobook_maker](https://relatedrepos.com/gh/JarodMica/audiobook_maker) | 有声书制作，TTS+RVC | 长文本场景 |

---

## 五、音频后处理与增强（修频谱用）

| # | 项目 | 关键点 | 与本问题的关系 |
|---|---|---|---|
| 36 | [haoheliu/voicefixer](https://packages.ecosyste.ms/registries/pypi.org/packages/voicefixer) | **修复退化语音**（去噪/去混响/超分） | ✅ **直接对症** |
| 37 | [slhck/ffmpeg-normalize](https://github.com/slhck/ffmpeg-normalize) | EBU R128 响度归一化，两遍法 | ✅ **素材响度统一** |
| 38 | [MrMcEpic/voice-dataset-prep](https://github.com/MrMcEpic/voice-dataset-prep) | **「用 LUFS 而非峰值归一化」**，分层筛选 | ✅ **训练素材预处理** |
| 39 | [loudness (PyPI)](https://simple-repository.app.cern.ch/project/loudness) | C++ 底层，ITU-R BS.1770 标准 | 精确响度 |
| 40 | [lum3on/ComfyUI_AudioTools](https://raw.githubusercontent.com/lum3on/ComfyUI_AudioTools/main/README.md) | 音频标准化/声道处理节点 | 格式统一 |
| 41 | [fft-channel-vocoder](https://pypi.org/project/fft-channel-vocoder/1.0.0/) | **FFT 谱包络传递，提取共振峰** | ✅ **音色迁移参考** |
| 42 | [audio-super-resolution (PyPI)](https://pypi.org/project/audio-super-resolution/0.1.1/) | 音频超分/带宽扩展 | 高频补全 |
| 43 | [TigreGotico/audiosronnx](https://github.com/TigreGotico/audiosronnx) | 纯 ONNX 多引擎音频超分 | 无 torch 依赖 |
| 44 | [Audio-WestlakeU/NBSS](https://repos.ecosyste.ms/hosts/GitHub/topics/dereverberation) | 去混响（NBC & SpatialNet） | 若素材有混响 |
| 45 | [Seed-Enh (Interspeech 2026)](https://www.isca-archive.org/interspeech_2026/shang26_interspeech.pdf) | 解耦语义与音色的生成式增强 | 前沿参考 |

---

## 六、素材准备与数据集

| # | 项目 | 关键点 | 与本问题的关系 |
|---|---|---|---|
| 46 | [likw99/voice-cloning-create-dataset](https://github.com/likw99/voice-cloning-create-dataset) | 从 YouTube 制作 RVC v2 数据集 | 素材流程 |
| 47 | [mason369/AI-RVC](https://github.com/mason369/AI-RVC) | 一键翻唱，含分离/去混响 | **中文路径已验收** |

---

## 七、其他语音克隆/转换方案（备选路线）

| # | 项目 | 关键点 | 与本问题的关系 |
|---|---|---|---|
| 48 | [ASLP-lab/MeanVC](https://huggingface.co/ASLP-lab/MeanVC/blob/main/README.md) | Apache-2.0，流式零样本 VC，单步生成 | **替代 RVC 的候选** |
| 49 | [LAION-AI/chatterbox-voice-conversion](https://github.com/LAION-AI/chatterbox-voice-conversion) | **expressive best-of-N，用 SIDON + reward 排序** | ✅ **质量评估思路** |
| 50 | [HQ-SVC (AAAI)](https://ojs.aaai.org/index.php/AAAI/article/view/40249/44210) | 低资源高质量零样本歌声转换 | 唱的部分参考 |

---

## 八、结论：按优先级排序的行动清单

### P0 · 立即修（已定位，有明确依据）

| 项 | 依据 | 改动 |
|---|---|---|
| **1. 加 40-50Hz 高通滤波** | 官方 #2 Changelog | `rvc_server.py` 输出前加 `butter(4, 45, 'highpass')` |
| **2. `index_rate` 0.0 → 0.75** | #21/#22 说明 index 是核心 | `vc_single(..., 0.75, 0, ...)` |
| **3. `rms_mix_rate` 0.25 → 1.0** | #26 抖动抑制 | `vc_single(..., ..., 1.0, ...)` |
| **4. `protect` 0.33 → 0.5** | #22 原文「拉满 0.5」保护清辅音 | `vc_single(..., 0.5)` |

### P1 · 短期优化

| 项 | 依据 | 作用 |
|---|---|---|
| 5. 用新 v2 索引替代旧索引 | #3 时序维度改进 | 检索质量 |
| 6. 换 `rmvpe` 之外试 `harvest` | #9 算法差异 | 音高稳定性 |
| 7. 训练素材做 LUFS 归一化 | #37/#38 | 响度一致性 |
| 8. 单进程单次推理（子进程隔离） | 本次崩溃复现 | 避免 0xC0000005 |

### P2 · 中期（若 P0/P1 不足）

| 项 | 依据 | 作用 |
|---|---|---|
| 9. voicefixer 后处理 | #36 | 去噪/去混响/超分 |
| 10. 换 ONNX 推理（RvcPyInfer） | #16 | 摆脱 torch 崩溃 + 提速 |
| 11. 多实例推理服务 | #11 | 并发稳定 |
| 12. 谱包络传递（fft-channel-vocoder） | #41 | 音色迁移精细控制 |

### P3 · 备选路线（若 RVC 始终不达标）

| 项 | 依据 | 说明 |
|---|---|---|
| 13. MeanVC 流式零样本 | #48 | 单步生成，延迟低 |
| 14. chatterbox best-of-N | #49 | 生成多个候选再排序 |

---

## 九、最有价值的 5 个项目

| 排名 | 项目 | 理由 |
|---|---|---|
| 1 | 官方 Changelog #2 | **直接给出 <50Hz 滤波这一缺失步骤** |
| 2 | MarkMLCode/rvc-tts-pipeline #30 | 与我们完全同构的 TTS→RVC 链路 |
| 3 | #22 protect=0.5 说明 | 明确参数依据 |
| 4 | MrMcEpic/voice-dataset-prep #38 | LUFS 归一化，修根因 |
| 5 | RvcPyInfer #16 | ONNX 路线，彻底绕开崩溃 |
