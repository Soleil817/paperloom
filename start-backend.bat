@echo off
REM PaperLoom 后端一键启动（Windows）
cd /d "%~dp0backend"
if not exist ".venv\Scripts\python.exe" (
  echo [1/3] 创建虚拟环境...
  python -m venv .venv
  if errorlevel 1 (
    echo 创建虚拟环境失败，请确认已安装 Python 3.11+
    pause
    exit /b 1
  )
  echo [2/3] 安装依赖...
  .venv\Scripts\python.exe -m pip install -r requirements.txt
)
if not exist ".env" (
  copy .env.example .env >nul
  echo 已生成 .env，如需大模型能力请填入 LLM_API_KEY（留空则为离线抽取模式）
)
echo [3/3] 启动后端 http://localhost:8000/docs
.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
pause
