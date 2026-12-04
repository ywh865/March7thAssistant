"""内置寻宝任务的检查点与开箱验收，不依赖 Windows 输入后端。"""

from collections.abc import Callable
from dataclasses import dataclass
import re
import time
from typing import Protocol
from unicodedata import normalize


JUMP_PUZZLE = "二次元 JUMP！"
COMPASS_PUZZLE = "引航罗盘"
JADE_PUZZLE = "兆算玉璃"
TABLET_PUZZLE = "预言算碑"
SCAPEGOAT_PUZZLE = "黄金替罪羊"
JIGSAW_PUZZLE = "筑梦拼图"
TICKER_PUZZLE = "梦境迷钟"
CHORD_PUZZLE = "乐园变奏"
ROTATE_PUZZLE = "浮脂溯源"
TANUKI_PUZZLE = "战狸品"
HEX_PUZZLE = "枘凿六合"
PYXIS_PUZZLE = "匣里流光"
BOARD_NAMES = {
    "compass": COMPASS_PUZZLE,
    "jade": JADE_PUZZLE,
    "tablet": TABLET_PUZZLE,
    "scapegoat": SCAPEGOAT_PUZZLE,
    "jigsaw": JIGSAW_PUZZLE,
    "ticker": TICKER_PUZZLE,
    "chord": CHORD_PUZZLE,
    "rotate": ROTATE_PUZZLE,
    "tanuki": TANUKI_PUZZLE,
    "hex": HEX_PUZZLE,
    "pyxis": PYXIS_PUZZLE,
}
BOARD_ENTRANCES = {f"enter-{board}": name for board, name in BOARD_NAMES.items()}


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
    puzzle: str | None = None
    reward_prompt: bool = False


@dataclass(frozen=True)
class HuntResult:
    ok: bool
    message: str
    before: ChestCount | None = None
    after: ChestCount | None = None
    receipt: str | None = None
    manual_puzzle: str | None = None


class ChestDriver(Protocol):
    def observe_chest(self, region: str | None) -> ChestFrame: ...
    def act_chest(self, command: str) -> bool: ...
    def solve_board(self, board: str, *, check, clock) -> bool: ...


def run_hunt(
    driver: ChestDriver, *, check: Callable[[], None], report: Callable[[str], None],
    clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep,
    pause_time: Callable[[], float] = lambda: 0.0,
    progress: Callable = lambda **fields: None,
    detour: Callable[[ChestFrame], bool] = lambda _: False,
) -> HuntResult:
    """跑一只普通宝箱。未确认同地图计数变化时，不重复按交互键。"""
    area = None
    before = None
    stage = "baseline"
    attempted_tool = False
    tool_search_until = None
    tool_selection_attempts = 0
    retry_tool_at = 0.0
    tracking = False
    in_jump = False
    crossed_jump = False
    completed_board = None
    last_frame = None
    last_marker = None
    submitted = set()
    reward_until = 0.0
    detour_tried = False
    deadline = clock() + 35

    while clock() < min(deadline, tool_search_until or deadline):
        check()
        paused = pause_time()
        frame = driver.observe_chest(area)
        # 移动的角度和距离每帧都在变化。稳定性以场景、地图和标记是否存在为准。
        gate_position = tuple(round(value / 4) for value in frame.gate[0]) if frame.gate else None
        world_gate_position = tuple(round(value / 48) for value in frame.world_gate) if frame.world_gate else None
        signature = (paused, frame.scene, frame.area, frame.count, frame.prompt, bool(frame.marker),
                     frame.tool, gate_position, world_gate_position, frame.gate_prompt, frame.gate_exhausted,
                     frame.jump_command, frame.reward, frame.puzzle, frame.reward_prompt)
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
        if stage == "verify-jump" and frame.scene == "jump":
            if frame.reward:
                return HuntResult(True, "已开箱。游戏显示关内战利品奖励。", before, receipt="jump_reward")
            if before and clock() >= reward_until and frame.jump_command == "exit-jump":
                command = "exit-jump"
        elif stage == "verify-ticker":
            if frame.scene == "ticker-reward" and frame.reward:
                return HuntResult(True, "已领取梦境迷钟的奖励。游戏显示怪梦积木。", before,
                                  receipt="ticker_reward")
        elif stage == "verify" and frame.scene == "chest-reward" and frame.reward:
            return HuntResult(True, "已开箱。游戏显示战利品奖励。", before, receipt="chest_reward")
        elif frame.scene == "story":
            return HuntResult(False, "当前在锁定地图的剧情中。保存剧情并返回大世界后可继续寻宝。", before)
        elif frame.scene in BOARD_NAMES and stage in ("baseline", "seek"):
            if completed_board is None:
                tool_search_until = None
                puzzle = BOARD_NAMES[frame.scene]
                progress(phase="puzzle", puzzle=puzzle, activity=frame.scene)
                if not driver.solve_board(frame.scene, check=check, clock=clock):
                    return HuntResult(False, f"未能确认「{puzzle}」的下一步，请在游戏中核对盘面或手动完成机关。",
                                      before, manual_puzzle=puzzle)
                completed_board = frame.scene
                deadline = clock() + 40
                report(f"已结束「{puzzle}」盘面操作，等待战利品")
                progress(phase="verify", activity=f"{completed_board}_chest")
        elif completed_board is None and stage in ("baseline", "seek") and (frame.scene == "manual-puzzle" or (
                frame.puzzle and frame.puzzle not in BOARD_NAMES.values() and not frame.prompt)):
            progress(phase="puzzle", puzzle=frame.puzzle)
            return HuntResult(False, f"遇到「{frame.puzzle}」，请在游戏中完成机关，随后重新启动跑图寻宝。",
                              before, manual_puzzle=frame.puzzle)
        elif frame.scene == "jump" and stage in ("baseline", "seek"):
            tool_search_until = None
            if not in_jump:
                in_jump = True
                deadline = clock() + 130
                if completed_board != "chord":
                    progress(phase="puzzle", puzzle=JUMP_PUZZLE, activity="jump")
                    report("已进入二次元 JUMP，寻找关内战利品和出口")
            if frame.prompt and not frame.reward:
                command = "open-jump-chest"
            elif not frame.reward:
                command = frame.jump_command
        elif frame.scene == "teleport-confirm" and stage in ("baseline", "seek"):
            # 重启时也可能遇到这个已激活的追踪。传送后仍需读当前地区及计数。
            tool_search_until = None
            command = "teleport"
        elif frame.scene in ("bag", "consumables") and stage in ("baseline", "seek"):
            if stage == "baseline":
                command = "close-bag"
            elif not attempted_tool:
                if tool_search_until is None:
                    tool_search_until = clock() + 30
                if frame.tool == "ready":
                    command = "use-tool"
                elif frame.scene == "bag":
                    command = "consumables"
                elif frame.tool == "available" and tool_selection_attempts < 3 and clock() >= retry_tool_at:
                    command = "select-tool"
                elif frame.tool is None and tool_selection_attempts < 3 and clock() >= retry_tool_at:
                    reset_sent = (stage, frame.scene, "reset-tool-list") in submitted
                    command = "scroll-tool" if reset_sent else "reset-tool-list"
        elif frame.scene == "field" and frame.area and (area is None or frame.area == area):
            area = frame.area
            if in_jump and stage in ("baseline", "seek"):
                in_jump = False
                crossed_jump = tracking = True
                deadline = clock() + 55
                progress(phase="track", activity="track")
                report(f"已返回「{area}」，重新确认战利品位置")
            if completed_board == "ticker" and frame.reward_prompt:
                command = "claim-ticker"
            elif stage == "baseline" or (stage in ("verify", "verify-jump") and before and clock() >= reward_until):
                command = "open-map"
            elif stage == "seek":
                if frame.prompt:
                    command = "open-chest"
                elif completed_board is None and frame.puzzle in BOARD_NAMES.values():
                    board = next(key for key, name in BOARD_NAMES.items() if name == frame.puzzle)
                    progress(phase="puzzle", puzzle=frame.puzzle, activity=board)
                    command = f"enter-{board}"
                elif completed_board is None and not crossed_jump and frame.gate_prompt:
                    tracking = True
                    progress(phase="puzzle", puzzle=JUMP_PUZZLE, activity="gate")
                    command = "enter-jump"
                elif completed_board is None and not crossed_jump and frame.gate_exhausted:
                    return HuntResult(False, "已抵达二次元 JUMP 附近，请手动进入关卡后重新启动跑图寻宝。",
                                      before, manual_puzzle=JUMP_PUZZLE)
                elif completed_board is None and not crossed_jump and (frame.gate or frame.world_gate):
                    tracking = True
                    progress(phase="puzzle", puzzle=JUMP_PUZZLE, activity="gate")
                    command = "approach-jump"
                elif frame.marker:
                    tracking = True
                    if not completed_board:
                        progress(phase="track", activity="track")
                    command = "move"
                elif not attempted_tool and not tracking and not completed_board:
                    command = "open-bag"
        elif frame.scene in ("map", "treasure-map"):
            if stage == "baseline":
                if area is None or frame.scene == "treasure-map":
                    command = "close-map"
                elif frame.count and frame.count.area == area:
                    before = frame.count
                    progress(phase="locate", area=area, before=before.opened, total=before.total)
                    report(f"{area}的战利品计数为 {before.opened}/{before.total}")
                    if before.opened == before.total and not completed_board:
                        return HuntResult(True, "当前地图显示战利品已收齐。", before, before)
                    stage = "seek"
                    deadline = clock() + 135
                    if not completed_board:
                        progress(phase="track")
                    else:
                        progress(phase="verify", activity=f"{completed_board}_chest")
                    command = "close-map"
            elif stage == "seek" and (attempted_tool or tracking):
                if frame.scene == "map":
                    command = "close-marker-map"
                elif frame.tool == "trackable" and not tracking:
                    command = "track"
                elif frame.tool == "tracking":
                    tracking = True
                    command = "close-marker-map"
            elif stage in ("verify", "verify-jump") and before and frame.count and frame.count.confirms(before):
                after = frame.count
                return HuntResult(True, f"已开箱。{after.area}战利品 {before.opened}/{before.total} → {after.opened}/{after.total}。",
                                  before, after)

        if command in BOARD_ENTRANCES or command in ("open-chest", "enter-jump", "approach-jump", "move"):
            tool_search_until = None

        repeatable = command in ("move", "approach-jump", "advance-jump", "approach-jump-chest", "scroll-tool")
        action_key = (frame.scene, command) if command in ("teleport", "track", "use-tool") else (stage, frame.scene, command)
        if command and (repeatable or command == "select-tool" or action_key not in submitted):
            if command == "select-tool":
                tool_selection_attempts += 1
                retry_tool_at = clock() + 1.5
            if driver.act_chest(command):
                submitted.add(action_key)
                if not repeatable:
                    report(f"寻宝操作：{command}")
                if command == "open-bag":
                    progress(activity="inventory")
                if command == "use-tool":
                    attempted_tool = True
                    tool_search_until = None
                    progress(activity="marker")
                    report("已点击「气气狸狸」的使用按钮，等待读取游戏内标记")
                if command in BOARD_ENTRANCES:
                    deadline = clock() + 15
                if command == "teleport":
                    tracking = True
                    deadline = max(deadline, clock() + 30)
                if command == "open-chest":
                    stage = "verify"
                    reward_until = clock() + 5
                    deadline = clock() + 32
                    progress(phase="verify", activity="receipt")
                    report(f"已在交互键旁确认「{frame.prompt}」，等待地图计数回执")
                if command == "open-jump-chest":
                    stage = "verify-jump"
                    reward_until = clock() + 5
                    deadline = clock() + 12
                    progress(phase="verify", puzzle=BOARD_NAMES[completed_board] if completed_board == "chord"
                             else JUMP_PUZZLE, activity="receipt")
                    report(f"已在关内交互键旁确认「{frame.prompt}」，检查游戏奖励")
                if command in ("exit-jump", "open-map") and stage == "verify-jump":
                    deadline = clock() + 25
                if command == "claim-ticker":
                    stage = "verify-ticker"
                    deadline = clock() + 12
                    progress(phase="verify", activity="ticker_reward")
                last_frame = None
                sleep(.12 if command in ("open-chest", "open-jump-chest") else
                      2.2 if command in ("use-tool", "teleport") else .65)
                continue
            if command == "move" and not detour_tried and not completed_board:
                detour_tried = True
                if detour(frame):
                    deadline = clock() + 25
                    last_frame = None
                    continue
        sleep(.35)

    if stage == "verify-jump":
        return HuntResult(False, "已交互，未确认关内战利品奖励或同地图计数增加。请在游戏中核对。", before)
    if stage == "verify":
        return HuntResult(False, "已尝试开箱，未读到同地图的计数增加，已保留现场。", before)
    if stage == "verify-ticker":
        return HuntResult(False, "已尝试唤醒梦境迷钟，游戏奖励暂未确认。", before)
    if in_jump:
        if completed_board == "chord":
            return HuntResult(False, "已进入乐园变奏隐藏空间，尚未确认开启战利品。", before, manual_puzzle=CHORD_PUZZLE)
        return HuntResult(False, "二次元 JUMP 内未能确认下一步，请手动通过障碍后重新启动跑图寻宝。",
                          before, manual_puzzle=JUMP_PUZZLE)
    if completed_board == "jade":
        return HuntResult(False, "兆算玉璃已解开，尚未确认开箱。请在游戏中调查并跟随机巧鸟至奖励位置。", before)
    if completed_board == "compass":
        return HuntResult(False, "罗盘操作已结束，但未在附近确认能开启的战利品。请查看星槎入港位置。", before)
    if completed_board:
        return HuntResult(False, f"已完成「{BOARD_NAMES[completed_board]}」盘面，尚未确认开箱。请核对机关附近的战利品。", before)
    for board, name in BOARD_NAMES.items():
        if ("seek", "field", f"enter-{board}") in submitted:
            return HuntResult(False, f"未能进入或识别「{name}」盘面。请打开机关界面后重新启动跑图寻宝。",
                              before, manual_puzzle=name)
    if tool_search_until is not None:
        if tool_selection_attempts:
            return HuntResult(False, "已找到「气气狸狸」的图标，但未能确认道具选中且可使用。请在消耗品背包中核对。", before)
        return HuntResult(False, "未能在消耗品背包中确认可用的「气气狸狸」。请确认已获得道具，且背包筛选未隐藏它。", before)
    if before:
        return HuntResult(False, "未找到可确认的普通宝箱，或未能读到可行走的寻宝标记。", before)
    return HuntResult(False, "未能读取当前地图的战利品计数，请确认角色在可探索区域。")
