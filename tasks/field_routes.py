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


class RouteError(ValueError):
    """路线资料无效。"""


@dataclass(frozen=True)
class Landmark:
    kind: str
    target: str
    crop: tuple[float, float, float, float]
    include: bool = False
    threshold: float = 0.92


@dataclass(frozen=True)
class Action:
    kind: str
    key: str = ""
    seconds: float = 0.12
    target: Landmark | None = None


@dataclass(frozen=True)
class Step:
    when: frozenset[Landmark]
    action: Action
    settle: float
    timeout: float
    retries: int


@dataclass(frozen=True)
class Route:
    title: str
    mode: str
    anchor: str
    steps: tuple[Step, ...]
    finish: frozenset[Landmark]
    evidence: str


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
    if not isinstance(item, dict) or ("text" in item) == ("template" in item):
        raise RouteError("地标必须指定 text 或 template 中的一项")
    crop = item.get("crop")
    if not isinstance(crop, list) or len(crop) != 4:
        raise RouteError("地标 crop 必须有四项")
    x, y, w, h = (_number(value, 0, 1, "crop") for value in crop)
    if min(w, h) <= 0 or x + w > 1.000001 or y + h > 1.000001:
        raise RouteError("地标 crop 超出画面范围")
    if "text" in item:
        include = item.get("include", False)
        if type(include) is not bool:
            raise RouteError("地标 include 必须为布尔值")
        return Landmark("text", _text(item, "text"), (x, y, w, h), include=include)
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


def _action(item, when, mode):
    if not isinstance(item, dict):
        raise RouteError("缺少路线动作")
    kind = item.get("kind")
    key = item.get("key", "")
    if kind == "move" and isinstance(key, str) and key in MOVEMENT_KEYS:
        return Action(kind, key, _number(item.get("seconds"), 0.15, 2, "seconds"))
    if kind in ("interact", "navigate"):
        choices = ("", "f") if kind == "interact" else ("m", "v")
        if key in choices:
            return Action(kind, key, _number(item.get("seconds", 0.12), 0.08, 0.30, "seconds"))
    if kind == "click":
        index = item.get("landmark")
        if type(index) is int and 1 <= index <= len(when) and when[index - 1].kind == "image":
            return Action(kind, target=when[index - 1])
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
    steps = []
    for index, item in enumerate(items, 1):
        try:
            if not isinstance(item, dict):
                raise RouteError("路线步骤必须是对象")
            when = _landmarks(item.get("when"), path.parent)
            action = _action(item.get("action"), when, mode)
            settle = _number(item.get("settle", 0.6), 0.25, 8, "settle")
            timeout = _number(item.get("timeout", 120 if mode == "story" else 10),
                              settle + POLL_INTERVAL * CONFIRM_FRAMES, 900, "timeout")
            retries = item.get("retries", 1 if action.kind == "navigate" else 0)
            if type(retries) is not int or not 0 <= retries <= 2:
                raise RouteError("重试次数须为 0–2 的整数")
            if retries and action.kind not in ("navigate", "move"):
                raise RouteError("只允许显式重试可安全重复的导航或移动动作")
            steps.append(Step(frozenset(when), action, settle, timeout, retries))
        except RouteError as error:
            raise RouteError(f"第 {index} 步。{error}") from error
    finish = frozenset(_landmarks(payload.get("verify"), path.parent))
    positions = [step.when for step in steps] + [finish]
    if len(set(positions)) != len(positions):
        raise RouteError("每个检查点和最终验收须使用不同的地标组合")
    return Route(_text(payload, "title"), mode, _text(payload, "anchor"),
                 tuple(steps), finish, _text(payload, "evidence"))


def run_route(
    route: Route, driver: Driver, *, check: Callable[[], None],
    report: Callable[[str], None], clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> Result:
    """每次重试重新核对画面，只有正向地标才能确认路线前进。"""
    positions = [step.when for step in route.steps] + [route.finish]
    final = len(route.steps)

    def observe(landmarks):
        check()
        return driver.observe(landmarks)

    start = clock() + 12
    seen = None
    all_landmarks = set().union(*positions)
    while clock() < start:
        visible = observe(all_landmarks)
        possible = [index for index, evidence in enumerate(positions) if evidence <= visible]
        # 地标有交集时无法可靠地推断当前路段。
        current = possible[0] if len(possible) == 1 else None
        if current is not None and current == seen:
            break
        seen = current
        sleep(POLL_INTERVAL)
    else:
        return Result(False, 0, f"无法确认路线起点。参考位置为{route.anchor}。")

    for index in range(current, final):
        step = route.steps[index]
        source, destination = positions[index:index + 2]
        report(f"{route.title} · 第 {index + 1}/{final} 步")
        deadline = clock() + step.timeout
        attempts = source_hits = destination_hits = 0
        next_action = clock()
        acted = False

        while clock() < deadline:
            visible = observe(source | destination)
            if destination <= visible:
                destination_hits += 1
                source_hits = 0
                if destination_hits >= CONFIRM_FRAMES:
                    break
            else:
                destination_hits = 0
                source_hits = source_hits + 1 if source <= visible else 0
                if source_hits >= CONFIRM_FRAMES and clock() >= next_action and attempts <= step.retries:
                    check()
                    if clock() >= deadline:
                        break
                    attempts += 1
                    source_hits = 0
                    if attempts > 1:
                        report(f"已重新确认地标，第 {attempts} 次尝试")
                    acted = driver.act(step.action) or acted
                    next_action = clock() + max(2.5, step.settle)
                    sleep(step.settle)
                    continue
                if route.mode == "story" and acted:
                    driver.play_story()
            sleep(POLL_INTERVAL)
        if destination_hits < CONFIRM_FRAMES:
            return Result(False, index, f"第 {index + 1} 步超时。已确认 {index}/{final} 个检查点。")

    return Result(True, final, route.evidence)
