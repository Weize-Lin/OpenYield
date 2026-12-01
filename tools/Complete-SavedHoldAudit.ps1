param([switch]$CheckOnly,[switch]$Resume,[string]$LogDirectory = '')
$ErrorActionPreference = 'Stop'
$workflowRoot = $PSScriptRoot
$cfg = Get-Content -LiteralPath (Join-Path $workflowRoot 'workflow.json') -Raw -Encoding UTF8 | ConvertFrom-Json
$request = Join-Path $workflowRoot 'transfer_request.pyz'
if ((Get-FileHash -LiteralPath $request -Algorithm SHA256).Hash.ToLower() -ne $cfg.request_sha256) { throw 'Transfer request hash differs.' }
function Convert-ToWslPath([string]$path) {
    $normal = [IO.Path]::GetFullPath($path).Replace('\','/')
    if ($normal -notmatch '^([A-Za-z]):/(.*)$') { throw ('Expected a local Windows drive path: ' + $path) }
    return '/mnt/' + $Matches[1].ToLower() + '/' + $Matches[2]
}
$wslConfig = Convert-ToWslPath (Join-Path $workflowRoot 'workflow.json')
Write-Host 'Checking local workflow, frozen plan and source files...'
& wsl.exe -d Ubuntu-22.04 -- $cfg.python_wsl -B $cfg.completion_wsl --config $wslConfig --preflight
if ($LASTEXITCODE -ne 0) { throw 'Offline preflight failed.' }
if ($CheckOnly) { Write-Host 'CHECK ONLY COMPLETE: no SSH, no transfer, no audit.'; exit 0 }
$china = [TimeZoneInfo]::FindSystemTimeZoneById('China Standard Time')
$now = [TimeZoneInfo]::ConvertTimeFromUtc([DateTime]::UtcNow,$china)
$statePath = Join-Path $workflowRoot 'active_transfer.json'
if (Test-Path -LiteralPath $statePath) {
    $state = Get-Content -LiteralPath $statePath -Raw -Encoding UTF8 | ConvertFrom-Json
    if ($state.complete) { Write-Host ('ALREADY COMPLETE: ' + $state.result_directory); exit 0 }
    Write-Host ('RESUMING SAME TRANSFER: ' + $state.run_key)
} else {
    $runKey = $now.ToString('yyyyMMdd_HHmmss') + '_' + [guid]::NewGuid().ToString('N').Substring(0,8)
    $prefix = $cfg.remote_project + '/outputs/hold_missing_' + $runKey
    $state = [pscustomobject]@{run_key=$runKey;local_attempt=(Join-Path $workflowRoot ('transfer_' + $runKey));remote_app=($prefix+'.pyz');remote_files=($prefix+'.files');uploaded=$false;archive='';expected_sha='';complete=$false;result_directory='';previous_app=$cfg.recovery_previous_app}
}
function Save-TransferState { $state | ConvertTo-Json | Set-Content -LiteralPath $statePath -Encoding UTF8 }
Save-TransferState
$localAttempt=$state.local_attempt
New-Item -ItemType Directory -Path $localAttempt -Force | Out-Null
# Explicit argument, optional workflow setting, then a local writable default.
if (-not $LogDirectory) {
    if ($cfg.PSObject.Properties.Name -contains 'log_directory_windows' -and $cfg.log_directory_windows) {
        $LogDirectory = [string]$cfg.log_directory_windows
    } else { $LogDirectory = Join-Path $workflowRoot 'logs' }
}
$projectLog = [IO.Path]::GetFullPath($LogDirectory)
New-Item -ItemType Directory -Path $projectLog -Force | Out-Null
$markdown = Join-Path $projectLog ($now.ToString('yyyy-MM-dd') + '-Hold材料补齐与全量核验.md')
$transcript = Join-Path $localAttempt 'powershell_transcript.txt'
Start-Transcript -LiteralPath $transcript -Append | Out-Null
function Invoke-Visible([string]$program,[string[]]$commandArgs) {
    $display = $program + ' ' + (($commandArgs | ForEach-Object { '"' + $_ + '"' }) -join ' ')
    Write-Host ('RUN: ' + $display)
    Add-Content -LiteralPath $markdown -Encoding UTF8 -Value ("`nWindows PowerShell，用户执行：`n``````powershell`n" + $display + "`n```````n")
    & $program @commandArgs
    $resultCode = $LASTEXITCODE
    Add-Content -LiteralPath $markdown -Encoding UTF8 -Value ('退出码：' + $resultCode)
    if ($resultCode -ne 0) { throw ($program + ' failed, exit=' + $resultCode + '. State and evidence are retained; run again with -Resume.') }
}
try {
    $timer=[Diagnostics.Stopwatch]::StartNew()
    Add-Content -LiteralPath $markdown -Encoding UTF8 -Value "`n## 继续补取并全量离线核验`n本次编号：$($state.run_key)。密码不保存。完整终端回执：$transcript`n"
    $common=@('-o','StrictHostKeyChecking=yes','-o','ConnectTimeout=20','-o','ServerAliveInterval=15','-o','ServerAliveCountMax=3','-o','BatchMode=no')
    if ($state.archive -and (Test-Path -LiteralPath $state.archive)) {
        Write-Host 'Reusing a previously verified local archive; no upload or download needed.'
    } else {
        if (-not $state.uploaded) {
            Write-Host '[1/5] Upload frozen recovery request. Enter SSH password when prompted.'
            Invoke-Visible 'scp.exe' ($common+@($request,($cfg.ssh_alias+':'+$state.remote_app)))
            $state.uploaded=$true;Save-TransferState
        } else { Write-Host '[1/5] Request already uploaded; keeping the same server job.' }
        Write-Host '[2/5] Start/rejoin DETACHED packaging. Disconnect will not kill its worker.'
        $remoteCommand='python3 '+$state.remote_app+' --ensure'
        if ($state.previous_app) { $remoteCommand+=' --previous-app '+$state.previous_app }
        Invoke-Visible 'ssh.exe' ($common+@('-tt',$cfg.ssh_alias,$remoteCommand))
        Write-Host '[3/5] Download ready package. SCP progress remains visible.'
        $downloadAttempt=Join-Path $localAttempt ('download_'+[DateTime]::UtcNow.ToString('yyyyMMdd_HHmmss_ffff'))
        New-Item -ItemType Directory -Path $downloadAttempt | Out-Null
        Invoke-Visible 'scp.exe' ($common+@('-r',($cfg.ssh_alias+':'+$state.remote_files),$downloadAttempt))
        $download=Join-Path $downloadAttempt ([IO.Path]::GetFileName($state.remote_files))
        $archive=Join-Path $download 'hold_missing.tar.gz'
        $expected=((Get-Content -LiteralPath (Join-Path $download 'hold_missing.sha256') -Raw).Trim() -split '\s+')[0].ToLower()
        $actual=(Get-FileHash -LiteralPath $archive -Algorithm SHA256).Hash.ToLower()
        Write-Host ('ARCHIVE EXPECTED: '+$expected);Write-Host ('ARCHIVE ACTUAL:   '+$actual)
        if ($actual -ne $expected) { throw 'Archive SHA mismatch; existing originals remain untouched.' }
        $state.archive=$archive;$state.expected_sha=$expected;Save-TransferState
    }
    $actual=(Get-FileHash -LiteralPath $state.archive -Algorithm SHA256).Hash.ToLower()
    if ($actual -ne $state.expected_sha) { throw 'Previously verified local archive changed; no overwrite.' }
    Write-Host ('[4/5] ARCHIVE SHA-256 VERIFIED: '+$actual)
    Add-Content -LiteralPath $markdown -Encoding UTF8 -Value ('压缩包校验通过：'+$actual)
    $outputDir=$cfg.results_parent_wsl+'/complete_'+$state.run_key+'_'+[DateTime]::UtcNow.ToString('HHmmssffff')
    $windowsResults=Join-Path $localAttempt ('final_results_'+[DateTime]::UtcNow.ToString('HHmmssffff'))
    Write-Host '[5/5] Verify/install files, then audit ALL 22800 records with progress.'
    Invoke-Visible 'wsl.exe' @('-d','Ubuntu-22.04','--',$cfg.python_wsl,'-B',$cfg.completion_wsl,'--config',$wslConfig,'--archive',(Convert-ToWslPath $state.archive),'--expected-sha',$actual,'--output-dir',$outputDir,'--export-dir',(Convert-ToWslPath $windowsResults))
    $timer.Stop();$state.complete=$true;$state.result_directory=$outputDir;Save-TransferState
    @{result_directory=$outputDir;windows_results=$windowsResults;archive_sha256=$actual;this_resume_seconds=$timer.Elapsed.TotalSeconds;new_solver_calls=0}|ConvertTo-Json|Set-Content -LiteralPath (Join-Path $localAttempt 'workflow_receipt.json') -Encoding UTF8
    Add-Content -LiteralPath $markdown -Encoding UTF8 -Value ("完整结果：$outputDir`nWindows结果：$windowsResults`n本次接续耗时：$($timer.Elapsed.TotalSeconds)秒`n")
    Write-Host ('ALL DONE. Results: '+$outputDir);Write-Host ('WINDOWS RESULTS: '+$windowsResults)
} catch {
    Add-Content -LiteralPath $markdown -Encoding UTF8 -Value ("`n停止原因："+$_.Exception.Message+"`n断线不会被写成完成。保留状态和缓存，重新运行同一命令加-Resume。`n")
    throw
} finally { Stop-Transcript|Out-Null }
