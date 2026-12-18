"""Copies the publishable part of this project into a folder that becomes the public repository.

    python scripts/release-export.py <out folder> [--force]

Only what is on the allow-list below is copied. Then every exported file is checked, and the
export fails if any of these turn up:
  - anything from the game or generated from it: disc images, ELF/IRX/BIN/RAM files, memory
    cards, recompiled or decompiled code, compiled-ahead module/VU1/IOP code, captures, the
    decoded place-name table, the game's own strings (NEVER below);
  - absolute paths of this PC, user names, e-mail addresses (PERSONAL below);
  - binary files, or files over 5 MB.
The folder is emptied first (it must hold an earlier export or nothing, unless --force).
Release documents (README, LICENSE, ...) come from release/ and go to the top of the export.
"""
import csv
import fnmatch
import io
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MAX_BYTES = 5 * 1024 * 1024

# (source, destination, patterns inside it to copy; None = the single file)
ALLOW = [
    ("release", ".", ["*"]),
    ("build.py", "build.py", None),
    ("map", "map", ["*.md", "*.csv", "events/*", "modules/*", "structs/*"]),
    ("port", "port", ["ffx_overrides.cpp", "ffx_structs.h", "ffx_function_names.h", "ffx_btl_properties.h",
                      "ffx_interp_ranges.cpp", "ffx_map_vu1_programs.cpp", "ANDROID.md", "gsreplay/*",
                      "patches/*.patch"]),
    ("recomp", "recomp", ["ffx.toml", "functions.csv", "ovl_1b00000/config.toml", "ovl_1b00000/functions.csv",
                          "ovl_1b00000_ev/config.toml", "ovl_1b00000_ev/functions.csv",
                          "vu1progs/sources.txt", "vu1progs/entries.txt", "iop-dump/modules.txt"]),
    ("scripts", "scripts", ["*.py", "*.sh", "*.ps1", "ghidra/*.java", "installer/*.iss", "maptools/*.py",
                            "maptools/*.md", "vu1rec/*.py", "vu1rec/*.md", "stackdump/*.bat"]),
    ("tools/pgs-bridge", "tools/pgs-bridge", ["CMakeLists.txt", "*.cpp", "*.hpp", "shaders/*"]),
]
SKIP = ["*/__pycache__/*", "*.before-*", "*.bak", "*.log", "*.pyc", "*/build/*", "*/build-*/*", "*/CMakeFiles/*",
        "map/coverage/*", "map/strings.csv", "map/events/locations.csv", "map/events/ev_*.csv",
        "scripts/android-apk.py"]  # personal: packs the game data and saves into an APK

# Never in the public repository (checked on the result, whatever the allow-list says)
NEVER = ["*.iso", "*.elf", "*.ELF", "*.irx", "*.IRX", "*.bin", "*.ram", "*.img", "*.IMG", "SLUS_*", "*.CNF",
         "*/mc0/*", "*/mc1/*", "*.ps2", "*.zip", "*.png", "*.jpg", "*.dds", "*.wav", "*.vag",
         "recomp/output/*", "recomp/decomp/*", "*/ovl_*/output/*", "port/ffx_code_module_*",
         "port/ffx_interp_ops_*", "port/ffx_vu1_programs.cpp", "*iop_aot_runs*", "*/register_functions.cpp",
         "map/strings.csv", "map/events/locations.csv", "map/events/ev_*.csv", "map/coverage/*", "extracted/*", "textures/*",
         "recomp/frames/*", "recomp/testcards/*", "recomp/symbol-names.tsv"]
# Machine paths, plus the maintainer's own words to keep out (one regex per line in
# .release-private.txt at the project root: user names, e-mail; that file is never exported)
_PRIVATE = ROOT / ".release-private.txt"
PERSONAL = re.compile("|".join([r"[A-Za-z]:[/\\]+(?:Users|Projects)[/\\]", r"\.claude[/\\]jobs"] + (
    [l.strip() for l in _PRIVATE.read_text(encoding="utf-8").splitlines() if l.strip() and not l.startswith("#")]
    if _PRIVATE.exists() else [])), re.I)
CONFIG_PATHS = {"input": "extracted/SLUS_203.12", "output": "recomp/output", "ghidra_output": "recomp/functions.csv",
                "symbol_names": "recomp/symbol-names.tsv"}


def matches(rel, patterns):
    return any(fnmatch.fnmatchcase(rel, p) for p in patterns)


def copy_tree(out):
    count = 0
    for src, dst, patterns in ALLOW:
        s = ROOT / src
        if patterns is None:
            files = [(s, out / dst)]
        else:
            files = [(f, out / dst / f.relative_to(s)) for f in sorted(s.rglob("*")) if f.is_file()
                     and matches(f.relative_to(s).as_posix(), patterns)]
        for f, target in files:
            rel = f.relative_to(ROOT).as_posix()
            if matches(rel, SKIP) or matches("/" + rel, SKIP):
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            data = f.read_bytes()
            data = transform(target.relative_to(out).as_posix(), data)
            target.write_bytes(data)
            count += 1
    return count


def transform(rel, data):
    """Edits made on the way out: config paths made relative, place names dropped from the map."""
    if rel.endswith(".toml"):
        text = data.decode("utf-8")
        module = re.match(r"recomp/(ovl_[^/]+)/config\.toml", rel)
        for key, value in CONFIG_PATHS.items():
            if module and key != "symbol_names":
                name = module.group(1)
                value = {"input": f"recomp/{name}/OVL_{name[4:].upper().replace('_EV', '_Ev')}.elf",
                         "output": f"recomp/{name}/output", "ghidra_output": f"recomp/{name}/functions.csv"}[key]
            text = re.sub(rf'(?m)^{key}\s*=.*$', f'{key} = "{value}"  # build.py sets the full path', text)
        return text.encode("utf-8")
    if rel == "map/events/events.csv":
        return drop_columns(data, {"place"})
    if rel == "map/events/README.md":
        return data.replace(b"`ev_1116.csv` names", b"`ev_1116.csv` (not in the public repository: it maps a\n"
                                                    b"decoded script) names")
    if rel == "map/modules/modules.csv":
        rows = list(csv.reader(io.StringIO(data.decode("utf-8"))))
        col = rows[0].index("used_by")
        for r in rows[1:]:
            if col < len(r):
                r[col] = re.sub(r"\s*\([^)]*\)", "", r[col])
        return write_csv(rows)
    return data


def drop_columns(data, names):
    rows = list(csv.reader(io.StringIO(data.decode("utf-8"))))
    keep = [i for i, n in enumerate(rows[0]) if n not in names]
    return write_csv([[r[i] for i in keep if i < len(r)] for r in rows])


def write_csv(rows):
    buf = io.StringIO()
    csv.writer(buf, lineterminator="\n").writerows(rows)
    return buf.getvalue().encode("utf-8")


def audit(out):
    problems = []
    for f in sorted(out.rglob("*")):
        if not f.is_file() or ".git" in f.relative_to(out).parts:
            continue
        rel = f.relative_to(out).as_posix()
        data = f.read_bytes()
        if matches(rel, NEVER) or matches("/" + rel, NEVER):
            problems.append(f"{rel}: game file or generated from the game")
        if len(data) > MAX_BYTES:
            problems.append(f"{rel}: {len(data) // 1024} KB (over {MAX_BYTES // 1048576} MB)")
        if not rel.endswith(".patch"):
            try:
                text = data.decode("utf-8")
            except UnicodeDecodeError:
                problems.append(f"{rel}: binary")
                continue
            if "\0" in text:
                problems.append(f"{rel}: binary")
        else:
            text = data.decode("utf-8", errors="replace")
        m = PERSONAL.search(text)
        if m:
            line = text.count("\n", 0, m.start()) + 1
            problems.append(f"{rel}:{line}: machine path or personal detail ({m.group(0)})")
    return problems


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if not args:
        sys.exit(__doc__)
    out = Path(args[0]).resolve()
    if out == ROOT or out in ROOT.parents:
        sys.exit("refusing to export over the project itself")
    if out.exists() and any(out.iterdir()):
        if not (out / "build.py").exists() and "--force" not in sys.argv:
            sys.exit(f"{out} is not empty and holds no earlier export (use --force)")
        for item in out.iterdir():
            if item.name == ".git":
                continue  # keep the repository itself, replace its files
            shutil.rmtree(item) if item.is_dir() else item.unlink()
    out.mkdir(parents=True, exist_ok=True)
    n = copy_tree(out)
    problems = audit(out)
    size = sum(f.stat().st_size for f in out.rglob("*") if f.is_file() and ".git" not in f.relative_to(out).parts)
    print(f"exported {n} files, {size / 1048576:.1f} MB, to {out}")
    if problems:
        print(f"{len(problems)} problem(s):")
        for p in problems[:60]:
            print("  " + p)
        sys.exit(1)
    print("audit: clean")


if __name__ == "__main__":
    main()
