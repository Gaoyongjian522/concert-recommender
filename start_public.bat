@echo off
chcp 65001 >nul
title 公网分享 · 演唱会门票个性化推荐系统
cd /d "%~dp0"

REM ============================================================
REM 一键把本站发到公网：别人在异地、用自己的网络也能打开。
REM
REM 原理：前端打一份生产包 → 后端 8000 端口同时提供页面与接口
REM      → cpolar 隧道把 8000 映射成 https://xxx.cpolar.cn
REM 只需要一条隧道，页面/接口/海报全部同源，不存在跨域问题。
REM
REM 注意：cpolar 免费版地址每次启动都会变；本窗口不能关，
REM      关掉或电脑睡眠，别人就打不开了。
REM ============================================================

set "PY=python"
where python >nul 2>nul || set "PY=%USERPROFILE%\.workbuddy\binaries\python\versions\3.13.12\python.exe"

REM 1) 重新打包前端（约 6 秒）。改过代码必须重打，否则分享出去的是旧页面。
echo [1/3] 正在打包前端...
pushd frontend
call npm run build:web
if errorlevel 1 (
  echo [错误] 前端打包失败，请检查上面的报错信息。
  popd
  pause
  exit /b 1
)
popd

REM 2) 后端：8000 端口同时提供页面 / 接口 / 海报
echo [2/3] 启动后端 http://localhost:8000 ...
start "backend" cmd /k "cd /d %~dp0backend && %PY% -m uvicorn app.main:app --host 0.0.0.0 --port 8000"
timeout /t 5 /nobreak >nul

REM 3) 公网隧道
echo [3/3] 开启公网隧道，等下面出现 Tunnel established at 那一行
echo       形如 https://xxxx.r6.cpolar.cn 就是可以发给别人的地址
echo.
"%USERPROFILE%\cpolar\cpolar.exe" http 8000 --region cn

echo.
echo 隧道已断开。若只是临时关掉，重开本脚本即可（地址会变）。
pause
