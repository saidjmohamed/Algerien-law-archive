# -*- coding: utf-8 -*-
"""ينشئ عينة ملفات تجريبية وهمية بالكامل لاختبار منظّم الأرشيف."""
import shutil
from pathlib import Path

SRC = Path(__file__).parent / "sample_src"
if SRC.exists():
    shutil.rmtree(SRC)
(SRC / "مجلد قديم").mkdir(parents=True)

# 1) حكم — مجلس قضاء الجزائر، قضية 26/04096
(SRC / "حكم نهائي.txt").write_text(
    "مجلس قضاء الجزائر\nالغرفة الجزائية\nرقم القضية: 26/04096\n"
    "حكم قضائي\nبين السيد بن عمر خالد ضد السيد مرابط يوسف\n"
    "حكمت المحكمة بإدانة المتهم مع وقف التنفيذ.\n", encoding="utf-8")

# 2) عريضة — محكمة عين الدفلى، قضية 2026/1234
(SRC / "مجلد قديم" / "عريضة.txt").write_text(
    "محكمة عين الدفلى\nقسم شؤون الأسرة\nقضية رقم 2026/1234\n"
    "عريضة افتتاحية لرفع دعوى طلاق\nلفائدة السيدة حداد أمينة\n", encoding="utf-8")

# 3) مذكرة جوابية — محكمة البليدة، ملف رقم 25/00123
(SRC / "مذكرة رد.txt").write_text(
    "محكمة البليدة\nالقسم المدني\nملف رقم 25/00123\n"
    "مذكرة جوابية مقدمة من دفاع المدعى عليه\nضد السيد قادري سمير\n", encoding="utf-8")

# 4) استدعاء — محكمة سيدي امحمد، RG: 7788/2026
(SRC / "استدعاء.txt").write_text(
    "محكمة سيدي امحمد\nRG: 7788/2026\nاستدعاء للحضور إلى جلسة يوم الأحد\n"
    "تكليف بالحضور موجه إلى السيد بلعيدي رضا\n", encoding="utf-8")

# 5) إعذار بلا محكمة وبلا رقم قضية (ثقة متوسطة/منخفضة)
(SRC / "اعذار.txt").write_text(
    "إعذار رسمي\nنوجه إليكم هذا الإعذار لتسوية الوضعية في أجل خمسة عشر يوما.\n",
    encoding="utf-8")

# 6) ملف غامض تمامًا -> للمراجعة
(SRC / "ملاحظات.txt").write_text(
    "أفكار عامة حول تنظيم المكتب وشراء مستلزمات جديدة للموسم القادم.\n",
    encoding="utf-8")

# 7) مكرر من الحكم (نفس المحتوى، اسم ومجلد مختلفان)
shutil.copy2(SRC / "حكم نهائي.txt", SRC / "مجلد قديم" / "نسخة الحكم.txt")

# 8) PDF بسيط فيه نص: قرار المحكمة العليا، قضية 24/00987
try:
    from pypdf import PdfWriter
    from pypdf.generic import (ArrayObject, DecodedStreamObject, DictionaryObject,
                               NameObject, NumberObject, TextStringObject)
    writer = PdfWriter()
    page = writer.add_blank_page(width=595, height=842)
    # نص لاتيني بسيط داخل PDF (العربية تحتاج خطًا مضمّنًا؛ القواعد تلتقط الفرنسية أيضًا)
    content = DecodedStreamObject()
    lines = [
        "Cour Supreme - Chambre penale",
        "Numero de dossier: 24/00987",
        "Arret de la Cour supreme",
        "Jugement confirme en appel.",
    ]
    stream = "BT /F1 14 Tf 50 780 Td "
    for i, line in enumerate(lines):
        if i:
            stream += "0 -24 Td "
        stream += f"({line}) Tj "
    stream += "ET"
    content.set_data(stream.encode("latin-1"))
    page[NameObject("/Contents")] = writer._add_object(content)
    font = DictionaryObject()
    font.update({NameObject("/Type"): NameObject("/Font"),
                 NameObject("/Subtype"): NameObject("/Type1"),
                 NameObject("/BaseFont"): NameObject("/Helvetica")})
    resources = DictionaryObject()
    fonts = DictionaryObject()
    fonts[NameObject("/F1")] = writer._add_object(font)
    resources[NameObject("/Font")] = fonts
    page[NameObject("/Resources")] = resources
    with open(SRC / "قرار.pdf", "wb") as fh:
        writer.write(fh)
    print("PDF created")
except Exception as exc:
    print("PDF skipped:", exc)

# 9) docx: محضر — مجلس قضاء تيبازة، قضية 26/05555
try:
    import docx
    doc = docx.Document()
    doc.add_paragraph("مجلس قضاء تيبازة")
    doc.add_paragraph("رقم القضية: 26/05555")
    doc.add_paragraph("محضر جلسة")
    doc.add_paragraph("حضر الطرفان أمام هيئة المحكمة وتم تأجيل القضية.")
    doc.save(SRC / "محضر جلسة.docx")
    print("docx created")
except Exception as exc:
    print("docx skipped:", exc)

print("sample ready:", SRC)
