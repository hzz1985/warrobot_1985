# Hark idle-cash deploy 2026-12-16. -Phase backup | apply.  Run from <B>\new.
param([string]$Phase = "backup")
$ErrorActionPreference = "Stop"
$N = Split-Path -Parent $MyInvocation.MyCommand.Path
$B = Split-Path -Parent $N
$WAR = "C:\Users\Administrator\Desktop\DeepSeek DeskTop\WarRobot"
$WEB = "C:\Users\Administrator\Desktop\DeepSeek DeskTop\TeseRobot\webapp"
$warFiles = @("fund_orders.py","fund_ledger.py","fund_live.py","AGENTS.md","STRATEGY_FUND_HARK.md","config.json","state\fund_state.json","state\fund_plan.json")
$newWar = @("idle_cash.py","idle_cash_funds.json","tests\test_idle_cash.py")
$webFiles = @("f3_data.py","templates\_f3_panel.html")
function Sha($p) { (Get-FileHash $p -Algorithm SHA256).Hash.Substring(0,16) }
if ($Phase -eq "backup") {
  foreach ($f in $warFiles) { $d = Join-Path "$B\WAR" $f; New-Item -ItemType Directory -Force (Split-Path $d) | Out-Null; Copy-Item (Join-Path $WAR $f) $d -Force; "backup WAR\$f " + (Sha $d) }
  foreach ($f in $webFiles) { $d = Join-Path "$B\WEB" $f; New-Item -ItemType Directory -Force (Split-Path $d) | Out-Null; Copy-Item (Join-Path $WEB $f) $d -Force; "backup WEB\$f " + (Sha $d) }
  foreach ($f in $newWar) { if (Test-Path (Join-Path $WAR $f)) { throw "unexpected existing $f" } }
  Copy-Item "$N\rollback.ps1" "$B\rollback.ps1" -Force
  Copy-Item "$N\idle_config.py" "$B\idle_config.py" -Force
  "BACKUP DONE"
} elseif ($Phase -eq "apply") {
  foreach ($f in @("fund_orders.py","fund_ledger.py","fund_live.py","AGENTS.md","STRATEGY_FUND_HARK.md") + $newWar) {
    $d = Join-Path $WAR $f; Copy-Item (Join-Path "$N\war" $f) $d -Force; "applied WAR\$f " + (Sha $d) }
  foreach ($f in $webFiles) { $d = Join-Path $WEB $f; Copy-Item (Join-Path "$N\web" (Split-Path $f -Leaf)) $d -Force; "applied WEB\$f " + (Sha $d) }
  "APPLY DONE"
}
