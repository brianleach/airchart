"""Download, audio extraction and frame sampling with yt-dlp and ffmpeg."""

import re
import subprocess
from pathlib import Path
from urllib.parse import quote

import requests
from yt_dlp import YoutubeDL
from yt_dlp.utils import download_range_func

from . import config, profile

WINDOW_PAD_S = 60

IA_DETAILS = re.compile(r"archive\.org/details/([^/?#]+)")
VTS_PART = re.compile(r"VTS_01_\d+\.mp4$", re.I)


def ia_vts_parts(url: str) -> list[str]:
    """Direct file URLs for archive.org DVD-folder items (many VTS_01_N.mp4 parts instead of one video)."""
    m = IA_DETAILS.search(url)
    if not m:
        return []
    ident = m.group(1)
    resp = requests.get(f"https://archive.org/metadata/{ident}",
                        headers={"User-Agent": profile.active().user_agent}, timeout=60)
    if not resp.ok:
        return []
    names = sorted(f["name"] for f in resp.json().get("files", []) if VTS_PART.search(f.get("name", "")))
    return [f"https://archive.org/download/{ident}/{quote(n, safe='/')}" for n in names]


def _download_parts(parts: list[str], dest: Path) -> Path:
    dest.mkdir(parents=True, exist_ok=True)
    parts_dir = dest / "parts"
    parts_dir.mkdir(exist_ok=True)
    local = []
    for i, url in enumerate(parts):
        p = parts_dir / f"part_{i:02d}.mp4"
        if not p.exists():
            with requests.get(url, stream=True, timeout=120,
                              headers={"User-Agent": profile.active().user_agent}) as r:
                r.raise_for_status()
                with open(p, "wb") as fh:
                    for chunk in r.iter_content(chunk_size=1 << 20):
                        fh.write(chunk)
        local.append(p)
    listing = parts_dir / "list.txt"
    listing.write_text("".join(f"file '{p.resolve()}'\n" for p in local))
    out = dest / "video.mp4"
    if not out.exists():
        run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0",
             "-i", str(listing), "-c", "copy", str(out)])
    return out


def download(url: str, dest: Path, window: tuple[float, float] | None) -> dict:
    """Fetch at most 480p (VHS sources hold nothing above that), only the countdown window when triage found one."""
    if parts := ia_vts_parts(url):
        return {"path": str(_download_parts(parts, dest)), "offset": 0.0}
    dest.mkdir(parents=True, exist_ok=True)
    opts = {
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "format": "bv*[height<=480]+ba/b[height<=480]/bv*+ba/b",
        "merge_output_format": "mp4",
        "outtmpl": str(dest / "video.%(ext)s"),
        **config.yt_dlp_options(),
    }
    offset = 0.0
    if window:
        offset = max(0.0, window[0] - WINDOW_PAD_S)
        opts["download_ranges"] = download_range_func(None, [(offset, window[1] + WINDOW_PAD_S)])
    with YoutubeDL(opts) as ydl:
        ydl.download([url])
    files = [p for p in dest.glob("video.*") if p.suffix not in {".part", ".ytdl"}]
    if not files:
        raise RuntimeError(f"yt-dlp produced no file for {url}")
    return {"path": str(files[0]), "offset": offset}


def download_audio(url: str, dest: Path) -> dict:
    """Audio-only download, for finding the countdown window in a long recording before fetching any video."""
    dest.mkdir(parents=True, exist_ok=True)
    opts = {
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "format": "bestaudio/best",
        "outtmpl": str(dest / "audio.%(ext)s"),
        **config.yt_dlp_options(),
    }
    with YoutubeDL(opts) as ydl:
        ydl.download([url])
    files = [p for p in dest.glob("audio.*") if p.suffix not in {".part", ".ytdl"}]
    if not files:
        raise RuntimeError(f"yt-dlp produced no audio file for {url}")
    return {"path": str(files[0])}


def run(cmd: list[str]) -> subprocess.CompletedProcess:
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"{cmd[0]} failed: {proc.stderr[-2000:]}")
    return proc


def extract_audio(video: Path, out: Path) -> Path:
    run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(video), "-vn", "-ac", "1", "-ar", "16000", str(out)])
    return out


def lower_third_frames(video: Path, out_dir: Path) -> list[dict]:
    """Sample every FRAME_INTERVAL_S and crop the lower third, dropping frames with no visible change.

    The uncropped frame at each sample time is kept on disk as full_path: a recap slate scrolls past the crop, so
    vision re-reads the full frame wherever the crop shows a countdown graphic."""
    out_dir.mkdir(parents=True, exist_ok=True)
    keep = 1 - config.LOWER_THIRD
    graph = (
        f"[0:v]fps=1/{config.FRAME_INTERVAL_S},split[a][b];"
        f"[a]crop=iw:ih*{config.LOWER_THIRD}:0:ih*{keep},mpdecimate=hi=64*48:lo=64*24:frac=0.33[lt];"
        "[b]scale=640:-2[full]"
    )
    # After the fps filter the output time base is FRAME_INTERVAL_S, so -frame_pts numbers frames in those units.
    common = ["-fps_mode", "vfr", "-frame_pts", "1", "-q:v", "3"]
    run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(video), "-filter_complex", graph,
         "-map", "[lt]", *common, str(out_dir / "lt_%08d.jpg"),
         "-map", "[full]", *common, str(out_dir / "full_%08d.jpg")])
    frames = []
    for p in sorted(out_dir.glob("lt_*.jpg")):
        n = p.stem.split("_")[1]
        frames.append({"path": str(p), "full_path": str(out_dir / f"full_{n}.jpg"),
                       "t": int(n) * config.FRAME_INTERVAL_S, "kind": "lower_third"})
    return frames


SHOWINFO_T = re.compile(r"pts_time:([0-9.]+)")


def scene_frames(video: Path, out_dir: Path) -> list[dict]:
    """Full frames at hard cuts, to catch full-screen countdown recap slates the lower-third crop would miss."""
    out_dir.mkdir(parents=True, exist_ok=True)
    # yuvj420p fixes the range before the mjpeg encoder opens. Without it, ffmpeg 9 cannot infer the range when the
    # select filter passes no frames at all (a clip with no hard cut), and the whole command fails.
    vf = f"select='gt(scene,{config.SCENE_THRESHOLD})',scale=640:-2,format=yuvj420p,showinfo"
    proc = run(["ffmpeg", "-y", "-i", str(video), "-vf", vf, "-fps_mode", "vfr", "-q:v", "3",
                str(out_dir / "sc_%06d.jpg")])
    times = [float(m.group(1)) for line in proc.stderr.splitlines() if "showinfo" in line and (m := SHOWINFO_T.search(line))]
    files = sorted(out_dir.glob("sc_*.jpg"))
    # ffmpeg has been seen to write one more frame than showinfo lines; pair from the start and ignore the tail.
    frames, last = [], float("-inf")
    for p, t in zip(files, times):
        # VHS tracking noise reads as a cut; one full frame per SCENE_MIN_GAP_S is enough to catch a slate.
        if t - last >= config.SCENE_MIN_GAP_S:
            frames.append({"path": str(p), "t": t, "kind": "full_frame"})
            last = t
    return frames
