# -*- coding: utf-8 -*-
"""schema.py — 设置层声明式字段元数据与纯逻辑引擎（零 Qt 依赖）。

设计目标：
  - 每个设置项用一份 ``SchemaField`` 声明：路径、文案、控件类型、分级（basic / advanced）、
    动态显隐条件（visible_when）、取值校验（validator）与默认值。
  - 纯逻辑层负责点路径读写、分级切片、动态显隐计算、批量校验与脏检查差量汇总，
    使核心配置流转无需 PySide6 即可 100% 单元测试。
"""
from copy import deepcopy
from dataclasses import dataclass, field
from typing import Any, Callable

VALID_TIERS = ("basic", "advanced")
VALID_WIDGET_TYPES = ("toggle", "spin", "dspin", "combo", "text", "slider")


@dataclass(frozen=True)
class SchemaField:
    """单个声明式设置字段的元数据。"""
    key: str
    label: str
    widget_type: str = "toggle"
    section: str = "基本设置"
    tier: str = "basic"
    default: Any = None
    hint: str = ""
    min_val: float | int | None = None
    max_val: float | int | None = None
    step: float | int | None = None
    suffix: str = ""
    choices: tuple[tuple[str, Any], ...] = ()
    visible_when: Callable[[dict], bool] | None = None
    validator: Callable[[Any], tuple[bool, str]] | None = None

    def __post_init__(self):
        if self.tier not in VALID_TIERS:
            raise ValueError(f"invalid tier {self.tier!r}, expected {VALID_TIERS}")
        if self.widget_type not in VALID_WIDGET_TYPES:
            raise ValueError(f"invalid widget_type {self.widget_type!r}")


@dataclass(frozen=True)
class SchemaPage:
    """一组声明式字段构成的设置页（或子区块）。"""
    page_id: str
    title: str
    fields: tuple[SchemaField, ...] = field(default_factory=tuple)
    advanced_title: str = "高级 / 调试选项"

    def basic_fields(self) -> tuple[SchemaField, ...]:
        return tuple(f for f in self.fields if f.tier == "basic")

    def advanced_fields(self) -> tuple[SchemaField, ...]:
        return tuple(f for f in self.fields if f.tier == "advanced")

    def field_by_key(self, key: str) -> SchemaField | None:
        for f in self.fields:
            if f.key == key:
                return f
        return None


def get_path(cfg: dict, dot_key: str, default: Any = None) -> Any:
    """按点路径读取嵌套字典值，例如 ``proactive.cooldown_min``。"""
    cur: Any = cfg
    for part in str(dot_key or "").split("."):
        if not part:
            continue
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return default
    return cur


def set_path(target: dict, dot_key: str, value: Any) -> dict:
    """按点路径写入嵌套字典（自动补齐中间 dict），返回 target。"""
    parts = [p for p in str(dot_key or "").split(".") if p]
    if not parts:
        return target
    cur = target
    for p in parts[:-1]:
        nxt = cur.get(p)
        if not isinstance(nxt, dict):
            nxt = {}
            cur[p] = nxt
        cur = nxt
    cur[parts[-1]] = value
    return target


def is_field_visible(f: SchemaField, state: dict) -> bool:
    """根据 ``visible_when`` 判定字段在当前状态字典下是否应显示。"""
    if f.visible_when is None:
        return True
    try:
        return bool(f.visible_when(state))
    except Exception:
        return True


def validate_field_value(f: SchemaField, value: Any) -> tuple[bool, str]:
    """校验单个字段值（范围边界 + 选项枚举 + 自定义 validator）。"""
    if f.widget_type in ("spin", "dspin", "slider"):
        try:
            num = float(value)
        except (TypeError, ValueError):
            return False, f"「{f.label}」必须是数字"
        if f.min_val is not None and num < float(f.min_val):
            return False, f"「{f.label}」不能小于 {f.min_val}"
        if f.max_val is not None and num > float(f.max_val):
            return False, f"「{f.label}」不能大于 {f.max_val}"
    elif f.widget_type == "combo" and f.choices:
        valid_vals = [v for _lbl, v in f.choices]
        if value not in valid_vals:
            return False, f"「{f.label}」选项无效"
    if f.validator is not None:
        ok, msg = f.validator(value)
        if not ok:
            return False, msg or f"「{f.label}」校验失败"
    return True, ""


def compute_dirty_changes(
    fields: tuple[SchemaField, ...] | list[SchemaField],
    base_cfg: dict,
    draft_values: dict[str, Any],
) -> tuple[dict, list[str]]:
    """对比基准配置与当前草稿值，返回 (嵌套变更补丁 dict, 校验错误列表)。

    只输出真实发生变化的字段，未改字段绝不混入补丁，避免覆盖同级配置。
    """
    errors: list[str] = []
    dirty_flat: dict[str, Any] = {}
    for f in fields:
        if f.key not in draft_values:
            continue
        new_val = draft_values[f.key]
        old_val = get_path(base_cfg, f.key, f.default)
        if new_val == old_val:
            continue
        ok, err = validate_field_value(f, new_val)
        if not ok:
            errors.append(err)
            continue
        dirty_flat[f.key] = deepcopy(new_val)
    if errors:
        return {}, errors
    patch: dict = {}
    for k, v in dirty_flat.items():
        set_path(patch, k, v)
    return patch, []


def merge_patch(base_cfg: dict, patch: dict) -> dict:
    """将嵌套变更补丁深度合并到配置副本（不修改原字典），供事务提交用。"""
    out = deepcopy(base_cfg) if isinstance(base_cfg, dict) else {}

    def _merge(dst: dict, src: dict):
        for k, v in src.items():
            if isinstance(v, dict) and isinstance(dst.get(k), dict):
                _merge(dst[k], v)
            else:
                dst[k] = deepcopy(v)

    if isinstance(patch, dict):
        _merge(out, patch)
    return out
