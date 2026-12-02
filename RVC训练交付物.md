# RVC 音色训练 · 交付物与续接说明

> 生成时间：2026-11-27 21:5x
> **更新时间：2026-11-28 01:1x —— 训练已完成并拉回本机**
> 用途：在新对话里从零继续训练，不用重走已经打通的环节。

---

## 一、一句话现状

**✅ 训练完成，模型已在本机并通过推理冒烟测试。**

| 项 | 值 |
|---|---|
| 训练轮次 | 200 epoch / 6600 步 |
| 训练时长 | 约 50 分钟（A10，GPU 利用率 92-99%） |
| 产出模型 | `E:\dafeiyu-pet\voice-server\models\rvc\qingqiu.pth`（52.7 MB） |
| 检索索引 | `...\models\rvc\indices\added_IVF837_Flat_nprobe_1_qingqiu_v2.index`（98.4 MB） |
| 模型规格 | sr=40k，f0=1，version=v2 |
| 冒烟测试 | 推理通过，输出 1.0s / 40kHz 音频，峰值 0.66 |

**还剩**：接入桌宠推理服务（改 `RVC_MODEL` 环境变量指向 qingqiu，见第十一节）。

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

### 8.1 本次实际踩到的坑（2026-11-28 训练实录）

| 问题 | 原因 | 对策（已验证） |
|---|---|---|
| hf-mirror 下载卡 0 字节 | 302 跳到 `cas-bridge.xethub.hf.co`，境内不通 | **改走魔搭数据集内网**，240MB/s，4 个底模 4 秒拉完 |
| 数据集 commit 报 429 | 单仓库每小时 200 次 commit 上限 | 打包成单个 tar.gz 再传，不要逐文件上传 |
| `ModuleNotFoundError: ffmpeg` | `infer/audio.py` 需要 Python 模块 | `pip install ffmpeg-python`（系统 `/usr/bin/ffmpeg` 已有） |
| `pyworld` 报 `No module named 'pkg_resources'` | setuptools 84 移除了该模块 | `pip install "setuptools<81"` |
| `No such file or directory: 'logs/qingqiu/preprocess.log'` | 预处理不自动建目录 | 先 `mkdir -p logs/qingqiu/{0_gt_wavs,1_16k_wavs,2a_f0,2b-f0nsf,3_feature768}` |
| `ImportError: cannot import name 'utils' from 'train'` | 循环导入 | 用 `python -m train.train`（不是 `python train/train.py`） |
| `FileNotFoundError: logs/qingqiu/config.json` | **`configs/v2/40k.json` 不存在**，webui 才会生成 | 手工生成 `config.json` + `filelist.txt`（见 8.2） |
| `ValueError: invalid literal for int(): 'qingqiu'` | filelist 第 5 列必须是整数说话人 ID | 写 `0`，不是名字 |
| `tensor a(17280) vs b(17200)` | 40k 用了 48k 的 `segment_size` | **40k 必须用 12800**，不是 17280 |
| `DataLoader worker killed by signal: Aborted` | `num_workers=4` 在容器里不稳 | 改 `num_workers=2`，并删掉 `persistent_workers` / `prefetch_factor` |
| `ValueError: persistent_workers requires num_workers > 0` | 改 0 又触发另一个限制 | 同上：2 + 去掉那两个参数 |
| `train_index.py` IndexError | 参数顺序是 `exp version outside_root n_cpu` | `python train/train_index.py qingqiu v2 "" 4` |
| `train_oneshot.py` 秒失败 | 内部写死 `-sr 4ok`（OCR 误读实为 40k）且底模取 48k | 直接调 `python -m train.train`，参数见 8.3 |

### 8.2 必须手工生成的两个文件

`logs/qingqiu/config.json` —— 40k v2 配置，关键值：

```json
{
  "train": { "segment_size": 12800, "batch_size": 4, "learning_rate": 1e-4 },
  "data": { "sampling_rate": 40000, "hop_length": 400, "n_mel_channels": 125 },
  "model": {
    "upsample_rates": [10, 10, 2, 2],
    "upsample_kernel_sizes": [16, 16, 4, 4],
    "gin_channels": 256, "spk_embed_dim": 109
  }
}
```

`logs/qingqiu/filelist.txt` —— 每行：

```
<0_gt_wavs/x.wav>|<3_feature768/x.npy>|<2a_f0/x.wav.npy>|<2b-f0nsf/x.wav.npy>|0|0
```

第 5 列 = 说话人 ID（整数），第 6 列 = 0。本次生成 257 行（266 段中 9 段音高全 0 被跳过）。

### 8.3 实际跑通的训练命令

```bash
cd /mnt/workspace/up/rvc/src
export PYTHONPATH=/mnt/workspace/up/rvc/src
export PYTORCH_CUDA_ALLOC_CONF=max_split_size_mb:256

python -m train.train -e qingqiu -sr 40k -f0 1 -bs 8 -g 0 -te 200 -se 10 \
  -pg assets/pretrained_v2/f0G40k.pth -pd assets/pretrained_v2/f0D40k.pth \
  -l 0 -c 0 -sw 1 -v v2
```

### 8.4 旧记录（本机 Windows 环境）

| 问题 | 原因 | 对策 |
|---|---|---|
| `WinError 1455 页面文件太小` | 并行进程耗尽内存 | 并行数改 1 |
| `fairseq` 装不上 | Python 3.12 不兼容 | 跳过，不影响训练 |
| 实例被自动关闭 | 空闲 1 小时 | 及时操作或重新启动（额度按实际使用扣） |

---

## 九、新对话里怎么开始

**训练已完成，不需要再跑。** 若日后要重训（换音色 / 调参）：

> 帮我继续跑 RVC 训练。数据集 zyyyya/rvc-qingqiu-pack，云端已有 /mnt/workspace/up/。
> 细节看 `E:\dafeiyu-pet\RVC训练交付物.md`，**重点看第八节「已知问题与对策」**，
> 里面所有坑都已踩过并有对策。

**接入桌宠**：

> 把 `voice-server\models\rvc\qingqiu.pth` 接进桌宠语音，改 `RVC_MODEL` 指向它。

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
