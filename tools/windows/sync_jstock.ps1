<#
.SYNOPSIS
    Copie les fichiers de portefeuille JStock (version PC) vers Home Assistant.

.DESCRIPTION
    JStock PC enregistre chaque portefeuille dans
    %USERPROFILE%\.jstock\<version>\<pays>\portfolios\<nom>\
    Ce script copie les 5 fichiers utiles de chaque portefeuille vers un
    dossier partagé de Home Assistant (par défaut le partage "share" de
    l'add-on Samba), en gardant l'arborescence portfolios\<nom>\.

    Avec -FtpHost, les fichiers sont envoyés par FTP (add-on FTP de Home
    Assistant) au lieu d'un partage Windows. Enregistrez d'abord le compte
    FTP une fois avec -SaveFtpCredential : il est chiffré pour votre session
    Windows dans %LOCALAPPDATA%\jstock_ftp.xml.

    JStock crée un dossier par pays (France, Malaysia...), chacun avec ses
    propres portefeuilles. -Country limite la copie à un pays. Sans -Country,
    tous les pays sont copiés ; si un même nom de portefeuille existe dans
    plusieurs pays, le dossier de destination devient "<nom> (<pays>)".

    Avec -LaunchJStock, il lance d'abord JStock, lui laisse le temps de
    recharger la sauvegarde depuis Google Drive, puis le ferme proprement.

.EXAMPLE
    .\sync_jstock.ps1
    .\sync_jstock.ps1 -LaunchJStock -JStockExe "C:\Program Files\JStock\jstock.exe"
    .\sync_jstock.ps1 -Destination "\\192.168.1.20\share\jstock"
    .\sync_jstock.ps1 -FtpHost 192.168.1.20 -SaveFtpCredential
    .\sync_jstock.ps1 -FtpHost 192.168.1.20 -Country France
#>
param(
    [string]$Destination = "\\homeassistant.local\share\jstock",
    [string]$JStockDataDir = (Join-Path $env:USERPROFILE ".jstock"),
    [switch]$LaunchJStock,
    [string]$JStockExe = "C:\Program Files\JStock\jstock.exe",
    [int]$WaitSeconds = 90,
    [string]$LogFile = (Join-Path $env:LOCALAPPDATA "jstock_sync.log"),
    [string]$FtpHost,
    [int]$FtpPort = 21,
    [string]$FtpPath = "share/jstock",
    [switch]$FtpSsl,
    [string]$FtpCredentialFile = (Join-Path $env:LOCALAPPDATA "jstock_ftp.xml"),
    [switch]$SaveFtpCredential,
    [string]$Country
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

function Send-Ftp([string]$Source, [string]$RemoteDir, [string]$Name) {
    # curl.exe est fourni avec Windows 10 et 11.
    $cred = Import-Clixml -Path $FtpCredentialFile
    $user = "{0}:{1}" -f $cred.UserName, $cred.GetNetworkCredential().Password
    $dir = ($FtpPath.Trim('/') + "/" + $RemoteDir).Trim('/')
    $url = "ftp://{0}:{1}/{2}/{3}.tmp" -f $FtpHost, $FtpPort, ([uri]::EscapeUriString($dir)), $Name
    $curlArgs = @("--silent", "--show-error", "--ftp-create-dirs", "--user", $user,
        "-T", $Source, $url,
        # Envoi sous un nom temporaire puis renommage : HA ne lit jamais un fichier à moitié reçu.
        "-Q", "-RNFR $Name.tmp", "-Q", "-RNTO $Name")
    if ($FtpSsl) { $curlArgs = @("--ssl-reqd", "--insecure") + $curlArgs }
    & curl.exe @curlArgs
    if ($LASTEXITCODE -ne 0) { throw "Envoi FTP de $Name échoué (code curl $LASTEXITCODE)" }
}

try {
    if ($SaveFtpCredential) {
        $cred = Get-Credential -Message "Compte de l'add-on FTP de Home Assistant"
        $cred | Export-Clixml -Path $FtpCredentialFile
        Write-Log "Compte FTP enregistré dans $FtpCredentialFile"
    }
    if ($FtpHost -and -not (Test-Path $FtpCredentialFile)) {
        throw "Compte FTP non enregistré : lancez une fois le script avec -SaveFtpCredential"
    }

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

    # Structure JStock : <version>\<pays>\portfolios\<nom>\buyportfolio.csv
    $portfolios = @(Get-ChildItem -Path $versionDir.FullName -Recurse -Filter "buyportfolio.csv" |
        ForEach-Object {
            $folder = $_.Directory
            $countryName = if ($folder.Parent.Name -eq "portfolios") { $folder.Parent.Parent.Name } else { $folder.Parent.Name }
            [pscustomobject]@{ Folder = $folder; Name = $folder.Name; Country = $countryName }
        } |
        Where-Object { -not $Country -or $_.Country -eq $Country })
    if (-not $portfolios) {
        $where = if ($Country) { "pour le pays '$Country' " } else { "" }
        throw "Aucun portefeuille trouvé $($where)sous $($versionDir.FullName)"
    }
    # Même nom de portefeuille dans plusieurs pays : on suffixe par le pays.
    $duplicates = $portfolios | Group-Object Name | Where-Object Count -gt 1 | ForEach-Object Name

    foreach ($item in $portfolios) {
        $folder = $item.Folder
        $targetName = if ($duplicates -contains $item.Name) { "$($item.Name) ($($item.Country))" } else { $item.Name }
        if ($FtpHost) {
            $target = "ftp://$FtpHost/$($FtpPath.Trim('/'))/$targetName"
        } else {
            $target = Join-Path $Destination $targetName
            New-Item -ItemType Directory -Force -Path $target | Out-Null
        }
        $copied = 0
        foreach ($name in $Files) {
            $src = Join-Path $folder.FullName $name
            if ((Test-Path $src) -and $FtpHost) {
                Send-Ftp -Source $src -RemoteDir $targetName -Name $name
                $copied++
            }
            elseif (Test-Path $src) {
                # Copie vers un fichier temporaire puis renommage : HA ne lit jamais un fichier à moitié copié.
                $tmp = Join-Path $target ($name + ".tmp")
                Copy-Item -Path $src -Destination $tmp -Force
                Move-Item -Path $tmp -Destination (Join-Path $target $name) -Force
                $copied++
            }
        }
        Write-Log "Portefeuille '$($item.Name)' ($($item.Country)) : $copied fichier(s) copié(s) vers $target"
    }
    exit 0
}
catch {
    Write-Log "ERREUR : $($_.Exception.Message)"
    exit 1
}
