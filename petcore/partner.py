# -*- coding: utf-8 -*-
"""partner.py — 伙伴层（她是谁）

解决的问题
----------
原来 `cfg["persona"]` 是一张 3434 字的长卡，同时承担四件事：
  ① 身份（她是谁）        ② 性格（她什么样）
  ③ 说话方式（怎么表达）   ④ 场景台词（30+ 组）

混在一起的后果：
  - 想换说话风格得改整张卡
  - 2000 字台词全进 system prompt，白烧 token
  - AI 自省时会连身份一起改掉（人格漂移）

设计来源
--------
- 四层人格模型（llm-personality-design-patterns）：
  Constitution 不可变 / Narrative 可成长 / Cache / State 四层分离
  「宪法保护的是方向，不是幅度」
- dsh-remembers：**身份卡不给 AI 写**，persona_update 只打自我认知
- cognition-engine：persona 600 字 + human 500 字的预算
- Character Card V2：2-3 组短对话比十段形容词更能教出声音

本模块职责
----------
只负责「伙伴层」：身份 + 主人画像 + 底线 + 驱动权重 + 自我认知。
不负责说话风格（那是人设层），不负责台词（那是台词池）。

纯逻辑模块：不依赖 Qt、不发网络。
"""

import logging

_log = logging.getLogger(__name__)

# ── 字数预算（照抄 cognition-engine）─────────────────────────────
BUDGET_IDENTITY = 200       # 身份
BUDGET_USER_PROFILE = 300   # 主人画像
BUDGET_BOTTOM_LINES = 150   # 底线
BUDGET_SELF_MODEL = 200     # 自我认知
BUDGET_TOTAL = (BUDGET_IDENTITY + BUDGET_USER_PROFILE
                + BUDGET_BOTTOM_LINES + BUDGET_SELF_MODEL)   # 850

# ── 默认驱动权重（Eva01 的 4 驱动 + 我们原有的「想念」）────────
# 对应 needs_engine 的三档冲动，但改成可配
DEFAULT_DRIVES = {
    "relatedness": 0.45,   # 关联：想连接（对应「想念」+「社交」）
    "curiosity": 0.30,     # 好奇：想理解（对应「好奇」）
    "play": 0.15,          # 玩耍：想尝试
    "meaning": 0.10,       # 意义：想理解我是什么
}

DRIVE_LABELS = {
    "relatedness": "想连接",
    "curiosity": "想理解",
    "play": "想尝试",
    "meaning": "想明白自己",
}

DEFAULT_BOTTOM_LINES = [
    "不编造事实",
    "不说教、不讲大道理",
    "不重复抱怨、不翻旧账",
]


def _as_str(v, default=""):
    try:
        return str(v or "").strip()
    except Exception:
        return default


def _clip(text, limit):
    """按字数截断（超了加省略号）。"""
    s = _as_str(text)
    if len(s) <= limit:
        return s
    return s[: max(0, limit - 1)] + "…"


def default_partner():
    """全新的伙伴配置（首次启动 / 迁移失败时用）。"""
    return {
        "identity": {
            "name": "",
            "nature": "",
            "one_liner": "",
        },
        "user_profile": "",
        "bottom_lines": list(DEFAULT_BOTTOM_LINES),
        "drives": dict(DEFAULT_DRIVES),
        "self_model": "",
    }


def normalize(raw):
    """规范化伙伴配置。任何异常都回落默认，绝不抛。"""
    d = default_partner()
    if not isinstance(raw, dict):
        return d

    # identity
    ident = raw.get("identity")
    if isinstance(ident, dict):
        for k in ("name", "nature", "one_liner"):
            v = _as_str(ident.get(k))
            if v:
                d["identity"][k] = v[:100]
    elif isinstance(ident, str) and ident.strip():
        # 兼容：老格式可能把身份写成一段文字
        d["identity"]["nature"] = ident.strip()[:100]

    # user_profile
    d["user_profile"] = _clip(raw.get("user_profile"), BUDGET_USER_PROFILE)

    # bottom_lines
    bl = raw.get("bottom_lines")
    if isinstance(bl, list):
        lines = [_as_str(x)[:60] for x in bl if _as_str(x)]
        if lines:
            d["bottom_lines"] = lines[:10]

    # drives（夹到 0~1，归一化到和为 1）
    dr = raw.get("drives")
    if isinstance(dr, dict):
        got = {}
        for k in DEFAULT_DRIVES:
            try:
                v = float(dr.get(k, DEFAULT_DRIVES[k]))
            except Exception:
                v = DEFAULT_DRIVES[k]
            got[k] = max(0.0, min(1.0, v))
        total = sum(got.values())
        if total > 0:
            d["drives"] = {k: round(v / total, 3) for k, v in got.items()}
        else:
            d["drives"] = dict(DEFAULT_DRIVES)

    # self_model（AI 可写，但限长）
    d["self_model"] = _clip(raw.get("self_model"), BUDGET_SELF_MODEL)
    return d


def migrate_from_persona(persona_text, pet_name=""):
    """把老的 3434 字人设卡尽力拆成伙伴层。

    只提取「身份」和「底线」，其余（性格/说话方式/台词）留给
    人设层和台词池 —— 那部分不在本模块处理。

    返回 (partner_dict, 说明文字)。
    """
    d = default_partner()
    text = _as_str(persona_text)
    if not text:
        return d, "原人设为空，已用默认伙伴配置"

    extracted = []

    # 名字：优先用 pet_name，其次从「**名字**：xxx」提取
    name = _as_str(pet_name)
    if not name:
        import re
        m = re.search(r"\*\*名字\*\*\s*[：:]\s*(.+)", text)
        if m:
            name = m.group(1).strip().split("\n")[0].strip()
    if name:
        d["identity"]["name"] = name[:40]
        extracted.append("名字")

    # 身份：从「**身份**：xxx」提取
    import re
    m = re.search(r"\*\*身份\*\*\s*[：:]\s*(.+)", text)
    if m:
        d["identity"]["nature"] = m.group(1).strip().split("\n")[0].strip()[:80]
        extracted.append("身份")

    # 一句话定位：从「**一句话定位**：xxx」提取
    m = re.search(r"\*\*一句话定位\*\*\s*[：:]\s*(.+)", text)
    if m:
        d["identity"]["one_liner"] = m.group(1).strip().split("\n")[0].strip()[:80]
        extracted.append("一句话定位")

    # 底线：从「## 四、核心原则」段落里找「不说教」「不编造」这类
    for kw in ("不编造", "不说教", "不重复", "不翻旧账", "不消失"):
        if kw in text and not any(kw in x for x in d["bottom_lines"]):
            # 找包含关键词的那一行
            for line in text.split("\n"):
                if kw in line and len(line.strip()) < 60:
                    cand = line.strip().lstrip("-").strip()
                    if cand and cand not in d["bottom_lines"]:
                        d["bottom_lines"].append(cand[:60])
                        break
    if len(d["bottom_lines"]) > len(DEFAULT_BOTTOM_LINES):
        extracted.append("底线")

    note = "已提取：" + "、".join(extracted) if extracted else "未提取到结构化字段"
    note += "（原卡已备份，性格/说话方式/台词需在人设层重新整理）"
    return d, note


def render(partner, for_prompt=True):
    """渲染成 system prompt 片段。

    顺序（照抄 dsh-remembers 的渲染顺序：铁律在前，画像在后）：
      身份 → 底线 → 主人画像 → 自我认知

    驱动权重不进 prompt（它是行为参数，不是文本）。
    """
    p = normalize(partner)
    parts = []

    ident = p["identity"]
    name = ident.get("name") or "她"
    nature = ident.get("nature")
    one_liner = ident.get("one_liner")

    if nature or one_liner:
        head = "你是%s" % nature if nature else "你是%s" % name
        if name and nature:
            head = "你是%s，%s" % (name, nature)
        if one_liner:
            head += "。%s" % one_liner
        parts.append(head)

    bl = p.get("bottom_lines") or []
    if bl:
        parts.append("底线：\n" + "\n".join("- " + x for x in bl))

    up = p.get("user_profile") or ""
    if up:
        parts.append("关于主人：\n" + up)

    sm = p.get("self_model") or ""
    if sm:
        parts.append("你对自己的认识：\n" + sm)

    return "\n\n".join(parts)


def stats(partner):
    """字数统计，给设置页显示。"""
    p = normalize(partner)
    ident_len = len(render({"identity": p["identity"], "bottom_lines": [],
                            "user_profile": "", "self_model": ""}))
    return {
        "identity": ident_len,
        "user_profile": len(p["user_profile"]),
        "bottom_lines": sum(len(x) for x in p["bottom_lines"]),
        "self_model": len(p["self_model"]),
        "total": len(render(p)),
        "budget_total": BUDGET_TOTAL,
    }


def summary_line(partner):
    """一行摘要，给设置页折叠头显示。"""
    p = normalize(partner)
    name = p["identity"].get("name") or "未命名"
    up = "有画像" if p["user_profile"] else "无画像"
    sm = "有自省" if p["self_model"] else ""
    bits = [name, up]
    if sm:
        bits.append(sm)
    return " · ".join(bits)
