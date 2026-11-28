# -*- coding: utf-8 -*-
"""partner.py — 伙伴层（她是谁 + 她怎么说话）

设计依据（见 docs/伙伴层成熟设计第五批.md）
------------------------------------------------
10 个成熟项目里 8 个把「说话方式」和「身份」放在同一侧，
分层依据是**可变性**，不是「身份 vs 说话」。

四层结构：

  ① 宪法层（不可变，只有用户能改，AI 永不触碰）
     identity      你是谁、服务谁、专精什么      ← openclaw Layer 1
     personality   性格核心（方向，不是表达）     ← 四层模型的 Constitution
     bottom_lines  绝对红线                     ← openclaw Layer 4

  ② 声音层（用户可改，AI 可建议）
     speech        沟通风格                     ← openclaw Layer 2
     rules         硬规则 + 软偏好               ← openclaw Layer 3
     dos / donts   要/不要对照
     examples      示例对话（最长，放末尾）

  ③ 画像层（用户可改，AI 可学）
     user_profile  主人是谁                     ← cognition-engine 的 human

  ④ 自省层（AI 写，可回滚）
     self_model    她对自己的认识               ← 四层模型的 Narrative

驱动权重（drives）不在本模块 —— 它是行为参数，归 needs_engine。

纯逻辑模块：不依赖 Qt、不发网络。
"""

import logging
import re

_log = logging.getLogger(__name__)

# ── 字数预算 ────────────────────────────────────────────────────
BUDGET_IDENTITY = 200        # 身份
BUDGET_PERSONALITY = 300     # 性格（宪法层）
BUDGET_BOTTOM_LINES = 200    # 底线
BUDGET_SPEECH = 300          # 说话方式
BUDGET_RULES = 300           # 拟人化规则
BUDGET_DOS_DONTS = 400       # 要/不要对照
BUDGET_EXAMPLES = 400        # 示例对话
BUDGET_USER_PROFILE = 300    # 主人画像
BUDGET_SELF_MODEL = 200      # 自我认知

BUDGET_TOTAL = (BUDGET_IDENTITY + BUDGET_PERSONALITY + BUDGET_BOTTOM_LINES
                + BUDGET_SPEECH + BUDGET_RULES + BUDGET_DOS_DONTS
                + BUDGET_EXAMPLES + BUDGET_USER_PROFILE + BUDGET_SELF_MODEL)

# ── 宪法层默认底线 ──────────────────────────────────────────────
# 前三条是行为约束，第四条是「元约束」——
# openclaw-soul 的 Layer 4 把它列为绝对红线：
#   「绝不修改自己的 SOUL.md」
# Hermes 也这么做：「你不能让一个 AI 自己把自己的约束给删了」
DEFAULT_BOTTOM_LINES = [
    "不编造事实",
    "不说教、不讲大道理",
    "不重复抱怨、不翻旧账",
    "不修改自己的身份、性格和底线",
]

# 宪法层字段：这些**绝不允许 AI 写入**（只有用户能改）
CONSTITUTION_KEYS = ("identity", "personality", "bottom_lines")
# 自省层字段：这些**只有 AI 能写**（用户可清空/回滚）
SELF_KEYS = ("self_model",)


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


def _as_list(v, limit=10, item_limit=200):
    """规范化成字符串列表。"""
    if not isinstance(v, list):
        return []
    out = []
    for x in v:
        s = _as_str(x)
        if s:
            out.append(s[:item_limit])
        if len(out) >= limit:
            break
    return out


def default_partner():
    """全新的伙伴配置（首次启动 / 迁移失败时用）。"""
    return {
        # ① 宪法层
        "identity": {"name": "", "nature": "", "one_liner": ""},
        "personality": "",
        "bottom_lines": list(DEFAULT_BOTTOM_LINES),
        # ② 声音层
        "speech": "",
        "rules": "",
        "dos": [],
        "donts": [],
        "examples": [],
        # ③ 画像层
        "user_profile": "",
        # ④ 自省层
        "self_model": "",
    }


def normalize(raw):
    """规范化伙伴配置。任何异常都回落默认，绝不抛。"""
    d = default_partner()
    if not isinstance(raw, dict):
        return d

    # ── ① 宪法层 ──
    ident = raw.get("identity")
    if isinstance(ident, dict):
        for k in ("name", "nature", "one_liner"):
            v = _as_str(ident.get(k))
            if v:
                d["identity"][k] = v[:100]
    elif isinstance(ident, str) and ident.strip():
        d["identity"]["nature"] = ident.strip()[:100]

    d["personality"] = _clip(raw.get("personality"), BUDGET_PERSONALITY)

    bl = _as_list(raw.get("bottom_lines"), limit=12, item_limit=80)
    if bl:
        d["bottom_lines"] = bl
    # 元约束始终在（不能被用户误删，也不能被 AI 删）
    _META = "不修改自己的身份、性格和底线"
    if not any("不修改自己的身份" in x for x in d["bottom_lines"]):
        d["bottom_lines"].append(_META)

    # ── ② 声音层 ──
    d["speech"] = _clip(raw.get("speech"), BUDGET_SPEECH)
    d["rules"] = _clip(raw.get("rules"), BUDGET_RULES)
    d["dos"] = _as_list(raw.get("dos"), limit=8, item_limit=120)
    d["donts"] = _as_list(raw.get("donts"), limit=8, item_limit=120)
    d["examples"] = _as_list(raw.get("examples"), limit=6, item_limit=200)

    # ── ③ 画像层 ──
    d["user_profile"] = _clip(raw.get("user_profile"), BUDGET_USER_PROFILE)

    # ── ④ 自省层 ──
    d["self_model"] = _clip(raw.get("self_model"), BUDGET_SELF_MODEL)

    return d


# ── 从旧 persona 文本迁移 ──────────────────────────────────────

def parse_legacy_persona(persona_text):
    """把旧的 persona 文本拆成四层字段。

    旧 persona 的分段格式（我们自己的）：
      性格：…
      说话：…
      示例：
      第一句
      第二句
      拟人化规则：
      - 每条最多 2-4 个语气词…
      要这样说话：
      「…」
      「…」
      不要这样：
      「…」

    也兼容任意纯文本（整段落到 personality）。
    返回 dict（只含解析到的字段）。
    """
    text = _as_str(persona_text)
    if not text:
        return {}

    out = {}
    lines = text.split("\n")

    # 按已知的段头切块
    heads = ("性格：", "说话：", "示例：", "拟人化规则：", "要这样说话：", "不要这样：")
    blocks = {}
    cur = None
    buf = []
    for ln in lines:
        stripped = ln.strip()
        hit = None
        for h in heads:
            if stripped.startswith(h):
                hit = h
                break
        if hit:
            if cur:
                blocks[cur] = buf
            cur = hit
            # 段头后面同一行可能还有内容
            rest = stripped[len(hit):].strip()
            buf = [rest] if rest else []
        elif cur:
            buf.append(ln)
    if cur:
        blocks[cur] = buf

    def _join(name):
        return "\n".join(x.strip() for x in blocks.get(name, []) if x.strip()).strip()

    def _quoted(name):
        """提取「…」或 "…" 包裹的句子列表。"""
        raw = _join(name)
        if not raw:
            return []
        found = re.findall(r"[「\"“]([^」\"”\n]{2,120})[」\"”]", raw)
        if found:
            return [x.strip() for x in found if x.strip()]
        # 没有引号就按行拆
        return [x.strip().lstrip("-•").strip() for x in raw.split("\n") if x.strip()]

    p = _join("性格：")
    if p:
        out["personality"] = p

    s = _join("说话：")
    if s:
        out["speech"] = s

    r = _join("拟人化规则：")
    if r:
        out["rules"] = r

    ex = [x.strip() for x in blocks.get("示例：", []) if x.strip()]
    if ex:
        out["examples"] = ex

    dos = _quoted("要这样说话：")
    if dos:
        out["dos"] = dos

    donts = _quoted("不要这样：")
    if donts:
        out["donts"] = donts

    # 一段都没解析出来 → 整段落到 personality
    if not out:
        out["personality"] = _clip(text, BUDGET_PERSONALITY)

    return out


def migrate_from_persona(persona_text, pet_name=""):
    """把老的 persona 卡 + 老 partner 尽力拆成新的四层结构。

    返回 (partner_dict, 说明文字)。
    """
    d = default_partner()
    text = _as_str(persona_text)
    extracted = []

    if text:
        parsed = parse_legacy_persona(text)
        for k, v in parsed.items():
            if v:
                d[k] = v
                extracted.append(k)

    # 名字：优先 pet_name
    name = _as_str(pet_name)
    if name:
        d["identity"]["name"] = name[:40]
        extracted.append("name")

    note = ("已提取：" + "、".join(extracted)) if extracted else "未提取到结构化字段"
    return d, note


def migrate_old_partner(old_partner, persona_text="", pet_name=""):
    """把旧 partner（含 drives）+ 旧 persona 合并迁移到新结构。

    drives 会被丢弃（移出到 needs_engine），但在返回值里单独给出，
    方便调用方决定怎么处理。
    """
    d = default_partner()
    notes = []

    # 1) 先吃旧 partner 的字段
    if isinstance(old_partner, dict):
        ident = old_partner.get("identity")
        if isinstance(ident, dict):
            for k in ("name", "nature", "one_liner"):
                v = _as_str(ident.get(k))
                if v:
                    d["identity"][k] = v[:100]
        bl = _as_list(old_partner.get("bottom_lines"), limit=12, item_limit=80)
        if bl:
            d["bottom_lines"] = bl
        d["user_profile"] = _clip(old_partner.get("user_profile"), BUDGET_USER_PROFILE)
        d["self_model"] = _clip(old_partner.get("self_model"), BUDGET_SELF_MODEL)
        # 新结构字段（如果已经迁移过一部分）
        for k in ("personality", "speech", "rules"):
            v = _as_str(old_partner.get(k))
            if v:
                d[k] = v
        for k in ("dos", "donts", "examples"):
            v = _as_list(old_partner.get(k), limit=8, item_limit=200)
            if v:
                d[k] = v
        if old_partner.get("drives"):
            notes.append("drives 已移出（归 needs_engine）")

    # 2) 再吃旧 persona（声音层内容都在这）
    if _as_str(persona_text):
        parsed = parse_legacy_persona(persona_text)
        for k, v in parsed.items():
            if v and not d.get(k):
                d[k] = v
        if parsed:
            notes.append("persona 已拆入四层")

    # 3) 名字兜底
    if not d["identity"]["name"]:
        n = _as_str(pet_name)
        if n:
            d["identity"]["name"] = n[:40]

    return normalize(d), "；".join(notes) if notes else "无变化"


# ── 渲染 ────────────────────────────────────────────────────────

def load_self_model(app_dir):
    """从 self_model.json 读自动积累的自我认知，拼成文本。

    与 partner["self_model"]（用户手写的）分开：
      - partner["self_model"]  用户写的，优先级高
      - 自动积累的              从状态文件读
    两者都渲染时，用户写的在前。
    """
    try:
        from petcore import self_model as _SM
        st = _SM.load_state(app_dir)
        return _SM.render_text(st)
    except Exception:
        return ""


def render(partner, for_prompt=True, app_dir=None):
    """渲染成 system prompt 片段。

    顺序（照 dsh-remembers 的铁律在前 + 示例放末尾）：

      ① 身份 → ② 底线 → ③ 性格
      ④ 说话 → ⑤ 规则 → ⑥ 要/不要 → ⑦ 示例
      ⑧ 主人画像 → ⑨ 自我认知

    示例放最后：它最长，放末尾对前缀缓存最友好（前面不变，只追加）。
    app_dir 传了就去读自动积累的自我认知（self_model.json）。
    """
    p = normalize(partner)
    parts = []

    # ① 身份
    ident = p["identity"]
    name = ident.get("name")
    nature = ident.get("nature")
    one_liner = ident.get("one_liner")
    if nature or name:
        if name and nature:
            head = "你是%s，%s" % (name, nature)
        elif nature:
            head = "你是%s" % nature
        else:
            head = "你是%s" % name
        if one_liner:
            head += "。%s" % one_liner
        parts.append(head)

    # ② 底线
    if p["bottom_lines"]:
        parts.append("底线：\n" + "\n".join("- " + x for x in p["bottom_lines"]))

    # ③ 性格
    if p["personality"]:
        parts.append("性格：" + p["personality"])

    # ④ 说话
    if p["speech"]:
        parts.append("说话：" + p["speech"])

    # ⑤ 规则
    if p["rules"]:
        parts.append("规则：" + p["rules"])

    # ⑥ 要/不要
    if p["dos"]:
        parts.append("要这样说话：\n" + "\n".join("「%s」" % x for x in p["dos"]))
    if p["donts"]:
        parts.append("不要这样：\n" + "\n".join("「%s」" % x for x in p["donts"]))

    # ⑦ 示例（最后）
    if p["examples"]:
        parts.append("示例：\n" + "\n".join(p["examples"]))

    # ⑧ 主人画像
    if p["user_profile"]:
        parts.append("关于主人：\n" + p["user_profile"])

    # ⑨ 自我认知（用户写的在前，自动积累的在后）
    _self_bits = []
    if p["self_model"]:
        _self_bits.append(p["self_model"])
    if app_dir:
        _auto = load_self_model(app_dir)
        if _auto:
            _self_bits.append(_auto)
    if _self_bits:
        parts.append("你对自己的认识：\n" + "\n".join(_self_bits))

    return "\n\n".join(parts)


def render_constitution(partner):
    """只渲染宪法层（用于「她不能改的部分」的自检/校验）。"""
    p = normalize(partner)
    return render({
        "identity": p["identity"],
        "personality": p["personality"],
        "bottom_lines": p["bottom_lines"],
    })


def stats(partner):
    """字数统计，给设置页显示。"""
    p = normalize(partner)
    return {
        "identity": len(render({"identity": p["identity"], "bottom_lines": []})),
        "personality": len(p["personality"]),
        "bottom_lines": sum(len(x) for x in p["bottom_lines"]),
        "speech": len(p["speech"]),
        "rules": len(p["rules"]),
        "dos_donts": sum(len(x) for x in p["dos"]) + sum(len(x) for x in p["donts"]),
        "examples": sum(len(x) for x in p["examples"]),
        "user_profile": len(p["user_profile"]),
        "self_model": len(p["self_model"]),
        "total": len(render(p)),
        "budget_total": BUDGET_TOTAL,
    }


def summary_line(partner):
    """一行摘要，给设置页折叠头显示。"""
    p = normalize(partner)
    name = p["identity"].get("name") or "未命名"
    bits = [name]
    if p["personality"]:
        bits.append("有性格")
    if p["user_profile"]:
        bits.append("有画像")
    if p["self_model"]:
        bits.append("有自省")
    return " · ".join(bits)


# ── 宪法层保护 ──────────────────────────────────────────────────

def guard_constitution(old_partner, new_partner):
    """阻止 AI 写入宪法层。

    openclaw-soul 的 Layer 4：「绝不修改自己的 SOUL.md」
    Hermes：「你不能让一个 AI 自己把自己的约束给删了」

    用法：AI 想更新伙伴配置时，走这个函数 ——
    宪法层字段从 old 原样保留，只接受自省层/画像层的改动。

    返回 (安全后的新配置, 被拦下的字段列表)。
    """
    o = normalize(old_partner)
    n = normalize(new_partner)
    blocked = []
    for k in CONSTITUTION_KEYS:
        if n.get(k) != o.get(k):
            n[k] = o[k]
            blocked.append(k)
    return n, blocked
