$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..\backend")
if (-not (Test-Path ".venv\Scripts\python.exe")) {
    throw "Virtual environment not found. Create it with: python -m venv backend\.venv"
}
& .\.venv\Scripts\python.exe -m alembic upgrade head
& .\.venv\Scripts\python.exe -m app.db.seed
# Avoid --reload on Windows to prevent orphaned multiprocessing.spawn workers holding port 8000.
& .\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
