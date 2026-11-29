"""scene（小程序入口场景值）目录 + 可用入口清单。

scene 决定「用户从哪个入口点开小程序」。WMPF hook 的唯一手段是把 scene 改写成
1101（调试场景）并让小程序回连 9421 —— 但入口不同，进程/容器初始化时机就不同：

  * 有些入口改写后能正常回连 9421          → SCENE_OK
  * 有些入口改写后直接把 WeChatAppEx 打崩  → SCENE_BAD（1000 有实测记录）
  * 其余入口行为未验证                    → "whitelist" 模式下一律挡掉

对外接口：
  label(scene)                  scene -> 中文入口名
  advice(scene, reason=...)     -> 「请关掉小程序，从…打开」提示语
  recommend_scene() / door_text()
"""
from __future__ import annotations

SCENE_LABELS: dict[int, str] = {
    1000: "小程序客服消息 → 客服详情页（实测不拨号）",
    1001: "发现栏小程序主入口",
    1005: "发现栏 → 小程序 → 最近使用",
    1006: "聊天顶部搜索栏",
    1007: "单聊会话小程序卡片",
    1008: "群聊会话小程序卡片",
    1009: "小程序内部页面跳转",
    1010: "长按识别小程序码",
    1011: "扫描小程序码",
    1012: "长按图片识别小程序码",
    1013: "手机相册选取小程序码",
    1017: "体验版入口页",
    1020: "公众号关联小程序",
    1022: "微信钱包入口",
    1023: "桌面图标 / 我的小程序",
    1024: "小程序 profile 页",
    1025: "附近的小程序",
    1026: "附近的小程序（列表）",
    1027: "顶部搜索栏 →「最近使用过的小程序」",
    1028: "订阅号消息卡片",
    1035: "公众号自定义菜单（旧）",
    1036: "App 分享消息卡片",
    1037: "小程序跳小程序",
    1038: "从另一小程序返回",
    1043: "公众号模板消息",
    1047: "相册长按识别",
    1053: "搜一搜",
    1058: "视频号/直播",
    1060: "音乐播放器",
    1074: "聊天顶部小程序栏",
    1089: "微信聊天主界面下拉「最近使用」",
    1090: "长按小程序码",
    1096: "聊天记录卡片",
    1101: "调试场景（hook 改写目标）",
    1102: "聊天素材打开",
    1103: "地图打开",
    1104: "游戏中心",
    1113: "聊天输入框菜单",
    1117: "我的小程序",
    1124: "扫一扫结果页",
    1131: "聊天小程序卡片（旧）",
    1145: "搜索（微信搜索页）",
    1154: "聊天框「+」菜单",
    1178: "手机号快速验证回跳",
    1206: "短信链接",
    1256: "搜索结果页（搜一搜）→ 搜索后打开",
    1260: "常用（我的小程序·常用）",
    1302: "服务（发现-小程序-服务）",
    1308: "小游戏",
}

# 已确认：改写 scene=1101 后能触发 9421 回连的入口（上游 WMPFDebugger 收集）
SCENE_OK: list[int] = [
    1005, 1007, 1008, 1011, 1012, 1027, 1035, 1037, 1053, 1074, 1145, 1178,
    1256, 1260, 1302, 1308,
]

# 已确认不可用
# 注：1000 有两个来源，要分清 ——
#   ① 容器内部尾随上报：从真实入口（1027/1005/1256）进 → 首个 scene 是真入口，之后同一 pid
#      再连发 5 条 scene=1000（间隔 ≈ 2.88 / 0.05 / 0.31 / 0.00 / 0.64 s），此时握手已完成；
#   ② 真实用户入口：小程序客服消息 → 客服详情页 → 点开小程序，首个 scene 就是 1000，
#      容器全程不拨号、也不崩（2026-11-21 实测 2/2 无握手）。
# 所以判断只看「该次打开的第一个 scene」，不要因为日志里出现 1000 就判失败。
# 改写 1000 仍会踩 issue #83，必须拦；拦掉不影响后续真正入口。
SCENE_BAD: dict[int, str] = {
    1000: "小程序客服消息/客服详情页入口（以及容器尾随上报）：首个 scene=1000 时容器不拨号 9421"
          "（2026-11-21 实测 2/2；含 --reset-between 那轮 3/3），强行改写还会踩 issue #83 崩容器",
}

# 推荐入口（按 2026-11-21 PC 微信 4.2.0.53 / 26513 实测成功率排序）
# 三个实测入口对应 PC 微信上的三条真实点击路径：
#   1005 发现栏 → 小程序 → 最近使用     ← 首选，最稳
#   1027 顶部搜索栏 →「最近使用过的小程序」
#   1256 顶部搜索栏搜「思博特运动」→ 搜索结果页（搜一搜）
# 未实测：1007 单聊卡片 / 1008 群卡片 / 1011 / 1012 / 1145
RECOMMENDED: list[int] = [1005, 1027, 1256, 1007, 1008]
VERIFIED: dict[int, bool] = {1005: True, 1027: True, 1256: True}

# 2026-11-21 步进模式实测（26513 / whitelist / scene_record.py --steps 8 --reset-between）
# 判据：9421 有没有收到握手；scene 只作附加信息。原始记录 C_v0.1/out/scene_record_8.json
#   {scene: (打开次数, 收到握手次数)}
MEASURED_2026_11_21: dict[int, tuple[int, int]] = {
    1005: (4, 4),   # 发现栏 → 小程序 → 最近使用        → 4 次打开 4 次握手
    1027: (5, 5),   # 顶部搜索栏 →「最近使用过的小程序」 → 5 次打开 5 次握手
    1256: (2, 2),   # 搜索结果页（搜一搜）               → 2 次打开 2 次握手
    1000: (5, 0),   # 客服消息 → 客服详情页              → 5 次打开 0 次握手（不拨号也不崩）
}

# 每个推荐入口的具体操作路径（给用户看的话术）
# 2026-11-21 PC 微信 4.2.0.53 逐次实测的四条路径（用户口述 + scene 上报双向对齐）
DOOR_STEPS: dict[int, str] = {
    1005: "微信 → 左侧「发现」栏 → 小程序 → 最近使用 → 点「思博特校园跑」",
    1027: "微信 → 顶部搜索栏 → 点搜索框下方「最近使用过的小程序」里的「思博特校园跑」",
    1256: "微信 → 顶部搜索栏输入「思博特运动」→ 在搜索结果页（搜一搜）里点小程序打开",
    1000: "微信 → 小程序客服消息 → 客服详情页 → 打开小程序（实测 0/5 拨号，别用这条）",
    1007: "微信 → 打开和任意好友的聊天 → 点聊天里发过的「思博特校园跑」小程序卡片",
    1008: "微信 → 打开任意群聊 → 点群里发过的「思博特校园跑」小程序卡片",
    1089: "微信 → 聊天主界面下拉 → 「最近使用」里点「思博特校园跑」",
}


def label(scene: int | None) -> str:
    if scene is None:
        return "未知（hook 未上报 scene）"
    return SCENE_LABELS.get(int(scene), f"未收录入口 {scene}")


def is_known_ok(scene: int | None) -> bool:
    return scene is not None and int(scene) in SCENE_OK


def is_known_bad(scene: int | None) -> bool:
    return scene is not None and int(scene) in SCENE_BAD


def recommend_scene() -> int:
    return RECOMMENDED[0]


def door_text(scene: int | None = None) -> str:
    """给出「从哪打开」的具体操作路径。"""
    target = int(scene) if scene in DOOR_STEPS else recommend_scene()
    step = DOOR_STEPS.get(target) or DOOR_STEPS[recommend_scene()]
    return f"【{label(target)}｜scene={target}】：{step}"


def doors_text() -> str:
    """全部推荐入口，一行一个，供启动提示用；实测过的带上「几次打开几次握手」。"""
    out = []
    for s in RECOMMENDED:
        step = DOOR_STEPS.get(s)
        if not step:
            continue
        m = MEASURED_2026_11_21.get(s)
        if m:
            mark = f"✅ 实测 {m[0]} 次打开 / {m[1]} 次握手  "
        elif VERIFIED.get(s):
            mark = "✅ 已跑通  "
        else:
            mark = "○ 待实测  "
        out.append(f"  - {mark}【scene={s}｜{label(s)}】{step}")
    if 1000 in DOOR_STEPS:
        m = MEASURED_2026_11_21.get(1000)
        mark = f"❌ 实测 {m[0]} 次打开 / {m[1]} 次握手" if m else "❌ 不可用"
        out.append(f"  - {mark}  【scene=1000｜{label(1000)}】{DOOR_STEPS[1000]}")
    return "\n".join(out)


CLOSE_HINT = "请关掉小程序（不是最小化，要真的退出），再从下面任一入口重新打开："


def advice(scene: int | None, reason: str = "blocked") -> str:
    """核心提示语：scene 不对 → 请关掉小程序，从…打开。

    reason: "blocked"（hook 门槛挡掉/白名单外）| "timeout"（改写了但 9421 没回连）
            | "crash"（进程消失）
    """
    lines: list[str] = []
    if is_known_bad(scene):
        lines.append(f"[scene] scene={scene}（{label(scene)}）不能使用：{SCENE_BAD[int(scene)]}")
    elif reason == "timeout":
        lines.append(f"[scene] scene={scene}（{label(scene)}）已改写为 1101，"
                     f"但 9421 调试端口没有回连")
    elif reason == "crash":
        lines.append(f"[scene] scene={scene}（{label(scene)}）改写后 WeChatAppEx 进程消失")
    elif reason == "blocked":
        lines.append(f"[scene] scene={scene}（{label(scene)}）不在可用入口白名单内，已放弃改写")
    else:
        lines.append(f"[scene] scene={scene}（{label(scene)}）不可用")
    lines.append("[scene] " + CLOSE_HINT)
    lines.append("[scene]   " + door_text())
    return "\n".join(lines)


if __name__ == "__main__":
    print(f"SCENE_OK  ({len(SCENE_OK)}): {SCENE_OK}")
    print(f"SCENE_BAD ({len(SCENE_BAD)}): {SCENE_BAD}")
    print("\n推荐入口：")
    print(doors_text())
    print("\n示例提示语（timeout）：")
    print(advice(1036, "timeout"))
