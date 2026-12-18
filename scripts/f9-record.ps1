# f9-record.ps1 <trigger file>: started by play-ffx-log.bat. While the game runs, each F9 press
# creates <trigger file>; the GS stream recorder (PGS_STREAM_TRIGGER) then records the next frames.
param([string]$Trigger)
Add-Type @"
using System.Runtime.InteropServices;
public static class F9Keys { [DllImport("user32.dll")] public static extern short GetAsyncKeyState(int key); }
"@
$start = Get-Date
while (-not (Get-Process ps2EntryRunner -ErrorAction SilentlyContinue)) {
    if (((Get-Date) - $start).TotalSeconds -gt 120) { exit }
    Start-Sleep -Milliseconds 500
}
$was = $false
$nextCheck = Get-Date
while ($true) {
    if ((Get-Date) -ge $nextCheck) {
        if (-not (Get-Process ps2EntryRunner -ErrorAction SilentlyContinue)) { exit }
        $nextCheck = (Get-Date).AddSeconds(2)
    }
    $down = ([F9Keys]::GetAsyncKeyState(0x78) -band 0x8000) -ne 0
    if ($down -and -not $was) { New-Item -ItemType File -Force -Path $Trigger | Out-Null }
    $was = $down
    Start-Sleep -Milliseconds 40
}
