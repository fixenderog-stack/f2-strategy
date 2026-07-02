# Self-healing starter for the F2/F3 live-timing recorders (Silverstone week).
# Runs from Task Scheduler every 30 min; starts a hidden recorder per series if
# one is not already running. Disarms itself after the race weekend.

$deadline = Get-Date "2026-07-06 02:00"
if ((Get-Date) -gt $deadline) { exit 0 }

$root = "C:\Users\gaspa\f2-strategy"
New-Item -ItemType Directory -Force -Path "$root\logs" | Out-Null

foreach ($s in @("F2", "F3")) {
    $running = Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
        Where-Object { $_.CommandLine -like "*f2strat*record*--series $s*" }
    if (-not $running) {
        Start-Process -FilePath "python" `
            -ArgumentList "-m", "f2strat", "record", "--series", $s `
            -WorkingDirectory $root -WindowStyle Hidden `
            -RedirectStandardOutput "$root\logs\recorder_$s.out.log" `
            -RedirectStandardError "$root\logs\recorder_$s.err.log"
        Add-Content "$root\logs\ensure.log" "$(Get-Date -Format s) started $s recorder"
    }
}
