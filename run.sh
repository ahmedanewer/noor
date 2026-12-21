#!/usr/bin/env bash
# نور — تشغيل بأمر واحد على لينكس/ماك
set -e
cd "$(dirname "$0")"

PY=python3
command -v $PY >/dev/null || { echo "محتاج Python 3.10+"; exit 1; }

if [ ! -d ".venv" ]; then
  echo "• بنجهّز البيئة لأول مرة…"
  $PY -m venv .venv
fi
. .venv/bin/activate
pip install --quiet --upgrade pip
pip install --quiet -r requirements.txt

# قارئ الصور العربي (Tesseract) — لو مش مثبت
if ! command -v tesseract >/dev/null; then
  echo "! Tesseract غير مثبت. الكتب المصورة مش هتتقرأ."
  echo "  على أوبنتو/دبيان:  sudo apt install tesseract-ocr tesseract-ocr-ara"
  echo "  على ماك:           brew install tesseract tesseract-lang"
fi

# بيانات اللغة العربية لـ Tesseract لو ناقصة
if command -v tesseract >/dev/null; then
  if ! tesseract --list-langs 2>/dev/null | grep -q "^ara$"; then
    mkdir -p tessdata
    [ -f tessdata/ara.traineddata ] || curl -sL -o tessdata/ara.traineddata \
      https://github.com/tesseract-ocr/tessdata_fast/raw/main/ara.traineddata
    cp "$(tesseract --list-langs 2>/dev/null | head -1 >/dev/null; echo /usr/share/tesseract-ocr/*/tessdata/eng.traineddata)" tessdata/ 2>/dev/null || true
    export TESSDATA_PREFIX="$PWD/tessdata"
  fi
fi

export DATA_DIR="$PWD/data"
echo ""
echo "  نور شغال على:  http://localhost:8080"
echo "  (اقفل النافذة دي عشان توقفه)"
echo ""
(sleep 2; (xdg-open http://localhost:8080 || open http://localhost:8080) >/dev/null 2>&1) &
exec uvicorn app.main:app --host 0.0.0.0 --port 8080
