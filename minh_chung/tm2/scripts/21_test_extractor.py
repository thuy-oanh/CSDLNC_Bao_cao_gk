from pathlib import Path
from reportlab.pdfgen import canvas
from pptx import Presentation
from pptx.util import Inches
from extractor import extract_text

ROOT = Path(__file__).resolve().parents[3]
OUT = ROOT / "minh_chung" / "tm2" / "mau_trich_xuat"
OUT.mkdir(parents=True, exist_ok=True)

pdf_path = OUT / "mau_kiem_thu.pdf"
pptx_path = OUT / "mau_kiem_thu.pptx"
srt_path = OUT / "mau_kiem_thu.srt"

# 1. Tao PDF
c = canvas.Canvas(str(pdf_path))
c.drawString(72, 750, "PDF-EXTRACT-EDUHUB-2026")
c.drawString(72, 720, "Testing extraction of searchable document text.")
c.save()

# 2. Tao PPTX
prs = Presentation()
slide = prs.slides.add_slide(prs.slide_layouts[6])
textbox = slide.shapes.add_textbox(
    Inches(1), Inches(1), Inches(8), Inches(2)
)
textbox.text_frame.text = (
    "PPTX-EXTRACT-EDUHUB-2026\n"
    "Testing extraction from presentation slides."
)
prs.save(str(pptx_path))

# 3. Tao SRT
srt_content = (
    "1\n"
    "00:00:01,000 --> 00:00:04,000\n"
    "SRT-EXTRACT-EDUHUB-2026\n\n"
    "2\n"
    "00:00:05,000 --> 00:00:08,000\n"
    "Testing subtitle text extraction.\n"
)
srt_path.write_text(srt_content, encoding="utf-8")

# 4. Kiem tra extractor
tests = [
    ("PDF", pdf_path, "PDF-EXTRACT-EDUHUB-2026", "pages", 1),
    ("PPTX", pptx_path, "PPTX-EXTRACT-EDUHUB-2026", "slides", 1),
    ("SRT", srt_path, "SRT-EXTRACT-EDUHUB-2026", "cues", 2),
]

print("=" * 65)
print("EDUHUB - KIEM THU TRICH XUAT PDF / PPTX / SRT")
print("=" * 65)

all_pass = True

for name, path, expected, meta_key, meta_value in tests:
    result = extract_text(path.read_bytes(), path.name)
    summary = result.summary()

    content_ok = expected in result.text
    meta_ok = summary.get(meta_key) == meta_value
    passed = result.has_text and content_ok and meta_ok and not result.warnings

    print(f"\n[{name}]")
    print("File:", path.name)
    print("Kind:", result.kind)
    print("Characters:", len(result.text))
    print(f"{meta_key}:", summary.get(meta_key))
    print("Expected phrase:", "FOUND" if content_ok else "NOT FOUND")
    print("Warnings:", result.warnings)
    print("Result:", "PASS" if passed else "FAIL")
    print("Extracted:", result.text[:180].replace("\n", " "))

    all_pass = all_pass and passed

print("\n" + "=" * 65)
print("FINAL RESULT:", "ALL PASS" if all_pass else "FAILED")
print("Sample folder:", OUT)
print("=" * 65)

if not all_pass:
    raise SystemExit(1)

