@echo off
rem Start the reader. Double-click this, or pin it to the taskbar.
rem   run.cmd          -> 127.0.0.1 only, nothing on the network can see it
rem   run.cmd --lan    -> also reachable from the phone over wifi (needs a passcode set)
cd /d "%~dp0"
python -m reader.server %*
echo.
echo The reader has stopped.
pause
