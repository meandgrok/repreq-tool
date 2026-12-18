@echo off
rem REPREQ desk copy on 127.0.0.1:43193. bb.rqp
rem Start it by hand, from Startup, or from ROM_DECK rom_restart. Never as a Surface child. The phone LAN copy stays run-lan.bat (43194).
setlocal
set REPREQ_PORT=43193
rem Windows lets a second python bind a port that is already listening, so never start a twin.
netstat -ano -p tcp | findstr /R /C:":%REPREQ_PORT% .*LISTENING" >nul && (
  echo REPREQ desk: port %REPREQ_PORT% already has a listener, not starting a second one.
  exit /b 0
)
cd /d "%~dp0prod"
python run-in-deck-host.py
