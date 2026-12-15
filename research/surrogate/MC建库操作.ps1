param(
    [ValidateSet('Upload','Preflight','Start','Status','Stop','Download','Verify')][string]$Action='Preflight',
    [string]$ApprovalSha,
    [string]$SshAlias='memLab',
    [string]$RemoteProject='/data1/wangyk/openyield_estimation/OpenYield',
    [string]$RemotePython='/data1/wangyk/.conda/envs/openyield/bin/python'
)
$ErrorActionPreference='Stop'
$root=$PSScriptRoot
$info=Get-Content -Raw -LiteralPath (Join-Path $root 'operator.json') | ConvertFrom-Json
$bundle=Join-Path $root 'mc_database.pyz'
$actual=(Get-FileHash -LiteralPath $bundle -Algorithm SHA256).Hash.ToLowerInvariant()
if ($actual -ne $info.bundle_sha256) { throw 'Local bundle changed.' }
$remote="$RemoteProject/outputs/mc_database_$($actual.Substring(0,12)).pyz"
$remoteWork=$remote.Substring(0,$remote.Length-4)+'.work'
$sshOptions=@('-o','StrictHostKeyChecking=yes','-o','ConnectTimeout=20','-o','ServerAliveInterval=15','-o','ServerAliveCountMax=3','-o','BatchMode=no')
function Native([string]$program,[string[]]$arguments) {
    Write-Host ('RUN: '+$program+' '+($arguments -join ' '))
    & $program @arguments
    if ($LASTEXITCODE -ne 0) { throw "$program failed, exit=$LASTEXITCODE; retain all originals." }
}
$transcript=Join-Path $root ('operator_'+(Get-Date -Format 'yyyyMMdd_HHmmss')+'.txt')
Start-Transcript -LiteralPath $transcript | Out-Null
try {
    if ($Action -in @('Upload','Preflight')) {
        Write-Host 'Upload/inspect only. Password is prompted by OpenSSH and is not saved.'
        Native 'scp.exe' ($sshOptions+@($bundle,"${SshAlias}:$remote"))
        if ($Action -eq 'Preflight') {
            Native 'ssh.exe' ($sshOptions+@('-tt',$SshAlias,"$RemotePython $remote preflight"))
            Native 'scp.exe' ($sshOptions+@("${SshAlias}:$remoteWork/preflight.json",(Join-Path $root 'server_preflight.json')))
            Get-FileHash -LiteralPath (Join-Path $root 'server_preflight.json') -Algorithm SHA256 | Format-List
            Write-Host 'STOP: collection has not started. Submit the preflight for resource approval.'
        }
    } elseif ($Action -eq 'Start') {
        if ($ApprovalSha -notmatch '^[0-9a-fA-F]{64}$') { throw 'Start requires the approved server preflight SHA-256.' }
        Native 'ssh.exe' ($sshOptions+@('-tt',$SshAlias,"$RemotePython $remote start --approval-sha $ApprovalSha"))
        Write-Host 'Started detached. Do not repeat Start while running. VPN/SSH may now disconnect.'
    } elseif ($Action -eq 'Download') {
        Native 'ssh.exe' ($sshOptions+@('-tt',$SshAlias,"$RemotePython $remote package"))
        $dest=Join-Path $root ('download_'+(Get-Date -Format 'yyyyMMdd_HHmmss'))
        New-Item -ItemType Directory -Path $dest | Out-Null
        Native 'scp.exe' ($sshOptions+@("${SshAlias}:$remoteWork/results.tar.gz",$dest))
        Native 'scp.exe' ($sshOptions+@("${SshAlias}:$remoteWork/results.sha256",$dest))
        $expected=(Get-Content -LiteralPath (Join-Path $dest 'results.sha256')).Split(' ')[0]
        $got=(Get-FileHash -LiteralPath (Join-Path $dest 'results.tar.gz') -Algorithm SHA256).Hash.ToLowerInvariant()
        if ($expected -ne $got) { throw 'Downloaded package SHA-256 differs; retain both files.' }
        Write-Host "DOWNLOAD VERIFIED: $got ; $dest"
    } elseif ($Action -eq 'Verify') {
        Write-Host "LOCAL BUNDLE VERIFIED: $actual"
    } else {
        $verb=$Action.ToLowerInvariant()
        Native 'ssh.exe' ($sshOptions+@('-tt',$SshAlias,"$RemotePython $remote $verb"))
    }
} finally { Stop-Transcript | Out-Null }
