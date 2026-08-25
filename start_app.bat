@echo off
chcp 65001 > nul
title AirLink Desktop Pro
cd /d "%~dp0"
echo =======================================================
echo   🚀 正在启动 AirLink Desktop Pro (原生多窗口协同客户端)
echo =======================================================

"C:\Users\czy19\AppData\Local\Programs\Python\Python314\python.exe" main.py
