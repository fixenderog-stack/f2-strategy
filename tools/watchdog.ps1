# Scheduled Claude watchdog: verify the weekend pipeline, investigate + fix
# autonomously when broken. See tools\watchdog_prompt.md for the contract.
$deadline = Get-Date "2026-07-09 12:00"
if ((Get-Date) -gt $deadline) { exit 0 }

$root = "C:\Users\gaspa\f2-strategy"
New-Item -ItemType Directory -Force -Path "$root\logs" | Out-Null
Set-Location $root

Add-Content "$root\logs\watchdog_claude.log" "`n===== watchdog run $(Get-Date -Format s) ====="
# PS 5.1 mangles embedded double-quotes when passing $prompt as a native arg
# (prompt truncated at the first ") - so let claude read the file itself.
$prompt = 'Read the file tools\watchdog_prompt.md in the current directory and follow its instructions exactly.'
claude -p $prompt --model sonnet --dangerously-skip-permissions *>> "$root\logs\watchdog_claude.log"
Add-Content "$root\logs\watchdog_claude.log" "===== end $(Get-Date -Format s) (rc=$LASTEXITCODE) ====="
