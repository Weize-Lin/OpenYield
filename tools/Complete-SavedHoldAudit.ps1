param([switch]$CheckOnly)
$ErrorActionPreference = 'Stop'
$workflowRoot = $PSScriptRoot
$configPath = Join-Path $workflowRoot 'workflow.json'
$cfg = Get-Content -LiteralPath $configPath -Raw -Encoding UTF8 | ConvertFrom-Json
$request = Join-Path $workflowRoot 'transfer_request.pyz'
if ((Get-FileHash -LiteralPath $request -Algorithm SHA256).Hash.ToLower() -ne $cfg.request_sha256) { throw 'Transfer request hash differs.' }
function Convert-ToWslPath([string]$path) {
    $normal = [IO.Path]::GetFullPath($path).Replace('\','/')
    if ($normal -notmatch '^([A-Za-z]):/(.*)$') { throw ('Expected a local Windows drive path: ' + $path) }
    return '/mnt/' + $Matches[1].ToLower() + '/' + $Matches[2]
}
$wslConfig = Convert-ToWslPath $configPath
Write-Host 'Checking local workflow, frozen plan and source files...'
& wsl.exe -d Ubuntu-22.04 -- $cfg.python_wsl -B $cfg.completion_wsl --config $wslConfig --preflight
if ($LASTEXITCODE -ne 0) { throw 'Offline preflight failed.' }
if ($CheckOnly) { Write-Host 'CHECK ONLY COMPLETE: no SSH, no transfer, no audit.'; exit 0 }
$china = [TimeZoneInfo]::FindSystemTimeZoneById('China Standard Time')
$now = [TimeZoneInfo]::ConvertTimeFromUtc([DateTime]::UtcNow,$china)
$runKey = $now.ToString('yyyyMMdd_HHmmss') + '_' + [guid]::NewGuid().ToString('N').Substring(0,8)
$localAttempt = Join-Path $workflowRoot ('transfer_' + $runKey)
New-Item -ItemType Directory -Path $localAttempt | Out-Null
$projectLog = 'D:\onedrive\Desktop\LifeOS\04-科研项目\科研\OpenYield\log'
$markdown = Join-Path $projectLog ($now.ToString('yyyy-MM-dd') + '-Hold材料补齐与全量核验.md')
$transcript = Join-Path $localAttempt 'powershell_transcript.txt'
Start-Transcript -LiteralPath $transcript | Out-Null
function Invoke-Visible([string]$program,[string[]]$commandArgs) {
    $display = $program + ' ' + (($commandArgs | ForEach-Object { '"' + $_ + '"' }) -join ' ')
    Write-Host ('RUN: ' + $display)
    Add-Content -LiteralPath $markdown -Encoding UTF8 -Value ("`nWindows PowerShell，用户执行：`n``````powershell`n" + $display + "`n```````n")
    & $program @commandArgs
    $resultCode = $LASTEXITCODE
    Add-Content -LiteralPath $markdown -Encoding UTF8 -Value ('退出码：' + $resultCode)
    if ($resultCode -ne 0) { throw ($program + ' failed, exit=' + $resultCode + '. Original evidence is retained.') }
}
try {
    $timer = [Diagnostics.Stopwatch]::StartNew()
    Add-Content -LiteralPath $markdown -Encoding UTF8 -Value "`n## 一次补取保存曲线并全量离线核验`n目的：补齐25848份已保存材料，校验后处理全部22800条，不启动Xyce、不改原标签和门限。终端完整回执：$transcript`n"
    $remotePrefix = $cfg.remote_project + '/outputs/hold_missing_' + $runKey
    $remoteApp = $remotePrefix + '.pyz'
    $remoteFiles = $remotePrefix + '.files'
    $common = @('-o','StrictHostKeyChecking=yes','-o','ConnectTimeout=20','-o','ServerAliveInterval=15','-o','ServerAliveCountMax=3','-o','BatchMode=no')
    Write-Host '[1/5] Uploading frozen request. Enter the SSH password when prompted; it is not saved.'
    Invoke-Visible 'scp.exe' ($common + @($request,($cfg.ssh_alias + ':' + $remoteApp)))
    Write-Host '[2/5] Server packages saved files and prints source-byte progress; no simulation.'
    Invoke-Visible 'ssh.exe' ($common + @('-tt',$cfg.ssh_alias,('python3 ' + $remoteApp)))
    Write-Host '[3/5] Downloading archive and receipts. Native SCP shows percent, speed and ETA.'
    Invoke-Visible 'scp.exe' ($common + @('-r',($cfg.ssh_alias + ':' + $remoteFiles),$localAttempt))
    $download = Join-Path $localAttempt ([IO.Path]::GetFileName($remoteFiles))
    $archive = Join-Path $download 'hold_missing.tar.gz'
    $expected = ((Get-Content -LiteralPath (Join-Path $download 'hold_missing.sha256') -Raw).Trim() -split '\s+')[0].ToLower()
    $actual = (Get-FileHash -LiteralPath $archive -Algorithm SHA256).Hash.ToLower()
    Write-Host ('[4/5] ARCHIVE SHA-256 expected: ' + $expected)
    Write-Host ('[4/5] ARCHIVE SHA-256 actual:   ' + $actual)
    Add-Content -LiteralPath $markdown -Encoding UTF8 -Value ("实际压缩包SHA-256：$actual`n服务器回执SHA-256：$expected`n")
    if ($actual -ne $expected) { throw 'Archive checksum mismatch; no installation or audit started.' }
    $wslArchive = Convert-ToWslPath $archive
    $outputDir = $cfg.results_parent_wsl + '/complete_' + $runKey
    $windowsResults = Join-Path $localAttempt 'final_results'
    $wslExport = Convert-ToWslPath $windowsResults
    Write-Host '[5/5] Verify every file, install only absent files, then audit ALL 22800 records. Progress remains visible.'
    Invoke-Visible 'wsl.exe' @('-d','Ubuntu-22.04','--',$cfg.python_wsl,'-B',$cfg.completion_wsl,'--config',$wslConfig,'--archive',$wslArchive,'--expected-sha',$actual,'--output-dir',$outputDir,'--export-dir',$wslExport)
    $timer.Stop()
    $receipt = @{ result_directory=$outputDir; windows_results=$windowsResults; archive_sha256=$actual; upload_pack_download_install_audit_seconds=$timer.Elapsed.TotalSeconds; new_solver_calls=0 }
    $receipt | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $localAttempt 'workflow_receipt.json') -Encoding UTF8
    Add-Content -LiteralPath $markdown -Encoding UTF8 -Value ("`n完整结果目录：$outputDir`n原始压缩包、已有材料、原标签和门限保持不变。完整运行摘要、逐样本和分组结果均在该目录。`n")
    Write-Host ('ALL DONE. Results: ' + $outputDir)
    Write-Host ('WINDOWS RESULTS: ' + $windowsResults)
    Write-Host ('TOTAL SECONDS (upload through audit): ' + $timer.Elapsed.TotalSeconds)
} catch {
    Add-Content -LiteralPath $markdown -Encoding UTF8 -Value ("`n本次停止，错误原文：`n" + $_.Exception.Message + "`n已下载/已写材料保留，不自动重试，不显示全部完成。`n")
    throw
} finally { Stop-Transcript | Out-Null }
