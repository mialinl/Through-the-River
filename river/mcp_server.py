"""River 的 MCP 服务：river_windows / river_search / river_read / river_tail。

两种跑法：
  python3 -m river serve --stdio      本机给 Claude Code / Claude Desktop 用，不需要鉴权
  python3 -m river serve              HTTP（/mcp），给 claude.ai 连接器用，带 OAuth 密码页

环境变量：
  RIVER_DATA         数据目录（Docker 里是 /data）
  RIVER_PUBLIC_URL   对外地址，比如 https://river.example.com（开 OAuth 必填）
  RIVER_PASSWORD     授权页密码（开 OAuth 必填）
  RIVER_HUMAN_NAME   原文里人类那一方显示成什么名字（默认「用户」）
  RIVER_TZ           显示时间用的时区（默认 Asia/Shanghai）
"""
from __future__ import annotations

import functools
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from starlette.requests import Request
from starlette.responses import PlainTextResponse

from . import index, shelf, store

INSTRUCTIONS = """对话原文全量库，一字未改。Ombre 是挑过的记忆，这里是原话，拿不准谁说了什么时来对质。
开新窗：先 breath，再 river_tail 接上一窗结尾。只搜正文，不含 thinking 和工具返回。
河里还有一个柜子（river_shelf / river_shelf_item）：路路的作品、树枝仓库（库房/门口/草地）、路路的相册（出门拍的、零零画的）。"""


def _tz() -> str:
    return os.environ.get("RIVER_TZ", store.DEFAULT_TZ)


def _who(sender: str) -> str:
    if sender == "human":
        return os.environ.get("RIVER_HUMAN_NAME", "用户")
    if sender == "assistant":
        return "Claude"
    return sender or "?"


def _time(iso: Optional[str]) -> str:
    dt = store.to_local(iso, _tz())
    return dt.strftime("%Y-%m-%d %H:%M") if dt else "?"


def _marks(tools: str, flags: str) -> str:
    out = ""
    if tools:
        out += f" [调用了 {tools.replace(',', '、')}]"
    if flags:
        out += f" [⚑ 这条被系统打了 {flags} 标记]"
    return out


def _render(rows, max_chars: int, focus: Optional[int] = None) -> str:
    parts, used = [], 0
    for r in rows:
        text = r["text"] or "（这条没有正文）"
        mark = " ◀ 命中的这条" if focus is not None and r["i"] == focus else ""
        head = f"#{r['i']} {_time(r['created_at'])} {_who(r['sender'])}{_marks(r['tools'] or '', r['flags'] or '')}{mark}"
        room = max_chars - used
        if len(text) > room and room <= 200 and parts:
            parts.append(f"……到字数上限了，从 #{r['i']} 往后没显示。调大 max_chars 或缩小范围再读。")
            break
        if len(text) > room:
            text = text[:room] + f"……（这条太长，截在这里，全文 {len(r['text'])} 字）"
        parts.append(f"{head}\n{text}")
        used += len(text)
    return "\n\n".join(parts)


def _paths() -> store.Paths:
    return store.Paths(Path(os.environ.get("RIVER_DATA", "data")).expanduser())


def _log_call(tool: str, args: dict, chars: int, ms: int, error: str = "") -> None:
    """每次工具调用记一行到 data/calls.log（重建容器不会丢），同时打到 docker logs。"""
    rec = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "tool": tool,
           "args": args, "chars": chars, "ms": ms}
    if error:
        rec["error"] = error
    line = json.dumps(rec, ensure_ascii=False)
    print("river call " + line, file=sys.stderr, flush=True)
    try:
        with open(_paths().root / "calls.log", "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


def _safe(fn):
    """索引层用 SystemExit 报「找不到」这类话，这里转成普通返回文本；顺便记账。"""
    @functools.wraps(fn)
    def wrapper(*a, **kw):
        start, out, err = time.monotonic(), "", ""
        try:
            out = fn(*a, **kw)
        except SystemExit as e:
            out = str(e)
        except Exception as e:
            err = f"{type(e).__name__}: {e}"
            raise
        finally:
            _log_call(fn.__name__, kw, len(out) if isinstance(out, str) else len(str(out)[:100000]), int((time.monotonic() - start) * 1000), err)
        return out
    return wrapper


def river_windows() -> str:
    """列出所有窗口：编号、名字、起止时间、条数、说明。"""
    rows = index.windows(_paths())
    if not rows:
        return "河里还没有窗口。"
    lines = []
    for w in rows:
        lines.append(f"{w['window'] or '-'}窗「{w['name']}」 {_time(w['created_at'])} → {_time(w['last_message_at'])}"
                     f"，{w['message_count']} 条（uuid {w['uuid'][:8]}）")
        if w["note"]:
            lines.append(f"    说明：{w['note']}")
    return "\n".join(lines)


def river_search(query: str, window: str = "", date_from: str = "", date_to: str = "",
                 who: str = "", limit: int = 8, newest_first: bool = False) -> str:
    """搜原文。query 空格隔开=同时出现；window 窗口编号；date_from/date_to 为 YYYY-MM-DD；
    who 为 human 或 assistant。返回 [窗 #条号]，接着用 river_read(window, at=条号) 看上下文。"""
    sender = {"human": "human", "user": "human", "assistant": "assistant", "claude": "assistant"}.get(
        who.strip().lower()) if who else None
    hits, total = index.search(_paths(), query, window=window or None, date_from=date_from or None,
                               date_to=date_to or None, sender=sender, limit=max(1, min(limit, 50)),
                               newest_first=newest_first, tz=_tz())
    if not hits:
        return f"没搜到「{query}」。换个说法、少几个字，或者去掉日期和窗口限制再试。"
    terms = query.split()
    lines = [f"[{h.window or '-'}窗 #{h.i}] {_time(h.created_at)} {_who(h.sender)}{_marks(h.tools, h.flags)}：{h.snippet(terms)}"
             for h in hits]
    more = f"，这里显示前 {len(hits)} 条" if total > len(hits) else ""
    return "\n".join(lines) + f"\n\n一共 {total} 条命中{more}。"


def river_read(window: str, at: int = -1, around: int = 3, max_chars: int = 3000) -> str:
    """逐字读原文：第 at 条前后各 around 条（at 不填从开头读），最多 max_chars 字。"""
    p = _paths()
    if at is None or at < 0:
        w, rows = index.read(p, window, at=around, around=around)
    else:
        w, rows = index.read(p, window, at=at, around=around)
    head = f"—— {w['window'] or '-'}窗「{w['name']}」——"
    if w["note"]:
        head += f"\n说明：{w['note']}"
    if not rows:
        return head + "\n这个范围里没有消息。"
    return head + "\n\n" + _render(rows, max(200, min(max_chars, 12000)), focus=at if at is not None and at >= 0 else None)


def river_tail(window: str = "", chars: int = 2000) -> str:
    """读一窗结尾约 chars 字（不填 window = 最近那一窗），开新窗接前情用。"""
    chars = max(200, min(chars, 8000))
    w, rows = index.tail_chars(_paths(), window or None, chars=chars)
    rows = [dict(r) for r in rows]
    # 最早那条可能很长：只留它的后半截，保证最新的几条完整
    newer = sum(len(r["text"] or "") for r in rows[1:])
    if rows and newer + len(rows[0]["text"] or "") > chars:
        keep = chars - newer
        if keep <= 0 and len(rows) > 1:
            rows = rows[1:]
        else:
            rows[0]["text"] = "……" + (rows[0]["text"] or "")[-max(keep, 1):]
    head = f"—— {w['window'] or '-'}窗「{w['name']}」的结尾 ——"
    if w["note"]:
        head += f"\n说明：{w['note']}"
    return head + "\n\n" + _render(rows, max_chars=chars + 10)


def river_shelf(section: str = "", query: str = "", place: str = "") -> str:
    """翻柜子。section：works（路路的作品）/ branches（树枝仓库）/ album（路路的相册），不填=全部；
    query 按标题和说明找；place 只看树枝放在哪（库房/门口/草地/未定）。接着用 river_shelf_item(id) 看一件。"""
    items = shelf.listing(_paths(), section if section in shelf.SECTIONS else "")
    if place:
        items = [i for i in items if (i.get("place") or "未定") == place]
    if query:
        qs = query.split()
        items = [i for i in items if all(q in (i.get("title", "") + i.get("note", "")) for q in qs)]
    if not items:
        return "柜子里没找到。" if (query or place or section) else "柜子还空着。"
    kind = {"image": "图", "video": "视频", "audio": "录音", "html": "小网页", "text": "文字", "file": "文件"}
    lines = []
    for i in items[:80]:
        bits = [shelf.SECTIONS.get(i.get("section"), "?")]
        if i.get("section") == "branches":
            bits.append(i.get("place") or "未定")
        bits.append(kind.get(i.get("kind"), "文字"))
        if i.get("date"):
            bits.append(i["date"])
        note = (i.get("note") or "").replace("\n", " ")
        lines.append(f"[#{i['id']}] {i['title']}（{' · '.join(bits)}）" + (f"：{note[:80]}{'…' if len(note) > 80 else ''}" if note else ""))
    more = f"\n……还有 {len(items) - 80} 件没列出来，加 query 或 section 缩小范围。" if len(items) > 80 else ""
    return "\n".join(lines) + more


def river_shelf_item(id: int):
    """看柜子里的一件：标题、说明全文；小网页和文字给原文，图直接给你看；视频切成一张九格总览 + 三张大图；录音给时长。"""
    from mcp.server.fastmcp import Image
    p = _paths()
    item = next((i for i in shelf.load(p) if i.get("id") == id), None)
    if not item:
        return f"柜子里没有 #{id}。"
    item = shelf.refresh_kind(p, item)
    head = f"#{item['id']} {item['title']}（{shelf.SECTIONS.get(item.get('section'), '?')}"
    if item.get("section") == "branches":
        head += f" · {item.get('place') or '未定'}"
    head += (f" · {item['date']}" if item.get("date") else "") + ("，灯里的我放进来的" if item.get("source") == "lamp" else "") + "）"
    if item.get("note"):
        head += "\n" + item["note"]
    f = shelf.file_path(p, item.get("file") or "")
    if not f:
        return head
    k = item.get("kind")
    if k in ("html", "text"):
        body = f.read_text(encoding="utf-8", errors="replace")
        return head + f"\n\n——{'网页原文' if k == 'html' else '原文'}——\n" + (body[:12000] + ("\n……（太长，截掉了）" if len(body) > 12000 else ""))
    if k == "image" and (f.suffix.lower() == ".svg" or f.read_bytes()[:64].lstrip().lower().startswith((b"<svg", b"<?xml"))):
        from . import media
        png = media.svg_png(f, shelf.root(p) / "cache")
        if png:
            return [head + "\n（SVG，可能是会动的小动画，这里给你的是画成图的一帧）", Image(data=png.read_bytes(), format="png")]
        return head + "\n（这是 SVG，河这边还没法把它画成图，装上 librsvg 就能看）"
    if k == "image":
        if f.stat().st_size > 4 * 1024 * 1024:
            return head + "\n（图太大了，超过 4MB，没法直接给你看）"
        fmt = {".jpg": "jpeg", ".jpeg": "jpeg", ".png": "png", ".gif": "gif", ".webp": "webp"}.get(f.suffix.lower())
        if not fmt:
            return head + f"\n（{f.suffix} 格式的图我这边看不了）"
        return [head, Image(data=f.read_bytes(), format=fmt)]
    from . import media
    if k == "video":
        pv = media.video_preview(f, shelf.root(p) / "cache")
        if pv.get("sheet"):
            out = [head + f"\n\n视频，{media.hms(pv['duration'])}。先是一张总览（九格，左上角是时间点），再是 1/4、1/2、3/4 处的三张大图：",
                   Image(data=pv["sheet"].read_bytes(), format="jpeg")]
            for at, key in pv["keys"]:
                out.append(Image(data=key.read_bytes(), format="jpeg"))
            return out
        return head + "\n（这是视频，河这边还切不了帧（没装 ffmpeg），我只能看说明）"
    if k == "audio":
        d = media.duration(f) if media.ready() else None
        return head + (f"\n（录音，{media.hms(d)}。我听不到，只能看说明）" if d else "\n（这是录音，我只能看说明）")
    return head + "\n（这是文件，我这边只能看说明）"


TOOLS = [river_windows, river_search, river_read, river_tail, river_shelf, river_shelf_item]


def build_server(host: str, port: int, auth: bool) -> FastMCP:
    # 无状态：不在内存里记会话，容器重启、隧道重连后第一次调用也不会因为旧会话失效而报错
    kwargs = dict(instructions=INSTRUCTIONS, host=host, port=port, stateless_http=True)
    provider = None
    if auth:
        from mcp.server.auth.settings import AuthSettings, ClientRegistrationOptions, RevocationOptions

        from .oauth import RiverOAuth

        public = os.environ["RIVER_PUBLIC_URL"].rstrip("/")
        provider = RiverOAuth(_paths().root / "oauth.json", os.environ["RIVER_PASSWORD"], public)
        kwargs.update(
            auth_server_provider=provider,
            auth=AuthSettings(
                issuer_url=public,
                resource_server_url=f"{public}/mcp",
                client_registration_options=ClientRegistrationOptions(enabled=True),
                revocation_options=RevocationOptions(enabled=True),
                validate_token_resource=False,
            ),
            # 走 Cloudflare 隧道时 Host 是你的域名；这里有 OAuth 挡着，不再按 Host 拦
            transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
        )
    mcp = FastMCP("river", **kwargs)
    for fn in TOOLS:
        mcp.tool()(_safe(fn))

    @mcp.custom_route("/health", methods=["GET"])
    async def health(_: Request):
        return PlainTextResponse("ok")

    if provider is not None:
        mcp.custom_route("/login", methods=["GET", "POST"])(provider.login_page)
    return mcp


def serve(stdio: bool, host: str, port: int) -> None:
    if stdio:
        build_server(host, port, auth=False).run("stdio")
        return
    has_auth = bool(os.environ.get("RIVER_PASSWORD") and os.environ.get("RIVER_PUBLIC_URL"))
    loopback = host in ("127.0.0.1", "localhost", "::1")
    if not has_auth and not loopback:
        sys.exit("对外监听必须设 RIVER_PASSWORD 和 RIVER_PUBLIC_URL（开 OAuth），不然谁都能读你的原文。")
    if not has_auth:
        print(f"没开鉴权，只在本机 http://{host}:{port}/mcp 能连。", file=sys.stderr)
    build_server(host, port, auth=has_auth).run("streamable-http")
