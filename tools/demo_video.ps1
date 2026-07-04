# One-shot post-race job: build the Campos demo video (Sun 2026-07-05 16:30).
$root = "C:\Users\gaspa\f2-strategy"
Set-Location $root
New-Item -ItemType Directory -Force -Path "$root\logs" | Out-Null
Add-Content "$root\logs\demo_video.log" "===== demo-video run $(Get-Date -Format s) ====="
claude -p 'Read the file tools\demo_video_prompt.md in the current directory and execute that job exactly.' --model sonnet --dangerously-skip-permissions *>> "$root\logs\demo_video.log"
Add-Content "$root\logs\demo_video.log" "===== end $(Get-Date -Format s) (rc=$LASTEXITCODE) ====="
