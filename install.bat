@echo off
title Instalasi QR Opener
if not exist "%~dp0qro_setup.ps1" (echo File qro_setup.ps1 tidak ditemukan di folder ini. & pause & exit /b 1)
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0qro_setup.ps1" -Action Install -SourceDir "%~dp0." & exit /b
