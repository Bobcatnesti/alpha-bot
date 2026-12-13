# Watchdog for Windows: restarts the bot if it exits, with backoff.
# Run via Task Scheduler: powershell -ExecutionPolicy Bypass -File watch-alpha-bot.ps1
# Or just run it in a terminal and leave it open.
$ErrorActionPreference = "Continue"
Set-Location $PSScriptRoot\..

$delay = 5
while ($true) {
    Write-Host "[watchdog] starting alpha-bot at $(Get-Date -Format o)"
    uv run alpha-bot
    $code = $LASTEXITCODE
    Write-Host "[watchdog] alpha-bot exited rc=$code; restarting in ${delay}s (Ctrl+C to stop)"
    Start-Sleep -Seconds $delay
    $delay = [Math]::Min($delay * 2, 300)
}
