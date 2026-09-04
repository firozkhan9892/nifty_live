$botPath = "E:\New folder\AI agency tool kit\New folder\live_nifty_bot"
$logDir = $botPath
Set-Location -LiteralPath $logDir
while ($true) {
    try {
        $timestamp = Get-Date -Format "yyyy-MM-dd HH:mm:ss"
        Write-Output "[$timestamp] Starting alpha telegram-bot (paper)..." | Out-File -LiteralPath "$logDir\telegram_bot.log" -Encoding utf8 -Append
        & ".venv\Scripts\python.exe" -m alpha telegram-bot --mode paper 1>> "$logDir\telegram_bot.log" 2>> "$logDir\telegram_bot_err.log"
    } catch {
        $timestamp = Get-Date -Format "yyyy-MM-dd HH:mm:ss"
        Write-Output "[$timestamp] Bot crashed: $_" | Out-File -LiteralPath "$logDir\telegram_bot_err.log" -Encoding utf8 -Append
        Start-Sleep -Seconds 10
    }
    $timestamp = Get-Date -Format "yyyy-MM-dd HH:mm:ss"
    Write-Output "[$timestamp] Bot exited, restarting in 5s..." | Out-File -LiteralPath "$logDir\telegram_bot.log" -Encoding utf8 -Append
    Start-Sleep -Seconds 5
}