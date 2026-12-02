# RVC 音色训练 · 交付物与续接说明

> 生成时间：2026-11-27 21:5x
> 用途：在新对话里从零继续训练，不用重走已经打通的环节。

---

## 一、一句话现状

**上传通道已完全打通，云端素材已就位，只差「装依赖 → 预处理 → 训练 → 导出」四步。**

尚未开始训练。魔搭 GPU 实例已用掉约 1 小时（剩余约 7 小时）。

---

## 二、已打通的关键通道（不用重做）

### 1. 魔搭数据集（上传/下载中转）

| 项 | 值 |
|---|---|
| 仓库 | **`zyyyya/rvc-qingqiu-pack`** |
| 类型 | dataset（非公开） |
| Token | **`ms-984e5faa-20ff-4a7a-83d8-0e08dced7e0f`** |
| 落地页 | https://modelscope.cn/datasets/zyyyya/rvc-qingqiu-pack |
| 内容 | 255 个文件 / 75.7 MB（RVC 源码 + 16 分钟训练音频） |

**上传命令（本机）**：

```powershell
$py = 'E:\dafeiyu-pet\.venv\Scripts\python.exe'
& $py -c "from modelscope.hub.api import HubApi; HubApi().login('ms-984e5faa-20ff-4a7a-83d8-0e08dced7e0f'); print('ok')"

# 或直接用现成脚本
& $py -u 'E:\Caches\temp\upload_ds.py'
```

**云端下载命令**（关键：方法名是 `snapshot_download`，不是 `download_dataset`）：

```bash
python -c "from modelscope.hub.api import HubApi; HubApi().login('ms-984e5faa-20ff-4a7a-83d8-0e08dced7e0f'); from modelscope.hub.snapshot_download import snapshot_download; print(snapshot_download('zyyyya/rvc-qingqiu-pack', repo_type='dataset', local_dir='/mnt/workspace/up'))"
```

### 2. 云端读取终端输出的方法（重要技巧）

WebIDE 的终端是 **canvas 渲染**，`evaluate` 读不到文字。

**可靠做法**：把命令输出重定向到文件 → 点文件树打开 → 用 `evaluate` 读编辑器内容：

```javascript
(() => {
  const d = document.querySelectorAll('iframe')[0].contentDocument;
  const eds = d.querySelectorAll('.monaco-editor .view-lines');
  let out = [];
  for (const ed of eds) out.push(ed.innerText);
  return out.join('\n===\n').slice(-1500);
})()
```

### 3. 云端网络实测结论

| 地址 | 状态 | 说明 |
|---|---|---|
| **hf-mirror.com** | ✅ 200 | **可下载 RVC 底模** |
| **pip（阿里云镜像）** | ✅ 已配 | 能装依赖 |
| huggingface.co | ❌ 000 | — |
| **github.com / gitee.com / ghproxy.net / mirror.ghproxy.com** | ❌ **全 000** | **源码必须走数据集上传** |
| modelscope.cn | ✅ 302 | — |

---

## 三、云端环境实测

| 项 | 值 |
|---|---|
| 实例 | 魔搭免费 GPU（DSW-GPU） |
| **GPU** | **NVIDIA A10 / 24564 MiB（24GB）** |
| 驱动 | 580.178.04 |
| Python | **3.12.13** |
| **torch** | **2.13.0+cu130，`cuda.is_available() == True`** |
| 工作目录 | `/mnt/workspace`（持久化，1.0P 配额） |
| 剩余额度 | 约 **7 小时**（单次上限 8 小时） |

**注意**：实例空闲 1 小时会自动关闭。

---

## 四、云端现有素材

```
/mnt/workspace/up/
├── qingqiu_full.wav    76.9 MB   16 分 01.8 秒，单声道 40kHz
├── README.md
└── rvc/                            RVC 源码（含 train/ infer/ assets/ configs/ i18n/）
    └── src/
        ├── train_oneshot.py        一键训练脚本（已写好）
        ├── export_model.py         导出脚本（已写好）
        └── ...
```

### 音频质量（已实测）

| 项 | 值 | 判断 |
|---|---|---|
| 时长 | 16 分 01.8 秒 | ✅ 超过 10 分钟要求 1.6 倍 |
| 信噪比 | **62.5 dB** | ✅ 远超 35 dB 优秀线 |
| 停顿处底噪 | −74.5 dB | ✅ 接近数字静音 |
| 背景音乐 | **无** | ✅ 纯人声 |

---

## 五、接下来要做的四步

### 第 1 步：补底模（云端自取，不用上传）

```bash
cd /mnt/workspace/up/rvc/src
mkdir -p assets/pretrained_v2

# 从 hf-mirror 下载（实测可达）
for f in f0G40k.pth f0D40k.pth; do
  curl -L -o "assets/pretrained_v2/$f" \
    "https://hf-mirror.com/lj1995/VoiceConversionWebUI/resolve/main/pretrained_v2/$f"
done

# 验证
ls -lh assets/pretrained_v2/
```

还应补 `assets/hubert_base`（HuBERT 特征提取用）和 `assets/rmvpe/rmvpe.pt`：

```bash
curl -L -o assets/hubert_base/pytorch_model.bin \
  "https://hf-mirror.com/lj1995/VoiceConversionWebUI/resolve/main/hubert_base.pt"
# 注意：hubert_base.pt 是单文件，需按 infer/hubert.py 的要求放对位置
```

**如果 hf-mirror 路径不对**，备用方案：把本机已下好的底模上传到数据集（本机路径见第七节）。

### 第 2 步：装依赖

```bash
cd /mnt/workspace/up/rvc/src
pip install -r requirements.txt 2>&1 | tail -20
```

**关键点**：
- `fairseq` 大概率装不上（Python 3.12 不兼容），**直接跳过**，训练代码不依赖它
- torch 已有（2.13.0+cu130），**不要重装**
- 验证：`python -c "import torch; print(torch.cuda.is_available())"` 必须 True

### 第 3 步：预处理（切分 + 音高 + HuBERT）

```bash
cd /mnt/workspace/up/rvc/src
export PYTHONPATH=/mnt/workspace/up/rvc/src

# 3a. 切分
python train/dataset/slicer2.py /mnt/workspace/up/qingqiu_full.wav \
  --out /mnt/workspace/up/sliced --min_length 3000 --max_sil_kept 500

# 3b. 预处理（单进程，避免 OOM）
python -m train.preprocess /mnt/workspace/up/sliced 40000 1 "logs/qingqiu" True 3.7

# 3c. 音高（rmvpe, cpu）
python train/dataset/extract_f0.py cpu "logs/qingqiu" 1 rmvpe

# 3d. HuBERT 特征
python train/dataset/extract_hubert_feature.py cpu 1 0 "logs/qingqiu" v2 False
```

**已在本机验证过的坑**：
- **必须用 `-m train.preprocess`**，直接 `python train/preprocess.py` 会循环导入报错
- **必须加 `PYTHONPATH`**，否则 `ModuleNotFoundError: i18n`
- **并行数用 1**，8 个并行会 `WinError 1455`（内存耗尽）

**预期产出**（本机跑过，数据量相同）：
- 切分：222 段
- 预处理：266 个有效片段（成功 266 / 失败 0），耗时约 16 秒
- 音高：257 个 `.npy`，耗时约 171 秒
- HuBERT：266 个 768 维 `.npy`，耗时约 158 秒

### 第 4 步：训练 + 导出

```bash
cd /mnt/workspace/up/rvc/src

# 先试跑确认无误
python train_oneshot.py --exp qingqiu --dry-run

# 正式训练（A10 24GB 可用 batch 8-12）
python train_oneshot.py --exp qingqiu --epochs 200 --batch 8

# 导出
python export_model.py --exp qingqiu
```

**耗时预估**（A10 / 266 段 / 16 分钟素材）：约 **40-70 分钟**。

**产出**：
```
assets/weights/qingqiu.pth     ← 下载这个
assets/indices/*.index         ← 有就一起
```

---

## 六、训练完成后：拷回本机

### 上传回数据集（云端）

```bash
python -c "
from modelscope.hub.api import HubApi
HubApi().login('ms-984e5faa-20ff-4a7a-83d8-0e08dced7e0f')
api = HubApi()
api.upload_file(
    path_or_fileobj='/mnt/workspace/up/rvc/src/assets/weights/qingqiu.pth',
    path_in_repo='output/qingqiu.pth',
    repo_id='zyyyya/rvc-qingqiu-pack',
    repo_type='dataset',
)
"
```

### 下载到本机

```powershell
$py = 'E:\dafeiyu-pet\.venv\Scripts\python.exe'
& $py -c "from modelscope.hub.api import HubApi; HubApi().login('ms-984e5faa-20ff-4a7a-83d8-0e08dced7e0f'); from modelscope.hub.snapshot_download import snapshot_download; print(snapshot_download('zyyyya/rvc-qingqiu-pack', repo_type='dataset', allow_patterns=['output/*'], local_dir='E:\\dafeiyu-pet\\voice-models'))"
```

### 放到桌宠能读的位置

```
E:\dafeiyu-pet\voice-server\models\rvc\qingqiu.pth
```

---

## 七、本机交付物清单

| 路径 | 大小 | 用途 |
|---|---|---|
| `E:\dafeiyu-pet\rvc-train-qingqiu.zip` | **374.3 MB** | 完整训练包（源码 + 数据集 + 底模 + 脚本 + 说明） |
| `E:\Caches\temp\ds-upload\` | **75.7 MB** | 已上传的精简版（源码 + 音频） |
| `E:\Caches\temp\ds-upload\qingqiu_full.wav` | 73.4 MB | 训练音频（16 分钟） |
| `E:\Caches\temp\ds-upload\rvc\src\` | 2.3 MB | RVC 源码 + 两个脚本 |
| `E:\Caches\temp\upload_ds.py` | — | 上传脚本（改参数可复用） |

### 本机已备好的底模（云端下不动时可上传这些）

```
E:\dafeiyu-pet\voice-server\src\rvc-src\assets\pretrained_v2\
    f0G40k.pth   69.7 MB
    f0D40k.pth  136.3 MB
E:\dafeiyu-pet\voice-server\src\rvc-src\assets\hubert_base\
    pytorch_model.bin  180.4 MB
E:\dafeiyu-pet\voice-server\src\rvc-src\assets\rmvpe\
    rmvpe.pt     172.8 MB
```

### 本机已预处理好的完整数据集（备选，可直接上传）

```
E:\Caches\temp\rvc-training-pack\rvc-src\logs\qingqiu\
    0_gt_wavs\      266 个 40k 音频
    1_16k_wavs\     266 个 16k 音频
    2a_f0\          257 个音高特征
    3_feature768\   266 个 HuBERT 特征
```

**如果云端预处理出问题**，把这四个目录传上去，可直接跳到训练。

---

## 八、已知问题与对策

| 问题 | 原因 | 对策 |
|---|---|---|
| `ImportError: cannot import name 'utils' from partially initialized module 'train'` | `train/` 目录与 `train/train.py` 同名冲突 | 用 `python -m train.preprocess` |
| `ModuleNotFoundError: No module named 'i18n'` | `sys.path` 没含项目根 | `export PYTHONPATH=<项目根>` |
| `WinError 1455 页面文件太小` | 并行进程耗尽内存 | 并行数改 1 |
| `fairseq` 装不上 | Python 3.12 不兼容 | 跳过，不影响训练 |
| hf-mirror 下不来底模 | 路径或镜像问题 | 用第七节的本机底模上传 |
| 实例被自动关闭 | 空闲 1 小时 | 及时操作或重新启动（额度按实际使用扣） |

---

## 九、新对话里怎么开始

**最简单的一句**：

> 我要在魔搭 GPU 实例上训练 RVC 音色模型，素材已经传到数据集 `zyyyya/rvc-qingqiu-pack`，
> Token 是 `ms-984e5faa-20ff-4a7a-83d8-0e08dced7e0f`，实例已经启动。
> 按 `E:\dafeiyu-pet\docs\RVC训练交付物.md` 里的步骤继续，从「补底模」开始。

**或者更直接**：

> 帮我继续跑 RVC 训练。数据集 zyyyya/rvc-qingqiu-pack，云端已有 /mnt/workspace/up/，
> 接着装依赖、预处理、训练、导出。细节看 E:\dafeiyu-pet\docs\RVC训练交付物.md

---

## 十、本机推理性能预告（训练前就该知道）

本机实测（AMD Radeon 780M 核显，CPU 推理）：

| 输入音频 | 推理耗时 | 实时率 |
|---|---|---|
| 1.0 秒 | 8.88 秒 | 8.9× |
| 2.0 秒 | **5.89 秒** | **2.95×** |

**含义**：一句 2 秒的话，本机要等约 6 秒才出声。训练完听到效果如果觉得太慢，需要另想办法（买 N 卡 / 保持云上推理 / 改用更快的模型）。

---

## 十一、本机 RVC 环境（若要在本机跑推理）

| 项 | 值 |
|---|---|
| 环境 | `E:\dafeiyu-pet\voice-server\engines\rvc311\Scripts\python.exe` |
| Python | 3.11.9 |
| torch | **2.14.1+cpu**（无 CUDA） |
| 依赖 | librosa / soundfile / faiss / fastapi / uvicorn 齐全，无 fairseq |
| 服务端 | `E:\dafeiyu-pet\voice-server\tools\rvc_server.py`（端口 9880） |
| 模型目录 | `E:\dafeiyu-pet\voice-server\models\rvc\`（现有 `xiaoxiao.pth`） |
| 启动方式 | 改 `RVC_MODEL` 环境变量指向新模型，再跑 `rvc_server.py` |
