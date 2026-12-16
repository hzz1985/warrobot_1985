# Rollback of Hark idle-cash sleeve 2026-12-16: restores fund_orders.py, fund_ledger.py, fund_live.py, AGENTS.md,
# STRATEGY_FUND_HARK.md, config.json, TeseRobot\webapp\f3_data.py + templates\_f3_panel.html exactly as they were;
# moves idle_cash.py, idle_cash_funds.json, tests\test_idle_cash.py (and the sleeve state files) into
# <this folder>\removed_on_rollback; restarts only the dashboard app.py children. warsched/warrobot need no restart.
# !! If the sleeve still OWNS fund units (state\idle_cash_state.json "owned"), sell them first (or accept that after
# the rollback War2 treats them as ordinary holdings and sells them at its next rebalance).
#   powershell -NoProfile -ExecutionPolicy Bypass -File "<this folder>\rollback.ps1"
$ErrorActionPreference = "Stop"
$B = Split-Path -Parent $MyInvocation.MyCommand.Path
$WAR = "C:\Users\Administrator\Desktop\DeepSeek DeskTop\WarRobot"
$WEB = "C:\Users\Administrator\Desktop\DeepSeek DeskTop\TeseRobot\webapp"
$own = "$WAR\state\idle_cash_state.json"
if (Test-Path $own) { "sleeve state before rollback: " + ((Get-Content $own -Raw -Encoding UTF8) -replace "\s+"," ").Substring(0, [Math]::Min(400, (Get-Content $own -Raw).Length)) }
foreach ($f in "fund_orders.py","fund_ledger.py","fund_live.py","AGENTS.md","STRATEGY_FUND_HARK.md","config.json") {
  Copy-Item (Join-Path "$B\WAR" $f) (Join-Path $WAR $f) -Force
  "restored $f " + (Get-FileHash (Join-Path $WAR $f) -Algorithm SHA256).Hash.Substring(0,16) }
foreach ($f in "f3_data.py","templates\_f3_panel.html") {
  Copy-Item (Join-Path "$B\WEB" $f) (Join-Path $WEB $f) -Force
  "restored web $f " + (Get-FileHash (Join-Path $WEB $f) -Algorithm SHA256).Hash.Substring(0,16) }
$R = "$B\removed_on_rollback"; New-Item -ItemType Directory -Force $R | Out-Null
foreach ($f in "idle_cash.py","idle_cash_funds.json","tests\test_idle_cash.py","state\idle_cash_state.json","state\idle_cash.jsonl","state\idle_shadow_state.json","state\idle_shadow.csv") {
  $p = Join-Path $WAR $f; if (Test-Path $p) { Move-Item $p (Join-Path $R ((Split-Path $f -Leaf))) -Force; "moved $f" } }
Get-CimInstance Win32_Process | ? { $_.CommandLine -match 'TeseRobot\\webapp\\app.py' } | % { Stop-Process -Id $_.ProcessId -Force }
Start-Sleep 8
foreach ($port in 5077,5000) { try { "health $port " + (Invoke-WebRequest "http://127.0.0.1:$port/health" -UseBasicParsing -TimeoutSec 10).StatusCode } catch { "health $port FAIL" } }
"rollback done"
