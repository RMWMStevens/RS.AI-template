@echo off
rem Turns the VM on when it is off. ssh runs this before each connection to the VM (`Match ... exec` in .ssh\config), and then
rem tries to connect until the VM answers. setup-vm.ps1 fills in the address and the task, which has the rights to start the VM.
rem curl gives 7 or 28 when nothing answers on the port of ssh.
rem The second task keeps the test devices reachable while the VM is on. There is none without test devices.
"%SystemRoot%\System32\schtasks.exe" /run /tn "{phones}" >nul 2>&1
"%SystemRoot%\System32\curl.exe" -s -o nul --connect-timeout 1 -m 2 http://{address}:22
if %errorlevel%==7 goto start
if %errorlevel%==28 goto start
exit /b 0
:start
"%SystemRoot%\System32\schtasks.exe" /run /tn "{task}" >nul
exit /b 0
