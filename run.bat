@echo off
setlocal
cd /d "%~dp0"
if "%PORT%"=="" set PORT=8787
where python >nul 2>&1 (
  python server.py --port %PORT%
  goto :eof
)
where py >nul 2>&1 (
  py -3 server.py --port %PORT%
  goto :eof
)
where node >nul 2>&1 (
  node server.js --port %PORT%
  goto :eof
)
echo Need Python 3 or Node 18+ to run the PDragonLabs Trading Desk.
exit /b 1
