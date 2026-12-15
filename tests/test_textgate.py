import shutil
import subprocess

import pytest

from airchart import textgate

pytestmark = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg not installed")


def frame(path, seed, text=None):
    """Noise stands in for the moving video behind a chyron; a different seed per sample keeps it moving."""
    vf = f"geq=lum='random({seed})*90+40':cb=128:cr=128"
    if text:
        vf += (f",drawtext=text='{text}':x=24:y=40:fontsize=18:fontcolor=white"
               ":shadowcolor=black:shadowx=2:shadowy=2")
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "color=c=gray:s=480x126:d=0.04",
                    "-vf", vf, "-frames:v", "1", str(path)], check=True)
    return str(path)


def lower(path, t):
    return {"path": path, "t": t, "kind": "lower_third"}


def test_static_shadowed_text_is_kept_and_textless_frames_are_dropped(tmp_path):
    frames = [lower(frame(tmp_path / f"n{i}.jpg", i), i * 2.0) for i in range(3)]
    frames += [lower(frame(tmp_path / f"c{i}.jpg", 10 + i, "Kiss Rise To It"), 6.0 + i * 2.0) for i in range(2)]
    kept = {f["path"] for f in textgate.keep(frames)}
    assert kept == {frames[3]["path"], frames[4]["path"]}


def test_text_seen_in_only_one_sample_is_dropped(tmp_path):
    frames = [lower(frame(tmp_path / "a.jpg", 1), 0.0),
              lower(frame(tmp_path / "b.jpg", 2, "Kiss Rise To It"), 2.0),
              lower(frame(tmp_path / "c.jpg", 3), 4.0)]
    assert textgate.keep(frames) == []


def test_samples_too_far_apart_do_not_confirm_each_other(tmp_path):
    frames = [lower(frame(tmp_path / "a.jpg", 1, "Kiss Rise To It"), 0.0),
              lower(frame(tmp_path / "b.jpg", 2, "Kiss Rise To It"), 60.0)]
    assert textgate.keep(frames) == []


def test_full_frames_always_pass(tmp_path):
    full = {"path": frame(tmp_path / "f.jpg", 1), "t": 3.0, "kind": "full_frame"}
    assert textgate.keep([full]) == [full]
