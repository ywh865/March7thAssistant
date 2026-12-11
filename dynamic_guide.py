# -*- coding: utf-8 -*-
"""任务内动态攻略读取：打开游戏内攻略面板，识别阵容，构造 Lineup。

供 currency_wars.py 在进入对局后、开始打之前调用。
只用传入的 Automation 对象（已提权、已初始化），不新建进程、不冲突。
"""
import json
import os
import re
import time
from pathlib import Path

import sys

def _asset_root() -> Path:
    """冻结后 __file__ 在 libraries/ 下，而 assets 随 exe 放在同级（见 module/localization）。"""
    base = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
    return base if (base / "assets").is_dir() else Path(__file__).resolve().parent

ROOT = _asset_root()
CH_DIR = ROOT / "assets" / "images" / "share" / "character"
NAMES = json.loads((ROOT / "assets" / "config" / "character_names.json").read_text(encoding="utf-8"))
from utils.paths import error_screenshots_dir
OUT_DIR = Path(error_screenshots_dir())  # 读攻略失败的诊断截图与本次读到的攻略，落在项目标准日志目录
OUT_DIR.mkdir(parents=True, exist_ok=True)

# 面板导航坐标（截图1920x1080）
GUIDE_ICON = (1585, 35, 1635, 95)       # 对局右上角四个图标最左的书本（实测 x1590-1635,y35-95）
RECOMMEND_TAB = None                    # 推荐攻略 tab 位置由 OCR 实时定位（对局面板默认已选中）
FIRST_TITLE = (70, 245, 440, 280)       # 列表第一条标题区
BACK_DETAIL = (45, 35, 80, 75)          # 详情页左上返回
BACK_LIST = (1825, 38, 1875, 85)        # 列表右上返回

# 头像框（详情页截图坐标）
FRONT_BOXES = [(815 + i * 135, 325, 815 + i * 135 + 130, 495) for i in range(4)]
BACK_BOXES = [(500 + i * 118, 570, 500 + i * 118 + 112, 740) for i in range(5)]
# 实机核对过的六后台卡布局。
EXTENDED_BACK_BOXES = [(507 + i * 127, 582, 625 + i * 127, 720) for i in range(6)]

# SIFT 阈值
MIN_MATCHES = 10   # 实测 front_0 瓦尔特=13分/top2=7分，旧阈值15+2倍会漏掉主C
RATIO = 1.5
GUIDE_CARRY_ALIASES = {"银狼LV.999": ("欢愉狼尊",)}
GUIDE_RECRUIT_ALIASES = {"阿格莱雅": ("阿雅",)}
JINGYUAN_CLIMB_GUIDE = "【1巡海游侠4召唤】景元C，升6二星景元后直奔9人口D成型|速升9级"
JINGLIU_CLIMB_GUIDE = "【2双龙吟5云上五骁】连击镜流，最终再云上五骁集结！"
DOT_CLIMB_GUIDE = "【7持续伤害3奇兽花园】上分轮椅，海瑟音核心主C的dot队，全试用可玩|速升9级"
WOLF_CLIMB_GUIDE = "【5幻月游戏4欢愉】三星狼尊，启动！|7级搜牌"
AGLAEA_LATE_GUIDE = "【6连击3奇兽花园】我的天哪，阿格莱雅大人！"
EXTENDED_BACKLINE_GUIDES = {JINGYUAN_CLIMB_GUIDE, DOT_CLIMB_GUIDE}


def _click(auto, box, retries=3):
    # 截图可能被缩放到 1920 宽（4K 下 screenshot_scale_factor < 1），
    # 点击前须乘回缩放系数，否则点在约一半位置。
    ox, oy = auto.screenshot_pos[0], auto.screenshot_pos[1]
    scale = getattr(auto, "screenshot_scale_factor", 1) or 1
    sb = ((ox + box[0] * scale, oy + box[1] * scale),
          (ox + box[2] * scale, oy + box[3] * scale))
    for _ in range(retries):
        if auto.click_element_with_pos(sb):
            return True
        time.sleep(0.6)
    return False


def _texts(auto):
    import numpy as np
    from module.ocr import ocr
    return [(t, b) for b, (t, c) in (ocr.recognize_multi_lines(np.array(auto.screenshot)) or [])]


def _dismiss_overlays(auto, logger):
    """关掉挡在备战页上的一次性弹窗（本局奇遇/节点说明等），否则书本图标点不到。"""
    for _ in range(4):
        auto.take_screenshot()
        words = [t for t, _ in _texts(auto)]
        if not any("点击空白处继续" in t or "本局奇遇" in t or "节点说明" in t for t in words):
            return True
        # 点画面中央空白处关弹窗（避开按钮/卡片），_click 已处理 4K 缩放
        _click(auto, (700, 560, 760, 620), retries=1)
        import time as _t
        _t.sleep(0.7)
    return False


def _guide_title_key(title):
    return re.sub(r"\s+", "", title).replace("｜", "|").replace("丨", "|")


def _guide_title_matches(observed, known):
    observed = _guide_title_key(observed)
    known = _guide_title_key(known)
    if observed == known:
        return True
    # 推荐列表可能保留策略标签的竖线，例如「海瑟音核心主C的.|」。
    body, separator, tag = observed.partition("|")
    known_body, _, known_tag = known.partition("|")
    ellipsis = r"(?:[.。…⋯]{2,}|[…⋯])$"
    if tag and tag != known_tag:
        truncation = re.search(ellipsis, tag)
        return bool(truncation and truncation.start() > 0 and body == known_body
                    and known_tag.startswith(tag[:truncation.start()]))
    truncation = re.search(ellipsis, body)
    if truncation is not None:
        return truncation.start() > 0 and known_body.startswith(body[:truncation.start()])
    if separator and body.endswith("."):
        return len(body) > 1 and known_body.startswith(body[:-1])
    return bool(separator and not tag and body and body == known_body)


def _climb_guide_priority(title, inventory, *, employees=(), environment=None):
    """按本局已确认的开局资源排序。同分保留游戏顺序，None 表示缺少必需资源。"""
    title = _guide_title_key(title)
    traits = title.partition("】")[0]
    employees = set(employees)
    if "6千星商会" in traits:
        # BV12p1czLEEv 的高阶胜局以长线利好开局并取得商会徽章。两个条件齐备才选这条路线。
        if environment == "长线利好" and "千星商会星徽" in inventory:
            return 7, "已确认长线利好和千星商会星徽，采用六千星商会"
        return None, "六千星商会需要长线利好和千星商会星徽"
    if title.startswith("【1巡海游侠4召唤】") and ("景元" in title or "神君的大刀长达5万米" in title):
        confirmed_variant = "直奔9人口" in title and _guide_title_matches(title, JINGYUAN_CLIMB_GUIDE)
        if confirmed_variant or _parse_operation("", title)["shop_search_checkpoint"] == (6, "景元"):
            if "景元" in employees:
                return 9, "开局已有景元，六级补二星再升九级"
            return 5, "优先本机已胜的六级二星、九级成型景元"
        if "景元" in employees:
            return 7, "开局已有景元，采用召唤队"
        return 3, "优先召唤景元"
    if "连击镜流" in title and _guide_title_matches(title, JINGLIU_CLIMB_GUIDE):
        if "镜流" in employees:
            return 8, "开局已有镜流，七人口补二星"
        if environment == "连击概念股" and "连击星徽" in inventory:
            return 6, "连击概念股和连击星徽均已确认，七人口搜镜流"
        return 4, "本机难度 51 胜局，七人口搜二星镜流"
    if "持续伤害" in traits and any(name in title for name in ("海瑟音", "卡芙卡")):
        carries = tuple(name for name in ("海瑟音", "卡芙卡") if name in employees)
        if carries:
            return 7 + len(carries), f"开局已有{'、'.join(carries)}，采用持续伤害队"
        if len(employees.intersection(("桂乃芬", "桑博", "黑天鹅"))) >= 2:
            return 6, "已有两名持续伤害过渡角色，保血后升人口补核心"
        if _guide_title_matches(title, DOT_CLIMB_GUIDE):
            return 3, "本机已有海瑟音与卡芙卡胜局"
    if title.startswith("【1巡海游侠7追击】希露瓦"):
        if inventory.count("追击星徽") >= 2:
            return 6, "已识别两枚追击星徽"
        if "追击星徽" in inventory and (environment == "追击邀请" or "希露瓦" in employees):
            return -1, "已确认一枚追击星徽和适配开局，七追击留作过渡备选"
        return None, "追击星徽和开局条件不足，切换其他可用阵容"
    if title.startswith("【4少女乐队4连击】") and ("希露瓦" in title or "加大电量往里电" in title):
        if "希露瓦" in employees and "连击星徽" in inventory:
            return 7, "已有希露瓦和连击星徽，优先用少女乐队过渡"
        if "连击星徽" in inventory:
            return 3, "已识别连击星徽，优先评估少女乐队希露瓦"
        # BV1Ya1ezEEbY 的过渡阵容可在四乐队、二连击时启动。
        return 1, "可用四少女乐队、二连击过渡"
    canvas_wolf = "三星狼尊" in title and _guide_title_matches(title, WOLF_CLIMB_GUIDE)
    if canvas_wolf or (title.startswith("【6欢愉3星核猎手】") and ("欢愉狼尊" in title or "银狼LV.999" in title)):
        if "银狼LV.999" in employees:
            return 8, "开局已有银狼LV.999，采用欢愉银狼"
        if ("欢愉星徽" in inventory or (canvas_wolf and "幻月游戏星徽" in inventory)
                or {"花火", "火花"} <= employees):
            return 6, "已有欢愉过渡组合或适配星徽，采用欢愉银狼"
        if canvas_wolf:
            return 3, "幻月欢愉有本赛季高阶通关记录"
        return 2, "本机已有欢愉银狼胜局"
    if (title.startswith("【7奇兽花园4连击】奇美拉出击") and "奇兽花园星徽" not in inventory):
        return -1, "尚未识别奇兽花园星徽，本机同攻略有败局"
    return 0, "沿用游戏推荐顺序"


def _read_detail(auto, logger, excluded, *, climb_inventory=None, required_title=None,
                 climb_employees=(), climb_environment=None, unreadable_opening_title=None):
    """打开一项当前可见的推荐攻略详情。失败返回 (None, None)。"""
    if not _dismiss_overlays(auto, logger):
        logger.warning("动态攻略：备战页弹窗未关掉，跳过")
        return None, None
    # 先在游戏截图里识别书本图标再点（找不到就不点，避免盲点误操作）。
    # 项目标准做法：click_element 内部 find_element 定位后走统一输入通道，前后台一致。
    if not auto.click_element("./assets/images/screen/currency_wars/s2_guide_book.png", "image", 0.9,
                              max_retries=3, crop=(1550 / 1920, 20 / 1080, 390 / 1920, 100 / 1080)):
        logger.warning("动态攻略：未找到攻略面板入口（书本图标），跳过")
        return None, None
    # 面板加载需要时间（任务内 OCR 上下文更重），轮询直到出现列表或超时
    texts = []
    for _ in range(5):
        time.sleep(0.6)
        auto.take_screenshot()
        texts = _texts(auto)
        if any("热门攻略" in t or "推荐攻略" in t or "攻略" in t for t, _ in texts):
            break
    if not any("热门攻略" in t or "推荐攻略" in t for t, _ in texts):
        logger.warning(f"动态攻略：未识别到攻略列表，跳过。当前文字={[t for t, _ in texts][:12]}")
        auto.screenshot.save(OUT_DIR / "reread_fail.png")
        _back_to_battle(auto)
        return None, None
    # 对局内面板第二层有「推荐攻略|热门攻略|收藏」，推荐攻略才是按当前阵容动态推荐的列表。
    # 默认通常已选中推荐攻略，但显式点一次以防游戏记住了别的 tab（上层"热门攻略"也含同名，取 y<170 的下层）。
    rec = next((b for t, b in texts if "推荐攻略" in t), None)
    if rec:
        _click(auto, (rec[0][0] - 5, rec[0][1] - 5, rec[2][0] + 5, rec[2][1] + 5))
        # 等列表真正切换：轮询到带【】的攻略标题出现（推荐条目都带【】）。
        # 只 sleep 固定时间是竞态——切 tab 慢时会点到旧热门攻略的第一条。
        for _ in range(6):
            time.sleep(0.4)
            auto.take_screenshot()
            texts = _texts(auto)
            if any(t.startswith("【") and "】" in t for t, _ in texts):
                break
        logger.debug("动态攻略：已点选下层「推荐攻略」tab")
    else:
        logger.warning("动态攻略：未识别到「推荐攻略」tab，沿用默认选中项")
    candidates = [(t, b) for t, b in texts if t.startswith("【") and "】" in t
                  and not any(_guide_title_matches(t, lost) for lost in excluded)
                  and (required_title is None or _guide_title_matches(t, required_title))]
    if unreadable_opening_title is not None:
        candidates = [(t, b) for t, b in candidates
                      if not (_guide_title_matches(t, unreadable_opening_title)
                              or _guide_title_matches(unreadable_opening_title, t))]
    if required_title is not None and len(candidates) != 1:
        logger.warning(f"动态攻略：未能在推荐列表唯一核对「{required_title}」")
        _back_to_battle(auto)
        return None, None
    selected = candidates[0] if candidates else None
    ranked_opening = selected is not None and climb_inventory is not None and required_title is None
    if ranked_opening:
        eligible = []
        for item in candidates:
            score, reason = _climb_guide_priority(item[0], climb_inventory, employees=climb_employees,
                                                  environment=climb_environment)
            if score is None:
                logger.info(f"冲阶暂缓「{item[0]}」，{reason}")
            else:
                eligible.append((score, item, reason))
        if not eligible:
            _back_to_battle(auto)
            return None, None
        _, selected, reason = max(eligible, key=lambda entry: entry[0])
        logger.info(f"冲阶在 {len(eligible)} 条可用推荐中选择「{selected[0]}」，{reason}")
    if selected:
        title, box = selected
        # recognize_multi_lines 的 box 是四个 [x,y] 顶点，不是 (x1,y1,x2,y2)，
        # 必须像 rec 那样逐点解包，否则 first_box[0]-5 会 TypeError。
        opened = _click(auto, (max(box[0][0] - 5, 0), max(box[0][1] - 5, 0), box[2][0] + 5, box[2][1] + 5))
    elif not excluded and unreadable_opening_title is None:
        opened = _click(auto, FIRST_TITLE)
    else:
        logger.info("当前推荐列表没有可确认的未试败攻略，沿用配置阵容")
        _back_to_battle(auto)
        return None, None
    if opened:
        for _ in range(5):
            time.sleep(0.6)
            auto.take_screenshot()
            detail_texts = _texts(auto)
            if not any("攻略详情" in t or "运营思路" in t or "阵容详情" in t for t, _ in detail_texts):
                continue
            if required_title is not None and not any(
                    _guide_title_key(t) == _guide_title_key(required_title) for t, _ in detail_texts):
                continue
            if ranked_opening:
                # 列表长标题可能被截断，只在详情里的标题可以复核所选条目时采用。
                actual = next((t for t, _ in detail_texts if t.startswith("【") and "】" in t), "")
                if not _guide_title_matches(title, actual):
                    continue
            return detail_texts, auto.screenshot.copy()
        logger.warning("动态攻略：详情页未加载完成，跳过")
        auto.screenshot.save(OUT_DIR / "reread_detail_fail.png")
    else:
        logger.warning("动态攻略：无法打开选定攻略，跳过")
    returned = _back_to_battle(auto)
    if returned and ranked_opening and unreadable_opening_title is None and len(eligible) > 1:
        # 本局最多再试一条。重新打开推荐列表，避免使用首选出错前的条目坐标。
        logger.info(f"冲阶未能读取「{title}」，已回到棋盘，按本局来牌和投资重选一条攻略")
        return _read_detail(auto, logger, excluded, climb_inventory=climb_inventory,
                            climb_employees=climb_employees, climb_environment=climb_environment,
                            unreadable_opening_title=title)
    return None, None


def _back_to_battle(auto, texts=None):
    """从详情/列表返回对局。用「看到备战标志」做成功判据，不靠「面板文字消失」（OCR 单帧会漏字）。"""
    for _ in range(8):
        auto.take_screenshot()  # 关键：必须重读当前页，不能用调用方的旧截图
        texts = _texts(auto)
        words = [t for t, _ in texts]
        # 注意：详情页也有"前台区域/后台区域"（展示阵容），不能用它判对局！
        # 对局专属标志：备战阶段 / 商店 / 购买经验 / 出战，且绝不能有"攻略详情"。
        in_panel = any("攻略详情" in t or "运营思路" in t or "热门攻略" in t or "我的阵容" in t for t in words)
        in_battle = any("备战阶段" in t or "商店" in t or "购买经验" in t or "出战" in t for t in words)
        if in_battle and not in_panel:
            return True
        # 详情页和列表页的返回箭头都在右上角同一位置（实测），统一用 BACK_LIST。
        # BACK_DETAIL（左上）是错的——那里只有"货币战争 攻略详情"标题，没有返回键。
        _click(auto, BACK_LIST, retries=2)
        time.sleep(0.8)
    return False


def _match_avatars(image, *, back_boxes=BACK_BOXES):
    """用 SIFT 配对攻略详情的角色卡面。"""
    import cv2
    import numpy as np
    from PIL import Image

    sift = cv2.SIFT_create(nfeatures=300, contrastThreshold=0.02)
    gallery = {}
    for p in CH_DIR.glob("*.png"):
        g = cv2.cvtColor(np.array(Image.open(p).convert("RGB")), cv2.COLOR_RGB2BGR)
        gray = cv2.cvtColor(g, cv2.COLOR_BGR2GRAY)
        k, d = sift.detectAndCompute(gray, None)
        if d is not None:
            gallery[p.stem] = (k, d)
    bf = cv2.BFMatcher()
    details = {}

    def has_c_mark(card):
        """头像左上角黄色圆圈 C 标志（与 detect_cores.py 同阈值）：有C的黄色像素>8。"""
        rgb = cv2.cvtColor(card, cv2.COLOR_BGR2RGB)
        corner = rgb[:28, :28]
        return int(((corner[:, :, 0] > 140) & (corner[:, :, 1] > 105) & (corner[:, :, 2] < 95)).sum()) > 8

    c_cards = []

    def one(box, prefix, index):
        card = cv2.cvtColor(np.array(image.crop(box).convert("RGB")), cv2.COLOR_RGB2BGR)
        marked = has_c_mark(card)
        k, d = sift.detectAndCompute(cv2.cvtColor(card, cv2.COLOR_BGR2GRAY), None)
        if d is None:
            return None
        scores = []
        for en, (kg, dg) in gallery.items():
            ms = bf.knnMatch(d, dg, k=2)
            good = [m for m, n in ms if m.distance < 0.72 * n.distance]
            scores.append((len(good), en))
        scores.sort(reverse=True)
        top = scores[0]
        second = scores[1][0] if len(scores) > 1 else 0
        name = NAMES.get(top[1], top[1]) if top[0] >= MIN_MATCHES and top[0] >= RATIO * second else None
        details[f"{prefix}_{index}"] = [
            {"score": s, "en": en, "cn": NAMES.get(en, en)} for s, en in scores[:3]
        ]
        if marked and name:
            c_cards.append(name)  # C 标志角色的名字（输出C，可能多个）
        return name

    front = [n for i, b in enumerate(FRONT_BOXES) if (n := one(b, "front", i))]
    back = [n for i, b in enumerate(back_boxes) if (n := one(b, "back", i))]
    return front, back, details, c_cards


def _population_after_two_star(text, roster):
    """读出「7人口搜到2星镜流就拉人口」这类明确的停搜条件。"""
    result = set()
    for name in roster:
        pattern = (
            r"(?<![\d.])([0-9]+(?:\s*[-–—~～]\s*[0-9]+)?)\s*(?:级|人口)\s*(?:先\s*)?"
            r"搜\s*(?:到|出)\s*(?:二|两|2)\s*星\s*"
            rf"{re.escape(name)}\s*(?:就再?|后再?|再)\s*(?:拉|升)\s*(?:人口|等级)"
        )
        for match in re.finditer(pattern, text):
            if match[1] in {"3", "4", "5", "6", "7", "8", "9", "10"}:
                result.add((int(match[1]), name))
    return result


def _parse_operation(text, title="", *, roster=()):
    result = {"level_from": (1, 2), "three_star_level": 9, "shop_search_level": None,
              "shop_search_checkpoint": None, "settle_with": (), "key_supports": ()}
    operation = f"{title}\n{text}"
    search_action = r"(?:级\s*(?:开始\s*)?搜[牌卡]|(?:级|人口)\s*[dD](?=$|[牌卡成\s，,。；;|｜]))"
    level_text = r"(?<![\d.])([0-9]+(?:\s*[-–—~～]\s*[0-9]+)?)"
    search_mentions = re.findall(rf"{level_text}\s*{search_action}", operation)
    search_mentions.extend(str(level) for level, _ in _population_after_two_star(operation, roster))
    # 攻略也会写「到9级搜阿雅补全阵容」。用攻略卡面名单核对被点名的角色。
    recruit_names = {alias for name in roster for alias in (name, *GUIDE_RECRUIT_ALIASES.get(name, ()))}
    if recruit_names:
        recruit = "|".join(re.escape(name) for name in sorted(recruit_names, key=lambda name: (-len(name), name)))
        search_mentions.extend(re.findall(
            rf"(?:到|升至|升)\s*{level_text}\s*(?:级|人口)\s*(?:再|开始)?\s*搜(?:出)?\s*"
            rf"(?:{recruit})(?![·a-zA-Z0-9_])", operation,
        ))
    search_levels = {int(level) for level in search_mentions if level in {"3", "4", "5", "6", "7", "8", "9", "10"}}
    if len(search_levels) == 1:
        target = next(iter(search_levels))
        result["shop_search_level"] = target
        checkpoint_matches = re.findall(
            rf"升\s*(?:至|到)?\s*([3-9]|10)\s*(?:级|人口)?\s*(?:二|2)星\s*"
            rf"([\u4e00-\u9fff·「」]{{2,12}}?)\s*后\s*(?:直奔|再升(?:至|到)?)\s*([3-9]|10)\s*{search_action}",
            operation,
        )
        checkpoints = {(int(level), name) for level, name, later in checkpoint_matches
                       if int(level) < int(later) == target}
        if len(checkpoints) == 1:
            result["shop_search_checkpoint"] = next(iter(checkpoints))
    elif not search_mentions:
        rush_mentions = re.findall(r"速升\s*(?:至|到)?\s*([3-9]|10)\s*(?:级|人口)", operation)
        rush_levels = {int(level) for level in rush_mentions}
        if len(rush_levels) == 1:
            result["shop_search_level"] = next(iter(rush_levels))
    if not text:
        return result
    m = re.search(r"(\d+)\s*级\s*搜", text)
    if m:
        result["three_star_level"] = int(m.group(1))
    m = re.search(r"装备先给([\u4e00-\u9fa5]{2,4})", text)
    if m:
        result["key_supports"] = (m.group(1),)
    return result


def _guide_carry(front, title, operation):
    """优先采用攻略明确点名的输出，识别「搜出二星即可」的停搜条件。"""
    title_body = title.partition("】")[2].lstrip()
    aliases = {name: "|".join(re.escape(text) for text in (name, *GUIDE_CARRY_ALIASES.get(name, ())))
               for name in front}
    named = next((name for name, pattern in aliases.items() if re.match(
        rf"(?:{pattern})\s*(?:主\s*)?[CcＣｃ](?=$|[\s，,。！!；;：:、|｜])", title_body,
    )), None)
    if named is None:
        described = [name for name, pattern in aliases.items() if re.search(
            r"(?:核心\s*(?:就是|是|为|[:：])\s*(?:优先\s*)?(?:养\s*)?|主\s*[CcＣｃ]\s*[:：是为]\s*)"
            rf"(?:{pattern})(?=$|[\s，,。！!；;：:、|｜])",
            operation,
        )]
        if len(described) == 1:
            named = described[0]
    if (named is None and "银狼LV.999" in aliases
            and re.match(r"三星狼尊(?=$|[\s，,。！!；;：:、|｜丨])", title_body)):
        # 游戏推荐「三星狼尊，启动」的正文可能漏读，头像识别会把花火当成输出。
        named = "银狼LV.999"
    two_star = {name for name, pattern in aliases.items() if re.search(
        rf"(?<![\u4e00-\u9fff·])(?:{pattern})\s*(?:先\s*)?搜\s*(?:到|出)\s*"
        r"(?:二|两|2)\s*星\s*(?:即|就)可",
        operation,
    )}
    two_star.update(name for _, name in _population_after_two_star(f"{title}\n{operation}", front))
    if len(two_star) == 1:
        target = next(iter(two_star))
        if named in (None, target):
            return target, 2
    return named, None


def _build_lineup(title, operation, front, back, c_cards):
    from tasks.weekly.currency_wars_strategy import EMPLOYEE_NAME_ALIASES, Lineup, SPECIAL

    def normalize(group):
        return tuple(dict.fromkeys(EMPLOYEE_NAME_ALIASES.get(name, name) for name in group))

    front, back, c_cards = normalize(front), normalize(back), normalize(c_cards)

    op = _parse_operation(operation, title, roster=(*front, *back))
    late_c = front[0]
    transition = op["key_supports"][0] if op["key_supports"] else front[1]
    fallback_core = transition if transition in front + back else late_c
    main_core, stop_stars = _guide_carry(front, title, operation)
    if (main_core in (None, "镜流") and "镜流" in front
            and _guide_title_key(title) == _guide_title_key(JINGLIU_CLIMB_GUIDE)):
        # 这份已核对的攻略可能只读到首行正文，仍按七人口二星镜流成型。
        main_core = "镜流"
        stop_stars = stop_stars or 2
        if op["shop_search_level"] is None:
            op["shop_search_level"] = 7
    if (main_core is None and "阿格莱雅" in front
            and _guide_title_key(title) == _guide_title_key(AGLAEA_LATE_GUIDE)):
        # 本机在攻略正文漏读时误把风堇时装标成主 C。阵容标题与前台卡均确认后，用五费成型方案。
        main_core, stop_stars = "阿格莱雅", 2
        if op["shop_search_level"] is None:
            op["shop_search_level"] = 9
    detected = [name for name in dict.fromkeys(c_cards) if name in front + back]
    known_dot = _guide_title_key(title) == DOT_CLIMB_GUIDE and {"海瑟音", "卡芙卡"} <= set(front)
    if known_dot:
        # 「海瑟音核心主C」攻略的第一张前台卡是卡芙卡。两人均保留在目标里，先凑齐，再补二星。
        cores = ("海瑟音", "卡芙卡")
        stars = tuple((name, 2) for name in cores)
        stop_stars = 2
    elif main_core is not None:
        cores = (main_core,)
        stars = ((main_core, stop_stars or 3),)
    else:
        cores = tuple(detected) or (fallback_core,)
        stars = tuple((name, 3) for name in dict.fromkeys((*cores, late_c)))
    checkpoint = op["shop_search_checkpoint"]
    search_level = op["shop_search_level"]
    if checkpoint is not None and (checkpoint[1] not in front + back or checkpoint[1] in SPECIAL):
        checkpoint = search_level = None
    if checkpoint is not None and checkpoint[1] not in dict(stars):
        stars += ((checkpoint[1], 2),)
    key_supports = (*op["key_supports"], late_c)
    emblems = ()
    guide_key = _guide_title_key(title)
    if guide_key.startswith("【1巡海游侠7追击】希露瓦") and "希露瓦" in cores:
        emblems = ("追击星徽", "连击星徽")
    elif guide_key.startswith("【4少女乐队4连击】") and "希露瓦" in cores:
        emblems = ("连击星徽",)
    elif guide_key.startswith("【7奇兽花园4连击】"):
        emblems = ("奇兽花园星徽", "连击星徽")
    elif "6千星商会" in guide_key.partition("】")[0]:
        emblems = ("千星商会星徽",)
    if "景元" in cores and (guide_key == JINGYUAN_CLIMB_GUIDE
                            or guide_key.startswith("【1巡海游侠4召唤】神君的大刀长达5万米")):
        # BV15Bsb6TEoB 的启动轴依赖二星辅助。六升九的实机攻略只带晴歌时，只追晴歌。
        supports = tuple(name for name in ("花火", "知更鸟·晴歌") if name in front or name in back)
        stars += tuple((name, 2) for name in supports if name not in dict(stars))
        key_supports += supports
    return Lineup(
        cores=cores, front=tuple(front), back=tuple(back), stars=stars,
        compatible_front=frozenset(front), guide_front=frozenset(front),
        combo=frozenset(front + back), combo_goal=0,
        key_supports=tuple(dict.fromkeys(key_supports)), level_from=op["level_from"],
        three_star_level=op["three_star_level"], settle_with=(), halos=(), emblems=emblems,
        shop_search_level=search_level, shop_search_checkpoint=checkpoint,
        complete_guide_formation=stop_stars == 2,
    )


def restore_confirmed_lineup(expected_title):
    """用已核对的攻略标题，恢复一次本机接续的阵容。"""
    from tasks.weekly.currency_wars_strategy import EMPLOYEE_NAME_ALIASES, SPECIAL

    try:
        guide = json.loads((OUT_DIR / "auto_guide.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(guide, dict) or guide.get("title") != expected_title:
        return None
    front, back, operation, core = (guide.get(key) for key in ("front", "back", "operation", "core"))
    back_limit = len(EXTENDED_BACK_BOXES) if _guide_title_key(expected_title) in EXTENDED_BACKLINE_GUIDES else len(BACK_BOXES)
    if (not isinstance(front, list) or not 2 <= len(front) <= 4 or not isinstance(back, list)
            or len(back) > back_limit or len(front) + len(back) < 4
            or not all(isinstance(name, str) and name for name in front + back)
            or not isinstance(operation, str) or not isinstance(core, str)):
        return None
    roster = {EMPLOYEE_NAME_ALIASES.get(name, name) for name in front + back}
    cores = guide.get("cores", [core])
    if (not isinstance(cores, list) or not cores
            or not all(isinstance(name, str) and EMPLOYEE_NAME_ALIASES.get(name, name) in roster for name in cores)
            or EMPLOYEE_NAME_ALIASES.get(cores[0], cores[0]) != EMPLOYEE_NAME_ALIASES.get(core, core)):
        return None
    lineup = _build_lineup(expected_title, operation, front, back, cores)
    return lineup if not any(name in SPECIAL for name in lineup.cores) else None


def read_and_build_lineup(auto, logger, save=True, *, excluded_titles=(), climb_inventory=None, required_title=None,
                          climb_employees=(), climb_environment=None):
    """读取一份可用的推荐攻略并生成阵容。"""
    excluded = {_guide_title_key(title) for title in excluded_titles}
    options = {} if climb_inventory is None else {"climb_inventory": climb_inventory}
    if required_title is not None:
        options["required_title"] = required_title
    elif climb_inventory is not None:
        options.update(climb_employees=climb_employees, climb_environment=climb_environment)
    texts, image = _read_detail(auto, logger, excluded, **options)
    if texts is None:
        return None, None
    try:
        title = next((t for t, _ in texts if t.startswith("【") and "】" in t), "")
        if (excluded or required_title is not None) and (not title
                or any(_guide_title_matches(title, lost) for lost in excluded)
                or (required_title is not None and _guide_title_key(title) != _guide_title_key(required_title))):
            logger.warning("动态攻略详情未能核对为目标攻略，沿用配置阵容")
            return None, None
        options = {"back_boxes": EXTENDED_BACK_BOXES} if _guide_title_key(title) in EXTENDED_BACKLINE_GUIDES else {}
        # 头像图片异步加载：文字("攻略详情")先渲染，头像可能还是占位色块。
        # 用识别结果本身当就绪判据，不完整就在当前详情页重截重试，不重新导航。
        # 识别必须在 try 内：OpenCV/SIFT 异常时 finally 仍会关闭攻略面板返回棋盘。
        front, back, details, c_cards = _match_avatars(image, **options)
        for attempt in range(3):
            if len(front) >= 2 and len(front) + len(back) >= 4:
                break
            logger.debug(f"动态攻略：头像未加载完(第{attempt+1}次) front={front} back={back}，等待重截")
            time.sleep(0.8)
            auto.take_screenshot()
            image = auto.screenshot.copy()
            front, back, details, c_cards = _match_avatars(image, **options)
        title_targets = dict(re.findall(r"(\d+)\s*([\u4e00-\u9fa5]{2,6})", title))
        bonds = []
        for i, (t, b) in enumerate(texts):
            m = re.fullmatch(r"\s*(\d+)\s*/\s*(\d+)\s*/\s*(\d+)\s*/\s*(\d+)\s*", t)
            if not m:
                continue
            name = next((texts[j][0] for j in range(i - 1, max(-1, i - 4), -1)
                         if 1 <= len(texts[j][0]) <= 8 and texts[j][1][1][1] < b[0][1]), "")
            if name:
                target = next((int(n) for n, nm in title_targets.items() if nm == name or name in nm), 0)
                bonds.append({"name": name, "target": target, "thresholds": [int(x) for x in m.groups()]})
        operation = next((t for t, _ in texts if len(t) >= 30 and ("开局" in t or "升" in t or "阵容" in t)), "")

        # 识别不完整时宁可回退旧阵容，不能拿残缺阵容覆盖：
        # 漏识别的角色会被 off_roster_bench() 当成阵容外卡卖掉。
        # 正常攻略至少识别出 2 前台、合计 4 个。
        if len(front) < 2 or len(front) + len(back) < 4:
            tops = {k: (v[0]["cn"], v[0]["score"]) for k, v in details.items()}
            logger.warning(f"动态攻略：头像配对不完整 front={front} back={back} top1={tops} 图尺寸={image.size}")
            image.save(OUT_DIR / "reread_match_fail.png")
            _back_to_battle(auto)
            return None, None
        from tasks.weekly.currency_wars_strategy import SPECIAL
        lineup = _build_lineup(title, operation, front, back, c_cards)
        cores, core = lineup.cores, lineup.core
        if unsupported := tuple(name for name in cores if name in SPECIAL):
            logger.info(f"动态攻略核心「{'、'.join(unsupported)}」需要专用买牌和部署，沿用所选策略")
            return None, None
        checkpoint, search_level = lineup.shop_search_checkpoint, lineup.shop_search_level
        info = {"title": title, "bonds": bonds, "operation": operation,
                "front": front, "back": back, "core": core, "cores": cores, "details": details,
                "shop_search_level": search_level, "shop_search_checkpoint": checkpoint}
        # 完整诊断（含每个头像 top3 匹配分）只在 DEBUG 输出：普通用户日志里太长看不懂。
        # 事后追溯"当时用的哪份攻略"用 auto_guide.json（下面照常写），不必刷在普通日志。
        top3 = {k: [(x["cn"], x["score"]) for x in v[:3]] for k, v in details.items()}
        logger.debug(f"动态攻略详情 title={title!r} bonds={bonds} operation={operation!r} "
                     f"front={front} back={back} core={core} top3={top3}")
        if save:
            (OUT_DIR / "auto_guide.json").write_text(json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8")
        logger.info(f"动态攻略（每局自动读取）：{title} 核心={cores} 前台={tuple(front)} 后台={tuple(back)}")
        if checkpoint is not None:
            checkpoint_level, checkpoint_name = checkpoint
            logger.info(f"动态攻略目标：{checkpoint_level} 级先补二星{checkpoint_name}，再升 {search_level} 级搜牌")
        elif search_level is not None:
            logger.info(f"动态攻略目标：升到 {search_level} 级后搜牌")
    except Exception as e:
        logger.warning(f"动态攻略读取失败：{type(e).__name__}: {e}")
        lineup = info = None
    finally:
        _back_to_battle(auto)
    return lineup, info
