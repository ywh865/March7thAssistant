"""PC 本地游戏的主线观影和宝箱路线执行入口。"""

from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from math import atan2, degrees
from pathlib import Path
import random
import time

import win32gui

from module.automation import auto
from module.automation.automation import screenshot_retry_timeout
from module.automation.screenshot import Screenshot
from module.config import cfg
from module.logger import log
from tasks import game
from tasks.field_chests import ChestCount, ChestFrame, is_tracking_teleport, parse_count, run_hunt
from tasks.field_route_vision import (
    PLAY_X, SPEED_X, TERRACE_PLAYER_X, TOOLBAR_Y, JumpGateApproach, JumpGateSteering, QuestSteering,
    academy_balance_frame, academy_open_threshold, academy_production_beam, academy_production_door_reading,
    academy_production_sill, academy_shaft_frame,
    academy_spring_frame, chest_reading, dialogue_buttons,
    GravityRampSteering, SideScrollSteering, TerraceBounceTracker, distance_label, downhill_jump_gate,
    FerryPromenadeSteering, at_ferry_station_stairs, close_exit_beacon, downhill_jump_start, ferry_corridor_floor,
    ferry_hall_floor, ferry_hall_reading, ferry_promenade_reading, ferry_station_stair_reading, ferry_ticket_marker,
    gravity_ramp_entrance, gravity_ramp_path, gravity_waypoint_reading,
    inventory_slot_centers, inventory_use_enabled, production_distance_text,
    anonymous_dialogue_prompt, fraction_label, interaction_row, jump_gate_prompt_row, jump_ghost_wall, jump_hud_difficulty,
    jump_landscape, jump_large_ghost, map_quest_pin, minimap_quest_reading, minimap_search_area,
    office_exit_orb, on_ferry_promenade, open_exit_threshold, phone_reply_row, quest_passage_reading,
    quest_reading, quest_vertical_pointer, restaurant_bar_exit, restaurant_doorway, restaurant_motion_clear,
    restaurant_motion_frame,
    restaurant_planter, restaurant_stair_beacon,
    restaurant_stair_side,
    restaurant_upstairs_exit, restaurant_window_ahead,
    side_scroll_chest,
    side_scroll_door, story_exit_gate, story_jump_gate, studio_console_marker, studio_floor_quest_marker,
    studio_desk_lane, studio_exit_corridor, studio_gravity_rings, studio_inverted_pipe, studio_jump_floor,
    studio_melody_reading, studio_screen_jump,
    studio_threshold, studio_treasure_orbit,
    STUDIO_WINDOW_BOTTOM, STUDIO_WINDOW_CENTER, studio_window_landing, studio_window_layout,
    STUDIO_MELODY_KEYS,
    SummitPlatformSteering,
    summit_platform_reading,
    terrace_air_wall, terrace_arc_base, terrace_arc_surface,
    terrace_deck_marker,
    terrace_deck_pickup,
    terrace_exit_wall, terrace_jump_base, terrace_jump_wall, terrace_orb_lift, terrace_orb_platform, terrace_orb_wall,
    terrace_portal, terrace_return_console, terrace_return_exit, terrace_return_takeoff, terrace_return_track,
    terrace_roof_channel, terrace_roof_pipe,
    terrace_spring_course,
    terrace_shaft_bounce_peak, terrace_shaft_crown, terrace_shaft_entry, terrace_shaft_fork, terrace_shaft_ice,
    terrace_shaft_platform, terrace_shaft_portal,
    terrace_spring_wall, terrace_upgrade_gate,
    terrace_upgrade_portal, terrace_window_order, tower_lobby_threshold, tower_office_cabin,
    tower_office_cabin_panel, tower_office_clear_side, tower_office_landing, tower_office_opening,
    TowerHallStairSteering, tower_hall_stair_reading, tower_hall_threshold,
    TERRACE_WINDOW_BOTTOM, TERRACE_WINDOW_TOP_LEFT, world_jump_gate,
)
from tasks.field_routes import (
    ACADEMY_BALANCE_SCENE, ACADEMY_JUMP_SCENE, ACADEMY_SHAFT_SCENE, Action, COURTYARD_PHONE_SCENE,
    FERRY_PHONE_SCENE, FIELD_REPORT_PHONE_SCENE,
    JADE_PEARL_PHONE_SCENE,
    Landmark, MARCH_PHONE_SCENE, RESTAURANT_XUZHAO_SCENE, SILVER_WOLF_PHONE_SCENE,
    STUDIO_CONTROL_SCENE, STUDIO_HOST_SCENE, STUDIO_JUMP_GATE_SCENE, STUDIO_JUMP_SCENE, STUDIO_PHONE_SCENE,
    TERRACE_RETURN_SCENE, TOWER_KENNETH_SCENE, TRAIN_RETURN_PHONE_SCENE,
    load_route, run_route,
)
from tasks.field_route_vision import (
    StreetBridgeSteering, StreetLaneSteering, street_bridge_reading, street_detour_side, street_lane_reading,
    street_stair_reading,
)
from utils.autoplot_config import Crop, Img, Threshold
from utils.game_key_templates import key_prompt_path
from utils.paths import data_dir, error_screenshots_dir
from utils.pause import pause_ctl


FIELD = Landmark("image", "./assets/images/screen/main.png", (0, 0.025, 0.067, 0.095), threshold=0.83)
TRACKED = Landmark("text", "前往任务目标", (0.036, 0.319, 0.12, 0.084), include=True)
CONTINUE = Landmark("image", Img.CONTINUE, Crop.DIALOG_CONTINUE, threshold=Threshold.CONTINUE_MATCH)
HIDE = Landmark("image", Img.HIDE, (0.929, 0.036, 0.038, 0.039), threshold=Threshold.HIDE_MATCH)
DIALOG_LOG = Landmark("image", Img.START[0], (0.025, 0.026, 0.093, 0.058), threshold=Threshold.START_MATCH)
TOWER_KENNETH_SPEAKER = Landmark("text", "肯尼斯", (.464, .738, .072, .046))
RESTAURANT_XUZHAO_SPEAKER = Landmark("text", "虚照", (.464, .738, .072, .046))
DIALOGUE_SPEAKERS = {TOWER_KENNETH_SCENE: TOWER_KENNETH_SPEAKER,
                     RESTAURANT_XUZHAO_SCENE: RESTAURANT_XUZHAO_SPEAKER}
OPTIONS = tuple(Landmark("image", image, (0.663, 0.405, 0.094, 0.406),
                         threshold=Threshold.DIALOG_OPTION_MATCH) for image in (Img.SELECT, Img.MESSAGE, Img.EXIT))
MEETING_CHOICE = Landmark("text", ("你说什么", "我可不是领航员"), (0.681, 0.54, 0.255, 0.20), include=True)
MEETING_SUBTITLE = Landmark("text", "维持车上秩序", (0.15, 0.79, 0.70, 0.056), include=True)
AUTO_BATTLE_OFF = Landmark("image", Img.NOT_AUTO, Crop.NOT_AUTO, threshold=Threshold.NOT_AUTO_MATCH)
PHONE_CLOSE = Landmark("image", Img.CLOSE_PHONE, Crop.CLOSE_PHONE, threshold=Threshold.CLOSE_PHONE_MATCH)
PHONE_FINISHED = Landmark("text", "对话结束", (.682, .762, .133, .071))
STORY_ITEM_TITLE = Landmark("text", "获得物品", (.445, .294, .110, .075))
STORY_ITEM_DISMISS = Landmark("image", "./assets/images/zh_CN/base/click_close.png",
                              (.423, .635, .154, .145), threshold=.80)
GROUP_PHONE_HEADER_CROP = (.588, .192, .22, .063)
PHONE_THREAD = Landmark("text", "星穹列车一家人", GROUP_PHONE_HEADER_CROP)
TRAIN_RETURN_MESSAGE = Landmark("text", ("列车已顺利返航", "正在连接信号"), (.655, .302, .234, .290), include=True)
SILVER_WOLF_PHONE_HEADER = Landmark("text", ("银狼、刃", "银狼,刃", "银狼刃"),
                                   GROUP_PHONE_HEADER_CROP, include=True)
SILVER_WOLF_PHONE_MESSAGE = Landmark("text", ("多谢你把事办成了", "启程时赠送你的那份礼", "已经耗尽了",
                                              "艾利欧本以为能拖得更久", "代价会是什么"),
                                    (.660, .292, .237, .316), include=True)
JADE_PEARL_PHONE_HEADER = Landmark("text", ("翡翠、真珠", "翡翠,真珠", "翡翠真珠"),
                                   GROUP_PHONE_HEADER_CROP, include=True)
JADE_PEARL_PHONE_MESSAGE = Landmark("text", "画界仪式已完成", (.660, .286, .237, .195), include=True)
FOLLOWUP_PHONE_THREADS = {
    SILVER_WOLF_PHONE_SCENE: (SILVER_WOLF_PHONE_HEADER, SILVER_WOLF_PHONE_MESSAGE),
    JADE_PEARL_PHONE_SCENE: (JADE_PEARL_PHONE_HEADER, JADE_PEARL_PHONE_MESSAGE),
}
GROUP_PHONE_THREADS = {TRAIN_RETURN_PHONE_SCENE: (PHONE_THREAD, TRAIN_RETURN_MESSAGE), **FOLLOWUP_PHONE_THREADS}
MARCH_PHONE_HEADER = Landmark("text", "三月七", (.592, .184, .060, .035))
MARCH_PHONE_MESSAGE = Landmark("text", ("大事不妙", "被包围", "扰乱治安"), (.655, .290, .239, .342), include=True)
STUDIO_PHONE_MESSAGE = Landmark("text", ("在田松口了", "愿意投", "告诉虚照老师"),
                               (.635, .296, .256, .428), include=True)
PHONE_REPLY_ROWS = (Crop.PHONE_MSG, (1146 / 1920, 759 / 1080, 610 / 1920, 51 / 1080))
COURTYARD_PHONE_HEADER = Landmark("text", "朽叶", (.588, .195, .102, .052))
COURTYARD_PHONE_MESSAGE = Landmark("text", "生命科学研究院", (.657, .411, .234, .136), include=True)
STUDIO_CONTROLS = ("切换至《走近星穹》演播厅",)
STUDIO_HOSTS = ("吉米仔",)
OTHER_STUDIOS = ("星际和平播报", "栋笃笑", "拍卖会")
STUDIO_KEY = Landmark("prompt", "interact", (.535, .266, .072, .489), threshold=.89)
STUDIO_PROMPT_CROP = (.617, .265, .227, .502)
STUDIO_SET_PROMPTS = ("《走近星穹》演播厅", "走近星穹演播厅")
STUDIO_MAX_STEPS = 8
STUDIO_MAX_TURNS = 5
FERRY_PHONE_HEADER_CROP = (.590, .185, .346, .064)
FERRY_PHONE_HEADER = Landmark("text", "狸狸周刊", FERRY_PHONE_HEADER_CROP, include=True)
FERRY_PHONE_MOTTO = Landmark("text", "重新伟大", FERRY_PHONE_HEADER_CROP, include=True)
FERRY_PHONE_REPLY = Landmark("text", "去指针塔的新办公室吧", (.596, .705, .318, .043))
FIELD_REPORT_LINK = Landmark("text", "倒悬餐厅的位置", (.665, .52, .245, .31), include=True)
FIELD_REPORT_TAIL = Landmark("text", "赶来和我会面", (.662, .55, .24, .282), include=True)
CHOICE_DELAY = 1.3
STORY_KEY_RECEIPT_DELAY = 1.4
PROMPT_CROP = (.565, .44, .265, .30)
GATE_PROMPT_CROP = (.565, .438, .30, .31)
DISTANCE_LABEL_CROP = (.151, .10, .698, .765)
DISTANCE_SCAN_INTERVAL = 2.0
INTERACT_KEY = Landmark("prompt", "interact", (.514, .438, .145, .265), threshold=.89)
FERRY_TICKET_CLERK = "星际和平公司员工"
WORLD_NAME = (.025, .008, .20, .042)
STORY_TRACKER = (.035, .248, .240, .105)
STORY_TRACKER_AREA = (.022, .008, .11, .041)
STORY_TRACKER_ROWS = ((75, 316, 31, 410), (75, 278, 34, 410))
STORY_HUD = Landmark("text", "剧情", (.923, .305, .035, .042))
NAVIGATION = Landmark("text", "导航", (.05, .032, .055, .03))
STAR_MAP = Landmark("text", "星轨航图", (.808, .12, .146, .053))
SPACE_ANCHOR_ICONS = tuple(f"./assets/images/share/power/space_anchor/SpaceAnchor{i}.png" for i in (1, 2))
MAP_AREAS = (.767, .185, .197, .768)
LOOT_COUNT = (.122, .126, .065, .046)
BAG = Landmark("text", "背包", (.046, .031, .066, .033))
CONSUMABLES = Landmark("text", "消耗品", (.05, .058, .10, .052))
CONSUMABLES_FILTER = Landmark("image", "./assets/images/share/synthesis/filter.png",
                              (.057, .879, .055, .077), threshold=.90)
CONSUMABLES_FILTER_TITLE = Landmark("text", "筛选规则", (.203, .223, .088, .048))
CONSUMABLES_FILTER_CONFIRM = Landmark("text", "确认", (.597, .725, .052, .052))
TOOL_CATEGORIES = (
    ("filter-gadgets", Landmark("text", "小道具", (.279, .519, .052, .049)), .540),
    ("filter-special", Landmark("text", "特殊类消耗品", (.273, .398, .105, .047)), .420),
)
TREASURE_TOOL = "气气狸狸"
ACADEMY_TREASURE_TOOL = "感应力学探测棒"
TOOL_DETAIL_NAME = (.714, .104, .249, .080)
USE_TOOL = Landmark("text", "使用", (.749, .868, .22, .091))
TREASURE_DETAIL = Landmark("text", "战利品", (.766, .134, .14, .056))
TRACK_TREASURE = Landmark("text", "开始追踪", (.787, .867, .152, .066))
STOP_TRACK_TREASURE = Landmark("text", ("停止追踪", "取消追踪"), (.787, .867, .152, .066))
TRACKING_CONFIRM = Landmark("text", "确认", (.586, .601, .065, .045))
TRACKING_BODY = (.388, .462, .225, .057)
TREASURE_PROMPTS = ("普通战利品", "普通的战利品", "丰厚战利品", "丰厚的战利品", "贵重战利品", "贵重的战利品")
JUMP_TREASURE_AREA = "寂灭空飨妖都"
JUMP_GATE_PROMPTS = ("二次元JUMP", "二次元 JUMP", "进入二次元")
JUMP_TITLE = Landmark("text", "次元JUMP", (.029, .004, .156, .045), include=True)
JUMP_BUTTON = Landmark("text", "跳跃", (.853, .755, .087, .067))
JUMP_ARROW_BUTTON = Landmark("text", "射箭", (.757, .818, .080, .075))
ACADEMY_JUMP_OBJECTIVE = Landmark("text", "安抚园区里的尘灵", (.035, .145, .183, .051), include=True)
ACADEMY_ASSEMBLY_TITLE = Landmark("text", "打造超级幻造赛车", (.035, .105, .219, .047), include=True)
ACADEMY_ASSEMBLY_OBJECTIVE = Landmark("text", "压制危险的不明原料", (.035, .142, .207, .045), include=True)
ACADEMY_COURSE_SCENES = (ACADEMY_SHAFT_SCENE, ACADEMY_BALANCE_SCENE, ACADEMY_JUMP_SCENE)
TERRACE_DASH_BUTTON = Landmark("text", "冲刺", (.759, .821, .086, .065))
STUDIO_ESCAPE_TRACKER = Landmark("text", "逃出演播厅", (.034, .138, .121, .044), include=True)
STUDIO_MUSIC_BUTTON = Landmark("text", "奇异乐章", (.678, .929, .057, .040))
STUDIO_MUSIC_CLUE = Landmark("text", ("叽米给的第", "拿出第二个密"), (.239, .290, .133, .077), include=True)
STUDIO_MUSIC_CODE = Landmark("text", "密码是", (.471, .084, .054, .042), include=True)
STUDIO_SECOND_MUSIC_CODE = Landmark("text", "这回能行吗", (.537, .080, .111, .057), include=True)
JUMP_HUD = frozenset((JUMP_TITLE, JUMP_BUTTON, JUMP_ARROW_BUTTON))
JUMP_EXIT_PROMPTS = ("离开二次元", "退出二次元", "返回三次元", "离开", "出去")
TERRACE_PORTAL_PROMPTS = ("传送",)
TERRACE_RETURN_CONSOLE_PROMPT = ("进入视窗操作",)
TERRACE_RETURN_TREASURE_PROMPT = ("普通战利品", "普通的战利品")
TERRACE_RETURN_EXIT_PROMPT = JUMP_EXIT_PROMPTS + TERRACE_PORTAL_PROMPTS
TERRACE_RETURN_OBJECTIVE = Landmark("text", "离开酒店露台", (.028, .132, .15, .044), include=True)
TERRACE_WINDOW_INSTRUCTION = Landmark("text", "拖拽窗体以交换视窗", (.34, .86, .33, .061), include=True)
TERRACE_WINDOW_BACK = Landmark("text", "返回", (.879, .887, .084, .045))
JUMP_PHONE_EXIT = Landmark("text", "离开二次元", (.06, .876, .078, .049))
JUMP_PHONE_LEVEL = Landmark("text", "开拓等级", (.665, .207, .107, .066), include=True)
JUMP_PHONE = frozenset((JUMP_PHONE_EXIT, JUMP_PHONE_LEVEL))
CHEST_REWARD_SIDE = (.015, .302, .225, .506)
CHEST_REWARD_POPUP = (.335, .085, .33, .53)


@dataclass
class FerryDoorProgress:
    hall_hits: int = 0
    open_hits: int = 0
    open_walks: int = 0
    aligned_distance: int | None = None
    used_probe: bool = False
    passed: bool = False
    connector: StreetBridgeSteering = field(default_factory=StreetBridgeSteering)
    promenade: FerryPromenadeSteering = field(default_factory=FerryPromenadeSteering)
    stair_sample: tuple[tuple[float, float], int] | None = None
    stair_advance: tuple[tuple[float, float], int] | None = None
    stair_moves: int = 0
    stair_stalls: int = 0
    counter_sample: tuple[float, float] | None = None
    counter_moves: int = 0
    counter_advances: int = 0

    def forget_frame(self):
        self.hall_hits = self.open_hits = 0
        self.aligned_distance = None
        self.stair_sample = self.stair_advance = None
        self.counter_sample = None
        self.connector.forget_frame()
        self.promenade.forget_frame()


@dataclass
class TowerOfficeProgress:
    opening: tuple[int, int, int] | None = None
    moves: int = 0
    boarded_at: float | None = None
    cabin_hits: int = 0
    inside: bool = False
    prompt: str | None = None
    lift_started: float | None = None
    lift_attempts: int = 0
    at_office_floor: bool = False
    exit_attempts: int = 0
    exit_until: float = 0.0
    exit_clear_hits: int = 0
    exited: bool = False
    landing_frame: tuple[int, int] | None = None
    landing_move: tuple[int, int] | None = None
    landing_steps: int = 0
    landing_stalls: int = 0
    landing_passed: bool = False

    def forget_frame(self):
        self.opening = self.prompt = self.landing_frame = None
        self.cabin_hits = self.exit_clear_hits = 0


class WindowsRouteDriver:
    def __init__(self, controller):
        self.controller = controller
        self.frame = None
        self.matches = {}
        self.ocr_by_crop = {}
        self.tracker_text_by_row = {}
        self.gate_rows = {}
        self.office_waypoint = self.office_last_move = None
        self.office_moves = self.office_missing = 0
        self.studio_jump_floor = self.studio_jump_last_walk = None
        self.studio_jump_walks = 0
        self.studio_jump_launches = 0
        self.academy_jump_launches = 0
        self.academy_jump_retry_at = 0.0
        self.academy_deck_sample = None
        self.academy_deck_move = None
        self.academy_deck_walks = 0
        self.academy_balance_move = None
        self.academy_balance_sample = None
        self.academy_balance_attempts = 0
        self.academy_balance_stalls = 0
        self.academy_balance_reading = None
        self.academy_spring_reading = self.academy_shaft_reading = None
        self.academy_shaft_sample = self.academy_shaft_move = None
        self.academy_shaft_attempts = self.academy_shaft_stalls = 0
        self.academy_shaft_boardings = self.academy_shaft_alignments = 0
        self.academy_shaft_launches = 0
        self.academy_shaft_roof_hops = 0
        self.academy_shaft_switch_jumps = self.academy_shaft_exit_jumps = 0
        self.academy_shaft_retry_at = 0.0
        self.academy_exit_sent = False
        self.studio_ring_sample = None
        self.studio_ring_last_dash = None
        self.studio_screen_frame = None
        self.studio_screen_sample = None
        self.studio_screen_input = None
        self.studio_screen_seen = False
        self.studio_screen_blue_landed = False
        self.studio_screen_portal_sent = False
        self.studio_screen_portal_contact = None
        self.studio_screen_retries = 0
        self.studio_screen_settle_until = 0.0
        self.studio_corridor_frame = self.studio_corridor_sample = self.studio_corridor_move = None
        self.studio_corridor_walks = self.studio_corridor_stalls = 0
        self.studio_corridor_contact = None
        self.studio_corridor_chest_sent = self.studio_corridor_chest_open = False
        self.studio_desk_frame = self.studio_desk_sample = self.studio_desk_move = None
        self.studio_desk_walks = self.studio_desk_stalls = 0
        self.studio_desk_wall_dashes = 0
        self.studio_desk_settle_until = 0.0
        self.studio_pipe_frame = self.studio_pipe_sample = self.studio_pipe_motion = None
        self.studio_pipe_landing_seen = False
        self.studio_pipe_moves = 0
        self.studio_pipe_jumped = False
        self.studio_pipe_entry_gap = None
        self.studio_pipe_entry_attempts = 0
        self.studio_pipe_chest_contact = None
        self.studio_pipe_chest_sent = False
        self.studio_pipe_approach_gap = None
        self.studio_pipe_chest_approaches = 0
        self.studio_pipe_settle_until = 0.0
        self.studio_window_sample = self.studio_window_last_walk = None
        self.studio_window_contact = None
        self.studio_window_entered = False
        self.studio_window_walks = 0
        self.studio_window_frame = self.studio_window_layout_frame = self.studio_window_layout_sample = None
        self.studio_window_dragged = self.studio_window_saved = False
        self.studio_window_takeoff = None
        self.studio_window_jumps = 0
        self.studio_treasure_frame = self.studio_treasure_sample = self.studio_treasure_movement = None
        self.studio_treasure_contact = None
        self.studio_treasure_sent = False
        self.studio_treasure_moves = 0
        self.studio_orbit_transfer_angle = None
        self.studio_orbit_transfer_moves = 0
        self.studio_orbit_transfer_attempts = 0
        self.studio_orbit_transfer_until = 0.0
        self.studio_window_wheel_angle = None
        self.studio_window_wheel_moves = 0
        self.studio_window_wheel_seen = False
        self.studio_window_exit_attempts = 0
        self.studio_window_exit_until = 0.0
        self._reset_studio_melody()
        self.studio_melody_frame = None
        self.movie_pending = None
        self.movie_acted = set()
        self.movie_phone_header = None
        self.movie_present = None
        self.movie_observation = None
        self.movie_option_key = None
        self.story_reward_frame = None
        self.story_reward_clicked = False
        self.field_report_scrolls = 0
        self.battle_toggled = False
        self.capture_status = "尚未获取画面"
        self.steering = None
        self.steer_action = None
        self.street_bridge_steering = StreetBridgeSteering()
        self.street_lane_steering = StreetLaneSteering()
        self.street_stair_pending = None
        self.street_stair_steps = 0
        self.action_status = ""
        self._steer_probe = 0
        self.route_capture_seconds = 0.0
        self.route_check_seconds = 0.0
        self.route_last_input_at = None
        self.last_distance_scan_at = None
        self.pitch_hint = None
        self.pitch_moves = 0
        self.exit_marker_pending = None
        self.close_exit_missing = 0
        self.exit_threshold_sample = None
        self.exit_threshold_walks = 0
        self.production_door_sample = self.production_door_last_walk = None
        self.production_door_turns = self.production_door_stalls = 0
        self.production_sill_sample = None
        self.production_lane_sample = self.production_lane_last_walk = None
        self.production_lane_stalls = self.production_lane_turns = 0
        self.production_sill_steps = 0
        self.tower_office = TowerOfficeProgress()
        self.tower_hall_stairs = TowerHallStairSteering()
        self.ferry_door = FerryDoorProgress()
        self.passage_arrow_sample = None
        self.passage_floor_hint = None
        self.passage_planter_sample = None
        self.passage_door_sample = None
        self.passage_door_lock = None
        self.passage_door_misses = 0
        self.passage_stair_sample = None
        self.passage_uphill_sample = None
        self.passage_stair_side_sample = None
        self.passage_last_descent = None
        self.passage_descent_frame = None
        self.passage_descent_stalls = 0
        self.passage_descent_corrections = 0
        self.passage_stair_carry = 0
        self.passage_near_moves = 0
        self.passage_missing_frames = 0
        self.passage_downstairs_until = 0.0
        self.passage_downstairs_direction = 0
        self.passage_downstairs_scans = 0
        self.passage_bar_sample = None
        self.passage_bar_walks = 0
        self.exit_map_pending = None
        self.exit_gate_pending = None
        self.gravity_steering = GravityRampSteering()
        self.gravity_waypoint = None
        self.gravity_waypoint_moves = 0
        self.gravity_waypoint_scans = 0
        self.gravity_waypoint_last_walk = None
        self.gravity_entrance = None
        self.gravity_entrance_last_walk = None
        self.gravity_entrance_last_input = None
        self.gravity_entrance_missing = 0
        self.gravity_entrance_recoveries = 0
        self.gravity_entrance_orbit_side = None
        self.gravity_entrance_stalls = 0
        self.gravity_floor_marker = None
        self.search_area_steering = None
        self.search_area_pending = None
        self.terrace_return_steps = 0
        self.terrace_return_prompt = ()
        self.terrace_return_pending_prompt = None
        self.terrace_return_sent = set()
        self.terrace_return_window_pending = None
        self.terrace_return_window_dragged = False
        self.terrace_return_window_saved = False
        self.terrace_return_takeoff_pending = None
        self.terrace_return_distance_before_walk = None
        self.terrace_return_aligns = 0
        self.terrace_return_launches = 0
        self.terrace_return_exit_pending = None
        self.terrace_return_exit_pipe = None
        self.terrace_return_exit_last_distance = None
        self.terrace_return_exit_walks = 0
        self.spoken_to = set()
        self.scrolled_to = set()
        self.interaction_pending = None
        self.interaction_arrival_sample = None
        self.lift_arrival_seen = False
        self.interaction_arrived = False
        self.summit_platform = SummitPlatformSteering()
        self.transfer_stage = ""
        self.transfer_pending = None
        self.studio_console_sample = None
        self.studio_console_moves = 0
        self.studio_console_turns = 0
        self.studio_console_backed_off = False
        self.studio_console_last_input = None
        self.terrace_walks = 0
        self.terrace_dashes = 0
        self.terrace_dash_wall = None
        self.terrace_base = None
        self.terrace_leaps = 0
        self.terrace_spring_actions = 0
        self.terrace_spring_attempt = None
        self.terrace_spring_started = False
        self.terrace_spring_dashes = 0
        self.terrace_wall_jumps = 0
        self.terrace_roof_dashes = 0
        self.terrace_arc_attempts = 0
        self.terrace_arc_steps = 0
        self.terrace_exit_approaches = 0
        self.terrace_exit_edge = None
        self.terrace_exit_jumps = 0
        self.terrace_orb_moves = 0
        self.terrace_orb_last = None
        self.terrace_orb_wall_pending = None
        self.terrace_orb_wall_attempt = None
        self.terrace_orb_wall_dashes = 0
        self.terrace_lift_walks = 0
        self.terrace_lift_launches = 0
        self.terrace_portal_pending = None
        self.terrace_portal_stalls = None
        self.terrace_portal_walks = 0
        self.terrace_portal_interacted = False
        self.terrace_deck_pending = None
        self.terrace_deck_last = None
        self.terrace_deck_moves = 0
        self.terrace_pickup_pending = None
        self.terrace_pickup_last = None
        self.terrace_pickup_walks = 0
        self.terrace_pickup_jumps = 0
        self.terrace_upgrade_pending = None
        self.terrace_upgrade_aligns = 0
        self.terrace_upgrade_dashes = 0
        self.terrace_upgrade_portal_pending = None
        self.terrace_upgrade_portal_interacted = False
        self.terrace_shaft_pending = None
        self.terrace_shaft_aligns = 0
        self.terrace_shaft_launches = 0
        self.terrace_shaft_platform_pending = None
        self.terrace_shaft_platform_aligns = 0
        self.terrace_shaft_platform_launches = 0
        self.terrace_shaft_boost_aligns = 0
        self.terrace_shaft_boost_launches = 0
        self.terrace_shaft_fork_pending = None
        self.terrace_shaft_fork_launches = 0
        self.terrace_shaft_crown_pending = None
        self.terrace_shaft_crown_launches = set()
        self.terrace_shaft_ice_pending = None
        self.terrace_shaft_ice_aligns = 0
        self.terrace_shaft_ice_launches = 0
        self.terrace_shaft_portal_pending = None
        self.terrace_shaft_portal_interacted = False
        self.terrace_roof_pipe_pending = None
        self.terrace_roof_pipe_attempt = None
        self.terrace_roof_pipe_moves = 0
        self.terrace_roof_exit_attempts = 0
        self.terrace_roof_exit_retry_at = 0.0
        self.terrace_bounce_approaches = 0
        self.terrace_spring_returns = 0
        self.terrace_return_probe = None

    def _has_focus(self):
        handle = self.controller.get_window_handle()
        return bool(handle and handle == win32gui.GetForegroundWindow())

    @contextmanager
    def _crop(self, crop):
        image, bounds, scale = self.frame
        x, y, w, h = crop
        width, height = image.size
        left, top = int(width * x), int(height * y)
        right, bottom = min(width, int(width * (x + w))), min(height, int(height * (y + h)))
        original = auto.screenshot, auto.screenshot_pos, auto.screenshot_scale_factor
        auto.screenshot = image.crop((left, top, right, bottom))
        auto.screenshot_pos = (
            bounds[0] + int(left / scale), bounds[1] + int(top / scale), right - left, bottom - top,
        )
        auto.screenshot_scale_factor = scale
        try:
            yield
        finally:
            auto.screenshot, auto.screenshot_pos, auto.screenshot_scale_factor = original

    def _labels(self, crop, minimum=.73, *, recognition_only=False):
        previous = auto.ocr_result
        try:
            with self._crop(crop):
                auto.perform_ocr(recognition_only=recognition_only)
                return [text.strip() for _, (text, confidence) in auto.ocr_result
                        if confidence >= minimum and text.strip()]
        finally:
            auto.ocr_result = previous

    def _match(self, landmark):
        if landmark not in self.matches:
            if self.frame is None:
                return None
            if landmark == TERRACE_RETURN_SCENE:
                in_course = all(self._match(mark) for mark in (JUMP_TITLE, TERRACE_RETURN_OBJECTIVE, JUMP_BUTTON))
                at_windows = (not in_course and self._terrace_return_board()
                              and terrace_window_order(self.frame[0]) is not None)
                self.matches[landmark] = (self._relative_box(0, 0, 1, 1)
                                          if in_course or at_windows else None)
                return self.matches[landmark]
            if landmark == FIELD_REPORT_PHONE_SCENE:
                link = self._match(FIELD_REPORT_LINK)
                self.matches[landmark] = link if link and self._match(PHONE_CLOSE) else None
                return self.matches[landmark]
            if landmark in ACADEMY_COURSE_SCENES:
                scene = self._academy_scene()
                self.matches[landmark] = self._match(JUMP_TITLE) if landmark == scene else None
                return self.matches[landmark]
            if landmark == MARCH_PHONE_SCENE:
                header = self._match(MARCH_PHONE_HEADER)
                self.matches[landmark] = header if header and self._match(MARCH_PHONE_MESSAGE) else None
                return self.matches[landmark]
            if landmark == STUDIO_PHONE_SCENE:
                header = self._match(MARCH_PHONE_HEADER)
                self.matches[landmark] = header if header and self._match(STUDIO_PHONE_MESSAGE) else None
                return self.matches[landmark]
            if landmark == COURTYARD_PHONE_SCENE:
                match = None
                if phone_reply_row(self.frame[0], Crop.PHONE_MSG):
                    header = self._match(COURTYARD_PHONE_HEADER)
                    if header and self._match(COURTYARD_PHONE_MESSAGE):
                        match = header
                self.matches[landmark] = match
                return match
            if landmark in GROUP_PHONE_THREADS:
                match = None
                if any(phone_reply_row(self.frame[0], crop) for crop in PHONE_REPLY_ROWS):
                    title, message = GROUP_PHONE_THREADS[landmark]
                    if (title_box := self._match(title)) and self._match(message):
                        match = title_box
                self.matches[landmark] = match
                return match
            if landmark in DIALOGUE_SPEAKERS:
                dialog = self._match(HIDE) or self._match(DIALOG_LOG)
                self.matches[landmark] = self._match(DIALOGUE_SPEAKERS[landmark]) if dialog else None
                return self.matches[landmark]
            if landmark == STUDIO_CONTROL_SCENE:
                field = self._match(FIELD)
                tracking_console = self.steer_action is not None and self.steer_action.interact_with == STUDIO_CONTROLS
                if field and not tracking_console:
                    tracking_console = bool(studio_console_marker(
                        self.frame[0], lambda point: self._read_marker_distance(point, passage=True)))
                    if not tracking_console:
                        tracking_console = self._studio_interaction_row() is not None
                self.matches[landmark] = field if tracking_console else None
                return self.matches[landmark]
            if landmark == STUDIO_HOST_SCENE:
                field = self._match(FIELD)
                tracking_host = self.steer_action is not None and self.steer_action.interact_with == STUDIO_HOSTS
                if field and not tracking_host:
                    tracking_host = (self._studio_ready_at_console()
                                     or bool(self._nearby_interaction(STUDIO_HOSTS + STUDIO_SET_PROMPTS, exact=True))
                                     or bool(self._anonymous_quest_contact()))
                self.matches[landmark] = field if tracking_host else None
                return self.matches[landmark]
            if landmark == FERRY_PHONE_SCENE:
                header = self._match(FERRY_PHONE_HEADER)
                self.matches[landmark] = header if header and self._match(FERRY_PHONE_MOTTO) else None
                return self.matches[landmark]
            if landmark == STUDIO_JUMP_GATE_SCENE:
                self.matches[landmark] = (self._match(INTERACT_KEY)
                                          if self._gate_interaction_row(2) is not None else None)
                return self.matches[landmark]
            if landmark == STUDIO_JUMP_SCENE:
                self.studio_screen_frame = None
                self.studio_corridor_frame = None
                self.studio_desk_frame = None
                self.studio_pipe_frame = studio_inverted_pipe(self.frame[0])
                if self.studio_pipe_frame is not None and self._read_tracker_row(
                        STUDIO_ESCAPE_TRACKER, 73, 157, 32, width=136):
                    self.matches[landmark] = self._relative_box(73 / 1920, 157 / 1080, 136 / 1920, 32 / 1080)
                    return self.matches[landmark]
                self.studio_pipe_frame = None
                self.studio_window_layout_frame = studio_window_layout(self.frame[0])
                if self.studio_window_layout_frame is not None and self._terrace_return_board():
                    self.matches[landmark] = self._match(TERRACE_WINDOW_BACK)
                    return self.matches[landmark]
                self.studio_window_layout_frame = None
                self.studio_window_frame = studio_window_landing(self.frame[0])
                self.studio_treasure_frame = (studio_treasure_orbit(self.frame[0])
                                              if self.studio_window_frame is None else None)
                if (self.studio_window_frame is not None or self.studio_treasure_frame is not None) and self._read_tracker_row(
                        STUDIO_ESCAPE_TRACKER, 73, 157, 32, width=136):
                    self.matches[landmark] = self._relative_box(73 / 1920, 157 / 1080, 136 / 1920, 32 / 1080)
                    return self.matches[landmark]
                self.studio_melody_frame = studio_melody_reading(self.frame[0])
                if self.studio_melody_frame is not None and (self.studio_music_played or self._match(STUDIO_MUSIC_CLUE)
                        or (self.studio_melody_frame and (self._match(STUDIO_MUSIC_CODE)
                            or self._match(STUDIO_SECOND_MUSIC_CODE)))):
                    self.matches[landmark] = self._relative_box(.39, .332, .21, .366)
                else:
                    self.studio_screen_frame = studio_screen_jump(self.frame[0])
                    if self.studio_screen_frame is None:
                        self.studio_corridor_frame = studio_exit_corridor(self.frame[0])
                    if self.studio_screen_frame is None and self.studio_corridor_frame is None:
                        self.studio_desk_frame = studio_desk_lane(self.frame[0])
                    if any(sample is not None for sample in (self.studio_screen_frame, self.studio_corridor_frame,
                            self.studio_desk_frame)) and self._read_tracker_row(
                            STUDIO_ESCAPE_TRACKER, 73, 157, 32, width=136):
                        self.matches[landmark] = self._relative_box(73 / 1920, 157 / 1080, 136 / 1920, 32 / 1080)
                        return self.matches[landmark]
                    self.matches[landmark] = (self._match(JUMP_TITLE) if all(self._match(mark) for mark in
                        (STUDIO_ESCAPE_TRACKER, JUMP_BUTTON, TERRACE_DASH_BUTTON)) else None)
                return self.matches[landmark]
            if landmark.kind == "map_pin":
                self.matches[landmark] = self._map_pin(landmark) if self._match(NAVIGATION) else None
                return self.matches[landmark]
            width, height = self.frame[0].size
            if landmark.crop[2] * width < 2 or landmark.crop[3] * height < 2:
                return None
            with self._crop(landmark.crop):
                if landmark.kind in ("image", "prompt"):
                    target = landmark.target
                    if landmark.kind == "prompt":
                        key = cfg.get_game_hotkey("hotkey_interact", "f")
                        target = "./assets/images/share/base/F.png" if key == "f" else key_prompt_path(key)
                    match = (auto.find_element(target, "image", landmark.threshold, take_screenshot=False)
                             if target else None)
                else:
                    if landmark.crop not in self.ocr_by_crop:
                        if landmark.kind == "fraction" and auto.screenshot.height < 36:
                            capture = auto.screenshot
                            try:
                                auto.screenshot = capture.resize((capture.width * 3, capture.height * 3))
                                auto.perform_ocr()
                            finally:
                                auto.screenshot = capture
                        else:
                            auto.perform_ocr()
                        self.ocr_by_crop[landmark.crop] = auto.ocr_result
                    auto.ocr_result = self.ocr_by_crop[landmark.crop]
                    if landmark.kind == "fraction":
                        match = next((box for box, (text, score) in auto.ocr_result
                                      if score >= .70 and fraction_label(text, landmark.target)), None)
                    else:
                        match = auto.find_element(landmark.target, "text", include=landmark.include,
                                                  take_screenshot=False, need_ocr=False)
            if not match and landmark.kind == "text" and landmark.crop == STORY_TRACKER and self._match(FIELD):
                # Text detection can split a quest objective into two boxes at a comma.
                rows = STORY_TRACKER_ROWS
                studio_rows = {"艺术的共谋": (75, 278, 34, 330), "走近星穹": (75, 316, 30, 300)}
                if isinstance(landmark.target, str) and (row := studio_rows.get(landmark.target)):
                    # Keep the narrower read for the gold hologram at the studio.
                    rows = (row, *rows)
                for left, top, height, width in rows:
                    if self._read_tracker_row(landmark, left, top, height, full_row=True, width=width):
                        match = self._relative_box(left / 1920, top / 1080, width / 1920, height / 1080)
                        break
            self.matches[landmark] = match
        return self.matches[landmark]

    def _map_pin(self, landmark):
        x, y, width, height = landmark.crop
        with self._crop(landmark.crop):
            if landmark.target == "anchor":
                for icon in SPACE_ANCHOR_ICONS:
                    if match := auto.find_element(icon, "image", .84, take_screenshot=False):
                        return match
                return None
            patch = auto.screenshot.resize((round(1920 * width), round(1080 * height)))
            pin = map_quest_pin(patch)
        if pin is None:
            return None
        return self._relative_box(x + (pin[0] - 7) / 1920, y + (pin[1] - 7) / 1080, 14 / 1920, 14 / 1080)

    def _forget_approach_frame(self):
        self.pitch_hint = None
        self.office_waypoint = self.office_last_move = None
        self.interaction_pending = self.exit_marker_pending = self.exit_gate_pending = None
        self.interaction_arrival_sample = None
        self.lift_arrival_seen = False
        self.studio_console_sample = None
        self.studio_jump_floor = self.studio_ring_sample = self.studio_screen_sample = None
        self.studio_corridor_sample = self.studio_corridor_contact = None
        self.studio_desk_sample = None
        self.studio_pipe_sample = None
        self.studio_music_ready = self.studio_music_clue_seen = False
        self.studio_screen_portal_contact = None
        self.studio_window_sample = self.studio_window_contact = None
        self.studio_window_layout_sample = None
        self.studio_treasure_sample = self.studio_treasure_contact = None
        self.academy_deck_sample = self.academy_balance_sample = self.academy_shaft_sample = None
        self.studio_music_notes = None
        self.summit_platform.forget_frame()
        self.transfer_pending = None
        self.close_exit_missing = 0
        self.ferry_door.forget_frame()
        self.exit_threshold_sample = None
        self.production_door_sample = self.production_door_last_walk = None
        self.production_door_turns = self.production_door_stalls = 0
        self.production_sill_sample = None
        self.production_lane_sample = self.production_lane_last_walk = None
        self.production_lane_stalls = self.production_lane_turns = 0
        self.tower_office.forget_frame()
        self.tower_hall_stairs.forget_frame()
        self.exit_map_pending = self.search_area_pending = None
        self.passage_arrow_sample = None
        self.passage_floor_hint = None
        self.passage_planter_sample = None
        self.passage_door_sample = None
        self.passage_door_lock = None
        self.passage_door_misses = 0
        self.passage_stair_sample = None
        self.passage_uphill_sample = None
        self.passage_stair_side_sample = None
        self.passage_last_descent = None
        self.passage_descent_frame = None
        self.passage_descent_stalls = 0
        self.passage_descent_corrections = 0
        self.passage_stair_carry = 0
        self.passage_missing_frames = 0
        self.passage_downstairs_until = 0.0
        self.passage_downstairs_direction = 0
        self.passage_downstairs_scans = 0
        self.passage_bar_sample = None
        self.route_last_input_at = None
        self.last_distance_scan_at = None
        self.gravity_steering.forget_frame()
        self.gravity_waypoint = None
        self.gravity_waypoint_last_walk = None
        self.gravity_entrance = self.gravity_entrance_last_walk = None
        self.gravity_entrance_last_input = None
        self.gravity_entrance_missing = 0
        self.gravity_entrance_recoveries = 0
        self.gravity_entrance_orbit_side = None
        self.gravity_entrance_stalls = 0
        self.gravity_floor_marker = None
        self.street_bridge_steering.forget_frame()
        self.street_lane_steering.forget_frame()
        self.street_stair_pending = None
        if self.steering is not None:
            self.steering.last_move = self.steering.walk_best = None
            self.steering.edge_flip_pending = 0

    def _capture_route_frame(self):
        self.frame = None
        self.academy_spring_reading = self.academy_balance_reading = self.academy_shaft_reading = None
        self.studio_window_frame = self.studio_window_layout_frame = self.studio_melody_frame = None
        self.studio_treasure_frame = None
        self.matches.clear()
        self.ocr_by_crop.clear()
        self.tracker_text_by_row.clear()
        self.gate_rows.clear()
        if not self._has_focus():
            self.capture_status = "游戏窗口不在前台"
            self.movie_pending = None
            self.story_reward_frame = None
            self._forget_approach_frame()
            return False
        self.route_check_seconds = 0.0
        started = time.monotonic()
        try:
            with screenshot_retry_timeout(1):
                self.frame = auto.take_screenshot()
        except RuntimeError as error:
            self.capture_status = "暂时无法读取游戏画面"
            log.debug(f"暂时无法读取跑图画面，等待重试：{error}")
            self.movie_pending = None
            self.story_reward_frame = None
            self._forget_approach_frame()
            return False
        self.capture_status = f"已获取 {self.frame[0].width}x{self.frame[0].height} 游戏画面"
        self.route_capture_seconds = time.monotonic() - started
        return True

    def observe(self, landmarks):
        if not self._capture_route_frame():
            return set()
        return self.match_current_frame(landmarks)

    def match_current_frame(self, landmarks):
        return {landmark for landmark in landmarks if self._match(landmark)}

    def _read_tracker_text(self, left, top, height, width):
        row = (left, top, height, width)
        if row in self.tracker_text_by_row:
            return self.tracker_text_by_row[row]
        crop = (left / 1920, top / 1080, width / 1920, height / 1080)
        previous = auto.ocr_result
        value = None
        try:
            with self._crop(crop):
                auto.perform_ocr(recognition_only=True)
                if len(auto.ocr_result) == 1:
                    _, (text, score) = auto.ocr_result[0]
                    if score >= .92:
                        value = text.strip()
        finally:
            auto.ocr_result = previous
        self.tracker_text_by_row[row] = value
        return value

    def _read_tracker_row(self, landmark, left, top, height, *, full_row=False, excluded=(), width=None):
        # 这三个 HUD 行在 PC 16:9 上是固定的。长度只用于裁图，读不全就由完整 OCR 复核。
        targets = (landmark.target,) if isinstance(landmark.target, str) else landmark.target
        if width is None:
            width = 410 if full_row else min(405, max(map(len, targets)) * 25 + 24)
        text = self._read_tracker_text(left, top, height, width)
        return bool(text and not any(other in text for other in excluded) and any(
            text == target or (full_row and landmark.include and target in text) for target in targets))

    def _fast_tracking_checkpoint(self, groups):
        if self.steer_action is None or len(groups) < 2:
            return frozenset()
        (current, guards), (destination, _) = groups[:2]
        if guards or any(when != {STUDIO_PHONE_SCENE} or unless for when, unless in groups[2:]):
            return frozenset()
        hud = lambda group: {mark for mark in group if mark.kind == "text" and mark.crop == STORY_TRACKER}
        current_hud, next_hud = hud(current), hud(destination)
        shared = current_hud & next_hud
        if len(current_hud) != 2 or not next_hud or not self._match(FIELD):
            return frozenset()
        if len(next_hud) == 2 and len(shared) == 1:
            title, = shared
            goal, = current_hud - shared
            other, = next_hud - shared
            first, second = ((mark.target,) if isinstance(mark.target, str) else mark.target for mark in (goal, other))
            if any(a in b or b in a for a in first for b in second):
                return frozenset()
            if not (self._read_tracker_row(title, 75, 278, 34, full_row=title.include)
                    and self._read_tracker_row(goal, 75, 316, 31, full_row=True, excluded=second)):
                return frozenset()
        else:
            rows = (self._read_tracker_text(75, 278, 34, 410), self._read_tracker_text(75, 316, 31, 410))
            if not all(rows):
                return frozenset()

            def matches(landmark, row):
                targets = (landmark.target,) if isinstance(landmark.target, str) else landmark.target
                return any(row == text or (landmark.include and text in row) for text in targets)

            first, second = current_hud
            if not any(matches(first, a) and matches(second, b) for a, b in (rows, rows[::-1])):
                return frozenset()
            if all(any(matches(mark, row) for row in rows) for mark in next_hud):
                return frozenset()
        for mark in current - current_hud:
            if mark.kind == "text" and mark.crop == STORY_TRACKER_AREA and isinstance(mark.target, str):
                if self._read_tracker_row(mark, 55, 13, 27):
                    continue
            if not self._match(mark):
                return frozenset()
        # 此捷径只能确认仍在同一个目标，目标变化后总是走完整检查点识别。
        return current

    def observe_checkpoints(self, groups, always, *, lookahead=()):
        """在同一帧核对当前检查点。只有未命中时才查后续检查点。"""
        if not self._capture_route_frame():
            return set()
        started = time.monotonic()

        def area(landmark):
            return landmark.kind, landmark.crop

        counts = Counter(region for when, _ in (*groups, *lookahead) for region in {area(mark) for mark in when})

        def priority(landmark):
            x, y, width, height = landmark.crop
            return (-counts[area(landmark)], width * height, y, x, repr(landmark.target))

        visible = self.match_current_frame(always)
        # The Academy side-scroller's objective HUD is exclusive with the
        # overworld finish checkpoint. Skip its full tracker scan in-course.
        for scene in ACADEMY_COURSE_SCENES:
            if any((frozenset((scene,)), frozenset()) in batch for batch in (groups, lookahead)) and self._match(scene):
                self.route_check_seconds = time.monotonic() - started
                return visible | {scene}
        if (frozenset((STUDIO_JUMP_SCENE,)), frozenset()) in groups and self._match(STUDIO_JUMP_SCENE) and (
                self.studio_window_frame is not None or self.studio_window_layout_frame is not None
                or self.studio_treasure_frame is not None or self.studio_screen_frame is not None
                or self.studio_corridor_frame is not None or self.studio_desk_frame is not None
                or self.studio_pipe_frame is not None):
            self.route_check_seconds = time.monotonic() - started
            return visible | {STUDIO_JUMP_SCENE}
        if current := self._fast_tracking_checkpoint(groups):
            self.route_check_seconds = time.monotonic() - started
            return visible | current
        for batch in (groups, lookahead):
            for when, unless in batch:
                if all(self._match(mark) for mark in sorted(when, key=priority)):
                    visible.update(when)
                    visible.update(mark for mark in unless if self._match(mark))
            if any(when <= visible and not unless.intersection(visible) for when, unless in batch):
                break
        self.route_check_seconds = time.monotonic() - started
        return visible

    def diagnostic(self):
        matched = sorted({"/".join(landmark.target) if isinstance(landmark.target, tuple) else landmark.target
                          for landmark, box in self.matches.items()
                          if box and landmark.kind in ("text", "fraction")})
        parts = [self.capture_status, self.action_status]
        if matched:
            parts.append(f"已识别地标：{'、'.join(matched)}")
        return "，".join(filter(None, parts))

    def _click(self, box):
        if not box or not self._has_focus():
            return False
        (left, top), (right, bottom) = box
        # 在识别到的按钮中心附近取点，避免点到边缘或邻近按钮。
        if right <= left or bottom <= top:
            return False
        dx, dy = (right - left) // 6, (bottom - top) // 6
        offset = random.randint(-dx, dx), random.randint(-dy, dy)
        return auto.click_element_with_pos(box, offset=offset, press_duration=random.uniform(0.10, 0.15))

    def act(self, action):
        if not self._has_focus() or self.frame is None:
            return False
        if action.kind == "watch":
            return True
        if action.kind == "click":
            return action.target is not None and self._click(self._match(action.target))
        if action.kind == "back":
            return auto.press_key("esc", action.seconds) is not False
        if action.kind == "jump":
            if action.key == "academy-springs":
                return self._academy_spring_course()
            if action.key == "academy-balance":
                return self._academy_balance_course()
            if action.key == "academy-shaft":
                return self._academy_shaft_course()
            if action.key == "studio-escape":
                return self._studio_escape_jump()
            return self._terrace_leave() if action.key == "terrace-return" else self._terrace_jump()
        if action.kind == "approach" and (receipt := self.dismiss_story_reward()) is not None:
            return receipt
        if not (self._match(FIELD) or self._match(TRACKED)) or not self._has_focus():
            self.action_status = "未确认大世界操作界面"
            return False
        if action.kind == "approach":
            if self.steer_action is not action:
                self.steering = QuestSteering()
                self.steer_action = action
                self.pitch_moves = 0
                self.spoken_to.clear()
                self.scrolled_to.clear()
                self.interaction_arrived = False
                self.street_bridge_steering = StreetBridgeSteering()
                self.street_lane_steering = StreetLaneSteering()
                self.street_stair_steps = 0
                self._forget_approach_frame()
                self.exit_threshold_walks = 0
                self.production_sill_steps = 0
                self.tower_office = TowerOfficeProgress()
                self.office_last_move = None
                self.office_moves = self.office_missing = 0
                self.tower_hall_stairs = TowerHallStairSteering()
                self.summit_platform = SummitPlatformSteering()
                self.transfer_stage = ""
                self.studio_console_moves = 0
                self.studio_console_turns = 0
                self.studio_console_backed_off = False
                self.studio_console_last_input = None
                self.ferry_door = FerryDoorProgress()
                self.gravity_steering = GravityRampSteering()
                self.gravity_waypoint_moves = 0
                self.gravity_waypoint_scans = 0
                self.gravity_entrance_stalls = 0
                self.search_area_steering = None
                self.passage_near_moves = 0
                self.passage_bar_walks = 0
            return self._approach(action)
        self.steering = None
        self.steer_action = None
        self.action_status = ""
        key = action.key
        if action.kind == "interact":
            key = cfg.get_game_hotkey("hotkey_interact", "f")
        elif action.kind == "navigate" and key == "m":
            key = cfg.get_game_hotkey("hotkey_map", "m")
        elif action.kind == "navigate" and key == "p":
            key = cfg.get_game_hotkey("hotkey_message", "p")
        elif action.kind == "navigate" and key == "b":
            key = cfg.get_game_hotkey("hotkey_inventory", "b")
        return auto.press_key(key, action.seconds) is not False

    def _read_marker_distance(self, point, *, passage=False, close_exit=False):
        x, y = point
        if close_exit:
            # 大通行标记的米数夹在星标和橙色中心之间。仅识别这一小行，避免把翅膀读成数字。
            crop = ((x - 20) / 1920, (y + 10) / 1080, 41 / 1920, 22 / 1080)
            values = {meters for label in self._labels(crop, minimum=.83, recognition_only=True)
                      if (meters := distance_label(label)) is not None and 0 <= meters <= 12}
            return values.pop() if len(values) == 1 else None
        half_width, height = (25, 26) if passage else (33, 38)
        crop = ((x - half_width) / 1920, (y + 19) / 1080, 2 * half_width / 1920, height / 1080)
        cutoff = .78 if passage else .68
        previous = auto.ocr_result
        try:
            with self._crop(crop):
                if passage:
                    # 箭头已经定位整行小字，直接识别，避免检测器漏掉孤立的米数。
                    auto.perform_ocr(recognition_only=True)
                else:
                    original = auto.screenshot
                    auto.screenshot = original.resize((original.width * 2, original.height * 2))
                    auto.perform_ocr()
                values = {meters for _, (text, confidence) in auto.ocr_result
                          if confidence >= cutoff and (meters := distance_label(text)) is not None}
        finally:
            auto.ocr_result = previous
        return values.pop() if len(values) == 1 else None

    def _distance_labels(self):
        self.last_distance_scan_at = time.monotonic()
        previous = auto.ocr_result
        try:
            with self._crop(DISTANCE_LABEL_CROP):
                auto.perform_ocr()
                labels = auto.ocr_result
        finally:
            auto.ocr_result = previous
        width, height = self.frame[0].size
        left = int(width * DISTANCE_LABEL_CROP[0])
        top = int(height * DISTANCE_LABEL_CROP[1])
        for box, (text, confidence) in labels:
            if confidence >= .72 and (meters := distance_label(text)) is not None:
                x = (box[0][0] + box[2][0]) / 2
                y = (box[0][1] + box[2][1]) / 2
                yield ((left + x) * 1920 / width, (top + y) * 1080 / height), meters

    def _nearby_interaction(self, names, *, exact=False):
        if not names or not (key_box := self._match(INTERACT_KEY)):
            return None
        for name in names:
            label = self._match(Landmark("text", name, PROMPT_CROP, include=not exact))
            if label and interaction_row(key_box, label) == 0:
                return name
        return None

    def _adjacent_interaction(self, names, *, exact=False):
        if not names or not (key_box := self._match(INTERACT_KEY)):
            return None
        for name in names:
            label = self._match(Landmark("text", name, PROMPT_CROP, include=not exact))
            if label and (direction := interaction_row(key_box, label)) in (-1, 1):
                return name, direction
        return None

    def _studio_interaction_row(self):
        key_box = self._match(STUDIO_KEY)
        if key_box is None:
            return None
        # 多行菜单的选中项会上移。只接受完整的剧场选项，并核对它与键帽的相对位置。
        name = STUDIO_CONTROLS[0]
        if label := self._match(Landmark("text", name, STUDIO_PROMPT_CROP)):
            return interaction_row(key_box, label)
        return None

    def _studio_ready_at_console(self):
        if not self._match(STUDIO_KEY):
            return False
        # The console lists the three inactive sets. Confirm the full list before leaving it.
        return (all(self._match(Landmark("text", name, STUDIO_PROMPT_CROP, include=True)) for name in OTHER_STUDIOS)
                and not self._match(Landmark("text", "走近星穹", STUDIO_PROMPT_CROP, include=True)))

    def _anonymous_quest_contact(self, *, distance_below_prompt=False):
        key_box = self._match(INTERACT_KEY)
        if key_box is None:
            return None
        image, bounds, scale = self.frame
        key_center = tuple(((a + b) / 2 - start) * scale for a, b, start in zip(*key_box, bounds))
        if not anonymous_dialogue_prompt(image, key_center):
            return None
        if distance_below_prompt:
            # The dialogue row covers the marker. Its distance remains visible below the label.
            x = key_center[0] * 1920 / image.width
            y = key_center[1] * 1080 / image.height
            distance = self._read_marker_distance((x + 162, y + 8), passage=True)
            return "？？？" if distance is not None and 0 <= distance <= 2 else None
        marker, distance = quest_reading(image, self._read_marker_distance, primary=True,
                                         read_compact_distance=lambda point: self._read_marker_distance(point, passage=True))
        if marker is not None and distance is not None and 0 <= distance <= 3:
            x, y = marker
            if abs(x - 960) <= 165 and 115 <= y <= 485:
                return "？？？"
        return None

    def _gate_interaction_row(self, level):
        if level in self.gate_rows:
            return self.gate_rows[level]
        key_box = self._match(INTERACT_KEY)
        if key_box is None:
            self.gate_rows[level] = None
            return None
        previous = auto.ocr_result
        try:
            with self._crop(GATE_PROMPT_CROP):
                auto.perform_ocr()
                labels = [(auto.calculate_text_position(box, False), reading)
                          for box, reading in auto.ocr_result]
                self.gate_rows[level] = jump_gate_prompt_row(key_box, labels, level)
                return self.gate_rows[level]
        finally:
            auto.ocr_result = previous

    def _reset_studio_melody(self):
        self.studio_music_moved = False
        self.studio_music_ready = False
        self.studio_music_played = False
        self.studio_music_clue_seen = False
        self.studio_music_clue_advanced = False
        self.studio_music_notes = None
        self.studio_music_entered = False

    def _studio_escape_jump(self):
        if not self._match(STUDIO_JUMP_SCENE):
            self.studio_music_ready = False
            self.studio_screen_sample = None
            self.studio_screen_portal_contact = None
            self.studio_corridor_sample = self.studio_corridor_contact = None
            self.studio_desk_sample = None
            self.studio_pipe_sample = None
            self.studio_pipe_chest_contact = None
            self.studio_window_sample = self.studio_window_contact = None
            self.studio_window_layout_sample = None
            return False
        if self.studio_pipe_frame is not None:
            return self._studio_cross_inverted_pipe(self.studio_pipe_frame)
        self.studio_pipe_sample = None
        self.studio_pipe_chest_contact = None
        if self.studio_pipe_landing_seen:
            self.action_status = "等待重新确认蓝管右侧落点"
            return False
        if self.studio_window_layout_frame is not None:
            return self._studio_swap_windows(self.studio_window_layout_frame)
        self.studio_window_layout_sample = None
        if self.studio_window_frame is not None:
            if self.studio_window_frame.aligned:
                return self._studio_launch_from_window(self.studio_window_frame)
            if not self.studio_window_saved:
                return self._studio_approach_window(self.studio_window_frame)
        self.studio_window_sample = self.studio_window_contact = None
        if self.studio_treasure_frame is not None:
            return self._studio_open_orbit_chest(self.studio_treasure_frame)
        self.studio_treasure_sample = self.studio_treasure_contact = None
        self.studio_ring_sample = None if self.studio_orbit_transfer_attempts else self.studio_ring_sample
        if self.studio_melody_frame is not None:
            return self._studio_play_melody()
        self.studio_music_notes = None
        if self.studio_screen_frame is not None:
            return self._studio_cross_screen(self.studio_screen_frame)
        self.studio_screen_sample = self.studio_screen_portal_contact = None
        if self.studio_desk_frame is not None:
            return self._studio_cross_desk(self.studio_desk_frame)
        self.studio_desk_sample = None
        if self._match(STUDIO_MUSIC_BUTTON):
            ready, self.studio_music_ready = self.studio_music_ready, True
            if not ready or self.studio_music_played or not self._terrace_input_ready():
                return False
            if not self._terrace_hold_direction("r", .13):
                return False
            self.studio_music_played = True
            self.action_status = "已按奇异乐章键，等待机关变化"
            log.info(self.action_status)
            return True
        self.studio_music_ready = False
        if self.studio_corridor_frame is not None:
            return self._studio_cross_exit_corridor(self.studio_corridor_frame)
        self.studio_corridor_sample = self.studio_corridor_contact = None
        if self.studio_screen_seen:
            self.action_status = "等待确认电视墙落点或下一处乐章"
            return False
        rings = studio_gravity_rings(self.frame[0])
        floor = studio_jump_floor(self.frame[0])
        previous, self.studio_jump_floor = self.studio_jump_floor, floor
        if floor is None:
            return self._studio_cross_rings(rings)
        self.studio_ring_sample = None
        if previous is None or not floor.agrees_with(previous):
            self.action_status = "等待确认横版角色脚下的平台"
            return False
        remaining = floor.right - floor.player
        if remaining <= 100:
            targets = [ring for ring in rings if 45 <= ring.x - floor.player <= 210
                       and 185 <= floor.height - ring.y <= 350]
            if len(targets) != 1 or self.studio_jump_launches >= 2:
                self.action_status = "已停在横版平台边缘，等待确认前方引力环"
                return False
            ring = targets[0]
            hold = min(.43, max(.27, (ring.x - floor.player) / 330))
            self.studio_jump_launches += 1
            self.studio_jump_floor = None
            if not self._studio_leap("d", hold, count=2):
                self.action_status = "引力环跳跃输入中断，等待确认角色位置"
                return False
            self.action_status = f"已向右起跳，等待确认引力环落点（{ring.x}，{ring.y}）"
            log.info(self.action_status)
            return True
        if (self.studio_jump_walks >= 12 or (self.studio_jump_last_walk is not None
                and floor.agrees_with(self.studio_jump_last_walk))):
            self.action_status = "横版平台走位未确认位移，已停步"
            return False
        duration = min(.66, max(.16, (remaining - 66) / 335))
        if not self._terrace_hold_direction("d", duration):
            return False
        self.studio_jump_floor = None
        self.studio_jump_last_walk = floor
        self.studio_jump_walks += 1
        self.action_status = f"演播厅横版平台向右走位 {duration:.2f} 秒，距右沿 {remaining}"
        log.info(self.action_status)
        return True

    def _studio_cross_exit_corridor(self, corridor):
        previous, self.studio_corridor_sample = self.studio_corridor_sample, corridor
        floor = corridor.floor
        if previous is None or not floor.agrees_with(previous.floor):
            self.studio_corridor_contact = None
            self.action_status = "等待确认蓝门后的走廊落脚点"
            return False
        if self.studio_corridor_chest_sent and not self.studio_corridor_chest_open:
            self.studio_corridor_chest_open = (corridor.chest is None and previous.chest is None) or self._studio_corridor_reward()
            if not self.studio_corridor_chest_open:
                self.action_status = "等待蓝色走廊的战利品回执"
                return False
            log.info("已确认蓝色走廊的普通战利品开启")

        chest = corridor.chest if not self.studio_corridor_chest_open else None
        offset = chest - floor.player if chest is not None else None
        if offset is not None and abs(offset) <= 73:
            contact = self._nearby_interaction(TERRACE_RETURN_TREASURE_PROMPT, exact=True)
            old, self.studio_corridor_contact = self.studio_corridor_contact, contact
            if contact:
                if old != contact:
                    return False
                self.studio_corridor_chest_sent = self._terrace_hold_direction(cfg.get_game_hotkey("hotkey_interact", "f"), .12)
                if self.studio_corridor_chest_sent:
                    self.action_status = "已交互蓝色走廊的普通战利品"
                    log.info(self.action_status)
                return self.studio_corridor_chest_sent
            if abs(offset) <= 22:
                self.action_status = "等待蓝色走廊的战利品交互提示"
                return False
        else:
            self.studio_corridor_contact = None

        direction = "a" if offset is not None and offset < -22 else "d"
        clearance = (floor.player - floor.left) if direction == "a" else (floor.right - floor.player)
        advance = clearance - 35
        if offset is not None:
            advance = min(advance, abs(offset) - 14)
        if advance < 22 or self.studio_corridor_walks >= 18:
            self.action_status = "已停在蓝色走廊边缘，等待确认机关或前方落点"
            return False
        if self.studio_corridor_move is not None and floor.agrees_with(self.studio_corridor_move):
            self.studio_corridor_stalls += 1
            if self.studio_corridor_stalls >= 2:
                self.action_status = "蓝色走廊走位未确认位移"
                return False
        else:
            self.studio_corridor_stalls = 0
        duration = min(.86, max(.12, advance / 200))
        if not self._terrace_hold_direction(direction, duration):
            return False
        self.studio_corridor_walks += 1
        self.studio_corridor_move, self.studio_corridor_sample = floor, None
        self.action_status = f"沿蓝色走廊向{'左' if direction == 'a' else '右'}走位 {duration:.2f} 秒"
        log.info(f"{self.action_status}，识别 {self.route_check_seconds:.2f} 秒")
        return True

    def _studio_corridor_reward(self):
        labels = self._labels(CHEST_REWARD_SIDE, minimum=.69)
        return any("获取奖励" in label for label in labels) and any("乐园纪念币" in label for label in labels)

    def _studio_cross_inverted_pipe(self, pipe):
        previous, self.studio_pipe_sample = self.studio_pipe_sample, pipe
        if (time.monotonic() < self.studio_pipe_settle_until
                or previous is None or not pipe.agrees_with(previous)):
            self.action_status = "等待确认倒挂蓝管及人物脚下的位置"
            return False
        if pipe.mouth is not None:
            self.studio_pipe_landing_seen = True
            if not pipe.raised_landing:
                self.studio_pipe_chest_contact = None
                return self._studio_approach_pipe_landing(pipe)
            if not self.studio_pipe_chest_sent:
                contact = self._nearby_interaction(TERRACE_RETURN_TREASURE_PROMPT, exact=True)
                if contact:
                    return self._studio_clear_pipe_chest(contact)
                self.studio_pipe_chest_contact = None
            if pipe.chest:
                self.action_status = ("等待出口旁的战利品消失" if self.studio_pipe_chest_sent
                                      else "已到蓝管上沿，等待普通战利品交互提示")
                return False
            # The opening faces the right-hand landing. Once there, walk left through
            # it; the rim occludes the boots before the transition starts.
            gap = pipe.player - pipe.mouth
            prior_gap = self.studio_pipe_entry_gap
            if self.studio_pipe_entry_attempts >= 2 or (prior_gap is not None and prior_gap - gap < 5):
                self.action_status = "已向左通过管口，等待转场或地标位移"
                return False
            duration = .52 if prior_gap is None else .30
            if not self._terrace_hold_direction("a", duration):
                return False
            self.studio_pipe_entry_gap = gap
            self.studio_pipe_entry_attempts += 1
            self.studio_pipe_sample = None
            self.studio_pipe_settle_until = time.monotonic() + .45
            self.action_status = f"从蓝管右侧向左进入（管口 {pipe.mouth}）"
            log.info(f"{self.action_status}，识别 {self.route_check_seconds:.2f} 秒")
            return True
        if self.studio_pipe_entry_gap is not None:
            self.action_status = "管口遮住角色，等待下一任务出现"
            return False
        offset = pipe.offset
        jump = pipe.on_elbow and 13 <= offset <= 46 and not self.studio_pipe_jumped
        if self.studio_pipe_moves >= 4 or (not jump and self.studio_pipe_motion is not None
                and abs(offset - self.studio_pipe_motion) < 6):
            self.action_status = "倒挂蓝管走位后未确认进展"
            return False
        if abs(offset) <= 12:
            self.action_status = "已对准倒挂蓝管，等待出口回执"
            return False
        if jump:
            sent = self._studio_leap("d", .40)
            self.studio_pipe_settle_until = time.monotonic() + .45
            self.studio_pipe_jumped = True
        else:
            duration = min(.39, abs(offset) / 195)
            sent = self._terrace_hold_direction("d" if offset > 0 else "a", max(.12, duration))
        if not sent:
            return False
        self.studio_pipe_moves += 1
        self.studio_pipe_sample = None
        self.studio_pipe_motion = offset
        movement = "短跳越过" if jump else "沿"
        self.action_status = f"{movement}倒挂蓝管对准出口（横向差 {offset}）"
        log.info(f"{self.action_status}，识别 {self.route_check_seconds:.2f} 秒")
        return True

    def _studio_clear_pipe_chest(self, contact):
        previous, self.studio_pipe_chest_contact = self.studio_pipe_chest_contact, contact
        if contact != previous:
            return False
        self.studio_pipe_chest_sent = self._terrace_hold_direction(cfg.get_game_hotkey("hotkey_interact", "f"), .12)
        if self.studio_pipe_chest_sent:
            self.studio_pipe_sample = None
            self.studio_pipe_settle_until = time.monotonic() + .45
            self.action_status = "已交互出口旁的普通战利品，等待箱体消失"
            log.info(self.action_status)
        return self.studio_pipe_chest_sent

    def _studio_approach_pipe_landing(self, pipe):
        gap = pipe.player - pipe.mouth
        prior_gap = self.studio_pipe_approach_gap
        if (self.studio_pipe_entry_gap is not None or self.studio_pipe_chest_approaches >= 5
                or gap >= 57 or (prior_gap is not None and gap - prior_gap < 4)):
            self.action_status = "等待确认蓝管右侧的上沿落点"
            return False
        if not self._terrace_hold_direction("d", .13 if gap <= 40 else .09):
            return False
        self.studio_pipe_approach_gap = gap
        self.studio_pipe_chest_approaches += 1
        self.studio_pipe_sample = None
        self.studio_pipe_settle_until = time.monotonic() + .25
        self.action_status = f"向右短步越过蓝管下沿（横向差 {gap}）"
        log.info(self.action_status)
        return True

    def _studio_cross_desk(self, desk):
        previous, self.studio_desk_sample = self.studio_desk_sample, desk
        if time.monotonic() < self.studio_desk_settle_until or previous is None or not desk.stayed_at(previous):
            self.action_status = "等待确认桌面落脚点"
            return False
        if desk.inverted and self.studio_desk_move is not None and not self.studio_desk_move.inverted:
            self.studio_desk_walks = self.studio_desk_stalls = 0
            self.studio_desk_move = None
        floor = desk.floor
        direction, label = ("a", "左") if desk.inverted else ("d", "右")
        clearance = floor.right - floor.player
        wall = desk.dash_wall
        wall_gap = None if wall is None else wall - floor.player
        if wall_gap is not None:
            if previous.dash_wall is None or abs(previous.dash_wall - wall) > 13:
                self.action_status = "等待确认引力墙的位置"
                return False
            target = desk.spirit_x if desk.spirit_x is not None else desk.ascent_x
            previous_target = previous.spirit_x if desk.spirit_x is not None else previous.ascent_x
            if target is not None:
                if previous_target is None or abs(previous_target - target) > 12:
                    self.action_status = "等待确认引力墙的冲刺目标"
                    return False
                offset = target - floor.player
                tolerance = 15 if desk.spirit_x is not None else 29
                if abs(offset) > tolerance:
                    if self.studio_desk_walks >= 22:
                        return False
                    duration = min(.66, max(.065, (abs(offset) - 6) / 315))
                    if not self._terrace_hold_direction("a" if offset < 0 else "d", duration):
                        return False
                    self.studio_desk_walks += 1
                    self.studio_desk_move, self.studio_desk_sample = desk, None
                    self.action_status = f"对准引力墙冲刺目标，横移 {duration:.2f} 秒"
                else:
                    if self.studio_desk_wall_dashes >= 2:
                        self.action_status = "等待确认向上冲刺的落点"
                        return False
                    self.studio_desk_wall_dashes += 1
                    sent = self._studio_action_input((), 1.48, count=2, dash_after=.38,
                                                     dash_aim=(0, -640), dash_hold=.56)
                    self.studio_desk_settle_until = time.monotonic() + .38
                    self.studio_desk_move, self.studio_desk_sample = desk, None
                    self.action_status = ("已二段跳并向上蓄力冲刺，等待翻转落脚" if sent
                                          else "向上冲刺中断，等待重新确认落点")
                    log.info(self.action_status)
                    return sent
                log.info(self.action_status)
                return True
            if -12 <= wall_gap <= 78:
                self.action_status = "等待识别引力墙旁的起跳位置"
                return False
            clearance = min(clearance, wall_gap + 27)
        if self.studio_desk_move is not None and desk.stayed_at(self.studio_desk_move):
            self.studio_desk_stalls += 1
        else:
            self.studio_desk_stalls = 0
        if self.studio_desk_walks >= 22 or self.studio_desk_stalls >= 3:
            self.action_status = "桌面走位未确认进展，已停步复核"
            return False
        jump = (wall is None and clearance <= 81 and desk.next_left is not None and previous.next_left is not None
                and abs(desk.next_left - previous.next_left) <= 12 and 3 <= desk.next_left - floor.right <= 143)
        if self.studio_desk_stalls == 1 and clearance > 145 and wall is None:
            jump = True
        if jump:
            sent = self._studio_leap(direction, .65, count=2)
            self.studio_desk_settle_until = time.monotonic() + .45
            self.action_status = f"沿办公桌向{label}跳跃，等待落脚点"
        elif clearance > 69:
            duration = min(.83, max(.12, (clearance - 52) / 205))
            sent = self._terrace_hold_direction(direction, duration)
            self.action_status = f"沿办公桌向{label}走位 {duration:.2f} 秒"
        else:
            self.action_status = f"已靠近桌沿，等待识别{label}侧落点"
            return False
        self.studio_desk_walks += 1
        self.studio_desk_move, self.studio_desk_sample = desk, None
        if sent:
            log.info(f"{self.action_status}，识别 {self.route_check_seconds:.2f} 秒")
        return sent

    def _studio_approach_window(self, landing):
        previous, self.studio_window_sample = self.studio_window_sample, landing
        if self.studio_window_entered:
            self.action_status = "已操作演播厅视窗机关，等待界面变化"
            return False
        if previous is None or not landing.agrees_with(previous):
            self.studio_window_contact = None
            self.action_status = "等待确认蓝色平台上的角色和视窗机关"
            return False
        offset = landing.offset
        if abs(offset) <= 55:
            contact = self._nearby_interaction(TERRACE_RETURN_CONSOLE_PROMPT, exact=True)
            old_contact, self.studio_window_contact = self.studio_window_contact, contact
            if contact:
                if old_contact != contact or not self._terrace_input_ready():
                    return False
                self.studio_window_entered = True
                sent = self._terrace_hold_direction(cfg.get_game_hotkey("hotkey_interact", "f"), .12)
                self.action_status = f"已识别「{contact}」，等待视窗操作界面"
                log.info(self.action_status)
                return sent
        else:
            self.studio_window_contact = None
        if abs(offset) <= 10:
            self.action_status = "正在复核视窗机关的交互提示"
            return False
        if self.studio_window_walks >= 9 or (self.studio_window_last_walk is not None
                and abs(self.studio_window_last_walk.offset - offset) < 8):
            self.action_status = "蓝色平台走位未确认位移，已停步"
            return False
        seconds = min(.80, max(.13, (abs(offset) - 11) / 210))
        if not self._terrace_hold_direction("d" if offset > 0 else "a", seconds):
            return False
        self.studio_window_last_walk = landing
        self.studio_window_sample = None
        self.studio_window_walks += 1
        self.action_status = f"沿蓝色平台靠近视窗机关 {seconds:.2f} 秒（横向差 {offset}）"
        log.info(f"{self.action_status}，截图 {self.route_capture_seconds:.2f} 秒，检查点 {self.route_check_seconds:.2f} 秒")
        return True

    def _studio_swap_windows(self, layout):
        previous, self.studio_window_layout_sample = self.studio_window_layout_sample, layout
        if layout != previous or not self._terrace_input_ready():
            return False
        if layout == ("full", "left") and not self.studio_window_dragged:
            def point(center):
                return ((center[0] + random.randint(-4, 4)) / 960, (center[1] + random.randint(-4, 4)) / 540)

            self.studio_window_dragged = True
            if auto.drag_mouse(point(STUDIO_WINDOW_BOTTOM), point(STUDIO_WINDOW_CENTER), duration=.65,
                               end_pause=.18, take_screenshot=False):
                self.action_status = "已交换中下和中间视窗，等待确认引力轮位置"
                log.info(self.action_status)
                return True
        if layout == ("left", "full") and not self.studio_window_saved:
            self.studio_window_saved = True
            if self._click(self._relative_box(.907, .815, .025, .043)):
                self.action_status = "已确认演播厅引力轮排布，点击返回保存"
                log.info(self.action_status)
                return True
        self.action_status = "等待确认演播厅视窗排布或保存回执"
        return False

    def _studio_launch_from_window(self, landing):
        previous, self.studio_window_sample = self.studio_window_sample, landing
        if previous is None or not landing.agrees_with(previous):
            return False
        floor = landing.floor
        remaining = floor.right - floor.player
        if remaining > 43:
            if self.studio_window_takeoff is not None and landing.agrees_with(self.studio_window_takeoff):
                self.action_status = "未确认已向蓝色平台的右沿移动，已停步"
                return False
            duration = min(.62, max(.14, (remaining - 26) / 218))
            if not self._terrace_hold_direction("d", duration):
                return False
            self.studio_window_takeoff = landing
            self.studio_window_sample = None
            self.action_status = f"视窗已排齐，沿平台前往右沿（余 {remaining}）"
            log.info(f"{self.action_status}，检查点 {self.route_check_seconds:.2f} 秒")
            return True
        if remaining < 12 or self.studio_window_jumps >= 2:
            self.action_status = "等待确认离开蓝色平台后的引力落点"
            return False
        self.studio_window_sample = None
        self.studio_window_jumps += 1
        dash_after = .36 if self.studio_window_jumps == 1 else .50
        sent = self._studio_action_input(("d",), dash_after + .10, count=2, dash_after=dash_after)
        if sent:
            self.action_status = f"从蓝色平台右沿向引力轮起跳（第 {self.studio_window_jumps} 次）"
            log.info(self.action_status)
        return sent

    def _studio_open_orbit_chest(self, orbit):
        previous, self.studio_treasure_sample = self.studio_treasure_sample, orbit
        if previous is None or not orbit.agrees_with(previous):
            return False
        if orbit.window_wheel:
            return self._studio_follow_window_wheel(orbit)
        if orbit.chest is None:
            return self._studio_leave_orbit_chest(orbit)
        if self.studio_treasure_sent:
            return False
        contact = self._nearby_interaction(TERRACE_RETURN_TREASURE_PROMPT, exact=True)
        previous_contact, self.studio_treasure_contact = self.studio_treasure_contact, contact
        if contact:
            if contact != previous_contact or not self._terrace_input_ready():
                return False
            self.studio_treasure_sent = self._terrace_hold_direction(cfg.get_game_hotkey("hotkey_interact", "f"), .12)
            if self.studio_treasure_sent:
                self.action_status = "已交互引力轮上的普通战利品，等待开箱回执"
                log.info(self.action_status)
            return self.studio_treasure_sent
        delta = (degrees(atan2(orbit.chest[1] - orbit.ring.y, orbit.chest[0] - orbit.ring.x))
                 - orbit.angle + 180) % 360 - 180
        if self.studio_treasure_moves >= 7 or (self.studio_treasure_movement is not None
                and abs((orbit.angle - self.studio_treasure_movement + 180) % 360 - 180) < 8):
            self.action_status = "引力轮站位没有继续接近战利品，已停步复核"
            return False
        direction = "a" if delta < 0 else "d"
        duration = min(.38, max(.10, abs(delta) / 240))
        if not self._terrace_hold_direction(direction, duration):
            return False
        self.studio_treasure_moves += 1
        self.studio_treasure_movement = orbit.angle
        self.studio_treasure_sample = None
        self.action_status = f"沿引力轮向战利品走位（{direction}，角度差 {delta:.0f}）"
        log.info(self.action_status)
        return True

    def _studio_follow_window_wheel(self, orbit):
        if not self.studio_window_wheel_seen:
            self.studio_window_wheel_seen = True
            log.info("已在交换后的引力轮确认落脚点")
            self._reset_studio_melody()
        if time.monotonic() < self.studio_window_exit_until:
            self.action_status = "换窗引力轮冲刺后等待落点"
            return False
        if 14 <= orbit.angle <= 94:
            if orbit.downstream is None or self.studio_window_exit_attempts >= 2:
                self.action_status = "未确认右下方的任务方向，或已达到冲刺重试上限"
                return False
            # The off-screen task marker indicates direction. Its screen
            # coordinates do not represent the landing point across the gap.
            aim = (180, (64, 46)[self.studio_window_exit_attempts])
            self.studio_window_exit_attempts += 1
            self.studio_treasure_sample = None
            log.info(f"准备从换窗引力轮向右下冲刺（角度 {orbit.angle:.0f}，瞄准 {aim}）")
            sent = self._studio_action_input((), 1.42, button="right", dash_aim=aim, dash_hold=.56,
                                             follow_direction="d")
            self.studio_window_exit_until = time.monotonic() + 3.6
            if sent:
                self.action_status = "已从换窗引力轮冲刺，等待确认下一平台"
                log.info(self.action_status)
            return sent
        if self.studio_window_wheel_moves >= 5:
            self.action_status = "已沿无刺轮面移动，等待确认前方地标"
            return False
        if (self.studio_window_wheel_angle is not None
                and abs((orbit.angle - self.studio_window_wheel_angle + 180) % 360 - 180) < 7):
            self.action_status = "交换后的轮面走位未确认位移"
            return False
        direction = "d" if orbit.angle < -60 or orbit.angle > 58 else "s"
        duration = min(.34, max(.12, abs(39 - orbit.angle) / 194))
        if not self._terrace_hold_direction(direction, duration):
            return False
        self.studio_window_wheel_angle = orbit.angle
        self.studio_window_wheel_moves += 1
        self.studio_treasure_sample = None
        self.action_status = f"沿交换后的无刺轮面走位（{direction}，角度 {orbit.angle:.0f}）"
        log.info(self.action_status)
        return True

    def _studio_leave_orbit_chest(self, orbit):
        if orbit.downstream is None or time.monotonic() < self.studio_orbit_transfer_until:
            return False
        # Approach from above the left spike sector. A direct line between the hubs lands on it.
        delta = (10 - orbit.angle + 180) % 360 - 180
        if abs(delta) <= 12:
            if self.studio_orbit_transfer_attempts >= 1:
                self.action_status = "引力轮换圈后仍在原轮，已停步复核"
                return False
            self.studio_orbit_transfer_attempts += 1
            self.studio_treasure_sample = None
            log.info(f"准备从开箱引力轮向右下蓄力冲刺（角度 {orbit.angle:.0f}）")
            # Enter the next field from above the spikes on the left of its wheel.
            aim = (180, 58)
            sent = self._studio_action_input((), .68, button="right", dash_aim=aim, dash_hold=.56)
            self.studio_orbit_transfer_until = time.monotonic() + 1.45
            if sent:
                self.action_status = "已松开冲刺键，等待确认下一圈落点"
                log.info(self.action_status)
            return sent
        previous = self.studio_orbit_transfer_angle
        if (self.studio_orbit_transfer_moves >= 7
                or (previous is not None and abs((orbit.angle - previous + 180) % 360 - 180) < 7)):
            self.action_status = "开箱后的引力轮没有确认位移，等待复核站位"
            return False
        # At the right-hand side of the wheel, horizontal input can no longer
        # follow the surface. Switch to the vertical component of its tangent.
        if -38 <= orbit.angle <= 94:
            direction = "s" if delta > 0 else "w"
        else:
            direction = "d" if delta > 0 else "a"
        duration = min(.57, max(.13, abs(delta) / 158))
        if not self._terrace_hold_direction(direction, duration):
            return False
        self.studio_orbit_transfer_moves += 1
        self.studio_orbit_transfer_angle = orbit.angle
        self.studio_treasure_sample = None
        self.action_status = f"沿已开箱的引力轮对准右下落点（{direction}，角度差 {delta:.0f}）"
        log.info(self.action_status)
        return True

    def _studio_cross_screen(self, screen):
        if self.studio_screen_blue_landed and not screen.blue:
            return False
        previous, self.studio_screen_sample = self.studio_screen_sample, screen
        if previous is None or not screen.agrees_with(previous):
            self.studio_screen_portal_contact = None
            self.action_status = "等待确认电视墙平台与金币方向"
            return False
        if screen.blue and not self.studio_screen_blue_landed:
            self.studio_screen_blue_landed = True
            self.studio_screen_input = self.studio_screen_portal_contact = None
            self.studio_screen_portal_sent = False
            self.studio_screen_retries = 0
            self.studio_screen_settle_until = 0.0
            self._reset_studio_melody()
            log.info("已确认站在换窗后的蓝色传送门平台")
        if not self.studio_screen_seen:
            self.studio_screen_seen = True
            self._reset_studio_melody()
        if time.monotonic() < self.studio_screen_settle_until:
            return False
        if screen.portal is not None:
            return self._studio_enter_screen_portal(screen)
        floor = screen.floor
        remaining = screen.coins[0] - floor.player
        jump = remaining >= 110 and (self.studio_screen_input is None or remaining >= 150)
        if self.studio_screen_input is not None:
            before, jumped = self.studio_screen_input
            if screen.agrees_with(before):
                if self.studio_screen_retries >= 1:
                    self.action_status = "电视墙走位未确认位移，已停步"
                    return False
                self.studio_screen_retries += 1
                jump = True
            else:
                if jumped:
                    log.info("已在电视墙确认新落脚点")
                self.studio_screen_retries = 0
        self.studio_screen_input = (screen, jump)
        self.studio_screen_sample = None
        if jump:
            sent = self._studio_leap("d", .88, count=2)
            self.studio_screen_settle_until = time.monotonic() + .85
            self.action_status = "已沿电视墙金币向右起跳，等待确认落点"
        else:
            duration = .52 if remaining < 150 else min(.58, max(.25, (remaining - 118) / 180))
            sent = self._terrace_hold_direction("d", duration)
            self.action_status = f"沿电视墙平台向右走位 {duration:.2f} 秒，距首枚金币 {remaining}"
        if sent:
            log.info(f"{self.action_status}，截图 {self.route_capture_seconds:.2f} 秒，识别 {self.route_check_seconds:.2f} 秒")
        return sent

    def _studio_enter_screen_portal(self, screen):
        if self.studio_screen_portal_sent:
            self.action_status = "已进入电视墙传送门，等待新任务目标"
            return False
        offset = screen.portal - screen.floor.player
        contact = (self._nearby_interaction(TERRACE_PORTAL_PROMPTS + JUMP_EXIT_PROMPTS, exact=True)
                   if abs(offset) <= 54 else None)
        previous, self.studio_screen_portal_contact = self.studio_screen_portal_contact, contact
        if contact:
            if contact != previous or not self._terrace_input_ready():
                return False
            self.studio_screen_portal_sent = self._terrace_hold_direction(cfg.get_game_hotkey("hotkey_interact", "f"), .12)
            if self.studio_screen_portal_sent:
                log.info(f"已与电视墙传送门交互（{contact}），等待目标更新")
            return self.studio_screen_portal_sent
        if screen.portal_obscured or abs(offset) <= 13:
            self.action_status = "等待电视墙传送门的交互提示"
            return False
        if self.studio_screen_input is not None and screen.agrees_with(self.studio_screen_input[0]):
            if self.studio_screen_retries >= 1:
                self.action_status = "靠近电视墙传送门未确认位移，已停步"
                return False
            self.studio_screen_retries += 1
        else:
            self.studio_screen_retries = 0
        seconds = min(.70, max(.13, (abs(offset) - 10) / 180))
        if not self._terrace_hold_direction("d" if offset > 0 else "a", seconds):
            return False
        self.studio_screen_input = (screen, False)
        self.studio_screen_sample = None
        self.action_status = f"靠近电视墙传送门（横向差 {offset}）"
        log.info(f"{self.action_status}，截图 {self.route_capture_seconds:.2f} 秒，识别 {self.route_check_seconds:.2f} 秒")
        return True

    def _studio_play_melody(self):
        notes = self.studio_melody_frame
        previous, self.studio_music_notes = self.studio_music_notes, notes
        if notes and notes == previous and not self.studio_music_entered:
            self.studio_music_entered = True
            self.studio_music_played = True
            initial_bounds = self.frame[1:]
            for index in notes:
                if (not self._terrace_input_ready() or self.frame[1:] != initial_bounds
                        or studio_melody_reading(self.frame[0]) != notes):
                    self.action_status = "演奏期间乐章提示已变化，等待机关回执"
                    return False
                x, y, _ = STUDIO_MELODY_KEYS[index]
                if not self._click(self._relative_box((x - 7) / 960, (y - 7) / 540, 14 / 960, 14 / 540)):
                    self.action_status = "乐章点击未确认，已停止重复输入"
                    return False
                time.sleep(random.uniform(.12, .17))
                if not self._capture_route_frame():
                    return False
            self.action_status = "已按画面中的八个方向演奏奇异乐章，等待机关回执"
            log.info(self.action_status)
            return True
        previous, self.studio_music_clue_seen = self.studio_music_clue_seen, bool(self._match(STUDIO_MUSIC_CLUE))
        if not previous or not self.studio_music_clue_seen or self.studio_music_clue_advanced:
            return False
        self.studio_music_played = self.studio_music_clue_advanced = True
        if not self._click(self._relative_box(.376, .368, .006, .012)):
            return False
        self.action_status = "已推进叽米留下的密码提示，等待乐章面板"
        log.info(self.action_status)
        return True

    def _studio_cross_rings(self, rings):
        music = [ring for ring in rings if 568 <= ring.x <= 683 and 310 <= ring.y <= 411 and ring.radius >= 58]
        if len(music) == 1:
            ring = music[0]
            previous, self.studio_ring_sample = self.studio_ring_sample, ring
            self.action_status = "等待确认乐章机关旁的引力环"
            if previous is None or abs(ring.x - previous.x) > 12 or abs(ring.y - previous.y) > 12:
                return False
            if self.studio_music_moved:
                return False
            self.studio_music_moved = True
            if not self._terrace_hold_direction("a", .44):
                return False
            self.action_status = "已沿乐章机关旁的引力环移动，等待交互提示"
            log.info(self.action_status)
            return True
        # 镜头会跟随角色。相同的环连续稳定出现在这一带才允许向下一个环冲刺。
        centered = [ring for ring in rings if 413 <= ring.x <= 544 and 117 <= ring.y <= 224 and ring.radius <= 51]
        ring = centered[0] if len(centered) == 1 else None
        previous, self.studio_ring_sample = self.studio_ring_sample, ring
        self.action_status = "等待确认角色已停在引力环上"
        if ring is None or previous is None or abs(ring.x - previous.x) > 12 or abs(ring.y - previous.y) > 12:
            return False
        if self.studio_ring_last_dash is not None:
            self.action_status = "已发送引力环冲刺，等待确认下一落点"
            return False
        self.studio_ring_last_dash = ring
        self.studio_ring_sample = None
        if not self._studio_action_input(("w", "d"), .30, button="right"):
            return False
        self.action_status = f"已从引力环（{ring.x}，{ring.y}）向右上冲刺，等待落点"
        log.info(self.action_status)
        return True

    def _academy_spring_course(self, *, hunt=False):
        if (not hunt and not self._match(ACADEMY_JUMP_SCENE)) or time.monotonic() < self.academy_jump_retry_at:
            return False
        if self.academy_jump_launches >= 12:
            self.action_status = "生研院弹板跳跃已达到尝试上限"
            return False
        current = self._read_academy_springs()
        if current.deck is not None:
            return self._academy_walk_deck(current.deck)
        self.academy_deck_sample = None
        if current.at_entrance():
            self.action_status = "已识别地面起点，跳向右侧第一排弹板"
            return self._academy_jump("d", .48, 3)

        deadline = time.monotonic() + 1.65
        previous = None
        best_lift = None
        while time.monotonic() < deadline and self._terrace_input_ready():
            shot = Screenshot.take_screenshot(auto.window_title)
            if not shot or shot[1:] != self.frame[1:] or not self._terrace_input_ready():
                log.debug(f"生研院弹板取景发生变化：{self.frame[1:]} -> {shot[1:] if shot else None}")
                break
            current = academy_spring_frame(shot[0])
            pair = current.supported_pair()
            if pair is not None:
                support, target, lift = pair
                offset = target.center - current.player[0]
                best_lift = lift if best_lift is None else max(lift, best_lift)
                sampled_at = time.monotonic()
                if previous is not None and abs(offset - previous[0]) <= 26:
                    self.frame = shot
                    x = current.player[0]
                    elapsed = sampled_at - previous[2]
                    if elapsed <= .86 and -15 <= lift <= 168 and not support.left + 12 <= x <= support.right - 12:
                        direction = "a" if support.center < x else "d"
                        return self._academy_jump(direction, min(.24, abs(support.center - x) / 240), 0,
                                                  f"角色在弹板边缘，向板面中间短移（{x}，{support.left}–{support.right}）")
                    if elapsed <= .36 and 48 <= lift <= 195 and 7 <= lift - previous[1] <= 146:
                        if target == current.bridge:
                            return self._academy_jump("d", .56, 2, f"识别到顶部桥面，向右补跳（高度 {lift}）")
                        direction = "a" if offset < 0 else "d"
                        return self._academy_jump(direction, min(.89, max(.49, abs(offset) / 205)), 2,
                                                  f"弹板上升 {lift} 像素，向{'左' if offset < 0 else '右'}跳到上一排")
                previous = (offset, lift, sampled_at)
            time.sleep(.025)
        self.action_status = f"等待弹板上升，角色 {current.player}，弹板 {current.banks}，最高相对高度 {best_lift}"
        return False

    def _academy_scene(self):
        if not self._match(JUMP_TITLE):
            return None
        if not self._match(ACADEMY_JUMP_OBJECTIVE):
            return None
        shaft = self._read_academy_shaft()
        # The close roof has several unique structural landmarks. Together with
        # the stage heading and objective they survive a misread Roman numeral.
        if shaft is not None and shaft.pipe is None and shaft.roof_switch is not None:
            return ACADEMY_SHAFT_SCENE
        if (jump_hud_difficulty(self.ocr_by_crop.get(JUMP_TITLE.crop, ())) not in (2, 3)
                or not self._match(JUMP_BUTTON)):
            return None
        if shaft is not None:
            return ACADEMY_SHAFT_SCENE
        if self._read_academy_balance() is not None:
            return ACADEMY_BALANCE_SCENE
        springs = self._read_academy_springs()
        if springs.banks or springs.deck:
            return ACADEMY_JUMP_SCENE
        return None

    def _read_academy_springs(self):
        if self.academy_spring_reading is None:
            self.academy_spring_reading = academy_spring_frame(self.frame[0])
        return self.academy_spring_reading

    def _read_academy_shaft(self):
        if self.academy_shaft_reading is None:
            self.academy_shaft_reading = (academy_shaft_frame(self.frame[0]),)
        return self.academy_shaft_reading[0]

    def _read_academy_balance(self):
        if self.academy_balance_reading is None:
            self.academy_balance_reading = (academy_balance_frame(self.frame[0]),)
        return self.academy_balance_reading[0]

    def _academy_shaft_course(self, *, hunt=False):
        if (not hunt and not self._match(ACADEMY_SHAFT_SCENE)) or self.academy_exit_sent:
            return False
        if time.monotonic() < self.academy_shaft_retry_at:
            return False
        current = self._read_academy_shaft()
        if current is None:
            self.academy_shaft_sample = None
            return False
        if current.landing is not None:
            return self._academy_walk_shaft_roof(current, hunt=hunt)

        previous, self.academy_shaft_sample = self.academy_shaft_sample, current
        if self.academy_shaft_launches >= 3:
            self.action_status = "生研院竖井离环尝试达到上限，等待确认落点"
            return False
        # Track the moving lift without repeating OCR on its fixed HUD. Any missing frame resets confirmation.
        deadline = time.monotonic() + 2.2
        bounds = self.frame[1:]
        moving = current
        while time.monotonic() < deadline and self._terrace_input_ready():
            if moving is not None and moving.follows_lift(previous):
                _, y = moving.launcher
                gap = y - moving.roof[2]
                angle = moving.orbit_angle
                if -132 <= angle <= -96 and 99 <= gap <= 137 and y < previous.launcher[1]:
                    # The west side of the roof is directly above the lift. Let each jump gain
                    # height before the next, then wait for a confirmed roof landing to walk right.
                    if self._studio_action_input((), .77, count=3, jump_interval=.31):
                        self.academy_shaft_launches += 1
                        self.academy_shaft_retry_at = time.monotonic() + .45
                        self.academy_shaft_sample = None
                        self.action_status = f"生研院竖井：圆盘升到上缘，由上侧起跳（角度 {angle}，高度差 {gap}）"
                        log.info(self.action_status)
                        return True
                    return False
                if (self.academy_shaft_alignments < 12 and gap >= 108
                        and (angle >= 99 or angle < -132)):
                    # On the west side, Up follows the rim. Underneath the disc, Left brings the rider west.
                    direction = "a" if 99 <= angle < 143 else "w"
                    delta = (-116 - angle) % 360
                    duration = min(.32, max(.10, delta / 210))
                    if self._terrace_hold_direction(direction, duration):
                        self.academy_shaft_alignments += 1
                        self.action_status = f"生研院竖井：沿圆盘调站位（{direction}，角度 {angle}）"
                        log.info(self.action_status)
                        self.academy_shaft_sample = None
                        return True
                    return False
            elif (moving is not None and previous is not None
                  and self.academy_shaft_boardings < 7 and self._academy_board_lift(moving, previous)):
                self.academy_shaft_boardings += 1
                self.academy_shaft_retry_at = time.monotonic() + .18
                self.academy_shaft_sample = None
                log.info(self.action_status)
                return True
            previous = moving
            time.sleep(.037)
            shot = Screenshot.take_screenshot(auto.window_title)
            if not shot or shot[1:] != bounds or not self._terrace_input_ready():
                self.academy_shaft_sample = None
                break
            moving = academy_shaft_frame(shot[0])
            if moving is not None and moving.landing is not None:
                break
        self.action_status = "等待确认生研院竖井的圆盘站位和起跳窗口"
        return False

    def _academy_board_lift(self, current, previous):
        if current.launcher is None:
            return False
        lift_x, lift_y = current.launcher
        if current.entry is not None and previous.entry is not None:
            x, y = current.entry
            if abs(x - previous.entry[0]) > 8 or abs(y - previous.entry[1]) > 9:
                return False
            ledge = current.pipe[0] - 112
            if x < ledge - 25:
                self.action_status = "生研院竖井：向左台边缘靠近"
                return self._terrace_hold_direction("d", min(.30, (ledge - 20 - x) / 163))
            if current.roof[2] + 145 <= lift_y <= current.roof[2] + 267:
                self.action_status = "生研院竖井：从左台跳向圆盘"
                return self._studio_leap("d", .36)
        if current.ground is None or previous.ground is None or not current.ground.agrees_with(previous.ground):
            return False
        floor = current.ground
        if not 107 <= floor.height - lift_y <= 210 or lift_x - floor.player < 26:
            return False
        self.action_status = "生研院竖井：从井底跳回圆盘"
        return self._studio_leap("d", .30, count=2)

    def _academy_walk_shaft_roof(self, current, *, hunt):
        floor = current.landing
        previous, self.academy_shaft_sample = self.academy_shaft_sample, current
        if previous is None or previous.landing is None or not floor.agrees_with(previous.landing):
            # Confirm the landing locally instead of waiting through another full HUD OCR pass.
            time.sleep(.075)
            if not self._terrace_input_ready():
                return False
            shot = Screenshot.take_screenshot(auto.window_title)
            if not shot or shot[1:] != self.frame[1:] or not self._terrace_input_ready():
                return False
            previous = academy_shaft_frame(shot[0])
            if previous is None or previous.landing is None or not floor.agrees_with(previous.landing):
                return False
        x = floor.player
        target_name = "上层平台"
        target = current.roof[1] - 15
        if hunt:
            scan_height = 44 if current.pipe is None else 33
            chest_right = min(960, floor.right + 110) if current.pipe is None else floor.right
            chest_x = side_scroll_chest(self.frame[0], rows=(max(0, floor.height - scan_height), floor.height - 2),
                                       columns=(floor.left, chest_right))
            if chest_x is None:
                self.action_status = "已确认竖井顶部落点，等待可见战利品或交互提示"
                return False
            target = round(chest_x * 960)
            target_name = "战利品"
        elif current.pipe is None:
            aiming_at_switch = current.roof_switch_locked and previous.roof_switch_locked
            goal = current.roof_switch if aiming_at_switch else current.roof_exit
            prior_goal = previous.roof_switch if aiming_at_switch else previous.roof_exit
            if goal is None or prior_goal is None or max(abs(a - b) for a, b in zip(goal, prior_goal)) > 13:
                self.action_status = "等待确认顶部开关或已解锁的发光出口"
                return False
            target = max(floor.left + 12, min(floor.right - 12, goal[0]))
            target_name = "顶层开关" if aiming_at_switch else "发光出口"
            if not aiming_at_switch and abs(goal[0] - x) <= 55 and self._nearby_interaction(JUMP_EXIT_PROMPTS, exact=True):
                key = cfg.get_game_hotkey("hotkey_interact", "f")
                self.academy_exit_sent = self._terrace_hold_direction(key, .13)
                if self.academy_exit_sent:
                    log.info("已在竖井顶部确认出口交互，等待下一主线目标")
                return self.academy_exit_sent
            if abs(goal[0] - x) <= 24 and 149 <= floor.height - goal[1] <= 245:
                return self._academy_jump_to_roof_fixture(aiming_at_switch)
        if self.academy_shaft_move:
            last_floor, last_target = self.academy_shaft_move
            if floor.agrees_with(last_floor) and abs(target - last_target) <= 10:
                self.academy_shaft_stalls += 1
            else:
                self.academy_shaft_stalls = 0
        if self.academy_shaft_stalls >= 3 or self.academy_shaft_attempts >= 14:
            self.action_status = "竖井顶部走位未确认进展"
            return False
        offset = target - x
        if abs(offset) <= 8:
            return False
        crosses_pipe = current.pipe is not None and x < current.pipe[0] and target > current.pipe[1]
        walk_limit = .80 if current.pipe is None else 1.10 if crosses_pipe else .54
        speed = 205 if current.pipe is None else 164
        distance = abs(offset)
        direction = "a" if offset < 0 else "d"
        lip = current.roof_lip
        previous_lip = previous.roof_lip
        jump_seconds = None
        if lip and previous_lip and max(abs(a - b) for a, b in zip(lip, previous_lip)) <= 8:
            near, far = lip if direction == "d" else lip[::-1]
            sign = 1 if direction == "d" else -1
            approach = sign * (near - x)
            if -abs(far - near) * .55 <= approach <= 62 and sign * (target - far) >= 14:
                if self.academy_shaft_roof_hops >= 2:
                    self.action_status = "竖井顶部管口越障达到重试上限"
                    return False
                jump_seconds = min(.81, (abs(far - x) + 27) / 195)
            elif approach > 62 and sign * (target - far) >= 14:
                distance = min(distance, approach - 28)
        if jump_seconds is not None:
            if not self._studio_leap(direction, jump_seconds):
                return False
            self.academy_shaft_roof_hops += 1
            self.academy_shaft_retry_at = time.monotonic() + .22
            motion = "短跳越过顶部橙色管口"
        else:
            seconds = min(walk_limit, max(.11, distance / speed))
            if not self._terrace_hold_direction(direction, seconds):
                return False
            motion = f"沿上层平台移动 {seconds:.2f} 秒"
        self.academy_shaft_move = floor, target
        self.academy_shaft_sample = None
        self.academy_shaft_attempts += 1
        self.action_status = f"生研院竖井：{motion}，前往{target_name}（角色 {x}，目标 {target}）"
        log.info(f"{self.action_status}，截图 {self.route_capture_seconds:.2f} 秒，识别 {self.route_check_seconds:.2f} 秒")
        return True

    def _academy_jump_to_roof_fixture(self, switch):
        attempts = self.academy_shaft_switch_jumps if switch else self.academy_shaft_exit_jumps
        target = "顶层开关" if switch else "发光出口"
        if attempts >= 2:
            self.action_status = f"已尝试接触{target}，等待关卡变化"
            return False
        if not self._studio_action_input((), .77, count=3, jump_interval=.31):
            return False
        if switch:
            self.academy_shaft_switch_jumps += 1
        else:
            self.academy_shaft_exit_jumps += 1
        self.academy_shaft_sample = None
        self.academy_shaft_retry_at = time.monotonic() + .32
        self.action_status = f"生研院竖井：对准{target}向上三段跳"
        log.info(self.action_status)
        return True

    def _academy_balance_course(self, *, hunt=False):
        if not hunt and not self._match(ACADEMY_BALANCE_SCENE):
            return False
        reading = self._read_academy_balance()
        if reading is None:
            return False
        floor = reading.rider or reading.ground
        previous, self.academy_balance_sample = self.academy_balance_sample, floor
        if floor is None or previous is None or not floor.agrees_with(previous):
            self.action_status = f"等待平衡板上可确认的落点（{reading}）"
            return False
        stalled = self.academy_balance_move is not None and floor.agrees_with(self.academy_balance_move)
        if self.academy_balance_attempts >= 16 or (stalled and self.academy_balance_stalls >= 2):
            self.action_status = f"平衡板走位已达尝试上限（角色 {floor.player}）"
            return False
        if reading.ground is not None:
            distance = reading.weight[0] - 42 - floor.player
            if floor.player > reading.board.right:
                if not reading.right_lane or floor.player >= 795:
                    self.action_status = "已确认钢板右下方的落点，等待下一处地标"
                    return False
                status = "沿钢板右下方继续前进"
                sent = self._terrace_hold_direction("d", min(.46, (821 - floor.player) / 158))
            elif distance >= 24:
                status = "沿地面靠近平衡板配重"
                sent = self._terrace_hold_direction("d", min(.48, distance / 210))
            else:
                status = "从地面跳上紫色配重"
                sent = self._studio_leap("d", .66, count=3)
        elif reading.on_weight:
            status = "从紫色配重走到右侧钢板"
            distance = reading.board.left + 28 - floor.player
            sent = self._terrace_hold_direction("d", min(.94, max(.22, distance / 145)))
        else:
            distance = reading.board.right - 31 - floor.player
            if distance < 19:
                if not reading.right_lane:
                    self.action_status = f"已到钢板右端，等待右侧通路提示（角色 {floor.player}）"
                    return False
                status = "确认绿色右行提示，走向右侧通路"
                sent = self._terrace_hold_direction("d", min(.65, (reading.board.right + 49 - floor.player) / 150))
            else:
                status = "沿钢板向右走"
                sent = self._terrace_hold_direction("d", min(.92, distance / 152))
        if sent:
            self.action_status = f"{status}（角色 {floor.player}，检查点 {self.route_check_seconds:.2f} 秒）"
            log.info(self.action_status)
            self.academy_balance_move = floor
            self.academy_balance_sample = None
            self.academy_balance_attempts += 1
            self.academy_balance_stalls = self.academy_balance_stalls + 1 if stalled else 0
        return sent

    def _academy_walk_deck(self, deck):
        previous, self.academy_deck_sample = self.academy_deck_sample, deck
        if previous is None or not deck.agrees_with(previous):
            self.action_status = "正在确认生研院顶部桥面的落点"
            return False
        if self.academy_deck_walks >= 8 or (self.academy_deck_move and deck.agrees_with(self.academy_deck_move)):
            self.action_status = "顶部桥面走位后未确认可继续通行"
            return False
        advance = deck.right - deck.player - 43
        if advance < 24:
            self.action_status = "已到顶部桥面可见边缘，检查前方交互"
            return False
        if not self._terrace_hold_direction("d", min(.72, advance / 235)):
            return False
        self.academy_deck_move = deck
        self.academy_deck_sample = None
        self.academy_deck_walks += 1
        self.action_status = "已在生研院顶部桥面确认落点并向右走位"
        log.info(self.action_status)
        return True

    def _academy_jump(self, direction, seconds, count, status=None):
        self.academy_jump_launches += 1
        if status is not None:
            self.action_status = status
        log.info(self.action_status)
        sent = (self._studio_leap(direction, seconds, count=count) if count
                else self._terrace_hold_direction(direction, seconds))
        self.academy_jump_retry_at = time.monotonic() + .25
        return sent

    def _studio_leap(self, direction, seconds, *, count=1):
        return self._studio_action_input((direction,), seconds, count=count)

    def _studio_action_input(self, directions, seconds, *, count=1, button="left", dash_after=None,
                             dash_aim=None, dash_hold=None, follow_direction=None, jump_interval=.18):
        from pyautogui import keyDown, keyUp, mouseDown, mouseUp, moveTo, position
        from module.automation.windows_input import WindowsInputApi

        if not self._terrace_input_ready():
            return False
        api = WindowsInputApi()
        window = api.identity(self.controller.get_window_handle())
        if window is None:
            return False
        captured = api.cursor_locked(window)
        box = None
        def aim(click_button):
            nonlocal box
            if captured:
                return
            box = (self._relative_box(.878, .701, .032, .034) if click_button == "left"
                   else self._relative_box(.791, .779, .025, .033))
            x, y = auto.calculate_click_position(box, (random.randint(-4, 4), random.randint(-4, 4)))
            moveTo(x, y, duration=.07, _pause=False)

        def ready_to_jump():
            if not self._terrace_input_ready() or api.cursor_locked(window) != captured:
                return False
            if box is None:
                return True
            (left, top), (right, bottom) = box
            x, y = position()
            return left <= x < right and top <= y < bottom

        def hold_until(deadline):
            while self._terrace_input_ready():
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return True
                time.sleep(min(.023, remaining))
            return False

        def tap(click_button):
            if not ready_to_jump():
                return False
            # With the game cursor locked, the mouse buttons directly trigger the two abilities.
            try:
                mouseDown(button=click_button, _pause=False)
                start = time.monotonic()
                if click_button == "right" and dash_aim is not None:
                    if not hold_until(start + .27):
                        return False
                    api.mouse_move_relative(*dash_aim)
                held_for = dash_hold if click_button == "right" and dash_hold is not None else random.uniform(.09, .12)
                return hold_until(start + held_for)
            finally:
                mouseUp(button=click_button, _pause=False)

        aim(button)
        if not ready_to_jump():
            return False
        held = []
        try:
            for direction in directions:
                if not self._terrace_input_ready():
                    return False
                held.append(direction)
                keyDown(direction, _pause=False)
            if button == "right" and not hold_until(time.monotonic() + .06):
                return False
            start = time.monotonic()
            for index in range(count):
                if (index and not hold_until(start + jump_interval * index)) or not tap(button):
                    return False
            if dash_after is not None:
                if not hold_until(start + dash_after - .08):
                    return False
                aim("right")
                if not hold_until(start + dash_after) or not tap("right"):
                    return False
            if follow_direction and follow_direction not in held:
                if not self._terrace_input_ready():
                    return False
                held.append(follow_direction)
                keyDown(follow_direction, _pause=False)
            return hold_until(start + seconds)
        finally:
            for direction in reversed(held):
                keyUp(direction, _pause=False)

    def _follow_ferry_counter(self, marker, preferred_side):
        door = self.ferry_door
        previous, door.counter_sample = door.counter_sample, marker
        if marker is None:
            self.action_status = "售票员标记暂时不可见，等待重新确认柜台"
            return False
        if previous is None or max(abs(a - b) for a, b in zip(previous, marker)) > 55:
            self.action_status = "柜台前只识别到贴纸，复核售票员位置"
            return False
        door.connector.complete = True
        offset = marker[0] - 960
        if abs(offset) <= 165 and door.counter_advances < 2:
            key, duration = "w", .27 if door.counter_advances == 0 else .22
        elif door.counter_moves < 3:
            key = ("d" if offset > 0 else "a") if abs(offset) > 165 else preferred_side
            duration = .43 if abs(offset) >= 210 else .26
        else:
            self.action_status = "柜台走位达到上限，仍在等待售票员交互提示"
            return False
        if not self._move_camera_or_character(key, duration):
            return False
        if key == "w":
            door.counter_advances += 1
        else:
            door.counter_moves += 1
        door.counter_sample = None
        self.action_status = f"沿售票柜台调整站位，{key} {duration} 秒，复核交互提示"
        log.info(self.action_status)
        return True

    def _cross_ferry_threshold(self, image, threshold):
        door = self.ferry_door
        carpet = ferry_hall_floor(image)
        door.hall_hits = door.hall_hits + 1 if carpet else 0
        if carpet:
            if door.hall_hits >= 2:
                door.passed = True
                self.close_exit_missing = 0
                self.exit_marker_pending = self.exit_map_pending = None
                self.gravity_steering = GravityRampSteering()
                self.steering = QuestSteering()
                log.info("连续确认大厅地毯，已越过摆渡站前的自动门")
            self.action_status = "核对已进入自动门后的大厅"
            return False
        door.open_hits = door.open_hits + 1 if threshold else 0
        if threshold:
            self.action_status = "等待确认门洞打开"
            if door.open_hits < 2 or door.open_walks >= 2:
                return False
            if not self._move_camera_or_character("w", .75 if door.open_walks == 0 else .35):
                return False
            door.open_walks += 1
            self.action_status = "门洞已打开，直行跨过门槛"
            log.info(self.action_status)
            return True
        return None

    def _probe_ferry_door(self, image, world, distance):
        door = self.ferry_door
        if world is not None and distance is not None and 1 <= distance <= 8 and abs(world[0] - 960) <= 180:
            if door.aligned_distance is None or distance < door.aligned_distance:
                door.aligned_distance = distance
                door.used_probe = False
            if distance == 1:
                self.action_status = "已到自动门前，等待门打开"
                return False
            return None
        if door.aligned_distance is None or not ferry_corridor_floor(image):
            return None
        if world is not None and distance is not None and distance <= 8:
            door.aligned_distance = None
            return None
        self.action_status = "近处门标被遮挡，重新确认门洞"
        if door.used_probe:
            return False
        if not self._move_camera_or_character("w", .60):
            return False
        door.used_probe = True
        log.info("近处门标被遮挡，沿已对准方向短走并复查")
        return True

    def _climb_ferry_station_stairs(self, image, pose):
        door = self.ferry_door
        reading = ferry_station_stair_reading(image, lambda point: self._read_marker_distance(point, passage=True))
        previous, door.stair_sample = door.stair_sample, reading
        if reading is None:
            return None
        point, distance = reading
        if previous is None or max(abs(a - b) for a, b in zip(previous[0], point)) > 95 or abs(previous[1] - distance) > 4:
            self.action_status = "正在确认摆渡站楼梯和前方路标"
            return False
        if door.stair_advance is not None:
            old_point, old_distance = door.stair_advance
            still = distance >= old_distance and max(abs(a - b) for a, b in zip(old_point, point)) < 18
            door.stair_stalls = door.stair_stalls + 1 if still else 0
            door.stair_advance = None
        if door.stair_moves >= 6 or door.stair_stalls >= 2:
            return None
        hold = min(1.0, max(.48, distance * .093))
        if not self._move_camera_or_character("w", hold):
            return False
        door.connector.moved(pose, "w")
        door.stair_advance = reading
        door.stair_moves += 1
        self.action_status = f"沿摆渡站楼梯前进，路标 {distance} 米，直行 {hold:.2f} 秒"
        log.info(self.action_status)
        return True

    def _follow_ferry_hall(self, image):
        started = time.monotonic()
        door = self.ferry_door
        tracker = door.connector
        if tracker.complete:
            return None
        prior = tracker.last_move[0] if tracker.last_move is not None else tracker.previous or tracker.north_pose
        reading = None
        if not door.promenade.active:
            if prior is not None and prior.western_corridor:
                reading = ferry_hall_reading(image, past_door=door.passed, prior=prior)
            else:
                reading = ferry_hall_reading(image, past_door=door.passed)
        if door.promenade.active or reading is None or on_ferry_promenade(prior) or on_ferry_promenade(reading):
            sample = ferry_promenade_reading(image, lambda point: self._read_marker_distance(point, passage=True),
                                             active=door.promenade.active)
            command = door.promenade.choose(sample)
            if door.promenade.complete:
                tracker.complete = True
            elif sample is not None or door.promenade.active:
                return self._follow_ferry_promenade(started, sample, command)
        _, command = tracker.choose(reading, ferry_hall=True)
        if not tracker.complete and not door.passed and reading is None:
            return None
        if tracker.crossing:
            door.passed = True
        if tracker.complete:
            self.steering = QuestSteering()
            self.exit_marker_pending = self.exit_map_pending = None
            self.last_distance_scan_at = None
            self.action_status = "已确认北侧外廊出口，接续追踪摆渡车站"
            log.info(self.action_status)
            return None
        if at_ferry_station_stairs(reading) and not (door.stair_moves >= 6 or door.stair_stalls >= 2):
            stair = self._climb_ferry_station_stairs(image, reading)
            if stair is not None:
                return stair
        else:
            door.stair_sample = None
        if command is None:
            if tracker.stalls >= 3 or tracker.strokes >= (56 if tracker.north_entered else 36 if tracker.west_entered else 22):
                status = "大厅走位达到恢复上限，等待可确认的站台入口"
            elif reading is None:
                status = "未识别到大厅走廊轮廓，等待重新定位"
            else:
                status = "正在确认大厅西梯位置和镜头方向"
            if status != self.action_status:
                log.info(status)
            self.action_status = status
            return False
        operation, amount = command
        input_at = time.monotonic()
        if not self._move_camera_or_character(operation, amount):
            return False
        input_seconds = time.monotonic() - input_at
        previous_input_at, self.route_last_input_at = self.route_last_input_at, input_at
        tracker.moved(reading, operation)
        section = "摆渡站北侧通道" if reading.ferry_north else "大厅西梯"
        self.action_status = f"沿{section}走位（{reading.x}，{reading.y}），{operation} {amount}"
        cadence = f"，两次输入相隔 {input_at - previous_input_at:.2f} 秒" if previous_input_at is not None else ""
        log.info(f"{self.action_status}，截图 {self.route_capture_seconds:.2f} 秒，检查点 {self.route_check_seconds:.2f} 秒，"
                 f"大厅定位和走位 {input_at - started:.2f} 秒，输入 {input_seconds:.2f} 秒{cadence}")
        return True

    def _follow_ferry_promenade(self, started, sample, command):
        if command is None:
            status = "外廊复核通行箭头、路沿与距离"
            if self.ferry_door.promenade.stalls >= 3:
                status = "外廊多次试走未接近，重新确认通道"
            if status != self.action_status:
                log.info(status)
            self.action_status = status
            return False
        operation, amount = command
        input_at = time.monotonic()
        if not self._move_camera_or_character(operation, amount):
            return False
        self.ferry_door.promenade.sent(operation, sample)
        previous_input_at, self.route_last_input_at = self.route_last_input_at, input_at
        evidence = f"{sample.meters} 米" if sample.meters is not None else "小地图通行箭头"
        self.action_status = f"沿摆渡站外廊接近通行箭头（{evidence}），{operation} {amount}"
        cadence = f"，两次输入相隔 {input_at - previous_input_at:.2f} 秒" if previous_input_at is not None else ""
        log.info(f"{self.action_status}，截图 {self.route_capture_seconds:.2f} 秒，检查点 {self.route_check_seconds:.2f} 秒，"
                 f"外廊定位 {input_at - started:.2f} 秒{cadence}")
        return True

    def _wait_for_tower_office_elevator(self, image, started):
        office = self.tower_office
        if office.exited:
            return None
        cabin = tower_office_cabin(image)
        office.cabin_hits = office.cabin_hits + 1 if cabin else 0
        if office.cabin_hits >= 2 and not office.inside:
            office.inside = True
            if office.boarded_at is None:
                office.boarded_at = started
            log.info("已确认站在指针塔电梯轿厢内，停步等待到站提示")

        names = ("上升", "下降", "B7-03办公室") if cabin or office.inside else ("B7-03办公室",)
        contact = self._nearby_interaction(names, exact=True)
        previous, office.prompt = office.prompt, contact
        if contact == "B7-03办公室":
            self.action_status = f"已停步，确认电梯交互「{contact}」"
            if previous != contact or not self._has_focus():
                return False
            if auto.press_key(cfg.get_game_hotkey("hotkey_interact", "f"), .12) is False:
                return False
            self.spoken_to.add(contact)
            log.info(f"已确认电梯交互「{contact}」，等待办公室转场")
            return True

        if contact == "下降" and previous == contact and not office.at_office_floor:
            office.at_office_floor = True
            log.info("已确认电梯到达办公室楼层，下降是返程按钮")
        if office.at_office_floor:
            if started < office.exit_until:
                return False
            office.exit_clear_hits = office.exit_clear_hits + 1 if not cabin and contact is None else 0
            if office.exit_clear_hits >= 2:
                office.exited = True
                self.steering = QuestSteering()
                log.info("已离开办公室楼层的电梯，接续任务导航")
                return None
            if (contact != "下降" or previous != contact or not cabin or office.exit_attempts >= 2
                    or not tower_office_cabin_panel(image)):
                self.action_status = "已到办公室楼层，等待确认离开轿厢的方向"
                return False
            if not self._move_camera_or_character("s", 1.20):
                return False
            office.exit_attempts += 1
            office.exit_until = time.monotonic() + .8
            self.action_status = "沿轿厢开门方向退出，重新定位办公室"
            log.info(self.action_status)
            return True

        if office.lift_started is not None:
            self.action_status = "电梯运行中，等待到站提示"
            if started - office.lift_started < 14 or not cabin or contact != "上升" or previous != contact:
                return False
            if office.lift_attempts >= 2:
                return False
        if contact == "上升":
            if office.cabin_hits < 2 or previous != contact or not self._has_focus():
                return False
            if auto.press_key(cfg.get_game_hotkey("hotkey_interact", "f"), .12) is False:
                return False
            office.lift_attempts += 1
            office.lift_started = time.monotonic()
            self.action_status = "已启动电梯，等待到达办公室楼层"
            log.info(self.action_status)
            return True

        if cabin or office.inside:
            self.action_status = "确认轿厢站位，等待上升交互提示"
            # Rejoin the lobby controller only if there is fresh evidence that the character
            # is on the lobby side of an open sill again.
            if cabin or started - office.boarded_at < 14 or tower_office_opening(image) is None:
                return False
            office.inside = False
        elif office.boarded_at is None:
            return None
        elif started - office.boarded_at < 8:
            self.action_status = "已向轿厢内走位，等待电梯画面和交互提示"
            return False
        office.boarded_at = None
        office.opening = None
        log.info("电梯走位后未确认转场，重新定位电梯开口")
        return None

    def _cross_tower_office(self, image, world, distance, map_reading):
        office = self.tower_office
        if distance is not None and distance >= 8:
            office.moves = 0
        nearby = (distance is not None and distance <= 5
                  or distance is None and map_reading is not None and map_reading[1] <= 22)
        opening = tower_office_opening(image) if nearby else None
        if opening is not None and world is not None and not opening[0] - 72 <= world[0] <= opening[1] + 72:
            opening = None
        previous, office.opening = office.opening, opening
        if opening is None:
            return None
        left, right, _ = opening
        if previous is None or max(abs(a - b) for a, b in zip(previous, opening)) > 45:
            self.action_status = "停步确认电梯开口"
            return False
        if office.moves >= 4:
            self.action_status = "电梯开口仍在视野内，等待通行或交互提示"
            return False
        # Leave space for the character at the jamb. A near marker can be offset from the walkable opening.
        margin = min(130, (right - left) * .25)
        if left + margin <= 960 <= right - margin:
            operation, amount = "w", .96
        else:
            offset = (left + right) / 2 - 960
            operation, amount = "turn", round(max(-180, min(180, offset * .55)))
        if not self._move_camera_or_character(operation, amount):
            return False
        office.moves += 1
        office.opening = None
        self.steering = QuestSteering()
        if operation == "w":
            office.boarded_at = time.monotonic()
        self.action_status = f"沿可通行的电梯开口走位，{operation} {amount}"
        log.info(self.action_status)
        return True

    def _follow_tower_office_landing(self, image, world, distance):
        office = self.tower_office
        if office.landing_passed or (distance is not None and distance < 38):
            return None
        reading = tower_office_landing(image, world, distance)
        if reading is None:
            office.landing_frame = None
            return None
        anchor, camera = reading
        previous, office.landing_frame = office.landing_frame, anchor
        if previous is None or max(abs(a - b) for a, b in zip(anchor, previous)) > 5:
            return False
        if office.landing_move is not None:
            displacement = max(abs(a - b) for a, b in zip(anchor, office.landing_move))
            office.landing_stalls = office.landing_stalls + 1 if displacement < 4 else 0
            office.landing_move = None
        if office.landing_stalls >= 3 or office.landing_steps >= 18:
            self.action_status = "指针塔高区通道走位未推进，停步重新确认"
            return False
        if camera is None:
            return None  # Let the existing marker search reacquire the camera bearing.

        east = anchor[0] + 68
        if east > 12:
            south = anchor[1] - 26
            # Keep clear of the wall next to the elevator before going around its east edge.
            dx, dy = (0, south) if south > 11 else (east, south)
        elif anchor[1] < 52:
            dx, dy = (0, -1)
        else:
            office.landing_passed = True
            self.steering = QuestSteering()
            log.info("已沿指针塔高区走道绕过电梯隔墙，重新追踪办公室")
            return None
        bearing = (degrees(atan2(dy, dx)) - camera + 180) % 360 - 180
        direction = ("w", "d", "s", "a")[round(bearing / 90) % 4]
        seconds = .55 if dx == 0 else 1.06 if east >= 38 else .68
        if not self._move_camera_or_character(direction, seconds):
            return False
        office.exited = True
        office.landing_steps += 1
        office.landing_move = anchor
        office.landing_frame = None
        self.action_status = f"沿指针塔高区走道绕行，{direction} {seconds:.2f}，地标偏移 {anchor}"
        log.info(self.action_status)
        return True

    def _follow_tower_hall_stairs(self, image):
        stairs = self.tower_hall_stairs
        if stairs.complete:
            return None
        reading = tower_hall_stair_reading(image, stairs.side, stairs.last_pose)
        active, command = stairs.choose(reading)
        if not active:
            if stairs.complete:
                self.steering = QuestSteering()
                log.info("已走出指针塔弧形楼梯，接续大厅任务标记")
            return None
        if command is None:
            reason = "楼梯轮廓暂不可见" if reading is None else (
                "朝向暂不可读" if reading.camera is None else f"楼梯站位 {reading.x}, {reading.y}，停滞 {stairs.stalls} 次")
            if not self.action_status.startswith("停步复核指针塔楼梯"):
                log.info(f"停步复核指针塔楼梯，{reason}")
            self.action_status = f"停步复核指针塔楼梯，{reason}"
            return False
        if not self._move_camera_or_character(*command):
            return False
        stairs.sent(command, reading)
        side = "左" if reading.side == 1 else "右"
        heading = "待确认" if reading.camera is None else f"{reading.camera:.0f}°"
        floor = "上层" if reading.upper else "下层"
        self.action_status = (f"沿指针塔{side}侧弧形楼梯走位，{floor} {command[0]} {command[1]}，"
                              f"位置 {reading.x}, {reading.y}，朝向 {heading}")
        log.info(self.action_status)
        return True

    def _cross_tower_hall_threshold(self, image):
        opening = tower_hall_threshold(image)
        previous, self.exit_threshold_sample = self.exit_threshold_sample, opening
        if opening is None:
            return None
        self.action_status = "停步确认全景大厅门槛与两侧通路"
        if previous is None or max(abs(a - b) for a, b in zip(previous, opening)) > 6:
            return False
        if self.exit_threshold_walks >= 2:
            self.action_status = "已尝试越过全景大厅门槛，等待任务更新"
            return False
        if not self._move_camera_or_character("w", .84 if self.exit_threshold_walks == 0 else .48):
            return False
        self.exit_threshold_walks += 1
        self.exit_threshold_sample = None
        self.steering = QuestSteering()
        self.action_status = "确认全景大厅双侧通路，直行越过门槛"
        log.info(self.action_status)
        return True

    def _follow_summit_platform(self, image):
        platform = self.summit_platform
        reading = summit_platform_reading(image)
        active, command = platform.choose(reading)
        if not active:
            return None
        if command is None:
            if reading is not None and reading.inside * (960 - reading.x) >= 145:
                self.action_status = "已走进峰会平台，等待启动提示"
            elif platform.stalls >= 2 or platform.moves >= 14:
                self.action_status = "峰会平台走位停滞，已停止移动"
            else:
                self.action_status = "停步复核峰会平台与立足位置"
            return False
        if not self._move_camera_or_character(*command):
            return False
        platform.sent(reading)
        operation, amount = command
        self.action_status = f"沿发光平台接近中央光柱，{operation} {amount}，观察点 {reading.x}, {reading.bottom}"
        log.info(self.action_status)
        return True

    def _transfer_approach(self, action):
        arrival = action.transfer_prompt or ("前往接待大厅" if action.summit_platform else "")
        if not arrival:
            return action
        if self.transfer_stage != "landed":
            stages = [("landed", arrival)]
            if action.transfer_via and not self.transfer_stage:
                stages.append(("board", action.transfer_via))
            receipt = next(((stage, label) for stage, label in stages
                            if self._nearby_interaction((label,), exact=True)), None)
            if receipt and action.transfer_prompt and any(
                    self._match(Landmark("text", name, PROMPT_CROP, include=True)) for name in action.interact_with):
                receipt = None
            previous, self.transfer_pending = self.transfer_pending, receipt
            if receipt:
                stage, label = receipt
                if previous != receipt:
                    self.action_status = f"正在复核升降台交互提示「{label}」"
                    return None
                self.transfer_stage = stage
                self.transfer_pending = None
                self.spoken_to.clear()
                self.scrolled_to.clear()
                self.interaction_pending = self.exit_marker_pending = self.exit_map_pending = None
                self.steering = QuestSteering()
                self.summit_platform = SummitPlatformSteering()
                if stage == "board":
                    log.info(f"已确认控制台切换为「{label}」，沿发光平台走向中央")
                else:
                    log.info(f"已确认落地交互提示「{label}」，继续追踪当前任务目标")
        if self.transfer_stage == "landed":
            return replace(action, exit_marker=bool(action.transfer_prompt), summit_platform=False, interact_with=())
        return action

    def _approach_studio_console(self, marker, distance):
        previous, self.studio_console_sample = self.studio_console_sample, None
        if marker is None:
            self.action_status = "停步复核演播间控制台的位置"
            return False
        self.studio_console_sample = marker
        if previous is None or max(abs(a - b) for a, b in zip(previous, marker)) > 42:
            return False
        offset = marker[0] - 960
        if distance is not None and distance <= 1 and not self.studio_console_backed_off and abs(offset) <= 420:
            # Leave clearance between the pedestal and the character before a lateral correction.
            operation, amount = "s", .42
        elif abs(offset) > (420 if distance is not None and distance <= 3 else 160):
            if self.studio_console_turns >= STUDIO_MAX_TURNS:
                self.action_status = "仍未对准演播间控制台，已停步"
                return False
            operation, amount = "turn", round(max(-375, min(375, offset * .88)))
        elif distance is None or self.studio_console_moves >= STUDIO_MAX_STEPS:
            self.action_status = "演播间控制台附近暂未确认可通行的交互位置，已停步"
            return False
        elif distance <= 3 and abs(offset) > 68:
            operation, amount = ("a" if offset < 0 else "d"), min(.48, max(.12, abs(offset) / 660))
        else:
            operation, amount = "w", .38 if distance > 1 else .24
        if self.studio_console_last_input is not None:
            last_operation, last_marker, last_distance = self.studio_console_last_input
            if (last_operation == operation and last_distance == distance
                    and max(abs(a - b) for a, b in zip(last_marker, marker)) < 20):
                self.action_status = "控制台相对位置没有变化，已停止重复走位"
                return False
        if not self._move_camera_or_character(operation, amount):
            return False
        if operation == "turn":
            self.studio_console_turns += 1
        else:
            self.studio_console_moves += 1
            if operation == "s":
                self.studio_console_backed_off = True
        self.studio_console_last_input = operation, marker, distance
        self.studio_console_sample = None
        log.info(f"朝演播间控制台调整位置，标记 {marker[0]:.0f}, {marker[1]:.0f}，"
                 f"距离 {distance if distance is not None else '未读出'}，{operation} {amount:.2f}")
        return True

    def _follow_office_exit(self, image):
        orb = office_exit_orb(image)
        reading = ("orb", *orb) if orb is not None else None
        if orb is None or orb[2] < 128:
            point, meters = quest_passage_reading(
                image, lambda point: self._read_marker_distance(point, passage=True), max_distance=18)
            if point is not None and meters is not None and 520 <= point[0] <= 1400 and 235 <= point[1] <= 660:
                reading = ("passage", *point, meters)
        previous, self.office_waypoint = self.office_waypoint, reading
        if reading is None:
            if self.office_last_move is not None and self.office_missing < 2:
                self.office_missing += 1
                self.action_status = "等待门后地标进入视野"
                return False
            return None
        had_gap = self.office_missing > 0
        self.office_missing = 0
        kind, x, y, reference = reading
        last, last_operation = self.office_last_move if self.office_last_move is not None else (None, None)
        # 只续接确实往前走的脚步。转向、侧移、换门或遮挡后重新用两帧确认。
        continuing = (previous is None and not had_gap and last_operation == "w"
                      and last[0] == kind and abs(last[1] - x) <= 36 and abs(last[2] - y) <= 35
                      and (7 <= reference - last[3] <= 45 if kind == "orb" else 1 <= last[3] - reference <= 7))
        stable = (previous is not None and previous[0] == kind and abs(previous[1] - x) <= 36
                  and abs(previous[2] - y) <= 32 and abs(previous[3] - reference) <= (36 if kind == "orb" else 2))
        if not (stable or continuing):
            self.action_status = "等待再次确认办公室出口方向"
            return False
        offset = x - 960
        stalled = (last is not None and last[0] == kind and abs(last[1] - x) < 12 and abs(last[2] - y) < 12
                   and abs(last[3] - reference) < (12 if kind == "orb" else 1))
        if self.office_moves >= 32 or (stalled and abs(offset) < 52):
            self.action_status = "已到办公室出口附近，等待可确认的通行提示"
            return False
        if kind == "passage":
            if abs(offset) > 132 and reference >= 3:
                command = "turn", max(-190, min(190, round(offset * .72)))
            elif abs(offset) > 142 or stalled:
                command = ("a" if offset < 0 else "d"), min(.44, max(.19, abs(offset) / 430))
            else:
                command = "w", (1.02 if continuing else .88) if reference >= 5 else .66
        elif abs(offset) > 215 and reference < 220:
            command = "turn", max(-175, min(175, round(offset * .62)))
        elif abs(offset) > (72 if reference >= 190 else 150) or stalled:
            command = ("a" if offset < 0 else "d"), min(.43, max(.16, abs(offset) / 500))
        else:
            if reference < 165 and continuing and abs(offset) <= 128:
                command = "w", 1.10
            else:
                command = "w", .72 if reference < 215 else .44 if reference < 310 else .24
        input_at = time.monotonic()
        if not self._move_camera_or_character(*command):
            return False
        self.office_last_move = reading, command[0]
        self.office_moves += 1
        self.office_waypoint = None
        cue = "出口球体" if kind == "orb" else "通行箭头"
        previous_input_at, self.route_last_input_at = self.route_last_input_at, input_at
        cadence = f"，两次输入相隔 {input_at - previous_input_at:.2f} 秒" if previous_input_at is not None else ""
        log.info(f"沿办公室{cue}前进，位置 {x:.0f}, {y:.0f}，{command[0]} {command[1]:.2f}{cadence}")
        return True

    def _confirm_interaction_arrival(self, action):
        previous, self.interaction_arrival_sample = self.interaction_arrival_sample, None
        self.action_status = "已发送交互，等待到站后重新看到任务标记"
        if self._nearby_interaction(action.interact_with, exact=True):
            return
        point, meters = quest_reading(
            self.frame[0], self._read_marker_distance, primary=True,
            read_compact_distance=lambda point: self._read_marker_distance(point, passage=True),
        )
        if point is None or meters is None or meters < action.resume_distance:
            return
        self.interaction_arrival_sample = point, meters
        if previous is None:
            return
        old_point, old_meters = previous
        if abs(meters - old_meters) <= 4 and max(abs(a - b) for a, b in zip(point, old_point)) <= 42:
            self.interaction_arrived = True
            log.info(f"到站后的任务标记已连续确认（{meters:.0f} 米），接续追踪")

    def _restore_quest_pitch(self, image):
        hint = quest_vertical_pointer(image)
        previous, self.pitch_hint = self.pitch_hint, hint
        if hint is None:
            return None
        if self.pitch_moves >= 4:
            self.action_status = "镜头俯仰已达恢复上限，等待同层任务标记"
            return False
        if previous is None or hint[2] != previous[2] or max(abs(a - b) for a, b in zip(hint[:2], previous[:2])) > 60:
            self.action_status = "等待再次确认任务箭头的垂直方向"
            return False
        amount = hint[2] * (165 if self.pitch_moves == 0 else 105)
        if not self._move_camera_or_character("pitch", amount):
            return False
        self.pitch_moves += 1
        self.pitch_hint = None
        self.steering = QuestSteering()
        self.action_status = "按已确认的任务箭头调整镜头俯仰"
        log.info(f"{self.action_status}（{amount:+}）")
        return True

    def _cross_academy_threshold(self, image):
        opening = academy_open_threshold(image)
        previous, self.exit_threshold_sample = self.exit_threshold_sample, opening
        if not opening or self.exit_threshold_walks >= 2:
            return None
        if not previous:
            self.action_status = "等待复核生研院门洞和门外路面"
            return False
        stride = .60 if self.exit_threshold_walks == 0 else .42
        if not self._move_camera_or_character("w", stride):
            return False
        self.exit_threshold_walks += 1
        self.exit_threshold_sample = None
        self.steering = QuestSteering()
        self.action_status = "生研院门洞和门外路面已确认，直行跨过门槛"
        log.info(f"{self.action_status}（{stride:.2f} 秒）")
        return True

    def _approach_academy_production_door(self, image, started):
        sill = academy_production_sill(image)
        prior_sill, self.production_sill_sample = self.production_sill_sample, sill
        if sill is not None and self.production_sill_steps < 2:
            self.production_door_sample = None
            self.production_lane_sample = self.production_lane_last_walk = None
            self.production_lane_stalls = self.production_lane_turns = 0
            arrow, stride = sill
            if (prior_sill is None or prior_sill[1] != stride
                    or max(abs(a - b) for a, b in zip(arrow, prior_sill[0])) > 36):
                self.action_status = "已看见生产区门槛，等待再次确认近处任务箭头"
                return False
            input_at = time.monotonic()
            if not self._move_camera_or_character("w", stride):
                return False
            self.production_sill_steps += 1
            self.production_sill_sample = self.production_door_last_walk = None
            self.production_door_turns = self.production_door_stalls = 0
            self._report_production_move(f"生产区门槛和近处任务箭头已确认，直行过门 {stride:.2f} 秒",
                                         started, input_at)
            return True
        if (movement := self._follow_academy_production_lane(image, started)) is not None:
            return movement
        door = academy_production_door_reading(image)
        previous, self.production_door_sample = self.production_door_sample, door
        if (door is None or previous is None or abs(door.x - previous.x) > 58
                or abs(door.y - previous.y) > 28 or abs(door.lamp_width - previous.lamp_width) > 12):
            self.action_status = "等待再次确认生研院门口的路标和门灯"
            return False
        offset = door.x - 960
        if abs(offset) > 118:
            if self.production_door_turns >= 9:
                self.action_status = "生产区门口转向未能对正"
                return False
            command = "turn", max(-270, min(270, round(offset * .55)))
            stalls = 0
        else:
            last_walk = self.production_door_last_walk
            stalled = (last_walk is not None and door.lamp_width - last_walk.lamp_width < 5
                       and abs(door.y - last_walk.y) < 16)
            stalls = self.production_door_stalls + 1 if stalled else 0
            if stalls >= 3:
                self.action_status = "已走到生产区门口，等待门打开或目标更新"
                return False
            stride = .88 if door.lamp_width < 100 else .63 if door.lamp_width < 155 else .42
            command = "w", stride
        input_at = time.monotonic()
        if not self._move_camera_or_character(*command):
            return False
        if command[0] == "turn":
            self.production_door_turns += 1
            self.production_door_last_walk = None
        else:
            self.production_door_turns = 0
            self.production_door_last_walk = door
        self.production_door_stalls = stalls
        self.production_door_sample = None
        self._report_production_move(f"生研院生产区门口（{door.x}, {door.y}），{command[0]} {command[1]}", started, input_at)
        return True

    def _follow_academy_production_lane(self, image, started):
        read_distance = self._read_production_distance
        point, distance = quest_passage_reading(
            image, read_distance, max_distance=55, recover_caps=True)
        source = "通行箭头"
        previous = self.production_lane_sample
        last_walk = self.production_lane_last_walk
        if (point is None or distance is None or not 3 <= distance <= 55
                or not 195 <= point[1] <= 545 or abs(point[0] - 960) > 230
                or (distance < 7 and (last_walk is None or last_walk[0] != source))):
            source = "目标光柱"
            tracked_point = previous[1] if previous is not None and previous[0] == source else None
            point, distance = academy_production_beam(image, read_distance, tracked_point=tracked_point)
        self.production_lane_sample = None
        if point is None or distance is None:
            return None

        self.production_door_sample = None
        self.production_lane_sample = source, point, distance
        is_beam = source == "目标光柱"
        if (previous is None or previous[0] != source
                or max(abs(a - b) for a, b in zip(point, previous[1])) > (44 if is_beam else 75)
                or abs(distance - previous[2]) > (2 if is_beam else 8)):
            self.action_status = f"等待复核生产区{source}和距离"
            return False

        if last_walk is not None and last_walk[0] != source:
            last_walk = None
        progress = last_walk is not None and distance < last_walk[1]
        offset = point[0] - 960
        if is_beam and distance <= 7 and abs(offset) > 100:
            stalls = self.production_lane_stalls + 1 if last_walk is not None and not progress else 0
            if stalls >= 2:
                self.action_status = "生产区目标光柱横移未能接近，等待重新定位"
                return False
            command = ("a" if offset < 0 else "d"), .22
        elif abs(offset) > (110 if is_beam else 106):
            if self.production_lane_turns >= 4:
                self.action_status = f"生产区{source}未能对正"
                return False
            command = "turn", round(offset * .45)
            stalls = 0
        else:
            stalls = self.production_lane_stalls + 1 if last_walk is not None and not progress else 0
            if stalls >= 2:
                self.action_status = f"生产区{source}距离未缩短，等待重新定位"
                if is_beam:
                    return False
                return None
            if is_beam:
                stride = .30 if distance <= 4 else .48 if distance <= 8 else .62
            else:
                stride = .55 if distance <= 8 else .88 if distance < 20 or not progress else 1.32
            command = "w", stride
        input_at = time.monotonic()
        if not self._move_camera_or_character(*command):
            return False
        if command[0] != "turn":
            self.production_lane_last_walk = source, distance
            self.production_lane_turns = 0
        else:
            self.production_lane_sample = self.production_lane_last_walk = None
            self.production_lane_turns += 1
        self.production_lane_stalls = stalls
        self.production_door_last_walk = None
        self.production_door_turns = self.production_door_stalls = 0
        self._report_production_move(f"生研院生产区{source}（{distance} 米），{command[0]} {command[1]}", started, input_at)
        return True

    def _read_production_distance(self, point):
        x, y = point
        crop = ((x - 17) / 1920, (y + 22) / 1080, 34 / 1920, 22 / 1080)
        previous = auto.ocr_result
        try:
            with self._crop(crop):
                auto.screenshot = production_distance_text(auto.screenshot)
                auto.perform_ocr(recognition_only=True)
                distances = {meters for _, (text, confidence) in auto.ocr_result
                             if confidence >= .92 and (meters := distance_label(text)) is not None}
        finally:
            auto.ocr_result = previous
        if len(distances) == 1:
            return distances.pop()
        return self._read_marker_distance(point, passage=True)

    def _report_production_move(self, status, started, input_at):
        previous_input_at, self.route_last_input_at = self.route_last_input_at, input_at
        cadence = f"，两次输入相隔 {input_at - previous_input_at:.2f} 秒" if previous_input_at is not None else ""
        self.action_status = status
        log.info(f"{self.action_status}，检查点 {self.route_check_seconds:.2f} 秒，"
                 f"走位判断 {input_at - started:.2f} 秒{cadence}")

    def _approach(self, action):
        started = time.monotonic()
        studio_entry = bool(action.transfer_via and "前往演播厅" in action.interact_with)
        action = self._transfer_approach(action)
        if action is None:
            return False
        if action.academy_production_door:
            return self._approach_academy_production_door(self.frame[0], started)
        if action.street_bridge and not self.street_bridge_steering.complete:
            crossing = self._follow_street_bridge()
            if crossing is not None:
                return crossing
        if (action.exit_marker or action.gate_level is not None or action.stop_after_interact) and self.spoken_to:
            self.action_status = "已发送交互，等待下一检查点"
            return False
        names = action.interact_with
        if action.resume_distance is not None and not self.interaction_arrived:
            # 到站后可能只有反向键提示，没有任务米数。重启时也可确认已到上层。
            upper_prompt = names == ("上升",) and self._nearby_interaction(("下降",), exact=True) is not None
            previous, self.lift_arrival_seen = self.lift_arrival_seen, upper_prompt
            if upper_prompt:
                self.interaction_arrival_sample = None
                self.interaction_pending = None
                self.action_status = "等待再次确认电梯到站提示"
                if previous:
                    self.interaction_arrived = True
                    log.info("电梯已到上层，连续确认「下降」提示，接续追踪")
                return False
            if self.spoken_to:
                self._confirm_interaction_arrival(action)
                return False
        tower_office = action.exit_marker and action.gate_level is None and "B7-03办公室" in names
        if tower_office:
            elevator = self._wait_for_tower_office_elevator(self.frame[0], started)
            if elevator is not None:
                return elevator
            names = tuple(name for name in names if name != "电梯")
        ticket_route = action.ferry_hall and FERRY_TICKET_CLERK in names
        ticket_marker = ticket_contact = ticket_adjacent = None
        if ticket_route:
            names = tuple(name for name in names if name != FERRY_TICKET_CLERK)
            clerk = (FERRY_TICKET_CLERK,)
            ticket_contact = self._nearby_interaction(clerk, exact=True)
            if ticket_contact is None:
                ticket_adjacent = self._adjacent_interaction(clerk)
            sticker = self._nearby_interaction(("揭下",), exact=True)
            if (ticket_contact or ticket_adjacent or sticker or self.ferry_door.counter_sample is not None
                    or self.ferry_door.counter_advances or self.ferry_door.counter_moves):
                ticket_marker = ferry_ticket_marker(
                    self.frame[0], lambda point: self._read_marker_distance(point, passage=True))
            # 通用的员工称呼只在主线目标确实就在柜台正前方时才可用。
            if ticket_marker is None or abs(ticket_marker[0] - 960) > 190:
                ticket_contact = ticket_adjacent = None
        studio_controls = names == STUDIO_CONTROLS
        if studio_controls:
            row = self._studio_interaction_row()
            name = STUDIO_CONTROLS[0]
            contact = name if row == 0 else None
            adjacent = (name, row) if row in (-1, 1) else None
        elif action.gate_level is None:
            contact = (self._anonymous_quest_contact(distance_below_prompt=True)
                       if action.anonymous_contact and action.gravity_waypoint else None)
            contact = contact or (self._nearby_interaction(names, exact=True) if action.resume_distance is not None
                                  else self._nearby_interaction(names))
            contact = contact or ticket_contact
            if contact is None and action.anonymous_contact and not action.gravity_waypoint:
                contact = self._anonymous_quest_contact()
            adjacent = None
            if contact is None:
                adjacent = (self._adjacent_interaction(names, exact=True) if action.resume_distance is not None
                            else self._adjacent_interaction(names)) or ticket_adjacent
        else:
            row = self._gate_interaction_row(action.gate_level)
            name = f"二次元 JUMP！难度{action.gate_level}"
            contact = name if row == 0 else None
            adjacent = (name, row) if row in (-1, 1) else None
            if row is not None:
                self.exit_gate_pending = None
        if contact and contact not in self.spoken_to and not (action.resume_distance and self.interaction_arrived):
            self.exit_marker_pending = None
            if self.interaction_pending != contact:
                self.interaction_pending = contact
                self.action_status = f"已停步，等待再次确认「{contact}」的交互键提示"
                return False
            if self._has_focus() and auto.press_key(cfg.get_game_hotkey("hotkey_interact", "f"), .12) is not False:
                self.spoken_to.add(contact)
                self.interaction_pending = None
                self.steering = QuestSteering()
                log.info(f"已确认交互键旁的目标「{contact}」，已发送交互")
                return True
            return False
        if adjacent in self.scrolled_to and (action.gate_level is not None or ticket_route or studio_controls):
            self.action_status = f"已停步，等待交互键切换到「{adjacent[0]}」"
            return False
        if adjacent and adjacent not in self.scrolled_to and adjacent[0] not in self.spoken_to:
            self.exit_marker_pending = None
            if self.interaction_pending != adjacent:
                self.interaction_pending = adjacent
                return False
            if self._has_focus() and auto.mouse_scroll(1, direction=adjacent[1]) is not False:
                self.scrolled_to.add(adjacent)
                self.interaction_pending = None
                log.info(f"已切换交互选项，等待确认「{adjacent[0]}」的按键提示")
                return True
            return False
        self.interaction_pending = None
        image = self.frame[0]
        if action.academy_threshold and (crossing := self._cross_academy_threshold(image)) is not None:
            return crossing
        if action.recover_pitch and (pitch := self._restore_quest_pitch(image)) is not None:
            return pitch
        if action.office_escape:
            portal_step = self._follow_office_exit(image)
            if portal_step is not None:
                return portal_step
        if action.gravity_waypoint:
            return self._follow_gravity_waypoint(image, action, started)
        if studio_controls:
            read_distance = lambda point: self._read_marker_distance(point, passage=True)
            studio = studio_console_marker(image, read_distance)
            if studio:
                return self._approach_studio_console(*studio)
            if self.studio_console_turns or self.studio_console_moves:
                marker, meters = quest_reading(image, read_distance, primary=True)
                # The target is already locked in this room. A turn can hide the ring behind the player.
                near = marker is not None and meters is not None and meters <= 5
                return self._approach_studio_console(marker if near else None, meters if near else None)
        if action.summit_platform:
            platform_move = self._follow_summit_platform(image)
            if platform_move is not None:
                return platform_move
        if action.tower_hall_stairs:
            if (crossing := self._cross_tower_hall_threshold(image)) is not None:
                return crossing
            if (stair_move := self._follow_tower_hall_stairs(image)) is not None:
                return stair_move
        if ticket_route and (ticket_marker is not None and sticker or self.ferry_door.counter_sample is not None
                             or self.ferry_door.counter_advances or self.ferry_door.counter_moves):
            return self._follow_ferry_counter(ticket_marker, action.key)
        if action.ferry_hall and (hall := self._follow_ferry_hall(image)) is not None:
            return hall
        beyond_ferry_hall = action.ferry_hall and self.ferry_door.connector.complete
        if beyond_ferry_hall:
            # 西梯之后追踪的是售票处，旧门标和重力坡都已通过。
            action = replace(action, exit_marker=False, gravity_ramp=False, ferry_hall=False)
        ordinary_exit = action.exit_marker and action.gate_level is None
        if action.street_bridge:
            stair = self._follow_street_stairs(image)
            if stair is not None:
                return stair
            lane = self._follow_street_lane(image)
            if lane is not None:
                return lane
        tower_lobby = ordinary_exit and "前台" in names
        tower_threshold = tower_lobby and tower_lobby_threshold(image)
        studio_opening = studio_entry and studio_threshold(image)
        threshold = tower_threshold or studio_opening or (action.gravity_ramp and open_exit_threshold(image))
        if action.ferry_hall and (crossing := self._cross_ferry_threshold(image, threshold)) is not None:
            return crossing
        close_beacon = close_exit_beacon(image) if ordinary_exit and not threshold else None
        if close_beacon is not None or threshold:
            if action.gravity_ramp and not self.close_exit_missing:
                self.gravity_steering = GravityRampSteering()
            self.close_exit_missing = 2
        crossing_door = ordinary_exit and (self.close_exit_missing > 0
                                           or (action.ferry_hall and self.ferry_door.aligned_distance is not None))
        if action.gravity_ramp and not crossing_door:
            path = gravity_ramp_path(image)
            if (action.ferry_hall and path is not None and not self.gravity_steering.active
                    and not path.glowing and not path.guided):
                marker, meters = quest_reading(image, lambda point: self._read_marker_distance(point, passage=True),
                                               primary=True, exit_marker=True, ordinary_exit=True)
                if (marker is not None and meters is not None and 2 <= meters <= 9
                        and 270 <= marker[1] <= 565 and path.ahead[0] + 20 <= marker[0] <= path.ahead[1] - 20):
                    # Resume on the same ramp even between its intermittent glow pulses.
                    path = replace(path, guided=True)
            tracking, command = self.gravity_steering.choose(path, action.key)
            if tracking:
                self.exit_marker_pending = self.exit_map_pending = None
                if command is None:
                    self.action_status = "等待确认重力坡道的连续路面和转场"
                    return False
                if not self._move_camera_or_character(*command):
                    return False
                self.gravity_steering.moved(command[0], path)
                self.action_status = f"沿重力坡道走位，{command[0]} {command[1]}"
                log.info(f"{self.action_status}，通行线偏移 {path.forward_offset():.0f}")
                return True
        if action.exit_marker and action.gate_level is not None:
            gate = story_exit_gate(image)
            previous, self.exit_gate_pending = self.exit_gate_pending, gate
            if gate is not None:
                self.exit_marker_pending = None
                if previous is None or max(abs(gate[0] - previous[0]), abs(gate[1] - previous[1])) > 32:
                    return False
                command = self.steering.choose(gate, None, action.key)
                if command is None:
                    self.action_status = "已定位露台机关，等待可确认的交互提示"
                    return False
                operation, amount = command
                if operation != "turn":
                    amount = min(amount, .35)
                self.action_status = f"露台机关在画面 {gate[0]:.0f}, {gate[1]:.0f}，近距离走位 {operation} {amount}"
                log.info(self.action_status)
                return self._move_camera_or_character(operation, amount)
        map_reading = (minimap_quest_reading(image, jump_gate=action.jump_gate, exit_marker=action.exit_marker)
                       if action.map_guide else None)
        guided_primary = (action.primary and action.map_guide and action.search
                          and (not names or action.resume_distance is not None)
                          and not (action.jump_gate or action.exit_marker or action.search_area or action.stairs
                                   or action.passage or action.waypoint_arrows or action.strict_primary
                                   or action.street_bridge or action.ferry_hall or action.gravity_waypoint
                                   or action.gravity_ramp))
        previous_map, self.exit_map_pending = self.exit_map_pending, map_reading
        if action.search_area:
            search_area = minimap_search_area(image)
            if search_area is not None:
                return self._follow_search_area(search_area, action.key)
        self.search_area_pending = None
        world, distance = None, None
        if action.jump_gate and (portal := story_jump_gate(image)) is not None:
            # 距离数字可能消失。此路段再用机关定位，并以 F 提示确认到达。
            step = self.steering.choose(portal, None, action.key)
            if step is not None:
                operation, amount = step
                self.action_status = f"已定位二次元机关，最近动作 {operation} {amount}"
                log.info(self.action_status)
                return self._move_camera_or_character(operation, min(amount, .44) if operation == "w" else amount)
            return False
        planter = None
        descending = exterior = False
        bar_exit = doorway = stair = uphill = stair_side = stair_key = None
        waypoint_bearing = 0
        floor_hint = None
        if action.passage:
            descending = started < self.passage_downstairs_until
            planter = restaurant_planter(image)
            stair = restaurant_stair_beacon(image)
            if stair is not None:
                uphill = restaurant_upstairs_exit(image)
            exterior = action.waypoint_arrows and restaurant_window_ahead(image)
            if uphill is None and not exterior and (action.waypoint_arrows or stair is not None or descending):
                if stairs := restaurant_stair_side(image):
                    stair_side, stair_key = stairs
            stairs = (stair_side, stair_key) if stair_key is not None else None
            previous_side, self.passage_stair_side_sample = self.passage_stair_side_sample, stairs
            previous_uphill, self.passage_uphill_sample = self.passage_uphill_sample, uphill
            if uphill is not None:
                if previous_uphill is None or max(abs(a - b) for a, b in zip(previous_uphill, uphill)) > 85:
                    return False
                if not descending:
                    self.passage_downstairs_direction = 1
                    self.passage_downstairs_scans = 0
                self.passage_downstairs_until = started + 12.0
                descending = True
            elif stair_side is not None:
                if previous_side != stairs:
                    self.action_status = "等待再次确认楼梯转角的下行方向"
                    return False
                self.passage_downstairs_until = started + 12.0
                self.passage_downstairs_direction = -1 if stair_side == "a" else 1
                descending = True
            if planter is None and not descending and stair is not None:
                planter = restaurant_planter(image, allow_clipped=True)
            previous, self.passage_planter_sample = self.passage_planter_sample, planter
            if planter and (previous is None or abs(planter[0] - previous[0]) > 90):
                return False
            if (planter and not descending and
                    (min(planter[1], previous[1]) >= 650 or (stair is not None and min(planter[1], previous[1]) >= 540))):
                # 从两帧门厅地标确认入口。低位箭头单独出现时仍按上层走位。
                self.passage_downstairs_until = started + 12.0
                self.passage_downstairs_direction = 1
                self.passage_downstairs_scans = 0
                descending = True
            if descending or planter is not None:
                self.passage_door_sample = self.passage_door_lock = None
                self.passage_door_misses = 0
            world, distance = quest_passage_reading(
                image, lambda point: self._read_marker_distance(point, passage=True),
                downstairs=descending, recover_caps=action.waypoint_arrows,
            )
            if not descending:
                floor_hint = stair
            stair = stair if descending else None
            if not descending and planter is None:
                if world and distance is not None and distance <= 4:
                    doorway = (restaurant_doorway(image, world, nearby_arch=True) if action.waypoint_arrows
                               else restaurant_doorway(image, world))
                if doorway is None and self.passage_door_lock is not None:
                    center, expires = self.passage_door_lock
                    if started < expires:
                        doorway = (restaurant_doorway(image, around=center, nearby_arch=True) if action.waypoint_arrows
                                   else restaurant_doorway(image, around=center))
                    else:
                        self.passage_door_lock = None
            previous, self.passage_door_sample = self.passage_door_sample, doorway
            if doorway is not None and (previous is None or abs(doorway - previous) > 90):
                return False
            if doorway is not None:
                self.passage_door_lock = doorway, started + 2.4
                self.passage_door_misses = 0
            elif self.passage_door_lock is not None and self.passage_door_misses < 2:
                self.passage_door_misses += 1
                self.action_status = "门框暂时离开视野，等待重新确认门厅"
                return False
            if (not descending and planter is None and doorway is None and self.passage_bar_walks < 5
                    and world and (distance is not None and distance <= 3
                                   or distance is None and abs(world[0] - 960) >= 550)):
                bar_exit = restaurant_bar_exit(image)
            previous, self.passage_bar_sample = self.passage_bar_sample, bar_exit
            if bar_exit and bar_exit != previous:
                return False
            if not action.waypoint_arrows:
                pending = world if distance is None and planter is None and doorway is None and not descending else None
                previous, self.passage_arrow_sample = self.passage_arrow_sample, pending
                if pending and (previous is None or max(abs(a - b) for a, b in zip(previous, pending)) > 55):
                    return False
        if action.waypoint_arrows and not (descending or planter is not None or doorway is not None or bar_exit):
            # 通行箭头藏在前方布景里，优先读箭头边的米数，避开灯饰和可选交互标记。
            if not action.passage:
                world, distance = quest_passage_reading(
                    image, lambda point: self._read_marker_distance(point, passage=True), recover_caps=True,
                )
            hint = floor_hint if distance is None else None
            previous_hint, self.passage_floor_hint = self.passage_floor_hint, hint
            if hint is not None and abs(hint[0] - 960) >= 135:
                self.passage_arrow_sample = None
                if previous_hint is None or max(abs(a - b) for a, b in zip(previous_hint, hint)) > 55:
                    self.action_status = "等待再次确认低处路标的朝向"
                    return False
                waypoint_bearing = (hint[0] - 960) / 3
                world = hint
            elif world is not None and distance is None and abs(world[0] - 960) >= 620:
                side = 1 if world[0] > 960 else -1
                waypoint_bearing = side * 115
                previous, self.passage_arrow_sample = self.passage_arrow_sample, side
                if previous != side:
                    self.action_status = "等待再次确认屏幕边缘的任务通行箭头"
                    return False
            else:
                self.passage_arrow_sample = None
            if distance is None and not waypoint_bearing:
                # 目的地也可能换成普通主线菱形。没有米数的候选不参与走位。
                world, distance = quest_reading(
                    image, self._read_marker_distance, primary=True,
                    read_compact_distance=lambda point: self._read_marker_distance(point, passage=True),
                )
                if distance is None:
                    world = None
        elif action.passage:
            if action.waypoint_arrows:
                self.passage_floor_hint = self.passage_arrow_sample = None
        elif close_beacon is not None:
            world = close_beacon
            distance = (self._read_marker_distance(close_beacon) if action.gravity_ramp
                        else self._read_marker_distance(close_beacon, close_exit=True))
        elif action.exit_marker or map_reading is None or abs(map_reading[0]) <= 46:
            large_exit_bearing = (ordinary_exit and map_reading is not None and map_reading[1] >= 25
                                  and abs(map_reading[0]) >= 55)
            recent_scan = (self.last_distance_scan_at is not None
                           and started - self.last_distance_scan_at < DISTANCE_SCAN_INTERVAL)
            steady_map = (map_reading is not None and previous_map is not None
                          and min(map_reading[1], previous_map[1]) >= 36
                          and abs(map_reading[1] - previous_map[1]) <= 10
                          and abs(map_reading[0] - previous_map[0]) <= 15)
            cheap_tracking = (steady_map and recent_scan and not self.steering.stalled
                              and not self.steering.detour_path and not action.search_area
                              and not action.jump_gate and not action.exit_marker)
            # 候车处的「旁听」也带米数。小地图上的主线标记还在远处时，排除近处读数。
            ferry_target_far = "等待摆渡车" in names and map_reading is not None and map_reading[1] >= 42
            world, distance = quest_reading(
                image, self._read_marker_distance, nearest=action.nearest, primary=action.primary,
                distance_labels=(self._distance_labels if action.map_guide and not large_exit_bearing
                                 and not cheap_tracking and not (recent_scan and (ordinary_exit or guided_primary))
                                 else None),
                exit_marker=action.exit_marker,
                ordinary_exit=ordinary_exit,
                previous_exit=self.exit_marker_pending if recent_scan and not large_exit_bearing else None,
                read_compact_distance=lambda point: self._read_marker_distance(point, passage=True),
                minimum_meters=6 if ferry_target_far else 0,
                strict_primary=action.strict_primary,
                guided_primary=guided_primary,
            )
        if action.passage:
            self.passage_missing_frames = self.passage_missing_frames + 1 if world is None else 0
        if beyond_ferry_hall and distance is None:
            passage_point, passage_distance = quest_passage_reading(
                image, lambda point: self._read_marker_distance(point, passage=True))
            if passage_distance is not None:
                world, distance = passage_point, passage_distance
        if action.ferry_hall and (probe := self._probe_ferry_door(image, world, distance)) is not None:
            return probe
        if tower_office and (landing := self._follow_tower_office_landing(image, world, distance)) is not None:
            return landing
        if tower_office and not self.tower_office.exited:
            crossing = self._cross_tower_office(image, world, distance, map_reading)
            if crossing is not None:
                return crossing
        if crossing_door and close_beacon is None and not threshold:
            self.close_exit_missing = max(0, self.close_exit_missing - 1)
            if world is None and map_reading is None:
                self.exit_marker_pending = None
                self.action_status = "门口标记消失，等待确认门后的目标"
                return False
        if (world is not None and (
                (action.strict_primary and distance is None)
                or (action.exit_marker and not threshold and (close_beacon is not None or distance is None or tower_lobby)))):
            previous, self.exit_marker_pending = self.exit_marker_pending, world
            tolerance = 34 if tower_lobby and distance is not None else 24
            if previous is None or max(abs(previous[0] - world[0]), abs(previous[1] - world[1])) > tolerance:
                return False
            if not (ordinary_exit or action.strict_primary):
                self.exit_marker_pending = None
        else:
            self.exit_marker_pending = None
        if action.map_guide and self.steering.renew_detours_after_progress(distance):
            log.info(f"已确认接近至 {distance:.0f} 米，为下一处障碍恢复绕行次数")
        if self.search_area_steering is not None and distance is None and map_reading is None:
            self.action_status = "等待重新看清任务搜索区"
            return False
        previous_threshold = self.exit_threshold_sample
        self.exit_threshold_sample = None
        if threshold and world is not None and abs(world[0] - 960) <= (300 if tower_threshold else 135):
            stable = previous_threshold is not None and max(abs(a - b) for a, b in zip(previous_threshold, world)) <= 32
            if (distance is not None and distance <= 3) or (distance is None and stable):
                self.exit_threshold_sample = world
                if not stable or self.exit_threshold_walks >= 2:
                    self.action_status = "等待确认已开的门和门后的任务标记"
                    return False
                stride = .76 if studio_opening else .66 if tower_threshold else .50
                if not self._move_camera_or_character("w", stride):
                    return False
                self.exit_threshold_walks += 1
                self.steering = QuestSteering()
                self.action_status = "门已打开，直行越过门槛"
                log.info(self.action_status)
                return True
        if not threshold and distance is not None and distance >= 12:
            self.exit_threshold_walks = 0
        # 箭头与近处的任务标记重叠时，小地图方位可能在左右两侧跳变。
        use_exit_view = action.exit_marker and (world is not None or (map_reading is not None and map_reading[1] < 25))
        steering = replace(self.steering)
        previous_direction = steering.search_direction
        passage_scan = False
        last_descent = self.passage_last_descent
        motion = restaurant_motion_frame(image) if descending else None
        progress = (motion is not None and self.passage_descent_frame is not None
                    and restaurant_motion_clear(self.passage_descent_frame, motion))
        carry_down = (descending and not exterior and self.passage_stair_carry > 0 and last_descent is not None
                      and last_descent[0] != "w" and (progress or
                          (last_descent[1] is not None and stair is not None
                           and max(abs(a - b) for a, b in zip(last_descent[1], stair)) >= 15)))
        if uphill is not None and abs(uphill[0] - 960) < 630:
            command = "s", .87
            self.passage_stair_carry = 3
        elif stair_key is not None:
            # 正面看到台阶立面就后退。镜头横对墙时，沿可见台阶的下行侧移动。
            command = stair_key, .84
            self.passage_stair_carry = 2
        elif carry_down:
            # 走下楼梯后窄窗逐渐离开画面。只在下行前后指示位置确实变化时续走。
            command = last_descent[0], .60
            self.passage_stair_carry -= 1
        elif planter:
            center, width = planter
            # 凹窗变宽时提前沿右缘走向下行入口，给贴着墙的转弯留出空间。
            rightward = max(0, min(width / 2 + 120, (width - 325) * 1.45))
            bearing = center + rightward - 960
            command = ("turn", round(max(-310, min(310, bearing * 1.28)))) if abs(bearing) > 130 else ("w", .58)
        elif doorway is not None:
            bearing = doorway - 960
            command = ("turn", round(max(-330, min(330, bearing * 1.30)))) if abs(bearing) > 125 else ("w", .53)
        elif descending:
            from_stair = world is None and stair is not None
            previous, self.passage_stair_sample = self.passage_stair_sample, stair if from_stair else None
            if from_stair and (previous is None or abs(stair[0] - previous[0]) > 100):
                self.action_status = "等待再次确认楼梯下行指示"
                return False
            target = world if world is not None else stair
            offset = target[0] - 960 if target else None
            facing_window = restaurant_window_ahead(image)
            if offset is not None and abs(offset) <= 135 and not facing_window:
                command = "w", .46
                self.passage_downstairs_scans = 0
            elif offset is not None and abs(offset) < 400 and not facing_window:
                self.passage_downstairs_direction = 1 if offset > 0 else -1
                command = "turn", self.passage_downstairs_direction * min(200, round(abs(offset) * .67))
            else:
                if self.passage_downstairs_scans >= 6:
                    self.passage_downstairs_until = 0.0
                    self.action_status = "下层路标丢失，重新确认门厅和上层通道"
                    return False
                command = "turn", self.passage_downstairs_direction * 210
                self.passage_downstairs_scans += 1
        elif waypoint_bearing:
            # 无距离路标只提供朝向，楼梯走位仍要获得可通行的画面证据。
            command = steering.turn_toward_exit(waypoint_bearing, action.key)
        elif bar_exit:
            command = bar_exit, .57
        elif action.passage and (world is None or (distance is not None and distance <= 2
                                                  and self.passage_near_moves >= 4)):
            if world is None and self.passage_missing_frames < 2:
                return False
            # 贴近路标后从原地搜一下入口。限制次数；席位等边缘提示不会改变方向。
            passage_scan = True
            if self.passage_near_moves >= 4:
                steering.search_direction = 1 if action.key == "d" else -1
            command = steering._scan(action.key, 210)
        elif (ordinary_exit and distance is None and map_reading is not None and map_reading[1] >= 25
                and abs(map_reading[0]) >= 55 and not steering.detour_path
                and (world is None or (abs(world[0] - 960) >= 620
                                       and (world[0] > 960) == (map_reading[0] > 0)))):
            if (previous_map is None or abs(previous_map[1] - map_reading[1]) > 7
                    or (previous_map[0] > 0) != (map_reading[0] > 0)
                    or abs(previous_map[0] - map_reading[0]) > 38):
                self.action_status = "等待再次确认入口方位"
                return False
            command = steering.turn_toward_exit(map_reading[0], action.key)
        elif guided_primary:
            command = steering.choose_guided(world, distance, map_reading, action.key, search=action.search)
        elif map_reading is not None and distance is None and not use_exit_view:
            open_world = not (action.jump_gate or action.search_area or action.stairs or action.exit_marker)
            command = steering.choose_from_map(map_reading, action.key, jump_gate=action.jump_gate,
                                               open_world=open_world)
        else:
            steering.map_turns = 0
            smooth = not (action.stairs or action.jump_gate or action.exit_marker or action.gravity_ramp)
            side = action.key
            if (action.street_bridge and not steering.detours and not steering.detour_path and steering.stalled
                    and world is not None and distance is not None):
                side = street_detour_side(image) or side
            clear_side = (tower_office_clear_side(image) if tower_office and steering.stalled
                          and world is not None and distance is not None and 3 <= distance <= 5 else None)
            command = steering.choose(world, distance, side, search=action.search, stairs=action.stairs,
                                      ordinary_exit=ordinary_exit, smooth=smooth,
                                      passage=action.passage or action.waypoint_arrows,
                                      clear_side=clear_side)
        if command is None:
            self.steering = steering
            waiting = "任务标记不清楚或绕行未能推进"
            if ordinary_exit and distance is None and steering.search_turns >= steering.max_search_turns:
                waiting = "已达到入口转向次数上限"
            if self.action_status != waiting:
                log.info(f"{waiting}，等待下一幅清晰画面")
            self.action_status = waiting
            return False
        operation, amount = command
        if action.strict_primary and operation != "turn" and distance is None:
            self.action_status = "主线星标只显示方向，等待距离或交互提示"
            return False
        descent_sample = None
        if descending and operation != "turn":
            point = world if operation == "w" and world is not None else stair
            last = self.passage_last_descent
            same_move = last is not None and last[0] == operation
            if motion is not None and self.passage_descent_frame is not None:
                stalled = same_move and not progress
            else:
                stalled = (same_move and point is not None and last[1] is not None
                           and max(abs(a - b) for a, b in zip(last[1], point)) < 18)
            self.passage_descent_stalls = self.passage_descent_stalls + 1 if stalled else 0
            if self.passage_descent_stalls >= 1 and operation == stair_key:
                correction = self.passage_descent_corrections
                if correction >= 4:
                    self.action_status = "台阶走位仍受阻，等待可靠的下行线索"
                    return False
                sign = -1 if stair_side == "a" else 1
                if correction < 2:
                    alternate = stair_side if stair_key == "s" else "s"
                    operation = alternate if correction == 0 else ("d" if stair_side == "a" else "a")
                    amount = .48
                else:
                    operation, amount = "turn", sign * 1550
                self.passage_descent_corrections += 1
                self.passage_descent_stalls = 0
            elif self.passage_descent_stalls >= 2:
                if self.passage_descent_corrections >= 3:
                    self.action_status = "台阶走位仍受阻，等待可靠的下行线索"
                    return False
                # 标记连续三次没有变动。沿梯道弯向做一次修正，再重新看台阶。
                sign = -1 if operation == "a" or (operation == "s" and uphill is not None and uphill[0] < 960) else 1
                operation, amount = "turn", sign * 420
                self.passage_descent_corrections += 1
                self.passage_descent_stalls = 0
            if operation != "turn":
                descent_sample = operation, point
        if (action.passage and distance is None and not waypoint_bearing and not passage_scan and not descending
                and planter is None and doorway is None and not bar_exit and world is not None):
            if operation == "turn":
                limit = 185 if abs(world[0] - 960) >= 600 else 110
                amount = max(-limit, min(limit, amount))
            else:
                amount = min(amount, .55)
        if action.exit_marker and distance is None and operation == "w" and not steering.detours:
            amount = min(amount, .62 if close_beacon is not None else .52)
        input_at = time.monotonic()
        if not self._move_camera_or_character(operation, amount):
            return False
        if action.passage:
            self.passage_last_descent = descent_sample
            self.passage_descent_frame = motion if descent_sample is not None else None
            if operation == "turn":
                # A post-turn beacon shift is camera motion and cannot justify another reverse step.
                self.passage_stair_carry = 0
                self.passage_stair_sample = self.passage_uphill_sample = self.passage_stair_side_sample = None
        if action.passage and not passage_scan:
            if bar_exit:
                self.passage_bar_walks += 1
                self.passage_near_moves = 0
                steering.stalled = 0
                steering.last_move = None
            elif distance is not None and distance <= 2 and planter is None and operation != "turn":
                self.passage_near_moves += 1
            elif (distance is not None and distance >= 4) or planter:
                self.passage_near_moves = 0
        input_time = time.monotonic() - input_at
        previous_input_at, self.route_last_input_at = self.route_last_input_at, input_at
        self.steering = steering
        self.action_status = f"已定位任务标记，最近动作 {operation} {amount}"
        self._steer_probe += 1
        reversed_at_exit = ordinary_exit and operation == "turn" and world is not None and distance is None and (
            previous_direction == -steering.search_direction and previous_direction != 0
        )
        if (action.passage or close_beacon is not None or self._steer_probe % 5 == 1
                or operation in ("a", "d", "s") or reversed_at_exit):
            metric = f"{distance:.0f}" if distance is not None else "未知"
            point = f"{world[0]:.0f}, {world[1]:.0f}" if world else "暂不可见"
            if map_reading is not None:
                point += f"，小地图方位 {map_reading[0]:.0f}°"
            cadence = f"，两次输入相隔 {input_at - previous_input_at:.2f} 秒" if previous_input_at is not None else ""
            scene = f"凹窗（{planter[0]:.0f}，宽 {planter[1]}），" if planter else "搜通道，" if passage_scan else ""
            if descending:
                stair_note = f"脚边指示 {stair[0]}，" if stair is not None and world is None else ""
                if uphill is not None:
                    stair_note += f"确认上行梯口在 {uphill[0]}，"
                elif stair_side is not None:
                    stair_note += f"沿可见台阶向{'左' if stair_side == 'a' else '右'}，"
                scene = f"下行交接，{scene}{stair_note}"
            elif bar_exit:
                scene = "沿吧台外侧绕行，"
            elif doorway is not None:
                scene = f"对准门口（{doorway:.0f}），"
            log.info(f"追踪目标（画面 {point}，游戏距离 {metric} 米），{scene}{operation} {amount}，"
                     f"截图 {self.route_capture_seconds:.2f} 秒，检查点 {self.route_check_seconds:.2f} 秒，"
                     f"走位判断 {input_at - started:.2f} 秒，输入 {input_time:.2f} 秒{cadence}")
        return True

    def _follow_gravity_waypoint(self, image, action, started):
        point = gravity_waypoint_reading(image)
        previous, self.gravity_waypoint = self.gravity_waypoint, point
        floor_marker = studio_floor_quest_marker(image) if point is None else None
        last_marker, self.gravity_floor_marker = self.gravity_floor_marker, floor_marker
        if floor_marker is not None:
            if last_marker is None or max(abs(a - b) for a, b in zip(last_marker, floor_marker)) > 42:
                self.action_status = "等待确认翻转后的同层任务标记"
                return False
            if self.gravity_waypoint_moves >= 24:
                self.action_status = "已达到演播厅同层走位上限"
                return False
            self.gravity_steering = GravityRampSteering()
            self.gravity_entrance = self.gravity_entrance_last_walk = None
            self.gravity_entrance_last_input = None
            self.gravity_entrance_orbit_side = None
            x, y = floor_marker
            offset = x - 960
            if abs(offset) > 105:
                command = "turn", round(max(-225, min(225, offset * .70)))
            else:
                command = "w", .42 if y >= 570 else .68
            if not self._move_camera_or_character(*command):
                return False
            self.gravity_waypoint_moves += 1
            self.action_status = f"追踪同层任务标记（{x}，{y}），{command[0]} {command[1]}"
            log.info(self.action_status)
            return True
        entrance = gravity_ramp_entrance(image)
        # A separate lip and flat floor mean we're still at the entrance. Do not
        # let a glowing side wall and a centered elevated pin take over the walk.
        path = gravity_ramp_path(image) if entrance is None else None
        if path is not None and not self.gravity_steering.active:
            aligned_pin = point is not None and not point[2] and all(
                left - 52 <= point[0] <= right + 52 for left, right in (path.near, path.ahead))
            # When the verified foot passes into the foreground, the continuous surface takes over.
            last_foot = self.gravity_entrance_last_walk
            at_entrance = last_foot is not None and last_foot.y >= 700 and all(
                left - 52 <= last_foot.x <= right + 52 for left, right in (path.near, path.ahead))
            if at_entrance and abs(path.forward_offset()) <= 120:
                path = replace(path, guided=True)
            elif not aligned_pin:
                path = None
        if entrance is not None:
            self.gravity_steering = GravityRampSteering()
            self.gravity_entrance_missing = 0
        tracking, command = self.gravity_steering.choose(path, action.key)
        searching = False
        approaching_entrance = False
        recovering_entrance = False
        orbit_side = None
        if tracking:
            if command is None:
                self.action_status = "等待确认重力坡道的连续路面和转场"
                return False
            label = "沿重力坡道"
        elif entrance is not None:
            prior_entrance, self.gravity_entrance = self.gravity_entrance, entrance
            if prior_entrance is None or not entrance.agrees_with(prior_entrance):
                self.action_status = "已找到重力坡脚，等待再次确认坡脚位置"
                return False
            if self.gravity_waypoint_moves >= 24 or self.gravity_entrance_stalls >= 2:
                self.action_status = "重力坡脚走位没有推进，已停止尝试"
                return False
            x, y = entrance.x, entrance.y
            offset = x - 960
            rise = entrance.uphill_x - x
            last = self.gravity_entrance_last_input
            if last is not None:
                previous_entrance = last[2]
                drift = max(abs(x - previous_entrance.x), abs(y - previous_entrance.y),
                            abs(entrance.uphill_x - previous_entrance.uphill_x))
                if drift < 15:
                    self.gravity_entrance_stalls += 1
                else:
                    self.gravity_entrance_stalls = 0
            if last is not None and self.gravity_entrance_stalls and last[0] in ("a", "d"):
                command = "s", .34
            elif y >= 730 and abs(rise) > 345:
                # From the side, the curved panel is not the entrance. Move to
                # the flat end before turning the camera along the uphill axis.
                side = "a" if rise > 0 else "d"
                if self.gravity_entrance_orbit_side is None and abs(offset) <= 125:
                    command = side, .43
                    orbit_side = side
                else:
                    command = "turn", round(max(-340, min(340, rise * .65)))
            elif self.gravity_entrance_orbit_side is not None and abs(rise) > 230 and abs(offset) <= 310:
                command = "turn", round(max(-275, min(275, rise * .66)))
            elif y >= 750 and abs(offset) > 88:
                command = ("a" if offset < 0 else "d"), min(.46, .15 + abs(offset) / 1350)
            elif abs(offset) > (88 if y >= 750 else 78):
                command = "turn", round(max(-165, min(165, offset * .58)))
            elif last is not None and self.gravity_entrance_stalls and abs(rise) > 180:
                command = "turn", round(max(-180, min(180, rise * .48)))
            else:
                command = "w", .43 if abs(rise) > 180 else .76 if y >= 820 else .61
            label = f"对齐重力坡脚（{x}，{y}），坡向 {entrance.uphill_x}"
            approaching_entrance = True
        elif self.gravity_entrance_last_input is not None:
            self.gravity_entrance = None
            self.gravity_entrance_missing += 1
            if self.gravity_entrance_missing <= 2:
                self.action_status = "坡脚暂时离开画面，等待镜头稳定"
                return False
            if self.gravity_entrance_recoveries >= 2:
                self.action_status = "坡脚位置仍未确认，已停止恢复动作"
                return False
            operation, amount, last_foot = self.gravity_entrance_last_input
            if self.gravity_entrance_orbit_side is not None and operation in ("a", "d"):
                direction = 1 if self.gravity_entrance_orbit_side == "a" else -1
                command = "turn", direction * 245
            elif operation == "turn":
                command = "turn", round(-amount * .70)
            elif operation in ("a", "d"):
                command = ("d" if operation == "a" else "a"), .20
            else:
                command = "s", .23
            label = f"回到最近确认的坡脚附近（{last_foot.x}，{last_foot.y}）"
            recovering_entrance = True
        else:
            if self.gravity_entrance is not None:
                self.gravity_entrance = None
                self.action_status = "坡脚短暂离开画面，等待确认坡面"
                return False
            stable = (point is not None and previous is not None and point[2] == previous[2] and
                      max(abs(point[0] - previous[0]), abs(point[1] - previous[1])) <= 36)
            elevated = stable and point[1] <= 260
            lost_in_scan = point is None and previous is None and self.gravity_waypoint_scans > 0
            if elevated or lost_in_scan:
                if self.gravity_waypoint_scans >= 8:
                    self.action_status = "高处路标下方未确认坡脚，已停止试探走位"
                    return False
                searching = True
                if elevated and self.gravity_waypoint_last_walk is not None:
                    command = "s", min(.44, self.gravity_waypoint_last_walk)
                    label = "路标升高，退回上一步重新确认坡脚"
                else:
                    command = "turn", 135 if action.key == "d" else -135
                    label = "转向寻找通往高处路标的坡脚"
            elif not stable:
                self.action_status = "等待确认重力坡道的中途路标"
                return False
            else:
                if self.gravity_waypoint_moves >= 24:
                    self.action_status = "已达到中途路标跟随上限"
                    return False
                x, y, edge = point
                offset = x - 960
                if edge or abs(offset) > 125:
                    command = "turn", round(max(-165, min(165, offset * .43)))
                else:
                    command = "w", .42 if y > 620 else .66
                label = f"重力坡道中途路标（{x:.0f}, {y:.0f}）"
        input_at = time.monotonic()
        if not self._move_camera_or_character(*command):
            return False
        if tracking:
            self.gravity_steering.moved(command[0], path)
            self.gravity_waypoint_last_walk = None
            self.gravity_entrance = self.gravity_entrance_last_walk = None
            self.gravity_entrance_last_input = None
            self.gravity_entrance_recoveries = 0
            self.gravity_entrance_orbit_side = None
        elif approaching_entrance:
            self.gravity_waypoint_moves += 1
            self.gravity_waypoint_last_walk = None
            self.gravity_entrance_last_input = *command, entrance
            self.gravity_entrance_last_walk = entrance if command[0] == "w" else None
            if orbit_side is not None:
                self.gravity_entrance_orbit_side = orbit_side
        elif recovering_entrance:
            self.gravity_entrance_missing = 0
            self.gravity_entrance_recoveries += 1
            self.gravity_entrance_last_walk = None
            self.gravity_entrance_last_input = *command, last_foot
        elif searching:
            self.gravity_waypoint_scans += 1
            self.gravity_waypoint_last_walk = None
        else:
            self.gravity_waypoint_moves += 1
            self.gravity_waypoint_last_walk = command[1] if command[0] == "w" else None
        self.action_status = f"{label}，{command[0]} {command[1]}"
        log.info(f"{self.action_status}，截图 {self.route_capture_seconds:.2f} 秒，"
                 f"检查点 {self.route_check_seconds:.2f} 秒，走位判断 {input_at - started:.2f} 秒")
        return True

    def _follow_street_bridge(self):
        tracker = self.street_bridge_steering
        reading = street_bridge_reading(self.frame[0])
        owns_movement, command = tracker.choose(reading)
        if not owns_movement:
            if tracker.complete:
                log.info("已穿过连接桥并转入西侧主路，恢复追踪任务标记")
            return None
        if command is None:
            self.action_status = "连接桥暂未确认可走的方向，等待下一帧"
            return False
        operation, amount = command
        if not self._move_camera_or_character(operation, amount):
            return False
        tracker.moved(reading, operation)
        self.action_status = f"连接桥相对位置（{reading.x}, {reading.y}），走位 {operation} {amount}"
        log.info(self.action_status)
        return True

    def _follow_street_lane(self, image):
        tracker = self.street_lane_steering
        reading = street_lane_reading(image)
        owns_movement, command = tracker.choose(reading)
        if not owns_movement:
            return None
        if command is None:
            self.action_status = "等待确认花坛外侧通路"
            return False
        operation, amount = command
        if not self._move_camera_or_character(operation, amount):
            return False
        tracker.moved(operation)
        self.action_status = f"沿花坛外侧通路（相对方向 {reading.bearing:.0f}°），{operation} {amount}"
        log.info(self.action_status)
        return True

    def _follow_street_stairs(self, image):
        if self.street_stair_steps >= 3:
            return None
        reading = street_stair_reading(image)
        previous, self.street_stair_pending = self.street_stair_pending, reading
        if reading is None:
            return None
        if previous is None or max(abs(reading[0] - previous[0]), abs(reading[1] - previous[1])) > 45:
            self.action_status = "等待再次确认上层任务标记和双侧踏步灯"
            return False
        if not self._move_camera_or_character("w", 1.05):
            return False
        self.street_stair_steps += 1
        self.action_status = "已确认上层目标和脚前楼梯，沿踏步直行"
        log.info(self.action_status)
        return True

    def _follow_search_area(self, reading, side):
        bearing, radius = reading
        previous, self.search_area_pending = self.search_area_pending, reading
        if previous is None or abs(previous[1] - radius) > 7:
            return False
        if (bearing is None) != (previous[0] is None):
            return False
        if bearing is not None and abs((bearing - previous[0] + 180) % 360 - 180) > 12:
            return False
        if self.search_area_steering is None:
            self.search_area_steering = QuestSteering(max_detours=4, max_search_turns=10)
        steering = self.search_area_steering
        steering.renew_detours_after_progress(radius)
        command = steering.choose_from_map(reading, side, search_area=True)
        if command is None:
            self.action_status = "任务搜索区暂未找到可确认的目标，等待画面变化"
            return False
        self.search_area_pending = None
        operation, amount = command
        direction = "未知" if bearing is None else f"{bearing:.0f}°"
        self.action_status = f"任务搜索区（方位 {direction}，小地图距离 {radius:.0f}），{operation} {amount}"
        log.info(self.action_status)
        return self._move_camera_or_character(operation, amount)

    def _move_camera_or_character(self, operation, amount):
        if not self._has_focus():
            return False
        if operation in ("turn", "pitch"):
            dx, dy = (amount, 0) if operation == "turn" else (0, amount)
            handler = auto.input_handler
            if handler.is_background and self.steer_action is None:
                return handler.mouse_move_relative(dx, dy) is not False
            from module.automation.windows_input import WindowsInputApi
            pause_ctl.check_stop()
            WindowsInputApi().mouse_move_relative(dx, dy)
            return True
        return auto.press_key(operation, amount) is not False

    def _terrace_return_board(self):
        return bool(self._match(TERRACE_WINDOW_INSTRUCTION) and self._match(TERRACE_WINDOW_BACK))

    def _terrace_swap_windows(self):
        order = terrace_window_order(self.frame[0])
        previous, self.terrace_return_window_pending = self.terrace_return_window_pending, order
        if order is None or order != previous or not self._terrace_input_ready():
            return False
        if order == ("up", "down") and not self.terrace_return_window_dragged:
            # Sample well inside the two confirmed windows.
            def point(center):
                return ((center[0] + random.randint(-4, 4)) / 960, (center[1] + random.randint(-4, 4)) / 540)

            self.terrace_return_window_dragged = True
            if auto.drag_mouse(point(TERRACE_WINDOW_TOP_LEFT), point(TERRACE_WINDOW_BOTTOM),
                               duration=.66, end_pause=.18, take_screenshot=False):
                self.action_status = "已拖动左上视窗到下方，等待冲刺球位置确认"
                log.info(self.action_status)
                return True
        if order == ("down", "up") and not self.terrace_return_window_saved:
            self.terrace_return_window_saved = True
            if self._click(self._match(TERRACE_WINDOW_BACK)):
                self.action_status = "已确认下方视窗是向上冲刺球，点击返回保存"
                log.info(self.action_status)
                return True
        return False

    def _terrace_leave(self):
        if self._terrace_return_board():
            self.terrace_return_pending_prompt = None
            self.terrace_return_exit_pending = None
            return self._terrace_swap_windows()
        self.terrace_return_window_pending = None
        if not all(self._match(landmark) for landmark in (JUMP_TITLE, JUMP_BUTTON, TERRACE_DASH_BUTTON)):
            self.terrace_return_pending_prompt = None
            self.terrace_return_takeoff_pending = None
            self.terrace_return_exit_pending = None
            return False
        image = self.frame[0] if self.frame else None
        takeoff = terrace_return_takeoff(image) if image is not None else None
        if takeoff is not None:
            self.terrace_return_pending_prompt = None
            self.terrace_return_exit_pending = None
            return self._terrace_return_cross_gap(takeoff)
        self.terrace_return_takeoff_pending = None
        exit_reading = terrace_return_exit(image, expected_pipe=self.terrace_return_exit_pipe) if image is not None else None
        if has_prompt := self._match(INTERACT_KEY):
            targets = TERRACE_RETURN_CONSOLE_PROMPT + TERRACE_RETURN_TREASURE_PROMPT
            if exit_reading is not None:
                targets += TERRACE_RETURN_EXIT_PROMPT
            target = self._nearby_interaction(targets, exact=True)
            if target is not None:
                self.terrace_return_exit_pending = None
                return self._terrace_return_interact(target)
        self.terrace_return_pending_prompt = None
        if exit_reading is not None and not has_prompt:
            return self._terrace_return_follow_exit(exit_reading)
        self.terrace_return_exit_pending = None
        if has_prompt:
            prompt = tuple(self._labels(GATE_PROMPT_CROP))
            if prompt and prompt != self.terrace_return_prompt:
                log.info(f"露台返回关交互：{' / '.join(prompt)}")
            self.terrace_return_prompt = prompt
            return False
        if (self.terrace_return_sent or self.terrace_return_window_saved
                or self.terrace_return_launches or self.terrace_return_exit_walks):
            self.action_status = "等待确认换窗、起跳或右岸出口的结果"
            return False
        if self.terrace_return_steps >= 14:
            self.action_status = "已达到露台轨道走位次数上限"
            return False
        image = self.frame[0]
        console = terrace_return_console(image)
        if console is not None and -.09 <= (offset := console - .4375) <= .09:
            if abs(offset) <= .018:
                self.action_status = "已到达换窗控制台，等待交互提示"
                return False
            direction = "d" if offset > 0 else "a"
            duration = min(.27, max(.10, abs(offset) * 4.6))
        elif terrace_return_track(image):
            direction, duration = "d", .34 if console is not None else .55
        else:
            self.action_status = "等待确认控制台前方的轨道"
            return False
        if not self._terrace_hold_direction(direction, duration):
            return False
        self.terrace_return_steps += 1
        self.action_status = f"露台轨道走位 {direction} {duration:.2f}s（第 {self.terrace_return_steps} 次）"
        log.info(self.action_status)
        return True

    def _terrace_return_interact(self, target):
        for names, kind, waiting_for in (
            (TERRACE_RETURN_CONSOLE_PROMPT, "console", "视窗机关界面"),
            (TERRACE_RETURN_TREASURE_PROMPT, "treasure", "战利品回执"),
            (TERRACE_RETURN_EXIT_PROMPT, "exit", "主线目标更新"),
        ):
            if target in names:
                break
        else:
            return False
        previous, self.terrace_return_pending_prompt = self.terrace_return_pending_prompt, target
        if previous != target or kind in self.terrace_return_sent or not self._terrace_input_ready():
            return False
        if auto.press_key(cfg.get_game_hotkey("hotkey_interact", "f"), .12) is False:
            return False
        self.terrace_return_sent.add(kind)
        self.terrace_return_pending_prompt = None
        self.action_status = f"已交互「{target}」，等待{waiting_for}"
        log.info(self.action_status)
        return True

    def _terrace_return_follow_exit(self, reading):
        previous, self.terrace_return_exit_pending = self.terrace_return_exit_pending, reading
        distance = reading.distance
        if not reading.matches(previous):
            self.action_status = "正在确认右岸管口和轨道上的角色位置"
            return False
        if "exit" in self.terrace_return_sent or self.terrace_return_exit_walks >= 4 or distance < -4:
            return False
        last = self.terrace_return_exit_last_distance
        if last is not None and last - distance < 5:
            self.action_status = "等待画面确认角色向右岸出口前进"
            return False
        duration = min(.65, max(.16, (distance - 5) / 125))
        if not self._terrace_hold_direction("d", duration):
            return False
        self.terrace_return_exit_pending = None
        self.terrace_return_exit_pipe = reading.pipe
        self.terrace_return_exit_last_distance = distance
        self.terrace_return_exit_walks += 1
        self.action_status = f"沿右岸轨道接近发光管口（走位 {duration:.2f}s）"
        log.info(self.action_status)
        return True

    def _terrace_return_cross_gap(self, takeoff):
        previous = self.terrace_return_takeoff_pending
        self.terrace_return_takeoff_pending = takeoff
        if not takeoff.matches(previous):
            self.action_status = "正在确认左侧平台边缘和冲刺球后的金币引导"
            return False
        offset = takeoff.distance
        if self.terrace_return_distance_before_walk is not None:
            progress = self.terrace_return_distance_before_walk - offset
            if progress < 5:
                self.action_status = "等待画面确认角色靠近起跳边缘"
                return False
            self.terrace_return_distance_before_walk = None
        if offset > 39:
            if self.terrace_return_aligns >= 4:
                self.action_status = "露台起跳台对准次数已用完"
                return False
            seconds = min(.34, max(.12, (offset - 24) / 245))
            if not self._terrace_hold_direction("d", seconds):
                return False
            self.terrace_return_aligns += 1
            self.terrace_return_takeoff_pending = None
            self.terrace_return_distance_before_walk = offset
            self.action_status = f"向右靠近起跳点（距平台边缘 {offset:.0f}，走位 {seconds:.2f}s）"
            log.info(self.action_status)
            return True
        if offset < 7 or self.terrace_return_launches >= 2 or not self._terrace_input_ready():
            return False
        before = self.frame[0]
        trace = self._terrace_return_orb_jump()
        if trace is None:
            return False
        self.terrace_return_launches += 1
        self.terrace_return_takeoff_pending = None
        self.action_status = f"已向右二段跳接近首颗冲刺球，等待落点（第 {self.terrace_return_launches} 次）"
        log.info(self.action_status)
        self._record_terrace_dash(before, "return-orb", self.terrace_return_launches,
                                  left=.002, right=.999, flight=trace, landing=True)
        return True

    def _terrace_return_orb_jump(self):
        from pyautogui import keyDown, keyUp

        def wait_until(deadline):
            while self._terrace_input_ready():
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return True
                time.sleep(min(.019, remaining))
            return False

        if not self._terrace_input_ready():
            return None
        jump_box = self._relative_box(.878, .701, .032, .034)
        start = time.monotonic()
        reserve_jump = .44 + .09 * self.terrace_return_launches
        trace = []
        keyDown("d", _pause=False)
        try:
            if not self._click(jump_box):
                return None
            for phase, delay in (("rise", .22), ("reserve", reserve_jump), ("crossing", .88), ("orb-level", 1.09)):
                if not wait_until(start + delay):
                    return None
                frame = Screenshot.take_screenshot(auto.window_title)
                if frame:
                    trace.append((phase, frame[0]))
                if phase == "reserve" and (not self._terrace_input_ready() or not self._click(jump_box)):
                    return None
            return trace
        finally:
            keyUp("d", _pause=False)

    def _terrace_jump(self):
        if not all(self._match(landmark) for landmark in (JUMP_TITLE, JUMP_BUTTON, TERRACE_DASH_BUTTON)):
            self.terrace_portal_pending = None
            self.terrace_deck_pending = self.terrace_pickup_pending = None
            self.terrace_upgrade_pending = self.terrace_upgrade_portal_pending = None
            self.terrace_shaft_pending = self.terrace_shaft_platform_pending = None
            self.terrace_shaft_fork_pending = None
            self.terrace_shaft_crown_pending = None
            self.terrace_shaft_ice_pending = None
            self.terrace_shaft_portal_pending = None
            self.terrace_roof_pipe_pending = None
            return False
        roof_pipe = terrace_roof_pipe(self.frame[0])
        if roof_pipe is not None:
            return self._terrace_reach_roof_pipe(roof_pipe)
        self.terrace_roof_pipe_pending = None
        if self.terrace_roof_pipe_moves or self.terrace_roof_exit_attempts:
            self.action_status = "等待露台蓝色阶梯的落点或新的任务目标"
            return False
        shaft_portal = terrace_shaft_portal(self.frame[0])
        if shaft_portal is None and self.terrace_shaft_ice_launches and not self.terrace_shaft_portal_interacted:
            shaft_portal = terrace_portal(self.frame[0])
        if shaft_portal is not None:
            self.terrace_shaft_ice_pending = None
            return self._terrace_enter_shaft_portal(shaft_portal)
        self.terrace_shaft_portal_pending = None
        if self.terrace_shaft_portal_interacted:
            self.action_status = "正在确认竖井传送门的落点"
            return False
        ice = terrace_shaft_ice(self.frame[0])
        if ice is not None:
            self.terrace_shaft_crown_pending = self.terrace_shaft_platform_pending = None
            return self._terrace_cross_shaft_ice(ice)
        self.terrace_shaft_ice_pending = None
        crown = terrace_shaft_crown(self.frame[0])
        if crown is not None:
            self.terrace_shaft_platform_pending = self.terrace_shaft_fork_pending = None
            return self._terrace_cross_shaft_crown(crown)
        self.terrace_shaft_crown_pending = None
        shaft_fork = terrace_shaft_fork(self.frame[0])
        if shaft_fork is not None:
            self.terrace_shaft_pending = self.terrace_shaft_platform_pending = None
            return self._terrace_cross_shaft_fork(shaft_fork)
        self.terrace_shaft_fork_pending = None
        shaft_platform = terrace_shaft_platform(self.frame[0])
        if shaft_platform is not None:
            self.terrace_shaft_pending = None
            return self._terrace_cross_shaft_platform(shaft_platform)
        self.terrace_shaft_platform_pending = None
        shaft = terrace_shaft_entry(self.frame[0])
        if shaft is not None:
            return self._terrace_launch_shaft(shaft)
        self.terrace_shaft_pending = None
        if (self.terrace_shaft_launches or self.terrace_shaft_aligns
                or self.terrace_shaft_platform_launches or self.terrace_shaft_platform_aligns
                or self.terrace_shaft_boost_launches or self.terrace_shaft_boost_aligns
                or self.terrace_shaft_fork_launches or self.terrace_shaft_crown_launches
                or self.terrace_shaft_ice_aligns or self.terrace_shaft_ice_launches):
            self.action_status = "正在确认露台竖井短冲刺后的落点"
            return False
        upgraded_portal = terrace_upgrade_portal(self.frame[0])
        if upgraded_portal is not None:
            return self._terrace_enter_upgrade_portal(upgraded_portal)
        self.terrace_upgrade_portal_pending = None
        upgraded_gate = terrace_upgrade_gate(self.frame[0])
        if upgraded_gate is not None:
            return self._terrace_cross_upgrade_gate(upgraded_gate)
        self.terrace_upgrade_pending = None
        if self.terrace_upgrade_dashes and not self.terrace_upgrade_portal_interacted:
            self.action_status = "正在确认橙色平台上冲后的落点"
            return False
        portal = terrace_portal(self.frame[0])
        if portal is not None:
            return self._terrace_enter_portal(portal)
        self.terrace_portal_pending = None
        pickup = terrace_deck_pickup(self.frame[0])
        if pickup is not None:
            self.terrace_deck_pending = None
            return self._terrace_reach_deck_pickup(pickup)
        self.terrace_pickup_pending = None
        if self.terrace_pickup_walks or self.terrace_pickup_jumps:
            self.action_status = "等待确认升级道具和橙色平台的位置"
            return False
        deck = terrace_deck_marker(self.frame[0])
        if deck is not None:
            return self._terrace_cross_deck(deck)
        self.terrace_deck_pending = None
        if self.terrace_deck_moves:
            self.action_status = "等待识别露台第二段的下一个机关"
            return False
        if self.terrace_portal_walks or self.terrace_portal_interacted:
            self.action_status = "等待确认露台出口传送"
            return False
        lift = terrace_orb_lift(self.frame[0])
        if lift is not None:
            return self._terrace_launch_from_springs(lift)
        orb_wall = terrace_orb_wall(self.frame[0])
        if orb_wall is not None:
            return self._terrace_dash_orb_wall(orb_wall)
        self.terrace_orb_wall_pending = None
        launch = terrace_orb_platform(self.frame[0])
        if launch is not None:
            return self._terrace_reach_orb(launch)
        if self.terrace_orb_moves or self.terrace_orb_wall_dashes:
            self.action_status = "正在确认冲刺球弹射后的落点"
            return False
        exit_wall = terrace_exit_wall(self.frame[0])
        if exit_wall is not None:
            if exit_wall.wall[2] < 972:
                return self._terrace_approach_exit_wall(exit_wall.wall[2])
            return self._terrace_jump_exit_wall(exit_wall)
        if self.terrace_exit_approaches or self.terrace_exit_jumps:
            self.action_status = "等待重新定位木地板上的蓝灰墙"
            return False
        if terrace_arc_surface(self.frame[0]):
            self.terrace_spring_started = True
            return self._terrace_follow_arc()
        arc_base = terrace_arc_base(self.frame[0])
        if arc_base is not None:
            self.terrace_spring_started = True
            return self._terrace_enter_arc(arc_base)
        if terrace_roof_channel(self.frame[0]) is not None:
            self.terrace_spring_started = True
            return self._terrace_clear_roof()
        if not self.terrace_spring_started:
            wall = terrace_jump_wall(self.frame[0])
            if wall is not None:
                return self._terrace_pass_tutorial_wall(wall)
            base = terrace_jump_base(self.frame[0])
            if base is not None and base <= 1200:
                return self._terrace_pass_base(base)
        spring_wall = terrace_spring_wall(self.frame[0], recovering=self.terrace_spring_started)
        if spring_wall is not None:
            self.terrace_spring_started = True
            return self._terrace_wait_for_bounce(spring_wall)
        air_wall = terrace_air_wall(self.frame[0])
        if air_wall is not None:
            self.terrace_spring_started = True
            if air_wall.ready_to_dash:
                return self._terrace_dash_from_bounce(self.frame, air_wall)
            if air_wall.height is not None and -75 <= air_wall.height < 126:
                return self._terrace_jump_from_wall()
        if self.terrace_spring_started:
            self.action_status = "等待重新识别弹板或灰墙上的冲刺位置"
            return False
        return self._terrace_first_spring()

    def _terrace_enter_upgrade_portal(self, portal):
        if self.terrace_upgrade_portal_interacted:
            return False
        contact = self._nearby_interaction(TERRACE_PORTAL_PROMPTS, exact=True)
        previous = self.terrace_upgrade_portal_pending
        self.terrace_upgrade_portal_pending = portal if contact else None
        if not contact or previous is None or any(abs(a - b) > 12 for a, b in zip(previous, portal)):
            self.action_status = "正在确认橙色平台上的传送键提示"
            return False
        if not self._terrace_input_ready():
            return False
        self.terrace_upgrade_portal_interacted = auto.press_key(cfg.get_game_hotkey("hotkey_interact", "f"), .12) is not False
        if self.terrace_upgrade_portal_interacted:
            log.info("已与橙色平台上的传送门交互，等待下一段落点")
        return self.terrace_upgrade_portal_interacted

    def _terrace_cross_upgrade_gate(self, reading):
        previous = self.terrace_upgrade_pending
        self.terrace_upgrade_pending = reading
        if (previous is None or abs(previous.door[0] - reading.door[0]) > 12
                or abs(previous.floor[2] - reading.floor[2]) > 12):
            self.action_status = "正在确认升级后的橙色平台和传送门"
            return False
        center = 960  # 此处在平台上静止时，镜头会把角色置于画面中间。
        left, right, _ = reading.floor
        if not left + 28 <= center <= right - 28:
            return False
        offset = reading.door[0] - center
        if abs(offset) > 42:
            if self.terrace_upgrade_aligns >= 5:
                return False
            if not self._terrace_hold_direction("a" if offset < 0 else "d", min(.31, abs(offset) / 475)):
                return False
            self.terrace_upgrade_pending = None
            self.terrace_upgrade_aligns += 1
            return True
        if self.terrace_upgrade_dashes >= 3:
            self.action_status = "上冲后仍在橙色平台下方，已达到尝试上限"
            return False
        before = self.frame[0]
        if not self._terrace_double_jump(.12 + .08 * self.terrace_upgrade_dashes):
            return False
        time.sleep(.16)
        aimed = self._hold_terrace_dash_up()
        self.terrace_upgrade_pending = None
        if aimed is None:
            return False
        self.terrace_upgrade_dashes += 1
        log.info(f"已在橙色起跳平台下方二段跳并向上冲刺（传送门横坐标 {reading.door[0]}）")
        self._record_terrace_dash(before, "upgrade-gate", self.terrace_upgrade_dashes, left=.18, aimed=aimed[0])
        return True

    def _terrace_double_jump(self, interval):
        jump_box = self._relative_box(.878, .701, .032, .034)
        if not self._terrace_input_ready() or not self._click(jump_box):
            return False
        time.sleep(interval)
        return self._terrace_input_ready() and self._click(jump_box)

    def _terrace_launch_shaft(self, orb):
        previous = self.terrace_shaft_pending
        self.terrace_shaft_pending = orb
        self.action_status = "正在确认露台竖井的第一颗冲刺球"
        if previous is None or any(abs(a - b) > 14 for a, b in zip(previous, orb)):
            return False
        offset = orb[0] - 960  # 竖井入口空地上，镜头把角色放在屏幕中间。
        if abs(offset) > 30:
            if self.terrace_shaft_aligns >= 3:
                self.action_status = "已达到竖井入口对准冲刺球的尝试上限"
                return False
            if not self._terrace_hold_direction("a" if offset < 0 else "d", min(.22, abs(offset) / 475)):
                return False
            self.terrace_shaft_aligns += 1
            self.terrace_shaft_pending = None
            return True
        if self.terrace_shaft_launches >= 2:
            self.action_status = "竖井上冲后仍在底板，已达到尝试上限"
            return False
        before = self.frame[0]
        if not self._terrace_double_jump(.12) or not self._tap_terrace_dash("w"):
            return False
        self.terrace_shaft_launches += 1
        self.terrace_shaft_pending = None
        log.info(f"已在露台竖井二段跳并向上短冲刺（冲刺球 {orb}）")
        self._record_terrace_dash(before, "shaft-entry", self.terrace_shaft_launches, left=.16)
        return True

    def _terrace_cross_shaft_platform(self, reading):
        previous = self.terrace_shaft_platform_pending
        self.terrace_shaft_platform_pending = reading
        self.action_status = "正在确认露台竖井绿平台上的站位"
        if (previous is None or previous.boosted != reading.boosted or abs(previous.player_x - reading.player_x) > 16
                or abs(previous.floor_y - reading.floor_y) > 10 or abs(previous.orb[0] - reading.orb[0]) > 16):
            return False
        if reading.boosted:
            return self._terrace_launch_boosted_shaft(reading)
        if reading.orb[1] is None or previous.orb[1] is None or abs(previous.orb[1] - reading.orb[1]) > 16:
            return False
        offset = reading.orb[0] - reading.player_x
        if abs(offset) > 26:
            if self.terrace_shaft_platform_aligns >= 4:
                self.action_status = "绿平台上对准冲刺球的移动已达到上限"
                return False
            if not self._terrace_hold_direction("a" if offset < 0 else "d", min(.24, max(.07, abs(offset) / 475))):
                return False
            self.terrace_shaft_platform_aligns += 1
            self.terrace_shaft_platform_pending = None
            return True
        if self.terrace_shaft_platform_launches >= 2:
            self.action_status = "未离开竖井绿平台，已达到两次上冲尝试上限"
            return False
        before = self.frame[0]
        if not self._terrace_double_jump(.12):
            return False
        if self.terrace_shaft_platform_launches == 0:
            if not self._tap_terrace_dash("w"):
                return False
            aimed = None
        else:
            held = self._hold_terrace_dash_up()
            if held is None:
                return False
            aimed = held[0]
        self.terrace_shaft_platform_launches += 1
        self.terrace_shaft_platform_pending = None
        log.info(f"已从露台竖井绿平台二段跳并上冲（冲刺球 {reading.orb}，站位 {reading.player_x}）")
        self._record_terrace_dash(before, "shaft-platform", self.terrace_shaft_platform_launches,
                                  left=.16, aimed=aimed, landing=True)
        return True

    def _terrace_launch_boosted_shaft(self, reading):
        if self.terrace_shaft_boost_launches >= 2:
            self.action_status = "橙红冲刺球上冲未确认，已达到尝试上限"
            return False
        fixed = reading.fixed_orb if not self.terrace_shaft_boost_launches else None
        target_x, target_y = fixed or reading.orb
        target_name = "平台上方的固定冲刺球" if fixed else "右侧移动冲刺球"
        offset = target_x - reading.player_x
        if abs(offset) > 24:
            self.action_status = f"上层绿平台正在对准{target_name}（横向差 {offset}）"
            if self.terrace_shaft_boost_aligns >= 5:
                return False
            # 实机约 0.07 秒的输入无法推动角色，留出起步时间后再复核偏差。
            if not self._terrace_hold_direction("a" if offset < 0 else "d", min(.41, max(.115, abs(offset) / 475))):
                return False
            self.terrace_shaft_boost_aligns += 1
            self.terrace_shaft_platform_pending = None
            log.info(self.action_status)
            return True
        if not fixed and (target_y is None or reading.floor_y - target_y > 300):
            self.action_status = "已对准右侧橙红冲刺球，等待它下降到可触及的高度"
            return False
        before = self.frame[0]
        if (fixed or self.terrace_shaft_boost_launches) and not self._terrace_double_jump(.12):
            return False
        aimed = self._hold_terrace_dash_up()
        if aimed is None:
            return False
        self.terrace_shaft_boost_launches += 1
        self.terrace_shaft_boost_aligns = 0
        self.terrace_shaft_platform_pending = None
        log.info(f"已向{target_name}蓄力冲刺（目标 ({target_x}, {target_y})，站位 {reading.player_x}）")
        self._record_terrace_dash(before, "shaft-fixed" if fixed else "shaft-boost", self.terrace_shaft_boost_launches,
                                  left=.16, aimed=aimed[0], landing=True)
        return True

    @staticmethod
    def _same_shaft_crown(first, second):
        return (first is not None and second is not None and abs(first.orb[0] - second.orb[0]) <= 12
                and abs((first.orb[1] - first.roof_y) - (second.orb[1] - second.roof_y)) <= 21)

    def _terrace_reach_roof_pipe(self, reading):
        previous, self.terrace_roof_pipe_pending = self.terrace_roof_pipe_pending, reading
        pipe, player = reading.pipe, reading.player
        self.action_status = "正在确认露台蓝色阶梯和发光平台"
        exit_keys = ("s", "down")
        if (self.terrace_roof_exit_attempts >= len(exit_keys)
                or time.monotonic() < self.terrace_roof_exit_retry_at):
            self.action_status = "已按下离开键，等待回到酒店露台"
            return False
        if previous is None or any(abs(a - b) > 15 for a, b in zip(previous.pipe, pipe)):
            return False
        if player is None or previous.player is None or any(abs(a - b) > 30 for a, b in zip(previous.player, player)):
            self.action_status = "等待确认发光平台附近的角色位置"
            return False
        offset = pipe[0] - player[0]
        elevation = pipe[1] - player[1]
        on_rim = abs(offset) <= 74 and 63 <= elevation <= 135
        if on_rim and abs(offset) <= 28:
            key = exit_keys[self.terrace_roof_exit_attempts]
            if not self._terrace_input_ready() or auto.press_key(key, .16) is False:
                return False
            self.terrace_roof_exit_attempts += 1
            self.terrace_roof_exit_retry_at = time.monotonic() + 3.0
            self.terrace_roof_pipe_pending = None
            log.info(f"角色已对准发光平台，按 {key} 离开二次元（横向差 {offset}，高度差 {elevation}）")
            return True
        relative = (offset, elevation)
        last, stalls = self.terrace_roof_pipe_attempt or (relative, 0)
        if on_rim:
            progressed = abs(last[0]) - abs(offset) >= 8
        else:
            progressed = any(abs(a - b) >= 24 for a, b in zip(last, relative))
        if progressed:
            stalls = 0
        if self.terrace_roof_pipe_moves >= 10 or stalls >= 2:
            self.action_status = "未能确认接近蓝色发光平台"
            return False
        walking = abs(offset) > 470
        direction = "d" if offset > 0 else "a"
        before = self.frame[0]
        if on_rim:
            # 实机上起步加速会吃掉短按的前一段；到管口边缘后使用小幅点按。
            seconds = min(.18, .11 + (abs(offset) - 28) / 430)
            sent = self._terrace_hold_direction(direction, seconds)
        elif walking:
            sent = self._terrace_hold_direction(direction, min(.68, (abs(offset) - 275) / 635))
        else:
            sent = self._terrace_double_jump(.12)
            if sent and abs(offset) > 56:
                sent = self._terrace_hold_direction(direction, min(.55, (abs(offset) - 12) / 630))
        if not sent:
            return False
        self.terrace_roof_pipe_moves += 1
        self.terrace_roof_pipe_pending = None
        self.terrace_roof_pipe_attempt = relative, stalls + 1
        motion = "管口对中" if on_rim else "步行" if walking else "二段跳"
        log.info(f"正在前往蓝色发光平台（目标 {pipe}，角色 {player}，{motion}）")
        if not (walking or on_rim):
            self._record_terrace_dash(before, "roof-pipe", self.terrace_roof_pipe_moves, left=.06, landing=True)
        return True

    def _terrace_enter_shaft_portal(self, portal):
        if self.terrace_shaft_portal_interacted:
            self.action_status = "正在确认竖井传送门的落点"
            return False
        contact = self._nearby_interaction(TERRACE_PORTAL_PROMPTS, exact=True)
        previous = self.terrace_shaft_portal_pending
        self.terrace_shaft_portal_pending = portal if contact else None
        self.action_status = "正在确认竖井蓝色方块上方的传送提示"
        if previous is None or not contact or any(abs(a - b) > 12 for a, b in zip(previous, portal)):
            return False
        if not self._terrace_input_ready():
            return False
        self.terrace_shaft_portal_interacted = auto.press_key(cfg.get_game_hotkey("hotkey_interact", "f"), .12) is not False
        if self.terrace_shaft_portal_interacted:
            log.info("已进入蓝色方块上方的传送门，等待下一段落点")
        return self.terrace_shaft_portal_interacted

    def _terrace_cross_shaft_ice(self, reading):
        previous, self.terrace_shaft_ice_pending = self.terrace_shaft_ice_pending, reading
        self.action_status = "正在确认灰石横梁上方蓝色方块和站位"
        if (previous is None or abs(previous.player_x - reading.player_x) > 16
                or any(abs(a - b) > 14 for a, b in zip(previous.block, reading.block))):
            return False
        if self.terrace_shaft_ice_launches >= 2:
            self.action_status = "蓝色方块上冲后的推进未确认，已达到尝试上限"
            return False
        dx = reading.block[0] - reading.player_x
        if abs(dx) > 26:
            if self.terrace_shaft_ice_aligns >= 5 or not self._terrace_hold_direction(
                    "a" if dx < 0 else "d", min(.36, max(.115, abs(dx) / 475))):
                return False
            self.terrace_shaft_ice_aligns += 1
            self.terrace_shaft_ice_pending = None
            log.info(f"正在对准蓝色方块（横向差 {dx}）")
            return True
        before = self.frame[0]
        if not self._terrace_double_jump(.12):
            return False
        if not self.terrace_shaft_ice_launches:
            if not self._tap_terrace_dash("w"):
                return False
            aimed = None
        else:
            hold = self._hold_terrace_dash_up()
            if hold is None:
                return False
            aimed = hold[0]
        self.terrace_shaft_ice_launches += 1
        self.terrace_shaft_ice_pending = None
        log.info(f"已从灰石横梁上方对准蓝色方块并上冲（目标 {reading.block}，站位 {reading.player_x}）")
        self._record_terrace_dash(before, "shaft-ice", self.terrace_shaft_ice_launches,
                                  left=.16, aimed=aimed, landing=True)
        return True

    def _terrace_cross_shaft_crown(self, reading):
        previous, self.terrace_shaft_crown_pending = self.terrace_shaft_crown_pending, reading
        self.action_status = "已看到竖井顶部横梁，正在确认弹跳高点"
        if not self._same_shaft_crown(previous, reading):
            return False
        deadline = time.monotonic() + 2.3
        frame, sample = self.frame, reading
        while time.monotonic() < deadline and self._terrace_input_ready():
            if self._same_shaft_crown(reading, sample) and sample.player is not None:
                gap = sample.player[1] - sample.orb[1]
                section = None
                if 253 <= gap <= 409:
                    section = "shaft-crown-climb"
                elif -112 <= gap <= 100 and sample.player[1] >= sample.roof_y + 12:
                    section = "shaft-crown-roof"
                if section is not None and section not in self.terrace_shaft_crown_launches:
                    self.frame = frame
                    if section == "shaft-crown-climb" and not self._terrace_double_jump(.12):
                        return False
                    aimed = self._hold_terrace_dash_up()
                    if aimed is None:
                        return False
                    self.terrace_shaft_crown_launches.add(section)
                    self.terrace_shaft_crown_pending = None
                    log.info(f"已从竖井上段的弹跳高点向上冲刺（距顶球 {gap}，角色 {sample.player}）")
                    self._record_terrace_dash(frame[0], section, 1, left=.16, aimed=aimed[0], landing=True)
                    return True
            time.sleep(.04)
            frame = Screenshot.take_screenshot(auto.window_title)
            sample = terrace_shaft_crown(frame[0]) if frame else None
        return False

    def _terrace_cross_shaft_fork(self, upper):
        previous = self.terrace_shaft_fork_pending
        self.terrace_shaft_fork_pending = upper
        self.action_status = "正在确认竖井的上方冲刺球和两侧冲刺球"
        # 镜头会跟着反复弹起的角色上下摆动。用球的横坐标确认仍在同一段。
        if previous is None or abs(previous[0] - upper[0]) > 12:
            return False
        if self.terrace_shaft_fork_launches >= 1:
            self.action_status = "已发出竖井中轴补跳和上冲，等待确认落点"
            return False
        self.action_status = "正在等待竖井下球把角色弹到高点"
        deadline = time.monotonic() + 2.4
        frame, target = self.frame, upper
        while time.monotonic() < deadline and self._terrace_input_ready():
            if target is not None and abs(target[0] - upper[0]) <= 12:
                if terrace_shaft_bounce_peak(frame[0], target):
                    self.frame = frame
                    if not self._terrace_double_jump(.12):
                        return False
                    aimed = self._hold_terrace_dash_up()
                    if aimed is None:
                        return False
                    self.terrace_shaft_fork_launches += 1
                    self.terrace_shaft_fork_pending = None
                    log.info(f"已在竖井弹跳高点补跳并蓄力上冲（目标 {target}）")
                    self._record_terrace_dash(frame[0], "shaft-fork", self.terrace_shaft_fork_launches,
                                              left=.16, aimed=aimed[0], landing=True)
                    return True
            time.sleep(.024)
            frame = Screenshot.take_screenshot(auto.window_title)
            target = terrace_shaft_fork(frame[0]) if frame else None
        return False

    def _terrace_cross_deck(self, x):
        previous, self.terrace_deck_pending = self.terrace_deck_pending, x
        offset = x - TERRACE_PLAYER_X
        if previous is None or abs(previous - x) > 16 or abs(offset) < 145:
            self.action_status = "正在确认传送后的木地板与任务方向"
            return False
        if self.terrace_deck_moves >= 8 or (self.terrace_deck_last is not None and abs(x - self.terrace_deck_last) < 12):
            self.action_status = "木地板走位未见推进，等待可确认的地标"
            return False
        seconds = min(.58, max(.20, (abs(offset) - 90) / 510))
        if not self._terrace_hold_direction("a" if offset < 0 else "d", seconds):
            return False
        self.terrace_deck_last = x
        self.terrace_deck_pending = None
        self.terrace_deck_moves += 1
        log.info(f"从露台传送落点沿木地板靠近任务标记（横向差 {offset}）")
        return True

    def _terrace_reach_deck_pickup(self, reading):
        previous, self.terrace_pickup_pending = self.terrace_pickup_pending, reading
        left, right, top = reading.platform
        x, y = reading.pickup
        self.action_status = f"橙色平台右端 {right}，升级道具 ({x}, {y})"
        if previous is None or max(abs(a - b) for a, b in zip(
                (*previous.platform, *previous.pickup), (*reading.platform, *reading.pickup))) > 16:
            return False
        if right < TERRACE_PLAYER_X - 185:
            if self.terrace_pickup_walks >= 8 or (self.terrace_pickup_last is not None
                                                 and right - self.terrace_pickup_last < 14):
                self.action_status = f"木地板靠近平台未见推进（右端 {right}）"
                return False
            seconds = min(.58, max(.12, (TERRACE_PLAYER_X - right - 153) / 426))
            sent = self._terrace_hold_direction("a", seconds)
            if sent:
                self.terrace_pickup_last = right
                self.terrace_pickup_walks += 1
                log.info(f"沿木地板靠近橙色平台（右端 {right}，道具 ({x}, {y})）")
        else:
            if self.terrace_pickup_jumps >= 2:
                self.action_status = f"跳上橙色平台未确认（顶面 {top}，道具 ({x}, {y})）"
                return False
            target = max(left + 38, min(right - 40, x + 32))
            delta = target - TERRACE_PLAYER_X
            direction = "a" if delta < 0 else "d"
            seconds = min(.69, max(.08, abs(delta) / 426 - .22))
            sent = self._terrace_leap(direction, seconds, count=2)
            if sent:
                self.terrace_pickup_jumps += 1
                log.info(f"已朝橙色平台二段跳（右端 {right}，目标横坐标 {target}），等待画面验收")
        if sent:
            self.terrace_pickup_pending = None
        return sent

    def _terrace_enter_portal(self, portal):
        x, top = portal
        meters = self._read_marker_distance((x, top - 68))
        contact = self._nearby_interaction(TERRACE_PORTAL_PROMPTS, exact=True)
        previous = self.terrace_portal_pending
        self.terrace_portal_pending = (x, top, contact) if contact or meters in (0, 1, 2, 3) else None
        if (self.terrace_portal_pending is None or previous is None or abs(x - previous[0]) > 12
                or abs(top - previous[1]) > 12 or contact != previous[2]):
            self.action_status = "正在确认露台传送门与任务标记"
            return False
        if self.terrace_portal_interacted:
            return False
        if contact:
            if not self._terrace_input_ready():
                return False
            self.terrace_portal_interacted = auto.press_key(cfg.get_game_hotkey("hotkey_interact", "f"), .12) is not False
            if self.terrace_portal_interacted:
                log.info(f"已与露台传送门交互（{contact}），等待新的任务目标")
            return self.terrace_portal_interacted
        offset = x - TERRACE_PLAYER_X
        last_x, attempts = self.terrace_portal_stalls or (x, 0)
        if abs(x - last_x) > 9:
            attempts = 0
        if self.terrace_portal_walks >= 8 or attempts >= 2 or abs(offset) <= 12:
            self.action_status = "已到露台出口附近，等待传送或交互提示"
            return False
        seconds = min(.25, max(.08, (abs(offset) - 12) / 470))
        direction = "a" if offset < 0 else "d"
        if not self._terrace_hold_direction(direction, seconds):
            return False
        self.terrace_portal_pending = None
        self.terrace_portal_stalls = (x, attempts + 1)
        self.terrace_portal_walks += 1
        log.info(f"正在靠近露台传送门（{meters} 米，横向差 {offset}）")
        return True

    def _terrace_pass_tutorial_wall(self, wall):
        _, edge, _ = wall
        if edge < 960 and self.terrace_walks < 10:
            seconds = max(.16, min(.65, (960 - edge) / 450))
            if self._move_camera_or_character("a", seconds):
                self.terrace_walks += 1
                log.info(f"正在靠近冲刺教学墙，边缘 {edge}，第 {self.terrace_walks} 次走位")
                return True
            return False
        if self.terrace_dashes >= 3:
            self.action_status = f"冲刺响应未确认，教学墙仍在 {edge}"
            return False
        if self.terrace_dash_wall is not None and abs(edge - self.terrace_dash_wall) > 75:
            return False
        if self._tap_terrace_dash("a"):
            self.terrace_dash_wall = edge
            self.terrace_dashes += 1
            log.info(f"已发送向左短按冲刺输入（墙边缘 {edge}），等待画面验收，第 {self.terrace_dashes} 次")
            return True
        return False

    def _terrace_pass_base(self, base):
        if self.terrace_base is None:
            log.info(f"已验收教学墙灰石破碎，定位剩余底座 {base}")
        self.terrace_base = base
        if not 780 <= base <= 1150 or self.terrace_leaps >= 2:
            self.action_status = f"首墙底座越过未确认，底座位置 {base}"
            return False
        if not self._terrace_leap("a", .72):
            return False
        self.terrace_leaps += 1
        log.info(f"已发送跳过底座的输入（底座位置 {base}），等待画面验收")
        return True

    def _terrace_first_spring(self):
        springs = terrace_spring_course(self.frame[0])
        candidates = [(point, gate) for point, gate in springs if 707 <= point[1] <= 819]
        if len(candidates) != 1 or self.terrace_spring_actions >= 9:
            self.action_status = f"等待弹板检查点，已识别弹板 {candidates}"
            return False
        (spring_x, _), gate = candidates[0]
        self.action_status = f"弹板位置 {spring_x}，通行墙 {gate}"
        if gate and gate[0] < 1100:
            _, edge, open_gap = gate
            if edge < 949:
                operation = "靠近通行墙"
                action = lambda: self._move_camera_or_character("a", max(.17, min(.64, (966 - edge) / 430)))
            elif open_gap:
                operation = "二段跳穿过墙的缺口"
                action = lambda: self._terrace_leap("a", .41, count=2)
            else:
                operation = "向左冲开通行墙"
                action = lambda: self._tap_terrace_dash("a")
        elif 380 <= spring_x <= 1125:
            if gate is None and spring_x < 880:
                return False
            operation = "踏上弹板"
            action = lambda: self._move_camera_or_character("a", min(.95, max(.15, (1109 - spring_x) / 426)))
        else:
            return False
        if self.terrace_spring_attempt is not None:
            previous, previous_x, attempts = self.terrace_spring_attempt
            if previous == operation and abs(previous_x - spring_x) < 15:
                if attempts >= 2:
                    self.action_status = f"{operation}未确认，{self.action_status}"
                    return False
            else:
                attempts = 0
        else:
            attempts = 0
        sent = action()
        if sent:
            self.terrace_spring_actions += 1
            self.terrace_spring_attempt = (operation, spring_x, attempts + 1)
            log.info(f"已发送{operation}的输入（{self.action_status}），等待画面验收")
        return sent

    def _terrace_leap(self, direction, seconds, *, count=1):
        pause_ctl.check_stop()
        if not self._has_focus() or auto.press_key_down(direction) is False:
            return False
        try:
            for index in range(count):
                if index:
                    time.sleep(.09)
                pause_ctl.check_stop()
                if not self._click(self._relative_box(.878, .701, .032, .034)):
                    return False
            time.sleep(seconds)
            pause_ctl.check_stop()
            return self._has_focus()
        finally:
            auto.press_key_up(direction)

    def _terrace_wait_for_bounce(self, initial):
        stalled = False
        if self.terrace_return_probe is not None:
            spring_x, wall_edge, direction = self.terrace_return_probe
            sign = 1 if direction == "d" else -1
            spring_shift = sign * (spring_x - initial.spring[0])
            wall_shift = sign * (wall_edge - initial.wall[2])
            stalled = min(spring_shift, wall_shift) < 16
            self.terrace_return_probe = None
            if not stalled:
                log.info(f"已确认离开原位（{direction}），弹板位移 {spring_shift} 像素，灰墙位移 {wall_shift} 像素")
        if self.terrace_spring_dashes >= 3:
            self.action_status = "弹板冲刺后仍看到灰墙，已达到重试上限"
            return False
        from pyautogui import keyDown, keyUp

        recovery_direction = self._terrace_recovery_direction(initial)
        tracker = TerraceBounceTracker(self.frame[0], initial)
        deadline = time.monotonic() + (.65 if recovery_direction else 2.7)
        approach_started = None
        moving_left = False
        boosted = False
        previous_height = best_height = None
        nearest_edge = initial.wall[2]
        target = None
        latest = None
        try:
            while time.monotonic() < deadline and self._terrace_input_ready():
                # 取帧期间不进入阻塞的暂停卡点，退出时统一释放方向键。
                frame = Screenshot.take_screenshot(auto.window_title)
                if not frame or not self._terrace_input_ready():
                    break
                reading = tracker.read(frame[0])
                if reading is None:
                    break
                latest = frame
                now = time.monotonic()
                edge = reading.wall[2]
                height = reading.height
                nearest_edge = max(nearest_edge, edge)
                if height is not None:
                    best_height = height if best_height is None else max(best_height, height)
                    if reading.ready_to_dash:
                        target = (frame, reading)
                        break
                    rising = height > previous_height + 6 if previous_height is not None else height >= -50
                    if (recovery_direction is None and approach_started is None and edge < 1014
                            and height >= -185 and rising
                            and self.terrace_bounce_approaches < 3 and self._terrace_input_ready()):
                        keyDown("a", _pause=False)
                        moving_left = True
                        approach_started = now
                        self.terrace_bounce_approaches += 1
                        log.info(f"识别到弹板上升（高度差 {height}、灰墙右缘 {edge}），开始向左贴近")
                    if approach_started is not None and not boosted and edge >= 975 and -158 <= height < 126:
                        if moving_left:
                            keyUp("a", _pause=False)
                            moving_left = False
                        self.frame = frame
                        boosted = True
                        if self._terrace_input_ready() and self._click(self._relative_box(.878, .701, .032, .034)):
                            log.info(f"向左贴近后已发送空中补跳（高度差 {height}、灰墙右缘 {edge}）")
                        if edge < 1040 and self._terrace_input_ready():
                            keyDown("a", _pause=False)
                            moving_left = True
                if moving_left and (edge >= 1040 or now - approach_started >= .70):
                    keyUp("a", _pause=False)
                    moving_left = False
                if approach_started is not None and now - approach_started >= 1.31:
                    break
                previous_height = height
                time.sleep(.021)
        finally:
            if moving_left:
                keyUp("a", _pause=False)
        if target is not None:
            return self._terrace_dash_from_bounce(*target)
        if recovery_direction and latest is not None and self._terrace_input_ready():
            current = terrace_spring_wall(latest[0], recovering=True)
            if current is not None and self._terrace_recovery_direction(current) == recovery_direction:
                self.frame = latest
                return self._terrace_return_to_spring(current, recovery_direction, stalled=stalled)
        self.action_status = f"弹板 {initial.spring}，实测最高高度差 {best_height}，最靠近时灰墙右缘 {nearest_edge}"
        if approach_started is not None:
            log.info(f"贴墙后仍未达到冲刺条件。{self.action_status}")
        return approach_started is not None

    def _terrace_jump_from_wall(self):
        if self.terrace_wall_jumps >= 2 or self.terrace_spring_dashes >= 3:
            self.action_status = "墙沿起跳后仍未确认可冲刺高度"
            return False
        if not self._terrace_input_ready() or not self._terrace_leap("a", .02):
            return False
        self.terrace_wall_jumps += 1
        deadline = time.monotonic() + 1.05
        highest = None
        while time.monotonic() < deadline and self._terrace_input_ready():
            frame = Screenshot.take_screenshot(auto.window_title)
            reading = terrace_air_wall(frame[0]) if frame else None
            if reading is not None and reading.height is not None:
                highest = reading.height if highest is None else max(highest, reading.height)
                if reading.ready_to_dash:
                    log.info(f"墙沿接续起跳后已确认冲刺高度（{reading.height}）")
                    return self._terrace_dash_from_bounce(frame, reading)
            time.sleep(.026)
        log.info(f"墙沿接续起跳未到冲刺位置，实测最高高度差 {highest}")
        return True

    def _terrace_dash_from_bounce(self, frame, reading):
        if self.terrace_spring_dashes >= 3:
            self.action_status = "弹板冲刺后仍看到灰墙，已达到重试上限"
            return False
        if not reading.ready_to_dash or not self._terrace_input_ready():
            return False
        self.frame = frame
        if not self._tap_terrace_dash("a"):
            return False
        self.terrace_spring_dashes += 1
        log.info(f"在平台上方 {reading.height}、墙边 {reading.wall[2]} 向左短按冲刺，等待验收")
        self._record_terrace_dash(frame[0], "wall", self.terrace_spring_dashes)
        return True

    def _terrace_clear_roof(self):
        if self.terrace_roof_dashes >= 2 or not self._terrace_input_ready():
            self.action_status = "灰石横梁仍在，等待确认新位置"
            return False
        if self.terrace_roof_dashes == 0:
            log.info("已验收穿过露台灰墙，角色在灰石横梁下方的蓝色平台")
        else:
            if not self._click(self._relative_box(.878, .701, .032, .034)):
                return False
            time.sleep(.12)
            if not self._terrace_input_ready():
                return False
            frame = Screenshot.take_screenshot(auto.window_title)
            if not frame or terrace_roof_channel(frame[0]) is None:
                return False
            self.frame = frame
        if not self._tap_terrace_dash("w"):
            return False
        self.terrace_roof_dashes += 1
        log.info(f"已向上短按冲刺，等待验收灰石横梁，第 {self.terrace_roof_dashes} 次")
        self._record_terrace_dash(self.frame[0], "roof", self.terrace_roof_dashes)
        return True

    def _terrace_enter_arc(self, base):
        if self.terrace_arc_attempts >= 2 or not self._terrace_input_ready():
            self.action_status = "等待确认彩虹弧面后的落点"
            return False
        if self.terrace_arc_attempts == 0:
            log.info("已确认越过灰石横梁，角色在彩虹弧面下端的黄色平台")
            sent = self._terrace_hold_direction("a", min(.76, max(.36, (1240 - base) / 426)))
        else:
            sent = self._tap_terrace_dash("a")
        if not sent:
            return False
        self.terrace_arc_attempts += 1
        log.info(f"正在向左接入彩虹弧面（平台左缘 {base}），等待新的落点")
        self._record_terrace_dash(self.frame[0], "arc", self.terrace_arc_attempts)
        return True

    def _terrace_follow_arc(self):
        if self.terrace_arc_steps >= 5 or not self._terrace_hold_direction("a", .90):
            self.action_status = "已到彩虹弧面，等待确认上端落点"
            return False
        self.terrace_arc_steps += 1
        log.info(f"已确认角色站在彩虹弧面，向左沿弧面行走，第 {self.terrace_arc_steps} 段")
        self._record_terrace_dash(self.frame[0], "ramp", self.terrace_arc_steps)
        return True

    def _terrace_approach_exit_wall(self, edge):
        if self.terrace_exit_approaches >= 12 or (self.terrace_exit_edge is not None and
                                                edge <= self.terrace_exit_edge + 12):
            self.action_status = "蓝灰墙距离未缩短，暂停走位"
            return False
        seconds = min(.74, max(.12, (988 - edge) / 426))
        if not self._terrace_hold_direction("a", seconds):
            return False
        self.terrace_exit_edge = edge
        self.terrace_exit_approaches += 1
        log.info(f"已在木地板确认蓝灰墙，向左靠近（墙边缘 {edge}）")
        self._record_terrace_dash(self.frame[0], "exit-wall", self.terrace_exit_approaches, left=.004)
        return True

    def _terrace_jump_exit_wall(self, wall):
        if self.terrace_exit_jumps >= 4:
            self.action_status = "木地板蓝灰墙的跳跃尝试已用完"
            return False
        tracker = TerraceBounceTracker(self.frame[0], wall)
        if not self._terrace_input_ready() or not self._terrace_leap("a", .02, count=2):
            return False
        self.terrace_exit_jumps += 1
        deadline = time.monotonic() + 1.15
        highest = None
        while time.monotonic() < deadline and self._terrace_input_ready():
            frame = Screenshot.take_screenshot(auto.window_title)
            reading = tracker.read(frame[0]) if frame else None
            if reading is not None and reading.height is not None:
                height = reading.height
                highest = height if highest is None else max(highest, height)
                if 982 <= reading.wall[2] <= 1100 and height >= 52:
                    self.frame = frame
                    if self._tap_terrace_dash("a"):
                        self.terrace_exit_edge = None
                        log.info(f"二段跳到灰石高度（与底座相差 {height}），向左短按冲刺")
                        self._record_terrace_dash(frame[0], "exit-dash", self.terrace_exit_jumps, left=.004)
                        return True
                    break
            time.sleep(.026)
        log.info(f"蓝灰墙前二段跳后未确认可冲刺站位，已读到的最大高度差 {highest}")
        return True

    def _terrace_reach_orb(self, reading):
        left, top, right, _ = reading.platform
        height = top - reading.trail_y
        if right < 1008 and -220 <= height <= -44:
            phase = "approach"
            operation = "向左靠近橙色起跳平台"
            sent = lambda: self._terrace_hold_direction("a", min(.75, max(.12, (1025 - right) / 426)))
        elif 1008 <= right <= 1310 and -220 <= height <= -44:
            phase = "platform"
            operation = "向左跳上橙色起跳平台"
            sent = lambda: self._terrace_leap("a", .38)
        elif left <= 1120 <= right and 34 <= height <= 123:
            phase = "orb"
            operation = "从橙色平台跳向首个冲刺球"
            seconds = min(1.10, max(.20, (1100 - reading.orb[0]) / 426 - .20))
            sent = lambda: self._terrace_leap("a", seconds, count=2)
        else:
            self.action_status = f"等待橙色平台或冲刺球前的稳定落点（高度差 {height}）"
            return False
        if self.terrace_orb_moves >= 8 or (self.terrace_orb_last is not None and phase == self.terrace_orb_last[0]
                                          and abs(right - self.terrace_orb_last[1]) < 11):
            self.action_status = f"{operation}后位置未更新，等待重新确认"
            return False
        if not self._terrace_input_ready() or not sent():
            return False
        self.terrace_orb_moves += 1
        self.terrace_orb_last = (phase, right)
        log.info(f"{operation}（平台右缘 {right}，高度差 {height}，冲刺球 {reading.orb}）")
        self._record_terrace_dash(self.frame[0], phase, self.terrace_orb_moves, left=.004)
        return True

    def _terrace_dash_orb_wall(self, reading):
        wall = reading.wall
        previous = self.terrace_orb_wall_pending
        self.terrace_orb_wall_pending = wall
        if previous is None or max(abs(a - b) for a, b in zip(wall, previous)) > 18:
            self.action_status = "正在确认冲刺球之间的灰墙"
            return False

        attempts = 0
        if self.terrace_orb_wall_attempt is not None:
            last_wall, last_attempts = self.terrace_orb_wall_attempt
            if max(abs(a - b) for a, b in zip(wall, last_wall)) <= 24:
                attempts = last_attempts
        if attempts >= 2 or self.terrace_orb_wall_dashes >= 9:
            self.action_status = "冲刺球之间的灰墙仍在，等待新的站位"
            return False
        if not self._tap_terrace_dash("a"):
            return False
        self.terrace_orb_wall_pending = None
        self.terrace_orb_wall_attempt = (wall, attempts + 1)
        self.terrace_orb_wall_dashes += 1
        log.info(f"已确认角色悬在冲刺球之间（灰墙右缘 {wall[2]}），向左短按冲刺")
        self._record_terrace_dash(self.frame[0], "orb-wall", self.terrace_orb_wall_dashes, left=.004)
        return True

    def _terrace_launch_from_springs(self, reading):
        dx = reading.orb[0] - 1098
        if abs(dx) > 28:
            self.action_status = f"正在对准弹板上方的冲刺球（横向差 {dx}）"
            if self.terrace_lift_walks >= 7 or not self._terrace_hold_direction(
                    "a" if dx < 0 else "d", min(.47, max(.09, abs(dx) / 426))):
                return False
            self.terrace_lift_walks += 1
            log.info(self.action_status)
            self._record_terrace_dash(self.frame[0], "lift-align", self.terrace_lift_walks, left=.004)
            return True
        if self.terrace_lift_launches >= 3:
            self.action_status = "弹板上冲后仍在同一区域，已达到尝试上限"
            return False
        deadline = time.monotonic() + 2.0
        frame = self.frame
        while time.monotonic() < deadline and self._terrace_input_ready():
            if reading is not None and abs(reading.orb[0] - 1098) <= 36 and reading.trail_y is not None:
                if reading.spring_y - reading.trail_y >= 350:
                    self.frame = frame
                    aimed = self._hold_terrace_dash_up()
                    if aimed is None:
                        return False
                    self.terrace_lift_launches += 1
                    log.info(f"从弹板高点向上蓄力冲刺（球 {reading.orb}，高度 {reading.trail_y}）")
                    self._record_terrace_dash(frame[0], "lift-dash", self.terrace_lift_launches, left=.004, aimed=aimed[0])
                    return True
            time.sleep(.028)
            frame = Screenshot.take_screenshot(auto.window_title)
            reading = terrace_orb_lift(frame[0]) if frame else None
        self.action_status = "等待弹板将角色弹到可上冲的高度"
        return False

    def _hold_terrace_dash_up(self):
        from pyautogui import keyDown, keyUp, mouseDown, mouseUp, moveTo

        if not self._terrace_input_ready():
            return None
        box = self._relative_box(.791, .779, .025, .033)
        x, y = auto.calculate_click_position(box, (random.randint(-3, 3), random.randint(-3, 3)))
        moveTo(x, y, duration=.09, _pause=False)
        if not self._terrace_input_ready():
            return None
        keyDown("w", _pause=False)
        try:
            mouseDown(button="right", _pause=False)
            try:
                start = time.monotonic()
                aimed = None
                while self._terrace_input_ready():
                    elapsed = time.monotonic() - start
                    if elapsed >= .62:
                        return (aimed,)
                    if aimed is None and elapsed >= .40:
                        shot = Screenshot.take_screenshot(auto.window_title)
                        aimed = shot[0] if shot else None
                    time.sleep(.024)
                return None
            finally:
                mouseUp(button="right", _pause=False)
        finally:
            keyUp("w", _pause=False)

    @staticmethod
    def _terrace_recovery_direction(reading):
        if reading.spring[0] > 1215 and reading.wall[2] >= 1014:
            return "d"
        if reading.spring[0] < 1015:
            return "a"
        return None

    def _terrace_return_to_spring(self, reading, direction, *, stalled):
        spring_x = int(reading.spring[0])
        if self.terrace_spring_returns >= 4:
            self.action_status = f"回弹板未确认，已用完走位和脱困尝试（弹板 {spring_x}）"
            return False
        if not self._terrace_input_ready():
            return False
        seconds = min(.54, abs(spring_x - 1110) / 426)
        if stalled and direction == "d":
            sent = self._terrace_leap(direction, min(.12, seconds))
            action = "向右跳离墙沿"
        else:
            sent = self._terrace_hold_direction(direction, seconds)
            action = "向右回到弹板" if direction == "d" else "向左回到弹板"
        if not sent:
            return False
        self.terrace_spring_returns += 1
        self.terrace_return_probe = (spring_x, reading.wall[2], direction)
        self.action_status = f"已发送{action}，等待弹板及灰墙位移（弹板 {spring_x}）"
        log.info(self.action_status)
        return True

    def _terrace_hold_direction(self, direction, seconds):
        from pyautogui import keyDown, keyUp

        if not self._terrace_input_ready():
            return False
        deadline = time.monotonic() + seconds
        keyDown(direction, _pause=False)
        try:
            while self._terrace_input_ready():
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return True
                time.sleep(min(.025, remaining))
            return False
        finally:
            keyUp(direction, _pause=False)

    def _terrace_input_ready(self):
        pause_ctl.check_stop()
        return not pause_ctl.is_paused() and self._has_focus()

    def _tap_terrace_dash(self, direction):
        from pyautogui import keyDown, keyUp, mouseDown, mouseUp, moveTo

        box = self._relative_box(.791, .779, .025, .033)
        x, y = auto.calculate_click_position(box, (random.randint(-3, 3), random.randint(-3, 3)))
        if not self._terrace_input_ready():
            return False
        moveTo(x, y, duration=.09, _pause=False)
        if not self._terrace_input_ready():
            return False
        # PC 版短按冲刺根据方向键确定方向。
        keyDown(direction, _pause=False)
        try:
            time.sleep(.10)
            if not self._terrace_input_ready():
                return False
            mouseDown(button="right", _pause=False)
            try:
                time.sleep(.07)
            finally:
                mouseUp(button="right", _pause=False)
            return self._terrace_input_ready()
        finally:
            keyUp(direction, _pause=False)

    def _relative_box(self, x, y, width, height):
        image, bounds, scale = self.frame

        def point(px, py):
            return bounds[0] + round(px * image.width / scale), bounds[1] + round(py * image.height / scale)

        return point(x, y), point(x + width, y + height)

    def _record_terrace_dash(self, before, section, attempt, *, left=.18, right=.81, aimed=None, flight=(), landing=False):
        trace = [("before", before)]
        if aimed is not None:
            trace.append(("aimed", aimed))
        trace.extend(flight)
        stamp = f"{time.strftime('%Y%m%d-%H%M%S')}-{section}-{attempt}"
        timings = [("released", .11), ("settled", .36)]
        if landing:
            timings.append(("landing", 1.10))
        for phase, delay in timings:
            time.sleep(delay)
            if not self._terrace_input_ready():
                break
            shot = Screenshot.take_screenshot(auto.window_title)
            if shot:
                trace.append((phase, shot[0]))
        trace_dir = Path(error_screenshots_dir())
        try:
            trace_dir.mkdir(parents=True, exist_ok=True)
            for phase, image in trace:
                width, height = image.size
                image.crop((round(left * width), round(.09 * height), round(right * width),
                            round(.86 * height))).save(trace_dir / f"terrace-{stamp}-{phase}.png")
        except OSError as error:
            log.warning(f"露台冲刺诊断图保存失败：{error}")

    def return_from_jump(self):
        """仅在识别出游戏手机的专用按钮后离开二次元。"""
        def stable(landmarks, visible):
            if not landmarks <= visible:
                return False
            time.sleep(.30)
            pause_ctl.checkpoint()
            return self.observe(landmarks) == landmarks

        visible = self.observe(JUMP_HUD | JUMP_PHONE)
        if JUMP_TITLE in visible and JUMP_BUTTON in visible and (
                self._match(ACADEMY_JUMP_OBJECTIVE)
                or self._match(ACADEMY_ASSEMBLY_TITLE) and self._match(ACADEMY_ASSEMBLY_OBJECTIVE)):
            return
        if stable(JUMP_HUD, visible) and self.act(Action("back", "esc", .14)):
            time.sleep(.70)
            visible = self.observe(JUMP_PHONE)
        if stable(JUMP_PHONE, visible) and self.act(Action("click", target=JUMP_PHONE_EXIT)):
            log.info("已点击游戏手机的「离开二次元」，重新识别主线起点")

    def _toolbar_button(self, center):
        image, bounds, scale = self.frame
        x = bounds[0] + int(center * image.width / (1920 * scale))
        y = bounds[1] + int(TOOLBAR_Y * image.height / (1080 * scale))
        return (x - 10, y - 6), (x + 10, y + 6)

    def _phone_reply(self):
        if self._match(COURTYARD_PHONE_SCENE):
            return self._read_phone_reply(Crop.PHONE_MSG)
        if (phone_reply_row(self.frame[0], FERRY_PHONE_REPLY.crop)
                and self._match(FERRY_PHONE_SCENE) and (target := self._match(FERRY_PHONE_REPLY))):
            return FERRY_PHONE_REPLY.target, target
        rows = [crop for crop in PHONE_REPLY_ROWS if phone_reply_row(self.frame[0], crop)]
        if not rows:
            return None
        # 刚确认的群聊会滚动正文，后续回复仍须在同一群标题下识别到按钮。
        confirmed_thread = self.movie_phone_header is not None and self._match(self.movie_phone_header)
        if not confirmed_thread:
            for scene, (header, _) in FOLLOWUP_PHONE_THREADS.items():
                if self._match(scene):
                    self.movie_phone_header = header
                    confirmed_thread = True
                    break
        for crop in rows:
            if (confirmed_thread or self._match(PHONE_THREAD) or self._match(STUDIO_PHONE_SCENE)
                    or (crop == Crop.PHONE_MSG and self._match(MARCH_PHONE_SCENE))):
                if reply := self._read_phone_reply(crop):
                    return reply
        return None

    def _read_phone_reply(self, crop):
        previous = auto.ocr_result
        try:
            with self._crop(crop):
                auto.perform_ocr()
                label = "".join(text.strip() for _, (text, confidence) in auto.ocr_result if confidence >= .75)
                if not label:
                    return None
                x, y, _, _ = auto.screenshot_pos
                scale = auto.screenshot_scale_factor
                target = (x, y), (x + round(auto.screenshot.width / scale), y + round(auto.screenshot.height / scale))
                return label, target
        finally:
            auto.ocr_result = previous

    def dismiss_story_reward(self):
        """任务栏可能露在物品弹窗后面。确认弹窗收尾后再恢复走位。"""
        close = self._match(STORY_ITEM_DISMISS)
        if not close or not self._match(STORY_ITEM_TITLE):
            if self.story_reward_clicked:
                log.info("已确认剧情物品弹窗关闭")
            self.story_reward_frame = None
            self.story_reward_clicked = False
            return None
        if self.story_reward_clicked or self.story_reward_frame is self.frame:
            return False
        previous, self.story_reward_frame = self.story_reward_frame, self.frame
        if previous is None or not self._click(close):
            return False
        self.story_reward_clicked = True
        self.steer_action = self.movie_pending = None
        log.info("已点击剧情物品弹窗，等待关闭")
        return True

    def _watch_field_report(self, close_phone, now):
        self.movie_present = now
        complete = bool(self._match(FIELD_REPORT_TAIL))
        candidate = "close-field-report" if complete else "scroll-field-report"
        if self.movie_pending is None or self.movie_pending[0] != candidate:
            self.movie_pending = candidate, now
            return
        if now - self.movie_pending[1] < (3.0 if complete else 2.0):
            return
        if complete:
            if candidate not in self.movie_acted and self._click(close_phone):
                self.movie_acted.add(candidate)
                self.action_status = "已读完外勤专员短信，继续播放剧情"
                log.info(self.action_status)
            return
        if self.field_report_scrolls >= 2:
            self.action_status = "等待识别外勤专员短信的末条消息"
            return
        (left, top), (right, bottom) = self._match(FIELD_REPORT_LINK)
        if auto.mouse_move((left + right) // 2, (top + bottom) // 2) is False or not self._has_focus():
            return
        if auto.mouse_scroll(2, direction=-1) is not False:
            self.field_report_scrolls += 1
            self.movie_pending = None
            self.action_status = "已翻阅外勤专员短信，等待末条消息"
            log.info(self.action_status)

    def _story_option_key(self, target):
        """Return the key for a matched row in top-to-bottom order."""
        with self._crop(OPTIONS[0].crop):
            boxes = [box for marker in OPTIONS for box in (
                auto.find_element(marker.target, "image_with_multiple_targets", marker.threshold,
                                  take_screenshot=False) or ())]
        if not boxes:
            return None
        centers = sorted((top + bottom) / 2 for (_, top), (_, bottom) in boxes)
        tolerance = max(bottom - top for (_, top), (_, bottom) in boxes) / 2
        rows = []
        for y in centers:
            if not rows or y - rows[-1] > tolerance:
                rows.append(y)
        if len(rows) > 4:
            return None
        target_y = (target[0][1] + target[1][1]) / 2
        matches = [index for index, y in enumerate(rows, start=1) if abs(y - target_y) <= tolerance]
        return str(matches[0]) if len(matches) == 1 else None

    def _choose_story_option(self, target, now):
        if self.movie_option_key is None and (key := self._story_option_key(target)):
            if not self._has_focus():
                return False
            self.movie_option_key = now, target
            if auto.press_key(key, .12) is not False:
                log.info(f"已按 {key} 选择对话选项，等待画面确认")
            return False
        if self.movie_option_key is not None:
            sent_at, original = self.movie_option_key
            if (now - sent_at < STORY_KEY_RECEIPT_DELAY
                    or abs(target[0][1] - original[0][1]) > max(8, original[1][1] - original[0][1])):
                return False
        return self._click(target)

    def play_story(self):
        """让语音原速播完，并报告可见的剧情进展或已提交的短信操作。"""
        if self.frame is None or not self._has_focus():
            self.movie_pending = None
            return False
        if (receipt := self.dismiss_story_reward()) is not None:
            return receipt
        now = time.monotonic()
        close_phone = self._match(PHONE_CLOSE)
        if close_phone and self._match(FIELD_REPORT_PHONE_SCENE):
            self._watch_field_report(close_phone, now)
            return False
        if close_phone and self._match(PHONE_FINISHED):
            self.movie_present = now
            if self.movie_pending is None or self.movie_pending[0] != "close-phone":
                self.movie_pending = "close-phone", now
            elif (now - self.movie_pending[1] >= CHOICE_DELAY and "close-phone" not in self.movie_acted
                  and self._click(close_phone)):
                self.movie_acted.add("close-phone")
                self.movie_phone_header = None
                log.info("短信已显示对话结束，关闭短信并继续播放剧情")
                return True
            return False
        if reply := self._phone_reply():
            label, target = reply
            candidate = "phone-reply", label
            self.movie_present = now
            if self.movie_pending is None or self.movie_pending[0] != candidate:
                self.movie_pending = candidate, now
            elif (now - self.movie_pending[1] >= CHOICE_DELAY and candidate not in self.movie_acted
                  and self._click(target)):
                # 新回复成功发送后，下一封短信也要能独立确认并关闭。
                self.movie_acted.discard("close-phone")
                self.movie_acted.add(candidate)
                self.action_status = "已选择剧情短信回复"
                log.info(self.action_status)
                return True
            return False
        battle_off = self._match(AUTO_BATTLE_OFF)
        if battle_off:
            self.movie_pending = None
            if not self.battle_toggled and self._has_focus():
                self.battle_toggled = auto.press_key(cfg.get_game_hotkey("hotkey_auto_battle", "v")) is not False
            return False
        self.battle_toggled = False

        if self._match(FIELD):
            self.movie_pending = self.movie_observation = None
            self.movie_option_key = None
            self.movie_acted.difference_update(("option", "space"))
            return False
        advance = bool(self._match(CONTINUE))
        option = next((box for marker in OPTIONS if (box := self._match(marker))), None)
        if not self._match(HIDE) and not ((advance or option) and self._match(DIALOG_LOG)):
            self.movie_pending = None
            self.movie_observation = None
            if self.movie_present is not None and now - self.movie_present > 3:
                self.movie_acted.clear()
                self.movie_option_key = None
            return False
        self.movie_present = now
        play_off, speed_on = dialogue_buttons(self.frame[0])
        if option is None and self._match(MEETING_SUBTITLE):
            option = self._match(MEETING_CHOICE)
        observation = (play_off, speed_on, advance, bool(option))
        # 遮挡的倍速按钮不影响对进度的判断。是否操作播放控件仍由各自的证据决定。
        previous = self.movie_observation
        progress = bool(previous and ((advance and not previous[2]) or (previous[3] and not option)))
        if not option and (advance or (previous is not None and not previous[3])):
            self.movie_acted.discard("option")
            self.movie_option_key = None
        if not advance and (option or (previous is not None and not previous[2])):
            self.movie_acted.discard("space")
        if observation != self.movie_observation:
            log.info(f"剧情控件检查：自动播放关闭={play_off}，倍速开启={speed_on}，继续={advance}，选项={bool(option)}")
            self.movie_observation = observation
        candidate, target, delay = None, None, 0.7
        if speed_on and "speed" not in self.movie_acted:
            candidate, target = "speed", self._toolbar_button(SPEED_X)
        elif play_off and speed_on is False and advance and "play" not in self.movie_acted:
            candidate, target = "play", self._toolbar_button(PLAY_X)
        elif option:
            # 同一个菜单的匹配位置可能轻微漂移，也可能在两行间切换。
            # 连续确认菜单，按键未接续时使用当前帧刚识别到的按钮框。
            candidate, target, delay = "option", option, CHOICE_DELAY
        elif advance and play_off is True and speed_on is False:
            # 游戏原速自动播放优先。只有确认自动播放关闭且可继续时才用空格。
            candidate, delay = "space", CHOICE_DELAY
        if not candidate:
            self.movie_pending = None
            self.movie_acted = {key for key in self.movie_acted if isinstance(key, str)}
            self.action_status = "对话由游戏自动播放" if "play" in self.movie_acted else "等待可确认的剧情控件"
            return progress
        if self.movie_pending is None or self.movie_pending[0] != candidate:
            self.movie_pending = candidate, now
            return progress
        if now - self.movie_pending[1] < delay or candidate in self.movie_acted:
            return progress
        if candidate == "option":
            acted = self._choose_story_option(target, now)
        elif candidate == "space":
            acted = self._has_focus() and auto.press_key("space", .12) is not False
        else:
            acted = self._click(target)
        if acted:
            self.movie_acted.add(candidate)
            self.action_status = {"speed": "已请求恢复原速", "play": "已请求启用游戏自动播放",
                                  "space": "已按空格推进对白"}.get(
                candidate, "已选择画面上的对话选项")
            log.info(self.action_status)
            self.movie_pending = None
        return progress


class WindowsChestDriver(WindowsRouteDriver):
    def __init__(self, controller):
        super().__init__(controller)
        self.chest_frame = None
        self.chest_steering = QuestSteering(max_detours=6)
        self.chest_reading_log = None
        self.chest_distance = None
        self.gate_steering = JumpGateSteering()
        self.gate_approach = JumpGateApproach()
        self.last_gate_point = None
        self.gate_exhausted = False
        self.jump_started = False
        self.jump = SideScrollSteering()
        self.jump_chest_x = None
        self.jump_approaches = 0
        self.jump_claimed = False
        self.academy_chest_scene = None
        self.chest_filter_applied = False
        self.chest_tool_scanned = set()
        self.chest_tool_center = None
        self.chest_tool_slot = None

    def _treasure_filter_command(self):
        if not self._match(CONSUMABLES_FILTER_CONFIRM):
            return None
        image = self.frame[0]
        for command, category, y in TOOL_CATEGORIES:
            if not self._match(category):
                return None
            box = (round(.474 * image.width), round((y - .008) * image.height),
                   round(.484 * image.width), round((y + .008) * image.height))
            # 空框为浅灰，勾选后变成橙底白勾。只在确认状态后进入下一项。
            sample = image.crop(box).convert("RGB")
            if not sample.width or not sample.height:
                return None
            orange = sum(r >= 185 and 70 <= g <= 185 and g - b >= 37 and r - g >= 36
                         for r, g, b in sample.getdata())
            if orange < sample.width * sample.height * .24:
                return command
        return "apply-tool-filter"

    def _inventory_tool(self, region):
        self.chest_tool_slot = None
        self.chest_tool_center = None
        tool = ACADEMY_TREASURE_TOOL if region in ("生研院", "千星城中心城区") else TREASURE_TOOL
        names = self._labels(TOOL_DETAIL_NAME)
        if tool in names:
            if self._match(USE_TOOL) and inventory_use_enabled(self.frame[0]):
                return "ready"
            return "blocked"
        if not self.chest_filter_applied:
            return "filter" if self._match(CONSUMABLES_FILTER) else None
        if not names:
            return None
        for x, y in inventory_slot_centers(self.frame[0]):
            if (x, y) not in self.chest_tool_scanned:
                self.chest_tool_center = (x, y)
                self.chest_tool_slot = self._relative_box(x - .020, y - .020, .04, .04)
                return "inspect"
        return "unavailable"

    def _jump_reward(self):
        labels = self._labels(CHEST_REWARD_SIDE, minimum=.69)
        loot = ("乐园纪念币", "信用点", "开拓阅历", "冒险记录", "稀薄以太", "遗失碎金")
        if any("星琼" in label for label in labels) and any(item in label for item in loot for label in labels):
            return True
        return bool(self._match(Landmark("text", "获得物品", CHEST_REWARD_POPUP)) and
                    self._match(Landmark("text", "星琼", CHEST_REWARD_POPUP, include=True)))

    def _map_count(self, area):
        if not area or not (box := self._match(Landmark("text", area, MAP_AREAS))):
            return None
        image, bounds, scale = self.frame
        # 只读当前深色选中行，避免把列表中的同名地图误当成正在显示的地图。
        y = round(((box[0][1] + box[1][1]) / 2 - bounds[1]) * scale)
        if not 6 <= y < image.height - 6:
            return None
        highlight = image.crop((int(.887 * image.width), y - 6, int(.94 * image.width), y + 6))
        if highlight.convert("L").resize((1, 1)).getpixel((0, 0)) > 78:
            return None
        # 地图计数是固定的一行。检测文字框时，「1 / 22」可能被拆成重叠的两段。
        labels = self._labels(LOOT_COUNT, minimum=.85, recognition_only=True)
        count = parse_count(labels[0]) if len(labels) == 1 else None
        if count is None:
            count = parse_count(" ".join(self._labels(LOOT_COUNT, minimum=.65)))
        return ChestCount(area, *count) if count else None

    def _field_chest_frame(self):
        if self._match(STORY_HUD):
            return ChestFrame("story")
        areas = self._labels(WORLD_NAME)
        area = areas[0].lstrip("·•◆ ") if len(areas) == 1 else None
        if not area:
            return ChestFrame("field")
        prompt = self._nearby_interaction(TREASURE_PROMPTS, exact=True)
        if prompt:
            return ChestFrame("field", area=area, prompt=prompt)
        if area == JUMP_TREASURE_AREA:
            image = self.frame[0]
            gate = downhill_jump_gate(image, self.last_gate_point)
            portal = world_jump_gate(image)
            if gate or portal or self.last_gate_point is not None:
                gate_prompt = self._nearby_interaction(JUMP_GATE_PROMPTS)
                if gate or portal or gate_prompt:
                    return ChestFrame("field", area=area, gate=gate, world_gate=portal, gate_prompt=gate_prompt,
                                      gate_exhausted=self.gate_exhausted)
        marker = chest_reading(self.frame[0], self._read_marker_distance, self.chest_distance)
        if marker:
            (x, y), distance = marker
            marker = (round(x / 8) * 8, round(y / 8) * 8), distance
        return ChestFrame("field", area=area, marker=marker, gate_exhausted=self.gate_exhausted)

    def observe_chest(self, region):
        self.observe(())
        self.academy_chest_scene = None
        if self.frame is None:
            frame = ChestFrame("unknown")
        elif self.jump_claimed:
            frame = ChestFrame("jump", reward=self._jump_reward())
        elif self._match(CONSUMABLES_FILTER_TITLE):
            frame = ChestFrame("consumables-filter", tool=self._treasure_filter_command())
        elif self._match(BAG):
            if self._match(CONSUMABLES):
                tool = self._inventory_tool(region)
                frame = ChestFrame("consumables", tool=tool, tool_slot=self.chest_tool_center)
            else:
                frame = ChestFrame("bag")
        elif (academy_scene := self._academy_scene()) is not None:
            self.academy_chest_scene = academy_scene
            prompt = self._nearby_interaction(TREASURE_PROMPTS, exact=True)
            frame = ChestFrame("jump", prompt=prompt, jump_command="advance-jump",
                               reward=bool(prompt and self._jump_reward()))
        elif self._match(JUMP_TITLE) and self._match(JUMP_BUTTON) and self._match(JUMP_ARROW_BUTTON):
            image = self.frame[0]
            self.jump_started = self.jump_started or downhill_jump_start(image) or (
                (jump_ghost_wall(image) or jump_large_ghost(image)) and side_scroll_door(image) is not None)
            self.jump_chest_x = side_scroll_chest(image)
            prompt = self._nearby_interaction(TREASURE_PROMPTS, exact=True)
            command = None
            if prompt is None:
                if self.jump_chest_x is not None:
                    command = "approach-jump-chest"
                elif self.jump_started:
                    command = "exit-jump" if self._nearby_interaction(JUMP_EXIT_PROMPTS) else "advance-jump"
            frame = ChestFrame("jump", prompt=prompt, jump_command=command,
                               reward=bool(prompt and self._jump_reward()))
        elif self._match(FIELD):
            frame = self._field_chest_frame()
        elif self._match(NAVIGATION):
            if self._match(STAR_MAP):
                frame = ChestFrame("map", count=self._map_count(region))
            elif self._match(TREASURE_DETAIL):
                status = "trackable" if self._match(TRACK_TREASURE) else "tracking" if self._match(STOP_TRACK_TREASURE) else None
                frame = ChestFrame("treasure-map", tool=status)
            else:
                frame = ChestFrame("story")
        elif self._match(TRACKED):
            frame = self._field_chest_frame()
        elif self._match(TRACKING_CONFIRM) and is_tracking_teleport(" ".join(self._labels(TRACKING_BODY))):
            frame = ChestFrame("teleport-confirm")
        else:
            frame = ChestFrame("unknown")
        self.chest_frame = frame
        return frame

    def act_chest(self, command):
        if not self._has_focus() or self.frame is None:
            return False
        scene = self.chest_frame.scene
        if command in ("close-map", "close-marker-map") and scene in ("map", "treasure-map"):
            return auto.press_key("esc", .14) is not False
        if command == "close-bag" and scene in ("bag", "consumables"):
            return auto.press_key("esc", .14) is not False
        if command == "close-filter" and scene == "consumables-filter":
            return auto.press_key("esc", .14) is not False
        if scene == "consumables-filter" and self.chest_frame.tool == command:
            if command == "apply-tool-filter":
                self.chest_filter_applied = self._click(self._match(CONSUMABLES_FILTER_CONFIRM))
                return self.chest_filter_applied
            for name, category, _ in TOOL_CATEGORIES:
                if command == name:
                    return self._click(self._match(category))
        if command == "select-tool" and scene == "consumables" and self.chest_frame.tool == "inspect":
            if self._click(self.chest_tool_slot):
                self.chest_tool_scanned.add(self.chest_tool_center)
                return True
            return False
        if command == "open-map" and scene == "field":
            return self.act(Action("navigate", "m"))
        if command == "open-bag" and scene == "field":
            return self.act(Action("navigate", "b"))
        if command == "consumables" and scene == "bag":
            return self._click(self._relative_box(.497, .045, .018, .031))
        if command == "filter-consumables" and scene == "consumables" and self.chest_frame.tool == "filter":
            return self._click(self._match(CONSUMABLES_FILTER))
        if command == "use-tool" and scene == "consumables" and self.chest_frame.tool == "ready":
            return self._click(self._match(USE_TOOL))
        if command == "track" and scene == "treasure-map":
            return self._click(self._match(TRACK_TREASURE))
        if command == "teleport" and scene == "teleport-confirm":
            self.chest_distance = None
            self.gate_steering = JumpGateSteering()
            self.gate_approach = JumpGateApproach()
            self.last_gate_point = None
            self.gate_exhausted = False
            return self._click(self._match(TRACKING_CONFIRM))
        if command == "open-chest" and scene == "field" and self.chest_frame.prompt:
            return self.act(Action("interact"))
        if command == "enter-jump" and scene == "field" and self.chest_frame.gate_prompt:
            self.chest_distance = None
            entered = self.act(Action("interact"))
            self.jump_started = entered or self.jump_started
            return entered
        if command == "exit-jump" and scene == "jump" and self.chest_frame.jump_command == command:
            self.chest_distance = None
            return auto.press_key(cfg.get_game_hotkey("hotkey_interact", "f"), .13) is not False
        if command == "open-jump-chest" and scene == "jump" and self.chest_frame.prompt and not self.chest_frame.reward:
            key = cfg.get_game_hotkey("hotkey_interact", "f")
            self.jump_claimed = auto.press_key(key, .13) is not False
            return self.jump_claimed
        if command == "approach-jump-chest" and scene == "jump" and self.chest_frame.jump_command == command:
            if self.jump_chest_x is None or self.jump_approaches >= 8:
                return False
            offset = self.jump_chest_x - .428
            self.jump_approaches += 1
            return self._move_camera_or_character("a" if offset < 0 else "d", min(.58, max(.18, 3.2 * abs(offset))))
        if command == "advance-jump" and scene == "jump" and self.chest_frame.jump_command == command:
            if self.academy_chest_scene == ACADEMY_SHAFT_SCENE:
                return self._academy_shaft_course(hunt=True)
            if self.academy_chest_scene == ACADEMY_BALANCE_SCENE:
                return self._academy_balance_course(hunt=True)
            if self.academy_chest_scene == ACADEMY_JUMP_SCENE:
                return self._academy_spring_course(hunt=True)
            image = self.frame[0]
            move = self.jump.choose(jump_landscape(image), wall=jump_ghost_wall(image),
                                    large_ghost=jump_large_ghost(image))
            if move is None:
                return False
            log.info(f"二次元 JUMP 走位 {self.jump.steps}：{move}，连续未移动 {self.jump.stalled} 次")
            if move == "walk":
                return self._move_camera_or_character("d", .95)
            jump_box = self._relative_box(.878, .701, .032, .034)
            if move in ("shoot", "air-shot"):
                # 横版关卡的右键是射箭，左键是跳跃。仅在已识别的射箭控件内取点。
                from pyautogui import click

                if move == "air-shot" and not self._click(jump_box):
                    return False
                if not self._has_focus():
                    return False
                pause_ctl.check_stop()
                box = self._relative_box(.791, .777, .022, .040)
                x, y = auto.calculate_click_position(box, (random.randint(-4, 4), random.randint(-3, 3)))
                click(x, y, button="right")
                return True
            if not self._click(jump_box) or not self._has_focus() or auto.press_key_down("d") is False:
                return False
            try:
                for _ in range(2 if move == "leap" else 0):
                    time.sleep(.15)
                    if not self._click(jump_box):
                        return False
                time.sleep(.50 if move == "leap" else .36)
                return True
            finally:
                auto.press_key_up("d")
        if command == "approach-jump" and scene == "field":
            gate, portal = self.chest_frame.gate, self.chest_frame.world_gate
            if gate:
                self.last_gate_point = gate[0]
            if self.gate_approach.moves >= 18:
                self.gate_exhausted = True
                return False
            if step := self.gate_approach.choose(portal, gate):
                self.gate_steering = JumpGateSteering()
                log.info(f"入口机关位置 {portal or gate[0]}，动作 {step[0]} {step[1]}")
                return self._move_camera_or_character(*step)
            if not gate:
                return False
            point, heading = gate
            step = self.gate_steering.choose(point, heading)
            if step is None:
                self.gate_exhausted = True
                return False
            log.info(f"走向二次元入口，小地图位置 {point}，动作 {step[0]} {step[1]}")
            return self._move_camera_or_character(*step)
        if command == "move" and scene == "field" and self.chest_frame.marker:
            point, distance = self.chest_frame.marker
            self.chest_distance = distance
            step = self.chest_steering.choose(point, distance, "d")
            if step is None:
                return False
            reading = (point, distance, step[0])
            if reading != self.chest_reading_log:
                log.info(f"寻宝标记距角色 {distance} 米，位置 {point}，动作 {step[0]} {step[1]}")
                self.chest_reading_log = reading
            return self._move_camera_or_character(*step)
        return False


def _ensure_visible_game_client(controller):
    """Keep foreground captures and clicks inside the current monitor."""
    import pywintypes
    import win32api
    import win32con

    handle = controller.get_window_handle()
    if not handle:
        return False
    try:
        monitor = win32api.MonitorFromWindow(handle, win32con.MONITOR_DEFAULTTONEAREST)
        info = win32api.GetMonitorInfo(monitor)
        screen_left, screen_top, screen_right, screen_bottom = info["Monitor"]

        def client_visible():
            _, _, width, height = win32gui.GetClientRect(handle)
            x, y = win32gui.ClientToScreen(handle, (0, 0))
            return (width > 0 and height > 0 and screen_left <= x <= screen_right - width
                    and screen_top <= y <= screen_bottom - height)

        if client_visible():
            return True
        left, top, right, bottom = win32gui.GetWindowRect(handle)
        work_left, work_top, work_right, work_bottom = info["Work"]
        width, height = right - left, bottom - top
        if not (0 < width <= work_right - work_left and 0 < height <= work_bottom - work_top):
            return False
        x = min(max(left, work_left), work_right - width)
        y = min(max(top, work_top), work_bottom - height)
        if (x, y) == (left, top):
            return False
        flags = win32con.SWP_NOACTIVATE | win32con.SWP_NOZORDER | win32con.SWP_NOSIZE | win32con.SWP_ASYNCWINDOWPOS
        pause_ctl.checkpoint()
        win32gui.SetWindowPos(handle, 0, x, y, 0, 0, flags)
        deadline = time.monotonic() + 1.0
        while time.monotonic() < deadline:
            pause_ctl.checkpoint()
            if client_visible():
                log.info("已将游戏窗口移回显示器可见范围")
                return True
            time.sleep(.05)
    except pywintypes.error as error:
        log.debug(f"无法核对游戏窗口的可见范围：{error}")
    return False


def run(mode, run_session):
    path = Path(data_dir()) / "field_routes" / f"{mode}.json"
    if mode == "story" and not path.exists():
        path = Path("assets/field_routes/story.json")
    try:
        route = None if mode == "chest" and not path.exists() else load_route(path, mode)
    except (OSError, ValueError) as error:
        message = f"无法读取跑图路线 {path}：{error}"
        log.warning(message)
        run_session.note(reason="field_route_invalid", error=message)
        return False

    if not game.ensure_game_ready():
        run_session.note(reason="field_route_game_not_ready", error="请打开游戏并保留前台游戏窗口")
        return False
    controller = game.get_game_controller()
    if not controller.switch_to_game(force=True):
        run_session.note(reason="field_route_game_not_ready", error="无法切换到前台游戏窗口")
        return False
    if not _ensure_visible_game_client(controller):
        message = "游戏画面超出屏幕可见范围，请将游戏窗口移回屏幕内或在游戏内切换全屏"
        log.warning(message)
        run_session.note(reason="field_route_window_clipped", error=message)
        return False
    active_clock = lambda: time.monotonic() - pause_ctl.paused_seconds
    pause_time = lambda: pause_ctl.paused_seconds
    if route is None:
        driver = WindowsChestDriver(controller)
        hunt = run_hunt(driver, check=pause_ctl.checkpoint, report=log.info, clock=active_clock, pause_time=pause_time)
        if hunt.ok:
            log.info(hunt.message)
        else:
            log.warning(hunt.message)
            run_session.note(reason="field_chest_unverified", error=hunt.message)
        run_session.update_record(field_route={
            "route": "跑图寻宝",
            "confirmed": int(bool(hunt.receipt or (hunt.after and hunt.before and hunt.after.confirms(hunt.before)))),
            "area": hunt.before.area if hunt.before else None,
            "before": hunt.before.opened if hunt.before else None,
            "after": hunt.after.opened if hunt.after else None,
            "total": hunt.before.total if hunt.before else None,
            "receipt": hunt.receipt,
        })
        return hunt.ok
    driver = WindowsRouteDriver(controller)
    if mode == "story":
        driver.return_from_jump()
    result = run_route(
        route, driver, check=pause_ctl.checkpoint, report=log.info,
        clock=active_clock, pause_time=pause_time,
    )
    if result.ok:
        log.info(result.message)
    else:
        log.warning(f"{result.message} {driver.diagnostic()}")
        run_session.note(reason="field_route_checkpoint_unverified", error=result.message)
    run_session.update_record(field_route={"route": route.title, "confirmed": result.completed, "total": len(route.steps)})
    return result.ok
