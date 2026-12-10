@echo off
start "Backend" cmd /k "cd /d %~dp0backend && call start_backend.bat"
start "Frontend" cmd /k "cd /d %~dp0frontend && npm install && npm run dev"
echo Backend API docs: http://localhost:8000/docs
echo Frontend UI:      http://localhost:5173
echo.
echo === 局域网访问（其他设备打开系统）===
echo 1) 查看本机局域网 IP：在终端执行 ipconfig 找「IPv4 地址」（如 192.168.x.x）
echo 2) 其他设备浏览器打开：http://本机IP:5173   （如 http://192.168.1.20:5173）
echo 3) 后端已绑定 0.0.0.0，前端经 Vite 代理转发 /api，无需额外配置
echo.
echo First run: npm install may take a while, please wait...
pause
