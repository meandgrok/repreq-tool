@echo off
rem REPREQ LAN copy for Pocket REPREQ (/pocket/ on the phone). RQP_POCKET 20261130 (RQP-P).
rem Binds 0.0.0.0:43194 behind the prod\lan.local passphrase gate; server.py refuses without one.
rem Start it by hand or from ROM_DECK rom_restart, never as a Surface child. The desk copy stays run.bat (43193).
setlocal
set REPREQ_HOST=0.0.0.0
set REPREQ_PORT=43194
set "REPREQ_LAN_FILE=%~dp0prod\lan.local"
rem Windows lets a second python bind a port that is already listening, so never start a twin.
netstat -ano -p tcp | findstr /R /C:":%REPREQ_PORT% .*LISTENING" >nul && (
  echo REPREQ LAN: port %REPREQ_PORT% already has a listener, not starting a second one.
  exit /b 0
)
cd /d "%~dp0prod\rqp_sys"
python server.py
