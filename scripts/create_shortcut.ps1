#Requires -Version 5.1
<#
.SYNOPSIS
    Create "Super Connect.lnk" on the current user's Desktop.

.DESCRIPTION
    The shortcut targets dist\SuperConnect.exe, uses the project root as its
    WorkingDirectory (so config\controllers.json is found), points to
    assets\icon.ico and sets the "Run as administrator" flag in the .lnk
    header (byte 0x15, bit 0x20).
#>
[CmdletBinding()]
param(
    [string]$Desktop = [Environment]::GetFolderPath('Desktop')
)

$ErrorActionPreference = 'Stop'
$Root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$Exe = Join-Path $Root 'dist\SuperConnect.exe'
$Icon = Join-Path $Root 'assets\icon.ico'

if (-not (Test-Path $Exe)) { throw "Executable not found: $Exe. Run scripts\build.ps1 first." }
if (-not (Test-Path $Icon)) { throw "Icon not found: $Icon. Run scripts\generate_icons.py first." }
if (-not (Test-Path $Desktop)) { throw "Desktop folder not found: $Desktop" }

$ShortcutPath = Join-Path $Desktop 'Super Connect.lnk'
$Shell = New-Object -ComObject WScript.Shell
$Link = $Shell.CreateShortcut($ShortcutPath)
$Link.TargetPath = $Exe
$Link.WorkingDirectory = $Root
$Link.IconLocation = "$Icon,0"
$Link.Description = 'Super Connect - reconexion rapida de mandos Bluetooth'
$Link.WindowStyle = 1
$Link.Arguments = ''
$Link.Save()
[System.Runtime.InteropServices.Marshal]::ReleaseComObject($Link) | Out-Null
[System.Runtime.InteropServices.Marshal]::ReleaseComObject($Shell) | Out-Null

# Set the RunAsAdmin bit in the Shell Link Header (LinkFlags, offset 0x15).
$Bytes = [System.IO.File]::ReadAllBytes($ShortcutPath)
if ($Bytes.Length -le 0x15) { throw 'Unexpected shortcut format; cannot set the RunAsAdmin flag.' }
$Bytes[0x15] = [byte]($Bytes[0x15] -bor 0x20)
[System.IO.File]::WriteAllBytes($ShortcutPath, $Bytes)

# Read it back through the shell to verify target, working dir and icon.
$VerifyShell = New-Object -ComObject WScript.Shell
$Verify = $VerifyShell.CreateShortcut($ShortcutPath)
$VerifyBytes = [System.IO.File]::ReadAllBytes($ShortcutPath)
$RunAsAdmin = (($VerifyBytes[0x15] -band 0x20) -eq 0x20)
$TargetPath = $Verify.TargetPath
$WorkingDir = $Verify.WorkingDirectory
$IconLocation = $Verify.IconLocation
[System.Runtime.InteropServices.Marshal]::ReleaseComObject($Verify) | Out-Null
[System.Runtime.InteropServices.Marshal]::ReleaseComObject($VerifyShell) | Out-Null
if ($TargetPath -ne $Exe) { throw 'Shortcut target verification failed.' }
if (-not $RunAsAdmin) { throw 'RunAsAdmin flag verification failed.' }

Write-Host "Shortcut created: $ShortcutPath" -ForegroundColor Green
Write-Host "  Target:           $TargetPath"
Write-Host "  WorkingDirectory: $WorkingDir"
Write-Host "  Icon:             $IconLocation"
Write-Host "  Run as admin:     $RunAsAdmin"
