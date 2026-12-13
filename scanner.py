"""One short-lived local process per document for image conversion and Tesseract."""

from __future__ import annotations

import base64
import io
import json
import math
import os
import subprocess
import sys
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent
MAX_PAGES = 12
MAX_PIXELS = 16_000_000
LIMIT = 10 * 1024 * 1024
BUSY = threading.BoundedSemaphore(1)
BAD = "이미지를 열 수 없습니다. 1,600만 화소 이하의 JPG·PNG 또는 잠기지 않은 PDF를 선택하세요."


class ScanError(ValueError):
    pass


def image_pages(content):
    from PIL import Image, ImageOps

    Image.MAX_IMAGE_PIXELS = MAX_PIXELS
    if content.startswith(b"%PDF-"):
        import pypdfium2 as pdf

        try:
            document = pdf.PdfDocument(content)
        except pdf.PdfiumError:
            raise ScanError(
                "PDF를 열 수 없습니다. 암호 또는 파일 형식을 확인하세요."
            ) from None
        with document:
            if not 1 <= len(document) <= MAX_PAGES:
                raise ScanError(
                    f"PDF 한 파일에 1~{MAX_PAGES}쪽까지 등록할 수 있습니다."
                )
            for n in range(len(document)):
                page = document[n]
                try:
                    size = page.get_size()
                    if not all(math.isfinite(v) and 10 <= v <= 14400 for v in size):
                        raise ScanError("PDF의 페이지 크기를 확인하세요.")
                    scale = min(4, 2200 / min(size), 3100 / max(size))
                    bitmap = page.render(scale=scale)
                    try:
                        item = bitmap.to_pil().convert("RGB")
                    finally:
                        bitmap.close()
                finally:
                    page.close()
                yield item
        return
    with Image.open(io.BytesIO(content), formats=("JPEG", "PNG")) as img:
        if (
            img.width * img.height > MAX_PIXELS
            or max(img.size) > 18000
            or getattr(img, "n_frames", 1) != 1
        ):
            raise ScanError(BAD)
        aligned = ImageOps.exif_transpose(img)
        if aligned.mode in ("LA", "RGBA") or "transparency" in aligned.info:
            rgba = aligned.convert("RGBA")
            prepared = Image.new("RGB", rgba.size, "white")
            prepared.paste(rgba, mask=rgba.getchannel("A"))
        else:
            prepared = aligned.convert("RGB")
    yield prepared


def recognize(image, api, korean):
    from PIL import Image, ImageOps

    from recognition import extract, suggestions

    # OCR works on an enhanced copy. The displayed evidence keeps its colors.
    work = ImageOps.autocontrast(ImageOps.grayscale(image), cutoff=0.1)
    work.thumbnail((2200, 3100))
    if max(work.size) < 1050 and min(work.size) >= 120:
        work = work.resize(tuple(v * 2 for v in work.size), Image.Resampling.LANCZOS)
    best = (-1, "")
    for engine, mode in [(api, 6), (korean, 6), (api, 3), (api, 11)]:
        if engine is None:
            continue
        engine.SetPageSegMode(mode)
        engine.SetImage(work)
        raw = engine.GetUTF8Text().replace("\x00", "")[:40000]
        merchant, day, amount, number = extract(raw)
        score = sum(
            weight
            for weight, v in zip((3, 4, 5, 1), (merchant, day, amount, number))
            if v
        )
        # Preserve warnings in the primary reading rather than selecting a
        # second pass that happens to have skipped the cautionary line.
        if best[0] < 0 and suggestions(raw)["warnings"]:
            best = (score, raw)
            break
        if score > best[0]:
            best = (score, raw)
        if (merchant and day and amount and number) or (
            engine is korean and best[0] >= 12
        ):
            break
    api.Clear()
    if korean:
        korean.Clear()
    return best[1]


def engine(lang):
    if getattr(sys, "frozen", False):
        from native_reader import Reader

        return Reader(
            ROOT / "ocr" / ("reader.exe" if os.name == "nt" else "reader"), lang
        )
    from tesserocr import PyTessBaseAPI

    source = ROOT / ".local-review" / "tessdata"
    return PyTessBaseAPI(path=str(source), lang=lang)


def analyze(content):
    try:
        api = engine("kor+eng")
    except RuntimeError:
        api = None
    try:
        korean = engine("kor") if api else None
    except RuntimeError:
        korean = None
    pages = []
    try:
        for img in image_pages(content):
            raw = ""
            if api:
                try:
                    api.ClearAdaptiveClassifier()
                    if korean:
                        korean.ClearAdaptiveClassifier()
                    raw = recognize(img, api, korean)
                except (RuntimeError, OSError, subprocess.TimeoutExpired):
                    raw = ""
            preview = io.BytesIO()
            img.thumbnail((1800, 2400))
            img.info.clear()
            img.save(preview, format="JPEG", quality=90)
            pages.append(
                {
                    "text": raw,
                    "jpeg": base64.b64encode(preview.getvalue()).decode("ascii"),
                }
            )
    finally:
        if korean:
            korean.End()
        if api:
            api.End()
    return pages


def worker():
    # No user-provided filenames or document text in argv, logs, or stderr.
    try:
        content = sys.stdin.buffer.read(LIMIT + 1)
        if not content or len(content) > LIMIT:
            raise ScanError(
                "파일 크기를 확인하세요. 한 파일에 10MiB까지 등록할 수 있습니다."
            )
        result = {"pages": analyze(content)}
    except ScanError as error:
        result = {"error": str(error)}
    except Exception:  # noqa: BLE001 - the worker reports a generic error to avoid exposing raw document data
        result = {"error": BAD}
    sys.stdout.buffer.write(json.dumps(result, ensure_ascii=False).encode("utf8"))


def scan(content):
    if not content or len(content) > LIMIT:
        raise ScanError(
            "파일 크기를 확인하세요. 한 파일에 10MiB까지 등록할 수 있습니다."
        )
    cmd = (
        [sys.executable, "--receipt-worker"]
        if getattr(sys, "frozen", False)
        else [sys.executable, "-B", str(Path(__file__).resolve())]
    )
    if not BUSY.acquire(timeout=2):
        raise ScanError("다른 영수증을 인식 중입니다. 잠시 후 다시 시도하세요.")
    try:
        proc = subprocess.run(
            cmd,
            input=content,
            capture_output=True,
            timeout=120,
            check=True,
            env={**os.environ, "OMP_THREAD_LIMIT": "1", "OPENBLAS_NUM_THREADS": "1"},
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        payload = json.loads(proc.stdout)
    except subprocess.TimeoutExpired:
        raise ScanError(
            "인식 시간이 2분을 넘었습니다. 문서를 나눠 다시 시도하세요."
        ) from None
    except (ValueError, OSError, subprocess.CalledProcessError):
        raise ScanError(
            "문서를 처리하지 못했습니다. 파일과 설치 상태를 확인하세요."
        ) from None
    finally:
        BUSY.release()
    if "error" in payload:
        raise ScanError(payload["error"])
    return [(base64.b64decode(item["jpeg"]), item["text"]) for item in payload["pages"]]


if __name__ == "__main__":
    worker()
