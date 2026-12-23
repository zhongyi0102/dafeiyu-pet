# -*- coding: utf-8 -*-
"""petcore.dialogue — Deep Dialogue Engine V2 纯逻辑子包（严禁导入 Qt）。

包含：
  - schema_sort: 工具/系统前缀确定性排序与指纹计算（100% 前缀缓存稳定）
  - obs_masker: Epoch 滞后观察遮蔽（避免击穿 KV 缓存）
  - context_builder: 3 段式上下文组装（Block A 静态 / Block B 稳定历史 / Block C 尾部 <runtime_context>）
"""

from petcore.dialogue.context_builder import (
    V2_STATIC_RULES,
    assemble_messages,
    build_runtime_context,
    build_static_system,
    is_v2_context_enabled,
)
from petcore.dialogue.obs_masker import (
    compute_mask_epoch_boundary,
    fold_tool_observation,
    mask_history_by_epoch,
)
from petcore.dialogue.schema_sort import (
    canonical_json,
    prefix_fingerprint,
    sort_tool_schemas,
)

__all__ = [
    "V2_STATIC_RULES",
    "assemble_messages",
    "build_runtime_context",
    "build_static_system",
    "canonical_json",
    "compute_mask_epoch_boundary",
    "fold_tool_observation",
    "is_v2_context_enabled",
    "mask_history_by_epoch",
    "prefix_fingerprint",
    "sort_tool_schemas",
]
