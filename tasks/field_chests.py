"""内置寻宝任务的检查点与开箱验收，不依赖 Windows 输入后端。"""

from collections.abc import Callable
from dataclasses import dataclass
import re
import time
from typing import Protocol
from unicodedata import normalize


@dataclass(frozen=True)
class ChestCount:
    area: str
    opened: int
    total: int

    def confirms(self, before: "ChestCount") -> bool:
        return (self.area, self.total, self.opened) == (before.area, before.total, before.opened + 1)


def parse_count(text: str) -> tuple[int, int] | None:
    match = re.fullmatch(r"\s*(\d{1,3})\s*/\s*(\d{1,3})\s*", normalize("NFKC", text))
    if match:
        opened, total = map(int, match.groups())
        if 0 <= opened <= total and total:
            return opened, total
    return None


def is_tracking_teleport(text: str) -> bool:
    body = re.sub(r"[\s,。?]", "", normalize("NFKC", text))
    return body == "已开始追踪是否传送至附近"


@dataclass(frozen=True)
class ChestFrame:
    scene: str
    area: str | None = None
    count: ChestCount | None = None
    prompt: str | None = None
    marker: tuple[tuple[float, float], int] | None = None
    tool: str | None = None
    gate: tuple[tuple[int, int], tuple[float, float]] | None = None
    world_gate: tuple[float, float] | None = None
    gate_prompt: str | None = None
    gate_exhausted: bool = False
    jump_command: str | None = None
    reward: bool = False
    tool_slot: tuple[float, float] | None = None


@dataclass(frozen=True)
class HuntResult:
    ok: bool
    message: str
    before: ChestCount | None = None
    after: ChestCount | None = None
    receipt: str | None = None


class ChestDriver(Protocol):
    def observe_chest(self, region: str | None) -> ChestFrame: ...
    def act_chest(self, command: str) -> bool: ...


def run_hunt(
    driver: ChestDriver, *, check: Callable[[], None], report: Callable[[str], None],
    clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep,
    pause_time: Callable[[], float] = lambda: 0.0,
) -> HuntResult:
    """跑一只普通宝箱。未确认同地图计数变化时，不重复按交互键。"""
    area = None
    before = None
    stage = "baseline"
    attempted_tool = False
    blocked_tool = False
    tracking = False
    in_jump = False
    crossed_jump = False
    last_frame = None
    last_marker = None
    submitted = set()
    deadline = clock() + 35

    while clock() < deadline:
        check()
        paused = pause_time()
        frame = driver.observe_chest(area)
        # 移动的角度和距离每帧都在变化。稳定性以场景、地图和标记是否存在为准。
        gate_position = tuple(round(value / 4) for value in frame.gate[0]) if frame.gate else None
        world_gate_position = tuple(round(value / 48) for value in frame.world_gate) if frame.world_gate else None
        signature = (paused, frame.scene, frame.area, frame.count, frame.prompt, bool(frame.marker),
                     frame.tool, frame.tool_slot, gate_position, world_gate_position, frame.gate_prompt, frame.gate_exhausted,
                     frame.jump_command, frame.reward)
        stable_marker = frame.marker is None
        if frame.marker is not None and last_marker is not None:
            (x, y), distance = frame.marker
            (prior_x, prior_y), prior_distance = last_marker
            # 闪烁和 OCR 抖动不应让同一标记无法通过两帧复核。
            stable_marker = abs(x - prior_x) <= 32 and abs(y - prior_y) <= 24 and abs(distance - prior_distance) <= 3
        last_marker = frame.marker
        if signature != last_frame or not stable_marker:
            last_frame = signature
            sleep(.35)
            continue
        check()
        if pause_time() != paused:
            last_frame = None
            continue

        command = None
        if stage == "verify-jump":
            if frame.scene == "jump" and frame.reward:
                return HuntResult(True, "已开箱。游戏显示二次元 JUMP 战利品奖励。", before,
                                  receipt="jump_reward")
        elif frame.scene == "story":
            return HuntResult(False, "当前在锁定地图的剧情中。保存剧情并返回大世界后可继续寻宝。", before)
        elif frame.scene == "jump" and stage in ("baseline", "seek"):
            if not in_jump:
                in_jump = True
                deadline = clock() + 130
                report("已进入二次元 JUMP，寻找关内战利品和出口")
            if frame.prompt and not frame.reward:
                command = "open-jump-chest"
            elif not frame.reward:
                command = frame.jump_command
        elif frame.scene == "teleport-confirm" and stage in ("baseline", "seek"):
            # 重启时也可能遇到这个已激活的追踪。传送后仍需读当前地区及计数。
            command = "teleport"
        elif frame.scene in ("bag", "consumables", "consumables-filter") and stage in ("baseline", "seek"):
            if stage == "baseline":
                command = "close-filter" if frame.scene == "consumables-filter" else "close-bag"
            elif frame.scene == "consumables-filter":
                command = frame.tool
            elif frame.tool == "ready":
                command = "use-tool"
            elif frame.tool == "filter":
                command = "filter-consumables"
            elif frame.scene == "bag":
                command = "consumables"
            elif frame.tool == "inspect":
                command = "select-tool"
            elif frame.tool in ("blocked", "unavailable"):
                attempted_tool = True
                blocked_tool = frame.tool == "blocked"
                command = "close-bag"
                if (stage, frame.scene, command) not in submitted:
                    report("已找到本区域寻宝道具，游戏未显示可用的使用按钮" if blocked_tool else
                           "已检查寻宝道具分类，背包没有可确认的本区域道具")
        elif frame.scene == "field" and frame.area and (area is None or frame.area == area):
            area = frame.area
            if in_jump:
                in_jump = False
                crossed_jump = tracking = True
                deadline = clock() + 55
                report(f"已返回「{area}」，重新确认战利品位置")
            if stage in ("baseline", "verify"):
                command = "open-map"
            elif stage == "seek":
                if frame.prompt:
                    command = "open-chest"
                elif not crossed_jump and frame.gate_prompt:
                    tracking = True
                    command = "enter-jump"
                elif not crossed_jump and frame.gate_exhausted:
                    return HuntResult(False, "已抵达二次元 JUMP 附近，但未找到可交互的入口。", before)
                elif not crossed_jump and (frame.gate or frame.world_gate):
                    tracking = True
                    command = "approach-jump"
                elif frame.marker:
                    tracking = True
                    command = "move"
                elif not attempted_tool and not tracking:
                    command = "open-bag"
        elif frame.scene in ("map", "treasure-map"):
            if stage == "baseline":
                if area is None or frame.scene == "treasure-map":
                    command = "close-map"
                elif frame.count and frame.count.area == area:
                    before = frame.count
                    report(f"{area}的战利品计数为 {before.opened}/{before.total}")
                    if before.opened == before.total:
                        return HuntResult(True, "当前地图显示战利品已收齐。", before, before)
                    stage = "seek"
                    deadline = clock() + 135
                    command = "close-map"
            elif stage == "seek" and (attempted_tool or tracking):
                if frame.scene == "map":
                    command = "close-marker-map"
                elif frame.tool == "trackable" and not tracking:
                    command = "track"
                elif frame.tool == "tracking":
                    tracking = True
                    command = "close-marker-map"
            elif stage == "verify" and before and frame.count and frame.count.confirms(before):
                after = frame.count
                return HuntResult(True, f"已开箱。{after.area}战利品 {before.opened}/{before.total} → {after.opened}/{after.total}。",
                                  before, after)

        repeatable = command in ("move", "approach-jump", "advance-jump", "approach-jump-chest", "select-tool")
        action_key = (frame.scene, command) if command in ("teleport", "track", "use-tool") else (stage, frame.scene, command)
        if command and (repeatable or action_key not in submitted):
            if driver.act_chest(command):
                submitted.add(action_key)
                if not repeatable:
                    report(f"寻宝操作：{command}")
                if command == "use-tool":
                    attempted_tool = True
                    report("已使用辨认出的寻宝道具，等待读取游戏内标记")
                if command == "teleport":
                    tracking = True
                    deadline = max(deadline, clock() + 30)
                if command == "open-chest":
                    stage = "verify"
                    deadline = clock() + 32
                    report(f"已在交互键旁确认「{frame.prompt}」，等待地图计数回执")
                if command == "open-jump-chest":
                    stage = "verify-jump"
                    deadline = clock() + 12
                    report(f"已在关内交互键旁确认「{frame.prompt}」，检查游戏奖励")
                last_frame = None
                sleep(.12 if command == "open-jump-chest" else
                      2.2 if command in ("open-chest", "use-tool", "teleport") else .65)
                continue
        sleep(.35)

    if stage == "verify-jump":
        return HuntResult(False, "已交互，未读到关内战利品奖励。请核对地图计数。", before)
    if stage == "verify":
        return HuntResult(False, "已尝试开箱，未读到同地图的计数增加，已保留现场。", before)
    if in_jump:
        return HuntResult(False, "二次元 JUMP 内未能确认到达出口，已保留关卡现场。", before)
    if blocked_tool:
        return HuntResult(False, "当前地点无法使用已找到的寻宝道具，也未识别到可接近的战利品。", before)
    if before:
        return HuntResult(False, "未找到可确认的普通宝箱，或未能读到可行走的寻宝标记。", before)
    return HuntResult(False, "未能读取当前地图的战利品计数，请确认角色在可探索区域。")
