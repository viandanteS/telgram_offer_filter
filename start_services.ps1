$rootDir = $PSScriptRoot

Write-Host "Avvio dei microservizi Telegram..." -ForegroundColor Cyan

# 1. Deadline Checker
Write-Host "-> Avvio Deadline Checker..." -ForegroundColor Yellow
Start-Process powershell -ArgumentList "-NoExit", "-Command", "cd `"$rootDir\deadline-checker`"; & `"$rootDir\.venv\Scripts\Activate.ps1`"; python main.py"

# 2. Telegram Message Handler
Write-Host "-> Avvio Telegram Message Handler..." -ForegroundColor Yellow
Start-Process powershell -ArgumentList "-NoExit", "-Command", "cd `"$rootDir\telegram-message-handler`"; & `"$rootDir\.venv\Scripts\Activate.ps1`"; python main.py"

# 3. Zalando Scraper
Write-Host "-> Avvio Zalando Scraper..." -ForegroundColor Yellow
Start-Process powershell -ArgumentList "-NoExit", "-Command", "cd `"$rootDir\zalando-scraper`"; & `"$rootDir\.venv\Scripts\Activate.ps1`"; python main.py"

Write-Host "Tutti i microservizi sono stati avviati in finestre separate! (Puoi chiudere questa finestra se vuoi)" -ForegroundColor Green
