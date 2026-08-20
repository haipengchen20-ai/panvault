@echo off
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0fake-bdpan.ps1" %*
