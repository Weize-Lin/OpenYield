# Windows-only offline test. Replace network/WSL executors; exercise real logging.
$ErrorActionPreference = 'Stop'
$repository = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '../../..'))
$temporary = Join-Path ([IO.Path]::GetTempPath()) ('hold-log-test-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $temporary | Out-Null
function global:wsl.exe { $global:LASTEXITCODE = 0 }
function global:scp.exe { throw 'OFFLINE_STOP_BEFORE_NETWORK' }
function global:ssh.exe { throw 'UNEXPECTED_SSH' }
$passed = 0
try {
    foreach ($mode in @('default','argument','config')) {
        $folder = Join-Path $temporary $mode
        New-Item -ItemType Directory -Path $folder | Out-Null
        $script = Join-Path $folder 'Complete-SavedHoldAudit.ps1'
        Copy-Item -LiteralPath (Join-Path $repository 'tools/Complete-SavedHoldAudit.ps1') -Destination $script
        $request = Join-Path $folder 'transfer_request.pyz'
        [IO.File]::WriteAllText($request, 'explicit software fixture; never uploaded')
        $config = @{request_sha256=(Get-FileHash -LiteralPath $request -Algorithm SHA256).Hash.ToLower(); python_wsl='fixture'; completion_wsl='fixture'; remote_project='/not-a-real-server-project'; recovery_previous_app=''; ssh_alias='offline-fixture'}
        $arguments = @{}
        $expected = Join-Path $folder 'logs'
        if ($mode -eq 'argument') { $expected=Join-Path $folder 'argument-logs'; $arguments.LogDirectory=$expected; $config.log_directory_windows=Join-Path $folder 'unused-config-logs' }
        if ($mode -eq 'config') { $expected=Join-Path $folder 'configured-logs'; $config.log_directory_windows=$expected }
        $config | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $folder 'workflow.json') -Encoding UTF8
        try { & $script @arguments; throw 'Expected offline executor to stop the script.' }
        catch { if ($_.Exception.Message -ne 'OFFLINE_STOP_BEFORE_NETWORK') { throw } }
        $logs = @(Get-ChildItem -LiteralPath $expected -Filter '*-Hold材料补齐与全量核验.md')
        if ($logs.Count -ne 1) { throw ('Expected one real log in ' + $expected) }
        if ((Get-Content -LiteralPath $logs[0].FullName -Raw -Encoding UTF8) -notmatch 'OFFLINE_STOP_BEFORE_NETWORK') { throw 'Missing real stop reason in log.' }
        if ($mode -eq 'argument' -and (Test-Path -LiteralPath $config.log_directory_windows)) { throw 'Explicit argument did not take precedence.' }
        $state=Get-Content -LiteralPath (Join-Path $folder 'active_transfer.json') -Raw | ConvertFrom-Json
        if ($state.complete) { throw 'Interrupted fixture incorrectly marked complete.' }
        Write-Host ('PASS ' + $mode + ': log created, stop reason retained, no WSL/network/solver process.')
        $passed++
    }
    Write-Host ('HOLD_LOG_DIRECTORY_TESTS_OK ' + $passed)
    Write-Host ('TEMP_FIXTURES: ' + $temporary)
} finally {
    Remove-Item Function:\wsl.exe,Function:\scp.exe,Function:\ssh.exe -ErrorAction SilentlyContinue
}
