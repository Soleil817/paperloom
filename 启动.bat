@echo off
chcp 65001 >nul
setlocal enabledelayedexpansion

REM ====== 脚本所在目录（paperloom 根目录）======
set "ROOT=%~dp0"
if "%ROOT:~-1%"=="\" set "ROOT=%ROOT:~0,-1%"

REM ====== 自动查找 Trae 自带的最新 Node（排除点开头的临时安装目录）======
set "NODE_ROOT=C:\Users\szh81\.trae-cn\binaries\node\versions"
set "NODE_DIR="
for /f "delims=" %%i in ('dir /b /ad /on "%NODE_ROOT%" 2^>nul ^| findstr /v "^\."') do set "NODE_DIR=%NODE_ROOT%\%%i"

if not defined NODE_DIR (
    echo [错误] 没找到 Trae 自带的 Node，请检查：%NODE_ROOT%
    pause
    exit /b 1
)
if not exist "%NODE_DIR%\npm.cmd" (
    echo [错误] 在 %NODE_DIR% 下没找到 npm.cmd
    pause
    exit /b 1
)

echo ========================================
echo   PaperLoom 一键启动
echo   前端: http://localhost:3000
echo   后端: http://127.0.0.1:8000
echo   Node: %NODE_DIR%
echo ========================================
echo.

REM ====== 端口已被占用则跳过，避免重复启动 ======
set "NEED_OPEN=1"

netstat -ano | findstr ":8000" | findstr "LISTENING" >nul
if %errorlevel%==0 (
    echo [后端] 端口 8000 已在运行，跳过启动
) else (
    echo [后端] 启动中...
    start "PaperLoom-后端" cmd /k "cd /d "%ROOT%\backend" && .venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000"
)

netstat -ano | findstr ":3000" | findstr "LISTENING" >nul
if %errorlevel%==0 (
    echo [前端] 端口 3000 已在运行，跳过启动
) else (
    echo [前端] 启动中...
    start "PaperLoom-前端" cmd /k "cd /d "%ROOT%\frontend" && set PATH=%NODE_DIR%;%%PATH%% && call "%NODE_DIR%\npm.cmd" run dev"
    set "NEED_WAIT=1"
)

echo.
echo 等待服务就绪（前端首次编译约需 10-15 秒）...
if defined NEED_WAIT (
    timeout /t 12 /nobreak >nul
) else (
    timeout /t 3 /nobreak >nul
)

echo.
echo 正在打开浏览器...
start http://localhost:3000

echo.
echo ========================================
echo  启动完成。保持弹出的两个黑窗口开着即可。
echo  关闭那两个窗口 = 停止服务。
echo  若页面还没出来，稍等几秒刷新一下。
echo ========================================
pause
