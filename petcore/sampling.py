# -*- coding: utf-8 -*-
"""sampling.py — 采样参数去退化

解决的问题
----------
LLM 默认采样容易产生「AI 腔」：重复用词、套话、过于工整。
参考 N.E.K.O 项目（GitHub 3.1k star）的做法，它在采样层加了几种去退化手段：
  Dynamic Temperature / DRY / XTC / Min-P

我们只取**兼容性最好、收益最明确**的两个：

  1. repetition_penalty  重复惩罚 —— 直接压制复读
  2. min_p               最小概率截断 —— 比 top_p 更保留长尾多样性

设计原则
--------
**只报服务商支持的参数，不硬塞。**

不同服务商对未知参数的处理不同：
  - OpenAI 官方：忽略未知字段（安全）
  - 部分自建网关：直接 400 报错（会炸）

所以这里只生成「保守参数集」，由调用方决定是否启用，
并且首次被拒（400/422）后自动降级为不带这些参数。

纯函数，不依赖 Qt / 网络 / 配置。
"""

import logging

_log = logging.getLogger(__name__)

# ── 默认值 ──────────────────────────────────────────────────────────
# repetition_penalty：1.0 = 不惩罚。中文创作 1.05~1.15 比较自然，
# 太高（>1.3）会让模型刻意回避常用字，反而别扭。
DEFAULT_REPETITION_PENALTY = 1.08

# min_p：低于「最高概率 token 的 min_p 倍」直接截断。
# 0.05 保留足够长尾，又砍掉明显不可能的 token。
DEFAULT_MIN_P = 0.05

# 环境变量开关：默认关闭，由用户/配置显式开启
# （首次上线不改变现有行为，避免一上来就炸）
ENV_ENABLE = "DFY_SAMPLING_DEGEN"


def is_enabled(cfg=None):
    """是否启用去退化参数。

    优先级：
      1. 显式传入的 cfg（dict）里的 sampling_degen 键
      2. 环境变量 DFY_SAMPLING_DEGEN（"1"/"true"/"on"）
      3. 默认 False（不改现有行为）
    """
    if isinstance(cfg, dict):
        v = cfg.get("sampling_degen")
        if v is not None:
            return bool(v)
    import os
    v = (os.environ.get(ENV_ENABLE) or "").strip().lower()
    return v in ("1", "true", "on", "yes")


def build(cfg=None, repetition_penalty=None, min_p=None):
    """构造去退化参数集。

    返回 dict，可能为空（未启用时）。
    调用方把这个 dict 直接 update 进 payload。

    cfg 可以是 chat 配置 dict（读 sampling_degen 开关）。
    """
    if not is_enabled(cfg):
        return {}
    out = {}
    rp = DEFAULT_REPETITION_PENALTY if repetition_penalty is None else repetition_penalty
    mp = DEFAULT_MIN_P if min_p is None else min_p
    try:
        rp = float(rp)
        if 1.0 < rp <= 2.0:          # 只接受合理区间，越界就不传
            out["repetition_penalty"] = rp
    except Exception:
        pass
    try:
        mp = float(mp)
        if 0.0 < mp < 1.0:
            out["min_p"] = mp
    except Exception:
        pass
    return out


def should_retry_without(status_code):
    """服务商拒绝这些参数时，是否该降级重试。

    400 Bad Request / 422 Unprocessable —— 通常是「不认识这个字段」。
    401/403 是鉴权问题，降级没用。
    429/5xx 是临时故障，也不该归咎于参数。
    """
    return status_code in (400, 422)


def describe():
    """一行说明，给日志用。"""
    return ("repetition_penalty=%.2f min_p=%.2f"
            % (DEFAULT_REPETITION_PENALTY, DEFAULT_MIN_P))
