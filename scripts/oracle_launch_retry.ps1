# Retry launching the Oracle Always Free ARM instance until capacity appears.
# PowerShell version of oracle_launch_retry.sh, for running on Windows.
#
# Run it with:
#     powershell -ExecutionPolicy Bypass -File .\scripts\oracle_launch_retry.ps1
#
# Reads .oci-launch.env from the repository root (gitignored) for the OCIDs.
#
# Two deliberate choices, both learned the hard way:
#
#   * No backticks anywhere. Backtick line-continuation breaks if a single
#     space follows it, and the resulting parse error points at a line far
#     from the real one. Parameters are splatted instead.
#
#   * JSON for --shape-config and --metadata is written to temp files and
#     passed as file:// references rather than inline, because getting JSON
#     through PowerShell quoting intact is not worth the risk.

$ErrorActionPreference = 'Stop'

$RepoRoot = Split-Path -Parent $PSScriptRoot
$EnvFile  = Join-Path $RepoRoot '.oci-launch.env'
$OciExe   = Join-Path $env:USERPROFILE 'lib\oracle-cli\Scripts\oci.exe'

if (-not (Test-Path $OciExe)) {
    $found = Get-Command oci -ErrorAction SilentlyContinue
    if ($found) {
        $OciExe = $found.Source
    }
    else {
        Write-Host "ERROR: oci.exe not found at $OciExe" -ForegroundColor Red
        exit 1
    }
}

if (-not (Test-Path $EnvFile)) {
    Write-Host "ERROR: config not found at $EnvFile" -ForegroundColor Red
    exit 1
}

# Parse the KEY=VALUE config, skipping comments and blank lines.
$cfg = @{}
foreach ($line in Get-Content $EnvFile) {
    $trimmed = $line.Trim()
    if ($trimmed -eq '' -or $trimmed.StartsWith('#')) { continue }
    $split = $trimmed.IndexOf('=')
    if ($split -lt 1) { continue }
    $cfg[$trimmed.Substring(0, $split).Trim()] = $trimmed.Substring($split + 1).Trim()
}

foreach ($required in @('COMPARTMENT_ID', 'AVAILABILITY_DOMAIN', 'SUBNET_ID', 'IMAGE_ID', 'SSH_PUBLIC_KEY_FILE')) {
    if (-not $cfg.ContainsKey($required) -or [string]::IsNullOrWhiteSpace($cfg[$required])) {
        Write-Host "ERROR: $required is missing from $EnvFile" -ForegroundColor Red
        exit 1
    }
}

$keyPath = $cfg['SSH_PUBLIC_KEY_FILE']
if (-not [System.IO.Path]::IsPathRooted($keyPath)) {
    $keyPath = Join-Path $RepoRoot ($keyPath -replace '^\./', '')
}
if (-not (Test-Path $keyPath)) {
    Write-Host "ERROR: public key not found: $keyPath" -ForegroundColor Red
    exit 1
}

$displayName = if ($cfg['DISPLAY_NAME']) { $cfg['DISPLAY_NAME'] } else { 'highlight-backend' }
$shape       = if ($cfg['SHAPE'])        { $cfg['SHAPE'] }        else { 'VM.Standard.A1.Flex' }
$ocpus       = if ($cfg['OCPUS'])        { [int]$cfg['OCPUS'] }   else { 1 }
$memoryGb    = if ($cfg['MEMORY_GB'])    { [int]$cfg['MEMORY_GB'] } else { 6 }

$tmp = Join-Path $env:TEMP 'oci-launch'
New-Item -ItemType Directory -Force -Path $tmp | Out-Null
$shapeFile = Join-Path $tmp 'shape-config.json'
$metaFile  = Join-Path $tmp 'metadata.json'
$outFile   = Join-Path $tmp 'out.json'
$errFile   = Join-Path $tmp 'err.txt'
$ipFile    = Join-Path $tmp 'ip.txt'
$ipErrFile = Join-Path $tmp 'iperr.txt'

@{ ocpus = $ocpus; memoryInGBs = $memoryGb } | ConvertTo-Json -Compress | Set-Content -Path $shapeFile -Encoding ascii
@{ ssh_authorized_keys = (Get-Content $keyPath -Raw).Trim() } | ConvertTo-Json -Compress | Set-Content -Path $metaFile -Encoding ascii

$launchArgs = @(
    'compute', 'instance', 'launch',
    '--availability-domain', $cfg['AVAILABILITY_DOMAIN'],
    '--compartment-id',      $cfg['COMPARTMENT_ID'],
    '--shape',               $shape,
    '--shape-config',        ('file://' + ($shapeFile -replace '\\', '/')),
    '--image-id',            $cfg['IMAGE_ID'],
    '--subnet-id',           $cfg['SUBNET_ID'],
    '--assign-public-ip',    'true',
    '--display-name',        $displayName,
    '--metadata',            ('file://' + ($metaFile -replace '\\', '/'))
)

$launchSplat = @{
    FilePath               = $OciExe
    ArgumentList           = $launchArgs
    NoNewWindow            = $true
    Wait                   = $true
    PassThru               = $true
    RedirectStandardOutput = $outFile
    RedirectStandardError  = $errFile
}

Write-Host '=============================================================='
Write-Host " Launching $displayName  ($ocpus OCPU, $memoryGb GB, $shape)"
Write-Host ' Capacity frees up unpredictably. Leave this window open.'
Write-Host ' Press Ctrl+C to stop.'
Write-Host '=============================================================='

$backoff    = 300
$backoffMax = 1800
$interval   = 90
$attempt    = 0

while ($true) {
    $attempt++
    Write-Host -NoNewline ('[{0}] attempt {1} ... ' -f (Get-Date -Format 'HH:mm:ss'), $attempt)

    $proc = Start-Process @launchSplat

    if ($proc.ExitCode -eq 0) {
        Write-Host 'SUCCESS' -ForegroundColor Green
        $instanceId = (Get-Content $outFile -Raw | ConvertFrom-Json).data.id
        Write-Host ''
        Write-Host "Instance OCID: $instanceId"
        Write-Host 'Waiting for the public IP...'

        $vnicArgs = @(
            'compute', 'instance', 'list-vnics',
            '--instance-id', $instanceId,
            '--query', 'data[0]."public-ip"',
            '--raw-output'
        )
        $vnicSplat = @{
            FilePath               = $OciExe
            ArgumentList           = $vnicArgs
            NoNewWindow            = $true
            Wait                   = $true
            PassThru               = $true
            RedirectStandardOutput = $ipFile
            RedirectStandardError  = $ipErrFile
        }

        for ($i = 0; $i -lt 40; $i++) {
            Start-Sleep -Seconds 5
            $vnic = Start-Process @vnicSplat
            if ($vnic.ExitCode -eq 0) {
                $ip = (Get-Content $ipFile -Raw).Trim()
                if ($ip -and $ip -ne 'null') {
                    Write-Host ''
                    Write-Host "   PUBLIC IP: $ip" -ForegroundColor Green
                    Write-Host ''
                    Write-Host '   Instance is up. Deploy the stack to this IP.'
                    Write-Host ''
                    exit 0
                }
            }
        }
        Write-Host 'Launched, but no public IP yet - check the console.'
        exit 0
    }

    $stderrText = ''
    if (Test-Path $errFile) { $stderrText = Get-Content $errFile -Raw }

    if ($stderrText -match '(?i)out of host capacity') {
        Write-Host 'no capacity'
        $backoff = 300
        Start-Sleep -Seconds $interval
    }
    elseif ($stderrText -match '(?i)TooManyRequests') {
        Write-Host ('rate limited - waiting {0}s' -f $backoff) -ForegroundColor Yellow
        Start-Sleep -Seconds $backoff
        $backoff = [Math]::Min($backoff * 2, $backoffMax)
    }
    else {
        Write-Host 'REAL ERROR:' -ForegroundColor Red
        Write-Host $stderrText
        Write-Host 'Stopping - retrying will not fix this.' -ForegroundColor Red
        exit 1
    }
}
