from pathlib import Path as _FFXPath
_FFX_ROOT = str(_FFXPath(__file__).resolve().parents[1]).replace("\\", "/")  # the repository root
# Watches a running game window and its log while someone plays, printing one line
# per notable event (for a Monitor). Usage:
#   python -I watch-window.py <title part> <log file> <out dir> [interval s] [heartbeat s]
# Events: black screen >= 45 s, white screen >= 8 s, frozen picture >= 20 s,
# interesting log lines, window/process gone, and a periodic heartbeat naming the
# latest screenshot. White/frozen/black screens also save three symbolized native stack
# dumps of the game process (<out dir>/stacks-<why>-HHMMSS.txt); black ones also the
# guest EE RAM (eeram-black-HHMMSS.bin).
# Keeps <out dir>/latest.png and a timeline thumbnail every 30 s.
import re
import subprocess
import sys
import time
from pathlib import Path

from PIL import Image, ImageChops, ImageStat

title, log_path, out_dir = sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3])
interval = float(sys.argv[4]) if len(sys.argv) > 4 else 5.0
heartbeat = float(sys.argv[5]) if len(sys.argv) > 5 else 90.0
out_dir.mkdir(parents=True, exist_ok=True)
shot_ps1 = _FFX_ROOT + "/scripts/screenshot-window.ps1"
stackdump = _FFX_ROOT + "/scripts/stackdump/stackdump.exe"
eeramdump = _FFX_ROOT + "/scripts/stackdump/eeramdump.exe"
elf = _FFX_ROOT + "/extracted/SLUS_203.12"
interesting = re.compile(r"missing-target|output guard|\[interp\] no operation|\[ipu\]|\[hang\]|AutoDMA (on|off)|error|exception|terminate|fatal|unhandled|stop requested", re.I)


def emit(text):
    print(time.strftime("%H:%M:%S") + " " + text, flush=True)


def game_pid():
    script = ("$p = Get-Process ps2EntryRunner -ErrorAction SilentlyContinue | "
              f"Where-Object {{ $_.MainWindowTitle -eq '{title}' }} | Select-Object -First 1; "
              "if ($p) { \"$($p.Id)|$($p.Path)\" }")
    out = subprocess.run(["powershell.exe", "-NoProfile", "-Command", script],
                         capture_output=True, text=True).stdout.strip()
    pid, _, exe = out.partition("|")
    return (pid, str(Path(exe).parent)) if pid.isdigit() else (None, None)


def dump_stacks(why):
    # DbgHelp's default search path includes the working directory: run from
    # the game's directory so its PDB is found.
    pid, exe_dir = game_pid()
    if not pid:
        return None
    path = out_dir / time.strftime(f"stacks-{why}-%H%M%S.txt")
    with open(path, "w", encoding="utf-8") as f:
        for i in range(3):
            f.write(f"=== sample {i} ===\n")
            f.flush()
            subprocess.run([stackdump, pid], stdout=f, stderr=subprocess.STDOUT, cwd=exe_dir)
            time.sleep(1)
    return path


def dump_eeram(why):
    """Guest EE RAM of the running game (32 MiB) for offline inspection."""
    pid, _ = game_pid()
    if not pid:
        return None
    path = out_dir / time.strftime(f"eeram-{why}-%H%M%S.bin")
    subprocess.run([eeramdump, pid, elf, str(path)], capture_output=True)
    return path if path.exists() else None


def is_title_menu(img):
    """FFX's title menu (blue banner band), as scripts/is-title-menu.py."""
    w, h = img.size
    box = img.crop((int(w * 0.3), int(h * 0.32), int(w * 0.7), int(h * 0.42))).resize((40, 10))
    px = list(box.getdata())
    r, g, b = (sum(p[i] for p in px) / len(px) for i in range(3))
    return b > 95 and b > r + 50


def screenshot(path):
    result = subprocess.run(
        ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", shot_ps1,
         "-TitlePart", title, "-OutFile", str(path)],
        capture_output=True, text=True)
    return result.returncode == 0 and path.exists()


log_pos = log_path.stat().st_size if log_path.exists() else 0
prev = None
dark_since = frozen_since = white_since = None
dark_reported = frozen_reported = white_reported = title_idle = False
last_beat = last_thumb = 0.0
misses = 0
emit(f"watching '{title}' log={log_path} every {interval:.0f}s")
while True:
    now = time.time()
    cur = out_dir / "cur.png"
    if not screenshot(cur):
        misses += 1
        if misses == 3:
            emit("window not found (game closed or minimised?)")
        time.sleep(interval)
        continue
    if misses >= 3:
        emit("window back")
    misses = 0
    try:
        img = Image.open(cur).convert("RGB")
    except OSError:  # screenshot still being written
        time.sleep(interval)
        continue
    w, h = img.size
    body = img.crop((int(w * 0.08), int(h * 0.07), int(w * 0.92), int(h * 0.98))).resize((160, 120))
    mean = sum(ImageStat.Stat(body).mean) / 3
    img.save(out_dir / "latest.png")

    if mean < 6:
        dark_since = dark_since or now
        if not dark_reported and now - dark_since >= 45:
            emit(f"black screen for {now - dark_since:.0f}s, stacks -> {dump_stacks('black')}, "
                 f"EE RAM -> {dump_eeram('black')}")
            dark_reported = True
    else:
        if dark_reported:
            emit(f"black screen ended after {now - dark_since:.0f}s -> {out_dir / 'latest.png'}")
        dark_since, dark_reported = None, False

    if mean > 235:
        white_since = white_since or now
        if not white_reported and now - white_since >= 8:
            emit(f"white screen for {now - white_since:.0f}s, stacks -> {dump_stacks('white')}")
            white_reported = True
    else:
        if white_reported:
            emit(f"white screen ended after {now - white_since:.0f}s")
        white_since, white_reported = None, False

    if prev is not None:
        diff = sum(ImageStat.Stat(ImageChops.difference(body, prev)).mean) / 3
        if diff < 0.3 and mean >= 6:
            frozen_since = frozen_since or now
            if not frozen_reported and now - frozen_since >= 20 and is_title_menu(img):
                frozen_reported = title_idle = True  # idling on the title menu is not a freeze
            if not frozen_reported and now - frozen_since >= 20:
                emit(f"picture unchanged for {now - frozen_since:.0f}s (mean {mean:.0f}) -> {out_dir / 'latest.png'}, "
                     f"stacks -> {dump_stacks('frozen')}")
                frozen_reported = True
        else:
            if frozen_reported and not title_idle:
                emit(f"picture moving again after {now - frozen_since:.0f}s")
            title_idle = False
            frozen_since, frozen_reported = None, False
    prev = body

    if now - last_thumb >= 30:
        img.resize((w // 2, h // 2)).save(out_dir / time.strftime("t-%H%M%S.png"))
        last_thumb = now

    if log_path.exists():
        size = log_path.stat().st_size
        if size < log_pos:
            log_pos = 0
        if size > log_pos:
            with open(log_path, "rb") as f:
                f.seek(log_pos)
                chunk = f.read(size - log_pos).decode("utf-8", "replace")
            log_pos = size
            for line in chunk.replace("\r", "\n").split("\n"):
                if interesting.search(line):
                    emit("log: " + line[:300])

    if now - last_beat >= heartbeat:
        emit(f"heartbeat mean={mean:.0f} -> {out_dir / 'latest.png'}")
        last_beat = now
    time.sleep(interval)
