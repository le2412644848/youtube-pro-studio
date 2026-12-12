@echo off
cd /d "%~dp0"
if "%1"=="hide" goto start
start "" mshta vbscript:createobject("wscript.shell").run("""%~f0"" hide",0)(window.close)&exit
:start
cd /d "%~dp0"
start "" pythonw yt_gui.py
exit
