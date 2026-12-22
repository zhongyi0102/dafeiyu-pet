# -*- coding: utf-8 -*-
"""pet_voice.py — 桌宠语音（Edge-TTS → RVC 转换 → 播放）

架构：
  桌宠 exe（小） ──HTTP──▶ 外部 RVC 推理服务（另一台机器/本机另一个 venv）
                            └─ Edge-TTS 生成 → xiaoxiao.safetensors 转换 → 返回 wav

桌宠侧只做三件事：
  1. 组装文本，POST 给语音服务
  2. 拿回 wav（字节）
  3. 用 Qt 自带能力播放（QSoundEffect / QMediaPlayer）
服务不可用时静默降级（不弹气泡不影响文字气泡）。

配置存在 config.json 的 voice 字段：
  {"enabled": false, "url": "http://127.0.0.1:9880",
   "timeout": 20, "volume": 80}
"""
import io
import os
import json
import logging
import tempfile
import time
from petcore.timeouts import PROBE_HTTP, PORT_CHECK, TTS_GPT, TTS_VOX
from petcore.timeouts import PROC_SHORT, PROC_STOP, PROBE_HTTP_SHORT, TTS_RVC

_logger = logging.getLogger("dafeiyu")


def log(msg, level=logging.INFO):
    """与主程序 桌宠.py 的 log() 签名保持一致：log(text, level)。

    注意：这里必须是**函数**，不能是 Logger 对象——调用方按 log("...") 用。
    """
    try:
        _logger.log(level, msg)
    except Exception:
        pass

DEFAULT_VOICE_CFG = {
    "enabled": False,          # 默认关（外部服务没搭好前不请求）
    # engine: "edge"   = Edge-TTS + RVC（快，2 秒）
    #         "voxcpm" = VoxCPM2 直出（慢，约 3 分钟，48kHz 高音质）
    #         "yin1"   = GPT-SoVITS 直出（CPU 下约为音频时长的 1.5 倍，
    #                    离线、不需 Edge-TTS，音色由 GPT-SoVITS 模型决定）
    "engine": "edge",
    "url": "http://127.0.0.1:9880",        # RVC 服务
    "vox_url": "http://127.0.0.1:9881",    # VoxCPM2 服务
    "gpt_url": "http://127.0.0.1:9882",    # GPT-SoVITS 服务（yin1 音色）
    "vox_steps": 24,                       # VoxCPM 推理步数（少=快）
    "vox_control": "",                     # 空=用服务端默认音色描述
    # SoVITS 音色模型（决定音色，服务端读）。相对路径按项目根解析。
    # 融合模型：voice-server\refs\voice-models-blend\blend_a50.pth
    #   a00=纯yin1  a25/a50/a75=渐变  a100=纯清秋
    "sovits_path": "",
    # GPT（s1）语调模型。留空 = 服务端默认 yin1.ckpt。
    # 换音色时 s1/s2 要成对切，否则语调与音色不匹配。
    "gpt_path": "",
    # 情绪参考音频目录。留空 = 服务端默认 emotion-refs。
    # 目录名含 lisy 时服务端自动切到 lisY 的参考文本表。
    "emotion_dir": "",
    # 单一音色模式下的参考文本（与 sovits_path 配套）。
    # 留空 = 服务端按 REF_TEXT 默认；给了就透传给服务端。
    "ref_text": "",
    # 流式播放：边合成边播，首音更快（仅 engine=yin1 生效）
    "stream": True,
    # 聊天回复形式（聊天窗口顶栏开关切换）：
    #   True  = 语音：回复只出语音条，不出文字气泡
    #   False = 文字：只出文字气泡，不出声
    # 「唱/念」等明确要求仍走语音，不受此开关限制
    "chat_voice_reply": False,
    # 聊天语音条自动播放：开启时边合成边播（首音更快），播完仍落盘保留语音条
    "chat_voice_autoplay": True,
    # 提醒/待办语音轻播报（免打扰时段自动静音）
    "remind_voice": True,
    # 语音语速（0.85~1.10，默认 0.96，实时透传 9882）
    "speed": 0.96,
    "timeout": 20,
    "volume": 80,              # 0~100
}


def normalize_voice_cfg(raw):
    d = dict(DEFAULT_VOICE_CFG)
    if not isinstance(raw, dict):
        return d
    if isinstance(raw.get("enabled"), bool):
        d["enabled"] = raw["enabled"]
    if isinstance(raw.get("url"), str) and raw["url"].strip():
        d["url"] = raw["url"].strip().rstrip("/")
    if isinstance(raw.get("vox_url"), str) and raw["vox_url"].strip():
        d["vox_url"] = raw["vox_url"].strip().rstrip("/")
    if isinstance(raw.get("gpt_url"), str) and raw["gpt_url"].strip():
        d["gpt_url"] = raw["gpt_url"].strip().rstrip("/")
    eng = raw.get("engine")
    if eng in ("edge", "voxcpm", "yin1", "cosyvoice", "indextts", "minimax", "fish"):
        d["engine"] = eng
    if isinstance(raw.get("vox_control"), str):
        d["vox_control"] = raw["vox_control"]
    if isinstance(raw.get("sovits_path"), str):
        d["sovits_path"] = raw["sovits_path"].strip()
    # 音色配套：s1 语调模型 / 情绪参考目录 / 参考文本。
    # 不认这三个字段时会被丢弃，服务端只能吃默认值——
    # 换 lisY 音色后仍读 yin1 的 ref9s.wav，导致 500「not exists」。
    for _k in ("gpt_path", "emotion_dir", "ref_text"):
        if isinstance(raw.get(_k), str):
            d[_k] = raw[_k].strip()
    if isinstance(raw.get("stream"), bool):
        d["stream"] = raw["stream"]
    if isinstance(raw.get("chat_voice_reply"), bool):
        d["chat_voice_reply"] = raw["chat_voice_reply"]
    if isinstance(raw.get("chat_voice_autoplay"), bool):
        d["chat_voice_autoplay"] = raw["chat_voice_autoplay"]
    if isinstance(raw.get("remind_voice"), bool):
        d["remind_voice"] = raw["remind_voice"]
    try:
        if raw.get("speed") is not None:
            d["speed"] = round(max(0.85, min(1.10, float(raw["speed"]))), 2)
    except Exception:
        pass
    for k in ("timeout", "volume", "vox_steps"):
        try:
            d[k] = int(raw.get(k, d[k]))
        except Exception:
            pass
    d["timeout"] = max(5, min(120, d["timeout"]))
    d["volume"] = max(0, min(100, d["volume"]))
    d["vox_steps"] = max(4, min(60, d["vox_steps"]))
    from petcore.voice.expressive import normalize_expressive_cfg
    from petcore.voice.fish_tts import normalize_fish_cfg
    return normalize_fish_cfg(raw, normalize_expressive_cfg(raw, d))


# 唱歌/发声意图的关键词（只有命中这些才用语音，日常一律文字）
# 唱歌类触发词：命中这些才会走「翻唱流水线」（搜歌+下载+换音色）
_SING_WORDS = (
    "唱", "唱歌", "唱首", "唱一句", "来一首", "来首", "哼一首", "哼首",
    "哼个", "哼一段", "唱一段", "唱个", "唱歌给我听", "翻唱",
)

# 说话/念台词类触发词：命中走「普通 TTS」（几秒出声，不搜歌）
_SPEAK_WORDS = (
    "语音", "语言", "读出来", "念念", "念一下", "念一段", "念给我听",
    "说给我听", "说句话", "说一句", "说话", "开口",
)

# 两组合并：命中任意一组就走语音链路（is_sing_request 用）
_VOICE_WORDS = _SING_WORDS + _SPEAK_WORDS


_ACTION_RE = None   # 延迟编译


def strip_actions(text):
    """剥掉括号舞台动作：（捂脸）（小声）【表情】等。

    唱歌/念台词时这些指令不该被念出来。全剥完为空则返回空串。
    """
    global _ACTION_RE
    if _ACTION_RE is None:
        import re
        _ACTION_RE = re.compile(
            r"[（(【\[][^（）()【\]】]{0,40}[）)】\]]")
    t = _ACTION_RE.sub("", text or "")
    if not t:
        return ""
    # 保留换行（歌词要一句一行），只压缩行内多余空格和空行
    lines = [" ".join(ln.split()) for ln in t.splitlines()]
    return "\n".join(ln for ln in lines if ln).strip()


# 疑问句式：这类话不是在点歌，是在问语音功能/找语音在哪。
# 命中这些就不当成唱歌请求。
_SING_QUESTION_WORDS = (
    "语音呢", "语音在哪", "语音在那里", "语音在哪儿", "语音怎么",
    "语音没了", "语音不见了", "语音去哪", "语音是什么", "语音怎么用",
    "怎么没声音", "没声音", "声音呢", "声音在哪", "怎么不开",
    "怎么打开", "怎么关闭", "怎么设置", "在哪里设置", "怎么弄",
    "为什么没有", "怎么不唱", "怎么不说话", "怎么说",
    "语音条", "语音功能", "语音包",
    # 「语言/说话」类问句（不是让宠物说话，是在讨论语言概念）
    "语言是什么", "语言怎么", "语言是啥", "什么语言", "哪些语言",
    "编程语言", "自然语言", "语言模型", "换个语言", "支持什么语言",
    "支持的语言", "语言设置", "说话是什么", "说话方式",
)


def _pass_question_filter(blob):
    """疑问句过滤：返回 True 表示放行（不是疑问句，或明确点歌）。"""
    if not any(w in blob for w in _SING_QUESTION_WORDS):
        return True
    # 明确点歌的问句放行：「能唱一首指纹吗」
    return any(w in blob for w in ("唱一首", "唱首", "来一首", "来首",
                                   "哼一首", "哼个", "唱个", "唱一段"))


def is_sing_request(*texts):
    """判断这轮是否在要求「唱/念出来」（决定要不要用语音）。

    两道门槛：
    1. 命中触发词（唱/哼/来一首/念/语音/语言…）
    2. 排除疑问句（「语音呢」「怎么没声音」是在问功能，不是点歌）
    注意：唱类和说类都算语音请求；区分用 is_cover_request。
    """
    blob = " ".join(str(t or "") for t in texts).strip()
    if not blob:
        return False
    if not _pass_question_filter(blob):
        return False
    return any(w in blob for w in _VOICE_WORDS)


def is_cover_request(*texts):
    """判断是否要求「唱歌」（走翻唱流水线），而非普通念台词。

    只有命中唱类动词才算：唱/哼/来一首/翻唱…
    「用语言说晚上好」「念一下X」「语音说晚安」都是说话，不是唱歌。
    """
    blob = " ".join(str(t or "") for t in texts).strip()
    if not blob:
        return False
    if not _pass_question_filter(blob):
        # 「能唱一首指纹吗」这种问句要放行
        if not any(w in blob for w in ("唱一首", "唱首", "来一首", "来首",
                                       "哼一首", "哼个", "唱个", "唱一段")):
            return False
    return any(w in blob for w in _SING_WORDS)


def _detect_proxy():
    """探测可用代理（Edge-TTS 走 WebSocket，aiohttp 需显式传入）。

    优先级：DFY_PROXY 环境变量 → HTTPS_PROXY/HTTP_PROXY → 系统 IE 代理设置。
    都没有则返回 None（直连）。
    """
    for k in ("DFY_PROXY", "HTTPS_PROXY", "https_proxy",
              "HTTP_PROXY", "http_proxy"):
        v = os.environ.get(k)
        if v and v.strip():
            return v.strip()
    # Windows 系统代理（IE/系统设置里配的那种）
    try:
        import winreg
        key = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Internet Settings")
        try:
            enabled, _ = winreg.QueryValueEx(key, "ProxyEnable")
            if enabled:
                server, _ = winreg.QueryValueEx(key, "ProxyServer")
                if server and server.strip():
                    s = server.strip()
                    # "127.0.0.1:3067" → 补 http://；"http=..;https=.." 取 https
                    if "=" in s:
                        for part in s.split(";"):
                            if part.lower().startswith("https="):
                                s = part.split("=", 1)[1]
                                break
                        else:
                            s = s.split("=", 1)[-1]
                    if not s.startswith("http"):
                        s = "http://" + s
                    return s
        finally:
            winreg.CloseKey(key)
    except Exception:
        pass
    return None


def edge_tts_wav(text, voice="zh-CN-XiaoxiaoNeural", speed=1.0):
    """用 Edge-TTS 生成基准语音（在桌宠进程里跑，这里工作正常）。

    返回 (wav_bytes, err)。
    """
    try:
        import asyncio
        import edge_tts
    except Exception as ex:
        return None, "edge-tts 未安装: %s" % ex

    text = (text or "").strip()
    if not text:
        return None, "空文本"

    async def run():
        rate = "+0%"
        if speed > 1.0:
            rate = "+%d%%" % int((speed - 1) * 100)
        elif speed < 1.0:
            rate = "-%d%%" % int((1 - speed) * 100)
        kwargs = {"rate": rate, "connect_timeout": 30, "receive_timeout": 90}
        proxy = _detect_proxy()
        if proxy:
            kwargs["proxy"] = proxy
        comm = edge_tts.Communicate(text, voice, **kwargs)
        buf = io.BytesIO()
        async for ch in comm.stream():
            if ch["type"] == "audio":
                buf.write(ch["data"])
        return buf.getvalue()

    # 重试 2 次（网络抖动很常见）
    last_err = ""
    for attempt in range(3):
        try:
            data = asyncio.run(run())
            if data:
                return data, ""
            last_err = "返回空音频"
        except Exception as ex:
            last_err = "%s: %s" % (type(ex).__name__, str(ex)[:100])
            log("[语音] edge-tts 第 %d 次失败: %s" % (attempt + 1, last_err))
        if attempt < 2:
            import time as _t
            _t.sleep(1.5 * (attempt + 1))
    return None, "edge-tts: " + last_err




# ---------- 语音服务管理 ----------
# 服务脚本路径（exe 版：解包目录/tools；源码版：项目/tools）
def _server_script():
    import sys
    if getattr(sys, "frozen", False):
        base = os.path.dirname(sys.executable)
        cand = os.path.join(base, "tools", "rvc_server.py")
        if os.path.exists(cand):
            return cand
    return os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                        "tools", "rvc_server.py")


def _voice_env_python(*rel_parts):
    """定位 voice-server 下某个 Python 环境的解释器。

    按 __file__ 推导（不写死盘符），换盘/换机器/复制给别人都能用。
    可用环境变量覆盖：
      DFY_RVC_PY    RVC 环境（rvc311）
      DFY_VOX_PY    VoxCPM2 环境
      DFY_GPT_PY    GPT-SoVITS 环境
    返回绝对路径；文件不存在时也返回路径（调用方各自判断并给提示）。
    """
    base = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    return os.path.join(base, "voice-server", *rel_parts)


SERVER_PY = (os.environ.get("DFY_RVC_PY")
             or _voice_env_python("engines", "rvc311", "Scripts", "python.exe"))
VOX_PY = (os.environ.get("DFY_VOX_PY")
          or _voice_env_python("engines", "voxcpm-env", "Scripts", "python.exe"))
# GPT-SoVITS（yin1 音色）用独立环境，与上面两个互不影响
GPT_PY = (os.environ.get("DFY_GPT_PY")
          or _voice_env_python("refs", "voice-models-yin1", "yin1",
                               "env311", "Scripts", "python.exe"))
SERVER_PORT_DEFAULT = 9880
VOX_PORT_DEFAULT = 9881
GPT_PORT_DEFAULT = 9882


def is_server_running(url="http://127.0.0.1:9880", timeout=PROBE_HTTP,
                      want_loaded=False):
    """检查语音服务是否在线（/health）。

    want_loaded=True 时还要求模型已加载（loaded=true），
    用于 start_server：只等 HTTP 在线不代表能立刻转换。
    """
    import requests
    try:
        s = requests.Session()
        s.trust_env = False
        r = s.get(url.rstrip("/") + "/health", timeout=timeout)
        if r.status_code != 200:
            return False
        if want_loaded:
            try:
                return bool(r.json().get("loaded"))
            except Exception:
                return False
        return True
    except Exception:
        return False


def start_server(url="http://127.0.0.1:9880", wait=20):
    """拉起语音服务（独立窗口）。返回 (ok, msg)。

    ok=True 时服务已就绪；False 时 msg 说明原因。
    """
    if is_server_running(url):
        return True, "服务已在运行"
    # 远程服务：本机不能启动，只能等对端上线
    if is_remote(url):
        return False, ("远程服务 %s 无响应——请确认 GPU 机器上的服务已启动、"
                       "防火墙放行 9880 端口、两台机器在同一局域网" % url)
    script = _server_script()
    if not os.path.exists(script):
        return False, "找不到服务脚本：%s" % script
    if not os.path.exists(SERVER_PY):
        return False, "找不到服务 Python：%s" % SERVER_PY
    # 端口已被占用 = 已有实例在跑，绝不再启动第二个
    if _port_busy(url):
        return False, "端口已被占用（可能已有实例在启动中）"
    try:
        import subprocess
        d = os.path.dirname(script)
        # 后台静默启动：不弹黑窗口（CREATE_NO_WINDOW），
        # 日志重定向到文件，出错时可查
        log_path = os.path.join(d, "rvc_server.log")
        logf = open(log_path, "ab")
        subprocess.Popen(
            [SERVER_PY, "-u", script],
            cwd=d, stdout=logf, stderr=subprocess.STDOUT,
            creationflags=subprocess.CREATE_NO_WINDOW)
    except Exception as ex:
        return False, "启动失败: %s: %s" % (type(ex).__name__, ex)
    # 等服务就绪 + 模型预加载完成（否则首个转换请求会撞上加载期）
    t0 = time.time()
    while time.time() - t0 < wait:
        if is_server_running(url):
            # HTTP 在线了；再等模型加载（最多再等 wait 秒）
            while time.time() - t0 < wait * 2:
                if is_server_running(url, want_loaded=True):
                    return True, "服务已启动（模型已就绪）"
                time.sleep(1.0)
            # 模型没等到就绪也返回成功——首个转换会自己加载，
            # 但客户端要用足够长的超时
            return True, "服务已启动（模型加载中，首次转换稍慢）"
        time.sleep(0.5)
    return False, "启动超时（%d 秒），请查看弹出的服务窗口" % wait



def is_remote(url):
    """服务地址是否在别的机器（不是本机）。"""
    try:
        from urllib.parse import urlparse
        u = urlparse(url if "://" in url else "http://" + url)
        host = (u.hostname or "").lower()
        return host not in ("127.0.0.1", "localhost", "::1", "0.0.0.0")
    except Exception:
        return False


def _port_busy(url, timeout=PORT_CHECK):
    """端口是否已被监听（用于避免重复启动服务）。"""
    import socket
    try:
        from urllib.parse import urlparse
        u = urlparse(url if "://" in url else "http://" + url)
        host = u.hostname or "127.0.0.1"
        port = u.port or 80
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(timeout)
        try:
            return s.connect_ex((host, port)) == 0
        finally:
            s.close()
    except Exception:
        return False


def _vox_script():
    import sys
    if getattr(sys, "frozen", False):
        base = os.path.dirname(sys.executable)
        cand = os.path.join(base, "tools", "voxcpm_server.py")
        if os.path.exists(cand):
            return cand
    return os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                        "tools", "voxcpm_server.py")


def stop_server(url="http://127.0.0.1:9880", timeout=PROC_STOP):
    """停掉监听该端口的本机语音服务进程。返回 (ok, msg)。

    只杀「命令行里含本机语音服务脚本」的进程，不按端口盲杀——
    避免误杀用户自己的其他程序。远程地址直接拒绝。
    """
    if is_remote(url):
        return False, "远程服务无法从这里停止，请到那台机器上停"
    try:
        from urllib.parse import urlparse
        u = urlparse(url if "://" in url else "http://" + url)
        port = u.port or 80
    except Exception as ex:
        return False, "地址解析失败: %s" % ex

    if not _port_busy(url):
        return True, "服务本来就没在跑"

    # 找出占用该端口的 PID
    pids = []
    try:
        import subprocess
        out = subprocess.run(
            ["netstat", "-ano", "-p", "TCP"],
            capture_output=True, text=True, timeout=timeout,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        for line in (out.stdout or "").splitlines():
            parts = line.split()
            if len(parts) < 5:
                continue
            local, state, pid = parts[1], parts[3], parts[4]
            if state.upper() != "LISTENING":
                continue
            if not local.endswith(":%d" % port):
                continue
            try:
                pids.append(int(pid))
            except Exception:
                pass
    except Exception as ex:
        return False, "查端口占用失败: %s" % ex

    if not pids:
        return False, "找不到占用 %d 端口的进程" % port

    # 只杀确认是本机语音服务脚本的进程
    killed = []
    try:
        import subprocess
        for pid in set(pids):
            if pid == os.getpid():
                continue
            if not _pid_is_voice_server(pid, timeout):
                continue
            try:
                subprocess.run(
                    ["taskkill", "/PID", str(pid), "/F"],
                    capture_output=True, text=True, timeout=timeout,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                killed.append(pid)
            except Exception:
                pass
    except Exception as ex:
        return False, "停止进程失败: %s" % ex

    if not killed:
        return False, ("端口 %d 被别的程序占用（不是本机语音服务），"
                       "请手动检查：netstat -ano | findstr :%d" % (port, port))
    return True, "已停止 %d 个服务进程" % len(killed)


def _pid_is_voice_server(pid, timeout=PROC_STOP):
    """判断某 PID 是否为本机语音服务进程（按命令行白名单）。

    wmic 在 Win11 已弃用、常返回空，改用 PowerShell Get-CimInstance；
    再不行退回 tasklist 的映像名判断。
    """
    import subprocess
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    cmdline = ""
    # 首选 PowerShell（Win10/11 都有）
    try:
        ps = ("(Get-CimInstance Win32_Process -Filter \"ProcessId=%d\")"
              ".CommandLine" % pid)
        q = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
            capture_output=True, text=True, timeout=timeout,
            creationflags=flags)
        cmdline = (q.stdout or "").strip()
    except Exception:
        cmdline = ""
    # 退路：wmic（老系统）
    if not cmdline:
        try:
            q = subprocess.run(
                ["wmic", "process", "where", "ProcessId=%d" % pid,
                 "get", "CommandLine", "/value"],
                capture_output=True, text=True, timeout=timeout,
                creationflags=flags)
            cmdline = (q.stdout or "").strip()
        except Exception:
            cmdline = ""
    low = cmdline.lower()
    if any(k in low for k in ("gptsovits_server.py", "voxcpm_server.py",
                              "rvc_server", "voice_server", "tts_server")):
        return True
    # 最后退路：映像是 python/pythonw 且命令行里有 voice 相关字样
    if ("python" in low) and ("voice" in low or "gptsovits" in low):
        return True
    return False


def start_vox_server(url="http://127.0.0.1:9881", wait=180):
    """后台启动 VoxCPM2 服务。返回 (ok, msg)。

    首次启动要下载 5GB 模型 + 加载，可能几分钟，wait 给足。
    """
    if is_server_running(url):
        return True, "VoxCPM 服务已在运行"
    if is_remote(url):
        return False, ("远程 VoxCPM %s 无响应——请确认 GPU 机器上服务已启动、"
                       "防火墙放行 9881 端口" % url)
    script = _vox_script()
    if not os.path.exists(script):
        return False, "找不到服务脚本：%s" % script
    if not os.path.exists(VOX_PY):
        return False, "找不到 VoxCPM 环境：%s" % VOX_PY
    if _port_busy(url):
        return False, "端口已被占用（可能已有实例在启动中）"
    try:
        import subprocess
        d = os.path.dirname(script)
        log_path = os.path.join(d, "voxcpm_server.log")
        logf = open(log_path, "ab")
        subprocess.Popen(
            [VOX_PY, "-u", script],
            cwd=d, stdout=logf, stderr=subprocess.STDOUT,
            creationflags=subprocess.CREATE_NO_WINDOW)
    except Exception as ex:
        return False, "启动失败: %s: %s" % (type(ex).__name__, ex)
    t0 = time.time()
    while time.time() - t0 < wait:
        if is_server_running(url, timeout=PROBE_HTTP_SHORT):
            return True, "VoxCPM 服务已启动"
        time.sleep(2.0)
    return False, "启动超时（%d 秒），看 tools/voxcpm_server.log" % wait


# ---------- GPT-SoVITS（yin1 音色） ----------
def _gpt_script():
    import sys
    if getattr(sys, "frozen", False):
        base = os.path.dirname(sys.executable)
        cand = os.path.join(base, "tools", "gptsovits_server.py")
        if os.path.exists(cand):
            return cand
    return os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                        "tools", "gptsovits_server.py")


def start_gpt_server(url="http://127.0.0.1:9882", wait=60):
    """后台启动 GPT-SoVITS 服务（yin1 音色）。返回 (ok, msg)。

    全部在本机跑，不需要联网、不依赖 Edge-TTS。模型常驻，首次加载较慢。
    """
    if is_server_running(url):
        return True, "GPT-SoVITS 服务已在运行"
    if is_remote(url):
        return False, ("远程 GPT-SoVITS %s 无响应——请确认服务已启动、"
                       "防火墙放行 9882 端口" % url)
    script = _gpt_script()
    if not os.path.exists(script):
        return False, "找不到服务脚本：%s" % script
    if not os.path.exists(GPT_PY):
        return False, "找不到 GPT-SoVITS 环境：%s" % GPT_PY
    if _port_busy(url):
        return False, "端口已被占用（可能已有实例在启动中）"
    try:
        import subprocess
        d = os.path.dirname(script)
        log_path = os.path.join(d, "gptsovits_server.log")
        logf = open(log_path, "ab")
        subprocess.Popen(
            [GPT_PY, "-u", script],
            cwd=d, stdout=logf, stderr=subprocess.STDOUT,
            creationflags=subprocess.CREATE_NO_WINDOW)
    except Exception as ex:
        return False, "启动失败: %s: %s" % (type(ex).__name__, ex)
    t0 = time.time()
    while time.time() - t0 < wait:
        if is_server_running(url, timeout=PROBE_HTTP_SHORT):
            # 再等模型加载就绪；没等到也不算失败，首个请求会自己加载
            t1 = time.time()
            while time.time() - t1 < wait * 3:
                if is_server_running(url, want_loaded=True, timeout=PROBE_HTTP_SHORT):
                    return True, "GPT-SoVITS 服务已启动（模型已就绪）"
                time.sleep(1.0)
            return True, "GPT-SoVITS 服务已启动（模型加载中，首次合成稍慢）"
        time.sleep(1.0)
    return False, "启动超时（%d 秒），看 tools/gptsovits_server.log" % wait


def gptsovits_tts(gpt_url, text, timeout=TTS_GPT, emotion="", speed=None, segments=None):
    """GPT-SoVITS 直出语音（文本 → 音色，不经 Edge-TTS）。返回 (wav_bytes, err)。

    CPU 下耗时约为音频时长的 1.5 倍，长句要给足超时。
    emotion：情绪名（happy/sad/...）；空则由服务端按文本自动猜。
    """
    import requests
    text = (text or "").strip()
    if not text:
        return None, "空文本"
    body = {"text": text}
    if emotion:
        body["emotion"] = emotion
    if speed is not None:
        try:
            body["speed"] = round(max(0.85, min(1.10, float(speed))), 2)
        except Exception:
            pass
    if segments:
        body["segments"] = segments
    try:
        s = requests.Session()
        s.trust_env = False          # 本机服务，绕过系统代理直连
        r = s.post((gpt_url or "").rstrip("/") + "/tts",
                   json=body, timeout=timeout)
    except Exception as ex:
        msg = "%s: %s" % (type(ex).__name__, str(ex)[:80])
        if "ConnectionError" in type(ex).__name__ or "refused" in str(ex):
            msg += "（GPT-SoVITS 服务没启动？点「启动语音服务」）"
        return None, msg
    if r.status_code != 200:
        try:
            msg = r.json().get("detail", "")
        except Exception:
            msg = r.text[:100]
        return None, "HTTP %s: %s" % (r.status_code, msg)
    if not r.content or len(r.content) < 100:
        return None, "空音频"
    return r.content, ""


def rvc_convert(url, wav_bytes, timeout=TTS_RVC):
    """把基准语音发给服务做 RVC 音色转换。返回 (wav_bytes, err)。

    服务端约定：POST {url}/convert，body 是 audio/wav，返回 audio/wav。
    注意：语音服务在本机/局域网，**必须绕过系统代理直连**——否则请求
    会被代理拦截，服务没开时返回的是代理的 502，掩盖真实原因。
    """
    import requests
    if not wav_bytes:
        return None, "无输入音频"
    try:
        s = requests.Session()
        s.trust_env = False          # 忽略系统/环境代理，直连
        r = s.post(
            (url or "").rstrip("/") + "/convert",
            data=wav_bytes,
            timeout=timeout,
            headers={"Content-Type": "audio/wav"})
    except Exception as ex:
        msg = "%s: %s" % (type(ex).__name__, str(ex)[:80])
        if "ConnectionError" in type(ex).__name__ or "refused" in str(ex):
            msg += "（语音服务没启动？请先运行 tools\\启动语音服务.bat）"
        return None, msg
    if r.status_code != 200:
        try:
            msg = r.json().get("detail", "")
        except Exception:
            msg = r.text[:80]
        return None, "HTTP %s: %s" % (r.status_code, msg)
    if not r.content or len(r.content) < 100:
        return None, "空音频"
    return r.content, ""


def tts_rvc(url, text, timeout=TTS_RVC, speaker=None, speed=1.0):
    """完整链路：Edge-TTS（本地）→ RVC 转换（服务）。返回 (wav_bytes, err)。"""
    base, err = edge_tts_wav(text, speaker or "zh-CN-XiaoxiaoNeural", speed)
    if err:
        return None, err
    return rvc_convert(url, base, timeout=timeout)


def voxcpm_tts(vox_url, text, control="", steps=0, timeout=TTS_VOX):
    """VoxCPM2 直出语音（48kHz）。返回 (wav_bytes, err)。

    慢：CPU 下一句话约 3 分钟（取决于步数和文本长度）。
    """
    import requests
    text = (text or "").strip()
    if not text:
        return None, "空文本"
    body = {"text": text}
    if control:
        body["control"] = control
    if steps:
        body["steps"] = int(steps)
    try:
        s = requests.Session()
        s.trust_env = False
        r = s.post((vox_url or "").rstrip("/") + "/tts",
                   json=body, timeout=timeout)
    except Exception as ex:
        msg = "%s: %s" % (type(ex).__name__, str(ex)[:80])
        if "ConnectionError" in type(ex).__name__ or "refused" in str(ex):
            msg += "（VoxCPM 服务没启动？点「启动语音服务」）"
        return None, msg
    if r.status_code != 200:
        try:
            msg = r.json().get("detail", "")
        except Exception:
            msg = r.text[:100]
        return None, "HTTP %s: %s" % (r.status_code, msg)
    if not r.content or len(r.content) < 100:
        return None, "空音频"
    return r.content, ""
def gptsovits_tts_stream(gpt_url, text, timeout=TTS_GPT, on_chunk=None, emotion="", speed=None, segments=None):
    """GPT-SoVITS 流式合成：边生成边回调，返回 (pcm_bytes, sample_rate, err)。

    服务端 /tts_stream 返回裸 PCM（audio/L16, 32kHz, mono, 16bit LE）。
    on_chunk(chunk_bytes, sr) 每收到一块就调用一次，便于边收边播。
    全部收完后把完整 PCM 一起返回，方便调用方存盘/复用。
    emotion：情绪名；空则由服务端按文本自动猜。

    与一次性 /tts 的差别：首音延迟从「整句合成完」降到「第一片段合成完」。
    """
    import requests
    text = (text or "").strip()
    if not text:
        return None, 0, "空文本"

    chunks = []
    sr = 32000
    body = {"text": text}
    if emotion:
        body["emotion"] = emotion
    if speed is not None:
        try:
            body["speed"] = round(max(0.85, min(1.10, float(speed))), 2)
        except Exception:
            pass
    if segments:
        body["segments"] = segments
    try:
        s = requests.Session()
        s.trust_env = False          # 本机服务，绕过系统代理
        r = s.post((gpt_url or "").rstrip("/") + "/tts_stream",
                   json=body, timeout=timeout, stream=True)
        if r.status_code != 200:
            try:
                msg = r.json().get("detail", "")
            except Exception:
                msg = r.text[:100]
            return None, 0, "HTTP %s: %s" % (r.status_code, msg)

        # 服务端用响应头告知格式
        try:
            sr = int(r.headers.get("X-Sample-Rate") or 32000)
        except Exception:
            sr = 32000

        for data in r.iter_content(chunk_size=8192):
            if not data:
                continue
            chunks.append(data)
            if on_chunk is not None:
                try:
                    on_chunk(data, sr)
                except Exception as ex:
                    log("[语音] on_chunk 回调失败: %s" % ex, logging.WARNING)
    except Exception as ex:
        msg = "%s: %s" % (type(ex).__name__, str(ex)[:80])
        if "ConnectionError" in type(ex).__name__ or "refused" in str(ex):
            msg += "（GPT-SoVITS 服务没启动？点「启动语音服务」）"
        return None, 0, msg

    if not chunks:
        return None, 0, "空音频"
    pcm = b"".join(chunks)
    if len(pcm) < 100:
        return None, 0, "空音频"
    return pcm, sr, ""


def pcm_to_wav(pcm_bytes, sample_rate=32000):
    """裸 PCM（16bit LE mono）→ WAV 字节。"""
    import wave
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(int(sample_rate))
        w.writeframes(pcm_bytes)
    return buf.getvalue()


last_fallback_engine = ""
last_fallback_ts = 0.0


def synthesize(cfg, text, emotion="", instruct="", speed=None, segments=None):
    """按配置的引擎合成语音。返回 (wav_bytes, err)。

    emotion：情绪名（happy/sad/...）；instruct：中文语气/节奏指令；speed：单轮覆盖语速。
    """
    global last_fallback_engine, last_fallback_ts
    eng = (cfg or {}).get("engine") or "edge"
    if eng == "fish":
        from petcore.voice.fish_tts import fish_tts, strip_fish_tags
        wav, err = fish_tts(
            cfg, text, emotion=emotion, instruct=instruct, speed=speed,
            timeout=max(30, int(cfg.get("timeout", 45) or 45)))
        if wav and not err:
            last_fallback_engine, last_fallback_ts = "", 0.0
            return wav, ""
        if (cfg or {}).get("gpt_url"):
            log("[语音] Fish Audio 不可用（%s），自动回退本地 GPT-SoVITS" % err, logging.WARNING)
            clean_t = strip_fish_tags(text)
            base = max(180, int(cfg.get("timeout", 120) or 120) * 4)
            eff_sp = speed if (speed is not None and float(speed or 0) > 0) else cfg.get("speed")
            fwav, ferr = gptsovits_tts(
                cfg.get("gpt_url"), clean_t,
                timeout=max(base, 60 + len(clean_t) * 4),
                emotion=emotion, speed=eff_sp, segments=segments)
            if fwav and not ferr:
                last_fallback_engine, last_fallback_ts = "yin1", time.time()
                return fwav, ""
        return None, err
    if eng == "minimax":
        from petcore.voice.expressive import minimax_tts
        wav, err = minimax_tts(
            cfg, text, emotion=emotion, instruct=instruct, speed=speed,
            timeout=max(30, int(cfg.get("timeout", 45) or 45)))
        if wav and not err:
            return wav, ""
        # 断网/欠费/超时时自动无感回退本地 GPT-SoVITS (lisy_v4)
        if (cfg or {}).get("gpt_url"):
            log("[语音] MiniMax 不可用（%s），自动回退本地 GPT-SoVITS" % err, logging.WARNING)
            base = max(180, int(cfg.get("timeout", 120) or 120) * 4)
            eff_sp = speed if (speed is not None and float(speed or 0) > 0) else cfg.get("speed")
            fwav, ferr = gptsovits_tts(
                cfg.get("gpt_url"), text,
                timeout=max(base, 60 + len(text) * 4),
                emotion=emotion, speed=eff_sp, segments=segments)
            if fwav and not ferr:
                return fwav, ""
        return None, err
    if eng == "cosyvoice":
        from petcore.voice.expressive import cosyvoice_tts
        return cosyvoice_tts(
            cfg, text, emotion=emotion, instruct=instruct, speed=speed,
            timeout=max(45, int(cfg.get("timeout", 60) or 60)))
    if eng == "indextts":
        from petcore.voice.expressive import indextts_tts
        return indextts_tts(
            cfg, text, emotion=emotion, instruct=instruct, speed=speed,
            timeout=max(60, int(cfg.get("timeout", 90) or 90)))
    if eng == "voxcpm":
        return voxcpm_tts(
            cfg.get("vox_url"), text,
            control=instruct or cfg.get("vox_control") or "",
            steps=cfg.get("vox_steps") or 0,
            timeout=max(300, int(cfg.get("timeout", 120) or 120) * 5))
    if eng == "yin1":
        # GPT-SoVITS 直出。CPU 慢，超时按文本长度放宽。
        base = max(180, int(cfg.get("timeout", 120) or 120) * 4)
        eff_sp = speed if (speed is not None and float(speed or 0) > 0) else cfg.get("speed")
        return gptsovits_tts(
            cfg.get("gpt_url"), text,
            timeout=max(base, 60 + len(text) * 4),
            emotion=emotion,
            speed=eff_sp,
            segments=segments)
    # 默认 edge + rvc
    eff_sp = speed if (speed is not None and float(speed or 0) > 0) else (cfg.get("speed") or 1.0)
    return tts_rvc(cfg.get("url"), text,
                   timeout=max(120, int(cfg.get("timeout", 120) or 120)),
                   speed=float(eff_sp))


class _PcmStreamFeeder:
    """基于 Qt6 QAudioSink 的无间隙流式 PCM 播放器（零吞字、主线程安全）。

    HTTP 子线程只往线程安全缓冲区 push(pcm_bytes)，Qt 主线程由 QTimer 每 20ms
    把可用字节无缝喂给声卡，彻底避免 QMediaPlayer.setSource() 反复打断吞字。
    """

    def __init__(self, sample_rate=32000, volume=80):
        import threading
        self._sr = int(sample_rate or 32000)
        self._volume = max(0, min(100, int(volume))) / 100.0
        self._lock = threading.Lock()
        self._buf = bytearray()
        self._eof = False
        self._stopped = False
        self._sink = None
        self._io = None
        self._timer = None

    def start_on_main(self):
        """在 Qt 主线程初始化 QAudioSink 与泵送定时器。成功返回 True。"""
        try:
            from PySide6.QtCore import QTimer
            from PySide6.QtMultimedia import (
                QAudioFormat, QAudioSink, QMediaDevices,
            )
            fmt = QAudioFormat()
            fmt.setSampleRate(self._sr)
            fmt.setChannelCount(1)
            fmt.setSampleFormat(QAudioFormat.SampleFormat.Int16)
            dev = QMediaDevices.defaultAudioOutput()
            if dev is None or dev.isNull():
                return False
            self._sink = QAudioSink(dev, fmt)
            self._sink.setVolume(self._volume)
            # 预留约 0.5 秒底层缓冲，防止轻微网络抖动卡顿
            self._sink.setBufferSize(self._sr * 2 // 2)
            self._io = self._sink.start()
            if self._io is None:
                self.stop()
                return False
            self._timer = QTimer()
            self._timer.timeout.connect(self._pump)
            self._timer.start(20)
            return True
        except Exception as ex:
            log("[语音] QAudioSink 初始化失败，回退整句播放: %s" % ex,
                logging.WARNING)
            self.stop()
            return False

    def push(self, pcm_bytes):
        if not pcm_bytes or self._stopped:
            return
        with self._lock:
            self._buf.extend(pcm_bytes)

    def finish(self):
        with self._lock:
            self._eof = True

    def _pump(self):
        if self._stopped or self._sink is None or self._io is None:
            return
        try:
            free = int(self._sink.bytesFree() or 0)
            chunk = b""
            with self._lock:
                if free > 0 and self._buf:
                    n = min(free, len(self._buf))
                    n -= (n % 2)   # 保持 16-bit 采样对齐
                    if n > 0:
                        chunk = bytes(self._buf[:n])
                        del self._buf[:n]
                done = self._eof and not self._buf
            if chunk:
                self._io.write(chunk)
            if done:
                st = self._sink.state().name
                if st in ("IdleState", "StoppedState"):
                    self.stop()
        except Exception as ex:
            log("[语音] 流式泵送异常: %s" % ex, logging.WARNING)
            self.stop()

    def stop(self):
        self._stopped = True
        with self._lock:
            self._buf.clear()
        try:
            if self._timer is not None:
                self._timer.stop()
                self._timer.deleteLater()
        except Exception:
            pass
        try:
            if self._sink is not None:
                self._sink.stop()
                self._sink.deleteLater()
        except Exception:
            pass
        self._timer = None
        self._sink = None
        self._io = None


def _start_feeder_on_gui(player_obj, sample_rate, volume):
    """把 _PcmStreamFeeder 切到 Qt 主线程启动。不可用时返回 None。"""
    try:
        from PySide6.QtCore import QCoreApplication, QTimer
        app = QCoreApplication.instance()
        if app is None:
            return None
        feeder = _PcmStreamFeeder(sample_rate=sample_rate, volume=volume)
        import threading
        ready = threading.Event()
        ok_box = [False]

        def _init():
            player_obj._stop_stream_feeder()
            ok = feeder.start_on_main()
            if ok:
                player_obj._stream_feeder = feeder
            ok_box[0] = ok
            ready.set()

        QTimer.singleShot(0, app, _init)
        # 主线程等子线程把 QAudioSink 建好。PROC_SHORT=2.0 秒，
        # 超时说明音频后端没起来，回退整句播放。
        ready.wait(timeout=PROC_SHORT)
        return feeder if ok_box[0] else None
    except Exception:
        return None


def _stream_and_play(player_obj, cfg, text, emotion=""):
    """真流式合成 + 无间隙播放（QAudioSink）；无 Qt 音频后端时自动回退整句播放。"""
    sr_ref = [32000]
    feeder_box = [None]
    tried_sink = [False]
    total_bytes = [0]
    volume = cfg.get("volume", 80)

    def on_chunk(chunk, sr):
        sr_ref[0] = sr
        total_bytes[0] += len(chunk)
        if not tried_sink[0]:
            tried_sink[0] = True
            feeder_box[0] = _start_feeder_on_gui(player_obj, sr, volume)
        if feeder_box[0] is not None:
            feeder_box[0].push(chunk)

    pcm, sr, err = gptsovits_tts_stream(
        cfg.get("gpt_url"), text,
        timeout=max(180, int(cfg.get("timeout", 120) or 120) * 4),
        on_chunk=on_chunk, emotion=emotion)

    if feeder_box[0] is not None:
        feeder_box[0].finish()
        if total_bytes[0] > 0:
            player_obj._last_ok_ts = time.time()
            log("[语音] 真流式完成 %d 字节 / %d Hz" % (total_bytes[0], sr_ref[0]))
        return

    if err or not pcm:
        log("[语音] 流式生成失败（静默）：%s" % (err or "空音频"))
        return

    # 无 QAudioSink 时兜底：整句一次性播放，绝不中途打断吞字
    player_obj._last_ok_ts = time.time()
    player_obj._play_bytes(pcm_to_wav(pcm, sr), volume)


class VoicePlayer:

    def __init__(self, cfg_getter):
        self._cfg_getter = cfg_getter   # 返回 normalize 后的 voice 配置
        self._player = None
        self._stream_feeder = None
        self._live_player = None
        self._last_ok_ts = 0.0
        self._cooldown = 3.0            # 两次语音至少隔 3 秒，防止刷屏轰炸
        self.last_fallback_engine = ""
        self.last_fallback_ts = 0.0

    def _get_live_player(self):
        if self._live_player is None:
            try:
                from petcore.voice.live_playback import LiveAudioPlayer
                self._live_player = LiveAudioPlayer(
                    volume_getter=lambda: self._cfg_getter().get("volume", 80))
            except Exception:
                self._live_player = False
        return self._live_player or None

    def play_file(self, path, volume=80):
        lp = self._get_live_player()
        return bool(lp.play_file_async(path, volume=volume)) if lp else False

    def _stop_stream_feeder(self):
        f = getattr(self, "_stream_feeder", None)
        self._stream_feeder = None
        if f is not None:
            try:
                f.stop()
            except Exception:
                pass

    # ---- 内部 ----
    @staticmethod
    def backend_info():
        """自检：QtMultimedia 是否可用 + 找到哪些后端插件。

        返回 (ok, 描述文字)。ok=False 表示播放器不可用。
        只做诊断，不影响播放流程。
        """
        parts = []
        try:
            from PySide6.QtMultimedia import QMediaPlayer, QAudioOutput
            parts.append("QtMultimedia=可用")
        except Exception as ex:
            return False, ("QtMultimedia 导入失败: %s: %s"
                           % (type(ex).__name__, ex))
        # 找后端插件
        found = []
        try:
            import PySide6 as _P6
            base = os.path.dirname(_P6.__file__)
            for cand in (os.path.join(base, "plugins", "multimedia"),
                         os.path.join(base, "multimedia")):
                if os.path.isdir(cand):
                    for f in os.listdir(cand):
                        if f.lower().endswith(".dll"):
                            found.append(f)
                    break
        except Exception as ex:
            parts.append("插件扫描失败: %s" % type(ex).__name__)
        if found:
            parts.append("后端插件=" + ",".join(sorted(found)))
        else:
            parts.append("后端插件=未找到")
        # 输出设备
        try:
            from PySide6.QtMultimedia import QMediaDevices
            d = QMediaDevices.defaultAudioOutput()
            parts.append("输出设备=" + (d.description() if d else "无"))
        except Exception:
            parts.append("输出设备=查询失败")
        return bool(found), "; ".join(parts)

    def _ensure_player(self):
        if self._player is not None:
            return self._player
        try:
            from PySide6.QtMultimedia import QMediaPlayer, QAudioOutput
            self._player = QMediaPlayer()
            self._audio = QAudioOutput()
            self._player.setAudioOutput(self._audio)
            ok, desc = self.backend_info()
            log("[语音] 播放后端自检: %s%s"
                % (desc, "" if ok else "（缺少后端插件，语音将无法播放）"),
                logging.INFO if ok else logging.WARNING)
        except Exception as ex:
            log("[语音] QtMultimedia 不可用: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)
            self._player = False      # False = 明确不可用，不再尝试
        return self._player

    # ---- 对外 ----
    def speak(self, text, emotion=""):
        """把一句话变成语音播放（网络+播放都在子线程做，绝不卡 UI）。

        超长文本会截断（不是拒绝）；被跳过时都记日志，方便排查。
        """
        cfg = self._cfg_getter()
        if not cfg.get("enabled"):
            return False
        # 念之前剥掉括号舞台动作：模型回复常带（捂脸）（小声）等，
        # 念出来很怪；剥完为空则不念
        text = strip_actions(text)
        if not text:
            log("[语音] 跳过：剥掉括号动作后没有可念的内容")
            return False
        # 语音不受 token 限制：整段都念，只留一个防呆上限（2000 字）
        # 防止异常超长文本把 CPU 推理拖死
        if len(text) > 2000:
            log("[语音] 文本过长 %d 字，按 2000 字截断" % len(text))
            text = text[:2000]
        now = time.time()
        if now - self._last_ok_ts < self._cooldown:
            log("[语音] 跳过：冷却中（%.1f 秒）"
                % (self._cooldown - (now - self._last_ok_ts)))
            return False

        import threading

        use_stream = bool(cfg.get("stream")) and cfg.get("engine") == "yin1"

        def work():
            if use_stream:
                _stream_and_play(self, cfg, text, emotion=emotion)
                return
            wav, err = synthesize(cfg, text, emotion=emotion)
            self.last_fallback_engine = last_fallback_engine
            self.last_fallback_ts = last_fallback_ts
            if err or not wav:
                log("[语音] 生成失败（静默）：%s" % err)
                return
            self._last_ok_ts = time.time()
            self._play_bytes(wav, cfg.get("volume", 80))

        threading.Thread(target=work, daemon=True).start()
        return True

    def _play_bytes(self, wav_bytes, volume):
        """主线程播放（由信号切回）。"""
        try:
            player = self._ensure_player()
            if not player:
                return
            import os as _os
            tmp = _os.path.join(tempfile.gettempdir(), "dfy_voice.wav")
            with open(tmp, "wb") as f:
                f.write(wav_bytes)
            try:
                vol = max(0, min(100, int(volume))) / 100.0
                self._audio.setVolume(vol)
            except Exception:
                pass
            from PySide6.QtCore import QUrl
            player.setSource(QUrl.fromLocalFile(tmp))
            player.play()
            self._cur_source = tmp
        except Exception as ex:
            log("[语音] 播放失败: %s: %s" % (type(ex).__name__, ex),
                logging.WARNING)

    # ---- 播放控制（暂停 / 继续 / 停止）----
    def state(self):
        """当前播放状态：'playing' / 'paused' / 'stopped' / 'unavailable'。"""
        try:
            player = self._ensure_player()
            if not player:
                return "unavailable"
            st = player.playbackState().name
            if st == "PlayingState":
                return "playing"
            if st == "PausedState":
                return "paused"
            return "stopped"
        except Exception:
            return "unavailable"

    def is_playing(self):
        lp = self._live_player or None
        return True if (lp and lp.is_playing()) else (self.state() == "playing")

    def played_ratio(self):
        lp = self._live_player or None
        if lp and (lp.is_playing() or lp.played_ratio() > 0.0):
            return float(lp.played_ratio())
        try:
            p = self._player
            if p and p.duration() > 0 and p.position() >= 0:
                return max(0.0, min(1.0, p.position() / float(p.duration())))
        except Exception:
            pass
        return 0.0

    def is_paused(self):
        return self.state() == "paused"

    def pause(self):
        """暂停当前播放。返回 True 表示真的暂停了。"""
        try:
            player = self._ensure_player()
            if not player:
                return False
            if player.playbackState().name == "PlayingState":
                player.pause()
                log("[语音] 已暂停")
                return True
        except Exception as ex:
            log("[语音] 暂停失败: %s: %s" % (type(ex).__name__, ex),
                logging.WARNING)
        return False

    def resume(self):
        """从暂停处继续。返回 True 表示真的继续了。"""
        try:
            player = self._ensure_player()
            if not player:
                return False
            if player.playbackState().name == "PausedState":
                player.play()
                log("[语音] 继续播放")
                return True
        except Exception as ex:
            log("[语音] 继续失败: %s: %s" % (type(ex).__name__, ex),
                logging.WARNING)
        return False

    def stop(self, fade_ms=80.0):
        self._stop_stream_feeder()
        lp = self._live_player or None
        ok = False
        if lp:
            try:
                ok = bool(lp.stop(fade_ms=fade_ms))
            except Exception:
                pass
        try:
            p = self._ensure_player()
            if p:
                p.stop()
                return True
        except Exception:
            pass
        return ok

    def position_ms(self):
        """当前播放位置（毫秒），拿不到返回 -1。"""
        try:
            player = self._ensure_player()
            if not player:
                return -1
            return int(player.position())
        except Exception:
            return -1

    def set_rate(self, rate):
        """设置播放倍速（0.5~3.0）。"""
        try:
            player = self._ensure_player()
            if not player:
                return False
            r = max(0.5, min(3.0, float(rate or 1.0)))
            player.setPlaybackRate(r)
            log("[语音] 倍速 -> %.2gx" % r)
            return True
        except Exception as ex:
            log("[语音] 设置倍速失败: %s: %s" % (type(ex).__name__, ex),
                logging.WARNING)
        return False

    def rate(self):
        """当前倍速。"""
        try:
            player = self._ensure_player()
            if not player:
                return 1.0
            return float(player.playbackRate() or 1.0)
        except Exception:
            return 1.0

    def seek_ms(self, ms):
        """跳到指定位置（毫秒）。"""
        try:
            player = self._ensure_player()
            if not player:
                return False
            player.setPosition(int(max(0, ms)))
            return True
        except Exception:
            return False
