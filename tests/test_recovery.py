"""掉线找回 / 续走测试。

场景：
- 跨分岔恢复：记录跨过分岔首拍，唯一候选，恢复点在途换页（保留目标页与剩余拍数），
  续走会话接着走到末拍，历史只记恢复后走过的拍。
- 多解画面：候选 > 1 时不建会话，同一 (结束拍, 口令) 的多种对齐只算一个候选。
- 唯一候选但在末拍：不建会话。
- 分岔前恢复：口令为空，续走走到分岔首拍仍要口令。
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"


def load_example(name: str) -> dict:
    return json.loads((EXAMPLES / name).read_text())


def create(payload: dict) -> str:
    resp = client.post("/rehearsals", json=payload)
    assert resp.status_code == 200, resp.text
    return resp.json()["rehearsal_id"]


def scene(screen_a: dict, screen_b: dict) -> dict:
    """由一拍的两屏快照生成画面记录：换页屏记 turning，否则记页号。"""
    def rec(snap):
        return {"turning": True} if snap["turning"] else {"page": snap["page"]}

    return {"a": rec(screen_a), "b": rec(screen_b)}


def walk(rid: str, beats: int, command: str | None = None, fork_beat: int | None = None):
    """新建会话并走 beats 拍，返回 (session_id, 逐拍结果列表)。"""
    sid = client.post(f"/rehearsals/{rid}/sessions").json()["session_id"]
    out = []
    for _ in range(beats):
        body = {}
        if fork_beat is not None and len(out) + 1 == fork_beat:
            body = {"command": command}
        r = client.post(f"/sessions/{sid}/step", json=body)
        assert r.status_code == 200, r.text
        out.append(r.json())
    return sid, out


# --------------------------------------------------------------------------- #
# 跨分岔恢复：唯一候选 + 在途换页保留 + 历史只记恢复后的拍
# --------------------------------------------------------------------------- #
def test_recover_cross_fork_resume_with_inflight_turn():
    rid = create(load_example("recovery_demo.json"))  # 分岔首拍 = 4
    fork_beat = 4

    # 原会话沿 coda 走到第 7 拍，随后“掉线”
    sid0, walked = walk(rid, 7, command="coda", fork_beat=fork_beat)
    # 舞台助理按先后录入第 3、4、5、7 拍的画面（中间漏记第 6 拍），记录跨过分岔
    scenes = [
        scene(walked[i]["screen_a"], walked[i]["screen_b"]) for i in (2, 3, 4, 6)
    ]

    r = client.post(f"/rehearsals/{rid}/recover", json={"scenes": scenes})
    assert r.status_code == 200, r.text
    body = r.json()

    # 唯一候选：第 7 拍、口令 coda（跨过分岔）
    assert body["candidates"] == [
        {
            "beat": 7,
            "section": "coda",
            "command": "coda",
            "is_fork_beat": False,
            "is_final_beat": False,
        }
    ]
    assert body["resumed"] is True
    sid = body["session_id"]

    # 恢复点状态：第 7 拍结束时 B 屏在途换页 4 -> 6，还剩 1 拍
    state = body["resume_state"]
    assert state["beat"] == 7 and state["next_beat"] == 8
    assert state["screen_b"]["turning"] is True
    assert state["screen_b"]["target"] == 6
    assert state["screen_b"]["remaining"] == 1
    assert state["screen_a"] == {
        "screen": "A", "page": 5, "turning": False,
        "target": None, "remaining": 0, "visible": True,
    }

    # 续走会话：从第 8 拍接着走，口令已恢复，历史为空
    sess = client.get(f"/sessions/{sid}").json()
    assert sess["next_beat"] == 8
    assert sess["command"] == "coda"
    assert sess["resumed_from_beat"] == 7
    assert sess["history"] == []

    # 接着走到末拍（第 9 拍），每拍画面与原会话继续走的结果一致
    for _ in range(2):  # 原会话补走第 8、9 拍作为对照
        r = client.post(f"/sessions/{sid0}/step", json={})
        assert r.status_code == 200, r.text
        walked.append(r.json())
    for expect in walked[7:]:
        r = client.post(f"/sessions/{sid}/step", json={})
        assert r.status_code == 200, r.text
        got = r.json()
        for key in ("beat", "section", "visible_pages", "turning", "screen_a", "screen_b"):
            assert got[key] == expect[key], key
    assert got["finished"] is True

    # 历史只记恢复后实际走过的拍（第 8、9 拍）
    history = client.get(f"/sessions/{sid}").json()["history"]
    assert [h["beat"] for h in history] == [8, 9]


def test_recover_pre_fork_command_is_null_and_fork_still_needs_command():
    rid = create(load_example("recovery_demo.json"))

    # 第 1、2 拍的画面：A 屏 1 -> 换页中，B 屏一直是 2
    scenes = [
        {"a": {"page": 1}, "b": {"page": 2}},
        {"a": {"turning": True}, "b": {"page": 2}},
    ]
    r = client.post(f"/rehearsals/{rid}/recover", json={"scenes": scenes})
    body = r.json()
    # 分岔前口令为空
    assert body["candidates"] == [
        {
            "beat": 2,
            "section": "shared",
            "command": None,
            "is_fork_beat": False,
            "is_final_beat": False,
        }
    ]
    assert body["resumed"] is True
    sid = body["session_id"]

    # 第 3 拍直接走；第 4 拍（分岔首拍）仍必须给口令
    assert client.post(f"/sessions/{sid}/step", json={}).status_code == 200
    r = client.post(f"/sessions/{sid}/step", json={})
    assert r.status_code == 409
    assert r.json()["detail"]["error"] == "command_required"
    r = client.post(f"/sessions/{sid}/step", json={"command": "coda"})
    assert r.status_code == 200
    assert r.json()["is_fork_beat"] is True


# --------------------------------------------------------------------------- #
# 多解画面：不建会话；同一 (结束拍, 口令) 的多种对齐只算一个候选
# --------------------------------------------------------------------------- #
def test_recover_multiple_candidates_no_session():
    rid = create(load_example("inflight_fork.json"))
    turning = {"a": {"page": 1}, "b": {"turning": True}}

    # 两条记录：候选落在第 4 拍（repeat/coda 两种口令）与第 5、6 拍（coda）
    r = client.post(f"/rehearsals/{rid}/recover", json={"scenes": [turning, turning]})
    body = r.json()
    assert body["resumed"] is False
    assert body["session_id"] is None
    assert "无法唯一确定" in body["reason"]
    got = {(c["beat"], c["command"]) for c in body["candidates"]}
    assert got == {(4, "repeat"), (4, "coda"), (5, "coda"), (6, "coda")}

    # 三条记录：(6, coda) 有多种对齐（连续 4-6 / 漏第 4 拍 / 漏第 5 拍），只算一个候选
    r = client.post(
        f"/rehearsals/{rid}/recover", json={"scenes": [turning, turning, turning]}
    )
    got = [(c["beat"], c["command"]) for c in r.json()["candidates"]]
    assert got == [(5, "coda"), (6, "coda")]


def test_recover_unique_candidate_at_final_beat_no_session():
    rid = create(load_example("inflight_fork.json"))
    # coda 路线第 6、7 拍的画面，第 7 拍是 coda 末拍
    scenes = [
        {"a": {"page": 1}, "b": {"turning": True}},
        {"a": {"page": 1}, "b": {"page": 6}},
    ]
    r = client.post(f"/rehearsals/{rid}/recover", json={"scenes": scenes})
    body = r.json()
    assert body["candidates"] == [
        {
            "beat": 7,
            "section": "coda",
            "command": "coda",
            "is_fork_beat": False,
            "is_final_beat": True,
        }
    ]
    assert body["resumed"] is False
    assert body["session_id"] is None
    assert "末拍" in body["reason"]


# --------------------------------------------------------------------------- #
# 边界与校验
# --------------------------------------------------------------------------- #
def test_recover_no_match_returns_empty_candidates():
    rid = create(load_example("recovery_demo.json"))
    scenes = [{"a": {"page": 1}, "b": {"page": 2}}] * 2  # 第 2 拍 A 屏其实在换页
    r = client.post(f"/rehearsals/{rid}/recover", json={"scenes": scenes})
    body = r.json()
    assert body["candidates"] == []
    assert body["resumed"] is False
    assert "没有吻合" in body["reason"]


def test_recover_unknown_rehearsal_404():
    scenes = [{"a": {"page": 1}, "b": {"page": 2}}] * 2
    r = client.post("/rehearsals/nope/recover", json={"scenes": scenes})
    assert r.status_code == 404


@pytest.mark.parametrize("count", [1, 7])
def test_recover_scene_count_validation(count):
    rid = create(load_example("recovery_demo.json"))
    scenes = [{"a": {"page": 1}, "b": {"page": 2}}] * count
    r = client.post(f"/rehearsals/{rid}/recover", json={"scenes": scenes})
    assert r.status_code == 422


def test_recover_screen_must_be_page_or_turning():
    rid = create(load_example("recovery_demo.json"))
    base = {"a": {"page": 1}, "b": {"page": 2}}
    # 既不填页号也不选换页
    bad1 = [base, {"a": {}, "b": {"page": 2}}]
    assert client.post(f"/rehearsals/{rid}/recover", json={"scenes": bad1}).status_code == 422
    # 页号与换页同时给
    bad2 = [base, {"a": {"page": 1, "turning": True}, "b": {"page": 2}}]
    assert client.post(f"/rehearsals/{rid}/recover", json={"scenes": bad2}).status_code == 422
