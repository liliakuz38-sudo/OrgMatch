@echo off
chcp 65001 >nul
title Эталон
"%~dp0runtime\python.exe" -I -B "%~dp0app\server.py"
