# -*- coding: utf-8 -*-
"""lyrics.py — 联网搜索歌词（唱歌用）

数据源：网易云音乐公开接口
  1. 搜索歌曲 -> 拿到 song_id
  2. 用 song_id 取 LRC 歌词
  3. 清理时间轴/元信息，只留可唱的歌词行

失败时返回空，由调用方降级（让模型自己写）。
"""
import logging
import re
from petcore.timeouts import LYRICS_SEARCH, LYRICS_SHORT, LYRICS_FALLBACK, LYRICS_DOWNLOAD

_logger = logging.getLogger("dafeiyu")


def log(msg, level=logging.INFO):
    """与主程序一致的 log(text, level) 函数式接口。"""
    try:
        _logger.log(level, msg)
    except Exception:
        pass

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")
HEADERS = {"User-Agent": UA, "Referer": "https://music.163.com/"}

# GDStudio 聚合 API（音源提供，支持搜索/歌词/音频 URL）
GD_BASE = "https://music-api.gdstudio.xyz/api.php"
GD_HEADERS = {"User-Agent": UA}

# LRC 时间轴：[00:12.34]
_LRC_RE = re.compile(r"\[[\d:.]+\]")
# 元信息行（作词/作曲/编曲等）
_META_RE = re.compile(
    r"^\s*(作词|作曲|编曲|制作人|出品|发行|监制|混音|录音|吉他|贝斯|鼓|"
    r"和声|母带|OP|SP|ISRC|词|曲|Produced|Composed|Arranged|Mixed|"
    r"Recorded|Mastered|Written|Lyrics|Music)\s*[:：]", re.I)


# 版权/声明行
_BAD_VER_RE = re.compile(
    r"(伴奏|纯音乐|instrumental|karaoke|ktv|dj版|dj\b|remix|"
    r"live|现场|演唱会|钢琴版|吉他版|八音盒|铃声)", re.I)

# 常见女歌手优先表（用户未指定歌手时优先选女声原唱/翻唱，适配李诗雅女声音色）
_FEMALE_SINGERS = frozenset({
    "孙燕姿", "梁静茹", "邓紫棋", "g.e.m.", "g.e.m.邓紫棋", "王菲", "田馥甄", "hebe",
    "张韶涵", "刘若英", "莫文蔚", "蔡依林", "张惠妹", "陈粒", "郁可唯", "周笔畅",
    "张靓颖", "黄霄雲", "黄霄云", "单依纯", "容祖儿", "杨丞琳", "王心凌", "徐佳莹",
    "蔡健雅", "范玮琪", "郭静", "a-lin", "黄丽玲", "那英", "韩红", "陈绮贞", "戴佩妮",
    "刘惜君", "袁娅维", "张碧晨", "彭佳慧", "辛晓琪", "许茹芸", "林忆莲", "梅艳芳",
    "邓丽君", "杨千嬅", "薛凯琪", "卫兰", "谢安琪", "郑秀文", "卢巧音", "梁咏琪",
    "丁当", "庄心妍", "任然", "程响", "买辣椒也用券", "银临", "双笙", "洛天依",
    "曲婉婷", "弦子", "金莎", "卓依婷", "阿桑", "温岚", "萧亚轩", "戴爱玲", "詹雯婷",
    "s.h.e", "twins", "房东的猫", "孙盛希", "魏如萱", "艾怡良", "周慧敏", "叶倩文",
    "陈慧娴", "陈慧琳", "关淑怡", "彭羚", "范晓萱", "苏慧伦", "孟庭苇", "潘越云",
    "齐豫", "蔡琴", "凤飞飞", "甄妮", "李玟", "顺子", "蓝又时", "郭采洁", "曾沛慈",
    "陈芳语", "袁咏琳", "任素汐", "谭维维", "尚雯婕", "李宇春", "萨顶顶", "黄龄",
    "岑宁儿", "孙露", "谭艳", "梦然", "井迪", "王靖雯", "旺仔小乔", "希林娜依·高",
    "希林娜依高", "黄绮珊", "鞠婧祎", "刘亦菲", "冯提莫", "阿肆", "谢春花", "许飞",
    "何洁", "叶炫清", "赖美云", "段奥娟", "孟美岐", "吴宣仪", "宋雨琦", "蔡娜",
    "舒小耗纸", "iu", "taylor swift", "adele", "billie eilish", "ariana grande",
    "宇多田光", "滨崎步", "中岛美雪", "中岛美嘉", "aimer", "lisa", "yoasobi", "ado",
    "仓木麻衣", "坂井泉水", "zard", "花泽香菜", "鹿乃",
})

_MALE_SINGERS = frozenset({
    "李荣浩", "周杰伦", "林俊杰", "陈奕迅", "薛之谦", "陶喆", "王力宏", "许嵩",
    "汪苏泷", "毛不易", "张杰", "华晨宇", "周深", "林宥嘉", "杨宗纬", "萧敬腾",
    "曹格", "张学友", "刘德华", "黎明", "郭富城", "陈小春", "古巨基", "李克勤",
    "谭咏麟", "张国荣", "黄家驹", "beyond", "五月天", "任贤齐", "张信哲", "齐秦",
    "周华健", "李宗盛", "罗大佑", "伍佰", "朴树", "许巍", "赵雷", "李健", "刀郎",
    "胡彦斌", "潘玮柏", "罗志祥", "吴克群", "韦礼安", "周兴哲", "李圣杰", "光良",
    "品冠", "梁博", "郭顶", "郑润泽", "颜人中", "队长", "廖俊涛", "陆虎", "苏醒",
    "陈楚生", "张远", "王栎鑫", "蔡徐坤", "鹿晗", "张艺兴", "肖战", "王一博",
    "易烊千玺", "王俊凯", "王源", "胡夏", "方大同", "张敬轩", "游鸿明", "霍尊",
})


def _artist_gender_rank(artist_text):
    """女歌手=0，未知/组合=1，男歌手=2。"""
    if not artist_text:
        return 1
    parts = [p.strip().lower() for p in re.split(r"[/、,&，]+", artist_text) if p.strip()]
    if any(p in _FEMALE_SINGERS for p in parts) or "女" in artist_text:
        return 0
    if parts and all(p in _MALE_SINGERS for p in parts):
        return 2
    return 1


def _rank_songs(songs, query, artist_key="artist"):
    """按匹配度 + 女歌手优先排序候选曲目。

    规则：
      1. 用户在 query 里明确写了歌手名时，优先命中该歌手；
      2. 歌名精确匹配优先于模糊包含；
      3. 过滤/降权伴奏、Live、DJ、翻奏等非标准人声版（除非用户明确要求）；
      4. 未指定歌手时，女歌手(0) > 未知(1) > 男歌手(2)。
    """
    q_low = (query or "").strip().lower()
    want_bad = bool(_BAD_VER_RE.search(q_low))

    def _key(item):
        idx, s = item
        name = (s.get("name") or "").strip()
        artist = (s.get(artist_key) or s.get("singer") or "").strip()
        n_low = name.lower()
        a_parts = [p.strip().lower() for p in re.split(r"[/、,&，]+", artist) if len(p.strip()) >= 2]
        explicit_artist = 0 if any(p in q_low for p in a_parts) else 1
        if n_low and (n_low == q_low or n_low in q_low):
            title_rank = 0
        elif n_low and q_low and q_low in n_low:
            title_rank = 1
        else:
            title_rank = 2
        bad_ver = 0 if (want_bad or not _BAD_VER_RE.search(name)) else 1
        gender = _artist_gender_rank(artist)
        return (explicit_artist, title_rank, bad_ver, gender, len(n_low), idx)

    return [s for _, s in sorted(enumerate(songs), key=_key)]


# 粘连歌词行拆句：在常见句首连接词前切开（如「心已麻假如说钢铁磨成针」）
_GLUED_CLAUSE_RE = re.compile(
    r"(?<=[\u4e00-\u9fff])(?=(?:假如说|只要|可惜|要是|就算|如果|于是|因为|虽然|哪怕|无论))"
)


def _split_glued_lyric_line(line):
    """清洗粘连的 LRC 行：拆开挤在同一行里的多个乐句，保持一行一句便于阅读。"""
    s = re.sub(r"\s+", " ", str(line or "")).strip()
    if not s:
        return []
    pieces = []
    # 先按长行里的自然空格拆句（不破坏英文短语）
    if re.search(r"[\u4e00-\u9fff]", s) and len(s) > 16 and " " in s:
        space_parts = [p.strip() for p in s.split(" ") if p.strip()]
        if len(space_parts) >= 2 and all(len(p) >= 2 for p in space_parts):
            pieces.extend(space_parts)
        else:
            pieces.append(s)
    else:
        pieces.append(s)
    out = []
    for piece in pieces:
        start = 0
        for m in _GLUED_CLAUSE_RE.finditer(piece):
            pos = m.start()
            if pos - start >= 3:
                part = piece[start:pos].strip()
                if part:
                    out.append(part)
                start = pos
        tail = piece[start:].strip()
        if tail:
            out.append(tail)
    return out


def _clean_lrc(lrc_text):
    """LRC -> 纯歌词行（去时间轴、去元信息、去空行）。"""
    if not lrc_text:
        return []
    out = []
    for raw in lrc_text.splitlines():
        line = _LRC_RE.sub("", raw).strip()
        if not line:
            continue
        if _META_RE.match(line):
            continue
        # 制作人员行：含冒号且不是歌词（冒号后是英文名/编号等）
        if ":" in line or "：" in line:
            head = re.split(r"[:：]", line, 1)[0].strip()
            # 冒号前是常见制作术语 -> 丢弃
            if re.search(r"(Engineer|Studio|Arrangement|Vocals|Vocals|"
                         r"Producer|Guitar|Bass|Drum|Piano|Strings|"
                         r"ISRC|OP|SP|Recording|Mixing|Mastering|"
                         r"作词|作曲|编曲|制作|监制|混音|录音|出品|发行|"
                         r"和声|母带|吉他|贝斯|鼓|词|曲)", head, re.I):
                continue
        # 纯英文行（没有中文）且含冒号/斜杠 -> 大概率是元信息
        if re.match(r"^[A-Za-z0-9\s/&:().,'\-]+$", line) and not re.search(r"[\u4e00-\u9fff]", line):
            continue
        # 版权/声明行
        if re.match(r"^[（(]?未经许可", line) or "不得翻唱" in line:
            continue
        out.extend(_split_glued_lyric_line(line))
    return out


def search_gd(keyword, limit=5, timeout=LYRICS_SEARCH):
    """用 GDStudio 聚合 API 搜歌。返回 [{"id","name","artist"}]。"""
    import requests
    try:
        s = requests.Session()
        s.trust_env = True
        r = s.get(GD_BASE, params={
            "types": "search", "source": "netease",
            "name": keyword, "count": limit,
        }, headers=GD_HEADERS, timeout=timeout)
        data = r.json()
    except Exception as ex:
        log("[歌词] GD搜索失败: %s: %s" % (type(ex).__name__, ex))
        return []
    if not isinstance(data, list):
        return []
    out = []
    for x in data:
        artists = x.get("artist")
        if isinstance(artists, list):
            artists = "/".join(artists)
        out.append({"id": x.get("id"), "name": x.get("name") or "",
                    "artist": artists or ""})
    return out


def fetch_gd_lyric(song_id, timeout=LYRICS_SEARCH):
    """用 GDStudio 取歌词（LRC）。失败返回空串。"""
    import requests
    try:
        s = requests.Session()
        s.trust_env = True
        r = s.get(GD_BASE, params={
            "types": "lyric", "source": "netease", "id": song_id,
        }, headers=GD_HEADERS, timeout=timeout)
        d = r.json()
    except Exception as ex:
        log("[歌词] GD歌词失败: %s: %s" % (type(ex).__name__, ex))
        return ""
    if isinstance(d, dict):
        return d.get("lyric") or d.get("lrc") or ""
    if isinstance(d, str):
        return d
    return ""


def fetch_gd_url(song_id, br=128, timeout=LYRICS_SHORT):
    """用 GDStudio 取音频 URL。失败返回空串。"""
    import requests
    try:
        s = requests.Session()
        s.trust_env = True
        r = s.get(GD_BASE, params={
            "types": "url", "source": "netease", "id": song_id, "br": br,
        }, headers=GD_HEADERS, timeout=timeout)
        d = r.json()
    except Exception as ex:
        log("[歌词] GD音频失败: %s: %s" % (type(ex).__name__, ex))
        return ""
    if isinstance(d, dict):
        return d.get("url") or ""
    return ""


def search(keyword, limit=5, timeout=LYRICS_SEARCH):
    """搜索歌曲。返回 [{"id","name","artist"}, ...]。"""
    import requests
    try:
        s = requests.Session()
        s.trust_env = True       # 走系统代理（网易云在国内，通常直连）
        r = s.post(
            "https://music.163.com/api/search/get/",
            data={"s": keyword, "type": 1, "limit": limit, "offset": 0},
            headers=HEADERS, timeout=timeout)
        data = r.json()
    except Exception as ex:
        log("[歌词] 搜索失败: %s: %s" % (type(ex).__name__, ex))
        return []
    songs = (data.get("result") or {}).get("songs") or []
    out = []
    for x in songs:
        artists = "/".join(a.get("name", "") for a in (x.get("artists") or []))
        out.append({"id": x.get("id"), "name": x.get("name") or "",
                    "artist": artists})
    return out


def fetch(song_id, timeout=LYRICS_SEARCH):
    """取歌词原文（LRC）。失败返回空串。"""
    import requests
    try:
        s = requests.Session()
        s.trust_env = True
        r = s.get(
            "https://music.163.com/api/song/lyric",
            params={"id": song_id, "lv": 1, "kv": 1, "tv": -1},
            headers=HEADERS, timeout=timeout)
        return (r.json().get("lrc") or {}).get("lyric") or ""
    except Exception as ex:
        log("[歌词] 取歌词失败: %s: %s" % (type(ex).__name__, ex))
        return ""


def get_lyrics(query, max_lines=0, timeout=LYRICS_SEARCH):
    """按查询词搜歌词。返回 (song_name, artist, [歌词行])。

    max_lines <= 0 时返回完整歌词；找不到返回 ("", "", [])。
    """
    query = (query or "").strip()
    if not query:
        return "", "", []
    # 优先 GDStudio（音源提供，支持搜索+歌词+音频）
    songs = search_gd(query, limit=10, timeout=timeout)
    use_gd = bool(songs)
    if not use_gd:
        songs = search(query, limit=10, timeout=timeout)
    # 搜不到就拆词重试（"周杰伦 稻香" -> "稻香"）
    if not songs:
        parts = re.split(r"[\s,，、/]+", query)
        for part in sorted(parts, key=len, reverse=True):
            if len(part) >= 2:
                songs = search(part, limit=10, timeout=timeout)
                if songs:
                    log("[歌词] 拆词重搜：%r" % part)
                    break
    if not songs:
        return "", "", []
    # 遍历候选：女歌手优先，取第一个有「有效歌词」的
    best_order = _rank_songs(songs, query, artist_key="artist")
    for s in best_order:
        lrc = (fetch_gd_lyric(s["id"], timeout=timeout) if use_gd
               else fetch(s["id"], timeout=timeout))
        lines = _clean_lrc(lrc)
        # 有效歌词：至少 4 行，且平均行长合理（排除乱码/纯元信息）
        if len(lines) < 4:
            continue
        avg = sum(len(x) for x in lines) / float(len(lines))
        if avg < 4:
            continue
        out_lines = lines[:max_lines] if (max_lines and max_lines > 0) else lines
        log("[歌词] 命中：%s - %s（%d/%d 行）"
            % (s["name"], s["artist"], len(out_lines), len(lines)))
        return s["name"], s["artist"], out_lines
    return "", "", []


def _download_via_lx(query, out_path, br=320, timeout=LYRICS_DOWNLOAD):
    """用洛雪音源搜歌并下载。返回 (歌名, 歌手, 错误)。

    任何环节不可用都返回明确原因，调用方据此决定是否回落网易云。
    """
    try:
        from petcore.voice import lx_source as LX
    except Exception as ex:
        return "", "", "洛雪音源不可用（导入失败: %s）" % type(ex).__name__
    if not LX.available():
        return "", "", "洛雪音源不可用"

    try:
        songs = LX.search(query, limit=10, timeout=LYRICS_SEARCH)
    except Exception as ex:
        return "", "", "洛雪搜索失败: %s" % type(ex).__name__
    if not songs and " " in (query or "").strip():
        try:
            songs = LX.search(query.strip().split()[0], limit=10, timeout=LYRICS_SEARCH)
        except Exception:
            songs = []
    if not songs:
        return "", "", "洛雪搜不到这首歌"

    # 精确匹配 + 女歌手优先
    best = _rank_songs(songs, query, artist_key="singer")[0]

    quality = "320k" if int(br or 320) >= 320 else "128k"
    try:
        url, err = LX.music_url(best, quality=quality, timeout=LYRICS_FALLBACK * 6)
    except Exception as ex:
        return "", "", "洛雪取直链失败: %s" % type(ex).__name__
    if err or not url:
        return "", "", "洛雪取直链失败: %s" % (err or "空地址")

    import requests
    try:
        s = requests.Session()
        s.trust_env = True
        r = s.get(url, headers={"User-Agent": UA}, timeout=timeout, stream=True)
        if r.status_code != 200:
            return "", "", "洛雪下载失败 HTTP %s" % r.status_code
        total = 0
        with open(out_path, "wb") as f:
            for chunk in r.iter_content(65536):
                if chunk:
                    f.write(chunk)
                    total += len(chunk)
        if total < 10000:
            return "", "", "洛雪下载文件太小（%d 字节）" % total
        name = best.get("name") or query
        artist = best.get("singer") or ""
        log("[歌词] 洛雪音源已下载 %s - %s（%.1f MB，%s）"
            % (name, artist, total / 1024 / 1024, quality))
        return name, artist, ""
    except Exception as ex:
        return "", "", "洛雪下载异常: %s: %s" % (type(ex).__name__, ex)


def download_song(query, out_path, br=320, timeout=LYRICS_DOWNLOAD):
    """按歌名下载音频到 out_path。返回 (歌名, 歌手, 错误)。

    用于做 AI 翻唱（UVR5 分离 + RVC 换音色）。

    下载顺序（2026-12 起）：
      1. 洛雪音源（用户自备的音源脚本，音质更好、接口更稳）
      2. 网易云 / GDStudio 聚合（兜底）

    洛雪音源需要 Node.js + voice-server/lx-sources/ 下有音源文件，
    缺任一条件就跳过，不影响原有下载路径。
    """
    import requests

    # ---- ① 洛雪音源优先 ----
    name, artist, err = _download_via_lx(query, out_path, br, timeout)
    if not err:
        return name, artist, ""
    lx_err = err      # 记下洛雪失败原因，最终都失败时一起报

    # ---- ② 原有路径兜底 ----
    songs = search_gd(query, limit=10, timeout=LYRICS_SHORT)
    if not songs:
        songs = search(query, limit=10, timeout=LYRICS_SHORT)
    if not songs:
        if lx_err and lx_err != "洛雪音源不可用":
            return "", "", "搜不到这首歌（洛雪音源：%s）" % lx_err
        return "", "", "搜不到这首歌"
    # 精确匹配 + 女歌手优先
    best = _rank_songs(songs, query, artist_key="artist")[0]
    link = fetch_gd_url(best["id"], br=br, timeout=LYRICS_FALLBACK)
    if not link:
        return "", "", "拿不到音频链接"
    try:
        s = requests.Session()
        s.trust_env = True
        r = s.get(link, headers={"User-Agent": UA}, timeout=timeout, stream=True)
        if r.status_code != 200:
            return "", "", "下载失败 HTTP %s" % r.status_code
        total = 0
        with open(out_path, "wb") as f:
            for chunk in r.iter_content(65536):
                if chunk:
                    f.write(chunk)
                    total += len(chunk)
        if total < 10000:
            return "", "", "文件太小（%d 字节）" % total
        log("[歌词] 已下载 %s - %s（%.1f MB）"
            % (best["name"], best["artist"], total / 1024 / 1024))
        return best["name"], best["artist"], ""
    except Exception as ex:
        return "", "", "%s: %s" % (type(ex).__name__, ex)


def build_sing_text(query, max_lines=0):
    """把歌词拼成适合合成/展示的完整文本（一句一行）。

    返回 (text, song_name, artist)；失败返回 ("", "", "")。
    """
    name, artist, lines = get_lyrics(query, max_lines=max_lines)
    if not lines:
        return "", "", ""
    return "\n".join(lines), name, artist
