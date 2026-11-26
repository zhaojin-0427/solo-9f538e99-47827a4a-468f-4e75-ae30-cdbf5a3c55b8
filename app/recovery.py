"""掉线找回：按两屏画面记录在原方案里定位结束拍与口令，并重建续走状态。

画面记录约定：
- 2~6 条按时间先后排列的两屏画面；每屏记“看到的页号”或“正在换页”。
- 不填拍号与口令；整段记录中间至多漏记一拍（相邻记录之间至多空一拍，
  首末两条都是真实看到的拍）。

匹配在方案的两条路线（共用段 + 分岔首拍 + 分岔后）完整时间线上进行，
记录可以跨过分岔。落在同一 (结束拍, 口令) 的多种对齐只算一个候选；
结束拍在分岔首拍之前时口令为空。
"""
from __future__ import annotations

from .engine import step

ROUTES = ("repeat", "coda")


def route_timeline(plan: dict, route_name: str) -> list[dict]:
    """该路线的完整逐拍画面（下标 i 对应全局拍号 i+1）。"""
    route = {r["name"]: r for r in plan["routes"]}[route_name]
    return list(plan["shared_views"]) + [route["_fork_view"]] + list(route["timeline"])


def _screen_matches(snapshot: dict, rec) -> bool:
    if rec.turning:
        return snapshot["turning"]
    return not snapshot["turning"] and snapshot["page"] == rec.page


def scene_matches(view: dict, scene) -> bool:
    return _screen_matches(view["screen_a"], scene.a) and _screen_matches(
        view["screen_b"], scene.b
    )


def _gap_patterns(count: int):
    """count 条记录的相邻间隔序列：每个间隔 1 或 2 拍，至多一个 2。"""
    yield [1] * (count - 1)
    for pos in range(count - 1):
        gaps = [1] * (count - 1)
        gaps[pos] = 2
        yield gaps


def find_candidates(plan: dict, scenes) -> list[dict]:
    """找出原方案里所有吻合的 (结束拍, 已选口令)，按 (拍号, 口令) 排序。"""
    fork_beat = plan["fork_beat"]
    found: dict[tuple[int, str | None], dict] = {}
    count = len(scenes)
    for route_name in ROUTES:
        timeline = route_timeline(plan, route_name)
        final_beat = len(timeline)
        for gaps in _gap_patterns(count):
            span = sum(gaps)
            for start in range(0, final_beat - span):
                idxs = [start]
                for g in gaps:
                    idxs.append(idxs[-1] + g)
                if not all(
                    scene_matches(timeline[i], s) for i, s in zip(idxs, scenes)
                ):
                    continue
                end_beat = idxs[-1] + 1
                # 分岔首拍开始时口令已给出；结束拍在分岔前则口令为空
                command = route_name if end_beat >= fork_beat else None
                key = (end_beat, command)
                if key not in found:
                    found[key] = {
                        "beat": end_beat,
                        "section": "shared" if end_beat < fork_beat else route_name,
                        "command": command,
                        "is_fork_beat": end_beat == fork_beat,
                        "is_final_beat": end_beat == final_beat,
                    }
    return [found[key] for key in sorted(found, key=lambda k: (k[0], k[1] or ""))]


def state_at_end_of_beat(
    plan: dict, durations: dict[int, int], end_beat: int, command: str | None
) -> tuple:
    """重放方案动作，返回第 end_beat 拍结束时的状态。

    状态元组 (a_page, a_to, a_rem, b_page, b_to, b_rem) 自带在途换页的
    目标页与剩余拍数，续走会话从该状态接着走。
    """
    state = plan["init"]
    fork_beat = plan["fork_beat"]
    for action in plan["shared_actions"][: min(end_beat, fork_beat - 1)]:
        state, _ = step(state, action, durations)
    if end_beat >= fork_beat:
        route = {r["name"]: r for r in plan["routes"]}[command]
        for action in route["_full_actions"][: end_beat - fork_beat + 1]:
            state, _ = step(state, action, durations)
    return state
