# 本机可跑语音方案调研（第二轮）

> 调研时间：2026-11-29
> 约束：**只用本机，云电脑只做训练**
> 目标：桌宠实时说话，RTF < 1（合成 1 秒音频耗时 < 1 秒）
> 本机：16 核 CPU / 27.8GB RAM / 无独立 GPU

---

## 一、实测数据汇总（关键结论）

| 方案 | RTF | 音质 | 本机可用性 | 结论 |
|---|---|---|---|---|
| **GPT-SoVITS (yin1) 裸跑 PyTorch** | **1.9-2.1** | ✅ whisper 完全正确 | ✅ **已装可用** | 基线，太慢 |
| **Genie-TTS (ONNX)** | **0.98-1.2** | 同 GPT-SoVITS | ⚠️ 需转换模型 | **✅ 最优候选** |
| ChatTTS EXE | **0.08** | MOS 4.5 | ❓ 非克隆音色 | 速度极快但不可控音色 |
| IndexTTS-2.5-MNN | **3.16** | 高 | ❌ 太慢 | 排除 |
| CosyVoice2-0.5B | ~1.0+ | 高 | ❓ 需下载模型 | 备选 |
| RVC (当前链路) | 快 | ❌ **听不清** | ✅ | **淘汰** |

**已实测排除：**
- **RVC**：whisper 转写幻觉（"字幕by索兰娅"），CV 0.28 远低于正常 0.5-1.5
- **IndexTTS**：RTF 3.16，比现在的 GPT-SoVITS 还慢

---

## 二、最优方案：Genie-TTS

### 为什么是它

| 优势 | 说明 |
|---|---|
| **直接复用本机已有模型** | yin1 的 `.pth` + `.ckpt` 可直接转 ONNX |
| **纯 CPU，无需 GPU** | 符合"只用本机"约束 |
| **运行时仅 ~200MB** | 不占内存（当前 torch 版本占数 GB） |
| **官方 FastAPI 服务** | 接口现成，可替换现有 `gptsovits_server.py` |
| **MIT 许可** | 商用无忧 |

### 关键数据（[官方仓库](https://github.com/High-Logic/Genie-TTS)）

| 特性 | GENIE | 官方 PyTorch | 官方 ONNX |
|---|---|---|---|
| **首次推理延迟** | **1.13s** | 1.35s | 3.57s |
| **运行时大小** | **~200MB** | ~数 GB | ~750MB |
| **模型大小** | **~230MB** | 相似 | ~750MB |

> 测试环境：i7-13620H，100 个日语句子（每句约 20 字）

### 社区实测（更接近我们的场景）

| 环境 | RTF |
|---|---|
| 天翼云 4 核 8G，纯 CPU | **0.98** |
| Hostinger 2 核 8G | **1.2** |
| **我们的 16 核 27.8G** | **预期 < 0.8** |

来源：[LINUX DO 讨论](https://linux.do/t/topic/1799778/27)

### 转换步骤（官方提供）

```python
import genie_tts as genie

genie.convert_to_onnx(
    torch_pth_path=r"yin1.pth",      # 已有
    torch_ckpt_path=r"yin1.ckpt",    # 已有
    output_dir=r".\onnx_model"
)
```

### 使用步骤

```python
import genie_tts as genie

genie.load_character(
    character_name="yin1",
    onnx_model_dir=r".\onnx_model",
    language="zh",
)
genie.set_reference_audio(
    character_name="yin1",
    audio_path="ref9s.wav",      # 已有
    audio_text="对应的文本",
)
genie.tts(character_name="yin1", text="...", save_path="out.wav")
```

### 限制

- 支持 GPT-SoVITS **V2 / V2ProPlus**（需确认 yin1 版本）
- 语言：中/英/日/韩
- 建议管理员模式运行（避免性能下降）

---

## 三、备选方案

### ChatTTS（速度最快，但音色不可控）

| 项 | 数据 |
|---|---|
| RTF | **0.08**（12.5 倍实时） |
| 模型大小 | 150MB |
| 显存 | 1.2GB |
| MOS | 4.5（有人耳难辨级别） |

**问题**：ChatTTS 是**预设音色库**（2000+ 音色打分），不支持"用我的录音克隆"。如果要清秋的音色，得从 2000 个音色里找最接近的。

**适用**：如果接受"不用清秋音色，只要好听的中文女声"

### CosyVoice2-0.5B

| 项 | 数据 |
|---|---|
| 模型 | 500M，~1.6GB |
| 运行 | CPU 或 GPU |
| 许可 | Apache 2.0 |
| 克隆 | 3-10 秒录音 |

**优势**：阿里开源，中文支持好，支持流式
**问题**：RTF 数据不明确，[Issue #755](https://github.com/QwenAudio/CosyVoice/issues/755) 提到流式首响 800ms+

### F5-TTS

官方称 <500ms 延迟，但**需要 GPU**。本机无独显，实测会慢很多。

---

## 四、非 TTS 路线：RVC 为什么失败

| RVC 问题 | 实测数据 |
|---|---|
| 0-50Hz 次声波噪声 | 39.6% → 加高通后 0.1% ✅ 已修 |
| 音节起伏 CV | **0.28**（正常 0.5-1.5） |
| f0 掉八度 | 122Hz vs 输入 306Hz |
| **whisper 转写** | **完全幻觉** |
| **索引与模型不匹配** | 索引 11-28，模型 11-29，特征空间错位 |

**根本原因**：RVC 是"音色转换"而非"语音合成"，它把内容特征和音色特征解耦再重组。当训练素材本身频谱异常（清秋素材 200-500Hz 占 85.2%），重组结果就会失真。

**结论**：RVC 适合"翻唱/变声"（输入是真人歌声），不适合"TTS 文字转语音"。

---

## 五、推荐行动顺序

| 阶段 | 方案 | 耗时 | 预期效果 |
|---|---|---|---|
| **1** | GPT-SoVITS (yin1) 裸跑，先听音色 | 5 分钟 | RTF 2.0，确认音色可接受 |
| **2** | 若音色可接受 → 转 Genie-TTS ONNX | 1-2 小时 | **RTF < 1，实时可用** |
| **3** | 若音色不满意 → 云端用清秋素材重训 GPT-SoVITS | 2-4 小时 | 清秋音色 + 实时 |
| 4 | 兜底：ChatTTS 选预设音色 | 1 小时 | RTF 0.08，但不是清秋 |

---

## 六、关键技术细节

### Genie-TTS 兼容性检查（要先做）

```powershell
# 检查 yin1 是 V2 还是 V2ProPlus
$py = 'E:\dafeiyu-pet\voice-server\refs\voice-models-yin1\yin1\env311\Scripts\python.exe'
& $py -c "import torch; ck=torch.load('yin1.ckpt',map_location='cpu'); print(ck.get('version', 'unknown'))"
```

- 如果是 V1 → Genie 不支持，需重训或换方案
- 如果是 V2 / V2ProPlus → 直接可转

### 目录结构

```
E:\dafeiyu-pet\voice-server\refs\voice-models-yin1\yin1\
├── models\
│   ├── yin1.pth       128.7 MB  ← 转换输入
│   ├── yin1.ckpt      148.1 MB  ← 转换输入
│   └── ref9s.wav        0.5 MB  ← 参考音频
└── env311\                     ← Python 3.11 + torch 2.6.0+cpu
```

---

## 七、引用链接

| 项目 | 链接 |
|---|---|
| Genie-TTS | https://github.com/High-Logic/Genie-TTS |
| Genie 中文文档 | https://raw.githubusercontent.com/High-Logic/Genie-TTS/master/README_zh.md |
| GPT-SoVITS 官方 | https://github.com/RVC-Boss/GPT-SoVITS |
| GPT-SoVITS RTF Issue | https://github.com/RVC-Boss/GPT-SoVITS/issues/2579 |
| ChatTTS | https://github.com/2noise/ChatTTS |
| ChatTTS 音色库 | https://github.com/6drf21e/ChatTTS_Speaker |
| CosyVoice | https://github.com/QwenAudio/CosyVoice |
| IndexTTS-MNN | https://pypi.org/project/index-tts-2.5-mnn/ |
| Genie 社区实测 | https://linux.do/t/topic/1799778/27 |
