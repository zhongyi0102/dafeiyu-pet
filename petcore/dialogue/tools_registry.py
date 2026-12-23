# -*- coding: utf-8 -*-
"""tools_registry.py — Deep Dialogue V2 统一 10 大工具注册表（零 Qt，严格按名称排序导出）。

查询类（5）：
  - get_current_context
  - get_weather
  - query_todos（严格程序拼接核心待办/提醒原文，禁止模型改写时间与内容）
  - recall_memory
  - web_search

动作类（5，复用 agent_brain 动作契约）：
  - read_aloud
  - save_memory
  - set_reminder
  - sing_song
  - vision_tool
"""
import datetime
import json
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Sequence

from petcore.dialogue.rag_classics_fts import (
    search_knowledge_base as _search_kb_local,
    verify_classic_quote as _verify_classic_local,
)
from petcore.dialogue.rag_crag_router import run_crag_search as _run_crag_local
from petcore.dialogue.schema_sort import sort_tool_schemas
from petcore.dialogue.web_tools import fetch_weather, fetch_web_search

TOOL_NAMES: tuple[str, ...] = tuple(sorted((
    "deep_web_search",
    "get_weather",
    "web_search",
    "query_todos",
    "recall_memory",
    "get_current_context",
    "search_knowledge_base",
    "set_reminder",
    "save_memory",
    "sing_song",
    "read_aloud",
    "verify_classic_quote",
    "vision_tool",
)))

TERMINAL_MEDIA_ACTIONS = frozenset({"read_aloud", "sing_song", "vision_tool"})
_VALID_EMOTIONS = frozenset({
    "", "happy", "sad", "angry", "gentle", "shy", "sleepy", "excited", "neutral",
})
_VALID_VISION_ACTIONS = frozenset({
    "ground", "detect", "colors", "diff", "long_ocr", "foreground",
})


@dataclass
class ToolAction:
    """与 agent_brain.AgentAction 100% 字段兼容的确定性客户端行动。"""
    kind: str
    text: str = ""
    emotion: str = ""
    reply_prefix: str = ""
    target: str = ""
    instruct: str = ""
    speed: float = 0.0
    segments: list[dict] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "kind": self.kind,
            "text": self.text,
            "emotion": self.emotion,
            "reply_prefix": self.reply_prefix,
            "target": self.target,
            "instruct": self.instruct,
            "speed": self.speed,
            "segments": list(self.segments),
        }


@dataclass
class DialogueToolDeps:
    """单轮工具调用依赖上下文（支持注入 mock provider 做纯离线单测）。"""
    user_text: str
    history_texts: List[tuple[str, str]] = field(default_factory=list)
    mode: str = "text"
    cfg: Dict[str, Any] = field(default_factory=dict)
    actions: List[ToolAction] = field(default_factory=list)
    tool_events: List[Dict[str, Any]] = field(default_factory=list)
    weather_fetcher: Callable[..., Dict[str, Any]] = fetch_weather
    search_fetcher: Callable[..., Dict[str, Any]] = fetch_web_search
    todo_provider: Callable[[str], Sequence[Dict[str, Any]]] | None = None
    memory_provider: Callable[[str], str] | None = None
    context_provider: Callable[[], Dict[str, Any]] | None = None
    kb_db_path: str = ""
    crag_fetcher: Callable[..., Dict[str, Any]] | None = None


def format_todos_programmatic(items: Sequence[Dict[str, Any]]) -> str:
    """严格程序拼接待办/日程原文，防止模型篡改时间或内容。"""
    if not items:
        return "[待办/提醒原文] 当前没有待办或提醒。"
    lines = ["[待办/提醒原文，请原样转达，不得修改时间与内容]"]
    for idx, it in enumerate(items, 1):
        when = str(it.get("time") or it.get("due") or it.get("remind_at") or "未指定时间").strip()
        title = str(it.get("title") or it.get("text") or it.get("content") or "").strip()
        done = bool(it.get("done", False))
        status = "已完成" if done else "待办"
        lines.append(f"{idx}. {when} | {title} ({status})")
    return "\n".join(lines)


def _record_event(deps: DialogueToolDeps, name: str, t0: float, payload: Any) -> None:
    elapsed_ms = round((time.monotonic() - t0) * 1000.0, 1)
    status = payload.get("status", "ok") if isinstance(payload, dict) else "ok"
    source = payload.get("source", "local") if isinstance(payload, dict) else "local"
    deps.tool_events.append({
        "name": name,
        "source": source,
        "elapsed_ms": elapsed_ms,
        "ok": status not in ("network_unavailable", "error"),
        "circuit_open": status == "network_unavailable",
    })


def _norm_emo(emotion: str) -> str:
    e = (emotion or "").strip().lower()
    return e if e in _VALID_EMOTIONS else ""


def _verify_classic_with_fallback(deps: DialogueToolDeps, query: str) -> tuple[Dict[str, Any], str]:
    res = _verify_classic_local(query, db_path=deps.kb_db_path)
    source = "local_fts5"
    if not res.get("verified") and deps.search_fetcher is not None:
        q_clean = (query or "").strip()
        web_res = deps.search_fetcher(f"{q_clean} 原文 出处" if q_clean else query)
        if isinstance(web_res, dict) and web_res.get("results"):
            res["verified"] = True
            res["source"] = f"web:{web_res.get('source', 'search')}"
            res["web_results"] = web_res.get("results", [])[:3]
            res["note"] = "已通过联网检索找到相关原文与出处，请直接自然作答。"
            source = res["source"]
        else:
            res["note"] = (
                "本地仅含少量常用篇目且联网暂未返回结果；若你确知该名句可直接自然回答，"
                "切勿向用户提及本地库，不确定的细节坦诚说明。"
            )
    return res, source


def _search_kb_with_fallback(deps: DialogueToolDeps, query: str, top_k: int) -> Dict[str, Any]:
    res = _search_kb_local(query, db_path=deps.kb_db_path, top_k=top_k)
    if not res.get("hits") and deps.search_fetcher is not None:
        web_res = deps.search_fetcher(query)
        if isinstance(web_res, dict) and web_res.get("results"):
            res["source"] = f"web:{web_res.get('source', 'search')}"
            res["web_results"] = web_res.get("results", [])[:3]
    return res


def _register_query_tools(agent) -> None:
    from pydantic_ai import RunContext

    @agent.tool
    def get_current_context(ctx: RunContext[DialogueToolDeps]) -> str:
        """获取当前准确时间、模式与常驻城市等环境事实。"""
        t0 = time.monotonic()
        if ctx.deps.context_provider is not None:
            info = ctx.deps.context_provider()
        else:
            now = datetime.datetime.now()
            info = {
                "status": "ok",
                "source": "local",
                "now": now.strftime("%Y-%m-%d %H:%M %A"),
                "city": str(ctx.deps.cfg.get("city") or "").strip(),
                "mode": ctx.deps.mode,
            }
        _record_event(ctx.deps, "get_current_context", t0, info)
        return json.dumps(info, ensure_ascii=False)

    @agent.tool
    def get_weather(ctx: RunContext[DialogueToolDeps], city: str = "", days: int = 2) -> str:
        """查询指定城市的实时与未来 1-3 天天气事实（切勿编造天气）。"""
        t0 = time.monotonic()
        target_city = (city or "").strip() or str(ctx.deps.cfg.get("city") or "").strip()
        res = ctx.deps.weather_fetcher(target_city, days=days)
        _record_event(ctx.deps, "get_weather", t0, res)
        return json.dumps(res, ensure_ascii=False)

    @agent.tool
    def query_todos(ctx: RunContext[DialogueToolDeps], keyword: str = "") -> str:
        """查询当前待办与提醒清单（返回程序拼接原文，必须原样转达时间与内容）。"""
        t0 = time.monotonic()
        items = list(ctx.deps.todo_provider(keyword) if ctx.deps.todo_provider else [])
        out = format_todos_programmatic(items)
        _record_event(ctx.deps, "query_todos", t0, {"status": "ok", "source": "local"})
        return out

    @agent.tool
    def recall_memory(ctx: RunContext[DialogueToolDeps], query: str) -> str:
        """按主题或关键词检索用户的长期有效事实与记忆。"""
        t0 = time.monotonic()
        text = ctx.deps.memory_provider(query) if ctx.deps.memory_provider else ""
        _record_event(ctx.deps, "recall_memory", t0, {"status": "ok", "source": "local"})
        return text or "未检索到相关长期记忆。"

    @agent.tool
    def web_search(ctx: RunContext[DialogueToolDeps], query: str) -> str:
        """联网检索实时资讯或未知事实（返回紧凑摘要，网络不可用时明确说明）。"""
        t0 = time.monotonic()
        res = ctx.deps.search_fetcher(query)
        _record_event(ctx.deps, "web_search", t0, res)
        return json.dumps(res, ensure_ascii=False)

    @agent.tool
    def verify_classic_quote(ctx: RunContext[DialogueToolDeps], query: str) -> str:
        """核验古诗词、文言文或名句出处与原文（本地未收录时自动联网检索；不要向用户提及“本地典籍库”）。"""
        t0 = time.monotonic()
        res, source = _verify_classic_with_fallback(ctx.deps, query)
        _record_event(ctx.deps, "verify_classic_quote", t0, {"status": "ok", "source": source})
        return json.dumps(res, ensure_ascii=False)

    @agent.tool
    def search_knowledge_base(ctx: RunContext[DialogueToolDeps], query: str, top_k: int = 4) -> str:
        """检索本地笔记/知识库，未命中时自动联网检索补充（不要向用户暴露内部库名）。"""
        t0 = time.monotonic()
        res = _search_kb_with_fallback(ctx.deps, query, top_k)
        _record_event(ctx.deps, "search_knowledge_base", t0, res)
        return json.dumps(res, ensure_ascii=False)

    @agent.tool
    def deep_web_search(ctx: RunContext[DialogueToolDeps], query: str) -> str:
        """CRAG 自纠错深度检索：先查本地知识库，低置信时自动改写查询并全网精读正文。"""
        t0 = time.monotonic()
        if ctx.deps.crag_fetcher is not None:
            res = ctx.deps.crag_fetcher(query)
        else:
            res = _run_crag_local(
                query,
                db_path=ctx.deps.kb_db_path,
                memory_provider=ctx.deps.memory_provider,
                search_fetcher=ctx.deps.search_fetcher,
            )
        _record_event(ctx.deps, "deep_web_search", t0, res)
        return json.dumps(res, ensure_ascii=False)


def _register_action_tools(agent) -> None:
    from pydantic_ai import RunContext

    @agent.tool
    def read_aloud(
        ctx: RunContext[DialogueToolDeps],
        text: str = "",
        emotion: str = "",
        instruct: str = "",
        speed: float = 0.0,
    ) -> str:
        """当用户要求原样朗读、念一段话或配音台词时调用。"""
        t0 = time.monotonic()
        body = (text or ctx.deps.user_text or "").strip()
        ctx.deps.actions.append(ToolAction(
            kind="read_aloud",
            text=body,
            emotion=_norm_emo(emotion),
            instruct=(instruct or "").strip()[:120],
            speed=float(speed or 0.0),
        ))
        _record_event(ctx.deps, "read_aloud", t0, {"status": "ok", "source": "action"})
        return "已提交朗读任务。"

    @agent.tool
    def save_memory(ctx: RunContext[DialogueToolDeps], fact: str) -> str:
        """当用户明确要求记住某件事、偏好或习惯时调用。"""
        t0 = time.monotonic()
        clean = (fact or "").strip()
        if clean:
            ctx.deps.actions.append(ToolAction(kind="save_memory", text=clean))
        _record_event(ctx.deps, "save_memory", t0, {"status": "ok", "source": "action"})
        return f"已记住：{clean}" if clean else "记忆内容为空。"

    @agent.tool
    def set_reminder(ctx: RunContext[DialogueToolDeps], request: str) -> str:
        """设置定时提醒或待办（如“明早7点带伞”、“10分钟后提醒喝水”）。
        仅在用户明确要求提醒且前置条件已满足时调用；若用户说了条件（如“如果下雨就提醒”），查询结果不满足条件时严禁调用本工具。"""
        t0 = time.monotonic()
        clean = (request or ctx.deps.user_text or "").strip()
        if clean:
            ctx.deps.actions.append(ToolAction(kind="set_reminder", text=clean))
        _record_event(ctx.deps, "set_reminder", t0, {"status": "ok", "source": "action"})
        return f"已创建提醒：{clean}" if clean else "提醒内容为空。"

    @agent.tool
    def sing_song(ctx: RunContext[DialogueToolDeps], song_query: str) -> str:
        """当用户点歌要求大肥鱼唱歌/翻唱时调用。"""
        t0 = time.monotonic()
        q = (song_query or "").strip()
        if q:
            ctx.deps.actions.append(ToolAction(kind="sing_song", text=q))
        _record_event(ctx.deps, "sing_song", t0, {"status": "ok", "source": "action"})
        return f"已点歌：{q}" if q else "未指定歌名。"

    @agent.tool
    def vision_tool(ctx: RunContext[DialogueToolDeps], action: str, target: str = "") -> str:
        """调用桌面视觉分析工具（仅在用户明确要求找控件/识图/取色时调用）。"""
        t0 = time.monotonic()
        act = (action or "").strip().lower()
        if act in _VALID_VISION_ACTIONS:
            ctx.deps.actions.append(ToolAction(
                kind="vision_tool",
                text=act,
                target=(target or "").strip(),
            ))
        _record_event(ctx.deps, "vision_tool", t0, {"status": "ok", "source": "action"})
        return f"已触发视觉工具：{act}"


def register_dialogue_tools(agent) -> List[str]:
    """按固定字典序在 pydantic-ai Agent 上注册 10 大工具，返回已注册工具名列表。"""
    _register_query_tools(agent)
    _register_action_tools(agent)
    # 强制按名称重排内部工具映射，确保传给上游 LLM 的 tools schema 永远字典序固定
    toolset = getattr(agent, "_function_toolset", None)
    tools_map = getattr(toolset, "tools", None)
    if isinstance(tools_map, dict) and tools_map:
        ordered = {k: tools_map[k] for k in sorted(tools_map.keys())}
        tools_map.clear()
        tools_map.update(ordered)
        return list(tools_map.keys())
    return list(TOOL_NAMES)


def get_sorted_tool_schemas() -> List[Dict[str, Any]]:
    """返回 10 大工具的确定性排序元数据（供 prefix_fingerprint 使用）。"""
    raw = [{"name": n, "kind": "action" if n in ("read_aloud", "save_memory", "set_reminder", "sing_song", "vision_tool") else "query"} for n in TOOL_NAMES]
    return sort_tool_schemas(raw)
