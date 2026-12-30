@echo off
rem Windows: double-click to start Simillery. Closing the window stops it.
title Simillery
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0run.ps1" %*
if errorlevel 1 pause
