@echo off
REM PaperLoom 前端一键启动（Windows）
cd /d "%~dp0frontend"
if not exist "node_modules" (
  echo [1/2] 安装前端依赖...
  npm install
  if errorlevel 1 (
    echo 依赖安装失败，可尝试：npm install --registry=https://registry.npmmirror.com
    pause
    exit /b 1
  )
)
if not exist ".env.local" (
  echo NEXT_PUBLIC_API_BASE=http://localhost:8000> .env.local
)
echo [2/2] 启动前端 http://localhost:3000
npm run dev
pause
