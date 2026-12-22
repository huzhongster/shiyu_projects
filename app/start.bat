@echo off
REM SkillHub 一键启动（Windows）
setlocal
set PY=C:\Users\74755\.workbuddy\binaries\python\envs\skillhub\Scripts\python.exe
cd /d "%~dp0backend"

if not exist ".env" (
  echo [1/3] 生成 .env 与随机密钥...
  copy /y .env.example .env >nul
  "%PY%" -c "import secrets,pathlib;p=pathlib.Path('.env');t=p.read_text(encoding='utf-8');p.write_text(t.replace('change-me-in-production-please-use-openssl-rand-hex-32',secrets.token_hex(32)),encoding='utf-8')"
) else (
  echo [1/3] 复用已有 .env
)

echo [2/3] 执行数据库迁移...
"%PY%" -m app.migrate
if errorlevel 1 goto :fail

echo [3/3] 启动服务 http://127.0.0.1:8090
"%PY%" -m uvicorn app.main:app --host 127.0.0.1 --port 8090 --log-level info
goto :eof

:fail
echo 迁移失败，已中止。
pause
