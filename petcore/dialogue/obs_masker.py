# -*- coding: utf-8 -*-
"""obs_masker.py — Epoch 滞后观察遮蔽（零 Qt）。

策略：
  - 最近 K=2 轮（keep_recent_turns=2）完全保留原文；
  - 更早轮次中的冗长工具输出折叠为单行锚点 `[tool:<name> -> <summary>]`；
  - 仅在 Epoch 边界（epoch_size=2）推进遮蔽边界，绝不在每一轮原地改写刚过去的轮次，
    确保历史前缀在 Epoch 内字节级稳定，不击穿 KV 缓存。
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Sequence

_TOOL_TAG_RE = re.compile(r"^\[tool:([^\]]+?)(?:\s*->\s*|\s*:\s*)(.*)\]$", re.DOTALL)


def compute_mask_epoch_boundary(
    total_turns: int,
    keep_recent_turns: int = 2,
    epoch_size: int = 2,
) -> int:
    """计算当前应遮蔽到的轮次上界（不含该轮）。

    示例（keep_recent_turns=2, epoch_size=2）：
      total_turns=0..3 -> 0（不遮蔽，等待凑满首个 Epoch）
      total_turns=4..5 -> 2（遮蔽第 0, 1 轮；第 5 轮时第 0..3 轮前缀与第 4 轮完全一致）
      total_turns=6..7 -> 4（推进到下一 Epoch 边界）
    """
    keep = max(0, int(keep_recent_turns))
    epoch = max(1, int(epoch_size))
    eligible = int(total_turns) - keep
    if eligible <= 0:
        return 0
    return (eligible // epoch) * epoch


def _compact_one_line(text: str, max_len: int = 80) -> str:
    """把多行/JSON 文本压成紧凑单行摘要。"""
    raw = (text or "").strip()
    if not raw:
        return "ok"
    if raw.startswith("{") and raw.endswith("}"):
        try:
            data = json.loads(raw)
            if isinstance(data, dict):
                parts = []
                for k in ("city", "status", "summary", "condition", "weather", "temp", "temperature", "count", "message"):
                    if k in data and data[k] not in (None, ""):
                        parts.append(f"{k}={data[k]}")
                if parts:
                    raw = " ".join(parts)
        except Exception:
            pass
    one = " ".join(raw.split())
    if len(one) > max_len:
        return one[: max(1, max_len - 1)] + "…"
    return one


def fold_tool_observation(
    tool_name: str,
    content: str,
    *,
    summary: str = "",
    max_summary_chars: int = 80,
) -> str:
    """将单条工具结果折叠为紧凑单行锚点 `[tool:<name> -> <summary>]`。"""
    name = (tool_name or "tool").strip() or "tool"
    brief = _compact_one_line(summary or content, max_len=max_summary_chars)
    return f"[tool:{name} -> {brief}]"


def _is_tool_observation_msg(msg: Dict[str, Any]) -> bool:
    """判断消息是否属于可折叠的工具观察结果。"""
    role = str(msg.get("role") or "")
    if role == "tool":
        return True
    if msg.get("tool_name") or msg.get("tool_call_id"):
        return True
    content = msg.get("content")
    if isinstance(content, str) and content.lstrip().startswith("[tool:"):
        return True
    return False


def _extract_tool_name(msg: Dict[str, Any]) -> str:
    name = str(msg.get("tool_name") or msg.get("name") or "").strip()
    if name:
        return name
    content = msg.get("content")
    if isinstance(content, str):
        m = _TOOL_TAG_RE.match(content.strip())
        if m:
            return m.group(1).strip()
    return "tool"


def _split_turns(messages: Sequence[Dict[str, Any]]) -> List[List[Dict[str, Any]]]:
    """按 user 消息切分轮次；开头若无 user 则归入第 0 轮。"""
    turns: List[List[Dict[str, Any]]] = []
    cur: List[Dict[str, Any]] = []
    for msg in messages:
        if msg.get("role") == "user" and cur:
            turns.append(cur)
            cur = [msg]
        else:
            cur.append(msg)
    if cur:
        turns.append(cur)
    return turns


def mask_history_by_epoch(
    messages: Sequence[Dict[str, Any]],
    *,
    keep_recent_turns: int = 2,
    epoch_size: int = 2,
    max_obs_chars: int = 160,
) -> List[Dict[str, Any]]:
    """对历史消息执行 Epoch 滞后观察遮蔽（纯函数，不修改原消息列表）。"""
    if not messages:
        return []
    turns = _split_turns(messages)
    mask_upto = compute_mask_epoch_boundary(
        len(turns),
        keep_recent_turns=keep_recent_turns,
        epoch_size=epoch_size,
    )
    out: List[Dict[str, Any]] = []
    for turn_idx, turn_msgs in enumerate(turns):
        should_mask = turn_idx < mask_upto
        for msg in turn_msgs:
            copied = dict(msg)
            if should_mask and _is_tool_observation_msg(copied):
                content = copied.get("content")
                if isinstance(content, str) and len(content) > max_obs_chars:
                    tname = _extract_tool_name(copied)
                    tsum = str(copied.get("tool_summary") or "")
                    copied["content"] = fold_tool_observation(
                        tname,
                        content,
                        summary=tsum,
                    )
            out.append(copied)
    return out
