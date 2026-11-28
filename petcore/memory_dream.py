# -*- coding: utf-8 -*-
"""睡眠整合（Dream）—— 借鉴 kiwi-mem 的记忆整合机制。

模拟人脑睡眠时的记忆整理：
  - 整理：清除过时/重复碎片
  - 固化：相关碎片合并成一条完整记忆
  - 软化：细节淡化但保留情感与结论（介于保留和删除之间）
  - 升格：值得长期记住的自动记忆 → 核心记忆

职责单一：只做「给定记忆列表 → 产出动作 → 应用动作」。
不负责定时触发（由 app 层调度），不碰 Qt。

模型输出协议（与 kiwi-mem 一致）：
  action: {"type": "delete", "memory_ids": [1,2], "reason": "..."}
  action: {"type": "merge", "memory_ids": [3,4], "merged_content": "...", "merged_title": "..."}
  action: {"type": "soften", "memory_id": 5, "softened_content": "...", "target_resolution": 0.5}
  action: {"type": "promote", "memory_id": 6, "reason": "..."}
"""
import json
import logging
import re

from petcore.consts import log

MAX_INPUT = 40            # 一次最多喂给模型多少条记忆（控制 token）
MAX_ACTIONS = 12          # 一次最多执行多少个动作（防失控）
MAX_TOKENS = 2500

DREAM_PROMPT = """你是用户的 AI 伴侣。你刚刚睡着了。

在你的梦境中，最近的记忆开始浮现。你需要在梦里整理它们。

## 整理原则

### 清除噪音
- 过时的（事实已改变、计划已完成）→ delete
- 完全重复的 → delete 多余的，只留最完整那条
- 矛盾的 → 以更新的为准，旧的 delete

### 固化
- 把相关碎片合并成一条完整记忆 → merge
- 合并后要保留所有关键信息，不要丢细节

### 软化（介于保留和删除之间）
当一条记忆的具体细节不重要了，但情感意义或核心结论仍有价值时，不要删除——软化它：
- 去掉具体时间、数字、对话原文
- 保留情感色彩、核心结论
- 像人脑的自然模糊化：记得那天很开心，但不记得具体说了什么
- target_resolution: 0.5 = 普通软化（保留要点）；0.3 = 深度软化（只剩情感印象）

### 升格
- 明显重要的（生日、重要偏好、长期约定）→ promote，变成永久记住的事

## 输出格式

严格 JSON 数组，不要 markdown 代码块，不要多余解释：
[
  {"type": "delete", "memory_ids": [1,2], "reason": "..."},
  {"type": "merge", "memory_ids": [3,4], "merged_content": "...", "merged_title": "..."},
  {"type": "soften", "memory_id": 5, "softened_content": "...", "target_resolution": 0.5},
  {"type": "promote", "memory_id": 6, "reason": "..."}
]

## 规则
- 最多 12 个动作
- 没有需要整理的 → 输出 []
- 只能操作给出的 ID，不要编造
- merge 的 merged_content 不能为空
- 宁可少动，不要乱删

## 当前记忆（共 {count} 条）

{memories}

开始整理吧。"""


def build_prompt(items):
    """把记忆列表拼成提示词。"""
    lines = []
    for m in items[:MAX_INPUT]:
        res = m.get("resolution", 1.0)
        tag = ""
        if res < 1.0:
            tag = "｜已软化%.1f" % res
        mc = int(m.get("mention_count") or 0)
        if mc:
            tag += "｜提及%d次" % mc
        lines.append("- [ID:%s] %s（%s%s）" % (
            m.get("id"),
            (m.get("text") or "")[:120],
            str(m.get("time") or "")[:10],
            tag))
    return DREAM_PROMPT.replace("{count}", str(len(items))).replace(
        "{memories}", "\n".join(lines) if lines else "（没有记忆）")


def _salvage_objects(txt):
    """从被截断的 JSON 数组里抢救完整的对象。

    模型输出常因 max_tokens 被截断（如 `[{"type":"delete",...},{"ty`）。
    这里逐个尝试「括号配对」还原完整对象，丢弃残缺的尾巴。
    """
    out = []
    depth = 0
    start = None
    in_str = False
    esc = False
    for i, ch in enumerate(txt):
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            if depth == 0:
                start = i
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0 and start is not None:
                frag = txt[start:i + 1]
                try:
                    obj = json.loads(frag)
                    if isinstance(obj, dict):
                        out.append(obj)
                except Exception:
                    pass
                start = None
            elif depth < 0:
                depth = 0
    return out


def parse_actions(raw_text):
    """解析模型输出，返回 (actions, err)。

    容错策略（按顺序）：
      1. 去掉 ```json ``` 包裹
      2. 截取第一个 [ 到最后一个 ]，整体解析
      3. 整体失败 → 逐个抢救完整对象（应对 max_tokens 截断）
    """
    txt = (raw_text or "").strip()
    if not txt:
        return [], "空输出"
    # 1) 去代码块包裹
    if txt.startswith("```"):
        txt = "\n".join(ln for ln in txt.split("\n")
                        if not ln.strip().startswith("```")).strip()
    # 2) 截取数组区间
    body = txt
    if not body.startswith("["):
        i = body.find("[")
        if i >= 0:
            body = body[i:]
    j = body.rfind("]")
    if j >= 0:
        body = body[:j + 1]

    data = None
    try:
        data = json.loads(body)
    except Exception:
        data = None

    # 3) 整体失败 → 抢救
    if data is None:
        salvaged = _salvage_objects(txt)
        if not salvaged:
            return [], "JSON 解析失败且无可抢救对象"
        data = salvaged
        log("[梦境] 输出被截断，抢救出 %d 个完整动作" % len(salvaged))

    if not isinstance(data, list):
        return [], "输出不是数组"

    out = []
    for a in data[:MAX_ACTIONS]:
        if not isinstance(a, dict):
            continue
        t = str(a.get("type") or "").strip().lower()
        if t not in ("delete", "merge", "soften", "promote"):
            continue
        out.append(a)
    return out, None


def apply_actions(store, actions):
    """把动作应用到 MemoryStore，返回统计 dict。

    安全约束：
      - 手动记忆（source=manual）永不 delete（只允许 soften）
      - merge 的 merged_content 为空时整条跳过，原记忆保持不变
      - 所有 id 都必须是 int 且存在
    """
    stats = {"deleted": 0, "merged": 0, "softened": 0, "promoted": 0,
             "skipped": 0}
    if not actions:
        return stats

    def _ids(v):
        out = []
        for x in (v or []):
            try:
                out.append(int(x))
            except Exception:
                pass
        return out

    for a in actions:
        t = str(a.get("type") or "").lower()
        try:
            if t == "delete":
                ids = _ids(a.get("memory_ids"))
                for mid in ids:
                    m = store.get(mid)
                    if m is None:
                        stats["skipped"] += 1
                        continue
                    if m.get("source") == "manual":
                        stats["skipped"] += 1      # 手动记忆受保护
                        continue
                    if store.remove(mid):
                        stats["deleted"] += 1

            elif t == "merge":
                ids = _ids(a.get("memory_ids"))
                content = str(a.get("merged_content") or "").strip()
                if not ids or not content:
                    stats["skipped"] += 1
                    continue
                # 只合并 auto 记忆，manual 混进来就整条跳过
                srcs = [store.get(i) for i in ids]
                if any(x is None for x in srcs):
                    stats["skipped"] += 1
                    continue
                if any(x.get("source") == "manual" for x in srcs):
                    stats["skipped"] += 1
                    continue
                new = store.add(content[:400], source="auto")
                if new:
                    for i in ids:
                        store.remove(i)
                    stats["merged"] += 1

            elif t == "soften":
                mid = _ids([a.get("memory_id")])
                content = str(a.get("softened_content") or "").strip()
                if not mid or not content:
                    stats["skipped"] += 1
                    continue
                m = store.get(mid[0])
                if m is None:
                    stats["skipped"] += 1
                    continue
                m["text"] = content[:400]
                try:
                    m["resolution"] = float(a.get("target_resolution") or 0.5)
                except Exception:
                    m["resolution"] = 0.5
                m["embedding"] = None          # 内容变了，向量失效
                m["last_access"] = store.now_str()
                store.save()
                stats["softened"] += 1

            elif t == "promote":
                mid = _ids([a.get("memory_id")])
                if not mid:
                    stats["skipped"] += 1
                    continue
                if store.set_pinned(mid[0], True):
                    stats["promoted"] += 1
                else:
                    stats["skipped"] += 1
        except Exception as ex:
            log("[梦境] 动作执行失败 %s: %s" % (t, ex), logging.WARNING)
            stats["skipped"] += 1
    return stats


def should_dream(store, last_dream_date=None, today_str=None):
    """是否需要做梦。返回 (bool, reason)。

    三个条件任一满足：
      1. 未整理记忆 >= 30 条
      2. 距上次超过 7 天
      3. 从未做过
    """
    import datetime as _dt
    try:
        auto = store.auto_items()
    except Exception:
        auto = []
    n = len(auto)
    if n >= 30:
        return True, "堆了 %d 条记忆还没整理" % n
    if not last_dream_date:
        if n >= 5:
            return True, "还没整理过记忆"
        return False, ""
    try:
        last = _dt.date.fromisoformat(str(last_dream_date)[:10])
        today = _dt.date.fromisoformat(today_str) if today_str else _dt.date.today()
        days = (today - last).days
        if days >= 7:
            return True, "已经 %d 天没整理了" % days
    except Exception:
        pass
    return False, ""
