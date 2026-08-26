@echo off
chcp 65001 > nul
title AirLink Desktop Pro
cd /d "%~dp0"
echo =======================================================
echo   🚀 正在启动 AirLink Desktop Pro (原生多窗口协同客户端)
echo =======================================================

python main.py
if %errorlevel% neq 0 (
    echo [AirLink] 运行出错或已退出，按任意键关闭窗口...
    pause > nul
)
