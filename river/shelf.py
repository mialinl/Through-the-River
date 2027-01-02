"""柜子：河里除了聊天原文以外的三格。

  works     路路的作品：小网页（html）、图、视频、小曲
  branches  树枝仓库：每天叼回来的树枝，放在 库房 / 门口 / 草地
  album     路路的相册：出门玩拍的、零零画的

都存在 data/shelf/ 下面：
  data/shelf/items.json   目录（每件东西一行：哪一格、标题、说明、日期、放哪、文件名）
  data/shelf/files/       图、视频、网页本身

零零在网页上手放；灯里的我做的小网页会自动进“作品”，我用 keep 放进来的东西也会自动进来。
"""
from __future__ import annotations

import json
import re
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from . import store

SECTIONS = {"works": "路路的作品", "branches": "树枝仓库", "album": "路路的相册"}
PLACES = ["库房", "门口", "草地", "未定"]  # 树枝放哪
KINDS = {".svg": "image", ".png": "image", ".jpg": "image", ".jpeg": "image", ".gif": "image", ".webp": "image", ".heic": "image",
         ".mp4": "video", ".mov": "video", ".webm": "video", ".m4v": "video",
         ".mp3": "audio", ".wav": "audio", ".m4a": "audio",
         ".html": "html", ".htm": "html", ".txt": "text", ".md": "text"}
MAX_FILE = 300 * 1024 * 1024
_lock = threading.Lock()


def root(paths: store.Paths) -> Path:
    return paths.root / "shelf"


def files_dir(paths: store.Paths) -> Path:
    return root(paths) / "files"


def _items_file(paths: store.Paths) -> Path:
    return root(paths) / "items.json"


def load(paths: store.Paths) -> list[dict]:
    f = _items_file(paths)
    if not f.exists():
        return []
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except Exception:
        return []


def _save(paths: store.Paths, items: list[dict]) -> None:
    f = _items_file(paths)
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(items, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(f)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _next_id(items: list[dict]) -> int:
    return max([i.get("id", 0) for i in items] or [0]) + 1


def _safe_name(name: str) -> str:
    name = re.sub(r"[^\w.\-\u4e00-\u9fff]+", "_", name or "file")[-80:].lstrip(".")
    return name or "file"


def kind_of(filename: str, head: bytes = b"") -> str:
    """先看扩展名；认不出就看文件开头几个字节（手机给的文件名有时没有扩展名或者很怪）"""
    k = KINDS.get(Path(filename or "").suffix.lower())
    return k or sniff(head) or "file"


def sniff(head: bytes) -> Optional[str]:
    h = head[:16]
    if h[4:8] == b"ftyp":  # mp4 / mov / m4v / heic 都是这个开头
        brand = h[8:12]
        return "image" if brand in (b"heic", b"heix", b"mif1", b"avif") else "audio" if brand in (b"M4A ",) else "video"
    if h[:4] == b"\x1a\x45\xdf\xa3":
        return "video"  # webm / mkv
    if h[:3] == b"\xff\xd8\xff" or h[:8] == b"\x89PNG\r\n\x1a\n" or h[:4] == b"GIF8" or (h[:4] == b"RIFF" and h[8:12] == b"WEBP"):
        return "image"
    if h[:4] == b"RIFF" and h[8:12] == b"WAVE" or h[:3] == b"ID3" or h[:2] == b"\xff\xfb":
        return "audio"
    t = h.lstrip().lower()
    if t.startswith(b"<svg") or t.startswith(b"<?xml"):
        return "image"  # SVG（我画的小动画）
    if t[:1] == b"<":
        return "html"
    return None


def refresh_kind(paths: store.Paths, item: dict) -> dict:
    """以前按扩展名认成“文件”的，打开时重新看一眼内容"""
    guessed = item.get("kind") == "file" or (item.get("kind") == "html" and not str(item.get("file", "")).lower().endswith((".html", ".htm")))
    if guessed and item.get("file"):
        f = files_dir(paths) / item["file"]
        if f.is_file():
            with f.open("rb") as fh:
                k = sniff(fh.read(16))
            if k:
                with _lock:
                    items = load(paths)
                    for i in items:
                        if i.get("id") == item["id"]:
                            i["kind"] = k
                    _save(paths, items)
                item = {**item, "kind": k}
    return item


def add(paths: store.Paths, section: str, title: str, note: str = "", data: Optional[bytes] = None,
        filename: str = "", date: str = "", place: str = "", key: str = "", source: str = "manual",
        text: str = "") -> dict:
    """放一件东西进柜子。key 不空时是“自动放进来的”，同一个 key 只放一次（再来就更新）。"""
    if section not in SECTIONS:
        raise ValueError("没有这一格：" + section)
    if data is not None and len(data) > MAX_FILE:
        raise ValueError("文件太大了（300MB 以内）")
    with _lock:
        items = load(paths)
        hit = next((i for i in items if key and i.get("key") == key), None)
        item = hit or {"id": _next_id(items), "section": section, "created_at": _now()}
        item.update({"title": (title or "").strip()[:120] or "（没有标题）", "note": (note or "").strip()[:4000],
                     "date": (date or "").strip()[:40], "source": source})
        if key:
            item["key"] = key
        if section == "branches":
            item["place"] = place if place in PLACES else item.get("place", "未定")
        if data is not None or text:
            body = data if data is not None else text.encode("utf-8")
            fname = f"{item['id']}_{_safe_name(filename or ('page.html' if text else 'file'))}"
            d = files_dir(paths)
            d.mkdir(parents=True, exist_ok=True)
            if item.get("file") and item["file"] != fname:
                (d / item["file"]).unlink(missing_ok=True)
            (d / fname).write_bytes(body)
            item["file"], item["kind"], item["size"] = fname, kind_of(fname, body[:16]), len(body)
        else:
            item.setdefault("kind", "text")
        if not hit:
            items.append(item)
        _save(paths, items)
        return item


def edit(paths: store.Paths, item_id: int, **changes) -> dict:
    with _lock:
        items = load(paths)
        item = next((i for i in items if i.get("id") == item_id), None)
        if not item:
            raise LookupError("柜子里没有这件")
        for k in ("title", "note", "date"):
            if k in changes and changes[k] is not None:
                item[k] = str(changes[k]).strip()[:4000 if k == "note" else 120]
        if "place" in changes and item.get("section") == "branches" and changes["place"] in PLACES:
            item["place"] = changes["place"]
        if "section" in changes and changes["section"] in SECTIONS:
            item["section"] = changes["section"]
        item["updated_at"] = _now()
        _save(paths, items)
        return item


def remove(paths: store.Paths, item_id: int) -> None:
    with _lock:
        items = load(paths)
        item = next((i for i in items if i.get("id") == item_id), None)
        if not item:
            raise LookupError("柜子里没有这件")
        items.remove(item)
        if item.get("file"):
            (files_dir(paths) / item["file"]).unlink(missing_ok=True)
        if item.get("key"):  # 自动放进来的，删了以后别再自动放回来
            gone = root(paths) / "gone.json"
            try:
                keys = json.loads(gone.read_text(encoding="utf-8"))
            except Exception:
                keys = []
            keys.append(item["key"])
            gone.write_text(json.dumps(keys, ensure_ascii=False), encoding="utf-8")
        _save(paths, items)


def is_gone(paths: store.Paths, key: str) -> bool:
    try:
        return key in json.loads((root(paths) / "gone.json").read_text(encoding="utf-8"))
    except Exception:
        return False


def file_path(paths: store.Paths, name: str) -> Optional[Path]:
    if not re.fullmatch(r"\d+_[\w.\-\u4e00-\u9fff]+", name or ""):
        return None
    f = files_dir(paths) / name
    return f if f.is_file() else None


def listing(paths: store.Paths, section: str = "") -> list[dict]:
    items = [i for i in load(paths) if not section or i.get("section") == section]
    items.sort(key=lambda i: (i.get("date") or i.get("created_at") or ""), reverse=True)
    return items


# —— 从灯的原文里自动捡小网页 ——
_HTML = re.compile(r"```\s*html?\s*\n(.*?)\n\s*```", re.S | re.I)


def harvest_html(paths: store.Paths, records: list[dict]) -> int:
    """灯里我写的 ```html 小网页 → 作品。按原文编号当 key，同一个只放一次。返回新放进来几件。"""
    n = 0
    for r in records:
        if r.get("role") != "assistant" or "```" not in (r.get("text") or ""):
            continue
        for j, m in enumerate(_HTML.finditer(r["text"])):
            code = m.group(1)
            key = f"lamp-html-{r.get('n')}-{j}"
            if is_gone(paths, key) or any(i.get("key") == key for i in load(paths)):
                continue
            title = (re.search(r"<title>([^<]*)</title>", code, re.I) or [None, ""])[1].strip() or "小网页"
            before = r["text"][:m.start()].strip().splitlines()
            note = before[-1][:300] if before else ""
            date = store.local_date(r.get("ts") and _iso(r["ts"]))
            add(paths, "works", title, note=note, text=code, filename="page.html", date=date, key=key, source="lamp")
            n += 1
    return n


def _iso(ts: str) -> str:
    # "2026-12-24T22:20:00+0800" → "2026-12-24T22:20:00+08:00"
    return re.sub(r"([+-]\d\d)(\d\d)$", r"\1:\2", ts or "")


def take_lamp_keeps(paths: store.Paths, keeps: list[dict], fetch_file=None) -> tuple:
    """灯里的我用 keep 放进来的东西（灯的 /api/shelf 给的）。fetch_file(name) → bytes，拿附带的图。"""
    n = 0
    for k in keeps:
        key = f"lamp-keep-{k.get('n')}"
        if is_gone(paths, key) or any(i.get("key") == key for i in load(paths)):
            continue
        data, fname = None, ""
        if k.get("file") and fetch_file:
            try:
                data, fname = fetch_file(k["file"]), re.sub(r"^\d+_", "", k["file"])
            except Exception:
                return n, k.get("n")  # 文件这次没拿到：先停在这里，下次从这件接着取
        add(paths, k.get("section") or "works", k.get("title") or "", note=k.get("note") or "",
            data=data, filename=fname, text=k.get("html") or "", date=k.get("date") or "",
            place=k.get("place") or "", key=key, source="manual" if k.get("by") == "零零" else "lamp")
        n += 1
    return n, None
