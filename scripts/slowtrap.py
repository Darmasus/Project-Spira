from pathlib import Path as _FFXPath
_FFX_ROOT = str(_FFXPath(__file__).resolve().parents[1]).replace("\\", "/")  # the repository root
# Watches a game log for "[ffx] fps=" lines below a threshold and, at most once
# per cooldown, saves several symbolized stack dumps of the game process (the
# window titled <title>) so a slow moment can be analysed afterwards.
# Usage: python -I slowtrap.py <log> <title> <out dir> [fps threshold] [cooldown s]
import re
import subprocess
import sys
import time
from pathlib import Path

log, title, out_dir = Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3])
threshold = float(sys.argv[4]) if len(sys.argv) > 4 else 10.0
cooldown = float(sys.argv[5]) if len(sys.argv) > 5 else 60.0
stackdump = _FFX_ROOT + "/scripts/stackdump/stackdump.exe"
out_dir.mkdir(parents=True, exist_ok=True)


def game():
    script = ("$p = Get-Process ps2EntryRunner -ErrorAction SilentlyContinue | "
              f"Where-Object {{ $_.MainWindowTitle -eq '{title}' }} | Select-Object -First 1; "
              "if ($p) { \"$($p.Id)|$($p.Path)\" }")
    out = subprocess.run(["powershell.exe", "-NoProfile", "-Command", script], capture_output=True, text=True).stdout.strip()
    pid, _, exe = out.partition("|")
    return (pid, str(Path(exe).parent)) if pid.isdigit() else (None, None)


pos = log.stat().st_size if log.exists() else 0
last = 0.0
print(f"watching {log} for fps < {threshold}", flush=True)
while True:
    time.sleep(1)
    if not log.exists():
        continue
    size = log.stat().st_size
    if size < pos:
        pos = 0
    if size == pos:
        continue
    with open(log, "rb") as f:
        f.seek(pos)
        chunk = f.read(size - pos).decode("utf-8", "replace")
    pos = size
    rates = [float(x) for x in re.findall(r"\[ffx\] fps=([\d.]+)", chunk)]
    if not rates or min(rates) >= threshold or time.time() - last < cooldown:
        continue
    pid, exe_dir = game()
    if not pid:
        continue
    last = time.time()
    path = out_dir / time.strftime("slow-%H%M%S.txt")
    with open(path, "w", encoding="utf-8") as f:
        for i in range(6):
            f.write(f"=== sample {i} ===\n")
            f.flush()
            subprocess.run([stackdump, pid], stdout=f, stderr=subprocess.STDOUT, cwd=exe_dir)
    print(time.strftime("%H:%M:%S") + f" fps {min(rates):.1f} -> {path}", flush=True)
