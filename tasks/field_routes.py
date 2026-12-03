"""用可见地标校验跑图路线，独立于游戏输入后端。"""

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol
import json
import time


POLL_INTERVAL = 0.4
CONFIRM_FRAMES = 2
MOVEMENT_KEYS = frozenset("wasd")
PUZZLE_KEYS = MOVEMENT_KEYS | {"up", "down", "left", "right", "space", "q", "e", "r", "f"}


class RouteError(ValueError):
    """路线资料无效。"""


@dataclass(frozen=True)
class Landmark:
    kind: str
    target: str | tuple[str, ...]
    crop: tuple[float, float, float, float]
    include: bool = False
    threshold: float = 0.92


@dataclass(frozen=True)
class Action:
    kind: str
    key: str = ""
    seconds: float = 0.12
    target: Landmark | None = None
    nearest: bool = False
    interact_with: tuple[str, ...] = ()
    search: bool = False
    destination: Landmark | None = None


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


@dataclass(frozen=True)
class Route:
    title: str
    mode: str
    anchor: str
    steps: tuple[Step, ...]
    finish: frozenset[Landmark]
    evidence: str
    entry_recovery: tuple[frozenset[Landmark], ...] = ()
    puzzle: str = ""
    area: str = ""


@dataclass(frozen=True)
class Result:
    ok: bool
    completed: int
    message: str


class Driver(Protocol):
    def observe(self, landmarks: Iterable[Landmark]) -> set[Landmark]: ...
    def act(self, action: Action) -> bool: ...
    def play_story(self) -> None: ...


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
    if not isinstance(item, dict) or sum(key in item for key in ("text", "template", "prompt", "fraction")) != 1:
        raise RouteError("地标必须指定 text、template、prompt 或 fraction 中的一项")
    crop = item.get("crop")
    if not isinstance(crop, list) or len(crop) != 4:
        raise RouteError("地标 crop 必须有四项")
    x, y, w, h = (_number(value, 0, 1, "crop") for value in crop)
    if min(w, h) <= 0 or x + w > 1.000001 or y + h > 1.000001:
        raise RouteError("地标 crop 超出画面范围")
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


def _button(when, index):
    if type(index) is int and 1 <= index <= len(when):
        marker = when[index - 1]
        if marker.kind == "image" or (marker.kind == "text" and isinstance(marker.target, str)
                                      and not marker.include and len(when) > 1):
            return marker
    return None


def _action(item, when, mode, *, puzzle=False):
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
        names = item.get("interact_with", [])
        if (type(nearest) is bool and type(search) is bool and isinstance(names, list) and len(names) <= 8
                and all(isinstance(name, str) and name.strip() for name in names)):
            return Action(kind, key or "d", nearest=nearest,
                          interact_with=tuple(dict.fromkeys(name.strip() for name in names)), search=search)
    if kind == "click":
        if target := _button(when, item.get("landmark")):
            return Action(kind, target=target)
    if puzzle and len(when) >= 2:
        if kind == "puzzle-key" and isinstance(key, str) and key in PUZZLE_KEYS:
            return Action(kind, key, _number(item.get("seconds", .12), .08, .8, "seconds"))
        if kind == "drag" and len(when) >= 3:
            start = _button(when, item.get("landmark"))
            end = _button(when, item.get("destination"))
            if start and end and start != end:
                return Action(kind, seconds=_number(item.get("seconds", .5), .2, 2, "seconds"),
                              target=start, destination=end)
        if kind == "wait":
            return Action(kind)
    if kind == "watch" and mode == "story":
        return Action(kind)
    raise RouteError(f"不支持的路线动作 {kind}")


def load_route(path: Path, mode: str) -> Route:
    if path.stat().st_size > 256 * 1024:
        raise RouteError("路线文件大小不得超过 256 KiB")
    payload = json.loads(path.read_text(encoding="utf-8-sig"))
    if (not isinstance(payload, dict) or type(payload.get("schema")) is not int
            or payload["schema"] != 1 or payload.get("mode") != mode):
        raise RouteError(f"路线必须使用 schema 1，且 mode 必须是 {mode}")
    items = payload.get("steps")
    if not isinstance(items, list) or not 1 <= len(items) <= 80:
        raise RouteError("路线需包含 1 到 80 步")
    puzzle = _text(payload, "puzzle") if "puzzle" in payload else ""
    area = _text(payload, "area") if "area" in payload else ""
    if (puzzle or area) and mode != "chest":
        raise RouteError("机关名称和地图仅用于寻宝路线")
    steps = []
    for index, item in enumerate(items, 1):
        try:
            if not isinstance(item, dict):
                raise RouteError("路线步骤必须是对象")
            when = _landmarks(item.get("when"), path.parent)
            action = _action(item.get("action"), when, mode, puzzle=bool(puzzle))
            settle = _number(item.get("settle", 0.6), 0.25, 8, "settle")
            timeout = _number(item.get("timeout", 120 if mode == "story" else 10),
                              settle + POLL_INTERVAL * CONFIRM_FRAMES, 900, "timeout")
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
            if type(play_after) is not bool or (play_after and (mode != "story" or action.kind != "click")):
                raise RouteError("play_after 仅支持主线的点击动作，且必须为布尔值")
            unchanged_to = None
            if "unchanged_to" in item:
                target = item["unchanged_to"]
                if (mode != "story" or action.kind != "navigate" or action.key != "v"
                        or type(target) is not int or not index + 2 <= target <= len(items)):
                    raise RouteError("unchanged_to 只支持主线任务导航，须指向更后的步行检查点")
                unchanged_to = target - 1
            steps.append(Step(frozenset(when), action, settle, timeout, retries, resume, unless, play_after, unchanged_to))
        except RouteError as error:
            raise RouteError(f"第 {index} 步。{error}") from error
    finish = frozenset(_landmarks(payload.get("verify"), path.parent))
    if puzzle and (len(steps[0].when) < 2 or len(finish) < 2):
        raise RouteError("机关路线的起点和开箱验收各需要两个独立地标")
    positions = [step.when for step in steps] + [finish]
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
    if not isinstance(entry, list) or len(entry) > 4:
        raise RouteError("最多可设置四组返回上层界面的地标")
    recoveries = tuple(frozenset(_landmarks(group, path.parent)) for group in entry)
    if any(len(group) < 2 or group in resumable for group in recoveries):
        raise RouteError("返回上层前需要两个独立且区别于可接续检查点的地标")
    return Route(_text(payload, "title"), mode, _text(payload, "anchor"),
                 tuple(steps), finish, _text(payload, "evidence"), recoveries, puzzle, area)


def select_puzzle_route(routes, driver, *, check, clock=time.monotonic, sleep=time.sleep, pause_time=lambda: 0.0):
    """两个不同的机关路线匹配同一画面时，交给玩家确认。"""
    candidates = [(route, route.steps[0]) for route in routes]
    if not candidates:
        return None
    landmarks = set().union(*(step.when | step.unless for _, step in candidates))
    deadline = clock() + 6
    seen = None
    while clock() < deadline:
        check()
        paused = pause_time()
        visible = driver.observe(landmarks)
        matches = [route for route, step in candidates if step.when <= visible and not step.unless & visible]
        current = (matches[0], paused) if len(matches) == 1 else None
        if current is not None and current == seen:
            return current[0]
        seen = current
        sleep(POLL_INTERVAL)
    return None


def run_route(
    route: Route, driver: Driver, *, check: Callable[[], None],
    report: Callable[[str], None], clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep, pause_time: Callable[[], float] = lambda: 0.0,
    progress: Callable[[int, str], None] = lambda completed, action: None,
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

    def observation_is_current():
        check()
        return observed_pause == pause_time()

    def guards(index):
        return route.steps[index].unless if index < final else frozenset()

    def recognized(index, visible):
        return positions[index] <= visible and not guards(index).intersection(visible)

    start = clock() + 12
    seen = None
    resumable = [(index, evidence) for index, evidence in enumerate(positions)
                 if index == final or route.steps[index].resume]
    all_landmarks = set().union(*(evidence | guards(index) for index, evidence in resumable), *route.entry_recovery)
    overlay_seen = None
    recovered = False
    while clock() < start:
        visible = observe(all_landmarks)
        matches = [(index, evidence) for index, evidence in resumable if recognized(index, visible)]
        # 附加了更多正向证据的检查点优先；不相包含的匹配依旧视为歧义。
        possible = [index for index, evidence in matches if not any(evidence < other for _, other in matches)]
        current = possible[0] if len(possible) == 1 else None
        if current is not None and current == seen:
            break
        seen = current
        overlays = [group for group in route.entry_recovery if group <= visible] if not possible else []
        overlay = overlays[0] if len(overlays) == 1 else None
        if not recovered and overlay is not None and overlay == overlay_seen:
            if observation_is_current():
                report("已识别遮挡界面，返回上层后重新定位")
                driver.act(Action("back", "esc", 0.14))
                recovered = True
                start = clock() + 12
            else:
                overlay = None
        overlay_seen = overlay
        sleep(POLL_INTERVAL)
    else:
        return Result(False, 0, f"无法确认路线起点。参考位置为{route.anchor}。")

    while current < final:
        index = current
        step = route.steps[index]
        progress(index, step.action.kind)
        report(f"{route.title} · 第 {index + 1}/{final} 步")
        deadline = clock() + step.timeout
        attempts = source_hits = destination_hits = 0
        next_action = clock()
        next_scan = clock() + 2
        jumped_to = None
        later_seen = None
        acted = False
        following = step.action.kind == "approach"
        plays_story = step.play_after or step.action.kind in ("approach", "interact", "watch")
        scan = positions[index] | positions[index + 1] | guards(index) | guards(index + 1)
        unchanged = step.unchanged_to
        unchanged_hits = 0
        if unchanged is not None:
            scan |= positions[unchanged] | guards(unchanged)
        destination_resumable = index + 1 == final or route.steps[index + 1].resume
        later = [(i, evidence) for i, evidence in resumable if i > index + 1]
        later_scan = set().union(*(evidence | guards(i) for i, evidence in later))

        while clock() < deadline:
            scan_later = acted and bool(later) and clock() >= next_scan
            visible = observe(scan | later_scan if scan_later else scan)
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
            if recognized(index + 1, visible):
                if not acted and not destination_resumable:
                    return Result(False, index, f"第 {index + 1} 步遇到未由本次任务触发的界面，已保留现场。")
                destination_hits += 1
                source_hits = 0
                unchanged_hits = 0
                if destination_hits >= CONFIRM_FRAMES:
                    break
            else:
                destination_hits = 0
                source_hits = source_hits + 1 if recognized(index, visible) else 0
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
                        continue
                    if clock() >= deadline:
                        break
                    attempts += 1
                    source_hits = 1 if following else 0
                    if attempts > 1 and not following:
                        report(f"已重新确认地标，第 {attempts} 次尝试")
                    sent = driver.act(step.action)
                    acted = sent or acted
                    next_action = clock() + (0 if following else max(2.5, step.settle))
                    sleep(step.settle if sent else POLL_INTERVAL)
                    continue
                if (route.mode == "story" and acted and plays_story
                        and (not source_hits or step.action.kind == "watch")):
                    if observation_is_current():
                        driver.play_story()
            sleep(POLL_INTERVAL)
        if jumped_to is not None:
            current = jumped_to
        elif destination_hits >= CONFIRM_FRAMES:
            current += 1
        else:
            return Result(False, index, f"第 {index + 1}/{final} 步未能确认下一检查点。")

    return Result(True, final, route.evidence)
