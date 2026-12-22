# Your Way — watchdog for running the working bot from this computer (Task Scheduler runs it every 5 minutes and at logon).
# Keeps exactly one bot (run_product.py on 8780), its Cloudflare quick tunnel and the no-sleep holder alive.
# A restarted quick tunnel gets a new address: then public_url in config.json is updated and the bot restarted,
# so the bot's «Открыть приложение» button follows the new address. Nothing else in config.json is touched.
# Log: data\run\watchdog.log

$ErrorActionPreference = 'Stop'
$App = 'C:\Users\Admin\Desktop\YourWay-App'
$Rel = Join-Path $App 'release'  # code of the working version; publish-release.ps1 fills it. The project folder is for development.
$Run = Join-Path $App 'data\run'
$Py = 'C:\Users\Admin\Desktop\Фитнес-проект\.venv\Scripts\python.exe'
$Cf = 'C:\Program Files (x86)\cloudflared\cloudflared.exe'
$TunnelLog = Join-Path $Run 'tunnel-prod.log'
$Log = Join-Path $Run 'watchdog.log'
New-Item -ItemType Directory -Force $Run | Out-Null

function Write-Log($msg) { Add-Content -Path $Log -Value ("{0:yyyy-MM-dd HH:mm:ss}  {1}" -f (Get-Date), $msg) -Encoding utf8 }
function Get-Running($pattern) { @(Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like $pattern }) }
# Started through WMI so the processes do not belong to this task and survive when it ends.
function Start-Hidden($cmd, $dir) {
    $si = New-CimInstance -ClassName Win32_ProcessStartup -ClientOnly -Property @{ShowWindow = [uint16]0}
    $spec = @{CommandLine = $cmd; ProcessStartupInformation = $si}
    if ($dir) { $spec.CurrentDirectory = $dir }
    (Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments $spec).ProcessId
}
function Get-TunnelUrl {
    if (-not (Test-Path $TunnelLog)) { return $null }
    $m = Select-String -Path $TunnelLog -Pattern 'https://[a-z0-9-]+\.trycloudflare\.com' | Select-Object -Last 1
    if ($m) { $m.Matches[0].Value } else { $null }
}

try {
    # Prevent two watchdogs from acting at once.
    $mutex = New-Object System.Threading.Mutex($false, 'Global\YourWayWatchdog')
    if (-not $mutex.WaitOne(0)) { exit 0 }

    if (-not (Test-Path (Join-Path $Rel 'run_product.py'))) { Write-Log 'release folder is empty: run publish-release.ps1'; exit 0 }
    $restartBot = $false

    # 1. Tunnel
    $tunnel = Get-Running '*cloudflared*127.0.0.1:8780*'
    if ($tunnel.Count -eq 0) {
        Remove-Item $TunnelLog -ErrorAction SilentlyContinue
        $tunnelPid = Start-Hidden ('"' + $Cf + '" tunnel --no-autoupdate --logfile "' + $TunnelLog + '" --url http://127.0.0.1:8780') $null
        for ($i = 0; $i -lt 60 -and -not (Get-TunnelUrl); $i++) { Start-Sleep 1 }
        Write-Log "tunnel started (pid $tunnelPid): $(Get-TunnelUrl)"
    }
    $url = Get-TunnelUrl
    if (-not $url) { Write-Log 'tunnel address not found yet; will retry'; exit 0 }

    # 2. Bot address must match the tunnel
    $current = & $Py -I -c "import json;print(json.load(open(r'$App\config.json',encoding='utf-8')).get('public_url',''))"
    if ($current.Trim() -ne $url) {
        & $Py -I -c "import json,pathlib;p=pathlib.Path(r'$App\config.json');c=json.loads(p.read_text(encoding='utf-8'));c['public_url']='$url';p.write_text(json.dumps(c,ensure_ascii=False,indent=2),encoding='utf-8')"
        Write-Log "public_url: $($current.Trim()) -> $url"
        $restartBot = $true
    }

    # 3. Bot: exactly one instance
    $bot = Get-Running '*run_product.py*'
    if ($restartBot -and $bot.Count) {
        $bot | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
        Start-Sleep 3; $bot = @()
        Write-Log 'bot stopped to pick up the new address'
    }
    if ($bot.Count -eq 0) {
        $botPid = Start-Hidden ('cmd.exe /c "set PYTHONIOENCODING=utf-8&& set PYTHONUNBUFFERED=1&& set YOURWAY_HOME=' + $App + '&& "' + $Py + '" run_product.py > "' + (Join-Path $Run 'prod.log') + '" 2>&1"') $Rel
        Write-Log "bot started (pid $botPid)"
    }

    # 4. Public demo for clients (isolated workspaces, examples): its own tunnel on 8784; the server must be started
    #    with the tunnel's address, so a new address restarts it. The current link is written to demo-link.txt.
    $DemoLog = Join-Path $Run 'tunnel-demo.log'
    if ((Get-Running '*cloudflared*127.0.0.1:8784*').Count -eq 0) {
        Remove-Item $DemoLog -ErrorAction SilentlyContinue
        Start-Hidden ('"' + $Cf + '" tunnel --no-autoupdate --logfile "' + $DemoLog + '" --url http://127.0.0.1:8784') $null | Out-Null
        for ($i = 0; $i -lt 60 -and -not ((Test-Path $DemoLog) -and (Select-String -Path $DemoLog -Pattern 'trycloudflare\.com')); $i++) { Start-Sleep 1 }
    }
    $dm = if (Test-Path $DemoLog) { Select-String -Path $DemoLog -Pattern 'https://[a-z0-9-]+\.trycloudflare\.com' | Select-Object -Last 1 } else { $null }
    if ($dm) {
        $demoUrl = $dm.Matches[0].Value
        $demo = Get-Running '*server.py*--port 8784*'
        if ($demo.Count -and -not ($demo | Where-Object { $_.CommandLine -like "*$demoUrl*" })) {
            $demo | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }; Start-Sleep 2; $demo = @()
        }
        if ($demo.Count -eq 0) {
            Start-Hidden ('cmd.exe /c "set YOURWAY_HOME=' + $App + '&& "' + $Py + '" server.py --public-demo-url ' + $demoUrl + ' --port 8784 > "' + (Join-Path $Run 'demo.log') + '" 2>&1"') $Rel | Out-Null
            Set-Content -Path (Join-Path $Run 'demo-link.txt') -Value "$demoUrl`r`nДемо для клиентов; адрес обновляет yourway-watchdog.ps1" -Encoding utf8
            Write-Log "demo started: $demoUrl"
        }
    }

    # 5. Keep the computer from idle sleep while the bot runs
    if ((Get-Running '*keep-awake.ps1*').Count -eq 0) {
        Start-Hidden ('powershell.exe -NoProfile -ExecutionPolicy Bypass -File "' + (Join-Path $Run 'keep-awake.ps1') + '"') $null | Out-Null
        Write-Log 'keep-awake started'
    }
}
catch { Write-Log ("error: " + $_.Exception.Message) }
finally { if ($mutex) { try { $mutex.ReleaseMutex() } catch {} } }
