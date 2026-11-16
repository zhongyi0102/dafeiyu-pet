# -*- coding: utf-8 -*-
"""聊天窗口未打开时的记录文件访问；沿用原格式与各入口保存策略。

路径由主控制器传入，不依赖聊天窗口、看屏流程或主入口。原调用入口
仍由PetApp提供；不另存副本、不改变会话选择或图片引用规则。
"""
import json
import logging
import os
import time

from petcore.consts import log


class ChatHistoryFiles:
    def __init__(self, path):
        self.path = path

    @staticmethod
    def _pick_recent_session(sessions):
        """从会话列表挑最近活跃的一个。

        排序键：(updated 时间, 最后一条消息的 ts, 消息数)。
        updated 精度只到秒，同秒创建的两个会话要靠后两个键区分。
        """
        def key(s):
            upd = s.get("updated") or ""
            msgs = s.get("messages") or []
            last_ts = 0.0
            for x in reversed(msgs):
                try:
                    last_ts = float(x.get("ts") or 0)
                    if last_ts > 0:
                        break
                except Exception:
                    continue
            return (upd, last_ts, len(msgs))
        try:
            return max(sessions, key=key) if sessions else None
        except Exception:
            return None

    def _append_to_session_file(self, sid, line):
        """聊天窗口没开时直接写 chats.json。"""
        try:
            import json as _json
            with open(self.path, "r", encoding="utf-8") as f:
                d = _json.load(f)
            for s in (d.get("sessions") or []):
                if s.get("id") == sid:
                    s.setdefault("messages", []).append(
                        {"role": "assistant", "content": line,
                         "ts": time.time()})
                    s["updated"] = time.strftime("%Y-%m-%d %H:%M:%S")
                    break
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                _json.dump(d, f, ensure_ascii=False, indent=2)
            os.replace(tmp, self.path)
        except Exception as ex:
            log("[记忆] 直接写会话失败: %s: %s"
                % (type(ex).__name__, ex), logging.WARNING)

    def _append_pairs_to_chat_file(self, pairs, shot_path=""):
        """不开聊天窗口，把多条 (role, content) 追加到 chats.json 当前会话。

        文件不存在时自动创建（首次使用也能看到记录）。
        """
        try:
            data = None
            if os.path.exists(self.path):
                try:
                    with open(self.path, "r", encoding="utf-8") as f:
                        data = json.load(f)
                except Exception:
                    data = None
            if not isinstance(data, dict):
                data = {"sessions": [], "current": None}
            sessions = data.get("sessions")
            if not isinstance(sessions, list):
                sessions = []
                data["sessions"] = sessions
            # 没有会话就建一个
            if not sessions:
                sid = time.strftime("%Y%m%d%H%M%S") + "000"
                sessions.append({
                    "id": sid, "title": "看看屏幕", "messages": [],
                    "summary": "", "summarized_upto": 0,
                    "created": time.strftime("%Y-%m-%d %H:%M:%S"),
                    "updated": time.strftime("%Y-%m-%d %H:%M:%S"),
                })
                data["current"] = sid
            cur = data.get("current")
            sess = None
            for s in sessions:
                if s.get("id") == cur:
                    sess = s
                    break
            if sess is None:
                sess = max(sessions, key=lambda x: x.get("updated") or "")
                data["current"] = sess.get("id")
            msgs = sess.setdefault("messages", [])
            for role, content in pairs:
                content = (content or "").strip()
                if content:
                    item = {"role": role, "content": content}
                    # 截图挂在第一条 user 消息上
                    if (shot_path and role == "user"
                            and content.startswith("[看看屏幕]")):
                        item["image"] = shot_path
                    msgs.append(item)
            stamp = time.strftime("%Y-%m-%d %H:%M:%S")
            sess["updated"] = stamp
            data["updated"] = stamp
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            os.replace(tmp, self.path)
            return True
        except Exception as ex:
            log("[看看屏幕] 写聊天记录失败: %s" % ex, logging.WARNING)
            return False

    def _append_to_chat_file(self, user_text, assistant_text):
        """不开聊天窗口，直接把两条消息追加到 chats.json 的当前会话。"""
        try:
            if not os.path.exists(self.path):
                return False
            with open(self.path, "r", encoding="utf-8") as f:
                data = json.load(f)
            sessions = data.get("sessions") or []
            if not sessions:
                return False
            cur = data.get("current")
            sess = None
            for s in sessions:
                if s.get("id") == cur:
                    sess = s
                    break
            if sess is None:
                sess = max(sessions, key=lambda x: x.get("updated") or "")
            msgs = sess.setdefault("messages", [])
            msgs.append({"role": "user", "content": user_text})
            msgs.append({"role": "assistant", "content": assistant_text})
            stamp = time.strftime("%Y-%m-%d %H:%M:%S")
            sess["updated"] = stamp
            data["updated"] = stamp
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            os.replace(tmp, self.path)
            return True
        except Exception as ex:
            log("[看看屏幕] 写聊天记录失败: %s" % ex, logging.WARNING)
            return False
