$botPath = "E:\New folder\AI agency tool kit\nifty-predictor\bot_live.py"
$logDir = "E:\New folder\AI agency tool kit\nifty-predictor"
Set-Location -LiteralPath $logDir
while ($true) {
    try {
        $timestamp = Get-Date -Format "yyyy-MM-dd HH:mm:ss"
        Write-Output "[$timestamp] Starting bot_live.py ..." | Out-File -LiteralPath "$logDir\bot_live.log" -Encoding utf8 -Append
        python bot_live.py 1>> "$logDir\bot_live.log" 2>> "$logDir\bot_live_err.log"
    } catch {
        $timestamp = Get-Date -Format "yyyy-MM-dd HH:mm:ss"
        Write-Output "[$timestamp] Bot crashed: $_" | Out-File -LiteralPath "$logDir\bot_live_err.log" -Encoding utf8 -Append
        Start-Sleep -Seconds 10
    }
    $timestamp = Get-Date -Format "yyyy-MM-dd HH:mm:ss"
    Write-Output "[$timestamp] Bot exited, restarting in 5s..." | Out-File -LiteralPath "$logDir\bot_live.log" -Encoding utf8 -Append
    Start-Sleep -Seconds 5
}
