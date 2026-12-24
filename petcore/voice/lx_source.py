# -*- coding: utf-8 -*-
"""lx_source.py — 调用洛雪（LX Music）自定义音源拿音频直链。

## 为什么需要这个

洛雪本身没有「搜索/下载」API（只有播放控制和状态查询）。
但它的**音源脚本是纯 JS**，补齐 `globalThis.lx` 环境后可以直接调，
拿到 `musicUrl`（音频直链）。本模块就是把这件事封装起来。

## 用法

    import lx_source as LX
    songs = LX.search("起风了")            # [{"name","singer","songmid","source",...}]
    url = LX.music_url(song, quality="320k")

## 音源从哪来

`voice-server/lx-sources/*.js`（用户放进去的音源文件）。
也可以在设置里指定目录。找不到音源时 search() 返回空，由调用方回落网易云。

## 关于脚本自校验

部分音源脚本会算自己 rawScript 的 md5，与 npm 上的记录比对。
作者停更后这个值会失效（脚本更新了但 npm 没同步），
脚本就会报「FAILED」。本模块默认跳过这层校验（LX_SKIP_VERIFY=1），
因为桌宠只关心「能不能拿到直链」，不关心脚本是否被篡改
（音源本来就是用户自己提供的第三方脚本）。
"""
import json
import logging
import os
import re
import shutil
import subprocess
import tempfile

from petcore.timeouts import LYRICS_SEARCH, LYRICS_FALLBACK

_logger = logging.getLogger("dafeiyu")


def log(msg, level=logging.INFO):
    try:
        _logger.log(level, msg)
    except Exception:
        pass


# 音源脚本目录（支持外部插件目录：环境变量 → data/lx-sources → voice-server/lx-sources）
LX_SOURCE_DIR_NAME = os.path.join("voice-server", "lx-sources")
USER_LX_SOURCE_REL = os.path.join("data", "lx-sources")
RUNNER_NAME = "lx_source_runner.js"

# 已知能用的音源优先级（文件名关键词 → 分数，越高越先用）
_SOURCE_PRIORITY = (
    ("溯音", 100),
    ("非常刀", 95),
    ("念心", 90),
    ("野花", 80),
    ("xinghai", 70),
    ("fish-music", 60),
    ("HYWmusic", 55),
    ("聚合", 50),
)


def _app_dir():
    try:
        from petcore import consts as C
        return C.APP_DIR
    except Exception:
        return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _bundle_dir():
    try:
        from petcore import consts as C
        return getattr(C, "BUNDLE_DIR", None) or C.APP_DIR
    except Exception:
        return _app_dir()


def runner_path():
    """runner 脚本路径（优先程序目录，其次 bundle）。"""
    for base in (_app_dir(), _bundle_dir()):
        p = os.path.join(base, "tools", RUNNER_NAME)
        if os.path.isfile(p):
            return p
    return ""


def _has_js_files(path):
    if not path or not os.path.isdir(path):
        return False
    try:
        return any(f.lower().endswith(".js") for f in os.listdir(path))
    except OSError:
        return False


def sources_dir():
    """音源插件目录：优先环境变量 → 用户外部目录 data/lx-sources → 兼容旧 voice-server/lx-sources。"""
    env_dir = (os.environ.get("DFY_LX_SOURCES_DIR") or "").strip()
    if env_dir and os.path.isdir(env_dir):
        return env_dir
    cands = [
        os.path.join(_app_dir(), USER_LX_SOURCE_REL),
        os.path.join(_bundle_dir(), LX_SOURCE_DIR_NAME),
        os.path.join(_app_dir(), LX_SOURCE_DIR_NAME),
    ]
    for p in cands:
        if _has_js_files(p):
            return p
    for p in cands:
        if os.path.isdir(p):
            return p
    return cands[0]


def list_sources():
    """列出所有可用音源，按优先级排序。返回 [(路径, 分数)]。"""
    d = sources_dir()
    if not d or not os.path.isdir(d):
        return []
    out = []
    for name in os.listdir(d):
        if not name.lower().endswith(".js"):
            continue
        p = os.path.join(d, name)
        if not os.path.isfile(p):
            continue
        score = 0
        for kw, s in _SOURCE_PRIORITY:
            if kw.lower() in name.lower():
                score = max(score, s)
        out.append((p, score))
    out.sort(key=lambda x: (-x[1], x[0]))
    return out


def _node_exe():
    """找 node 可执行文件。"""
    for cand in ("node", "node.exe"):
        p = shutil.which(cand)
        if p:
            return p
    # 常见安装位置兜底
    for p in (r"C:\Program Files\nodejs\node.exe",
              r"C:\Program Files (x86)\nodejs\node.exe"):
        if os.path.isfile(p):
            return p
    return ""


def available():
    """音源功能是否可用（有 node + 有 runner + 有音源）。"""
    return bool(_node_exe() and runner_path() and list_sources())


def _run(args, timeout):
    """跑 runner，返回解析后的 JSON dict；失败返回 {"ok": False, "err": ...}。"""
    node = _node_exe()
    runner = runner_path()
    if not node:
        return {"ok": False, "err": "找不到 node（洛雪音源需要 Node.js）"}
    if not runner:
        return {"ok": False, "err": "找不到 %s" % RUNNER_NAME}
    env = dict(os.environ)
    # 跳过脚本自校验：作者停更后 npm 上的 md5 会失效，
    # 不跳过的话所有音源都会报 FAILED。
    env["LX_SKIP_VERIFY"] = "1"
    env["LX_EXPECT_MD5"] = env.get("LX_EXPECT_MD5", "")
    env.pop("LX_DEBUG", None)
    try:
        r = subprocess.run(
            [node, runner] + list(args),
            capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=timeout, env=env,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired:
        return {"ok": False, "err": "音源响应超时（%d 秒）" % timeout}
    except Exception as ex:
        return {"ok": False, "err": "%s: %s" % (type(ex).__name__, ex)}
    # 取最后一行**以 { 开头且能解析成 JSON** 的行。
    # 注意：音源脚本自己可能往 stdout 打日志（如「[非常刀] v4 已加载」），
    # 所以不能只看最后一行，要从后往前找第一个合法 JSON。
    for ln in reversed((r.stdout or "").split("\n")):
        ln = ln.strip()
        if not ln.startswith("{"):
            continue
        try:
            d = json.loads(ln)
        except ValueError:
            continue
        if isinstance(d, dict) and "ok" in d:
            return d
    tail = (r.stderr or r.stdout or "")[-200:]
    return {"ok": False, "err": "音源没有返回结果（exit=%s）%s" % (r.returncode, tail)}


_SNIPPET_RE = re.compile(r"片段|试听|\d+\s*秒")


def _is_snippet(item):
    """歌名带「47秒」「片段」「试听」等字样的是短片段，不适合翻唱。"""
    return bool(_SNIPPET_RE.search(str((item or {}).get("name") or "")))


def search(keyword, limit=5, timeout=LYRICS_SEARCH, _retry=True):
    """用音源搜歌。返回 [{"name","singer","songmid","source","raw",...}]。

    依次尝试每个音源，取第一个含完整版的结果；某音源只有片段时继续换下一个，
    全部音源都只有片段才退回片段。全失败返回 []。
    """
    keyword = (keyword or "").strip()
    if not keyword:
        return []
    srcs = list_sources()
    if not srcs:
        return []
    snippet_fallback = []
    for path, _score in (srcs[:6] if _retry else srcs[:3]):  # 重试仅试前 3 个
        d = _run([path, "search", keyword], timeout)
        if not d.get("ok"):
            log("[音源] %s 搜索失败: %s"
                % (os.path.basename(path), str(d.get("err"))[:80]),
                logging.DEBUG)
            continue
        items = d.get("results") or []
        if not items:
            continue
        out = []
        for it in items[:limit]:
            it = dict(it)
            it["_source_file"] = path
            out.append(it)
        full = [it for it in out if not _is_snippet(it)]
        if full:
            log("[音源] %s 搜到 %d 首（完整版 %d）"
                % (os.path.basename(path), len(out), len(full)))
            return full
        log("[音源] %s 只搜到片段，换下一个音源" % os.path.basename(path))
        if not snippet_fallback:
            snippet_fallback = out
    # 带歌手名的关键词常只命中片段版：去掉歌手只用歌名重搜一次
    if snippet_fallback and _retry and len(keyword.split()) >= 2:
        title = keyword.rsplit(" ", 1)[0].strip()
        log("[音源] 仅片段，改用歌名「%s」重搜" % title)
        again = search(title, limit=limit, timeout=timeout, _retry=False)
        if again and not all(_is_snippet(it) for it in again):
            artist = keyword[len(title):].strip().lower()

            def _same_artist(it):
                s = str(it.get("singer") or "").lower()
                return bool(artist and s and (artist in s or s in artist))
            again = [it for it in again if not _is_snippet(it)]
            again.sort(key=lambda it: 0 if _same_artist(it) else 1)  # 稳定排序
            return again
    return snippet_fallback


def music_url(song, quality="320k", timeout=LYRICS_FALLBACK):
    """拿某首歌的音频直链。返回 (url, err)。"""
    if not isinstance(song, dict):
        return "", "song 不是字典"
    path = song.get("_source_file") or ""
    if not path or not os.path.isfile(path):
        # 没记录来源文件：按优先级重新试
        srcs = list_sources()
        if not srcs:
            return "", "没有可用音源"
        path = srcs[0][0]
    source = song.get("source") or "kw"
    raw = song.get("raw") or {}
    # 把 runner 需要的字段补齐（不同音源字段名不同，尽量都给）
    info = dict(raw) if isinstance(raw, dict) else {}
    for k in ("name", "singer", "songmid", "id", "albumName", "interval"):
        if k not in info and song.get(k):
            info[k] = song[k]
    if not info.get("songmid") and song.get("songmid"):
        info["songmid"] = song["songmid"]
    if not info.get("id") and song.get("songmid"):
        info["id"] = song["songmid"]

    # 写临时文件传参（命令行传长 JSON 容易被转义搞坏）
    tmp = None
    try:
        fd, tmp = tempfile.mkstemp(suffix=".json", prefix="lxmi_")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(info, f, ensure_ascii=False)
        d = _run([path, "url", source, "@" + tmp, quality], timeout)
        if not d.get("ok"):
            return "", str(d.get("err") or "音源没返回直链")
        url = d.get("url") or ""
        if not url:
            return "", "音源返回空地址"
        return url, ""
    finally:
        if tmp:
            try:
                os.remove(tmp)
            except OSError:
                pass
