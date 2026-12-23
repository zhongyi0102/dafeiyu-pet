# -*- coding: utf-8 -*-
"""petcore.dialogue — Deep Dialogue Engine V2 纯逻辑子包（严禁导入 Qt）。

包含：
  - schema_sort: 工具/系统前缀确定性排序与指纹计算（100% 前缀缓存稳定）
  - obs_masker: Epoch 滞后观察遮蔽（避免击穿 KV 缓存）
  - context_builder: 3 段式上下文组装（Block A 静态 / Block B 稳定历史 / Block C 尾部 <runtime_context>）
"""

from petcore.dialogue.circuit_breaker import CircuitBreaker, get_default_breaker
from petcore.dialogue.context_builder import (
    V2_STATIC_RULES,
    assemble_messages,
    build_runtime_context,
    build_static_system,
    is_v2_context_enabled,
)
from petcore.dialogue.esm_state import ESMStateMachine
from petcore.dialogue.obs_masker import (
    compute_mask_epoch_boundary,
    fold_tool_observation,
    mask_history_by_epoch,
)
from petcore.dialogue.rag_classics_fts import (
    CLASSIC_SEED_DOCS,
    search_knowledge_base,
    sync_knowledge_dir,
    verify_classic_quote,
)
from petcore.dialogue.rag_crag_router import (
    fetch_page_markdown,
    rewrite_search_queries,
    run_crag_search,
    score_retrieval_confidence,
)
from petcore.dialogue.runner import (
    UnifiedTurnResult,
    build_unified_agent,
    is_unified_runner_enabled,
    run_unified_turn,
)
from petcore.dialogue.runtime_hooks import (
    build_turn_runtime_context,
    flush_runtime_hooks,
    on_turn_completed_async,
    reset_runtime_hooks,
)
from petcore.dialogue.schema_sort import (
    canonical_json,
    prefix_fingerprint,
    sort_tool_schemas,
)
from petcore.dialogue.stream_gate import StreamTTSGate
from petcore.dialogue.style_bank import (
    STYLE_SEED_SAMPLES,
    export_orpo_jsonl,
    record_preference_pair,
    retrieve_style_examples,
)
from petcore.dialogue.style_router import ANTI_AI_SLOP_RULES, detect_ai_slop, route_style_hint
from petcore.dialogue.telemetry import DialogueTelemetry, TurnTelemetry, compute_cache_hit_ratio
from petcore.dialogue.topic_spine import TopicSpineState, TopicSpineTracker
from petcore.dialogue.tools_registry import (
    TOOL_NAMES,
    DialogueToolDeps,
    ToolAction,
    format_todos_programmatic,
    get_sorted_tool_schemas,
    register_dialogue_tools,
)

__all__ = [
    "ANTI_AI_SLOP_RULES",
    "CLASSIC_SEED_DOCS",
    "CircuitBreaker",
    "DialogueTelemetry",
    "DialogueToolDeps",
    "ESMStateMachine",
    "STYLE_SEED_SAMPLES",
    "StreamTTSGate",
    "TOOL_NAMES",
    "ToolAction",
    "TopicSpineState",
    "TopicSpineTracker",
    "TurnTelemetry",
    "UnifiedTurnResult",
    "V2_STATIC_RULES",
    "assemble_messages",
    "build_runtime_context",
    "build_static_system",
    "build_turn_runtime_context",
    "build_unified_agent",
    "canonical_json",
    "compute_cache_hit_ratio",
    "compute_mask_epoch_boundary",
    "detect_ai_slop",
    "export_orpo_jsonl",
    "fetch_page_markdown",
    "flush_runtime_hooks",
    "fold_tool_observation",
    "format_todos_programmatic",
    "get_default_breaker",
    "get_sorted_tool_schemas",
    "is_unified_runner_enabled",
    "is_v2_context_enabled",
    "mask_history_by_epoch",
    "on_turn_completed_async",
    "prefix_fingerprint",
    "record_preference_pair",
    "register_dialogue_tools",
    "reset_runtime_hooks",
    "retrieve_style_examples",
    "rewrite_search_queries",
    "route_style_hint",
    "run_crag_search",
    "run_unified_turn",
    "score_retrieval_confidence",
    "search_knowledge_base",
    "sort_tool_schemas",
    "sync_knowledge_dir",
    "verify_classic_quote",
]
