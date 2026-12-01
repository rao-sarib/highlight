# Retry launching the Oracle Always Free ARM instance until capacity appears.
# PowerShell version of oracle_launch_retry.sh, for running on Windows.
#
# Run it with:
#     powershell -ExecutionPolicy Bypass -File .\scripts\oracle_launch_retry.ps1
#
# It reads .oci-launch.env from the repository root (gitignored) for the OCIDs.
#
# Why a .ps1 rather than reusing the bash script: the OCI CLI takes JSON for
# --shape-config and --metadata, and getting that JSON through a PowerShell
# paste intact is a reliable way to waste an evening. Here the JSON is written
# to temp files and passed as file:// references, so nothing has to survive
# quoting.

$ErrorActionPreference = 'Stop'

$RepoRoot = Split-Path -Parent $PSScriptRoot
$EnvFile  = Join-Path $RepoRoot '.oci-launch.env'
$OciExe   = Join-Path $env:USERPROFILE 'lib\oracle-cli\Scripts\oci.exe'

if (-not (Test-Path $OciExe)) {
    $fallback = (Get-Command oci -ErrorAction SilentlyContinue)
    if ($fallback) { $OciExe = $fallback.Source }
    else { Write-Host "ERROR: oci.exe not found at $OciExe" -ForegroundColor Red; exit 1 }
}
if (-not (Test-Path $EnvFile)) {
    Write-Host "ERROR: config not found at $EnvFile" -ForegroundColor Red; exit 1
}

# Parse the KEY=VALUE env file, skipping comments and blanks.
$cfg = @{}
foreach ($line in Get-Content $EnvFile) {
    $t = $line.Trim()
    if ($t -eq '' -or $t.StartsWith('#')) { continue }
    $i = $t.IndexOf('=')
    if ($i -lt 1) { continue }
    $cfg[$t.Substring(0, $i).Trim()] = $t.Substring($i + 1).Trim()
}

foreach ($k in @('COMPARTMENT_ID','AVAILABILITY_DOMAIN','SUBNET_ID','IMAGE_ID','SSH_PUBLIC_KEY_FILE')) {
    if (-not $cfg.ContainsKey($k) -or [string]::IsNullOrWhiteSpace($cfg[$k])) {
        Write-Host "ERROR: $k is missing from $EnvFile" -ForegroundColor Red; exit 1
    }
}

$keyPath = $cfg['SSH_PUBLIC_KEY_FILE']
if (-not [System.IO.Path]::IsPathRooted($keyPath)) {
    $keyPath = Join-Path $RepoRoot ($keyPath -replace '^\./', '')
}
if (-not (Test-Path $keyPath)) {
    Write-Host "ERROR: public key not found: $keyPath" -ForegroundColor Red; exit 1
}

$displayName = if ($cfg['DISPLAY_NAME']) { $cfg['DISPLAY_NAME'] } else { 'highlight-backend' }
$shape       = if ($cfg['SHAPE'])        { $cfg['SHAPE'] }        else { 'VM.Standard.A1.Flex' }
$ocpus       = if ($cfg['OCPUS'])        { [int]$cfg['OCPUS'] }   else { 1 }
$memoryGb    = if ($cfg['MEMORY_GB'])    { [int]$cfg['MEMORY_GB'] } else { 6 }

# JSON goes via files so no quoting has to survive the command line.
$tmp         = Join-Path $env:TEMP 'oci-launch'
New-Item -ItemType Directory -Force -Path $tmp | Out-Null
$shapeFile   = Join-Path $tmp 'shape-config.json'
$metaFile    = Join-Path $tmp 'metadata.json'
$outFile     = Join-Path $tmp 'out.json'
$errFile     = Join-Path $tmp 'err.txt'

@{ ocpus = $ocpus; memoryInGBs = $memoryGb } | ConvertTo-Json -Compress |
    Set-Content -Path $shapeFile -Encoding ascii
@{ ssh_authorized_keys = ((Get-Content $keyPath -Raw).Trim()) } | ConvertTo-Json -Compress |
    Set-Content -Path $metaFile -Encoding ascii

$args = @(
    'compute','instance','launch',
    '--availability-domain', $cfg['AVAILABILITY_DOMAIN'],
    '--compartment-id',      $cfg['COMPARTMENT_ID'],
    '--shape',               $shape,
    '--shape-config',        ('file://' + ($shapeFile -replace '\\','/')),
    '--image-id',            $cfg['IMAGE_ID'],
    '--subnet-id',           $cfg['SUBNET_ID'],
    '--assign-public-ip',    'true',
    '--display-name',        $displayName,
    '--metadata',            ('file://' + ($metaFile -replace '\\','/'))
)

Write-Host "=============================================================="
Write-Host " Launching $displayName  ($ocpus OCPU, $memoryGb GB, $shape)"
Write-Host " Capacity frees up unpredictably. Leave this window open."
Write-Host " Press Ctrl+C to stop."
Write-Host "=============================================================="

$backoff    = 300      # seconds to wait after a 429, doubles up to 30 min
$backoffMax = 1800
$interval   = 90       # seconds to wait after an out-of-capacity reply
$attempt    = 0

while ($true) {
    $attempt++
    Write-Host -NoNewline ("[{0}] attempt {1} ... " -f (Get-Date -Format 'HH:mm:ss'), $attempt)

    $p = Start-Process -FilePath $OciExe -ArgumentList $args -NoNewWindow -Wait -PassThru `
         -RedirectStandardOutput $outFile -RedirectStandardError $errFile

    if ($p.ExitCode -eq 0) {
        Write-Host "SUCCESS" -ForegroundColor Green
        $json = Get-Content $outFile -Raw | ConvertFrom-Json
        $id   = $json.data.id
        Write-Host "`nInstance OCID: $id"
        Write-Host "Waiting for the public IP..."
        for ($i = 0; $i -lt 40; $i++) {
            Start-Sleep -Seconds 5
            $ipOut = Join-Path $tmp 'ip.txt'
            $vp = Start-Process -FilePath $OciExe -NoNewWindow -Wait -PassThru `
                  -ArgumentList @('compute','instance','list-vnics','--instance-id',$id,
                                  '--query','data[0]."public-ip"','--raw-output') `
                  -RedirectStandardOutput $ipOut -RedirectStandardError (Join-Path $tmp 'iperr.txt')
            if ($vp.ExitCode -eq 0) {
                $ip = (Get-Content $ipOut -Raw).Trim()
                if ($ip -and $ip -ne 'null') {
                    Write-Host "`n   PUBLIC IP: $ip" -ForegroundColor Green
                    Write-Host "`n   Send this IP to Claude.`n"
                    exit 0
                }
            }
        }
        Write-Host "Launched, but no public IP yet — check the console."
        exit 0
    }

    $err = if (Test-Path $errFile) { Get-Content $errFile -Raw } else { '' }

    if ($err -match '(?i)out of host capacity') {
        Write-Host "no capacity"
        $backoff = 300
        Start-Sleep -Seconds $interval
    }
    elseif ($err -match '(?i)TooManyRequests') {
        Write-Host ("rate limited - waiting {0}s" -f $backoff) -ForegroundColor Yellow
        Start-Sleep -Seconds $backoff
        $backoff = [Math]::Min($backoff * 2, $backoffMax)
    }
    else {
        Write-Host "REAL ERROR:" -ForegroundColor Red
        Write-Host $err
        Write-Host "`nStopping - retrying will not fix this." -ForegroundColor Red
        exit 1
    }
}
