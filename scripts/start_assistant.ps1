$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Python = Join-Path $Root ".venv\Scripts\python.exe"
$Data = Join-Path $Root "data"

if (-not (Test-Path -LiteralPath $Python)) {
    throw "Project virtual environment not found: $Python"
}
$RuntimePython = (& $Python -c "import sys; print(getattr(sys, '_base_executable', sys.executable))").Trim()
if (-not (Test-Path -LiteralPath $RuntimePython)) { $RuntimePython = $Python }
New-Item -ItemType Directory -Path $Data -Force | Out-Null

function Test-Port([int]$Port) {
    return [bool](Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue)
}

if (-not (Test-Port 8501)) {
    $StreamlitArgs = @(
        "-m", "streamlit", "run", "app.py", "--server.address", "127.0.0.1",
        "--server.port", "8501", "--server.headless", "true"
    )
    $process = Start-Process -FilePath $Python -ArgumentList $StreamlitArgs -WorkingDirectory $Root `
      -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $Data "streamlit.out.log") `
      -RedirectStandardError (Join-Path $Data "streamlit.err.log")
    Set-Content -LiteralPath (Join-Path $Data "streamlit.pid") -Value $process.Id
}

if (-not (Test-Port 8787)) {
    $process = Start-Process -FilePath $Python -ArgumentList @("scripts\run_wechat_official.py") `
      -WorkingDirectory $Root -WindowStyle Hidden -PassThru `
      -RedirectStandardOutput (Join-Path $Data "wechat-callback.log") `
      -RedirectStandardError (Join-Path $Data "wechat-callback.err.log")
    Set-Content -LiteralPath (Join-Path $Data "wechat-callback.pid") -Value $process.Id
}

$TunnelState = Join-Path $Data "tunnel_state.json"
$CloudflaredCommand = Get-Command cloudflared -ErrorAction SilentlyContinue
$BundledCloudflared = Join-Path $Root "tools\cloudflared.exe"
$CloudflaredPath = if ($CloudflaredCommand) { $CloudflaredCommand.Source } elseif (Test-Path -LiteralPath $BundledCloudflared) { $BundledCloudflared } else { "" }
if (-not $CloudflaredPath) {
    throw "cloudflared was not found. Keep the current tunnel running or install cloudflared and retry."
}
$TunnelProcess = Get-Process cloudflared -ErrorAction SilentlyContinue
if (-not $TunnelProcess) {
    $CloudflaredArgs = @(
        "tunnel", "--url", "http://127.0.0.1:8787", "--protocol", "http2", "--no-autoupdate"
    )
    $process = Start-Process -FilePath $CloudflaredPath -ArgumentList $CloudflaredArgs -WorkingDirectory $Root `
      -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $Data "cloudflared.log") `
      -RedirectStandardError (Join-Path $Data "cloudflared.err.log")
    Set-Content -LiteralPath (Join-Path $Data "cloudflared.pid") -Value $process.Id
}

$TunnelLog = Join-Path $Data "cloudflared.err.log"
$TunnelUrl = ""
for ($attempt = 0; $attempt -lt 30 -and -not $TunnelUrl; $attempt++) {
    if (Test-Path -LiteralPath $TunnelLog) {
        $match = Select-String -Path $TunnelLog -Pattern "https://[a-z0-9-]+\.trycloudflare\.com" -AllMatches | Select-Object -Last 1
        if ($match) { $TunnelUrl = $match.Matches[-1].Value }
    }
    if (-not $TunnelUrl) { Start-Sleep -Milliseconds 500 }
}
if ($TunnelUrl) {
    & $Python "scripts\register_tunnel_url.py" $TunnelUrl
} elseif (-not (Test-Path -LiteralPath $TunnelState)) {
    Write-Warning "Quick-tunnel URL not found yet; public callback will be marked unconfigured."
}

$MonitorPid = Join-Path $Data "service-monitor.pid"
$MonitorRunning = $false
if (Test-Path -LiteralPath $MonitorPid) {
    $savedPid = Get-Content -LiteralPath $MonitorPid -ErrorAction SilentlyContinue
    if ($savedPid) {
        $savedProcess = Get-CimInstance Win32_Process -Filter "ProcessId = $savedPid" -ErrorAction SilentlyContinue
        $MonitorRunning = [bool]($savedProcess -and $savedProcess.CommandLine -match "scripts[\\/]monitor_services\.py")
    }
}
if (-not $MonitorRunning) {
    $process = Start-Process -FilePath $RuntimePython -ArgumentList @("scripts\monitor_services.py", "--interval", "30") `
      -WorkingDirectory $Root -WindowStyle Hidden -PassThru `
      -RedirectStandardOutput (Join-Path $Data "service-monitor.log") `
      -RedirectStandardError (Join-Path $Data "service-monitor.err.log")
    Set-Content -LiteralPath $MonitorPid -Value $process.Id
}

$ReminderPid = Join-Path $Data "reminder-worker.pid"
$ReminderRunning = [bool](Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | Where-Object {
    $_.Name -eq "python.exe" -and $_.CommandLine -match "scripts[\\/]run_reminder_worker\.py"
} | Select-Object -First 1)
if (-not $ReminderRunning) {
    $process = Start-Process -FilePath $Python -ArgumentList @("scripts\run_reminder_worker.py", "--interval", "5") `
      -WorkingDirectory $Root -WindowStyle Hidden -PassThru `
      -RedirectStandardOutput (Join-Path $Data "reminder-worker.log") `
      -RedirectStandardError (Join-Path $Data "reminder-worker.err.log")
    Start-Sleep -Milliseconds 500
    $workerProcess = Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | Where-Object {
        $_.Name -eq "python.exe" -and $_.CommandLine -match "scripts[\\/]run_reminder_worker\.py"
    } | Sort-Object CreationDate -Descending | Select-Object -First 1
    Set-Content -LiteralPath $ReminderPid -Value $(if ($workerProcess) { $workerProcess.ProcessId } else { $process.Id })
}

& $Python "scripts\monitor_services.py" "--once"
Write-Output "Assistant started: http://127.0.0.1:8501/"
if ($TunnelUrl) {
    Write-Output "WeChat callback: $TunnelUrl/wechat/official/callback"
}
