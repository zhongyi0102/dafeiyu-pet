# -*- coding: utf-8 -*-
"""语音配置、聊天音频文件与播放转交，不实现合成算法或界面。

配置和播放器仍由PetApp持有；后端工厂与数据路径由主入口注入，
保持原语音服务、自动启动重试和缓存清理行为。
"""
import logging
import time

from petcore.consts import log


class VoiceCoordinator:
    def __init__(self, app, voice_factory, app_dir):
        self.app = app
        self.voice_factory = voice_factory
        self.app_dir = app_dir

    @property
    def voice(self):
        return self.voice_factory()

    def voice_cfg(self):
        """读语音配置（补齐/夹紧）。"""
        try:
            return self.voice.normalize_voice_cfg(self.app.cfg.get("voice"))
        except Exception:
            return dict(self.voice.DEFAULT_VOICE_CFG)

    def save_voice_cfg(self, patch=None):
        """写语音配置。"""
        cur = self.app.voice_cfg()
        if isinstance(patch, dict):
            cur.update(patch)
        if not self.app.save_settings_changes({"voice": self.voice.normalize_voice_cfg(cur)}):
            return False
        return self.app.cfg["voice"]

    def make_voice_file(self, text, emotion=""):
        """生成语音文件供聊天里的语音条播放。返回 (path, 秒数, err)。

        与 speak_voice 的区别：不自动播放，只落盘，由用户点语音条播放。
        emotion：情绪名（happy/sad/...），空则服务端按文本自动猜。
        """
        try:
            cfg = self.app.voice_cfg()
            if not cfg.get("enabled"):
                return "", 0.0, "语音未启用"
            t = self.voice.strip_actions(text)
            if not t:
                return "", 0.0, "没有可念的内容"

            if len(t) > 2000:
                t = t[:2000]
            # 按引擎合成（voxcpm 很慢，synthesize 内部已放宽超时）
            wav, err = self.voice.synthesize(cfg, t, emotion=emotion)
            if err or not wav:
                # 服务没启动时自动拉起一次再重试（QQ 式无感体验）
                if ("refused" in (err or "") or "ConnectionError" in (err or "")
                        or "Max retries" in (err or "")):
                    log("[语音] 服务未启动，尝试自动启动…")
                    _eng = cfg.get("engine") or "edge"
                    if _eng == "voxcpm":
                        ok, smsg = self.voice.start_vox_server(
                            cfg.get("vox_url") or "http://127.0.0.1:9881",
                            wait=180)
                    elif _eng == "yin1":
                        ok, smsg = self.voice.start_gpt_server(
                            cfg.get("gpt_url") or "http://127.0.0.1:9882",
                            wait=60)
                    else:
                        ok, smsg = self.voice.start_server(
                            cfg.get("url") or "http://127.0.0.1:9880",
                            wait=45)
                    if ok:
                        wav, err = self.voice.synthesize(cfg, t, emotion=emotion)
                if err or not wav:
                    return "", 0.0, err or "空音频"
            import os as _os
            d = _os.path.join(self.app_dir, "voice_cache")
            _os.makedirs(d, exist_ok=True)
            fn = time.strftime("%Y%m%d_%H%M%S") + ".wav"
            path = _os.path.join(d, fn)
            with open(path, "wb") as f:
                f.write(wav)
            # 40k / 16bit / 单声道 = 80000 字节每秒（去掉 44 字节头）
            sec = max(1.0, (len(wav) - 44) / 80000.0)
            # 只留最近 40 个
            try:
                files = sorted(
                    (_os.path.join(d, x) for x in _os.listdir(d)
                     if x.lower().endswith(".wav")),
                    key=lambda x: _os.path.getmtime(x))
                for old in files[:-40]:
                    try:
                        _os.remove(old)
                    except Exception:
                        pass
            except Exception:
                pass
            return path, sec, ""
        except Exception as ex:
            log("[语音] 生成文件失败: %s: %s" % (type(ex).__name__, ex),
                logging.WARNING)
            return "", 0.0, str(ex)

    def speak_voice(self, text, emotion=""):
        """让宠物把这句话说出来（语音服务不可用时静默）。"""
        try:
            p = getattr(self.app, "_voice_player", None)
            if p is None:
                return False
            return p.speak(text, emotion=emotion)
        except Exception as ex:
            log("[语音] 说话失败: %s: %s" % (type(ex).__name__, ex),
                logging.WARNING)
            return False
