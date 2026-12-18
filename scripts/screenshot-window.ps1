# Captures the window titled $TitlePart (else the first whose title contains it) to a PNG.
param(
    [Parameter(Mandatory = $true)][string]$TitlePart,
    [Parameter(Mandatory = $true)][string]$OutFile
)

Add-Type -AssemblyName System.Drawing
Add-Type @"
using System;
using System.Runtime.InteropServices;
public static class Win32Capture {
    [StructLayout(LayoutKind.Sequential)] public struct RECT { public int Left, Top, Right, Bottom; }
    [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr hWnd, out RECT rect);
    [DllImport("user32.dll")] public static extern bool PrintWindow(IntPtr hWnd, IntPtr hdc, uint flags);
}
"@

# An exact title wins, so "Final Fantasy X" (the game; "PS2-Recomp | SLUS_203.12" before 2026-12-17) doesn't pick up a "... | live" test window.
$process = Get-Process | Where-Object { $_.MainWindowTitle -eq $TitlePart } | Select-Object -First 1
if (-not $process) { $process = Get-Process | Where-Object { $_.MainWindowTitle -like "*$TitlePart*" } | Select-Object -First 1 }
if (-not $process) { Write-Output "no window matching '$TitlePart'"; exit 1 }

$rect = New-Object Win32Capture+RECT
[void][Win32Capture]::GetWindowRect($process.MainWindowHandle, [ref]$rect)
$width = $rect.Right - $rect.Left
$height = $rect.Bottom - $rect.Top
$bitmap = New-Object System.Drawing.Bitmap $width, $height
$graphics = [System.Drawing.Graphics]::FromImage($bitmap)
$hdc = $graphics.GetHdc()
# PW_RENDERFULLCONTENT (2) captures GPU-rendered (OpenGL/DirectX) content.
[void][Win32Capture]::PrintWindow($process.MainWindowHandle, $hdc, 2)
$graphics.ReleaseHdc($hdc)
$bitmap.Save($OutFile, [System.Drawing.Imaging.ImageFormat]::Png)
$graphics.Dispose(); $bitmap.Dispose()
Write-Output "saved $OutFile (${width}x${height}) from '$($process.MainWindowTitle)'"
