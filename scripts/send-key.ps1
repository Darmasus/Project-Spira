# Focuses the window whose title contains $TitlePart and sends it keystrokes
# in SendKeys syntax (e.g. "{F1}", "{ENTER}").
param(
    [Parameter(Mandatory = $true)][string]$TitlePart,
    [Parameter(Mandatory = $true)][string]$Keys
)

Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName Microsoft.VisualBasic

$process = Get-Process | Where-Object { $_.MainWindowTitle -like "*$TitlePart*" } | Select-Object -First 1
if (-not $process) { Write-Output "no window matching '$TitlePart'"; exit 1 }

[Microsoft.VisualBasic.Interaction]::AppActivate($process.Id)
Start-Sleep -Milliseconds 300
[System.Windows.Forms.SendKeys]::SendWait($Keys)
Write-Output "sent $Keys to '$($process.MainWindowTitle)'"
