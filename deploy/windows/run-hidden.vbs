' Runs the Your Way watchdog without flashing a console window (used by Task Scheduler).
CreateObject("WScript.Shell").Run "powershell.exe -NoProfile -ExecutionPolicy Bypass -File ""C:\Users\Admin\Desktop\YourWay-App\deploy\windows\yourway-watchdog.ps1""", 0, False
