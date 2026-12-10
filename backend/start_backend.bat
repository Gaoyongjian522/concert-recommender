@echo off
cd /d %~dp0
python --version
python -m pip install --upgrade pip
python -m pip install -r requirements.txt -i https://pypi.org/simple
if errorlevel 1 (
    echo.
    echo [ERROR] pip install failed. Check your internet connection.
    echo Try manually in the backend folder:
    echo python -m pip install -r requirements.txt -i https://pypi.org/simple
    pause
    exit /b 1
)
if not exist concert_rec.db (
    python -m scripts.init_db
) else (
    echo Database already exists, skip init
)
python -m uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
pause
