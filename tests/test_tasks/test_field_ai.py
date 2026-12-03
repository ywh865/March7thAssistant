from base64 import b64decode
from io import BytesIO
import json
from threading import Event
from unittest.mock import Mock

from PIL import Image
import pytest

from module.field_route_ai import Advice, ask_vision, endpoint_url, parse_advice, screenshot_data
from tasks.field_hex import run_hex


def test_vision_payload_masks_uid_and_restricts_output():
    frame = Image.new("RGB", (1920, 1080), "white")
    data = screenshot_data(frame)
    screenshot = Image.open(BytesIO(b64decode(data.split(",", 1)[1])))
    assert screenshot.size == (1280, 720)
    assert screenshot.getpixel((30, 706)) == (0, 0, 0)
    assert frame.getpixel((30, 1060)) == (255, 255, 255)
    assert parse_advice('{"steps":["向左绕行"], "move":"a"}', False) == Advice(("向左绕行",))
    with pytest.raises(ValueError):
        parse_advice('{"steps":["点这里"], "move":"f"}', True)
    with pytest.raises(ValueError):
        endpoint_url("http://example.com/v1")


def test_vision_request_disables_redirect_and_parses_advice(monkeypatch):
    response = Mock(status_code=200)
    response.__enter__ = Mock(return_value=response)
    response.__exit__ = Mock(return_value=False)
    response.iter_content.return_value = [json.dumps({"choices": [{"message": {
        "content": '{"steps":["往右短走"],"move":"d"}',
    }}]}).encode()]
    post = Mock(return_value=response)
    monkeypatch.setattr("module.field_route_ai.requests.post", post)
    endpoint = endpoint_url("https://example.com/v1/")
    status, advice = ask_vision(endpoint, "sample-key", "vision-model", Image.new("RGB", (192, 108)),
                                {"area": "流云渡"}, allow_move=True, check=lambda: None)
    assert (status, advice) == ("ready", Advice(("往右短走",), "d"))
    args, kwargs = post.call_args
    assert args == ("https://example.com/v1/chat/completions",)
    assert kwargs["allow_redirects"] is False
    assert kwargs["json"]["messages"][1]["content"][1]["image_url"]["url"].startswith("data:image/jpeg;base64,")


def test_slow_service_does_not_hold_the_hunt_open(monkeypatch):
    finished = Event()

    def request(*args):
        cancel = args[-1]
        assert cancel.wait(2)
        finished.set()
        return "ready", Advice(("进入另一个场景",), "w")

    monkeypatch.setattr("module.field_route_ai._request", request)
    status, advice = ask_vision("https://example.com/v1/chat/completions", "sample-key", "vision-model",
                                Image.new("RGB", (192, 108)), {}, allow_move=True, check=lambda: None, timeout=.05)
    assert (status, advice) == ("timeout", None)
    assert finished.wait(1)


@pytest.mark.parametrize("frames,expected_moves,success", [
    (["front", "front", "left", "left", "reward", "reward"], ["front", "left"], True),
    (["front", "front"], ["front"], False),
    (["right", "right"], [], False),
])
def test_hex_turns_only_after_receiving_the_expected_board(frames, expected_moves, success):
    readings = iter(frames)
    now = 0
    moves = []

    def sleep(seconds):
        nonlocal now
        now += seconds

    def turn(before):
        moves.append(before)
        return True

    assert run_hex(lambda: next(readings, frames[-1]), turn, check=lambda: None,
                   clock=lambda: now, sleep=sleep) is success
    assert moves == expected_moves
