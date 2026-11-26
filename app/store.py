"""内存存储：试排方案与逐拍试走会话（进程内字典，重启清空）。"""
from __future__ import annotations

import uuid

from .engine import initial_state
from .models import RehearsalCreate
from .planner import plan_rehearsal

_rehearsals: dict[str, dict] = {}
_sessions: dict[str, dict] = {}


def create_rehearsal(payload: RehearsalCreate) -> str:
    plan = plan_rehearsal(payload)
    rid = uuid.uuid4().hex[:12]
    _rehearsals[rid] = {
        "id": rid,
        "payload": payload,
        "plan": plan,
    }
    return rid


def get_rehearsal(rid: str) -> dict:
    if rid not in _rehearsals:
        raise KeyError(rid)
    return _rehearsals[rid]


def list_rehearsals() -> list[dict]:
    return [
        {"rehearsal_id": rid, "fork_beat": r["plan"]["fork_beat"]}
        for rid, r in _rehearsals.items()
    ]


def _new_session(rec: dict, beat: int, state: tuple, command, resumed_from) -> str:
    sid = uuid.uuid4().hex[:12]
    payload = rec["payload"]
    _sessions[sid] = {
        "id": sid,
        "rehearsal_id": rec["id"],
        "beat": beat,  # 已走到的全局拍号（下一拍走 beat + 1）
        "state": state,  # 该拍结束时的状态（含在途换页目标页与剩余拍数）
        "command": command,
        "finished": False,
        "durations": {int(p): d for p, d in payload.durations.items()},
        "plan": rec["plan"],
        "payload": payload,
        "history": [],  # 只记本会话实际走过的拍（续走会话从空开始）
        "resumed_from_beat": resumed_from,
    }
    return sid


def create_session(rid: str) -> str:
    rec = get_rehearsal(rid)
    payload = rec["payload"]
    return _new_session(
        rec, 0, initial_state(payload.start_page_a, payload.start_page_b), None, None
    )


def create_resume_session(rid: str, beat: int, state: tuple, command) -> str:
    """掉线找回：以第 beat 拍结束时的状态建续走会话。"""
    rec = get_rehearsal(rid)
    return _new_session(rec, beat, state, command, beat)


def get_session(sid: str) -> dict:
    if sid not in _sessions:
        raise KeyError(sid)
    return _sessions[sid]
