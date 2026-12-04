"""运行记录转为界面所需数据，无 Qt 依赖。"""

from dataclasses import dataclass
from datetime import datetime

from module.accounts.reasons import reason_text
from module.localization import tr
from module.overview.history import read_record
from module.overview.labels import trigger_label
from module.overview.plan import STEP_NAMES
from utils.tasks import TASK_NAMES


@dataclass(frozen=True)
class Step:
    id: str
    name: str
    status: str
    note: str = ""
    seconds: float = None


@dataclass(frozen=True)
class Ref:
    uid: str
    name: str
    color: int


@dataclass(frozen=True)
class Progress:
    uid: str
    name: str
    color: int
    status: str
    reason: str = ""
    run_id: str = ""


@dataclass(frozen=True)
class FieldRouteDisplay:
    heading: str
    detail: str = ""
    count: str = ""
    progress: tuple[int, int] | None = None
    steps: tuple[Step, ...] = ()


@dataclass(frozen=True)
class Run:
    id: str
    title: str
    status: str
    started_at: datetime
    seconds: float
    trigger_text: str = ""
    account: object = None
    accounts: tuple = ()
    steps: tuple = ()
    reason: str = ""
    screenshot: str = ""
    parent_id: str = ""
    field_route: FieldRouteDisplay | None = None


@dataclass(frozen=True)
class RunView:
    state: str = "idle"
    title: str = ""
    account: object = None
    accounts: tuple = ()
    account_index: int = 0
    seconds: float = None
    steps: tuple = ()
    can_pause: bool = False
    can_stop: bool = False
    can_skip: bool = False
    finish_text: str = ""
    finish_skipped: bool = False
    can_skip_finish: bool = False
    countdown: object = None
    last: object = None
    can_start: bool = True
    can_start_all: bool = False
    field_route: FieldRouteDisplay | None = None


@dataclass(frozen=True)
class Outcome:
    ok: bool
    text: str = ""


@dataclass(frozen=True)
class Item:
    id: str
    name: str
    enabled: bool
    chained: bool
    time: str
    detail: str
    account_text: str = ""
    account_problem: str = ""
    next: bool = False
    next_at: object = None


@dataclass(frozen=True)
class Slot:
    id: str
    time: str
    name: str
    next: bool = False
    past: bool = False

def account_ref(row, colors):
    if isinstance(row, dict) and row.get("uid"):
        uid = str(row["uid"])
        return Ref(uid, row.get("name") or uid, colors.get(uid, 0))
    return None


def account_progress(record, colors):
    result = []
    for row in (record.get("rotation") or {}).get("accounts", ()):
        ref = account_ref(row, colors)
        if ref:
            result.append(Progress(ref.uid, ref.name, ref.color, row.get("status", "waiting"),
                                   reason_text(row.get("reason"), row.get("error")), row.get("run_id") or ""))
    return tuple(result)


def detail_text(detail):
    if not isinstance(detail, dict) or not isinstance(detail.get("msgid"), str):
        return ""
    args = dict(detail.get("args") or {})
    if isinstance(args.get("name"), str):
        args["name"] = tr(args["name"])
    try:
        return tr(detail["msgid"]).format(**args)
    except (KeyError, ValueError, IndexError):
        return ""


def field_route_display(record, task, status):
    if task not in ("story-route", "chest-route"):
        return None
    data = record.get("field_route")
    if not isinstance(data, dict):
        return FieldRouteDisplay(tr("等待游戏画面")) if status == "running" else None
    route = _field_text(data, "route") or tr(task_name(task))
    message = _field_text(data, "message") or _field_text(record, "error")
    total, confirmed = data.get("total"), data.get("confirmed")
    if data.get("kind") == "hunt" or (data.get("kind") is None and task == "chest-route" and "before" in data):
        return _hunt_display(data, status, message)
    if type(total) is not int or not 1 <= total <= 80 or type(confirmed) is not int or not 0 <= confirmed <= total:
        return FieldRouteDisplay(route, _with_ai_advice(data, message, status))
    if not message and status == "running":
        message = _route_action(_field_text(data, "action"))
        if not message and (anchor := _field_text(data, "anchor")):
            message = tr("起点参考 · {place}").format(place=anchor)
    count = tr("已到达 {current} / {total} 个检查点").format(current=confirmed, total=total)
    return FieldRouteDisplay(route, _with_ai_advice(data, message, status), count, (confirmed, total))


def _field_text(data, key):
    value = data.get(key)
    return value if isinstance(value, str) else ""


def _route_action(action):
    return {
        "navigate": tr("打开任务导航"), "approach": tr("跟随任务标记"),
        "move": tr("移动至下一检查点"), "interact": tr("与任务目标交互"),
        "click": tr("操作当前界面"), "watch": tr("播放剧情"),
        "puzzle-key": tr("操作机关"), "drag": tr("拖动机关部件"), "wait": tr("等待机关反馈"),
    }.get(action, "")


def _hunt_display(data, status, message):
    is_ticker = data.get("puzzle") == "梦境迷钟"
    labels = (tr("确认地图"), tr("定位战利品"), tr("处理机关"), tr("核对奖励") if is_ticker else tr("核对开箱"))
    keys = ("locate", "track", "puzzle", "verify")
    phase = keys.index(data["phase"]) if data.get("phase") in keys else 0
    puzzle, manual, area, activity = (_field_text(data, key) for key in ("puzzle", "manual_puzzle", "area", "activity"))
    before, after, total = (data.get(key) for key in ("before", "after", "total"))
    opened = type(data.get("confirmed")) is int and data["confirmed"] == 1
    collected = status == "success" and not opened and type(total) is int and after == before == total
    verified_reward = status == "success" and data.get("receipt") == "ticker_reward"
    if opened or verified_reward:
        phase = 3
    if manual:
        phase = 2
    active = {"running": "running", "success": "success", "stopped": "interrupted", "aborted": "interrupted"}
    states = ["success" if index < phase else active.get(status, "failed") if index == phase else "pending"
              for index in range(len(labels))]
    if collected:
        states = ["success", "skipped", "skipped", "skipped"]
    if phase == 3 and not puzzle:
        states[2] = "skipped"
    if phase >= 2 and before is None:
        states[0] = "skipped"
        states[1] = "skipped"
    heading = tr("请手动完成机关 · {puzzle}").format(puzzle=manual) if manual else area or labels[phase]
    if not message:
        if phase == 1 and status == "running":
            message = {"inventory": tr("正在背包中寻找气气狸狸"), "marker": tr("等待游戏显示追踪标记"),
                       "compass_chest": tr("等待星槎战利品"),
                       "track": tr("跟随战利品标记")}.get(activity, "")
        elif puzzle and phase == 2:
            message = {"gate": tr("正在前往二次元 JUMP 入口"), "jump": tr("正在通过二次元 JUMP 障碍"),
                       "compass": tr("正在核对天轴和旋转联动"), "jade": tr("正在将兆算模块移入对应基座"),
                       "tablet": tr("正在移动拼片并核对轮廓"), "scapegoat": tr("正在核对替罪羊的落点"),
                       "jigsaw": tr("正在拼合并旋转碎片"), "ticker": tr("正在连接通往齿轮的路径"),
                       "chord": tr("正在查找已收录的乐谱"), "hex": tr("正在核对薄板和上层转动"),
                       "rotate": tr("正在查找颜料回收提示"), "tanuki": tr("正在核对狸猫挑战界面"),
                       "pyxis": tr("正在核对激发器提示")}.get(
                activity, puzzle)
        elif phase == 3 and status == "running" and not opened:
            board_receipt = tr("盘面已完成，等待战利品")
            message = {"compass_chest": tr("等待星槎战利品"), "jade_chest": tr("兆算玉璃已解开，等待机巧鸟战利品"),
                       "tablet_chest": board_receipt, "scapegoat_chest": board_receipt, "jigsaw_chest": board_receipt,
                       "ticker_chest": tr("等待唤醒梦境迷钟"), "ticker_reward": tr("等待游戏显示怪梦积木"),
                       "hex_chest": board_receipt, "pyxis_chest": board_receipt, "chord_chest": board_receipt,
                       "rotate_chest": board_receipt, "tanuki_chest": board_receipt}.get(
                activity, tr("已交互，等待战利品回执"))
        elif opened and data.get("receipt") == "jump_reward":
            message = tr("已确认关卡战利品奖励")
    count = ""
    if type(before) is int and type(total) is int and 0 <= before <= total:
        count = f"{before} / {total}"
        if type(after) is int and before < after <= total:
            count += f" → {after} / {total}"
        count = tr("地图战利品 · {count}").format(count=count)
    steps = tuple(Step(key, label, state, (manual or puzzle) if key == "puzzle" else "")
                  for key, label, state in zip(keys, labels, states))
    return FieldRouteDisplay(heading, _with_ai_advice(data, message, status), count, steps=steps)


def _with_ai_advice(data, message, run_status):
    status = _field_text(data, "ai_status")
    if not status:
        return message
    if run_status in ("stopped", "aborted", "interrupted") and status in ("waiting", "checking_move"):
        status = "cancelled"
    hint = {
        "waiting": tr("正在请云端 AI 分析卡关画面"),
        "cancelled": tr("已停止云端 AI 辅助"),
        "ready": tr("AI 路线建议"),
        "checking_move": tr("正在复核 AI 建议的移动"),
        "resumed": tr("已确认移动有效，继续寻宝"),
        "move_unverified": tr("移动未确认有效，请查看 AI 路线建议"),
        "timeout": tr("云端 AI 响应超时"),
        "configuration": tr("请核对寻宝 AI 的接口、模型和密钥"),
        "no_frame": tr("当前游戏画面无法提交给云端 AI"),
        "invalid": tr("云端 AI 返回了无法读取的路线"),
        "network": tr("无法连接云端 AI"),
    }.get(status)
    if hint is None and status.startswith("http_"):
        hint = tr("云端 AI 请求失败（{code}）").format(code=status.removeprefix("http_"))
    suggestions = data.get("ai_steps")
    steps = [f"{index}. {step}" for index, step in enumerate(suggestions[:4], 1)
             if isinstance(step, str) and step] if isinstance(suggestions, list) else []
    return "\n".join(filter(None, (message, hint, *steps)))


def run_steps(record, task, status, preview=()):
    from module.overview.labels import format_duration

    if task == "workflow" or task not in TASK_NAMES:
        return ()
    items = {s["id"]: s for s in record.get("steps") or () if isinstance(s, dict) and isinstance(s.get("id"), str)}
    current = record.get("current_step")
    keys = list(dict.fromkeys([*(record.get("plan") or preview), *items]))
    if current and current not in keys:
        keys.append(current)
    if not keys:
        if task in ("main", "routine") and not (record.get("retry_step") or record.get("page_task")):
            return ()
        keys = [record.get("retry_step") or task]
    single = record.get("page_task") or record.get("retry_step") or (task if task not in ("main", "routine") else None)
    if single:
        keys = [single]
    result = []
    for key in keys:
        item = items.get(key, {})
        state = item.get("status", "running" if current == key else "pending")
        if not item and (single or len(keys) == 1 and not current):
            state = status
        if state == "running" and status != "running":
            state = "interrupted"
        seconds = item.get("seconds")
        if not isinstance(seconds, (float, int)) or seconds < 0:
            seconds = None
        note = ""
        if state == "running":
            note = detail_text(record.get("detail"))
        elif state == "success":
            note = format_duration(seconds)
        elif state in ("failed", "skipped", "interrupted"):
            note = reason_text(item.get("reason"), item.get("error"))
        name = task_name(task, page=record.get("page_task"), step=key) if single else STEP_NAMES.get(key) or TASK_NAMES.get(key, key)
        result.append(Step(key, tr(name), state, note, seconds))
    return tuple(result)


def task_name(task, *, page=None, step=None):
    from module.task_catalog import BY_ID
    if page in BY_ID:
        return BY_ID[page].name
    return STEP_NAMES.get(step) or TASK_NAMES.get(step) or TASK_NAMES.get(task, task or "")


def history_entry(run_id, record, colors):
    info = read_record(run_id, record)
    accounts = account_progress(record, colors)
    status = info.status
    if accounts and status == "failed" and any(row.status in ("success", "partial") for row in accounts):
        status = "partial"
    trigger = {"gui": "manual", "non_interactive": "cli", "ai_assistant": "ai", "agent": "ai"}.get(info.trigger, info.trigger)
    reason = info.error or reason_text(record.get("reason"))
    if accounts and not reason:
        reason = "、".join(tr("{name}（{reason}）").format(name=row.name, reason=row.reason or tr("未完成"))
                          for row in accounts if row.status in ("failed", "partial", "timeout", "skipped"))
    if status == "aborted" and not reason:
        reason = tr("运行进程已退出")
    name = (record.get("display_name") or record.get("workflow") or
            tr(task_name(info.task, page=record.get("page_task"), step=record.get("retry_step"))))
    return Run(run_id, name, status, info.started_at, info.seconds, trigger_label(trigger),
               account_ref(record.get("account"), colors), accounts,
               () if accounts else run_steps(record, info.task, status), reason,
               record.get("screenshot") or "", record.get("parent_run_id") or "",
               field_route_display(record, info.task, status))


def preview_steps(task, config):
    from module.config.platform import get_control_backend, get_ui_profile
    from module.overview.plan import planned_steps
    if task not in ("main", "routine"):
        return ()
    try:
        return tuple(planned_steps(config, task, touch=get_ui_profile(config).name == "touch_720",
                                   backend=get_control_backend(config)))
    except (AttributeError, ValueError, TypeError, KeyError, OSError) as exc:
        import logging
        logging.getLogger("March7thAssistant").warning("无法预览步骤，将按运行记录更新：%s", exc)
        return ()
