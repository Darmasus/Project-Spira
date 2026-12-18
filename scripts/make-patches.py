"""Writes our changes to the upstream projects as patches (port/patches), for the public
repository: build.py fetches the pinned upstream commits and applies them.

    python scripts/make-patches.py [--check]

  ps2recomp-ffx.patch          tools/PS2Recomp against ran-j/PS2Recomp (GPL-3.0)
  parallel-gs-ffx.patch        tools/parallel-gs against Arntzen-Software/parallel-gs (LGPL-3.0)
  granite-ffx.patch            tools/parallel-gs/Granite against Themaister/Granite (MIT)

Tracked changes and new files are included; anything generated from the game is left out
(the recompiled runner sources, the IOP code compiled ahead of time, the copies of port/
headers) along with logs and build folders. --check fails if a patch would change.
"""
import fnmatch
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PATCHES = ROOT / "port" / "patches"

# (repo, patch, pinned upstream commit, paths left out)
REPOS = [
    (ROOT / "tools/PS2Recomp", "ps2recomp-ffx.patch", "eb8688b2fd191129f103a39543002c005b33409c", [
        "ps2xRuntime/src/runner/*",                    # recompiled game code (scripts/sync-runner.py)
        "ps2xIOP/src/emulator/aot/iop_aot_runs*.cpp",  # IOP modules compiled ahead of time (iop-aot.py)
        "ps2xRuntime/include/ffx_*.h",                 # copies of port/ headers (sync-runner.py)
        "out/*", "*.log",
    ]),
    (ROOT / "tools/parallel-gs", "parallel-gs-ffx.patch", "cc6184af7e0c03da603045ca371ffa5dae9b0655", [
        "Granite", "build/*", "*.log",
    ]),
    (ROOT / "tools/parallel-gs/Granite", "granite-ffx.patch", "16e7395f6a4858c1783dbf6f521f90b9d5f82ac5", [
        "build/*", "*.log",
    ]),
]


def git(repo, *args, ok=(0,)):
    r = subprocess.run(["git", "-c", "core.safecrlf=false", *args], cwd=repo,
                       capture_output=True)
    if r.returncode not in ok:
        sys.exit(f"git {' '.join(args)} in {repo}: {r.stderr.decode(errors='replace')}")
    return r.stdout


def left_out(path, patterns):
    return any(fnmatch.fnmatch(path, p) or path == p for p in patterns)


def make_patch(repo, base, patterns):
    head = git(repo, "rev-parse", "HEAD").decode().strip()
    if head != base:
        sys.exit(f"{repo}: HEAD is {head}, expected the pinned {base}")
    changed = [p for p in git(repo, "diff", "--name-only", "--ignore-submodules=all", "HEAD").decode().splitlines()
               if not left_out(p, patterns)]
    new = [p for p in git(repo, "ls-files", "--others", "--exclude-standard").decode().splitlines()
           if not left_out(p, patterns)]
    out = b""
    if changed:
        out += git(repo, "diff", "--binary", "--full-index", "--ignore-submodules=all", "HEAD", "--", *changed)
    for p in sorted(new):
        # exit code 1 = the files differ (always, against /dev/null)
        out += git(repo, "diff", "--binary", "--full-index", "--no-index", "--", "/dev/null", p, ok=(0, 1))
    return out, len(changed), len(new)


def main():
    check = "--check" in sys.argv
    PATCHES.mkdir(parents=True, exist_ok=True)
    stale = False
    for repo, name, base, patterns in REPOS:
        patch, changed, new = make_patch(repo, base, patterns)
        path = PATCHES / name
        same = path.exists() and path.read_bytes() == patch
        print(f"{name}: {changed} changed + {new} new files, {len(patch) // 1024} KB{'' if same else (' (STALE)' if check else ' (written)')}")
        if check:
            stale |= not same
        elif not same:
            path.write_bytes(patch)
    sys.exit(1 if stale else 0)


if __name__ == "__main__":
    main()
