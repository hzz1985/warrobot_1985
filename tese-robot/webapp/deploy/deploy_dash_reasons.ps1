$ErrorActionPreference = "Stop"
$WEB = "C:\Users\Administrator\Desktop\DeepSeek DeskTop\TeseRobot\webapp"
$NEW = "C:\Users\Administrator\hark_diag\dash_reasons\new"
$stamp = Get-Date -Format "yyyyMMdd_HHmm"
$B = "C:\Users\Administrator\Desktop\DeepSeek DeskTop\WarRobot\backups\pre_dash_reasons_$stamp"
# precondition: live files are exactly the ones the change was built on
$want = @{ "app.py"="F28E038C9F2F32E7"; "templates\index.html"="108A3DF204DC0DD9"; "templates\_dashboard_js.html"="F6C8BC0401F4F829" }
foreach ($k in $want.Keys) { $h=(Get-FileHash (Join-Path $WEB $k) -Algorithm SHA256).Hash.Substring(0,16); if ($h -ne $want[$k]) { throw "live $k changed ($h), abort" } }
New-Item -ItemType Directory -Force "$B\webapp\templates" | Out-Null
Copy-Item "$WEB\app.py" "$B\webapp\app.py"
Copy-Item "$WEB\templates\index.html" "$B\webapp\templates\index.html"
Copy-Item "$WEB\templates\_dashboard_js.html" "$B\webapp\templates\_dashboard_js.html"
Copy-Item "$NEW\rollback.ps1" "$B\rollback.ps1"
New-Item -ItemType Directory -Force "$B\new" | Out-Null
Copy-Item "$NEW\*" "$B\new\" -Exclude rollback.ps1
"backup $B"
# pm2 save first
$pm2 = (Get-Command pm2 -ErrorAction SilentlyContinue).Source; if (-not $pm2) { $pm2 = "$env:APPDATA\npm\pm2.cmd" }
& $pm2 save 2>&1 | Select-Object -Last 2
# install
Copy-Item "$NEW\f3_reasons.py" "$WEB\f3_reasons.py" -Force
Copy-Item "$NEW\app.py" "$WEB\app.py" -Force
Copy-Item "$NEW\index.html" "$WEB\templates\index.html" -Force
Copy-Item "$NEW\_dashboard_js.html" "$WEB\templates\_dashboard_js.html" -Force
Copy-Item "$NEW\_why_panel.html" "$WEB\templates\_why_panel.html" -Force
# restart ONLY tse-web's app.py children (web_supervisor respawns them)
$kids = Get-CimInstance Win32_Process -Filter "Name='python.exe'" | Where-Object { $_.CommandLine -like "*TeseRobot\webapp\app.py*" }
"killing " + ($kids | ForEach-Object { $_.ProcessId }) -join ","
$kids | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
Start-Sleep -Seconds 12
foreach ($port in 5077, 5000) {
  try { "$port health " + (Invoke-WebRequest -UseBasicParsing "http://127.0.0.1:$port/health" -TimeoutSec 60).StatusCode } catch { "$port health FAIL: $_" }
}
