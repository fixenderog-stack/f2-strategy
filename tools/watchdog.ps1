# Scheduled Claude watchdog: verify the weekend pipeline, investigate + fix
# autonomously when broken. See tools\watchdog_prompt.md for the contract.
$deadline = Get-Date "2026-07-09 12:00"
if ((Get-Date) -gt $deadline) { exit 0 }

$root = "C:\Users\gaspa\f2-strategy"
New-Item -ItemType Directory -Force -Path "$root\logs" | Out-Null
Set-Location $root

Add-Content "$root\logs\watchdog_claude.log" "`n===== watchdog run $(Get-Date -Format s) ====="
$prompt = Get-Content "$root\tools\watchdog_prompt.md" -Raw
claude -p $prompt --dangerously-skip-permissions *>> "$root\logs\watchdog_claude.log"
Add-Content "$root\logs\watchdog_claude.log" "===== end $(Get-Date -Format s) (rc=$LASTEXITCODE) ====="
