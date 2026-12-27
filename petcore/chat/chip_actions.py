# -*- coding: utf-8 -*-
"""chip_actions.py — 短选项直达动作引擎（Wave 9 阶段 1，纯 Python 零 Qt）。

将 QuickChipsBar 点击从「只会发普通文字给 LLM」升级为上下文感知的本地直达动作：
1. 拆时光胶囊：查找并标记到期未读胶囊为已拆封，返回含真实内容与封存日期的温暖回执；
2. 了解你小问答：直写既有 know_me_quiz / user_portrait，不造平行存储；
3. 陪我听歌：直调灵动岛 music_page / 播放器切下一首，无播放器时优雅退回 LLM 聊歌。
"""
from __future__ import annotations

import datetime as _dt
import json
import logging
import os
import re
import tempfile
import time
from collections.abc import Mapping
from typing import Any

LOG = logging.getLogger(__name__)

_CAPSULE_OPEN_CHIPS = frozenset({"现在拆开", "拆开看看"})
_CAPSULE_DEFER_CHIPS = frozenset({"晚点再看", "待会再看", "先收着"})
_QUIZ_SKIP_CHIPS = frozenset({"先跳过", "晚点再答", "跳过", "以后再说"})
_MUSIC_NEXT_CHIPS = frozenset({"换首听听", "下一首", "切首歌", "换一首"})
_FOLIA_CANCEL_CHIPS = frozenset({"先不听了", "算了", "不用了"})
_FOLIA_PAUSE_CHIPS = frozenset({"暂停播放", "暂停音乐", "先暂停"})
_FOLIA_PICK_RE = re.compile(r"^[播换]\s*([1-9])")


def _unhandled() -> dict[str, Any]:
    return {"handled": False, "reply": "", "action": ""}


def _resolve_app_dir(win: Any) -> str:
    """安全解析项目数据目录，优先读窗口/宿主属性或 DFY_APP_DIR。"""
    for obj in (win, getattr(win, "pet", None), getattr(win, "host", None)):
        if obj is None:
            continue
        for attr in ("app_dir", "_app_dir", "APP_DIR"):
            val = getattr(obj, attr, None)
            if isinstance(val, (str, os.PathLike)) and str(val).strip():
                return str(val).strip()
        rt = getattr(obj, "_app_runtime", None)
        if isinstance(rt, Mapping):
            val = rt.get("APP_DIR")
            if isinstance(val, (str, os.PathLike)) and str(val).strip():
                return str(val).strip()
    env_dir = (os.environ.get("DFY_APP_DIR") or "").strip()
    if env_dir:
        return env_dir
    try:
        from petcore.config import paths as _paths

        return str(_paths.APP_DIR)
    except Exception as exc:
        LOG.debug("[chip_actions] 回退解析 APP_DIR 失败: %s", exc)
        return os.getcwd()


def _safe_float(val: Any, default: float = 0.0) -> float:
    try:
        return float(val)
    except (TypeError, ValueError):
        return default


def _format_sealed_date(raw: Any) -> str:
    """把封存时间戳或日期字符串格式化为 YYYY-MM-DD，无法解析则返回空串。"""
    if raw is None:
        return ""
    if isinstance(raw, (int, float)) and raw > 0:
        try:
            return _dt.datetime.fromtimestamp(float(raw)).strftime("%Y-%m-%d")
        except (OSError, OverflowError, ValueError) as exc:
            LOG.debug("[chip_actions] 格式化封存时间戳失败: %s", exc)
            return ""
    text = str(raw).strip()
    if not text:
        return ""
    num = _safe_float(text, -1.0)
    if num > 0:
        try:
            return _dt.datetime.fromtimestamp(num).strftime("%Y-%m-%d")
        except (OSError, OverflowError, ValueError) as exc:
            LOG.debug("[chip_actions] 格式化字符串时间戳失败: %s", exc)
            return ""
    return text[:10] if len(text) >= 10 else text


def _atomic_write_json(path: str, data: Any) -> bool:
    """原子写回 JSON，避免半写损坏。"""
    parent = os.path.dirname(path) or "."
    os.makedirs(parent, exist_ok=True)
    tmp_path = ""
    try:
        fd, tmp_path = tempfile.mkstemp(prefix=".capsule_", suffix=".tmp", dir=parent)
        with os.fdopen(fd, "w", encoding="utf-8") as fp:
            json.dump(data, fp, ensure_ascii=False, indent=2)
        os.replace(tmp_path, path)
        return True
    except Exception as exc:
        LOG.debug("[chip_actions] 原子写入 %s 失败: %s", path, exc)
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError as rm_exc:
                LOG.debug("[chip_actions] 清理临时文件失败: %s", rm_exc)
        return False


def _is_capsule_opened(item: Mapping[str, Any]) -> bool:
    return bool(item.get("opened") or item.get("unsealed") or item.get("read_flag"))


def _open_capsule_from_json(
    app_dir: str,
    capsule_id: str,
    now_ts: float,
) -> dict[str, str] | None:
    """从 time_capsules.json 查找到期未读胶囊并原子标记已拆封。"""
    candidates = (
        os.path.join(app_dir, "data", "memory", "time_capsules.json"),
        os.path.join(app_dir, "memory", "time_capsules.json"),
    )
    for json_path in candidates:
        if not os.path.isfile(json_path):
            continue
        try:
            with open(json_path, "r", encoding="utf-8") as fp:
                data = json.load(fp)
        except Exception as exc:
            LOG.debug("[chip_actions] 读取 %s 失败: %s", json_path, exc)
            continue

        if isinstance(data, list):
            items = data
        elif isinstance(data, dict):
            items = data.get("items") if isinstance(data.get("items"), list) else data.get("capsules")
            if not isinstance(items, list):
                continue
        else:
            continue

        target_idx = -1
        for idx, item in enumerate(items):
            if not isinstance(item, dict) or _is_capsule_opened(item):
                continue
            due_at = _safe_float(item.get("due_at") or item.get("unlock_at"), 0.0)
            if due_at > 0.0 and now_ts < due_at:
                continue
            if capsule_id and str(item.get("id") or "").strip() == capsule_id:
                target_idx = idx
                break
            if target_idx < 0:
                target_idx = idx

        if target_idx < 0:
            continue

        chosen = items[target_idx]
        chosen["opened"] = True
        chosen["unsealed"] = True
        chosen["opened_at"] = now_ts
        _atomic_write_json(json_path, data)
        return {
            "title": str(chosen.get("title") or chosen.get("label") or "").strip(),
            "content": str(
                chosen.get("content")
                or chosen.get("message")
                or chosen.get("body")
                or chosen.get("text")
                or ""
            ).strip(),
            "sealed_date": _format_sealed_date(
                chosen.get("created_at") or chosen.get("sealed_at") or chosen.get("date")
            ),
        }
    return None


def _open_capsule_from_ledger(
    app_dir: str,
    capsule_id: str,
    now_ts: float,
) -> dict[str, str] | None:
    """从 life_ledger.sqlite3 查找未读时光胶囊并标记 read_flag=1。"""
    for rel_parts in (("data", "memory", "life_ledger.sqlite3"), ("memory", "life_ledger.sqlite3")):
        db_path = os.path.join(app_dir, *rel_parts)
        if not os.path.isfile(db_path):
            continue
        ledger = None
        try:
            from petcore.life.life_ledger import LifeLedger

            ledger = LifeLedger(db_path)
            entry = None
            if capsule_id:
                try:
                    cand = ledger.get_journal_entry(int(capsule_id))
                    if cand is not None and not cand.read_flag:
                        entry = cand
                except (TypeError, ValueError) as exc:
                    LOG.debug("[chip_actions] 非整数 capsule_id=%s: %s", capsule_id, exc)
            if entry is None:
                for cand in ledger.list_unread_journals(kind="capsule", limit=5):
                    due_at = _safe_float(
                        getattr(cand, "due_at", None) or getattr(cand, "unlock_at", None),
                        0.0,
                    )
                    if due_at > 0.0 and now_ts < due_at:
                        continue
                    entry = cand
                    break
            if entry is None:
                continue
            ledger.mark_read(entry.id)
            return {
                "title": str(entry.title or "").strip(),
                "content": str(entry.content or "").strip(),
                "sealed_date": _format_sealed_date(entry.created_at),
            }
        except Exception as exc:
            LOG.debug("[chip_actions] 打开 life_ledger 时光胶囊失败: %s", exc)
        finally:
            if ledger is not None:
                try:
                    ledger.close()
                except Exception as close_exc:
                    LOG.debug("[chip_actions] 关闭 LifeLedger 失败: %s", close_exc)
    return None


def _handle_time_capsule(
    win: Any,
    chip_text: str,
    payload: Mapping[str, Any],
) -> dict[str, Any]:
    if chip_text in _CAPSULE_DEFER_CHIPS:
        return {
            "handled": True,
            "reply": "好呀，那我先帮你好好收着，想拆的时候随时叫我。",
            "action": "time_capsule_defer",
        }
    if chip_text not in _CAPSULE_OPEN_CHIPS and "拆" not in chip_text:
        return _unhandled()

    app_dir = _resolve_app_dir(win)
    capsule_id = str(payload.get("capsule_id") or payload.get("id") or "").strip()
    now_ts = time.time()
    opened = _open_capsule_from_json(app_dir, capsule_id, now_ts)
    if opened is None:
        opened = _open_capsule_from_ledger(app_dir, capsule_id, now_ts)
    if opened is None:
        return {
            "handled": True,
            "reply": "翻了下小抽屉，暂时没有到期未拆的时光胶囊啦，以后有想留给未来的话随时叫我封起来。",
            "action": "time_capsule_empty",
        }

    title = opened.get("title") or ""
    content = opened.get("content") or title or "（里面留了一张空白小纸条）"
    sealed_date = opened.get("sealed_date") or ""
    date_part = f"在 {sealed_date} " if sealed_date else "之前"
    title_part = f"「{title}」" if title else ""
    reply = (
        f"帮你把{date_part}封存的{title_part}时光胶囊拆开啦：\n"
        f"「{content}」\n"
        f"现在再回头看当时留下的这句话，感觉挺奇妙的吧。"
    )
    return {"handled": True, "reply": reply, "action": "open_time_capsule"}


def _handle_know_me_quiz(
    win: Any,
    chip_text: str,
    payload: Mapping[str, Any],
) -> dict[str, Any]:
    app_dir = _resolve_app_dir(win)
    qid = str(payload.get("question_id") or payload.get("quiz_id") or payload.get("id") or "").strip()
    try:
        from petcore.memory import know_me_quiz, user_portrait

        if not qid:
            nxt = know_me_quiz.next_question(app_dir)
            if isinstance(nxt, Mapping):
                qid = str(nxt.get("id") or "").strip()

        if chip_text in _QUIZ_SKIP_CHIPS:
            if qid:
                know_me_quiz.skip_question(app_dir, qid)
            return {
                "handled": True,
                "reply": "好呀，这题先帮你跳过，改天想聊的时候再说。",
                "action": "know_me_quiz_skip",
            }

        saved = False
        if qid:
            res = know_me_quiz.answer_question(app_dir, qid, chip_text)
            saved = bool(res.get("ok"))
        if not saved:
            user_portrait.observe_portrait(
                app_dir,
                [{"dim": "preferences", "text": f"偏好：{chip_text}"}],
                force=True,
            )
        return {
            "handled": True,
            "reply": f"记下啦，原来你偏爱「{chip_text}」，以后聊天我会顺着你这个口味来。",
            "action": "know_me_quiz_answer",
        }
    except Exception as exc:
        LOG.debug("[chip_actions] 处理了解你小问答失败: %s", exc)
        return _unhandled()


def _find_music_player(win: Any) -> Any:
    """安全查找灵动岛 music_page 或宿主音乐播放器。"""
    roots = [win, getattr(win, "pet", None), getattr(win, "host", None)]
    parent_fn = getattr(win, "parent", None)
    if callable(parent_fn):
        try:
            roots.append(parent_fn())
        except Exception as exc:
            LOG.debug("[chip_actions] 获取 win.parent() 失败: %s", exc)

    seen: set[int] = set()
    queue: list[Any] = []
    for root in roots:
        if root is not None and id(root) not in seen:
            seen.add(id(root))
            queue.append(root)

    for obj in queue:
        for attr in ("music_page", "music_player"):
            cand = getattr(obj, attr, None)
            if cand is not None:
                return cand
        for container_attr in ("island", "_island", "island_ctrl", "island_window", "window"):
            sub = getattr(obj, container_attr, None)
            if sub is None or id(sub) in seen:
                continue
            seen.add(id(sub))
            for attr in ("music_page", "music_player"):
                cand = getattr(sub, attr, None)
                if cand is not None:
                    return cand
            sub_win = getattr(sub, "window", None)
            if sub_win is not None and id(sub_win) not in seen:
                seen.add(id(sub_win))
                cand = getattr(sub_win, "music_page", None) or getattr(sub_win, "music_player", None)
                if cand is not None:
                    return cand
    return None


def _read_current_track_title(player: Any) -> str:
    """尝试读取切歌后的曲目名，拿不到返回空串。"""
    meta_fn = getattr(player, "current_track_meta", None)
    if callable(meta_fn):
        try:
            meta = meta_fn()
            if isinstance(meta, (tuple, list)) and meta and str(meta[0] or "").strip():
                return str(meta[0]).strip()
            if isinstance(meta, Mapping) and str(meta.get("title") or "").strip():
                return str(meta["title"]).strip()
        except Exception as exc:
            LOG.debug("[chip_actions] 读取 current_track_meta 失败: %s", exc)

    for attr in ("current_track_title", "current_title", "track_title"):
        val = getattr(player, attr, None)
        if isinstance(val, str) and val.strip():
            return val.strip()

    tracks = getattr(player, "_tracks", None)
    idx = getattr(player, "_cur_index", None)
    if isinstance(tracks, list) and isinstance(idx, int) and 0 <= idx < len(tracks):
        item = tracks[idx]
        if isinstance(item, Mapping):
            return str(item.get("title") or "").strip()
    return ""


def _resolve_host(win: Any) -> Any:
    return getattr(win, "pet", None) or getattr(win, "host", None) or win


def _player_is_playing(player: Any) -> bool:
    raw = getattr(player, "is_playing", getattr(player, "playing", None))
    if raw is None:
        return True
    try:
        return bool(raw()) if callable(raw) else bool(raw)
    except Exception as exc:
        LOG.debug("[chip_actions] 读取本地播放器播放态失败: %s", exc)
        return False


def _try_folia_music_next(win: Any) -> dict[str, Any]:
    try:
        from petcore.chat.folia_music import control_folia_next_if_available

        app_dir = _resolve_app_dir(win)
        host = _resolve_host(win)
        factory = getattr(win, "_folia_client_factory", None)
        return control_folia_next_if_available(app_dir, host=host, client_factory=factory)
    except Exception as exc:
        LOG.debug("[chip_actions] Folia 切下一首兜底异常: %s", exc)
        return _unhandled()


def _handle_folia_pick(win: Any, text: str, payload: Mapping[str, Any]) -> dict[str, Any]:
    if text in _FOLIA_CANCEL_CHIPS:
        return {
            "handled": True,
            "reply": "好呀，那先不放啦，想听什么随时叫我～",
            "action": "folia_pick_cancel",
        }
    if text in _FOLIA_PAUSE_CHIPS:
        from petcore.chat.folia_music import execute_folia_music_intent

        res = execute_folia_music_intent(
            _resolve_app_dir(win),
            {"intent": "control", "action": "pause"},
            host=_resolve_host(win),
            client_factory=getattr(win, "_folia_client_factory", None),
        )
        if res.get("handled"):
            return {
                "handled": True,
                "reply": str(res.get("reply") or ""),
                "action": "folia_pause",
            }
        return _unhandled()
    if text in _MUSIC_NEXT_CHIPS:
        return _handle_music_next(win)
    m = _FOLIA_PICK_RE.match(text)
    if not m:
        return _unhandled()
    idx = int(m.group(1)) - 1
    tracks = payload.get("tracks")
    if not isinstance(tracks, list) or idx < 0 or idx >= len(tracks):
        return _unhandled()
    track = tracks[idx]
    if not isinstance(track, Mapping):
        return _unhandled()

    from petcore.chat.folia_music import play_folia_track_selection

    app_dir = _resolve_app_dir(win)
    host = _resolve_host(win)
    factory = getattr(win, "_folia_client_factory", None)
    res = play_folia_track_selection(
        app_dir,
        dict(track),
        append=bool(payload.get("append", False)),
        host=host,
        client_factory=factory,
    )
    if res.get("handled"):
        return {
            "handled": True,
            "reply": str(res.get("reply") or ""),
            "action": "folia_pick_play",
        }
    return _unhandled()


def _handle_music_next(win: Any) -> dict[str, Any]:
    player = _find_music_player(win)
    tracks = getattr(player, "_tracks", None) if player is not None else None
    local_ready = (
        player is not None
        and not (isinstance(tracks, list) and not tracks)
        and _player_is_playing(player)
    )
    if not local_ready:
        folia_res = _try_folia_music_next(win)
        if folia_res.get("handled"):
            return folia_res
        if player is None or (isinstance(tracks, list) and not tracks):
            return _unhandled()

    for method_name in ("next_track", "_next_track", "play_next"):
        fn = getattr(player, method_name, None)
        if not callable(fn):
            continue
        try:
            res = fn()
            if res is False:
                return _try_folia_music_next(win)
            title = _read_current_track_title(player)
            if not title and isinstance(res, str) and res.strip():
                title = res.strip()
            reply = (
                f"切好啦，现在放的是《{title}》，你听听看合不合耳朵～"
                if title
                else "切好啦，换了下一首，你听听看合不合耳朵～"
            )
            return {"handled": True, "reply": reply, "action": "music_next_track"}
        except Exception as exc:
            LOG.debug("[chip_actions] 调用 %s 切歌失败: %s", method_name, exc)
            return _try_folia_music_next(win)
    return _try_folia_music_next(win)


def execute_chip_action(
    win: Any,
    chip_text: str,
    *,
    context_kind: str = "",
    context_payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """执行短选项直达动作；未命中则返回 handled=False 走原 LLM 流程。"""
    text = str(chip_text or "").strip()
    if not text:
        return _unhandled()
    kind = str(context_kind or "").strip().lower()
    payload = context_payload if isinstance(context_payload, Mapping) else {}

    try:
        if kind == "folia_pick":
            return _handle_folia_pick(win, text, payload)
        if kind == "time_capsule" or text in _CAPSULE_OPEN_CHIPS:
            return _handle_time_capsule(win, text, payload)
        if kind == "know_me_quiz":
            return _handle_know_me_quiz(win, text, payload)
        if text in _MUSIC_NEXT_CHIPS:
            return _handle_music_next(win)
    except Exception as exc:
        LOG.debug("[chip_actions] 执行芯片动作异常 (%s): %s", text, exc)
    return _unhandled()


def _append_local_chat_turn(win: Any, user_text: str, assistant_reply: str) -> None:
    """将本地直达动作的点击文本与确认回执直接追加到聊天窗（零 LLM 延迟）。"""
    append_fn = getattr(win, "append_external", None)
    add_fn = getattr(win, "_add_bubble", None)
    now_ts = time.time()
    for role, content, offset in (("user", user_text, 0.0), ("assistant", assistant_reply, 0.01)):
        if not content:
            continue
        written = False
        if callable(append_fn):
            try:
                written = append_fn(role, content, ts=now_ts + offset) is not None
            except Exception as exc:
                LOG.debug("[chip_actions] append_external(%s) 失败: %s", role, exc)
        if not written and callable(add_fn):
            try:
                add_fn(role, content, ts=now_ts + offset)
            except Exception as exc:
                LOG.debug("[chip_actions] _add_bubble(%s) 失败: %s", role, exc)


def handle_quick_chip_click(win: Any, chip_text: str) -> bool:
    """QuickChipsBar 点击统一入口：优先直达动作，未命中再回退到 send_message。"""
    text = str(chip_text or "").strip()
    if not text:
        return False

    ctx = getattr(win, "_last_chip_context", None)
    try:
        win._last_chip_context = None
    except Exception as exc:
        LOG.debug("[chip_actions] 清空 _last_chip_context 失败: %s", exc)

    kind = ""
    payload: dict[str, Any] = {}
    if isinstance(ctx, Mapping):
        kind = str(ctx.get("kind") or "").strip()
        raw_payload = ctx.get("payload")
        if isinstance(raw_payload, Mapping):
            payload = dict(raw_payload)

    res = execute_chip_action(win, text, context_kind=kind, context_payload=payload)
    if res.get("handled"):
        _append_local_chat_turn(win, text, str(res.get("reply") or "").strip())
        try:
            from petcore.chat.message_view import _notify_user_replied

            _notify_user_replied(win)
        except Exception as exc:
            LOG.debug("[chip_actions] 解锁未回应刹车失败: %s", exc)
        bar = getattr(win, "quick_chips_bar", None)
        clear_fn = getattr(bar, "clear_chips", None)
        if callable(clear_fn):
            try:
                clear_fn()
            except Exception as exc:
                LOG.debug("[chip_actions] 收起芯片栏失败: %s", exc)
        return True

    inp = getattr(win, "input", None)
    set_plain = getattr(inp, "setPlainText", None)
    if callable(set_plain):
        set_plain(text)
    send_fn = getattr(win, "send_message", None)
    if callable(send_fn):
        send_fn()
    return False


__all__ = ["execute_chip_action", "handle_quick_chip_click"]
