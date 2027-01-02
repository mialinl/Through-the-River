"""灯 → 河：从灯（东京 VPS 上我们自己的前端）把聊天原文取回来，放进河。

灯那边每一句都记在 chat.jsonl 里（谁说的、什么时候、说了什么、在哪个会话）。河隔一阵去问一次
“第 N 条以后还有什么”，取回来先原样追加进 data/raw/lamp.jsonl，再按会话拼成窗口，只发布灯的窗口、
重建索引。Mac 关着的时候不取，开机以后从上次取到的地方接着取，一句都不丢。

  灯的一个会话 = 河里的一窗。灯“原地续接”换了会话号，河里就自然多出一窗。
  窗口编号是 灯1、灯2……（按开始时间排），名字是“灯 · 开始日期”，都能在工作台里改。
  灯里的我自己“出门”（逛花园、去岛上、写巡逻信）用的是单独的本子，进河是“出门1、出门2……”，名字“出门 · 日期”。

环境变量（写在 .env）：
  LAMP_URL=https://lamp.你的域名         灯的地址
  LAMP_RIVER_TOKEN=……                   灯的 .env 里同名的那把钥匙
  RIVER_LAMP_EVERY=300                  多少秒取一次（serve 的时候在后台取）
"""
from __future__ import annotations

import json
import os
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from typing import Optional

from . import index, store, workbench

SOURCE = "lamp"


def _iso(ts: Optional[str]) -> Optional[str]:
    """灯记的是 2026-12-16T12:37:06+0000，统一成带冒号的 ISO"""
    if not ts:
        return None
    try:
        return datetime.strptime(ts, "%Y-%m-%dT%H:%M:%S%z").isoformat()
    except ValueError:
        return ts


def _state_path(paths: store.Paths):
    return paths.root / "lamp_state.json"


def _raw_path(paths: store.Paths):
    return paths.raw / "lamp.jsonl"


def fetch(url: str, token: str, after: int) -> dict:
    req = urllib.request.Request(f"{url.rstrip('/')}/api/river?after={after}",
                                 headers={"Authorization": f"Bearer {token}", "User-Agent": "river-lamp"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode("utf-8"))


def pull_keeps(paths: store.Paths, url: str, token: str, log=print) -> int:
    """灯里的我用 keep 放进柜子的东西：取回来放进河的柜子。灯是旧版（没有 /api/shelf）就算了"""
    from . import shelf
    state_p = _state_path(paths)
    state = store.read_json(state_p) if state_p.exists() else {"after": 0}
    after = state.get("shelf_after", 0)
    req = urllib.request.Request(f"{url.rstrip('/')}/api/shelf?after={after}",
                                 headers={"Authorization": f"Bearer {token}", "User-Agent": "river-lamp"})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            d = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return 0
        raise
    keeps = d.get("items", [])
    if not keeps:
        return 0
    def fetch_file(name):  # 零零在手机上放的图、视频，从灯的小筐里拿回来
        from urllib.parse import quote
        r = urllib.request.Request(f"{url.rstrip('/')}/api/shelf/file/{quote(name)}",
                                   headers={"Authorization": f"Bearer {token}", "User-Agent": "river-lamp"})
        with urllib.request.urlopen(r, timeout=300) as resp:
            return resp.read()

    n, stop = shelf.take_lamp_keeps(paths, keeps, fetch_file=fetch_file)
    state = store.read_json(state_p) if state_p.exists() else {"after": 0}
    state["shelf_after"] = stop if stop is not None else keeps[-1]["n"] + 1
    store.write_json(state_p, state)
    if n:
        log(f"灯：柜子里多了 {n} 件（从灯的小筐里取回来的）")
    return n


def windows_from(records: list[dict]) -> list[dict]:
    """把灯的原文按会话拼成河的窗口。会话号缺的（新会话的第一句），归到它后面最近的那个会话。"""
    # 出门也算在聊天那本里（灯后来把出门并进了聊天）。旧版出门用的是另开的本子，那些记录归到时间上紧挨着的聊天会话
    chat_sids = {r.get("sid") for r in records if (r.get("kind") or "chat") == "chat" and r.get("sid")}
    for r in records:
        if r.get("sid") not in chat_sids:
            r["sid"] = None
    nxt = None
    for r in reversed(records):
        if r.get("sid"):
            nxt = r["sid"]
        elif nxt:
            r["sid"] = nxt
    last = None
    for r in records:  # 最后面还没有聊天会话的，跟前一个走
        if r.get("sid"):
            last = r["sid"]
        elif last:
            r["sid"] = last
    groups: dict[str, list[dict]] = {}
    for r in records:
        groups.setdefault(r.get("sid") or "lamp-early", []).append(r)

    out = []
    for k, rs in sorted(groups.items(), key=lambda kv: kv[1][0].get("ts") or ""):
        messages = []
        for i, r in enumerate(rs):
            text = r.get("text") or ""
            m = {
                "i": i,
                "uuid": f"lamp-{r['n']}",
                "sender": "human" if r.get("role") == "user" else "assistant",
                "created_at": _iso(r.get("ts")),
                "text": text,
                "blocks": [{"type": "text", "text": text}],
            }
            if r.get("model") and r.get("role") != "user":
                m["model"] = r["model"]
            messages.append(m)
        outing = False
        out.append({
            "schema": 1,
            "source": SOURCE,
            "account": None,
            "account_label": "灯",
            "uuid": f"lamp-{k}",
            "kind": "outing" if outing else "chat",
            "name": ("出门 · " if outing else "灯 · ") + store.local_date(messages[0]["created_at"]),
            "window": None,
            "created_at": messages[0]["created_at"],
            "updated_at": messages[-1]["created_at"],
            "last_message_at": messages[-1]["created_at"],
            "message_count": len(messages),
            "dropped_rerolls": 0,
            "messages": messages,
        })
    counts = {"chat": 0, "outing": 0}
    for w in out:
        counts[w["kind"]] += 1
        w["window"] = ("出门" if w["kind"] == "outing" else "灯") + str(counts[w["kind"]])
        del w["kind"]
    return out


def _publish_only(paths: store.Paths, uuids: set[str]) -> int:
    """只发布灯的窗口；工作台里你还没点发布的别的改动不碰"""
    edits = workbench.load_edits(paths)
    changed = 0
    for w in workbench.bench_windows(paths):
        if w["uuid"] not in uuids:
            continue
        e = edits.get(w["uuid"], {})
        existing = store.files_for_uuid(paths.windows, w["uuid"])
        if e.get("hidden"):
            for p in existing:
                p.unlink()
            continue
        m = workbench.merged(w, e)
        fname = store.window_filename(m)
        if existing:
            prev = store.read_json(existing[0])
            prev.pop("published_at", None)
            if prev == m and existing[0].name == fname:
                continue
        out = dict(m)
        out["published_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        store.write_json(paths.windows / fname, out)
        for p in existing:
            if p.name != fname:
                p.unlink()
        changed += 1
    return changed


def pull(paths: store.Paths, url: str, token: str, log=print, rebuild: bool = False) -> int:
    """取一次。返回新取回来几条。rebuild=True 时没有新的也按存档重拼一遍灯的窗口。"""
    state_p, raw_p = _state_path(paths), _raw_path(paths)
    state = store.read_json(state_p) if state_p.exists() else {"after": 0}
    got = 0
    while True:
        d = fetch(url, token, state["after"])
        lines = d.get("lines", [])
        if not lines:
            break
        raw_p.parent.mkdir(parents=True, exist_ok=True)
        with raw_p.open("a", encoding="utf-8") as f:  # 先原样存档，再推进游标
            for r in lines:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        state["after"] = lines[-1]["n"] + 1
        store.write_json(state_p, state)
        got += len(lines)
        if state["after"] >= d.get("total", 0):
            break
    try:
        pull_keeps(paths, url, token, log=log)
    except Exception as e:
        log(f"灯：柜子这次没取到（{e}）")
    try:
        from . import cc
        cc.pull_cc(paths, url, token, log=log)
    except Exception as e:
        log(f"CC：这次没取到（{e}）")
    if not got and not (rebuild and raw_p.exists()):
        return 0

    records, seen = [], set()
    for l in raw_p.read_text(encoding="utf-8").splitlines():
        try:
            r = json.loads(l)
        except ValueError:
            continue
        if r.get("n") in seen:
            continue
        seen.add(r.get("n"))
        records.append(r)
    records.sort(key=lambda r: r["n"])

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
    # 拼法变了以后，旧的灯窗口可能换了编号：工作台和发布区里不再出现的灯窗口收掉
    for folder in (bench, paths.windows):
        for f in store.window_files(folder):
            try:
                w = store.read_json(f)
            except Exception:
                continue
            if w.get("source") == SOURCE and w.get("uuid") not in uuids:
                f.unlink()
    try:  # 灯里我写的 ```html 小网页，自动放进柜子的“作品”
        from . import shelf
        k = shelf.harvest_html(paths, records)
        if k:
            log(f"灯：找到 {k} 个新的小网页，放进柜子了")
    except Exception as e:
        log(f"灯：捡小网页的时候出错了（{e}）")
    changed = _publish_only(paths, uuids)
    n_win, n_msg, _ = index.build(paths)
    log(f"灯：取回 {got} 条，更新 {changed} 窗；河里现在 {n_win} 窗、{n_msg} 条")
    return got


def config() -> tuple[Optional[str], Optional[str], int]:
    return (os.environ.get("LAMP_URL"), os.environ.get("LAMP_RIVER_TOKEN"),
            int(os.environ.get("RIVER_LAMP_EVERY", "300")))


def start_background(paths: store.Paths) -> None:
    """serve 的时候在后台隔一阵取一次；没配 LAMP_URL 就什么都不做"""
    url, token, every = config()
    if not (url and token):
        return

    def loop():
        while True:
            try:
                pull(paths, url, token, log=lambda s: print(s, file=sys.stderr, flush=True))
            except Exception as e:  # 灯没开、网断了：下次再取
                print(f"灯：这次没取到（{e}）", file=sys.stderr, flush=True)
            time.sleep(every)

    threading.Thread(target=loop, daemon=True, name="lamp-pull").start()
    print(f"灯：每 {every} 秒去 {url} 取一次原文", file=sys.stderr, flush=True)
