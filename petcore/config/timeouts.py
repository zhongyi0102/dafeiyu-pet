# -*- coding: utf-8 -*-
"""timeouts.py — 全项目超时常量的唯一来源。

## 为什么要集中

审计发现超时字面量散落 20 种数值、50+ 处。它们其实**有清晰的语义分层**，
但散在各文件里看不出规律，想统一调整（比如「本机探测全部调快一倍」）
得改十几处、还容易漏。

集中后：
  - 语义显式（`PROBE_LOCAL` 比 `timeout=2` 更说明意图）
  - 调一处影响一类
  - 新增代码有参照，不会又写出 `timeout=17` 这种随手数

## 分层依据（实测）

| 层 | 时长 | 场景 | 为什么是这个量级 |
|---|---|---|---|
| 探测 | 1-3 秒 | 端口/服务是否活着 | 本机 TCP 握手 <10ms；超过 3 秒就是没起 |
| 短交互 | 10-20 秒 | 歌词搜索、余额查询、蓝牙 | 公网 API 正常 <2s，留 5-10 倍余量 |
| 常规请求 | 60-180 秒 | 聊天模型生成 | 长回复 + 推理模型可能几十秒 |
| 重合成 | 300-600 秒 | 语音合成（CPU 推理） | GPT-SoVITS CPU 约为音频时长 1.5 倍 |
| 长任务 | 900-1800 秒 | 翻唱全流程（分离+转换+混音） | 多阶段串行，单阶段已要几百秒 |

## 用法

    from petcore.timeouts import PROBE_LOCAL, CHAT_STREAM

    r = requests.get(url, timeout=PROBE_LOCAL)
    r = requests.post(url, json=body, timeout=CHAT_STREAM)

**不要**再写 `timeout=2` 这类裸数字。
"""

# ============================================================
# 第一层：本机探测（1-3 秒）
# 本机 TCP 握手 <10ms；超过这个时长说明服务根本没起，
# 继续等只是让用户多等。
# ============================================================

# 端口是否在监听（纯 socket connect）
PORT_CHECK = 1.0

# TCP 连通性探测（比 PORT_CHECK 略宽松，允许慢启动）
PROBE_TCP = 1.5

# 天气阻塞短刷新超时（秒）
WEATHER_BLOCKING = 4.0

# 本机 HTTP 健康检查（/health 之类）
PROBE_HTTP = 2.0

# 需要解析响应体的短探测
PROBE_HTTP_SHORT = 3.0

# 单次视觉模型可用性验证（发一张小图）
PROBE_VISION = 4.0

# 本机进程操作（停止服务/查命令行），Windows 上 taskkill 偶尔慢
PROC_STOP = 10.0

# 子进程短暂等待（communicate/wait，用于探测是否已退出）
PROC_SHORT = 2.0


# ============================================================
# 第二层：短交互（10-20 秒）
# 公网 API 正常 <2 秒，留 5-10 倍余量应对抖动。
# ============================================================

# 歌词搜索（多个源串行尝试，单个源的超时）
LYRICS_SEARCH = 12.0

# 歌词相关短请求（取详情/校验）
LYRICS_SHORT = 15.0

# 歌词兜底（允许更慢的源）
LYRICS_FALLBACK = 20.0

# 歌词整曲下载（要传几百 KB 到几 MB 的音频）
LYRICS_DOWNLOAD = 60.0

# 余额查询（第三方 API，通常很快）
BALANCE_QUERY = 15.0

# 蓝牙状态查询（走本地脚本，可能被系统拖慢）
BLUETOOTH_QUERY = 18.0

# 外部命令/脚本短执行（启动器之类）
EXTERNAL_SHORT = 15.0

# 网页正文拉取（Jina Reader / 轻量 HTML 正文清洗）
WEB_READER = 12.0


# ============================================================
# 第三层：常规模型请求（60-180 秒）
# ============================================================

# 聊天流式/非流式生成（默认）
CHAT_STREAM = 180.0

# 非流式一次性生成（要等全文）
CHAT_ONCE = 120.0

# 记忆抽取（后台批处理，可稍慢）
MEMORY_EXTRACT = 60.0

# 自省/反思（后台，不阻塞对话）
SELF_REFLECT = 60.0

# 主动搭话生成（用户没在等，可慢）
PROACTIVE_GEN = 60.0

# 看屏回复（用户在看「正在生成」，不能太久）
LOOK_REPLY = 120.0

# 看屏视觉识别（发图 + OCR）
LOOK_VISION = 60.0

# 天气查询
WEATHER = 15.0

# 聊天模型可用性探测（设置页「测试」，要等模型回一小段）
CHAT_PROBE = 40.0

# 主动搭话测试（设置页按钮，用户在看「正在调用模型」）
PROACTIVE_TEST = 45.0

# 睡眠整合（后台，可慢）
DREAM_GEN = 120.0


# ============================================================
# 第四层：语音重合成（300-600 秒）
# CPU 推理，耗时与文本长度正相关。
# ============================================================

# GPT-SoVITS 普通合成（CPU 约为音频时长 1.5 倍）
TTS_GPT = 300.0

# RVC 转换（人声 → 目标音色）
TTS_RVC = 120.0

# VoxCPM2 合成（很慢，一句话可能几分钟）
TTS_VOX = 600.0

# 语音服务启动等待（加载模型）
TTS_START_WAIT = 90

# 视觉模型探测（设置页「测试」）
VISION_TEST = 60


# ============================================================
# 第五层：长任务（900-1800 秒）
# 翻唱：人声分离 → 音高提取 → 转换 → 混音，多阶段串行。
# ============================================================

# 单个子阶段（分离/转换）
COVER_STAGE = 900.0

# 混音阶段（要读多个 wav 再写）
COVER_MIX = 1200.0

def _env_float(name, default):
    import os
    try:
        return float(os.environ.get(name) or default)
    except (TypeError, ValueError):
        return float(default)


# 整个翻唱流程的总上限（质量优先：放宽到可容纳 CPU 上 Seed-VC 整首歌；可用 DFY_COVER_TOTAL 覆盖）
COVER_TOTAL = _env_float("DFY_COVER_TOTAL", 7200.0)

# Seed-VC 慢但正常：超时按人声时长动态估算 max(COVER_STAGE, dur * 系数)，
# 超时不回退 RVC（质量优先）。可用环境变量 DFY_COVER_SEEDVC_PER_SEC 覆盖系数。
COVER_SEEDVC_PER_SEC = _env_float("DFY_COVER_SEEDVC_PER_SEC", 8.0)

# Seed-VC 子进程连续无任何输出视为真死锁的秒数（宽松，只抓死锁不抓慢）。
COVER_SEEDVC_IDLE = _env_float("DFY_COVER_SEEDVC_IDLE", 600.0)


def seedvc_timeout(dur_sec):
    """按人声时长估算 Seed-VC 超时秒数。"""
    try:
        d = max(0.0, float(dur_sec or 0.0))
    except (TypeError, ValueError):
        d = 0.0
    return max(COVER_STAGE, d * COVER_SEEDVC_PER_SEC)

# 终止子进程树/收尾读线程时的等待上限（秒）
COVER_KILL_WAIT = 10.0
