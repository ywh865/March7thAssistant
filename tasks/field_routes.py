"""用可见地标校验跑图路线，独立于游戏输入后端。"""

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol
import json
import time


POLL_INTERVAL = 0.4
APPROACH_RECHECK_INTERVAL = 0.18
CONFIRM_FRAMES = 2
STARTUP_TIMEOUT = 30
MAX_ENTRY_RECOVERY_GROUPS = 8
MAX_STORY_STEPS = 128
MAX_CHEST_STEPS = 80
TUTORIAL_TIMEOUT = 12
STORY_PROGRESS_GRACE = 45
STORY_MAX_EXTENSION = 600
MOVEMENT_KEYS = frozenset("wasd")


class RouteError(ValueError):
    """路线资料无效。"""


@dataclass(frozen=True)
class Landmark:
    kind: str
    target: str | tuple[str, ...]
    crop: tuple[float, float, float, float]
    include: bool = False
    threshold: float = 0.92


TERRACE_RETURN_SCENE = Landmark("scene", "terrace-return", (0, 0, 1, 1))
FIELD_REPORT_PHONE_SCENE = Landmark("scene", "field-report-phone", (0, 0, 1, 1))
MARCH_PHONE_SCENE = Landmark("scene", "march-phone", (0, 0, 1, 1))
FERRY_PHONE_SCENE = Landmark("scene", "ferry-phone", (0, 0, 1, 1))
STUDIO_PHONE_SCENE = Landmark("scene", "studio-phone", (0, 0, 1, 1))
STUDIO_CONTROL_SCENE = Landmark("scene", "studio-control", (0, 0, 1, 1))
STUDIO_HOST_SCENE = Landmark("scene", "studio-host", (0, 0, 1, 1))
STUDIO_JUMP_GATE_SCENE = Landmark("scene", "studio-jump-gate", (0, 0, 1, 1))
STUDIO_JUMP_SCENE = Landmark("scene", "studio-jump", (0, 0, 1, 1))
ACADEMY_JUMP_SCENE = Landmark("scene", "academy-jump", (0, 0, 1, 1))
ACADEMY_BALANCE_SCENE = Landmark("scene", "academy-balance", (0, 0, 1, 1))
ACADEMY_SHAFT_SCENE = Landmark("scene", "academy-shaft", (0, 0, 1, 1))
TOWER_KENNETH_SCENE = Landmark("scene", "tower-kenneth-dialogue", (0, 0, 1, 1))
RESTAURANT_XUZHAO_SCENE = Landmark("scene", "restaurant-xuzhao-dialogue", (0, 0, 1, 1))
COURTYARD_PHONE_SCENE = Landmark("scene", "courtyard-phone", (0, 0, 1, 1))
TRAIN_RETURN_PHONE_SCENE = Landmark("scene", "train-return-phone", (0, 0, 1, 1))
SILVER_WOLF_PHONE_SCENE = Landmark("scene", "silver-wolf-phone", (0, 0, 1, 1))
JADE_PEARL_PHONE_SCENE = Landmark("scene", "jade-pearl-phone", (0, 0, 1, 1))


@dataclass(frozen=True)
class Action:
    kind: str
    key: str = ""
    seconds: float = 0.12
    target: Landmark | None = None
    nearest: bool = False
    interact_with: tuple[str, ...] = ()
    search: bool = False
    primary: bool = False
    stairs: bool = False
    map_guide: bool = False
    jump_gate: bool = False
    exit_marker: bool = False
    gate_level: int | None = None
    search_area: bool = False
    gravity_ramp: bool = False
    gravity_waypoint: bool = False
    passage: bool = False
    waypoint_arrows: bool = False
    street_bridge: bool = False
    ferry_hall: bool = False
    stop_after_interact: bool = False
    resume_distance: int | None = None
    tower_hall_stairs: bool = False
    anonymous_contact: bool = False
    summit_platform: bool = False
    office_escape: bool = False
    transfer_prompt: str = ""
    transfer_via: str = ""
    recover_pitch: bool = False
    strict_primary: bool = False
    academy_threshold: bool = False
    academy_production_door: bool = False


@dataclass(frozen=True)
class Tutorial:
    title: Landmark
    close: Landmark
    next_page: Landmark | None = None


@dataclass(frozen=True)
class Step:
    when: frozenset[Landmark]
    action: Action
    settle: float
    timeout: float
    retries: int
    resume: bool = True
    unless: frozenset[Landmark] = frozenset()
    play_after: bool = False
    unchanged_to: int | None = None
    tutorials: tuple[Tutorial, ...] = ()
    read_for: float = 0.0
    story_overlay: Landmark | None = None


@dataclass(frozen=True)
class Route:
    title: str
    mode: str
    anchor: str
    steps: tuple[Step, ...]
    finish: frozenset[Landmark]
    evidence: str
    entry_recovery: tuple[frozenset[Landmark], ...] = ()


@dataclass(frozen=True)
class Result:
    ok: bool
    completed: int
    message: str


class Driver(Protocol):
    def observe(self, landmarks: Iterable[Landmark]) -> set[Landmark]: ...
    def act(self, action: Action) -> bool: ...
    def play_story(self) -> bool: ...


def _number(value, low, high, field):
    if type(value) not in (int, float) or not low <= value <= high:
        raise RouteError(f"{field} 必须在 {low} 到 {high} 之间")
    return float(value)


def _text(obj, key):
    value = obj.get(key)
    if not isinstance(value, str) or not value.strip():
        raise RouteError(f"缺少文字字段 {key}")
    return value.strip()


def _landmark(item, root):
    if not isinstance(item, dict) or sum(key in item for key in ("text", "template", "prompt", "fraction", "scene", "map_pin")) != 1:
        raise RouteError("地标必须指定 text、template、prompt、fraction、scene 或 map_pin 中的一项")
    if "scene" in item:
        for scene in (TERRACE_RETURN_SCENE, FIELD_REPORT_PHONE_SCENE, MARCH_PHONE_SCENE,
                      FERRY_PHONE_SCENE, STUDIO_PHONE_SCENE, STUDIO_CONTROL_SCENE, STUDIO_HOST_SCENE,
                      STUDIO_JUMP_GATE_SCENE, STUDIO_JUMP_SCENE, ACADEMY_JUMP_SCENE, ACADEMY_BALANCE_SCENE, ACADEMY_SHAFT_SCENE,
                      TOWER_KENNETH_SCENE, RESTAURANT_XUZHAO_SCENE,
                      COURTYARD_PHONE_SCENE, TRAIN_RETURN_PHONE_SCENE, SILVER_WOLF_PHONE_SCENE,
                      JADE_PEARL_PHONE_SCENE):
            if item == {"scene": scene.target}:
                return scene
        raise RouteError("不支持的场景地标")
    crop = item.get("crop")
    if not isinstance(crop, list) or len(crop) != 4:
        raise RouteError("地标 crop 必须有四项")
    x, y, w, h = (_number(value, 0, 1, "crop") for value in crop)
    if min(w, h) <= 0 or x + w > 1.000001 or y + h > 1.000001:
        raise RouteError("地标 crop 超出画面范围")
    if "map_pin" in item:
        if item["map_pin"] not in ("quest", "anchor") or not (.055 <= x and x + w <= .735 and .12 <= y and y + h <= .88):
            raise RouteError("地图标记须为 quest 或 anchor，且识别区域须在地图画布内")
        return Landmark("map_pin", item["map_pin"], (x, y, w, h))
    if "prompt" in item:
        if item["prompt"] != "interact":
            raise RouteError("prompt 只支持当前配置的 interact 交互键帽")
        return Landmark("prompt", "interact", (x, y, w, h), threshold=0.90)
    if "fraction" in item:
        fraction = item["fraction"]
        if (not isinstance(fraction, list) or len(fraction) != 2
                or not all(type(value) is int for value in fraction)
                or not 0 <= fraction[0] <= fraction[1] <= 999 or fraction[1] == 0):
            raise RouteError("fraction 需要有效的 [当前计数, 总数]")
        return Landmark("fraction", f"{fraction[0]}/{fraction[1]}", (x, y, w, h))
    if "text" in item:
        include = item.get("include", False)
        if type(include) is not bool:
            raise RouteError("地标 include 必须为布尔值")
        text = item["text"]
        if isinstance(text, list):
            if not 2 <= len(text) <= 8 or not all(isinstance(value, str) and value.strip() for value in text):
                raise RouteError("备选地标必须包含 2 到 8 个有效文字")
            target = tuple(sorted({value.strip() for value in text}))
            if len(target) < 2:
                raise RouteError("备选地标的文字不能全部相同")
        else:
            target = _text(item, "text")
        return Landmark("text", target, (x, y, w, h), include=include)
    relative = Path(_text(item, "template"))
    image = (root / relative).resolve()
    if (relative.is_absolute() or not image.is_relative_to((root / "templates").resolve())
            or image.suffix.lower() != ".png" or not image.is_file()):
        raise RouteError("图片地标必须是路线所在目录的 templates 子目录中的 PNG")
    if image.stat().st_size > 4 * 1024**2:
        raise RouteError("图片地标大小不得超过 4 MiB")
    threshold = _number(item.get("threshold", 0.92), 0.85, 1, "threshold")
    return Landmark("image", str(image), (x, y, w, h), threshold=threshold)


def _landmarks(items, root):
    if not isinstance(items, list) or not 1 <= len(items) <= 5:
        raise RouteError("一个检查点需要 1 到 5 个可见地标")
    return tuple(dict.fromkeys(_landmark(item, root) for item in items))


def _tutorial(item, root):
    if not isinstance(item, dict):
        raise RouteError("教学弹窗须包含标题和关闭按钮")
    title = _landmark(item.get("title"), root)
    close = _landmark(item.get("close"), root)
    if (title.kind != "text" or not isinstance(title.target, str) or title.target == "关闭"
            or close.kind != "text" or close.target != "关闭" or close.include or title.crop == close.crop):
        raise RouteError("教学弹窗须有专属标题，以及独立区域内的精确「关闭」按钮")
    turn_page = item.get("turn_page", False)
    if type(turn_page) is not bool:
        raise RouteError("教学弹窗 turn_page 必须为布尔值")
    arrow = Landmark("image", "./assets/images/share/unknowable/tutorial_next.png",
                     (.911, .37, .084, .205), threshold=.90) if turn_page else None
    return Tutorial(title, close, arrow)


def _action(item, when, mode):
    if not isinstance(item, dict):
        raise RouteError("缺少路线动作")
    kind = item.get("kind")
    key = item.get("key", "")
    if kind == "move" and isinstance(key, str) and key in MOVEMENT_KEYS:
        return Action(kind, key, _number(item.get("seconds"), 0.15, 2, "seconds"))
    if kind in ("interact", "navigate"):
        choices = ("", "f") if kind == "interact" else ("m", "v", "p") if mode == "story" else ("m", "b")
        if key in choices:
            return Action(kind, key, _number(item.get("seconds", 0.12), 0.08, 0.30, "seconds"))
    if kind == "back" and key in ("", "esc") and len(when) >= 2:
        return Action(kind, "esc", _number(item.get("seconds", 0.14), 0.08, 0.30, "seconds"))
    if kind == "approach" and mode == "story" and key in ("", "a", "d"):
        nearest = item.get("nearest", False)
        search = item.get("search", nearest)
        primary = item.get("primary", False)
        stairs = item.get("stairs", False)
        map_guide = item.get("map_guide", False)
        jump_gate = item.get("jump_gate", False)
        exit_marker = item.get("exit_marker", False)
        academy_threshold = item.get("academy_threshold", False)
        academy_production_door = item.get("academy_production_door", False)
        gate_level = item.get("gate_level")
        search_area = item.get("search_area", False)
        gravity_ramp = item.get("gravity_ramp", False)
        gravity_waypoint = item.get("gravity_waypoint", False)
        passage = item.get("passage", False)
        street_bridge = item.get("street_bridge", False)
        ferry_hall = item.get("ferry_hall", False)
        stop_after_interact = item.get("stop_after_interact", False)
        resume_distance = item.get("resume_distance")
        tower_hall_stairs = item.get("tower_hall_stairs", False)
        anonymous_contact = item.get("anonymous_contact", False)
        summit_platform = item.get("summit_platform", False)
        office_escape = item.get("office_escape", False)
        transfer_prompt = item.get("transfer_prompt", "")
        transfer_via = item.get("transfer_via", "")
        names = item.get("interact_with", [])
        waypoint_arrows = item.get("waypoint_arrows", False)
        recover_pitch = item.get("recover_pitch", False)
        strict_primary = item.get("strict_primary", False)
        if (not isinstance(transfer_prompt, str) or ("transfer_prompt" in item and
                (not transfer_prompt.strip() or not (exit_marker and map_guide and names) or gate_level is not None))):
            raise RouteError("transfer_prompt 须指定普通出口切换目标后的交互提示")
        if (not isinstance(transfer_via, str) or ("transfer_via" in item and
                (not transfer_via.strip() or not transfer_prompt.strip() or not summit_platform))):
            raise RouteError("transfer_via 须指定发光平台换乘前的交互提示")
        if type(passage) is not bool or (passage and (not primary or nearest or search or stairs or map_guide
                                                       or jump_gate or exit_marker or search_area or gravity_ramp)):
            raise RouteError("passage 须用于只跟随通行箭头的主线路段")
        if type(recover_pitch) is not bool or (recover_pitch and
                (not primary or stairs or jump_gate or gravity_ramp or passage or exit_marker)):
            raise RouteError("recover_pitch 仅用于普通主线路段的镜头俯仰恢复")
        if type(strict_primary) is not bool or (strict_primary and
                (not primary or nearest or map_guide or passage or waypoint_arrows or exit_marker)):
            raise RouteError("strict_primary 须用于只跟随主线世界标记的普通路段")
        if type(academy_production_door) is not bool or (academy_production_door and (
                not primary or names or search or map_guide or stairs or exit_marker or passage
                or recover_pitch or strict_primary or waypoint_arrows)):
            raise RouteError("academy_production_door 仅用于跟随生研院生产区门口的专用路标")
        if (type(nearest) is bool and type(search) is bool and type(primary) is bool and type(stairs) is bool
                and type(map_guide) is bool and (not map_guide or primary)
                and type(jump_gate) is bool and (not jump_gate or map_guide)
                and type(exit_marker) is bool and (not exit_marker or (primary and not jump_gate))
                and type(academy_threshold) is bool and (not academy_threshold or
                    (exit_marker and gate_level is None and not (gravity_ramp or office_escape or tower_hall_stairs)))
                and type(search_area) is bool and (not search_area or (map_guide and not jump_gate and not exit_marker))
                and type(gravity_ramp) is bool and (not gravity_ramp or (exit_marker and gate_level is None))
                and type(gravity_waypoint) is bool and (not gravity_waypoint or gravity_ramp)
                and type(ferry_hall) is bool and (not ferry_hall or (gravity_ramp and map_guide))
                and type(tower_hall_stairs) is bool and (not tower_hall_stairs or
                    (map_guide and exit_marker and gate_level is None and not (stairs or gravity_ramp or passage)))
                and type(stop_after_interact) is bool and (not stop_after_interact or names)
                and type(anonymous_contact) is bool and (not anonymous_contact or
                    (primary and stop_after_interact and not (jump_gate or passage)
                     and (not exit_marker or gravity_waypoint)))
                and type(summit_platform) is bool and (not summit_platform or
                    (map_guide and exit_marker and gate_level is None and not (gravity_ramp or stairs or tower_hall_stairs)))
                and type(office_escape) is bool and (not office_escape or
                    (exit_marker and gate_level is None and not (gravity_ramp or summit_platform or tower_hall_stairs)))
                and type(street_bridge) is bool and (not street_bridge or
                    (map_guide and not (search_area or stairs or passage or jump_gate or exit_marker)))
                and (gate_level is None or (type(gate_level) is int and 1 <= gate_level <= 3
                                            and (jump_gate or exit_marker) and not names))
                and not (nearest and primary) and isinstance(names, list) and len(names) <= 8
                and all(isinstance(name, str) and name.strip() for name in names)):
            if type(waypoint_arrows) is not bool or (waypoint_arrows and (
                not primary or search or stairs or map_guide or exit_marker or office_escape
            )):
                raise RouteError("waypoint_arrows 仅用于按可见通行箭头走位的普通主线检查点")
            if resume_distance is not None and (
                type(resume_distance) is not int or not 6 <= resume_distance <= 80
                or len(names) != 1 or not primary or not map_guide
                or exit_marker or stop_after_interact or jump_gate or search_area
            ):
                raise RouteError("resume_distance 须用于由单个交互重新定位的主线路段（6 至 80 米）")
            if transfer_prompt and any(name.strip() in transfer_prompt.strip() for name in names):
                raise RouteError("切换目标后的交互提示须区别于出发选项")
            if transfer_via and (transfer_via.strip() == transfer_prompt.strip()
                                 or any(name.strip() in transfer_via.strip() for name in names)):
                raise RouteError("换乘前的交互提示须区别于出发和落地选项")
            return Action(kind, key or "d", nearest=nearest,
                          interact_with=tuple(dict.fromkeys(name.strip() for name in names)),
                          search=search, primary=primary, stairs=stairs, map_guide=map_guide, recover_pitch=recover_pitch,
                          strict_primary=strict_primary, academy_threshold=academy_threshold,
                          academy_production_door=academy_production_door,
                          jump_gate=jump_gate, exit_marker=exit_marker, gate_level=gate_level,
                          search_area=search_area, gravity_ramp=gravity_ramp, gravity_waypoint=gravity_waypoint,
                          passage=passage,
                          street_bridge=street_bridge, ferry_hall=ferry_hall, stop_after_interact=stop_after_interact,
                          resume_distance=resume_distance, waypoint_arrows=waypoint_arrows,
                          tower_hall_stairs=tower_hall_stairs, anonymous_contact=anonymous_contact,
                          summit_platform=summit_platform, transfer_prompt=transfer_prompt.strip(),
                          transfer_via=transfer_via.strip(), office_escape=office_escape)
    if kind == "click":
        index = item.get("landmark")
        if type(index) is int and 1 <= index <= len(when):
            target = when[index - 1]
            if target.kind == "image" or (target.kind == "text" and isinstance(target.target, str)
                                          and not target.include and len(when) > 1):
                return Action(kind, target=target)
            if target.kind == "map_pin" and mode == "story" and any(mark.kind == "text" for mark in when):
                return Action(kind, target=target)
    if kind == "watch" and mode == "story":
        return Action(kind)
    if kind == "jump" and mode == "story" and key in ("terrace", "terrace-return") and len(when) >= 3:
        return Action(kind, key)
    if kind == "jump" and mode == "story" and (
        (key == "terrace-return" and when == (TERRACE_RETURN_SCENE,))
        or (key == "studio-escape" and when == (STUDIO_JUMP_SCENE,))
        or (key == "academy-springs" and when == (ACADEMY_JUMP_SCENE,))
        or (key == "academy-balance" and when == (ACADEMY_BALANCE_SCENE,))
        or (key == "academy-shaft" and when == (ACADEMY_SHAFT_SCENE,))
    ):
        return Action(kind, key)
    raise RouteError(f"不支持的路线动作 {kind}")


def load_route(path: Path, mode: str) -> Route:
    if path.stat().st_size > 256 * 1024:
        raise RouteError("路线文件大小不得超过 256 KiB")
    payload = json.loads(path.read_text(encoding="utf-8-sig"))
    if (not isinstance(payload, dict) or type(payload.get("schema")) is not int
            or payload["schema"] != 1 or payload.get("mode") != mode):
        raise RouteError(f"路线必须使用 schema 1，且 mode 必须是 {mode}")
    items = payload.get("steps")
    max_steps = MAX_STORY_STEPS if mode == "story" else MAX_CHEST_STEPS
    if not isinstance(items, list) or not 1 <= len(items) <= max_steps:
        raise RouteError(f"路线需包含 1 到 {max_steps} 步")
    steps = []
    for index, item in enumerate(items, 1):
        try:
            if not isinstance(item, dict):
                raise RouteError("路线步骤必须是对象")
            when = _landmarks(item.get("when"), path.parent)
            action = _action(item.get("action"), when, mode)
            settle = _number(item.get("settle", 0.6), 0.25, 8, "settle")
            read_for = 0.0
            if "read_for" in item:
                if mode != "story" or action.kind != "back":
                    raise RouteError("read_for 仅用于主线返回动作")
                read_for = _number(item["read_for"], 1, 180, "read_for")
            timeout = _number(item.get("timeout", 120 if mode == "story" else 10),
                              read_for + settle + POLL_INTERVAL * CONFIRM_FRAMES, 900, "timeout")
            retries = item.get("retries", 1 if action.kind == "navigate" else 0)
            if type(retries) is not int or not 0 <= retries <= 2:
                raise RouteError("重试次数须为 0–2 的整数")
            if retries and action.kind not in ("navigate", "move"):
                raise RouteError("只允许显式重试可安全重复的导航或移动动作")
            resume = item.get("resume", True)
            if type(resume) is not bool or (index == 1 and not resume):
                raise RouteError("resume 必须为布尔值，首步必须能独立识别")
            unless = frozenset(_landmarks(item["unless"], path.parent)) if "unless" in item else frozenset()
            if unless.intersection(when):
                raise RouteError("unless 不能包含同一步的必需地标")
            play_after = item.get("play_after", False)
            if type(play_after) is not bool or (play_after and (mode != "story" or action.kind not in ("click", "back"))):
                raise RouteError("play_after 仅支持主线的点击或返回动作，且必须为布尔值")
            unchanged_to = None
            if "unchanged_to" in item:
                target = item["unchanged_to"]
                if (mode != "story" or action.kind != "navigate" or action.key != "v"
                        or type(target) is not int or not index + 2 <= target <= len(items)):
                    raise RouteError("unchanged_to 只支持主线任务导航，须指向更后的步行检查点")
                unchanged_to = target - 1
            tutorials = ()
            if "tutorial" in item:
                if mode != "story":
                    raise RouteError("教学弹窗仅用于主线")
                tutorial_items = item["tutorial"]
                if not isinstance(tutorial_items, list):
                    tutorial_items = [tutorial_items]
                if not 1 <= len(tutorial_items) <= 4:
                    raise RouteError("同一步需指定 1 到 4 个教学弹窗")
                tutorials = tuple(_tutorial(entry, path.parent) for entry in tutorial_items)
                if len({tutorial.title.target for tutorial in tutorials}) != len(tutorials):
                    raise RouteError("同一步的教学弹窗须使用不同标题")
                if any(tutorial.title in when for tutorial in tutorials):
                    raise RouteError("教学弹窗标题不能是同一步的关卡地标")
            story_overlay = None
            if "story_overlay" in item:
                story_overlay = _landmark(item["story_overlay"], path.parent)
                if (action.kind != "approach" or story_overlay not in
                        (MARCH_PHONE_SCENE, FERRY_PHONE_SCENE, FIELD_REPORT_PHONE_SCENE, STUDIO_PHONE_SCENE,
                         TOWER_KENNETH_SCENE, RESTAURANT_XUZHAO_SCENE)
                        or story_overlay in unless):
                    raise RouteError("story_overlay 仅用于跑图时可接续的剧情界面")
            steps.append(Step(frozenset(when), action, settle, timeout, retries, resume, unless,
                              play_after, unchanged_to, tutorials, read_for, story_overlay))
        except RouteError as error:
            raise RouteError(f"第 {index} 步。{error}") from error
    finish = frozenset(_landmarks(payload.get("verify"), path.parent))
    positions = [step.when for step in steps] + [finish]
    overlays = [step.story_overlay for step in steps if step.story_overlay is not None]
    if len(set(overlays)) != len(overlays) or any(mark in group for mark in overlays for group in positions):
        raise RouteError("可接续的剧情界面须只属于一个跑图步骤")
    resumable = {step.when for step in steps if step.resume} | {finish}
    if any(positions.count(group) != 1 for group in resumable):
        raise RouteError("可接续检查点和最终验收须使用唯一的地标组合")
    for step in steps:
        if step.unchanged_to is not None:
            target = steps[step.unchanged_to]
            if target.action.kind != "approach" or not target.when <= step.when:
                raise RouteError("unchanged_to 目标须根据同一大世界任务地标继续步行")
    if any(first == second for first, second in zip(positions, positions[1:])):
        raise RouteError("相邻检查点不能使用相同的地标组合")
    entry = payload.get("entry_recovery", [])
    if not isinstance(entry, list) or len(entry) > MAX_ENTRY_RECOVERY_GROUPS:
        raise RouteError(f"entry_recovery 必须是列表，最多可设置 {MAX_ENTRY_RECOVERY_GROUPS} 组返回上层界面的地标")
    recoveries = tuple(frozenset(_landmarks(group, path.parent)) for group in entry)
    if any(len(group) < 2 or group in resumable for group in recoveries):
        raise RouteError("返回上层前需要两个独立且区别于可接续检查点的地标")
    return Route(_text(payload, "title"), mode, _text(payload, "anchor"),
                 tuple(steps), finish, _text(payload, "evidence"), recoveries)


def run_route(
    route: Route, driver: Driver, *, check: Callable[[], None],
    report: Callable[[str], None], clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep, pause_time: Callable[[], float] = lambda: 0.0,
) -> Result:
    """每次重试重新核对画面，只有正向地标才能确认路线前进。"""
    positions = [step.when for step in route.steps] + [route.finish]
    final = len(route.steps)
    observed_pause = 0.0

    def observe(landmarks):
        nonlocal observed_pause
        check()
        observed_pause = pause_time()
        return driver.observe(landmarks)

    def observe_checkpoints(groups, always, *, lookahead=()):
        nonlocal observed_pause
        grouped = getattr(driver, "observe_checkpoints", None)
        if grouped is None:
            landmarks = always.union(*(when | unless for when, unless in (*groups, *lookahead)))
            return observe(landmarks)
        check()
        observed_pause = pause_time()
        if lookahead:
            return grouped(groups, always, lookahead=lookahead)
        return grouped(groups, always)

    def observation_is_current():
        check()
        return observed_pause == pause_time()

    def guards(index):
        return route.steps[index].unless if index < final else frozenset()

    def story_overlay(index):
        return route.steps[index].story_overlay if index < final else None

    def recognized(index, visible):
        return (positions[index] <= visible or story_overlay(index) in visible) and not guards(index).intersection(visible)

    def overlay_group(index):
        mark = story_overlay(index)
        return ((frozenset((mark,)), guards(index)),) if mark is not None else ()

    tutorial_seen = None
    tutorial_attempts = {}
    tutorial_page_turns = {}
    match_current_frame = getattr(driver, "match_current_frame", None)
    dismiss_story_reward = getattr(driver, "dismiss_story_reward", None) if route.mode == "story" else None

    def tutorial_landmarks(tutorials):
        if match_current_frame is not None:
            return {tutorial.title for tutorial in tutorials}
        return {mark for tutorial in tutorials for mark in (tutorial.title, tutorial.close, tutorial.next_page)
                if mark is not None}

    def handle_tutorial(tutorials, visible):
        nonlocal tutorial_seen
        previous, tutorial_seen = tutorial_seen, None
        titles = [tutorial for tutorial in tutorials if tutorial.title in visible]
        if len(titles) != 1:
            return bool(titles), None
        tutorial = titles[0]
        if tutorial in tutorial_attempts:
            if clock() >= tutorial_attempts[tutorial]:
                return True, f"未能确认「{tutorial.title.target}」教学已关闭。"
            return True, None
        if match_current_frame is not None:
            controls = {tutorial.close}
            if tutorial.next_page is not None and tutorial not in tutorial_page_turns:
                controls.add(tutorial.next_page)
            visible = visible | match_current_frame(controls)
        if tutorial.close in visible:
            target = tutorial.close
        elif tutorial in tutorial_page_turns:
            if clock() >= tutorial_page_turns[tutorial]:
                return True, f"未能确认「{tutorial.title.target}」教学已翻到末页。"
            return True, None
        elif tutorial.next_page in visible:
            target = tutorial.next_page
        else:
            return True, None
        if not observation_is_current():
            return True, None
        tutorial_seen = tutorial, target
        if tutorial_seen == previous:
            closing = target == tutorial.close
            label = "关闭" if closing else "下一页"
            if not driver.act(Action("click", target=target)):
                return True, f"未能点击「{tutorial.title.target}」教学的{label}按钮。"
            deadline = clock() + TUTORIAL_TIMEOUT
            (tutorial_attempts if closing else tutorial_page_turns)[tutorial] = deadline
            report(f"已点击「{tutorial.title.target}」教学的{label}按钮，等待界面确认")
        return True, None

    start = clock() + STARTUP_TIMEOUT
    seen = None
    resumable = [(index, evidence) for index, evidence in enumerate(positions)
                 if index == final or route.steps[index].resume]
    startup_groups = tuple((evidence, guards(index)) for index, evidence in resumable)
    startup_groups += tuple(group for index, _ in resumable for group in overlay_group(index))
    startup_groups += tuple((group, frozenset()) for group in route.entry_recovery)
    tutorial_steps: dict[Tutorial, list[int]] = {}
    for index, step in enumerate(route.steps):
        if step.resume:
            for tutorial in step.tutorials:
                tutorial_steps.setdefault(tutorial, []).append(index)
    startup_tutorials = tuple(tutorial_steps)
    startup_probes = tutorial_landmarks(startup_tutorials)
    overlay_seen = None
    recovered = False
    probe_only = bool(startup_probes)
    preferred = None
    while clock() < start:
        if probe_only:
            visible = observe(startup_probes)
        elif preferred is not None:
            overlay_marks = {story_overlay(preferred)} if story_overlay(preferred) is not None else set()
            visible = observe(startup_probes | positions[preferred] | guards(preferred) | overlay_marks)
        else:
            visible = observe_checkpoints(startup_groups, startup_probes)
        attempts_before = len(tutorial_attempts)
        blocked, error = handle_tutorial(startup_tutorials, visible)
        if error:
            return Result(False, 0, error)
        if blocked:
            if len(tutorial_attempts) > attempts_before:
                owners = tutorial_steps[next(reversed(tutorial_attempts))]
                preferred = owners[0] if len(owners) == 1 else None
                start = clock() + TUTORIAL_TIMEOUT + STARTUP_TIMEOUT
            seen = overlay_seen = None
            probe_only = True
            sleep(POLL_INTERVAL)
            continue
        if probe_only:
            probe_only = False
            continue
        if preferred is not None:
            if recognized(preferred, visible):
                if preferred == seen:
                    current = preferred
                    break
                seen = preferred
                sleep(POLL_INTERVAL)
                continue
            preferred = seen = None
            continue
        matches = [(index, evidence) for index, evidence in resumable if recognized(index, visible)]
        # 附加了更多正向证据的检查点优先；不相包含的匹配依旧视为歧义。
        possible = [index for index, evidence in matches if not any(evidence < other for _, other in matches)]
        current = possible[0] if len(possible) == 1 else None
        if current is not None and current == seen:
            break
        seen = current
        if current is not None:
            # 当前画面只匹配一个起点。下一帧只复核该起点和教学遮挡。
            preferred = current
        overlays = [group for group in route.entry_recovery if group <= visible] if not possible else []
        overlay = overlays[0] if len(overlays) == 1 else None
        if not recovered and overlay is not None and overlay == overlay_seen:
            if observation_is_current():
                report("已识别遮挡界面，返回上层后重新定位")
                driver.act(Action("back", "esc", 0.14))
                recovered = True
                start = clock() + STARTUP_TIMEOUT
            else:
                overlay = None
        overlay_seen = overlay
        sleep(POLL_INTERVAL)
    else:
        return Result(False, 0, f"无法确认路线起点。参考位置为{route.anchor}。")

    while current < final:
        index = current
        step = route.steps[index]
        report(f"{route.title} · 第 {index + 1}/{final} 步")
        deadline = clock() + step.timeout
        story_deadline = deadline + STORY_MAX_EXTENSION
        attempts = source_hits = destination_hits = 0
        reading_since = None
        next_action = clock()
        next_scan = clock() + 2
        jumped_to = None
        later_seen = None
        acted = False
        following = step.action.kind in ("approach", "jump")
        plays_story = step.play_after or step.action.kind in ("approach", "interact", "jump", "watch")
        active_tutorials = tuple(dict.fromkeys(
            tutorial for candidate in route.steps[index:index + 2] for tutorial in candidate.tutorials
        ))
        tutorial_scan = tutorial_landmarks(active_tutorials)
        scan = positions[index] | positions[index + 1] | guards(index) | guards(index + 1) | tutorial_scan
        scan |= {mark for i in (index, index + 1) if (mark := story_overlay(i)) is not None}
        unchanged = step.unchanged_to
        unchanged_hits = 0
        if unchanged is not None:
            scan |= positions[unchanged] | guards(unchanged)
        destination_resumable = index + 1 == final or route.steps[index + 1].resume
        later = [(i, evidence) for i, evidence in resumable if i > index + 1]
        current_pair = ((positions[index], guards(index)), (positions[index + 1], guards(index + 1)))
        current_pair += overlay_group(index) + overlay_group(index + 1)
        later_groups = tuple(group for i, evidence in later for group in ((evidence, guards(i)),) + overlay_group(i))

        while clock() < deadline:
            scan_later = acted and bool(later) and clock() >= next_scan
            previous_pause = observed_pause
            if step.action.kind == "approach" or step.action.kind == "jump":
                visible = observe_checkpoints(current_pair, tutorial_scan, lookahead=later_groups if scan_later else ())
            elif scan_later:
                visible = observe_checkpoints(current_pair, scan, lookahead=later_groups)
            else:
                visible = observe(scan)
            if step.read_for and observed_pause != previous_pause:
                reading_since = None
                source_hits = 0
            blocked, error = handle_tutorial(active_tutorials, visible)
            if error:
                return Result(False, index, error)
            if blocked:
                source_hits = destination_hits = unchanged_hits = 0
                reading_since = None
                later_seen = None
                sleep(POLL_INTERVAL)
                continue
            if scan_later:
                next_scan = clock() + 2
                matched = [(i, evidence) for i, evidence in later if recognized(i, visible)]
                possible = [i for i, evidence in matched if not any(evidence < other for _, other in matched)]
                candidate = possible[0] if len(possible) == 1 else None
                if candidate is not None and not recognized(index, visible) and not recognized(index + 1, visible):
                    if candidate == later_seen:
                        jumped_to = candidate
                        report(f"已识别后续检查点 {candidate + 1}，从此处接续")
                        break
                    later_seen = candidate
                    next_scan = clock()
                    sleep(POLL_INTERVAL)
                    continue
                later_seen = None
            if step.story_overlay in visible:
                source_hits = destination_hits = 0
                if recognized(index, visible) and observation_is_current():
                    # 说话人切换时地标会消失，已确认的剧情仍可由通用播放器继续。
                    acted = True
                    if driver.play_story():
                        deadline = max(deadline, min(story_deadline, clock() + STORY_PROGRESS_GRACE))
                sleep(POLL_INTERVAL)
                continue
            if recognized(index + 1, visible):
                if not acted and not destination_resumable:
                    return Result(False, index, f"第 {index + 1} 步遇到未由本次任务触发的界面，已保留现场。")
                destination_hits += 1
                source_hits = 0
                reading_since = None
                unchanged_hits = 0
                if destination_hits >= CONFIRM_FRAMES:
                    break
            else:
                destination_hits = 0
                source_hits = source_hits + 1 if recognized(index, visible) else 0
                if step.read_for and not attempts:
                    if not source_hits:
                        reading_since = None
                    elif source_hits >= CONFIRM_FRAMES and reading_since is None:
                        reading_since = clock()
                        next_action = reading_since + step.read_for
                        report(f"已确认阅读页，停留 {step.read_for:g} 秒后继续剧情")
                if unchanged is not None:
                    unchanged_hits = unchanged_hits + 1 if source_hits and recognized(unchanged, visible) else 0
                    if (acted and attempts > step.retries and clock() >= next_action
                            and unchanged_hits >= CONFIRM_FRAMES and observation_is_current()):
                        jumped_to = unchanged
                        report("任务导航后仍在同一大世界目标，从当前位置步行接续")
                        break
                if (source_hits >= CONFIRM_FRAMES and clock() >= next_action
                        and (following or attempts <= step.retries)):
                    if not observation_is_current():
                        source_hits = 0
                        reading_since = None
                        continue
                    if clock() >= deadline:
                        break
                    if (step.action.kind == "navigate" and dismiss_story_reward is not None
                            and dismiss_story_reward() is not None):
                        sleep(POLL_INTERVAL)
                        continue
                    attempts += 1
                    source_hits = 1 if following else 0
                    if attempts > 1 and not following:
                        report(f"已重新确认地标，第 {attempts} 次尝试")
                    sent = driver.act(step.action)
                    acted = sent or acted
                    next_action = clock() + (0 if following else max(2.5, step.settle))
                    if sent:
                        sleep(step.settle)
                    else:
                        # 保持逐帧验证。已确认仍在当前走位检查点时，更快补读丢失的标记。
                        sleep(APPROACH_RECHECK_INTERVAL if step.action.kind == "approach" else POLL_INTERVAL)
                    continue
                if (route.mode == "story" and acted and plays_story
                        and (not source_hits or step.action.kind == "watch")):
                    if observation_is_current() and driver.play_story():
                        deadline = max(deadline, min(story_deadline, clock() + STORY_PROGRESS_GRACE))
            sleep(POLL_INTERVAL)
        if jumped_to is not None:
            current = jumped_to
        elif destination_hits >= CONFIRM_FRAMES:
            current += 1
        else:
            return Result(False, index, f"第 {index + 1}/{final} 步未能确认下一检查点。")

    return Result(True, final, route.evidence)
