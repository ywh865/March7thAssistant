from app.run.cards import CurrentRunCard
from module.overview.run_data import RunView, field_route_display


def test_story_progress_is_visible_and_clears_on_the_next_task(qtbot):
    card = CurrentRunCard()
    qtbot.addWidget(card)
    story = {"field_route": {"kind": "route", "route": "为何一切尚未消失？", "confirmed": 7,
                             "total": 13, "action": "approach"}}

    card.setRunning(RunView(state="running", title="主线观影",
                            field_route=field_route_display(story, "story-route", "running")))
    assert not card.routePanel.isHidden()
    assert card.routeBar.value() == 7 and card.routeBar.maximum() == 13
    assert "7 / 13" in card.routeCount.text()

    card.setRunning(RunView(state="running", title="完整运行"))
    assert card.routePanel.isHidden()


def test_puzzle_and_receipt_display_remain_distinct(qtbot):
    card = CurrentRunCard()
    qtbot.addWidget(card)
    data = {"kind": "hunt", "phase": "puzzle", "area": "寂灭空飨妖都", "before": 23, "total": 30,
            "puzzle": "二次元 JUMP！", "activity": "jump"}
    route = field_route_display({"field_route": data}, "chest-route", "running")
    card.setFieldRoute(route)
    assert not card.routePanel.isHidden() and card.routeBar.isHidden()
    assert card.stepper.count() == 4
    assert route.steps[2].status == "running" and route.steps[3].status == "pending"
    assert "23 / 30" in card.routeCount.text()

    manual = dict(data, manual_puzzle="浮脂溯源", message="请在游戏中完成机关，再启动寻宝。")
    stopped = field_route_display({"field_route": manual}, "chest-route", "failed")
    card.setFieldRoute(stopped)
    assert "浮脂溯源" in card.routeTitle.text()
    assert card.routeDetail.text() == manual["message"]
    assert stopped.steps[2].status == "failed" and stopped.steps[3].status == "pending"

    verified = dict(data, phase="verify", confirmed=1, after=24)
    result = field_route_display({"field_route": verified}, "chest-route", "success")
    card.setFieldRoute(result)
    assert "23 / 30 → 24 / 30" in card.routeCount.text()
    assert result.steps[3].status == "success"


def test_older_hunt_receipts_do_not_infer_a_puzzle():
    data = {"route": "跑图寻宝", "area": "妖都", "before": 1, "after": 2, "total": 3, "confirmed": 1}
    result = field_route_display({"field_route": data}, "chest-route", "success")
    assert result.steps[2].status == "skipped"
    assert result.steps[3].status == "success"


def test_waiting_for_cycrane_chest_keeps_completed_puzzle_visible():
    data = {"phase": "verify", "kind": "hunt", "puzzle": "兆算玉璃", "before": 2, "total": 10,
            "activity": "jade_chest"}
    route = field_route_display({"field_route": data}, "chest-route", "running")
    assert route.steps[2].status == "success" and route.steps[3].status == "running"
    assert "机巧鸟" in route.detail


def test_ticker_reward_has_no_chest_increment():
    data = {"phase": "verify", "kind": "hunt", "puzzle": "梦境迷钟", "before": 2, "total": 10,
            "receipt": "ticker_reward", "confirmed": 0}
    route = field_route_display({"field_route": data}, "chest-route", "success")
    assert route.steps[3].name == "核对奖励"
    assert route.steps[3].status == "success"
    assert "2 / 10" in route.count and "→" not in route.count


def test_ai_suggestions_show_alongside_the_manual_handoff(qtbot):
    card = CurrentRunCard()
    qtbot.addWidget(card)
    data = {"kind": "hunt", "phase": "puzzle", "puzzle": "匣里流光", "manual_puzzle": "匣里流光",
            "message": "机关进度未确认", "ai_status": "ready", "ai_steps": ["检查最左侧承接器的朝向"]}
    route = field_route_display({"field_route": data}, "chest-route", "failed")
    card.setFieldRoute(route)
    assert "机关进度未确认" in card.routeDetail.text()
    assert "AI 路线建议" in card.routeDetail.text()
    assert "检查最左侧承接器的朝向" in card.routeDetail.text()
    assert route.steps[2].status == "failed"


def test_stopped_history_clears_in_flight_ai_status():
    for status in ("waiting", "checking_move", "cancelled"):
        data = {"kind": "hunt", "phase": "track", "ai_status": status, "ai_steps": ["查看前方路口"]}
        route = field_route_display({"field_route": data}, "chest-route", "stopped")
        assert "已停止云端 AI 辅助" in route.detail
        assert "查看前方路口" in route.detail
