# Rollback of the «چرا خریدیم» dashboard change (Hark, 2026-11-29). Touches ONLY the dashboard (TeseRobot\webapp).
# Never touches warsched / warrobot / config / order flow.
# Run:  powershell -NoProfile -ExecutionPolicy Bypass -File "<this folder>\rollback.ps1"
$ErrorActionPreference = "Stop"
$B   = Split-Path -Parent $MyInvocation.MyCommand.Path
$WEB = "C:\Users\Administrator\Desktop\DeepSeek DeskTop\TeseRobot\webapp"
# 1) restore the changed files
Copy-Item "$B\webapp\app.py" "$WEB\app.py" -Force
Copy-Item "$B\webapp\templates\index.html" "$WEB\templates\index.html" -Force
Copy-Item "$B\webapp\templates\_dashboard_js.html" "$WEB\templates\_dashboard_js.html" -Force
# 2) move the added files into the backup (not deleted)
$moved = Join-Path $B "removed_on_rollback"
New-Item -ItemType Directory -Force -Path $moved | Out-Null
foreach ($rel in @("f3_reasons.py", "templates\_why_panel.html", "cache\f3_reasons.json", "cache\f3_reasons_snap.json", "cache\f3_symins.json")) {
  $p = Join-Path $WEB $rel
  if (Test-Path $p) { Move-Item $p (Join-Path $moved ($rel -replace '\\','_')) -Force }
}
# 3) restart ONLY the dashboard children (web_supervisor.py under pm2 'tse-web' respawns them within ~3 s)
Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
  Where-Object { $_.CommandLine -like "*TeseRobot\webapp\app.py*" } |
  ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
Start-Sleep -Seconds 10
foreach ($port in 5077, 5000) {
  try { "$port " + (Invoke-WebRequest -UseBasicParsing "http://127.0.0.1:$port/health" -TimeoutSec 60).StatusCode } catch { "$port health check failed: $_" }
}
"rollback done"
