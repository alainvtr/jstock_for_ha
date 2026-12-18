<#
.SYNOPSIS
    Crée la tâche planifiée Windows qui lance sync_jstock.ps1.

.DESCRIPTION
    La tâche tourne à l'ouverture de session et chaque jour à l'heure choisie.
    Les paramètres non reconnus sont transmis à sync_jstock.ps1.

.EXAMPLE
    .\install_task.ps1 -At "19:00" -LaunchJStock
    .\install_task.ps1 -At "08:30" -Destination "\\192.168.1.20\share\jstock"
    .\install_task.ps1 -At "19:00" -FtpHost 192.168.1.20 -Country France
#>
param(
    [string]$At = "19:00",
    [string]$TaskName = "JStock vers Home Assistant",
    [string]$Destination,
    [switch]$LaunchJStock,
    [string]$JStockExe,
    [int]$WaitSeconds,
    [string]$FtpHost,
    [int]$FtpPort,
    [string]$FtpPath,
    [switch]$FtpSsl,
    [string]$Country
)

$script = Join-Path $PSScriptRoot "sync_jstock.ps1"
$arguments = "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$script`""
if ($Destination) { $arguments += " -Destination `"$Destination`"" }
if ($LaunchJStock) { $arguments += " -LaunchJStock" }
if ($JStockExe) { $arguments += " -JStockExe `"$JStockExe`"" }
if ($WaitSeconds) { $arguments += " -WaitSeconds $WaitSeconds" }
if ($FtpHost) { $arguments += " -FtpHost `"$FtpHost`"" }
if ($FtpPort) { $arguments += " -FtpPort $FtpPort" }
if ($FtpPath) { $arguments += " -FtpPath `"$FtpPath`"" }
if ($FtpSsl) { $arguments += " -FtpSsl" }
if ($Country) { $arguments += " -Country `"$Country`"" }

$action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument $arguments
$triggers = @(
    (New-ScheduledTaskTrigger -Daily -At $At),
    (New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME)
)
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -DontStopIfGoingOnBatteries -AllowStartIfOnBatteries

Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $triggers -Settings $settings `
    -Description "Copie le portefeuille JStock vers Home Assistant" -Force | Out-Null
Write-Host "Tâche « $TaskName » créée : chaque jour à $At et à l'ouverture de session."
Write-Host "Test immédiat : Start-ScheduledTask -TaskName '$TaskName'"
