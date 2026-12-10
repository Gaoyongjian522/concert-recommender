@echo off
REM 内网穿透：把本地前端(5173)映射为公网地址，异地/不同网络的设备也能打开
REM 注意：免费版地址每次启动都会变，启动后看本窗口输出的 "Tunnel established at" 那行，把新链接发给人
title cpolar 公网隧道
"%USERPROFILE%\cpolar\cpolar.exe" http 5173 --region cn
pause
