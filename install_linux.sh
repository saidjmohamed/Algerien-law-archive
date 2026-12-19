#!/usr/bin/env bash
# تثبيت منظم أرشيف مكاتب المحاماة على Linux Mint / Ubuntu
set -e
cd "$(dirname "$0")"
python3 -m venv .venv
.venv/bin/pip install --upgrade pip
.venv/bin/pip install -r requirements.txt
echo "تم التثبيت. التشغيل: .venv/bin/python app.py"
