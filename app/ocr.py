"""Page rendering + Arabic OCR through the tesseract binary."""
import os
import shutil
import subprocess
import tempfile

from PIL import Image, ImageOps

LANGS = os.environ.get("OCR_LANGS", "ara+eng")
TESS_BIN = os.environ.get("TESSERACT_BIN") or shutil.which("tesseract") or "tesseract"


def tesseract_ok():
    try:
        out = subprocess.run([TESS_BIN, "--list-langs"], capture_output=True, text=True, timeout=20)
        return "ara" in (out.stdout or "")
    except Exception:
        return False


def _prep(path, out_path):
    im = Image.open(path)
    im = ImageOps.exif_transpose(im)
    im = im.convert("L")
    w, h = im.size
    if w < 1400:  # small scans OCR badly; upscale to a sane width
        scale = 1400 / max(w, 1)
        im = im.resize((int(w * scale), int(h * scale)), Image.LANCZOS)
    if max(im.size) > 4200:
        scale = 4200 / max(im.size)
        im = im.resize((int(im.size[0] * scale), int(im.size[1] * scale)), Image.LANCZOS)
    im = ImageOps.autocontrast(im, cutoff=1)
    im.save(out_path, "PNG")
    return out_path


def ocr_image(path, psm=3, timeout=180):
    """OCR one image file, returns text."""
    tmp = tempfile.mkdtemp(prefix="ocr-")
    try:
        prepped = _prep(path, os.path.join(tmp, "p.png"))
        cmd = [TESS_BIN, prepped, "stdout", "-l", LANGS, "--psm", str(psm),
               "-c", "preserve_interword_spaces=1"]
        env = dict(os.environ)
        if os.environ.get("TESSDATA_PREFIX"):
            env["TESSDATA_PREFIX"] = os.environ["TESSDATA_PREFIX"]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=env)
        return (res.stdout or "").strip()
    except subprocess.TimeoutExpired:
        return ""
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def render_pdf_page(doc, index, dpi=200, out_dir=None):
    """Render one PDF page to a PNG path."""
    out_dir = out_dir or tempfile.mkdtemp(prefix="page-")
    page = doc[index]
    pix = page.get_pixmap(dpi=dpi, colorspace=None)
    path = os.path.join(out_dir, f"p{index + 1:05d}.png")
    pix.save(path)
    return path
