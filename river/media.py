"""柜子里的视频和录音，切成我看得见的东西（要装 ffmpeg；没装就只给说明）。

视频：一张 3×3 总览拼图（每格左上角写着时间点）+ 三张关键大图（1/4、1/2、3/4 处），
      切好的存在 data/shelf/cache/，同一个文件只切一次。
录音：时长。
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Optional

FONT = next((f for f in ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
                         "/usr/share/fonts/dejavu/DejaVuSans.ttf") if Path(f).exists()), None)


def ready() -> bool:
    return bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))


def duration(path: Path) -> Optional[float]:
    try:
        out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", str(path)],
                             capture_output=True, text=True, timeout=30)
        return float(json.loads(out.stdout)["format"]["duration"])
    except Exception:
        return None


def hms(sec: float) -> str:
    sec = int(round(sec))
    return f"{sec // 3600}:{sec // 60 % 60:02d}:{sec % 60:02d}" if sec >= 3600 else f"{sec // 60}:{sec % 60:02d}"


def _frame(path: Path, at: float, width: int, out: Path, label: str = "") -> bool:
    vf = f"scale={width}:-2"
    if label and FONT:
        vf += (f",drawtext=fontfile={FONT}:text='{label.replace(':', chr(92) + ':')}':x=8:y=8:fontsize={max(14, width // 14)}:"
               "fontcolor=white:box=1:boxcolor=black@0.55:boxborderw=4")
    r = subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", f"{at:.2f}", "-i", str(path), "-frames:v", "1",
                        "-vf", vf, "-q:v", "4", str(out)], capture_output=True, timeout=60)
    return r.returncode == 0 and out.exists() and out.stat().st_size > 0


def video_preview(path: Path, cache: Path) -> dict:
    """返回 {"duration": 秒, "sheet": 拼图路径, "keys": [(时间点, 路径), ...]}；切不了就返回 {}"""
    if not ready():
        return {}
    dur = duration(path)
    if not dur:
        return {}
    cache.mkdir(parents=True, exist_ok=True)
    stem = f"{path.name}.{int(path.stat().st_mtime)}"
    sheet = cache / f"{stem}.sheet.jpg"
    keys = [(dur * q, cache / f"{stem}.key{i}.jpg") for i, q in enumerate((0.25, 0.5, 0.75))]
    if not sheet.exists():
        cells = []
        for i in range(9):  # 九格：从头到尾均匀取，避开最开头和最末尾的黑帧
            at = dur * (i + 0.5) / 9
            c = cache / f"{stem}.cell{i}.jpg"
            if _frame(path, at, 320, c, hms(at)):
                cells.append(c)
        if cells:
            ins = []
            for c in cells:
                ins += ["-i", str(c)]
            n = len(cells)
            filt = ("".join(f"[{i}:v]" for i in range(n)) + f"xstack=inputs={n}:layout="
                    + "|".join(_pos(i) for i in range(n)) + ":fill=black[v]") if n > 1 else "[0:v]copy[v]"
            subprocess.run(["ffmpeg", "-v", "error", "-y", *ins, "-filter_complex", filt, "-map", "[v]", "-frames:v", "1",
                            "-q:v", "4", str(sheet)], capture_output=True, timeout=120)
            for c in cells:
                c.unlink(missing_ok=True)
    for at, k in keys:
        if not k.exists():
            _frame(path, at, 960, k, hms(at))
    return {"duration": dur, "sheet": sheet if sheet.exists() else None,
            "keys": [(at, k) for at, k in keys if k.exists()]}


def _pos(i: int) -> str:
    # 三列：第 i 格放在 (列×格宽, 行×格高)；格宽格高用第一格的 w0/h0
    col, row = i % 3, i // 3
    x = "0" if col == 0 else "+".join(["w0"] * col)
    y = "0" if row == 0 else "+".join(["h0"] * row)
    return f"{x}_{y}"


def svg_png(path: Path, cache: Path) -> Optional[Path]:
    """SVG 画成一张 PNG（要 rsvg-convert）；画过的直接用"""
    if not shutil.which("rsvg-convert"):
        return None
    cache.mkdir(parents=True, exist_ok=True)
    out = cache / f"{path.name}.{int(path.stat().st_mtime)}.png"
    if not out.exists():
        r = subprocess.run(["rsvg-convert", "-w", "1000", "-o", str(out), str(path)], capture_output=True, timeout=60)
        if r.returncode != 0:
            out.unlink(missing_ok=True)
            return None
    return out
