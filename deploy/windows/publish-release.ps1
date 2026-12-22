# Your Way — put a tested version on the working bot of this computer.
#   powershell -ExecutionPolicy Bypass -File deploy\windows\publish-release.ps1 [-Source <folder with the code>]
# The bot runs from <project>\release, never from the folder where the code is being edited.
# config.json and data\ stay in the project folder (YOURWAY_HOME) and are not touched, except for a database copy.
# Steps: copy the code -> back up the database -> swap release -> restart -> check; if the bot does not answer, the previous
# release is returned. The previous one stays in release.prev.
param([string]$Source = '')
$ErrorActionPreference = 'Stop'
$App = 'C:\Users\Admin\Desktop\YourWay-App'
if (-not $Source) { $Source = $App }
$Py = 'C:\Users\Admin\Desktop\Фитнес-проект\.venv\Scripts\python.exe'
$Rel = Join-Path $App 'release'; $New = "$Rel.new"; $Prev = "$Rel.prev"
$Watchdog = Join-Path $App 'deploy\windows\yourway-watchdog.ps1'

function Stop-App {
    Get-CimInstance Win32_Process | Where-Object { $_.Name -in 'python.exe', 'cmd.exe' -and
        ($_.CommandLine -like '*run_product.py*' -or $_.CommandLine -like '*server.py*--port 8784*') } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    for ($i = 0; $i -lt 20 -and (Get-NetTCPConnection -State Listen -LocalPort 8780, 8784 -ErrorAction SilentlyContinue); $i++) { Start-Sleep 1 }
}
function Test-App {
    for ($i = 0; $i -lt 40; $i++) {
        try { if ((Invoke-WebRequest 'http://127.0.0.1:8780/' -UseBasicParsing -TimeoutSec 5).StatusCode -eq 200) { return $true } } catch {}
        Start-Sleep 1
    }
    return $false
}
function Start-App { & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $Watchdog }

# 1. Code only: no config.json, data, tests or QA scripts
if (Test-Path $New) { Remove-Item $New -Recurse -Force }
New-Item -ItemType Directory $New | Out-Null
Get-ChildItem $Source -Filter *.py -File | Where-Object { $_.Name -notmatch '^(test_|qa_)' } | Copy-Item -Destination $New
Copy-Item (Join-Path $Source 'web'), (Join-Path $Source 'demo-assets') -Destination $New -Recurse
Copy-Item (Join-Path $Source 'requirements.txt'), (Join-Path $Source 'config.example.json') -Destination $New
$env:PYTHONDONTWRITEBYTECODE = '1'
& $Py -c "import sys;sys.path.insert(0,sys.argv[1]);import server,bot,run_product,restore,launch_check" $New
if ($LASTEXITCODE) { throw 'Новый код не загружается; рабочий бот не тронут' }

# The watchdog must not start anything in the middle of the swap
$mutex = New-Object System.Threading.Mutex($false, 'Global\YourWayWatchdog')
if (-not $mutex.WaitOne(180000)) { throw 'Автозапуск занят, повторите через минуту' }
try {
    # 2. Database copy (safe while the bot is running)
    $copy = Join-Path $App ("data\backups\before-release-{0:yyyyMMdd-HHmmss}.sqlite3" -f (Get-Date))
    & $Py -I -c "import sqlite3,sys;s=sqlite3.connect(sys.argv[1]);d=sqlite3.connect(sys.argv[2]);s.backup(d);d.execute('PRAGMA journal_mode=DELETE');ok=d.execute('PRAGMA integrity_check').fetchone()[0];sys.exit(ok!='ok')" (Join-Path $App 'data\fitness.sqlite3') $copy
    if ($LASTEXITCODE) { throw 'Копия базы не удалась; рабочий бот не тронут' }
    Write-Output "Копия базы: $copy"
    # 3. Swap
    Stop-App
    if (Test-Path $Prev) { Remove-Item $Prev -Recurse -Force }
    if (Test-Path $Rel) { Rename-Item $Rel $Prev }
    Rename-Item $New $Rel
}
finally { $mutex.ReleaseMutex(); $mutex.Dispose() }

# 4. Start and check
Start-App
if (Test-App) { Write-Output 'Готово: бот работает на новой версии'; exit 0 }
Write-Output 'Бот не отвечает на новой версии'
if (Test-Path $Prev) {
    Stop-App
    if (Test-Path "$Rel.failed") { Remove-Item "$Rel.failed" -Recurse -Force }
    Rename-Item $Rel "$Rel.failed"; Rename-Item $Prev $Rel
    Start-App
    if (Test-App) { Write-Output 'Возвращена прежняя версия' } else { Write-Output 'Прежняя версия тоже не отвечает, см. data\run\prod.log' }
}
exit 1
