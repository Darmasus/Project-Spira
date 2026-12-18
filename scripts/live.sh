#!/usr/bin/env bash
# Drives a running FFX instance through PS2X_PAD_FILE and screenshots it.
#   live.sh start [secs]          launch (tag "live"), runs for secs (default 1800)
#   live.sh press <buttons> [ms]  hold buttons (e.g. cross, up+cross) for ms (default 150)
#   live.sh hold <buttons>        hold until "live.sh release"
#   live.sh release
#   live.sh shot <name>           screenshot to recomp/live-<name>.png
#   live.sh waitmenu              block until the title menu is on screen
#   live.sh newgame               skip intro, choose NEW GAME on the title menu
#   live.sh stop
set -u
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"  # the repository root
bin=${LIVE_BIN:-$root/tools/PS2Recomp/out/build/ps2xRuntime/Release}
padfile=$root/recomp/live-pad.txt
case "$1" in
start)
    # Never alongside the user's own game (Release-user): tests would take its GPU and CPU.
    if powershell.exe -NoProfile -Command "if (Get-Process ps2EntryRunner -ErrorAction SilentlyContinue | Where-Object { \$_.Path -like '*Release-user*' }) { exit 0 } else { exit 1 }"; then
        echo "the user's game is running: not starting" >&2
        exit 3
    fi
    : > "$padfile"
    cd "$bin" || exit 1
    PS2X_WINDOW_TAG=live PS2X_PAD_FILE="$(cygpath -w "$padfile")" PS2X_HIDE_DEBUG_UI=1 PS2X_FFX_FPS=1 \
        timeout "${2:-1800}" ./ps2EntryRunner.exe "$(cygpath -m "$root/extracted/SLUS_203.12")" > "$root/recomp/run-live.log" 2>&1 &
    echo "started pid $!"
    ;;
press)
    echo "$2" > "$padfile"
    sleep "$(awk -v ms="${3:-150}" 'BEGIN{print ms/1000}')"
    : > "$padfile"
    ;;
hold) echo "$2" > "$padfile" ;;
release) : > "$padfile" ;;
shot)
    powershell.exe -NoProfile -ExecutionPolicy Bypass -File "$(cygpath -m "$root/scripts/screenshot-window.ps1")" \
        -TitlePart "| live" -OutFile "$(cygpath -m "$root/recomp/live-$2.png")" > /dev/null 2>&1
    echo "recomp/live-$2.png"
    ;;
waitmenu)
    # Polls screenshots until the title menu is up (scripts/is-title-menu.py).
    # Two hits 2 s apart: right after launch the capture can still show the desktop.
    until bash "$0" shot w > /dev/null && python -I "$root/scripts/is-title-menu.py" "$root/recomp/live-w.png" &&
        sleep 2 && bash "$0" shot w > /dev/null && python -I "$root/scripts/is-title-menu.py" "$root/recomp/live-w.png"; do sleep 1; done
    echo "title menu at $(date +%T)"
    ;;
newgame)
    # Skips the intro with Start until the title menu shows, then picks NEW GAME.
    until bash "$0" shot w > /dev/null && python -I "$root/scripts/is-title-menu.py" "$root/recomp/live-w.png"; do
        bash "$0" press start 200; sleep 2
    done
    # A late Start press may already have opened LOAD's memory-card screen: back out
    # with Circle until the title menu is showing.
    until sleep 2; bash "$0" shot w > /dev/null && python -I "$root/scripts/is-title-menu.py" "$root/recomp/live-w.png"; do
        bash "$0" press circle 200
    done
    # The cursor is invisible; if Cross opened LOAD's memory-card screen, back out and move.
    for move in none up down; do
        [ "$move" != none ] && { bash "$0" press "$move" 200; sleep 1; }
        bash "$0" press cross 200; sleep 4
        bash "$0" shot w > /dev/null
        python -I "$root/scripts/is-memcard-screen.py" "$root/recomp/live-w.png" || break
        bash "$0" press circle 200; sleep 3
    done
    echo "new game at $(date +%T)"
    ;;
stop) powershell.exe -NoProfile -Command "Get-Process ps2EntryRunner -ErrorAction SilentlyContinue | Where-Object { \$_.MainWindowTitle -like '*| live' } | Stop-Process -Force"; echo stopped ;;
esac
