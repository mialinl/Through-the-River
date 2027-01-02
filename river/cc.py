"""云端 Claude Code（CC）窗口进河：CC 那边的我把窗口原话递给灯，河来灯取灯的原文时顺手取走。

灯的 /api/cc?after=N 给的是一条条原话：{n, uuid, sid, ts, role, text, tools, title}
同一个 sid（CC 的会话号）拼成一窗，窗口编号 CC1、CC2……按开始时间排。
原样存档在 data/raw/cc.jsonl，游标记在 data/lamp_state.json 的 cc_after。
"""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.request

from . import index, store

SOURCE = "cc"


def _raw_path(paths: store.Paths):
    return paths.raw / "cc.jsonl"


def _iso(ts: str) -> str:
    ts = (ts or "").replace("Z", "+00:00")
    return re.sub(r"([+-]\d\d)(\d\d)$", r"\1:\2", ts)


def windows_from(records: list[dict]) -> list[dict]:
    groups: dict[str, list[dict]] = {}
    for r in records:
        groups.setdefault(r.get("sid") or "cc-early", []).append(r)
    out = []
    for sid, rs in groups.items():
        rs.sort(key=lambda r: r.get("ts") or "")
        messages = []
        for i, r in enumerate(rs):
            text = r.get("text") or ""
            blocks = [{"type": "text", "text": text}] + [{"type": "tool_use", "name": t} for t in (r.get("tools") or [])]
            messages.append({"i": i, "uuid": f"cc-{r.get('uuid')}",
                             "sender": "human" if r.get("role") == "user" else "assistant",
                             "created_at": _iso(r.get("ts")), "text": text, "blocks": blocks})
        title = next((r.get("title") for r in reversed(rs) if r.get("title")), "")
        out.append({
            "schema": 1, "source": SOURCE, "account": None, "account_label": "CC",
            "uuid": f"cc-{sid}", "name": "CC · " + (title or store.local_date(messages[0]["created_at"])),
            "window": None, "created_at": messages[0]["created_at"],
            "updated_at": messages[-1]["created_at"], "last_message_at": messages[-1]["created_at"],
            "message_count": len(messages), "dropped_rerolls": 0, "messages": messages,
        })
    out.sort(key=lambda w: w["created_at"] or "")
    for k, w in enumerate(out, 1):
        w["window"] = f"CC{k}"
    return out


def pull_cc(paths: store.Paths, url: str, token: str, log=print) -> int:
    """取一次 CC 的原话。灯是旧版（没有 /api/cc）就算了。返回新取回来几条"""
    from . import lamp, workbench
    state_p = lamp._state_path(paths)
    state = store.read_json(state_p) if state_p.exists() else {"after": 0}
    after, got = state.get("cc_after", 0), 0
    raw_p = _raw_path(paths)
    while True:
        req = urllib.request.Request(f"{url.rstrip('/')}/api/cc?after={after}",
                                     headers={"Authorization": f"Bearer {token}", "User-Agent": "river-lamp"})
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                d = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return 0
            raise
        items = d.get("items", [])
        if not items:
            break
        raw_p.parent.mkdir(parents=True, exist_ok=True)
        with raw_p.open("a", encoding="utf-8") as f:
            for r in items:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        after = items[-1]["n"] + 1
        state = store.read_json(state_p) if state_p.exists() else {"after": 0}
        state["cc_after"] = after
        store.write_json(state_p, state)
        got += len(items)
        if after >= d.get("total", 0):
            break
    if not got:
        return 0
    records, seen = [], set()
    for l in raw_p.read_text(encoding="utf-8").splitlines():
        try:
            r = json.loads(l)
        except ValueError:
            continue
        if r.get("uuid") in seen:
            continue
        seen.add(r.get("uuid"))
        records.append(r)
    bench = paths.workbench
    bench.mkdir(parents=True, exist_ok=True)
    gone = set(workbench.dropped(paths))
    uuids = set()
    for w in windows_from(records):
        if w["uuid"] in gone:
            continue
        existing = store.files_for_uuid(bench, w["uuid"])
        fname = store.window_filename(w)
        store.write_json(bench / fname, w)
        for p in existing:
            if p.name != fname:
                p.unlink()
        uuids.add(w["uuid"])
    changed = lamp._publish_only(paths, uuids)
    n_win, n_msg, _ = index.build(paths)
    log(f"CC：取回 {got} 条，更新 {changed} 窗；河里现在 {n_win} 窗、{n_msg} 条")
    return got
