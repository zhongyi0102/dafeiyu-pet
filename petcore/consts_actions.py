# -*- coding: utf-8 -*-
"""动画链、转向样式、动作表、帧序列与时节特效常量（从 consts.py 拆出）。"""
import datetime
import os
from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from petcore.consts import SPRITE_DIR

# ===== 动画链（每只宠物独立运行） =====
ANIM_CROSS_FADE_MS = 150
# 类别权重默认值（可被 config.json 的 animation_weights 覆盖）
ACTION_CATEGORY_WEIGHTS = {"idle": 10, "turn": 5, "move": 5}
# name: category 类别 / weight 自身权重 / duration 时长(秒) / moves 是否移动
# 可选字段：
#   tier        small / medium / large（默认 small）—— 决定冷却与调度概率
#   cooldown    同动作冷却秒数（不填则按 tier 默认）
#   time_of_day morning / noon / evening / night / any（只提高权重，不强制）
#   frames_dir / fps / loop / hold_last / facing —— 帧序列动画（见第 12 节）
#   turn_from / turn_to / reverse / mirror —— 转向帧动画（见 13 节）
ACTIONS = {
    # ---- 待机：小动作（高权重、短、无冷却）----
    "idle_breath":  {"category": "idle", "weight": 6, "duration": 10.0, "moves": False,
                     "tier": "small", "fps": 12, "loop": True, "facing": "front"},
    "idle_stretch": {"category": "idle", "weight": 3, "duration": 10.0, "moves": False,
                     "tier": "medium", "fps": 12, "loop": False, "hold_last": False,
                     "facing": "front"},
    # ---- 素材动作（dsh-pet 画师原画，已通过 anim_audit 审计）----
    "idle_hum":     {"category": "idle", "weight": 3, "duration": 10.0, "moves": False,
                     "tier": "small", "fps": 12, "loop": False, "facing": "front"},
    "idle_fan":     {"category": "idle", "weight": 2, "duration": 10.0, "moves": False,
                     "tier": "small", "time_of_day": "noon",
                     "fps": 12, "loop": False, "facing": "front"},
    "idle_rubeye":  {"category": "idle", "weight": 2, "duration": 10.0, "moves": False,
                     "tier": "medium", "cooldown": 30.0,
                     "fps": 12, "loop": False, "facing": "front"},
    "idle_shy2":    {"category": "idle", "weight": 1, "duration": 10.0, "moves": False,
                     "tier": "medium", "cooldown": 60.0,
                     "fps": 12, "loop": False, "facing": "front"},
    "idle_bubble":  {"category": "idle", "weight": 2, "duration": 10.0, "moves": False,
                     "tier": "large", "cooldown": 180.0,
                     "fps": 12, "loop": False, "facing": "front"},
    "idle_play":    {"category": "idle", "weight": 2, "duration": 10.0, "moves": False,
                     "tier": "large", "cooldown": 180.0,
                     "fps": 12, "loop": False, "facing": "front"},
    "idle_360":     {"category": "idle", "weight": 1, "duration": 10.0, "moves": False,
                     "tier": "large", "cooldown": 240.0,
                     "fps": 12, "loop": False, "facing": "front"},
    "idle_whale":   {"category": "idle", "weight": 1, "duration": 10.0, "moves": False,
                     "tier": "large", "cooldown": 300.0,
                     "fps": 12, "loop": False, "facing": "front"},
    "idle_dance":   {"category": "idle", "weight": 1, "duration": 10.0, "moves": False,
                     "tier": "large", "cooldown": 240.0, "time_of_day": "evening",
                     "fps": 12, "loop": False, "facing": "front"},
    "idle_music":   {"category": "idle", "weight": 1, "duration": 10.0, "moves": False,
                     "tier": "large", "cooldown": 300.0,
                     "fps": 12, "loop": False, "facing": "front"},
    "idle_flute":   {"category": "idle", "weight": 1, "duration": 10.0, "moves": False,
                     "tier": "large", "cooldown": 300.0,
                     "fps": 12, "loop": True, "facing": "front"},
    "idle_code":    {"category": "idle", "weight": 1, "duration": 10.0, "moves": False,
                     "tier": "large", "cooldown": 300.0, "time_of_day": "night",
                     "fps": 12, "loop": False, "facing": "front"},
    "idle_brush":   {"category": "idle", "weight": 1, "duration": 10.0, "moves": False,
                     "tier": "large", "cooldown": 300.0, "time_of_day": "morning",
                     "fps": 12, "loop": False, "facing": "front"},
    # ---- 待机：犯困 / 久坐 / 睡觉（久无互动时权重提升）----
    "idle_yawn":    {"category": "idle", "weight": 2, "duration": 10.0, "moves": False,
                     "tier": "medium", "cooldown": 30.0, "time_of_day": "night",
                     "fps": 12, "loop": False, "hold_last": False, "facing": "front"},
    # 注：idle_rubeye 已在上面「扩展待机池」里定义（duration 10.0 + 全字段）。
    # 这里原本还有一处残缺定义（duration 1.0、缺 fps/loop/facing），
    # Python 字典后定义覆盖前者 → 实际生效的是残缺版，动作只播 1 秒。
    # ruff F601 抓出重复键，已删除残缺的那处，保留完整定义。
    "idle_lie":     {"category": "idle", "weight": 1, "duration": 10.0, "moves": False,
                     "tier": "large", "cooldown": 180.0},
    "idle_sleep":   {"category": "idle", "weight": 1, "duration": 10.0, "moves": False,
                     "tier": "large", "cooldown": 240.0,
                     "fps": 12, "loop": False, "hold_last": False, "facing": "front"},
    # ---- 转向 ----
    # ---- 扩展待机池（30 个，画师原画）----
    "idle_cat": {"category": "idle", "weight": 2, "duration": 10.0, "moves": False,
                  "tier": "large", "cooldown": 240,
                  "fps": 12, "loop": False, "hold_last": False, "facing": "front"},
    "idle_swing": {"category": "idle", "weight": 1, "duration": 10.0, "moves": False,
                  "tier": "large", "cooldown": 300,
                  "fps": 12, "loop": False, "hold_last": False, "facing": "front"},
    "idle_horse": {"category": "idle", "weight": 1, "duration": 10.0, "moves": False,
                  "tier": "large", "cooldown": 300,
                  "fps": 12, "loop": False, "hold_last": False, "facing": "front"},
    "idle_kick": {"category": "idle", "weight": 2, "duration": 10.0, "moves": False,
                  "tier": "medium", "cooldown": 90,
                  "fps": 12, "loop": False, "hold_last": False, "facing": "front"},
    "idle_kite": {"category": "idle", "weight": 1, "duration": 10.0, "moves": False,
                  "tier": "large", "cooldown": 300, "time_of_day": "下午",
                  "fps": 12, "loop": False, "hold_last": False, "facing": "front"},
    "idle_balloon": {"category": "idle", "weight": 2, "duration": 10.0, "moves": False,
                  "tier": "medium", "cooldown": 90,
                  "fps": 12, "loop": False, "hold_last": False, "facing": "front"},
    "idle_top": {"category": "idle", "weight": 2, "duration": 10.0, "moves": False,
                  "tier": "medium", "cooldown": 90,
                  "fps": 12, "loop": False, "hold_last": False, "facing": "front"},
    "idle_gift": {"category": "idle", "weight": 1, "duration": 10.0, "moves": False,
                  "tier": "large", "cooldown": 300,
                  "fps": 12, "loop": False, "hold_last": False, "facing": "front"},
    "idle_dove": {"category": "idle", "weight": 1, "duration": 10.0, "moves": False,
                  "tier": "large", "cooldown": 300,
                  "fps": 12, "loop": False, "hold_last": False, "facing": "front"},
    "idle_magic": {"category": "idle", "weight": 1, "duration": 10.0, "moves": False,
                  "tier": "large", "cooldown": 300,
                  "fps": 12, "loop": False, "hold_last": False, "facing": "front"},
    "idle_juggle": {"category": "idle", "weight": 1, "duration": 10.0, "moves": False,
                  "tier": "large", "cooldown": 300,
                  "fps": 12, "loop": False, "hold_last": False, "facing": "front"},
    "idle_chess": {"category": "idle", "weight": 1, "duration": 10.0, "moves": False,
                  "tier": "large", "cooldown": 300,
                  "fps": 12, "loop": False, "hold_last": False, "facing": "front"},
    "idle_animal": {"category": "idle", "weight": 1, "duration": 10.0, "moves": False,
                  "tier": "large", "cooldown": 360,
                  "fps": 12, "loop": False, "hold_last": False, "facing": "front"},
    "idle_bfly": {"category": "idle", "weight": 1, "duration": 10.0, "moves": False,
                  "tier": "large", "cooldown": 360, "time_of_day": "上午",
                  "fps": 12, "loop": False, "hold_last": False, "facing": "front"},
    "idle_flower": {"category": "idle", "weight": 1, "duration": 10.0, "moves": False,
                  "tier": "large", "cooldown": 360,
                  "fps": 12, "loop": False, "hold_last": False, "facing": "front"},
    "idle_maid": {"category": "idle", "weight": 1, "duration": 10.0, "moves": False,
                  "tier": "large", "cooldown": 360,
                  "fps": 12, "loop": False, "hold_last": False, "facing": "front"},
    "idle_record": {"category": "idle", "weight": 2, "duration": 10.0, "moves": False,
                  "tier": "medium", "cooldown": 120,
                  "fps": 12, "loop": False, "hold_last": False, "facing": "front"},
    "idle_dress": {"category": "idle", "weight": 1, "duration": 10.0, "moves": False,
                  "tier": "large", "cooldown": 360,
                  "fps": 12, "loop": False, "hold_last": False, "facing": "front"},
    "idle_snack": {"category": "idle", "weight": 2, "duration": 10.0, "moves": False,
                  "tier": "medium", "cooldown": 120,
                  "fps": 12, "loop": False, "hold_last": False, "facing": "front"},
    "idle_water": {"category": "idle", "weight": 2, "duration": 10.0, "moves": False,
                  "tier": "medium", "cooldown": 120, "time_of_day": "中午",
                  "fps": 12, "loop": False, "hold_last": False, "facing": "front"},
    "idle_mad": {"category": "idle", "weight": 2, "duration": 10.0, "moves": False,
                  "tier": "medium", "cooldown": 150,
                  "fps": 12, "loop": False, "hold_last": False, "facing": "front"},
    "idle_scare": {"category": "idle", "weight": 2, "duration": 10.0, "moves": False,
                  "tier": "medium", "cooldown": 150,
                  "fps": 12, "loop": False, "hold_last": False, "facing": "front"},
    "idle_knock": {"category": "idle", "weight": 3, "duration": 10.0, "moves": False,
                  "tier": "small",
                  "fps": 12, "loop": False, "hold_last": False, "facing": "front"},
    "idle_grab": {"category": "idle", "weight": 2, "duration": 10.0, "moves": False,
                  "tier": "medium", "cooldown": 90,
                  "fps": 12, "loop": False, "hold_last": False, "facing": "front"},
    "idle_car": {"category": "idle", "weight": 1, "duration": 10.0, "moves": False,
                  "tier": "large", "cooldown": 300,
                  "fps": 12, "loop": False, "hold_last": False, "facing": "front"},
    "idle_squat": {"category": "idle", "weight": 3, "duration": 10.0, "moves": False,
                  "tier": "small",
                  "fps": 12, "loop": False, "hold_last": False, "facing": "front"},
    "idle_wake": {"category": "idle", "weight": 2, "duration": 10.0, "moves": False,
                  "tier": "medium", "cooldown": 120,
                  "fps": 12, "loop": False, "hold_last": False, "facing": "front"},
    "idle_tail": {"category": "idle", "weight": 2, "duration": 10.0, "moves": False,
                  "tier": "medium", "cooldown": 90,
                  "fps": 12, "loop": False, "hold_last": False, "facing": "front"},
    "idle_look": {"category": "idle", "weight": 4, "duration": 10.0, "moves": False,
                  "tier": "small",
                  "fps": 12, "loop": False, "hold_last": False, "facing": "front"},
    "idle_run": {"category": "idle", "weight": 2, "duration": 10.0, "moves": False,
                  "tier": "medium", "cooldown": 90,
                  "fps": 12, "loop": False, "hold_last": False, "facing": "front"},
    # ---- 吃饭动作（不参与随机链，只由喂食触发；weight=0）----
    "eat_fish":   {"category": "event", "weight": 0, "duration": 10.0, "moves": False,
                   "tier": "large", "fps": 8, "loop": False, "facing": "front"},
    "eat_cake":   {"category": "event", "weight": 0, "duration": 10.0, "moves": False,
                   "tier": "large", "fps": 8, "loop": False, "facing": "front"},
    "eat_candy":  {"category": "event", "weight": 0, "duration": 10.0, "moves": False,
                   "tier": "large", "fps": 8, "loop": False, "facing": "front"},
    "eat_dango":  {"category": "event", "weight": 0, "duration": 10.0, "moves": False,
                   "tier": "large", "fps": 8, "loop": False, "facing": "front"},
    "eat_gem":    {"category": "event", "weight": 0, "duration": 10.0, "moves": False,
                   "tier": "large", "fps": 8, "loop": False, "facing": "front"},
    "eat_rice":   {"category": "event", "weight": 0, "duration": 10.0, "moves": False,
                   "tier": "large", "fps": 8, "loop": False, "facing": "front"},
    "eat_hotpot": {"category": "event", "weight": 0, "duration": 10.0, "moves": False,
                   "tier": "large", "fps": 8, "loop": False, "facing": "front"},
    "eat_water":  {"category": "event", "weight": 0, "duration": 10.0, "moves": False,
                   "tier": "large", "fps": 8, "loop": False, "facing": "front"},
    "eat_snack":  {"category": "event", "weight": 0, "duration": 10.0, "moves": False,
                   "tier": "large", "fps": 8, "loop": False, "facing": "front"},
    # ---- 工作状态动作（不参与随机链，只由聊天状态触发；weight=0）----
    "work_think":  {"category": "event", "weight": 0, "duration": 10.0, "moves": False,
                    "tier": "large", "fps": 8, "loop": True, "facing": "front"},
    "work_busy":   {"category": "event", "weight": 0, "duration": 10.0, "moves": False,
                    "tier": "large", "fps": 8, "loop": True, "facing": "front"},
    "work_wait":   {"category": "event", "weight": 0, "duration": 10.0, "moves": False,
                    "tier": "large", "fps": 8, "loop": True, "facing": "front"},
    "work_ok":     {"category": "event", "weight": 0, "duration": 10.0, "moves": False,
                    "tier": "large", "fps": 8, "loop": False, "facing": "front"},
    "work_err":    {"category": "event", "weight": 0, "duration": 4.88, "moves": False,
                    "tier": "large", "fps": 8, "loop": False, "facing": "front"},
    # ---- 余额动作（不参与随机链，只由「查看余额」触发；weight=0）----
    "bal_full":  {"category": "event", "weight": 0, "duration": 10.0, "moves": False,
                  "tier": "large", "fps": 8, "loop": False, "facing": "front"},
    "bal_good":  {"category": "event", "weight": 0, "duration": 10.0, "moves": False,
                  "tier": "large", "fps": 8, "loop": False, "facing": "front"},
    "bal_ok":    {"category": "event", "weight": 0, "duration": 10.0, "moves": False,
                  "tier": "large", "fps": 8, "loop": False, "facing": "front"},
    "bal_low":   {"category": "event", "weight": 0, "duration": 10.0, "moves": False,
                  "tier": "large", "fps": 8, "loop": False, "facing": "front"},
    "bal_empty": {"category": "event", "weight": 0, "duration": 10.0, "moves": False,
                  "tier": "large", "fps": 8, "loop": False, "facing": "front"},
    "bal_zero":  {"category": "event", "weight": 0, "duration": 10.0, "moves": False,
                  "tier": "large", "fps": 8, "loop": False, "facing": "front"},
    # ---- 节日动作（不参与随机链，只由时节特效触发；weight=0）----
    "fx_newyear2":  {"category": "event", "weight": 0, "duration": 10.0, "moves": False,
                     "tier": "large", "fps": 8, "loop": False, "facing": "front"},
    "fx_dragon":    {"category": "event", "weight": 0, "duration": 10.0, "moves": False,
                     "tier": "large", "fps": 8, "loop": False, "facing": "front"},
    "fx_midautumn": {"category": "event", "weight": 0, "duration": 10.0, "moves": False,
                     "tier": "large", "fps": 8, "loop": False, "facing": "front"},
    "fx_halloween": {"category": "event", "weight": 0, "duration": 10.0, "moves": False,
                     "tier": "large", "fps": 8, "loop": False, "facing": "front"},
    "fx_xmas":      {"category": "event", "weight": 0, "duration": 10.0, "moves": False,
                     "tier": "large", "fps": 8, "loop": False, "facing": "front"},
    "fx_firework":  {"category": "event", "weight": 0, "duration": 10.0, "moves": False,
                     "tier": "large", "fps": 8, "loop": False, "facing": "front"},
    "fx_winter":    {"category": "event", "weight": 0, "duration": 10.0, "moves": False,
                     "tier": "large", "fps": 8, "loop": False, "facing": "front"},
    "fx_chrysanth": {"category": "event", "weight": 0, "duration": 10.0, "moves": False,
                     "tier": "large", "fps": 8, "loop": False, "facing": "front"},
    "fx_river":     {"category": "event", "weight": 0, "duration": 10.0, "moves": False,
                     "tier": "large", "fps": 8, "loop": False, "facing": "front"},
    # ---- 拖拽（不参与随机链）----
    "drag":         {"category": "event", "weight": 0, "duration": 10.0, "moves": False,
                     "tier": "large", "fps": 12, "loop": True, "facing": "front"},
    # ---- 移动 ----
    "walk":         {"category": "move", "weight": 6, "duration": 10.0, "moves": True,
                     "tier": "small", "fps": 12, "loop": True, "facing": "front"},
    "hop":          {"category": "move", "weight": 4, "duration": 10.0, "moves": True,
                     "tier": "small", "fps": 12, "loop": True, "facing": "front"},
}
# 内部朝向映射：不是可播动作，只给 _set_dir / _steer_or_pick 用
TURN_DIRS = {"turn_left": ("left", -1), "turn_right": ("right", 1),
             "turn_up": ("up", None), "turn_down": ("down", None)}

# ===== 转向样式（代码转身过程，3D 翻转感）=====
TURN_STYLE = {
    "duration_ms": 460,     # 整个转身过程时长（够长才不"跳帧"）
    "squash_x": 0.30,       # 最窄处横向压到原来的比例（0.3 兼顾隐蔽与自然）
    "crouch": 0.045,        # 下蹲比例（垂直轻微压缩，体积守恒感）
    "overshoot": 0.08,      # 展开时的过冲回弹（别太大，避免"果冻"感）
    "hop": 3.0,             # 结束时小跳高度（像素，别太大）
    "line_chance": 0.30,    # 冒小气泡的概率
    "lines": ["嗯？", "哼！", "嗯……", "唔？", "看什么看。", "才没在看你。"],
    # 3D 翻转感：压扁时纵向补偿 + 明暗变化
    "volume_keep": 0.06,    # 纵向补偿强度（极小，只做"有厚度"的暗示）
    "shade": 0.28,          # 最窄处的变暗比例（模拟侧面受光）
    "edge_hold": 0.16,      # 在极窄处停留的时间比例（让切换更隐蔽）
}
TURN_STRENGTH_CHOICES = (("弱", 0.55), ("中", 0.80), ("强", 1.00))
TURN_STRENGTH_DEFAULT = 1.00

# ===== 代码变形动作幅度 =====
# 说明：*_sy 类形变以脚底线为锚向上生长，幅度过大会让宠物"突然长高"，
# 因此纵向幅度控制在 ~6% 以内，横向/旋转可以大一些。
ACTION_STYLE = {
    "breath_amp": 0.022,    # 呼吸起伏（峰峰 ≈4.4%）
    "sway_deg": 8.5,        # 摇摆角度
    "stretch_sy": 0.06,     # 伸懒腰垂直拉伸（配合 sx 收窄，像人伸懒腰）
    "stretch_sx": -0.045,
    "look_dx": 12.0,        # 东张西望位移
    "look_rot": 3.5,        # 东张西望附加的轻微转头
    "walk_dy": 9.0,         # 走动上下浮动
    "pat_rot": 11.0,
    "pat_sy": -0.055,
    "poke_sx": 0.16,
    "poke_dx": 6.0,
    "stroke_rot": 9.0,
    "stroke_dx": 7.5,
    "turn_rot": 9.0,
    "jump_dy": 30.0,
    # 坐下 / 趴着 / 睡觉：用"下压 + 横向变宽"表现，而不是单纯拉高
    "sit_sy": -0.10,        # 坐下：略微压低
    "sit_sx": 0.05,         # 坐下：略微变宽（重心下沉感）
    "lie_sy": -0.095,
    "lie_sx": 0.095,
    "sleep_sy": -0.09,
    "sleep_sx": 0.05,
    "yawn_sy": 0.055,       # 打哈欠：小幅拉伸 + 微后仰
    "yawn_rot": -2.5,
    "doze_sy": -0.05,       # 犯困：低头下压
    "doze_dy": 2.5,
}
ACTION_STRENGTH_CHOICES = (("弱", 0.55), ("中", 0.80), ("强", 1.00))
ACTION_STRENGTH_DEFAULT = 1.00

# ===== 翻唱短评（本地文案，不调模型）=====
# 唱完短评：翻唱成功后跟在语音卡片后面发一句。
# {song} 会被替换成歌名（没有歌名时整句不带书名号版本）。
COVER_DONE_LINES = [
    "哼，《{song}》唱完啦……才、才不是特地唱给你听的。",
    "唱好了。《{song}》，就、就这一次哦。",
    "《{song}》给你唱了，别、别一副理所当然的样子。",
    "听出来了吧？《{song}》我可是认真唱的。",
    "嗓子有点累了……《{song}》还行吧？",
    "喏，《{song}》。好听就说好听嘛，笨蛋。",
    "这首歌练过的，别以为我随口就唱。",
    "唱完啦。要夸就快点夸，我等着呢。",
    "《{song}》送你了……才没有别的意思。",
    "怎么样？我唱得比原唱好吧，哼。",
]

# 翻唱失败短评：下载/分离/换音色失败时发一句，代替原来直接甩错误详情。
# 注意：这些句子不指明具体失败环节（搜索/下载/分离/换音色/混音）。
# 真实原因写在 error.log 的 [翻唱] 行里，界面只需人设化的一句。
COVER_FAIL_LINES = [
    "唔……这次没唱成，出了点小状况。",
    "失败啦。不是我不肯唱，是它不配合。",
    "这次没弄好……等会儿再试一次好不好。",
    "这歌暂时唱不了，换一首吧。",
    "唔……又没成功，笨蛋，别催我。",
    "没弄成。我也很烦，下次一定唱给你听。",
    "嗓子准备好了，可它掉链子了。",
    "唔，失败了。要不……你再点一次？",
]

# 翻唱进行中又来一次翻唱请求：不启动第二个任务，回一句傲娇短话。
# 不带括号动作，不指明环节。
COVER_BUSY_LINES = [
    "上一首还没唱完呢，等会儿嘛。",
    "急什么，我这还在唱着呢。",
    "唔……一次只能唱一首，笨蛋。",
    "别催，唱完这首再说。",
    "上一首还没好，你倒是挺心急。",
    "排队去，我只有一张嘴。",
]

# ===== 情绪反馈（聊天内容 → 动作）=====# ===== 情绪反馈（聊天内容 → 动作）=====
# 规则：按顺序匹配关键词，命中第一个就播对应动作。
# 只匹配"用户说的话"和"宠物回复"，用于让动作跟上情绪。
MOOD_ACTIONS = (
    # (情绪名, 关键词组, 动作, 冷却秒数)
    ("shy", ("害羞", "脸红", "不好意思", "夸", "可爱", "喜欢你", "爱你",
             "想你", "抱抱", "摸摸"), "idle_shy2", 20),
    ("happy", ("哈哈", "开心", "太好了", "成功", "搞定", "棒", "厉害",
               "谢谢", "耶"), "idle_dance", 20),
    ("angry", ("生气", "讨厌", "烦", "滚", "闭嘴", "笨", "蠢", "不行",
               "生气"), "idle_mad", 20),
    ("sad", ("难过", "伤心", "哭", "累", "失败", "完蛋", "郁闷",
             "难受"), "idle_rubeye", 25),
    ("tired", ("困", "睡", "熬夜", "好晚", "累了", "休息"), "idle_yawn", 25),
    ("surprise", ("居然", "竟然", "什么", "真的假的", "不会吧",
                  "震惊", "哇"), "idle_scare", 20),
    ("play", ("玩", "游戏", "一起", "陪我", "无聊"), "idle_play", 25),
    ("music", ("歌", "音乐", "唱", "听歌", "旋律"), "idle_music", 25),
)

# 情绪动作的全局冷却（避免连续几条消息反复播）
MOOD_COOLDOWN_DEFAULT = 20

# ===== 工作状态联动（照 dsh-pet 的 6 档）=====
# 档位 -> (动作名, 是否常驻循环, 冒泡文案)
WORK_STATES = {
    "thinking": ("work_think", True, None),          # 模型开始思考（请求已发出）
    "working": ("work_busy", True, None),            # 首个字到达，正在输出
    "waiting": ("work_wait", True, None),            # 等待用户确认/输入
    "success": ("work_ok", False, None),             # 一轮完成
    "error": ("work_err", False, None),              # 出错
    "idle": (None, False, None),                     # 空闲，回到正常动画链
}
WORK_STATE_ORDER = ("thinking", "working", "waiting", "success", "error", "idle")
# 完成/出错这类终态动画播完后自动回 idle 的等待秒数
WORK_RESULT_HOLD = 2.2

# ===== 待机分级（tier）=====
# 选 tier 的概率，可在 config.json 的 animation_tiers 覆盖
ANIMATION_TIERS_DEFAULT = {"small": 0.70, "medium": 0.25, "large": 0.05}
# 同一动作的冷却（秒）
TIER_COOLDOWN = {"small": 0.0, "medium": 30.0, "large": 180.0}
# 该 tier 两次出现之间的全局最短间隔（秒）
TIER_GLOBAL_GAP = {"small": 0.0, "medium": 15.0, "large": 60.0}
VALID_TIERS = ("small", "medium", "large")
# 有帧动画时，同一动作的代码变形版本权重打折
FRAME_CODE_WEIGHT = 0.40

# ===== 久无互动升级 =====
IDLE_BORED_AFTER = 300.0      # 5 分钟：打哈欠/犯困权重提高
IDLE_SIT_AFTER = 600.0        # 10 分钟：进入坐下/趴着
IDLE_SLEEP_AFTER = 1200.0     # 20 分钟：进入睡觉
IDLE_BORED_BOOST = 3.0        # 犯困类权重倍数
SLEEP_ZZZ_LINES = ["Zzz…", "呼…呼…", "（睡着了）", "（哼，梦里也在嫌弃你）", "（别走……）"]
IDLE_TIRED_ACTIONS = ("idle_yawn", "idle_rubeye")
IDLE_SIT_ACTIONS = ("idle_lie", "idle_sleep")
IDLE_SLEEP_ACTIONS = ("idle_sleep",)

# ===== 连招（COMBOS）：整段播放，被打断即终止 =====
COMBOS = {
    "yawn_rub_stretch": {
        "tier": "large",
        "steps": ["idle_yawn", "idle_rubeye", "idle_stretch"],
        "duration": [1.2, 1.0, 1.5],
        "label": "打哈欠 → 揉眼睛 → 伸懒腰",
    },
}

# 时段划分：9 档（照 dsh-pet 的 SLOTS，比原来 4 档细）
# [起始小时, 时段]，按起始小时从晚到早排列，匹配时取第一个不超过当前小时的档
TIME_SLOTS = [
    (23, "深夜"),
    (19, "晚上"),
    (17, "傍晚"),
    (13, "下午"),
    (11, "中午"),
    (9,  "上午"),
    (7,  "早上"),
    (5,  "清晨"),
    (0,  "凌晨"),
]
# 动作的 time_of_day 支持 9 档 + any；同时保留旧的 4 档名做兼容映射
TIME_SLOT_ALIAS = {
    "morning": ("清晨", "早上", "上午"),
    "noon": ("中午",),
    "evening": ("下午", "傍晚", "晚上"),
    "night": ("晚上", "深夜", "凌晨"),
}
VALID_TIME_OF_DAY = tuple([name for _h, name in TIME_SLOTS]) + (
    "morning", "noon", "evening", "night", "any")


def current_time_slot(now=None):
    """返回 9 档之一，如「深夜」「下午」。"""
    h = (now or datetime.datetime.now()).hour
    for start, name in TIME_SLOTS:
        if h >= start:
            return name
    return "凌晨"



def time_matches(tag, now=None):
    """动作的 time_of_day 标签是否命中当前时段（支持 9 档与旧的 4 档）。"""
    if not tag or tag == "any":
        return True
    slot = current_time_slot(now)
    if tag == slot:
        return True
    # 旧 4 档写法：命中它覆盖的任一细档即算命中
    names = TIME_SLOT_ALIAS.get(tag)
    return bool(names and slot in names)



# ===== 帧序列动画（sprites/anim/<动作名>/0001.png ...） =====
FRAME_ANIM_DIR = os.path.join(SPRITE_DIR, "anim")
FRAME_ANIM_MAX_CACHE = 4        # 最多同时缓存多少个动作的帧（LRU 淘汰；120 帧/动作约 25MB）
FRAME_ANIM_EXTS = (".png",)
FRAME_ANIM_FPS_DEFAULT = 12.0
# 动作 spec 里可选的帧动画字段：
#   frames_dir  帧目录名（默认 = 动作名，位于 sprites/anim/ 下）
#   fps         播放帧率
#   loop        是否循环（False 时播完停在最后一帧或回到代码变形）
#   hold_last   非循环时是否保持最后一帧
#   facing      front / side / back（决定左右镜像与朝向映射）
FRAME_FIELDS = ("frames_dir", "fps", "loop", "hold_last", "facing")
VALID_FACING = ("front", "side", "back")
FACING_TO_NAME = {"front": "正面", "side": "侧面", "back": "背面"}


class FrameAnimCache:
    """帧序列缓存：按 (动作名, 高度) 缓存预缩放后的 QPixmap 列表，LRU 淘汰。"""

    def __init__(self, max_items=FRAME_ANIM_MAX_CACHE):
        self.max_items = max(1, int(max_items))
        self._cache = {}          # key -> {"frames": [QPixmap], "bytes": int, "seq": int}
        self._order = []          # key 使用顺序（末尾最新）
        self._seq = 0
        self._failed = set()      # 加载失败过的 key，避免反复读盘
        self.errors = []          # 最近的错误（同时写 error.log）

    # ---------- 路径 ----------
    @staticmethod
    def dir_for(action, spec):
        sub = (spec or {}).get("frames_dir") or action
        return os.path.join(FRAME_ANIM_DIR, sub)

    @staticmethod
    def list_frames(action, spec):
        """列出目录里全部 png，按文件名排序。返回 (paths, error)。"""
        d = FrameAnimCache.dir_for(action, spec)
        if not os.path.isdir(d):
            return [], "帧目录不存在: %s" % d
        try:
            names = [n for n in os.listdir(d)
                     if os.path.splitext(n)[1].lower() in FRAME_ANIM_EXTS]
        except Exception as ex:
            return [], "读取帧目录失败 %s: %s" % (d, ex)
        if not names:
            return [], "帧目录为空（没有 png）: %s" % d
        names.sort()
        return [os.path.join(d, n) for n in names], None

    # ---------- 加载 ----------
    def get(self, action, spec, height):
        """返回预缩放到 height 的帧列表；失败返回 (None, error)。"""
        key = (action, int(height))
        if key in self._failed:
            return None, self._last_error.get(key, "此前加载失败")
        item = self._cache.get(key)
        if item is not None:
            self._touch(key)
            return item["frames"], None
        frames, err = self._load(action, spec, int(height))
        if err:
            self._failed.add(key)
            self._last_error = getattr(self, "_last_error", {})
            self._last_error[key] = err
            self.errors.append(err)
            return None, err
        total = sum(p.width() * p.height() * 4 for p in frames)
        self._cache[key] = {"frames": frames, "bytes": total}
        self._order.append(key)
        self._evict()
        return frames, None

    def _load(self, action, spec, height):
        paths, err = self.list_frames(action, spec)
        if err:
            return None, err
        frames = []
        sizes = set()
        for path in paths:
            pix = QPixmap(path)
            if pix.isNull():
                return None, "帧图片无法读取: %s" % path
            sizes.add((pix.width(), pix.height()))
            frames.append(pix)
        if len(sizes) > 1:
            # 尺寸不一致：统一缩放到第一帧的画布尺寸（保持脚底线对齐），并记录
            w0, h0 = frames[0].width(), frames[0].height()
            fixed = []
            for pix in frames:
                if (pix.width(), pix.height()) != (w0, h0):
                    fixed.append(pix.scaled(w0, h0, Qt.AspectRatioMode.KeepAspectRatio,
                                            Qt.TransformationMode.SmoothTransformation))
                else:
                    fixed.append(pix)
            frames = fixed
            msg = ("帧尺寸不一致（%s），已统一到 %dx%d：%s"
                   % (action, w0, h0, FrameAnimCache.dir_for(action, spec)))
            self.errors.append(msg)
        # 预缩放到当前宠物尺寸
        if height > 0:
            scaled = []
            for pix in frames:
                if pix.height() != height:
                    scaled.append(pix.scaledToHeight(height,
                                                     Qt.TransformationMode.SmoothTransformation))
                else:
                    scaled.append(pix)
            frames = scaled
        if not frames:
            return None, "没有可用帧: %s" % action
        return frames, None

    # ---------- LRU ----------
    def _touch(self, key):
        if key in self._order:
            self._order.remove(key)
        self._order.append(key)

    def _evict(self):
        while len(self._cache) > self.max_items:
            old = self._order.pop(0)
            self._cache.pop(old, None)

    # ---------- 统计 / 清理 ----------
    def stats(self):
        """返回 (动作数, 估算字节数)。"""
        n = len(self._cache)
        total = sum(it["bytes"] for it in self._cache.values())
        return n, total

    def clear(self, action=None):
        if action is None:
            self._cache.clear()
            self._order.clear()
            self._failed.clear()
            return
        for key in list(self._cache):
            if key[0] == action:
                self._cache.pop(key, None)
                if key in self._order:
                    self._order.remove(key)
        for key in list(self._failed):
            if key[0] == action:
                self._failed.discard(key)

_FRAME_CACHE = FrameAnimCache()


def action_spec(action):
    """动作配置：优先 ACTIONS（动画链），其次 CLICK_RESPONSES（点击回应等临时动作）。"""
    spec = ACTIONS.get(action)
    if spec:
        return spec
    return CLICK_RESPONSES.get(action)


def frame_anim_spec(action):
    """取动作的帧动画配置；没有 frames_dir 且目录不存在则返回 None。"""
    spec = action_spec(action)
    if not spec:
        return None
    if spec.get("frames_dir"):
        return spec
    # 没显式声明时，若默认目录存在也视为帧动画
    if os.path.isdir(os.path.join(FRAME_ANIM_DIR, action)):
        return spec
    return None


def action_has_frames(action):
    """这个动作是否应该走帧序列（已声明或目录存在）。"""
    return frame_anim_spec(action) is not None



# 单击回应：代码变换 + 专属台词，不连续重复
CLICK_RESPONSES = {
    "happy_jump": {
        "duration": 10.0,
        "lines": ["哼，才不是因为开心才跳的！", "被戳到了……稍、稍微有点高兴而已！",
                  "才没有很兴奋呢，只是腿有点痒~", "跳、跳给你看就是了，别一直盯着！",
                  "笨蛋，笑什么笑……我也没那么高兴啦。", "尾巴不听使唤了，才、才不是我控制的！"],
        # 这个素材带镜头推近（脚底漂移 43px），靠 camera_fix 补偿回同一视觉大小
        "fps": 12, "loop": False, "hold_last": False, "facing": "front",
    },
    "shy": {
        "duration": 10.0,
        "lines": ["别、别突然碰我啊！笨蛋……", "脸才没有红！是光线问题！",
                  "唔……看、看什么看啦。", "才不是害羞，只是有点热而已！",
                  "再这样我要躲起来了……真的。", "你、你别笑，我会生气的……大概。"],
        "fps": 12, "loop": False, "hold_last": False, "facing": "front",
    },
    "tsundere": {
        "duration": 10.0,
        "lines": ["哼，有事快说，我可是很忙的。", "才不是在等你呢，只是刚好站在这里。",
                  "别误会，我只是随便动动而已。", "哼！谁要因为你高兴啊……",
                  "笨蛋，这么简单的事也要我提醒？", "看在你来了的份上，勉强理你一下。"],
        "fps": 12, "loop": False, "hold_last": False, "facing": "front",
    },
    "tickle": {
        "duration": 10.0,
        "lines": ["呀！别挠了……哈哈，住手啦！", "痒、痒死了！不许再来！……好吧，再一下下。",
                  "哈哈哈不行了，我投降！", "别、别挠那里……笨蛋！",
                  "笑到肚子疼了啦，快停下~", "再挠我就……就……哈哈没力气了。"],
        "fps": 12, "loop": False, "hold_last": False, "facing": "front",
    },
    "wave": {
        "duration": 10.0,
        "fps": 12, "loop": False, "hold_last": False, "facing": "front",
        "lines": ["哟！今天也勉强欢迎你一下~", "哼，来了就好，我才没有一直等。",
                  "挥、挥手而已，别想太多！", "看到你了啦……嗯，挺高兴的。",
                  "笨蛋，来得这么晚，我都等困了。", "来啦？那……坐下吧，我不赶你。"],
    },
}
# Q 弹挤压曲线：结束时用一条衰减正弦做「压扁再回弹」
SQUASH_CURVE = {"freq": 3.0, "amp_x": 0.14, "amp_y": 0.12, "gain": 1.0, "decay": 2.2}
SQUASH_UNITS = 1.0        # squash_t 从 1 衰减到 0

# 动作中文名（缺省时菜单显示英文 key）
ACTION_LABELS = {
    "idle_breath": "呼吸", "idle_stretch": "伸懒腰",
    "walk": "走一段", "hop": "蹦跳一段",
    "idle_yawn": "打哈欠", "idle_rubeye": "照镜子",
    "idle_lie": "趴着", "idle_sleep": "睡觉",
    # 素材动作
    "idle_hum": "悠闲哼歌", "idle_fan": "摇扇纳凉", "idle_shy2": "屈膝礼仪",
    "idle_bubble": "吐泡泡", "idle_play": "玩魔方", "idle_360": "原地转圈",
    "idle_whale": "蓝鲸现世", "idle_dance": "可爱宅舞", "idle_music": "小提琴",
    "idle_flute": "吹笛子", "idle_code": "写代码", "idle_brush": "晨间刷牙",
    "drag": "被抓起",
    # 节日动作
    "idle_cat": "撸猫", "idle_swing": "荡秋千", "idle_horse": "骑木马", "idle_kick": "踢毽子", "idle_kite": "放风筝", "idle_balloon": "吹气球", "idle_top": "抽陀螺", "idle_gift": "拆礼物", "idle_dove": "变鸽子", "idle_magic": "扑克魔术",
    "idle_juggle": "三球抛接", "idle_chess": "下五子棋", "idle_animal": "动物环绕", "idle_bfly": "蝴蝶环绕", "idle_flower": "凭空生花", "idle_maid": "优雅女仆舞", "idle_record": "轻快记录", "idle_dress": "换装试色", "idle_snack": "偷吃零食", "idle_water": "玩水枪",
    "idle_mad": "气急败坏", "idle_scare": "被吓一跳", "idle_knock": "敲击桌面", "idle_grab": "跳起抓东西", "idle_car": "玩玩具车", "idle_squat": "原地蹲起", "idle_wake": "惊醒", "idle_tail": "尾巴拍地", "idle_look": "东张西望", "idle_run": "原地奔跑",
    "eat_fish": "吃大闸蟹", "eat_cake": "吃冰淇淋", "eat_candy": "吃糖葫芦",
    "eat_dango": "吃汤圆", "eat_gem": "吃 Token", "eat_rice": "吃白饭",
    "eat_hotpot": "涮火锅", "eat_water": "吃西瓜", "eat_snack": "大口吃零食",
    "work_think": "思考中", "work_busy": "忙碌中", "work_wait": "等待中",
    "work_ok": "完成庆祝", "work_err": "垂头叹气",
    "bal_full": "钱袋满溢", "bal_good": "金袋叮当", "bal_ok": "钱袋如常",
    "bal_low": "数金皱眉", "bal_empty": "袋空如洗", "bal_zero": "分文不剩",
    "fx_newyear2": "写福字", "fx_dragon": "舞狮头", "fx_midautumn": "赏月吃月饼",
    "fx_halloween": "讨糖南瓜灯", "fx_winter": "堆雪人", "fx_chrysanth": "赏菊",
    "fx_xmas": "装点圣诞树", "fx_firework": "放烟花",
    "fx_river": "放河灯",
}

# ===== 动作分类（菜单"动作"用；新增动作只要登记进 ACTIONS 就自动出现） =====
ACTION_CATEGORY_LABELS = {
    "idle": "待机",
    "turn": "转向",
    "move": "移动",
    "event": "节日",
}
# 余额分档逻辑与档位专属动作已移除（只保留查询与显示）。
# 档位素材文件仍在 sprites/anim/bal_*，但不再被引用。

# ===== 时节特效（纯代码绘制；预留图片素材接口） =====
# trigger: (月份, 起日, 止日) 或 lunar 名称；effect 对应下面绘制函数
SEASONAL_EFFECTS = {
    "spring_fireworks": {"label": "春节烟花", "trigger": ("02-01", "02-28"),
                         "lunar": "春节", "duration": 6.0},
    "national_fireworks": {"label": "国庆烟花", "trigger": ("10-01", "10-07"),
                           "duration": 6.0},
    "snow": {"label": "飘雪", "trigger": ("12-01", "02-15"), "duration": 8.0},
    "leaves": {"label": "秋季落叶", "trigger": ("09-15", "11-30"), "duration": 8.0},
    "petals": {"label": "春日花瓣", "trigger": ("03-01", "05-31"), "duration": 8.0},
    "moon": {"label": "中秋月亮", "trigger": None, "lunar": "中秋", "duration": 12.0},
    "pumpkin": {"label": "万圣节南瓜灯", "trigger": ("10-25", "11-02"), "duration": 10.0},
    "xmas": {"label": "圣诞装点圣诞树", "trigger": ("12-20", "12-26"), "duration": 10.0},
}
# 节日角色动作（用帧序列素材播放，配合/替代代码粒子特效）
# key 与 SEASONAL_EFFECTS 对应；value 是 sprites/anim 下的动作名
SEASONAL_ACTIONS = {
    "spring_fireworks": "fx_newyear2",    # 写福字
    "national_fireworks": "fx_firework",  # 放烟花（真实素材）
    "moon": "fx_midautumn",               # 中秋赏月吃月饼
    "pumpkin": "fx_halloween",            # 讨糖南瓜灯
    "xmas": "fx_xmas",                    # 装点圣诞树
    "snow": "fx_winter",                  # 堆雪人
    "leaves": "fx_chrysanth",             # 插茱萸赏菊
    "petals": "fx_river",                 # 放河灯（春日用）
}
SEASONAL_DEFAULT_ON = True
SEASONAL_AUTO_COOLDOWN = 1800      # 自动触发最短间隔（秒）
PARTICLE_MAX = 220                 # 粒子数量上限（性能保护）
# 图片素材接口：把 name 映射到 png 路径即可替换代码绘制；
# 为空时全部用代码粒子/叠加图形绘制。
SEASONAL_ASSETS = {
    # "snow": os.path.join(SPRITE_DIR, "fx", "snowflake.png"),
    # "petals": os.path.join(SPRITE_DIR, "fx", "petal.png"),
    # "moon": os.path.join(SPRITE_DIR, "fx", "moon.png"),
    # "pumpkin": os.path.join(SPRITE_DIR, "fx", "pumpkin.png"),
}

BALANCE_URL = "https://api.deepseek.com/user/balance"

# 智谱余额（实测可用，返回 data.availableBalance 等）
# GET https://open.bigmodel.cn/api/biz/account/query-customer-account-report
BALANCE_URL_ZHIPU = "https://open.bigmodel.cn/api/biz/account/query-customer-account-report"
# 余额来源：deepseek / zhipu（auto 时按当前配置自动判断）
BALANCE_PROVIDERS = (
    ("deepseek", "DeepSeek"),
    ("zhipu", "智谱 GLM"),
)

