# -*- coding: utf-8 -*-
"""翻唱曲库（她的歌单）纯逻辑模块：索引读写、同名去重、中间产物清理、聊天路径重定向。

不依赖 Qt，供 cover.py、chat_audio.py、settings_data.py、island.py 共用。
"""
import os
import re
import shutil
import time
import wave

from petcore import json_store
from petcore.consts import log

LIBRARY_FILENAME = "library.json"
_FINAL_SUFFIX = "_翻唱.wav"
_EXPERIMENT_PREFIXES = ("seedvc_",)
_FORCE_RECOVER_KWS = ("重唱", "重新唱", "重新翻唱", "再翻唱", "重录")
_PLAY_CACHED_PREFIXES = (
    "放一下你唱的", "放你唱的", "播放你唱的", "听你唱的", "听一下你唱的",
    "放一下", "播放", "放首歌", "放一首歌", "放歌", "听歌", "放首",
)


def is_force_recover(text: str) -> bool:
    """用户是否明确要求重新翻唱（跳过曲库缓存）。"""
    s = (text or "").strip()
    return any(k in s for k in _FORCE_RECOVER_KWS)


def parse_play_cached_request(text: str) -> tuple[bool, str]:
    """识别「放你唱的 XX / 放歌 / 播放 XX」等曲库秒播意图。

    返回 (matched, query)。空 query 表示播曲库最新一首。
    """
    s = (text or "").strip()
    if not s or is_force_recover(s):
        return False, ""
    if s in ("放歌", "放首歌", "放一首歌", "听歌", "听你唱的歌", "打开歌单", "歌单"):
        return True, ""
    for pref in _PLAY_CACHED_PREFIXES:
        if pref in s:
            tail = s.split(pref, 1)[1]
            tail = re.sub(r"^(一首|一曲|首|个|那首|这首|的|一下)", "", tail).strip()
            tail = re.sub(r"(给我听|听听|听一下|吧|好吗|好不好|可以吗|啊|呀|啦|\?|？|!|！|。)$", "", tail).strip()
            return True, tail
    return False, ""


def norm_song_key(text: str) -> str:
    """归一化歌名，用于去重与模糊检索（去书名号/括号后缀/空白，小写）。"""
    s = (text or "").strip()
    s = re.sub(r"[《》<>「」『』【】\[\]]", "", s)
    s = re.sub(r"（[^）]*）|\([^)]*\)", "", s)
    s = re.sub(r"[_-]*翻唱\.wav$", "", s, flags=re.IGNORECASE)
    # 去掉类似 "茶汤 郁可唯" 里紧跟空格的歌手词时，保留前段主歌名供同名聚合
    parts = [p for p in re.split(r"\s+", s.strip()) if p]
    base = parts[0] if parts else s
    return re.sub(r"\s+", "", base).lower()


def _parse_title_artist_from_stem(stem: str) -> tuple[str, str]:
    """从 `茶汤 郁可唯_翻唱.wav` 这类文件名提取 (title, artist)。"""
    clean = re.sub(r"_翻唱\.wav$", "", stem or "", flags=re.IGNORECASE).strip()
    parts = [p for p in re.split(r"\s+", clean) if p]
    if len(parts) >= 2:
        return parts[0], " ".join(parts[1:])
    return clean or "未命名翻唱", ""


def wav_duration(path: str) -> float:
    """快速读取 WAV 时长（秒），失败返回 0.0。"""
    try:
        with wave.open(path, "rb") as w:
            fr = float(w.getframerate() or 0)
            return round(w.getnframes() / fr, 2) if fr > 0 else 0.0
    except Exception:
        return 0.0


def _library_path(cover_dir: str) -> str:
    return os.path.join(cover_dir, LIBRARY_FILENAME)


def _dir_size_bytes(path: str) -> int:
    total = 0
    try:
        if os.path.isfile(path):
            return os.path.getsize(path)
        for root, _dirs, files in os.walk(path):
            for fn in files:
                try:
                    total += os.path.getsize(os.path.join(root, fn))
                except OSError:
                    pass
    except OSError:
        pass
    return total


def _make_track_id(title: str, artist: str, path: str) -> str:
    key = norm_song_key(title) or os.path.splitext(os.path.basename(path))[0]
    art = re.sub(r"\s+", "", (artist or "").strip()).lower()
    return f"{key}__{art}" if art else key


def _scan_existing_finals(cover_dir: str) -> list[dict]:
    """扫描 cover_dir 中所有 `*_翻唱.wav`，按 norm_song_key 去重只保留最新一份。"""
    if not cover_dir or not os.path.isdir(cover_dir):
        return []
    by_key: dict[str, tuple[float, dict]] = {}
    for entry in os.scandir(cover_dir):
        if not entry.is_dir():
            continue
        if any(entry.name.lower().startswith(p) for p in _EXPERIMENT_PREFIXES):
            continue
        finals = [
            f.path for f in os.scandir(entry.path)
            if f.is_file() and f.name.endswith(_FINAL_SUFFIX)
        ]
        if not finals:
            continue
        wav_path = max(finals, key=lambda p: os.path.getmtime(p))
        mtime = os.path.getmtime(wav_path)
        title, artist = _parse_title_artist_from_stem(os.path.basename(wav_path))
        key = norm_song_key(title)
        item = {
            "id": _make_track_id(title, artist, wav_path),
            "title": title,
            "artist": artist,
            "path": os.path.abspath(wav_path),
            "duration": wav_duration(wav_path),
            "lyrics": "",
            "content_type": "song_cover",
            "created_at": mtime,
        }
        prev = by_key.get(key)
        if prev is None or mtime > prev[0]:
            by_key[key] = (mtime, item)
    tracks = [v[1] for v in by_key.values()]
    tracks.sort(key=lambda t: float(t.get("created_at") or 0), reverse=True)
    return tracks


def load_library(cover_dir: str) -> list[dict]:
    """加载曲库列表（自动剔除失效文件；首次无索引时自动扫描生成）。"""
    if not cover_dir or not os.path.isdir(cover_dir):
        return []
    idx_path = _library_path(cover_dir)
    if not os.path.exists(idx_path):
        tracks = _scan_existing_finals(cover_dir)
        if tracks:
            save_library(cover_dir, tracks)
        return tracks
    data = json_store.load(idx_path, {}) or {}
    raw = data.get("tracks") if isinstance(data, dict) else []
    if not isinstance(raw, list):
        return []
    valid = []
    changed = False
    for t in raw:
        if not isinstance(t, dict):
            changed = True
            continue
        p = t.get("path") or ""
        if not p or not os.path.isfile(p):
            changed = True
            continue
        if not t.get("duration"):
            t = dict(t)
            t["duration"] = wav_duration(p)
            changed = True
        if t.get("content_type") != "song_cover":
            t = dict(t)
            t["content_type"] = "song_cover"
            changed = True
        raw_lyr = t.get("lyrics") or ""
        if raw_lyr:
            try:
                from petcore.island.lyrics import _split_glued_lyric_line
                cleaned = "\n".join(
                    ln for line in raw_lyr.splitlines()
                    for ln in _split_glued_lyric_line(line)
                )
                if cleaned and cleaned != raw_lyr:
                    t = dict(t)
                    t["lyrics"] = cleaned
                    changed = True
            except Exception:
                pass
        valid.append(t)
    if changed:
        save_library(cover_dir, valid)
    return valid


def save_library(cover_dir: str, tracks: list[dict]) -> bool:
    """原子保存曲库索引。"""
    if not cover_dir:
        return False
    os.makedirs(cover_dir, exist_ok=True)
    payload = {"version": 1, "updated_at": time.time(), "tracks": list(tracks)}
    json_store.save(_library_path(cover_dir), payload)
    return True


def clean_intermediates_in_dir(out_dir: str, keep_wav: str, mp3_path: str = "") -> int:
    """清理单次翻唱目录中除成品 wav 以外的中间产物与临时原曲 mp3，返回释放字节数。"""
    freed = 0
    keep_abs = os.path.abspath(keep_wav) if keep_wav else ""
    if out_dir and os.path.isdir(out_dir):
        for entry in list(os.scandir(out_dir)):
            if os.path.abspath(entry.path) == keep_abs:
                continue
            freed += _dir_size_bytes(entry.path)
            try:
                if entry.is_dir():
                    shutil.rmtree(entry.path, ignore_errors=True)
                else:
                    os.remove(entry.path)
            except OSError:
                pass
    if mp3_path and os.path.isfile(mp3_path) and os.path.abspath(mp3_path) != keep_abs:
        freed += _dir_size_bytes(mp3_path)
        try:
            os.remove(mp3_path)
        except OSError:
            pass
    return freed


def _remove_track_storage(cover_dir: str, wav_path: str) -> int:
    """安全删除一条曲目对应的目录或文件（仅限 cover_dir 内部）。"""
    if not cover_dir or not wav_path:
        return 0
    root_abs = os.path.abspath(cover_dir)
    wav_abs = os.path.abspath(wav_path)
    if not wav_abs.startswith(root_abs + os.sep):
        return 0
    parent = os.path.dirname(wav_abs)
    target = parent if parent != root_abs else wav_abs
    freed = _dir_size_bytes(target)
    try:
        if os.path.isdir(target):
            shutil.rmtree(target, ignore_errors=True)
        elif os.path.isfile(target):
            os.remove(target)
    except OSError:
        pass
    return freed


def register_track(
    cover_dir: str,
    path: str,
    title: str = "",
    artist: str = "",
    lyrics: str = "",
    dedup: bool = True,
) -> dict:
    """登记成品曲目到 library.json；dedup=True 时自动删除同名旧版。"""
    if not cover_dir or not path or not os.path.isfile(path):
        return {}
    wav_abs = os.path.abspath(path)
    p_title, p_artist = _parse_title_artist_from_stem(os.path.basename(wav_abs))
    final_title = (title or "").strip() or p_title
    final_artist = (artist or "").strip() or p_artist
    key = norm_song_key(final_title)
    tracks = load_library(cover_dir)

    kept = []
    old_lyrics = ""
    for t in tracks:
        same_path = os.path.abspath(t.get("path") or "") == wav_abs
        same_song = bool(key) and norm_song_key(t.get("title") or "") == key
        if same_path or (dedup and same_song):
            if not old_lyrics and t.get("lyrics"):
                old_lyrics = str(t.get("lyrics"))
            if not same_path and dedup:
                _remove_track_storage(cover_dir, t.get("path") or "")
            continue
        kept.append(t)

    entry = {
        "id": _make_track_id(final_title, final_artist, wav_abs),
        "title": final_title,
        "artist": final_artist,
        "path": wav_abs,
        "duration": wav_duration(wav_abs),
        "lyrics": (lyrics or "").strip() or old_lyrics,
        "content_type": "song_cover",
        "created_at": os.path.getmtime(wav_abs),
    }
    kept.insert(0, entry)
    save_library(cover_dir, kept)
    return entry


_SNIPPET_TITLE_RE = re.compile(r"片段|试听|\d+\s*秒")


def _is_snippet_track(t: dict) -> bool:
    """片段版翻唱（标题带「47秒/片段/试听」）不应被当成「已唱过」。"""
    return bool(_SNIPPET_TITLE_RE.search(str(t.get("title") or "")))


def find_track(cover_dir: str, query: str) -> dict | None:
    """按歌名/歌手模糊查找已翻唱曲目；空 query 返回最新一首。查找时跳过片段版。"""
    tracks = load_library(cover_dir)
    if not tracks:
        return None
    q_raw = (query or "").strip()
    if not q_raw:
        return tracks[0]
    tracks = [t for t in tracks if not _is_snippet_track(t)]
    q_key = norm_song_key(q_raw)
    q_low = re.sub(r"\s+", "", q_raw).lower()
    for t in tracks:
        if q_key and norm_song_key(t.get("title") or "") == q_key:
            return t
    for t in tracks:
        combo = re.sub(r"\s+", "", f"{t.get('title', '')}{t.get('artist', '')}").lower()
        t_low = re.sub(r"\s+", "", t.get("title") or "").lower()
        if (q_low and (q_low in combo or (t_low and t_low in q_low))):
            return t
    return None


def delete_track(cover_dir: str, track_id: str) -> bool:
    """从曲库删除指定曲目并移除磁盘文件。"""
    tracks = load_library(cover_dir)
    removed = False
    kept = []
    for t in tracks:
        if t.get("id") == track_id or t.get("path") == track_id:
            _remove_track_storage(cover_dir, t.get("path") or "")
            removed = True
        else:
            kept.append(t)
    if removed:
        save_library(cover_dir, kept)
    return removed


def _extract_chat_meta_and_relink(
    chats_path: str,
    redirect_map: dict[str, str],
) -> tuple[int, dict[str, str]]:
    """重定向 chats.json 中指向已删旧版的路径，并顺手提取已有歌词映射。"""
    lyrics_by_key: dict[str, str] = {}
    if not chats_path or not os.path.isfile(chats_path):
        return 0, lyrics_by_key
    data = json_store.load(chats_path, None)
    if not isinstance(data, dict):
        return 0, lyrics_by_key
    norm_map = {os.path.normcase(os.path.abspath(k)): v for k, v in redirect_map.items()}
    relinked = 0
    sessions = data.get("sessions") if isinstance(data.get("sessions"), list) else []
    for sess in sessions:
        msgs = sess.get("messages") if isinstance(sess, dict) else None
        if not isinstance(msgs, list):
            continue
        for msg in msgs:
            if not isinstance(msg, dict):
                continue
            vp = msg.get("voice") or ""
            if not vp:
                continue
            nvp = os.path.normcase(os.path.abspath(vp))
            if nvp in norm_map:
                msg["voice"] = norm_map[nvp]
                relinked += 1
                vp = msg["voice"]
            if vp.endswith(_FINAL_SUFFIX):
                title, _art = _parse_title_artist_from_stem(os.path.basename(vp))
                key = norm_song_key(title)
                vt = (msg.get("voice_text") or "").strip()
                if key and vt and len(vt) > len(lyrics_by_key.get(key, "")):
                    lyrics_by_key[key] = vt
    if relinked > 0:
        json_store.save(chats_path, data)
    return relinked, lyrics_by_key


def cleanup_cover_dir(
    cover_dir: str,
    chats_path: str = "",
    drop_experiments: bool = True,
) -> dict:
    """一键去重并清理翻唱目录：保留每首歌最新 1 份成品，删除旧版/半成品/中间产物/实验目录。"""
    res = {
        "kept": 0, "removed_dirs": 0, "removed_files": 0,
        "freed_bytes": 0, "relinked_msgs": 0, "tracks": [],
    }
    if not cover_dir or not os.path.isdir(cover_dir):
        return res

    old_lyrics_by_key = {
        norm_song_key(t.get("title") or ""): t.get("lyrics") or ""
        for t in load_library(cover_dir) if t.get("lyrics")
    }
    groups: dict[str, list[tuple[float, str, str]]] = {}

    for entry in list(os.scandir(cover_dir)):
        if entry.is_file():
            if entry.name == LIBRARY_FILENAME:
                continue
            res["freed_bytes"] += _dir_size_bytes(entry.path)
            res["removed_files"] += 1
            try:
                os.remove(entry.path)
            except OSError:
                pass
            continue
        if not entry.is_dir():
            continue
        if drop_experiments and any(entry.name.lower().startswith(p) for p in _EXPERIMENT_PREFIXES):
            res["freed_bytes"] += _dir_size_bytes(entry.path)
            res["removed_dirs"] += 1
            shutil.rmtree(entry.path, ignore_errors=True)
            continue
        finals = [
            f.path for f in os.scandir(entry.path)
            if f.is_file() and f.name.endswith(_FINAL_SUFFIX)
        ]
        if not finals:
            res["freed_bytes"] += _dir_size_bytes(entry.path)
            res["removed_dirs"] += 1
            shutil.rmtree(entry.path, ignore_errors=True)
            continue
        wav_path = max(finals, key=lambda p: os.path.getmtime(p))
        title, _art = _parse_title_artist_from_stem(os.path.basename(wav_path))
        key = norm_song_key(title) or entry.name.lower()
        groups.setdefault(key, []).append((os.path.getmtime(wav_path), entry.path, wav_path))

    redirect_map: dict[str, str] = {}
    tracks: list[dict] = []
    for key, items in groups.items():
        items.sort(key=lambda x: x[0], reverse=True)
        keep_mtime, keep_dir, keep_wav = items[0]
        keep_abs = os.path.abspath(keep_wav)
        res["freed_bytes"] += clean_intermediates_in_dir(keep_dir, keep_abs)
        for _mt, old_dir, old_wav in items[1:]:
            redirect_map[os.path.abspath(old_wav)] = keep_abs
            res["freed_bytes"] += _dir_size_bytes(old_dir)
            res["removed_dirs"] += 1
            shutil.rmtree(old_dir, ignore_errors=True)
        title, artist = _parse_title_artist_from_stem(os.path.basename(keep_abs))
        tracks.append({
            "id": _make_track_id(title, artist, keep_abs),
            "title": title,
            "artist": artist,
            "path": keep_abs,
            "duration": wav_duration(keep_abs),
            "lyrics": old_lyrics_by_key.get(key, ""),
            "content_type": "song_cover",
            "created_at": keep_mtime,
        })

    relinked, chat_lyrics = _extract_chat_meta_and_relink(chats_path, redirect_map)
    res["relinked_msgs"] = relinked
    for t in tracks:
        if not t.get("lyrics"):
            t["lyrics"] = chat_lyrics.get(norm_song_key(t.get("title") or ""), "")
    tracks.sort(key=lambda t: float(t.get("created_at") or 0), reverse=True)
    save_library(cover_dir, tracks)
    res["kept"] = len(tracks)
    res["tracks"] = tracks
    log(
        "[歌单] 清理完成：保留 %d 首，删目录 %d、删散文件 %d、释放 %.1f MB、修复聊天引用 %d 条"
        % (res["kept"], res["removed_dirs"], res["removed_files"],
           res["freed_bytes"] / 1048576.0, res["relinked_msgs"])
    )
    return res
