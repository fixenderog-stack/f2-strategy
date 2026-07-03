# Deterministic self-retry layer (no AI): verify pipeline invariants, retry the
# standard remedies, log red/green to logs\health_report.log. Runs 2-hourly.
$deadline = Get-Date "2026-07-09 12:00"
if ((Get-Date) -gt $deadline) { exit 0 }

$root = "C:\Users\gaspa\f2-strategy"
$rep = "$root\logs\health_report.log"
New-Item -ItemType Directory -Force -Path "$root\logs" | Out-Null
function Note($s) { Add-Content $rep "$(Get-Date -Format s) $s" }

# 1) recorders alive (remedy: run the ensure task)
$need = @()
foreach ($s in @("F2", "F3")) {
    $p = Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
        Where-Object { $_.CommandLine -like "*f2strat*record*--series $s*" }
    if (-not $p) { $need += $s }
}
if ($need.Count -gt 0) {
    schtasks /run /tn "F2Strat Recorders" | Out-Null
    Start-Sleep -Seconds 15
    $still = @()
    foreach ($s in $need) {
        $p = Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
            Where-Object { $_.CommandLine -like "*f2strat*record*--series $s*" }
        if (-not $p) { $still += $s }
    }
    if ($still.Count -gt 0) { Note "BROKEN recorders: $($still -join ',') did not restart" }
    else { Note "FIXED recorders restarted: $($need -join ',')" }
} else { Note "OK recorders" }

# 2) newest recording readable and non-empty (read content: NTFS size lies for open files)
$rec = Get-ChildItem "$root\data\recordings\F2_*.jsonl" -ErrorAction SilentlyContinue |
    Sort-Object LastWriteTime -Descending | Select-Object -First 1
if ($rec) {
    $n = (Get-Content $rec.FullName -TotalCount 3 | Measure-Object -Line).Lines
    if ($n -ge 1) { Note "OK recording $($rec.Name)" } else { Note "BROKEN recording $($rec.Name) unreadable/empty" }
} else { Note "BROKEN no F2 recording files" }

# 3) auto_update last run completed (remedy: rerun once)
$log = "$root\logs\auto_update.log"
$tail = if (Test-Path $log) { Get-Content $log -Tail 25 } else { @() }
$lastComplete = $tail | Where-Object { $_ -match "run complete" } | Select-Object -Last 1
$fails = $tail | Where-Object { $_ -match "FAIL rc=" }
if ($fails -or -not $lastComplete) {
    Note "RETRY auto_update (fails=$($fails.Count))"
    powershell -NoProfile -ExecutionPolicy Bypass -File "$root\tools\auto_update.ps1"
    $t2 = Get-Content $log -Tail 6
    if ($t2 -match "run complete") { Note "FIXED auto_update rerun completed" }
    else { Note "BROKEN auto_update rerun did not complete" }
} else { Note "OK auto_update" }

# 4) site up (remedy: redeploy once)
try {
    $r = Invoke-WebRequest -Uri "https://f2strat.vercel.app" -UseBasicParsing -TimeoutSec 30
    if ($r.StatusCode -eq 200) { Note "OK site" } else { Note "BROKEN site HTTP $($r.StatusCode)" }
} catch {
    Note "RETRY site deploy (unreachable)"
    Set-Location "$root\site"
    cmd /c "vercel deploy --prod --yes" | Out-Null
    Note "site redeploy attempted rc=$LASTEXITCODE"
}

# 5) SESSION-WINDOW liveness: during a live session, the series' newest
# recording must show fresh datafeed frames (keepalives are not enough —
# a connection can silently lose its subscription; bit us in F2 FP Silverstone).
# Windows in LOCAL (Madrid) time, +grace; quali/races Fri 03 - Sun 05 Jul 2026.
$windows = @(
    @{s="F3"; from="2026-07-03 14:55"; to="2026-07-03 15:45"},
    @{s="F2"; from="2026-07-03 15:50"; to="2026-07-03 16:40"},
    @{s="F3"; from="2026-07-04 10:30"; to="2026-07-04 11:30"},
    @{s="F2"; from="2026-07-04 14:40"; to="2026-07-04 15:45"},
    @{s="F3"; from="2026-07-05 09:20"; to="2026-07-05 10:20"},
    @{s="F2"; from="2026-07-05 12:10"; to="2026-07-05 13:30"}
)
$now = Get-Date
foreach ($w in $windows) {
    if ($now -lt (Get-Date $w.from) -or $now -gt (Get-Date $w.to)) { continue }
    $rec = Get-ChildItem "$root\data\recordings\$($w.s)_*.jsonl" |
        Sort-Object LastWriteTime -Descending | Select-Object -First 1
    $fresh = $false
    if ($rec) {
        $tail = Get-Content $rec.FullName -Tail 400 | Where-Object { $_ -match '"datafeed"' } | Select-Object -Last 1
        if ($tail -match '"ts":([0-9]+)') {
            $age = [double]$now.ToUniversalTime().Subtract([datetime]'1970-01-01').TotalSeconds - [double]$Matches[1]
            if ($age -lt 600) { $fresh = $true }
        }
    }
    if ($fresh) { Note "OK session-live $($w.s)" }
    else {
        Note "RETRY session-live $($w.s): no fresh datafeed in window - bouncing recorder"
        Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
            Where-Object { $_.CommandLine -like "*f2strat*record*--series $($w.s)*" } |
            ForEach-Object { Stop-Process -Id $_.ProcessId -Force -Confirm:$false }
        Start-Sleep -Seconds 5
        schtasks /run /tn "F2Strat Recorders" | Out-Null
        Note "recorder $($w.s) bounced"
    }
}
