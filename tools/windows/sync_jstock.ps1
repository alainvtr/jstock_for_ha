<#
.SYNOPSIS
    Copie les fichiers de portefeuille JStock (version PC) vers Home Assistant.

.DESCRIPTION
    JStock PC enregistre chaque portefeuille dans
    %USERPROFILE%\.jstock\<version>\<pays>\portfolios\<nom>\
    Ce script copie les 5 fichiers utiles de chaque portefeuille vers un
    dossier partagé de Home Assistant (par défaut le partage "share" de
    l'add-on Samba), en gardant l'arborescence portfolios\<nom>\.

    Avec -LaunchJStock, il lance d'abord JStock, lui laisse le temps de
    recharger la sauvegarde depuis Google Drive, puis le ferme proprement.

.EXAMPLE
    .\sync_jstock.ps1
    .\sync_jstock.ps1 -LaunchJStock -JStockExe "C:\Program Files\JStock\jstock.exe"
    .\sync_jstock.ps1 -Destination "\\192.168.1.20\share\jstock"
#>
param(
    [string]$Destination = "\\homeassistant.local\share\jstock",
    [string]$JStockDataDir = (Join-Path $env:USERPROFILE ".jstock"),
    [switch]$LaunchJStock,
    [string]$JStockExe = "C:\Program Files\JStock\jstock.exe",
    [int]$WaitSeconds = 90,
    [string]$LogFile = (Join-Path $env:LOCALAPPDATA "jstock_sync.log")
)

$ErrorActionPreference = "Stop"
$Files = @(
    "buyportfolio.csv",
    "sellportfolio.csv",
    "dividendsummary.csv",
    "depositsummary.csv",
    "portfolio-real-time-info.json"
)

function Write-Log([string]$Message) {
    $line = "{0:yyyy-MM-dd HH:mm:ss}  {1}" -f (Get-Date), $Message
    Write-Host $line
    Add-Content -Path $LogFile -Value $line -Encoding UTF8
}

try {
    if ($LaunchJStock) {
        if (-not (Test-Path $JStockExe)) { throw "JStock introuvable : $JStockExe" }
        Write-Log "Lancement de JStock, attente de $WaitSeconds s pour la synchronisation Drive"
        $proc = Start-Process -FilePath $JStockExe -PassThru
        Start-Sleep -Seconds $WaitSeconds
        if (-not $proc.HasExited) {
            # Fermeture "normale" (comme un clic sur la croix) pour que JStock enregistre.
            $null = $proc.CloseMainWindow()
            if (-not $proc.WaitForExit(60000)) {
                Write-Log "JStock ne s'est pas fermé en 60 s, on copie quand même"
            }
        }
    }

    # On prend la version de données la plus récente (ex. 1.0.7).
    $versionDir = Get-ChildItem -Path $JStockDataDir -Directory |
        Where-Object { $_.Name -match '^\d+(\.\d+)*$' } |
        Sort-Object { $n = $_.Name; if ($n -notmatch '\.') { $n += ".0" }; [version]$n } -Descending |
        Select-Object -First 1
    if (-not $versionDir) { throw "Aucun dossier de version dans $JStockDataDir" }

    $portfolios = Get-ChildItem -Path $versionDir.FullName -Recurse -Filter "buyportfolio.csv" |
        ForEach-Object { $_.Directory }
    if (-not $portfolios) { throw "Aucun portefeuille trouvé sous $($versionDir.FullName)" }

    foreach ($folder in $portfolios) {
        $target = Join-Path $Destination $folder.Name
        New-Item -ItemType Directory -Force -Path $target | Out-Null
        $copied = 0
        foreach ($name in $Files) {
            $src = Join-Path $folder.FullName $name
            if (Test-Path $src) {
                # Copie vers un fichier temporaire puis renommage : HA ne lit jamais un fichier à moitié copié.
                $tmp = Join-Path $target ($name + ".tmp")
                Copy-Item -Path $src -Destination $tmp -Force
                Move-Item -Path $tmp -Destination (Join-Path $target $name) -Force
                $copied++
            }
        }
        Write-Log "Portefeuille '$($folder.Name)' : $copied fichier(s) copié(s) vers $target"
    }
    exit 0
}
catch {
    Write-Log "ERREUR : $($_.Exception.Message)"
    exit 1
}
