@echo off
chcp 65001 >nul
REM ============================================================
REM  بناء النسخة التنفيذية Windows — منظّم أرشيف مكتب المحاماة
REM  المتطلبات: Python 3.10+ مثبّت ومضاف إلى PATH
REM  النتيجة: dist\ArchiveOrganizer.exe (ملف واحد، بلا تثبيت)
REM  يشمل Waraqa OCR المحلي (نماذجه تُنزَّل أول تشغيل مرة واحدة
REM  ~224MB ثم يعمل دون إنترنت ودون مفاتيح)
REM ============================================================
setlocal
cd /d "%~dp0"

echo [1/4] التحقق من Python...
python --version || (echo لم يُعثر على Python. ثبّته من python.org وفعّل خيار Add to PATH & pause & exit /b 1)

echo [2/4] إنشاء بيئة افتراضية...
if not exist .venv python -m venv .venv
call .venv\Scripts\activate.bat

echo [3/4] تثبيت المتطلبات و PyInstaller...
python -m pip install --upgrade pip
python -m pip install -r requirements.txt pyinstaller

echo [4/4] بناء الملف التنفيذي...
python -m PyInstaller --onefile --windowed --name ArchiveOrganizer --clean --collect-all waraqa --collect-all onnxruntime app.py

echo.
echo تم البناء: dist\ArchiveOrganizer.exe
echo انسخ هذا الملف إلى اللابتوب وشغّله مباشرة دون تثبيت.
pause
endlocal
