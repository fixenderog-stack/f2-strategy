# Task Scheduler wrapper: run the weekend auto-update, append everything to the log.
$root = "C:\Users\gaspa\f2-strategy"
New-Item -ItemType Directory -Force -Path "$root\logs" | Out-Null
Set-Location $root
python "$root\tools\auto_update.py" *>> "$root\logs\auto_update.log"
