#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
منظّم أرشيف مكاتب المحاماة الجزائرية
Archive Organizer for Algerian Law Firms

الوضع الافتراضي محلي 100%، دون أي اتصال بالإنترنت ودون مفاتيح API.
يجرد الملفات، يكشف المكرر ببصمة Hash، يستخرج النص، يصنّف بقواعد
جزائرية (رقم قضية / محكمة / نوع وثيقة)، وينسخ (لا ينقل) إلى بنية
منظمة. المشكوك فيه يذهب إلى مجلد «للمراجعة» ولا يُصنَّف قسرًا.

OCR المحلي الافتراضي للصور وPDF الممسوح بلا نص هو Waraqa
(ieasybooks/waraqa، Apache-2.0): نموذج عربي صغير يعمل على المعالج
دون إنترنت بعد تنزيل نماذجه أول مرة، ودون مفاتيح. يُعطَّل بـ
--no-waraqa أو خانة الواجهة، وغياب حزمته لا يوقف العمل (يرجع البرنامج
إلى tesseract إن وُجد، وإلا ذهبت الممسوحات إلى «للمراجعة»).

وضع Mistral OCR اختياري ومطفأ افتراضيًا (--mistral-ocr أو خانة في
الواجهة): عند تفعيله صراحة فقط، تُرسَل الملفات بلا نص قابل للاستخراج
(PDF ممسوح / صور) إلى خوادم Mistral لقراءتها. المفتاح يُقرأ حصرًا من
متغير البيئة MISTRAL_API_KEY، ولا يُكتب في الكود أو التقارير أبدًا.

الاستعمال:
  واجهة رسومية:   python app.py
  سطر أوامر:      python app.py --cli --source SRC --dest DST [--dry-run]
  مع Mistral OCR: python app.py --cli --source SRC --dest DST --mistral-ocr
  دون Waraqa:     python app.py --cli --source SRC --dest DST --no-waraqa
"""
from __future__ import annotations

import argparse
import base64
import csv
import hashlib
import html
import json
import mimetypes
import os
import re
import shutil
import socket
import subprocess
import sys
import unicodedata
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

APP_NAME = "منظّم أرشيف مكتب المحاماة"
VERSION = "0.4.1"

# Mistral OCR (اختياري، مطفأ افتراضيًا) — انظر التحذير في README
MISTRAL_OCR_URL = "https://api.mistral.ai/v1/ocr"
MISTRAL_OCR_MODEL = "mistral-ocr-latest"
MISTRAL_API_KEY_ENV = "MISTRAL_API_KEY"
MISTRAL_OCR_TIMEOUT = 120          # ثانية لكل ملف
MISTRAL_OCR_MAX_BYTES = 25 * 1024 * 1024   # حارس حجم: 25 ميغابايت
MISTRAL_WARNING = (
    "تحذير: وضع Mistral OCR مفعَّل — الملفات بلا نص قابل للاستخراج "
    "(PDF ممسوح / صور) ستُرسَل إلى خوادم Mistral لقراءتها. "
    "لملفات موكلي الزملاء يلزم موافقتهم الكتابية قبل ذلك. "
    "الوضع المحلي يبقى هو الافتراضي."
)
# Waraqa OCR المحلي: مفعَّل افتراضيًا، يُعطَّل بـ --no-waraqa / خانة الواجهة
WARAQA_ENABLED = True
WARAQA_MAX_PDF_PAGES = 2   # أول صفحتين من PDF الممسوح تكفيان للتصنيف عادة
_WARAQA_MODELS = None      # تُحمَّل النماذج مرة واحدة عند أول حاجة
_WARAQA_FAILED = False     # فشل التحميل مرة => لا إعادة محاولة لكل ملف

REVIEW_DIR = "للمراجعة"
# مجلدات مراجعة مصنفة حسب السبب (منهجية سكيل الأرشفة)
REVIEW_UNREADABLE = "01-ملفات-غير-مقروءة"
REVIEW_NO_CLIENT = "02-ملفات-بدون-اسم-موكل"
REVIEW_NO_CASE = "03-ملفات-بدون-رقم-قضية-أو-أطراف-معلومة"
REVIEW_NEEDS = "04-ملفات-تحتاج-مراجعة"
REPORTS_DIR = "05-تقارير-الأرشفة"
COUNCILS_DIR = "المجالس القضائية"
UNKNOWN_SECTION = "قسم غير محدد"
UNKNOWN_CLIENT = "موكل غير محدد"

# تبعية المحاكم للمجالس القضائية (جدول مرجعي داخلي)
COURT_PARENT = {
    "محكمة سيدي امحمد": "مجلس قضاء الجزائر",
    "محكمة باب الوادي": "مجلس قضاء الجزائر",
    "محكمة حسين داي": "مجلس قضاء الجزائر",
    "محكمة الحراش": "مجلس قضاء الجزائر",
    "محكمة بئر مراد رايس": "مجلس قضاء الجزائر",
    "محكمة الشراقة": "مجلس قضاء الجزائر",
    "محكمة الدار البيضاء": "مجلس قضاء الجزائر",
    "محكمة الرويبة": "مجلس قضاء الجزائر",
    "محكمة البليدة": "مجلس قضاء البليدة",
    "محكمة بوفاريك": "مجلس قضاء البليدة",
    "محكمة العفرون": "مجلس قضاء البليدة",
    "محكمة تيبازة": "مجلس قضاء تيبازة",
    "محكمة القليعة": "مجلس قضاء تيبازة",
    "محكمة حجوط": "مجلس قضاء تيبازة",
    "محكمة بومرداس": "مجلس قضاء بومرداس",
    "محكمة بودواو": "مجلس قضاء بومرداس",
    "محكمة عين الدفلى": "مجلس قضاء عين الدفلى",
    "محكمة وهران": "مجلس قضاء وهران",
    "محكمة قسنطينة": "مجلس قضاء قسنطينة",
    "محكمة سطيف": "مجلس قضاء سطيف",
    "محكمة بجاية": "مجلس قضاء بجاية",
    "محكمة تيزي وزو": "مجلس قضاء تيزي وزو",
    "محكمة عنابة": "مجلس قضاء عنابة",
    "محكمة تلمسان": "مجلس قضاء تلمسان",
    "محكمة ورقلة": "مجلس قضاء ورقلة",
    "محكمة مستغانم": "مجلس قضاء مستغانم",
}

# فئات وثائق داخل ملف القضية
DOC_CATEGORY = {
    "عرائض": "02-العرائض-والمذكرات", "مذكرات": "02-العرائض-والمذكرات",
    "استدعاءات وتبليغات": "03-التبليغات-والاستدعاءات",
    "محاضر": "04-المحاضر-والتحقيق",
    "أحكام وقرارات": "05-الأحكام-والقرارات",
    "خبرات": "06-الخبرات-والتقارير",
    "شهادات ووثائق إدارية": "07-المستندات-والأدلة",
    "عقود واتفاقيات": "07-المستندات-والأدلة",
    "وكالات": "07-المستندات-والأدلة",
    "شكاوى": "08-المراسلات-والإجراءات",
    "إعذارات وإنذارات": "08-المراسلات-والإجراءات",
    "مراسلات": "08-المراسلات-والإجراءات",
}

SECTIONS = [
    ("قسم الجنح", ["قسم الجنح", "فرع الجنح"]),
    ("قسم المخالفات", ["قسم المخالفات"]),
    ("القسم المدني", ["القسم المدني", "الفرع المدني", "قسم المدني"]),
    ("قسم شؤون الأسرة", ["شؤون الأسرة", "شؤون الاسرة", "قسم الأسرة"]),
    ("القسم الاجتماعي", ["القسم الاجتماعي", "الفرع الاجتماعي"]),
    ("القسم العقاري", ["القسم العقاري", "الفرع العقاري"]),
    ("القسم التجاري", ["القسم التجاري", "الفرع التجاري"]),
    ("قسم الاستعجالي", ["القسم الاستعجالي", "قضاء الاستعجال", "الأمور المستعجلة"]),
    ("غرفة التحقيق", ["غرفة التحقيق", "قاضي التحقيق", "قسم التحقيق"]),
    ("الغرفة الجزائية", ["الغرفة الجزائية", "القسم الجزائي", "الفرع الجزائي"]),
    ("الغرفة المدنية", ["الغرفة المدنية"]),
    ("غرفة شؤون الأسرة", ["غرفة شؤون الأسرة"]),
    ("الغرفة الاجتماعية", ["الغرفة الاجتماعية"]),
    ("الغرفة العقارية", ["الغرفة العقارية"]),
    ("الغرفة التجارية", ["الغرفة التجارية"]),
    ("الغرفة الإدارية", ["الغرفة الإدارية", "الغرفة الادارية"]),
]
NATURE_BY_SECTION = {
    "قسم الجنح": "جزائية (جنح)", "قسم المخالفات": "جزائية (مخالفات)",
    "الغرفة الجزائية": "جزائية", "غرفة التحقيق": "تحقيق جزائي",
    "القسم المدني": "مدنية", "الغرفة المدنية": "مدنية",
    "قسم شؤون الأسرة": "أسرية", "غرفة شؤون الأسرة": "أسرية",
    "القسم الاجتماعي": "اجتماعية", "الغرفة الاجتماعية": "اجتماعية",
    "القسم العقاري": "عقارية", "الغرفة العقارية": "عقارية",
    "القسم التجاري": "تجارية", "الغرفة التجارية": "تجارية",
    "قسم الاستعجالي": "استعجالية", "الغرفة الإدارية": "إدارية",
}
UNKNOWN_COURT = "محكمة غير محددة"
UNKNOWN_CASE = "قضية غير محددة"
UNKNOWN_TYPE = "وثائق أخرى"

SUPPORTED_EXTS = {
    ".pdf", ".docx", ".doc", ".txt", ".md", ".rtf",
    ".jpg", ".jpeg", ".png", ".tif", ".tiff", ".bmp", ".webp",
    ".xlsx", ".xls",
}
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".bmp", ".webp"}

# ---------------------------------------------------------------------------
# قواعد جزائرية: المحاكم والمجالس
# ---------------------------------------------------------------------------
# (الاسم الرسمي للمجلد، أنماط البحث في النص)
COURTS: list[tuple[str, list[str]]] = [
    ("المحكمة العليا", ["المحكمة العليا", "cour supreme", "cour suprême"]),
    ("مجلس الدولة", ["مجلس الدولة", "conseil d'etat", "conseil d'état"]),
    ("مجلس قضاء الجزائر", ["مجلس قضاء الجزائر", "مجلس قضاء العاصمة",
                            "cour d'alger", "مجلس القضاء بالجزائر"]),
    ("محكمة سيدي امحمد", ["محكمة سيدي امحمد", "سيدي امحمد", "sidi m'hamed"]),
    ("محكمة باب الوادي", ["محكمة باب الوادي", "باب الوادي"]),
    ("محكمة حسين داي", ["محكمة حسين داي", "حسين داي"]),
    ("محكمة الحراش", ["محكمة الحراش", "الحراش"]),
    ("محكمة بئر مراد رايس", ["بئر مراد رايس", "بير مراد رايس", "bir mourad rais"]),
    ("محكمة الشراقة", ["محكمة الشراقة", "الشراقة", "cheraga"]),
    ("محكمة الدار البيضاء", ["محكمة الدار البيضاء", "الدار البيضاء الجزائر"]),
    ("محكمة الرويبة", ["محكمة الرويبة", "الرويبة"]),
    ("مجلس قضاء البليدة", ["مجلس قضاء البليدة", "cour de blida"]),
    ("محكمة البليدة", ["محكمة البليدة"]),
    ("محكمة بوفاريك", ["محكمة بوفاريك", "بوفاريك"]),
    ("محكمة العفرون", ["محكمة العفرون", "العفرون"]),
    ("مجلس قضاء تيبازة", ["مجلس قضاء تيبازة", "cour de tipaza"]),
    ("محكمة تيبازة", ["محكمة تيبازة"]),
    ("محكمة القليعة", ["محكمة القليعة", "القليعة"]),
    ("محكمة حجوط", ["محكمة حجوط", "حجوط"]),
    ("مجلس قضاء بومرداس", ["مجلس قضاء بومرداس"]),
    ("محكمة بومرداس", ["محكمة بومرداس"]),
    ("محكمة بودواو", ["محكمة بودواو", "بودواو"]),
    ("مجلس قضاء عين الدفلى", ["مجلس قضاء عين الدفلى"]),
    ("محكمة عين الدفلى", ["محكمة عين الدفلى", "عين الدفلى"]),
    ("مجلس قضاء وهران", ["مجلس قضاء وهران", "cour d'oran"]),
    ("محكمة وهران", ["محكمة وهران"]),
    ("مجلس قضاء قسنطينة", ["مجلس قضاء قسنطينة", "cour de constantine"]),
    ("محكمة قسنطينة", ["محكمة قسنطينة"]),
    ("مجلس قضاء سطيف", ["مجلس قضاء سطيف"]),
    ("محكمة سطيف", ["محكمة سطيف"]),
    ("مجلس قضاء بجاية", ["مجلس قضاء بجاية"]),
    ("محكمة بجاية", ["محكمة بجاية"]),
    ("مجلس قضاء تيزي وزو", ["مجلس قضاء تيزي وزو"]),
    ("محكمة تيزي وزو", ["محكمة تيزي وزو"]),
    ("مجلس قضاء عنابة", ["مجلس قضاء عنابة"]),
    ("محكمة عنابة", ["محكمة عنابة"]),
    ("مجلس قضاء تلمسان", ["مجلس قضاء تلمسان"]),
    ("محكمة تلمسان", ["محكمة تلمسان"]),
    ("مجلس قضاء ورقلة", ["مجلس قضاء ورقلة"]),
    ("محكمة ورقلة", ["محكمة ورقلة"]),
    ("مجلس قضاء مستغانم", ["مجلس قضاء مستغانم"]),
    ("محكمة مستغانم", ["محكمة مستغانم"]),
    ("المحكمة الإدارية بالجزائر", ["المحكمة الإدارية بالجزائر",
                                    "المحكمة الادارية بالجزائر"]),
    ("المحكمة الإدارية", ["المحكمة الإدارية", "المحكمة الادارية",
                           "tribunal administratif"]),
]

# نوع الوثيقة: (اسم المجلد، كلمات مفتاحية مرتبة من الأخص إلى الأعم)
DOC_TYPES: list[tuple[str, list[str]]] = [
    ("أحكام وقرارات", ["حكم قضائي", "قرار قضائي", "منطوق الحكم", "منطوق القرار",
                        "حكمت المحكمة", "قضت المحكمة", "قرار المجلس",
                        "jugement", "arrêt", "arret", "ordonnance"]),
    ("عرائض", ["عريضة افتتاحية", "عريضة افتتاح الدعوى", "عريضة استئناف",
               "عريضة طعن", "عريضة", "requête", "requete"]),
    ("مذكرات", ["مذكرة جوابية", "مذكرة رد", "مذكرة دفاع", "مذكرة", "mémoire", "memoire"]),
    ("محاضر", ["محضر جلسة", "محضر سماع", "محضر معاينة", "محضر تبليغ",
               "محضر", "procès-verbal", "proces-verbal", "procès verbal"]),
    ("استدعاءات وتبليغات", ["استدعاء", "تبليغ", "تكليف بالحضور",
                             "convocation", "citation", "assignation"]),
    ("خبرات", ["تقرير خبرة", "خبرة قضائية", "أمر بتعيين خبير", "expertise"]),
    ("إعذارات وإنذارات", ["إعذار", "اعذار", "إنذار", "انذار",
                           "mise en demeure", "sommation"]),
    ("شكاوى", ["شكوى", "شكاية", "plainte"]),
    ("عقود واتفاقيات", ["عقد بيع", "عقد كراء", "عقد إيجار", "اتفاقية",
                         "contrat", "convention", "bail"]),
    ("وكالات", ["وكالة خاصة", "وكالة عامة", "وكالة", "procuration", "mandat"]),
    ("شهادات ووثائق إدارية", ["شهادة ميلاد", "شهادة إقامة", "بطاقة تعريف",
                               "جواز سفر", "acte de naissance"]),
    ("مراسلات", ["إلى السيد", "تحية طيبة", "وبعد", "courrier", "lettre"]),
]

# صيغ رقم القضية الشائعة في الجزائر:
#   26/04096   2026/1234   رقم القضية: 1234/26   قضية رقم 04096/2026
#   ملف رقم 25/00123   RG: 1234/2026   N° 1234/26
CASE_PATTERNS: list[re.Pattern] = [
    re.compile(r"(?:رقم\s*(?:القضية|الملف|الدعوى)|قضية\s*رقم|ملف\s*رقم|"
               r"رقم\s*الجدول|الجدول\s*رقم|فهرس\s*رقم)\s*[:：]?\s*"
               r"(\d{2,4})\s*[/\\-]\s*(\d{1,6})"),
    re.compile(r"(?:RG|N°|No|رقم)\s*[:.]?\s*(\d{1,6})\s*[/\\-]\s*(\d{2,4})",
               re.IGNORECASE),
    re.compile(r"\b(\d{2})\s*/\s*(\d{4,6})\b"),          # 26/04096
    re.compile(r"\b(20\d{2})\s*/\s*(\d{1,6})\b"),        # 2026/1234
    re.compile(r"\b(\d{1,6})\s*/\s*(20\d{2})\b"),        # 1234/2026
]

# اسم طرف محتمل: بعد «ضد» / «بين» / «السيد(ة)» — ثقة منخفضة دائمًا
PARTY_PATTERN = re.compile(
    r"(?:بين|ضد|لفائدة|لصالح)\s*[:：]?\s*"
    r"((?:السيد|السيدة|الآنسة|الأستاذ|الأستاذة)?\s*"
    r"[\u0621-\u064A]{2,}(?:\s+[\u0621-\u064A]{2,}){0,3})"
)


def normalize_text(text: str) -> str:
    """توحيد بسيط للنص العربي/الفرنسي قبل البحث بالقواعد."""
    text = unicodedata.normalize("NFKC", text or "")
    text = text.replace("ـ", "")                       # تطويل
    text = re.sub(r"[\u064B-\u0652]", "", text)         # تشكيل
    text = text.replace("إ", "ا").replace("أ", "ا").replace("آ", "ا")
    text = text.replace("ى", "ي").replace("ة", "ه")
    return text.lower()


# ---------------------------------------------------------------------------
# استخراج النص
# ---------------------------------------------------------------------------
def extract_text(path: Path, max_chars: int = 200_000) -> tuple[str, str]:
    """يرجع (النص، طريقة الاستخراج). لا يرفع استثناء أبدًا."""
    ext = path.suffix.lower()
    try:
        if ext in (".txt", ".md"):
            for enc in ("utf-8-sig", "utf-8", "cp1256", "latin-1"):
                try:
                    return path.read_text(encoding=enc)[:max_chars], "نص مباشر"
                except UnicodeDecodeError:
                    continue
            return "", "تعذّرت قراءة النص"
        if ext == ".pdf":
            return _extract_pdf(path, max_chars)
        if ext == ".docx":
            return _extract_docx(path, max_chars)
        if ext in IMAGE_EXTS:
            return _extract_ocr(path, max_chars)
        return "", "صيغة غير مدعومة للاستخراج"
    except Exception as exc:  # noqa: BLE001 — ملف تالف لا يوقف العمل
        return "", f"خطأ في الاستخراج: {type(exc).__name__}"


def _extract_pdf(path: Path, max_chars: int) -> tuple[str, str]:
    try:
        from pypdf import PdfReader
    except ImportError:
        return "", "pypdf غير مثبّتة"
    reader = PdfReader(str(path))
    if reader.is_encrypted:
        try:
            reader.decrypt("")
        except Exception:  # noqa: BLE001
            return "", "PDF محمي بكلمة سر"
    parts = []
    for page in reader.pages[:30]:  # أول 30 صفحة تكفي للتصنيف
        try:
            parts.append(page.extract_text() or "")
        except Exception:  # noqa: BLE001
            continue
        if sum(len(p) for p in parts) > max_chars:
            break
    text = "\n".join(parts)[:max_chars]
    if len(text.strip()) < 20:
        ocr_text, ocr_how = _extract_ocr(path, max_chars)
        if ocr_text:
            return ocr_text, ocr_how
        return text, "PDF بلا نص قابل للاستخراج (ممسوح على الأرجح)"
    return text, "نص PDF"


def _extract_docx(path: Path, max_chars: int) -> tuple[str, str]:
    try:
        import docx  # python-docx
    except ImportError:
        # بديل بلا مكتبة: docx أرشيف zip فيه document.xml
        import zipfile
        try:
            with zipfile.ZipFile(path) as zf:
                xml = zf.read("word/document.xml").decode("utf-8", "ignore")
            text = re.sub(r"<[^>]+>", " ", xml)
            return html.unescape(text)[:max_chars], "docx (بديل zip)"
        except Exception:  # noqa: BLE001
            return "", "تعذّرت قراءة docx"
    document = docx.Document(str(path))
    parts = [p.text for p in document.paragraphs]
    for table in document.tables:
        for row in table.rows:
            parts.extend(cell.text for cell in row.cells)
    return "\n".join(parts)[:max_chars], "docx"


def tesseract_available() -> bool:
    return shutil.which("tesseract") is not None


def waraqa_available() -> bool:
    """هل حزمة waraqa مثبّتة؟ (فحص خفيف دون تحميل النماذج)"""
    import importlib.util
    return importlib.util.find_spec("waraqa") is not None


def _extract_waraqa(path: Path, max_chars: int) -> tuple[str, str]:
    """
    OCR محلي بـ Waraqa (عربي، على المعالج، دون إنترنت بعد تنزيل النماذج
    أول مرة ودون مفاتيح). أي فشل يرجع فارغًا بلطف ولا يوقف العمل.
    """
    global _WARAQA_MODELS, _WARAQA_FAILED
    if _WARAQA_FAILED:
        return "", "Waraqa غير متاح (فشل تحميل سابق)"
    try:
        import tempfile
        from waraqa.book import convert, load_models
        if _WARAQA_MODELS is None:
            _WARAQA_MODELS = load_models()
        pages = None
        if path.suffix.lower() == ".pdf":
            # صفحات Waraqa مرقمة من 1، وطلب صفحة غير موجودة يفشل
            try:
                from pypdf import PdfReader
                count = len(PdfReader(str(path)).pages)
            except Exception:  # noqa: BLE001
                count = WARAQA_MAX_PDF_PAGES
            pages = list(range(1, min(WARAQA_MAX_PDF_PAGES, count) + 1))
        with tempfile.TemporaryDirectory(prefix="waraqa-ocr-") as tmp:
            result = convert(path, tmp, pages=pages,
                             models=_WARAQA_MODELS, workers=4)
        text = "\n".join(page.text for page in result.pages)[:max_chars]
        if text.strip():
            return text, "OCR محلي (Waraqa)"
        return "", "Waraqa لم يستخرج نصًا"
    except ImportError:
        _WARAQA_FAILED = True
        return "", "Waraqa غير مثبّت"
    except Exception as exc:  # noqa: BLE001 — ملف صعب لا يوقف العمل
        return "", f"خطأ Waraqa: {type(exc).__name__}"


def _extract_ocr(path: Path, max_chars: int) -> tuple[str, str]:
    """
    OCR للصور وPDF الممسوح: Waraqa المحلي أولًا (افتراضيًا)، ثم
    tesseract إن وُجد. غياب الاثنين يرجع فارغًا بلطف، بلا انهيار.
    """
    if WARAQA_ENABLED and waraqa_available():
        text, how = _extract_waraqa(path, max_chars)
        if text:
            return text, how
        if not tesseract_available():
            return "", how
    if not tesseract_available():
        return "", "OCR غير متوفر (Waraqa وtesseract غير مثبّتين)"
    try:
        proc = subprocess.run(
            ["tesseract", str(path), "stdout", "-l", "ara+fra"],
            capture_output=True, text=True, timeout=120,
        )
        text = (proc.stdout or "")[:max_chars]
        if text.strip():
            return text, "OCR (tesseract ara+fra)"
        return "", "OCR لم يستخرج نصًا"
    except Exception as exc:  # noqa: BLE001
        return "", f"خطأ OCR: {type(exc).__name__}"


# ---------------------------------------------------------------------------
# Mistral OCR — اختياري، مطفأ افتراضيًا، للملفات بلا نص فقط
# ---------------------------------------------------------------------------
# تحذير السرية: تفعيل هذا الوضع يرسل الوثيقة إلى خوادم Mistral.
# لملفات موكلي الزملاء يلزم موافقتهم الكتابية. الوضع المحلي هو الافتراضي.
# المفتاح يُقرأ حصرًا من متغير البيئة MISTRAL_API_KEY: لا يُكتب في الكود،
# ولا يُسجَّل في أي تقرير أو رسالة خطأ.

class MistralOCRError(Exception):
    """خطأ Mistral OCR برسالة عربية آمنة (بلا مفتاح وبلا محتوى وثيقة)."""


def parse_mistral_ocr_response(data) -> str:
    """يجمع نص pages[].markdown من رد Mistral OCR. يرفع MistralOCRError عند شكل غير متوقع."""
    if not isinstance(data, dict) or not isinstance(data.get("pages"), list):
        raise MistralOCRError("رد Mistral OCR بشكل غير متوقع (لا توجد pages)")
    parts = []
    for page in data["pages"]:
        if isinstance(page, dict) and isinstance(page.get("markdown"), str):
            parts.append(page["markdown"])
    text = "\n\n".join(p for p in parts if p.strip()).strip()
    if not text:
        raise MistralOCRError("Mistral OCR لم يستخرج أي نص من الوثيقة")
    return text


def build_mistral_ocr_payload(path: Path, raw: bytes) -> dict:
    """يبني جسم طلب POST /v1/ocr: الوثيقة كـ data URI بصيغة base64."""
    ext = path.suffix.lower()
    mime = mimetypes.guess_type(path.name)[0] or (
        "application/pdf" if ext == ".pdf" else "application/octet-stream")
    data_uri = f"data:{mime};base64," + base64.b64encode(raw).decode("ascii")
    if ext in IMAGE_EXTS:
        document = {"type": "image_url", "image_url": data_uri}
    else:  # PDF
        document = {"type": "document_url", "document_url": data_uri}
    return {"model": MISTRAL_OCR_MODEL, "document": document}


def _mistral_http_transport(url: str, headers: dict, payload: dict,
                            timeout: int) -> tuple[int, dict]:
    """النقل الحقيقي عبر urllib (مكتبة قياسية). قابل للاستبدال في الاختبارات."""
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read().decode("utf-8", "replace")
            return response.status, json.loads(body) if body.strip() else {}
    except urllib.error.HTTPError as exc:
        # لا نقرأ جسم الرد ولا نسجّله: يكفي رمز الحالة لرسالة آمنة
        return exc.code, {}


def mistral_ocr_text(path: Path, api_key: str | None = None,
                     transport=None, timeout: int = MISTRAL_OCR_TIMEOUT,
                     max_bytes: int = MISTRAL_OCR_MAX_BYTES,
                     max_chars: int = 200_000) -> str:
    """
    يقرأ وثيقة واحدة (PDF ممسوح أو صورة) عبر Mistral OCR ويرجع نصها.
    يرفع MistralOCRError برسالة عربية عند أي فشل؛ لا يسرّب المفتاح أبدًا.
    transport قابل للحقن في الاختبارات حتى لا يُتصل بالشبكة إطلاقًا.
    """
    key = (api_key if api_key is not None
           else os.environ.get(MISTRAL_API_KEY_ENV, "")).strip()
    if not key:
        raise MistralOCRError(
            f"مفتاح {MISTRAL_API_KEY_ENV} غير مضبوط في متغيرات البيئة")
    size = path.stat().st_size
    if size > max_bytes:
        raise MistralOCRError(
            f"الملف أكبر من حد Mistral OCR ({size // (1024 * 1024)}MB "
            f"> {max_bytes // (1024 * 1024)}MB) — لم يُرسَل")
    payload = build_mistral_ocr_payload(path, path.read_bytes())
    headers = {
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    send = transport or _mistral_http_transport
    try:
        status, data = send(MISTRAL_OCR_URL, headers, payload, timeout)
    except (urllib.error.URLError, socket.timeout, TimeoutError, OSError):
        raise MistralOCRError(
            "تعذّر الاتصال بـ Mistral OCR (شبكة أو مهلة منتهية)") from None
    if status in (401, 403):
        raise MistralOCRError(
            "Mistral رفض المفتاح (401) — المفتاح غير صالح أو منتهي؛ "
            "أنشئ مفتاحًا جديدًا من console.mistral.ai")
    if status == 429:
        raise MistralOCRError(
            "Mistral OCR: تجاوز حد المعدل (429) — أعد المحاولة لاحقًا")
    if status == 413:
        raise MistralOCRError("Mistral OCR: الوثيقة كبيرة جدًا (413)")
    if status != 200:
        raise MistralOCRError(f"Mistral OCR أرجع خطأ HTTP {status}")
    return parse_mistral_ocr_response(data)[:max_chars]


def needs_mistral_fallback(path: Path, text: str) -> bool:
    """Mistral للملفات بلا نص قابل للاستخراج فقط: PDF ممسوح أو صورة."""
    ext = path.suffix.lower()
    return (ext == ".pdf" or ext in IMAGE_EXTS) and len((text or "").strip()) < 20


# ---------------------------------------------------------------------------
# التصنيف بالقواعد
# ---------------------------------------------------------------------------
@dataclass
class Classification:
    court: str = UNKNOWN_COURT
    case_number: str = UNKNOWN_CASE
    doc_type: str = UNKNOWN_TYPE
    party: str = ""
    council: str = ""
    section: str = ""
    nature: str = ""
    client: str = ""
    client_role: str = ""
    opponent: str = ""
    lawyer: str = ""
    doc_date: str = ""
    hearing_date: str = ""
    review_reason: str = ""
    confidence: float = 0.0          # 0..1
    reasons: list[str] = field(default_factory=list)

    @property
    def needs_review(self) -> bool:
        # لا تصنيف قسري: بلا رقم قضية وبلا محكمة، أو ثقة ضعيفة => مراجعة
        return self.confidence < 0.45


def _format_case(a: str, b: str) -> str:
    """توحيد صيغة رقم القضية إلى YY/NNNNN قدر الإمكان."""
    a, b = a.strip(), b.strip()
    # 2026/1234 -> 26/01234 ; 1234/2026 -> 26/01234 ; 26/04096 كما هي
    if len(a) == 4 and a.startswith("20"):
        return f"{a[2:]}/{b.zfill(5)}"
    if len(b) == 4 and b.startswith("20"):
        return f"{b[2:]}/{a.zfill(5)}"
    if len(a) == 2 and b.isdigit():
        return f"{a}/{b.zfill(5)}"
    if len(b) == 2 and a.isdigit():
        return f"{b}/{a.zfill(5)}"
    return f"{a}/{b}"


# اسم عربي محتمل: كلمتان إلى أربع، دون كلمات وظيفية شائعة في آخره
_NAME = r"([\u0621-\u064A]{2,}(?:\s+[\u0621-\u064A]{2,}){1,3})"
_STOP_TAIL = {"ضد", "بين", "في", "من", "إلى", "الى", "على", "عن", "أن",
              "ان", "ما", "لا", "هو", "هي", "ذو", "ذات", "بن", "ابن"}


def _clean_name(raw: str) -> str:
    words = [w for w in re.sub(r"\s+", " ", raw or "").strip(" :،.").split()
             if w not in ("السيد", "السيدة", "الآنسة", "الأستاذ", "الأستاذة",
                          "المحامي", "المحامية")]
    while words and words[-1] in _STOP_TAIL:
        words.pop()
    name = " ".join(words[:4])
    return name if 3 <= len(name) <= 60 else ""


def _find_name(patterns: list[str], text: str) -> str:
    for pat in patterns:
        m = re.search(pat, text)
        if m:
            name = _clean_name(m.group(1))
            if name:
                return name
    return ""


def extract_parties(text: str) -> dict:
    """الموكل من عبارة التأسس/التمثيل، الخصم من «ضد»، المحامي، والأدوار."""
    out = {"client": "", "client_role": "", "opponent": "", "lawyer": ""}
    out["lawyer"] = _find_name([
        r"الأستاذ(?:ة)?\s+" + _NAME + r"\s*(?:،|,)?\s*(?:متأسس|المحامي|محامي)",
        r"المحامي(?:ة)?\s+الأستاذ(?:ة)?\s+" + _NAME,
    ], text)
    out["client"] = _find_name([
        r"متأسس(?:ة)?\s+في\s+حق\s+(?:السيد(?:ة)?\s+)?" + _NAME,
        r"تأسس(?:ت)?\s+في\s+حق\s+(?:السيد(?:ة)?\s+)?" + _NAME,
        r"في\s+حق\s+(?:السيد(?:ة)?\s+)?" + _NAME,
        r"(?:نيابة\s+عن|لحساب)\s+(?:السيد(?:ة)?\s+)?" + _NAME,
        _NAME + r"\s+وكيله\s+الأستاذ",
        _NAME + r"\s+بواسطة\s+(?:محاميه|الأستاذ)",
        r"(?:لفائدة|لصالح)\s+(?:السيد(?:ة)?\s+)?" + _NAME,
        r"موكل(?:نا|تي|ي)\s+(?:السيد(?:ة)?\s+)?" + _NAME,
    ], text)
    out["opponent"] = _find_name([
        r"\bضد\s+(?:السيد(?:ة)?\s+)?" + _NAME,
    ], text)
    if out["opponent"] == out["client"]:
        out["opponent"] = ""
    for role in ("المدعي", "المدعى عليه", "المتهم", "الضحية", "الشاكي",
                 "المستأنف", "المستأنف عليه", "الطالب", "المطلوب"):
        name = _find_name([role + r"\s*[:：]\s*(?:السيد(?:ة)?\s+)?" + _NAME], text)
        if name and name == out["client"]:
            out["client_role"] = role
            break
    return out


_DATE_RE = re.compile(r"\b(\d{4})[-/](\d{1,2})[-/](\d{1,2})\b|"
                      r"\b(\d{1,2})[-/](\d{1,2})[-/](\d{4})\b")


def _norm_date(m) -> str:
    g = m.groups()
    if g[0]:
        y, mo, d = int(g[0]), int(g[1]), int(g[2])
    else:
        d, mo, y = int(g[3]), int(g[4]), int(g[5])
    if 1990 <= y <= 2100 and 1 <= mo <= 12 and 1 <= d <= 31:
        return f"{y:04d}-{mo:02d}-{d:02d}"
    return ""


def extract_dates(text: str) -> tuple[str, str]:
    """(تاريخ وثيقة محتمل، تاريخ جلسة قادمة إن ذُكر صراحة)."""
    hearing = ""
    m = re.search(r"(?:جلسة|مؤجلة|أُجلت|اجلت|تأجلت)[^\n]{0,60}", text)
    if m:
        dm = _DATE_RE.search(m.group(0))
        if dm:
            hearing = _norm_date(dm)
    doc_date = ""
    for dm in _DATE_RE.finditer(text[:4000]):
        doc_date = _norm_date(dm)
        if doc_date:
            break
    return doc_date, hearing


def classify(text: str, filename: str = "") -> Classification:
    result = Classification()
    haystack = normalize_text(text)
    name_hay = normalize_text(filename)
    score = 0.0

    # 1) رقم القضية — أقوى إشارة (0.45)
    for pattern in CASE_PATTERNS:
        m = pattern.search(text) or pattern.search(filename)
        if m:
            result.case_number = _format_case(m.group(1), m.group(2))
            result.reasons.append(f"رقم قضية: {result.case_number}")
            score += 0.45
            break

    # 2) المحكمة — 0.35 (في النص) / 0.2 (في اسم الملف فقط)
    for court_name, patterns in COURTS:
        found_in_text = any(normalize_text(p) in haystack for p in patterns)
        found_in_name = any(normalize_text(p) in name_hay for p in patterns)
        if found_in_text or found_in_name:
            result.court = court_name
            result.reasons.append(f"محكمة: {court_name}")
            score += 0.35 if found_in_text else 0.20
            break

    # 3) نوع الوثيقة — 0.20 (الأخص أولًا؛ أول 2000 حرف أصدق عادة)
    head = haystack[:2000]
    for type_name, keywords in DOC_TYPES:
        if any(normalize_text(k) in head for k in keywords):
            result.doc_type = type_name
            result.reasons.append(f"نوع: {type_name}")
            score += 0.20
            break
    if result.doc_type == UNKNOWN_TYPE:
        for type_name, keywords in DOC_TYPES:
            if any(normalize_text(k) in haystack or normalize_text(k) in name_hay
                   for k in keywords):
                result.doc_type = type_name
                result.reasons.append(f"نوع (من النص/الاسم): {type_name}")
                score += 0.10
                break

    # 4) اسم طرف محتمل — معلومة إضافية فقط، لا ترفع الثقة تقريبًا
    m = PARTY_PATTERN.search(text)
    if m:
        party = re.sub(r"\s+", " ", m.group(1)).strip(" :،.")
        party = re.sub(r"\s+(ضد|بين|لفائدة|لصالح)$", "", party)
        if 3 <= len(party) <= 60:
            result.party = party
            result.reasons.append(f"طرف محتمل (ثقة منخفضة): {party}")
            score += 0.03

    # 5) المجلس التابع، القسم/الغرفة، طبيعة القضية
    if result.court in COURT_PARENT:
        result.council = COURT_PARENT[result.court]
    elif result.court != UNKNOWN_COURT:
        result.council = result.court
    for section_name, patterns in SECTIONS:
        if any(normalize_text(p) in haystack for p in patterns):
            result.section = section_name
            result.nature = NATURE_BY_SECTION.get(section_name, "")
            result.reasons.append(f"قسم/غرفة: {section_name}")
            score += 0.05
            break

    # 6) الموكل والخصم والمحامي والأدوار والتواريخ
    parties = extract_parties(text)
    result.client = parties["client"]
    result.client_role = parties["client_role"]
    result.opponent = parties["opponent"]
    result.lawyer = parties["lawyer"]
    if result.client:
        result.reasons.append(f"موكل (عبارة تأسس/تمثيل): {result.client}")
        score += 0.10
    result.doc_date, result.hearing_date = extract_dates(text)

    result.confidence = round(min(score, 1.0), 2)
    return result


# ---------------------------------------------------------------------------
# الجرد والنسخ والتقرير
# ---------------------------------------------------------------------------
@dataclass
class FileRecord:
    source: Path
    size: int
    sha256: str = ""
    extract_method: str = ""
    classification: Classification = field(default_factory=Classification)
    status: str = ""                 # مصنف / للمراجعة / مكرر / خطأ
    destination: str = ""
    duplicate_of: str = ""
    force_review: bool = False       # مثلًا: فشل Mistral OCR رغم تفعيله
    text: str = ""                   # نص مستخرج (للبحث والبطاقات)
    new_name: str = ""               # اسم النسخة المرتبة


def sha256_of(path: Path, chunk: int = 1024 * 1024) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            data = fh.read(chunk)
            if not data:
                break
            h.update(data)
    return h.hexdigest()


def safe_component(name: str) -> str:
    name = re.sub(r'[\\/:*?"<>|]', "-", name).strip(" .")
    return name or "غير محدد"


def unique_dest(dest_dir: Path, filename: str) -> Path:
    candidate = dest_dir / filename
    if not candidate.exists():
        return candidate
    stem, suffix = Path(filename).stem, Path(filename).suffix
    for i in range(2, 10000):
        candidate = dest_dir / f"{stem} ({i}){suffix}"
        if not candidate.exists():
            return candidate
    raise RuntimeError("تعذّر إيجاد اسم وجهة فريد")


def organize(source: Path, dest: Path, dry_run: bool = False,
             progress=None, mistral_ocr: bool = False,
             mistral_transport=None, waraqa: bool = True) -> list[FileRecord]:
    """
    يجرد source دون لمسه، وينسخ إلى dest:
      dest/المحكمة/رقم القضية/نوع الوثيقة/الملف
      dest/للمراجعة/الملف            (عند الشك)
    المكرر (نفس Hash) لا يُنسخ ثانية ويُسجَّل في التقرير.

    waraqa=True افتراضيًا: OCR محلي للصور والممسوحات بلا نص، دون
    إنترنت بعد تنزيل النماذج أول مرة ودون مفاتيح؛ غياب الحزمة لا
    يوقف العمل. mistral_ocr=False افتراضيًا (محلي 100%). عند تفعيله صراحة، الملفات
    بلا نص قابل للاستخراج فقط تُرسَل إلى Mistral OCR؛ وأي فشل (مفتاح
    غائب/غير صالح، شبكة، حد معدل، حجم) يضع الملف في «للمراجعة» مع
    السبب في التقرير دون إيقاف العمل. mistral_transport للاختبارات فقط.
    """
    global WARAQA_ENABLED
    WARAQA_ENABLED = waraqa
    source, dest = Path(source), Path(dest)
    if not source.is_dir():
        raise ValueError(f"مجلد المصدر غير موجود: {source}")
    if dest.resolve() == source.resolve() or source.resolve() in dest.resolve().parents:
        raise ValueError("مجلد الوجهة لا يجب أن يكون داخل مجلد المصدر أو نفسه")

    # ذاكرة نصوص مستخرجة: إعادة التشغيل لا تعيد OCR للملفات نفسها
    cache_path = dest / REPORTS_DIR / "نصوص-مستخرجة.jsonl"
    text_cache: dict[str, tuple[str, str]] = {}
    if cache_path.exists():
        for line in cache_path.read_text(encoding="utf-8").splitlines():
            try:
                item = json.loads(line)
                text_cache[item["sha256"]] = (item["text"], item["how"])
            except (json.JSONDecodeError, KeyError):
                continue

    # جرد متداخل كامل: كل المجلدات الفرعية مهما عمقها (rglob).
    # الملفات غير المدعومة تُسجَّل في التقرير بحالة «غير مدعوم»
    # بدل تخطيها بصمت، حتى لا يظن المستعمل أن كل شيء أُرشف.
    files = sorted(
        p for p in source.rglob("*")
        if p.is_file()
        and not p.name.startswith("~$") and not p.name.startswith(".")
    )
    records: list[FileRecord] = []
    seen_hashes: dict[str, Path] = {}

    for idx, path in enumerate(files, 1):
        if progress:
            progress(idx, len(files), path)
        rec = FileRecord(source=path, size=path.stat().st_size)
        if path.suffix.lower() not in SUPPORTED_EXTS:
            rec.status = "غير مدعوم"
            rec.classification.review_reason = (
                f"امتداد غير مدعوم ({path.suffix or 'بلا امتداد'}) — "
                "لم يُنسخ ولم يُحذف، يبقى في مكانه الأصلي")
            rec.extract_method = "لم تُقرأ: نوع ملف خارج قائمة المدعومة"
            records.append(rec)
            continue
        try:
            rec.sha256 = sha256_of(path)
        except OSError as exc:
            rec.status = "خطأ"
            rec.extract_method = f"تعذّرت القراءة: {exc}"
            records.append(rec)
            continue

        if rec.sha256 in seen_hashes:
            rec.status = "مكرر"
            rec.duplicate_of = str(seen_hashes[rec.sha256])
            records.append(rec)
            continue
        seen_hashes[rec.sha256] = path

        if rec.sha256 in text_cache:
            text, how = text_cache[rec.sha256]
        else:
            text, how = extract_text(path)
            text_cache[rec.sha256] = (text, how)
        if mistral_ocr and needs_mistral_fallback(path, text):
            try:
                text = mistral_ocr_text(path, transport=mistral_transport)
                how = (f"Mistral OCR ({MISTRAL_OCR_MODEL}) — "
                       "أُرسلت الوثيقة إلى Mistral بطلب صريح")
            except MistralOCRError as exc:
                # فشل Mistral لا يوقف العمل: الملف للمراجعة مع السبب
                rec.force_review = True
                how = f"{how}؛ Mistral OCR: {exc}"
            except Exception as exc:  # noqa: BLE001 — أي فشل آخر بلطف
                rec.force_review = True
                how = f"{how}؛ Mistral OCR: خطأ غير متوقع ({type(exc).__name__})"
        rec.extract_method = how
        rec.text = text[:20000]
        rec.classification = classify(text, path.name)
        cls = rec.classification

        records.append(rec)

    if not dry_run:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        with open(cache_path, "w", encoding="utf-8") as fh:
            for digest, (cached_text, cached_how) in text_cache.items():
                fh.write(json.dumps(
                    {"sha256": digest, "text": cached_text, "how": cached_how},
                    ensure_ascii=False) + "\n")

    # ربط وثائق بلا موكل بقضية موجودة عند تطابق قوي (رقم قضية + محكمة)
    registry = {}
    for rec in records:
        c = rec.classification
        if c.client and c.case_number != UNKNOWN_CASE and c.court != UNKNOWN_COURT:
            registry.setdefault((c.case_number, c.court), c)
    for rec in records:
        c = rec.classification
        if (not c.client and c.case_number != UNKNOWN_CASE
                and (c.case_number, c.court) in registry):
            known = registry[(c.case_number, c.court)]
            c.client = known.client
            c.section = c.section or known.section
            c.council = c.council or known.council
            c.reasons.append("موكل مربوط بتطابق رقم القضية والمحكمة مع وثيقة مؤكدة")

    for rec in records:
        if rec.status in ("مكرر", "خطأ", "غير مدعوم"):
            continue
        path, text, cls = rec.source, rec.text, rec.classification
        # بنية: مجلس ← محكمة ← قسم ← موكل ← قضية/سنة ← فئة وثيقة
        # والمراجعة مصنفة حسب السبب. لا حذف ولا تخمين.
        if len(text.strip()) < 20:
            rec.status = "للمراجعة"
            cls.review_reason = "غير مقروءة أو بلا نص مستخرج"
            target_dir = dest / REVIEW_UNREADABLE
        elif cls.case_number == UNKNOWN_CASE:
            rec.status = "للمراجعة"
            cls.review_reason = "بدون رقم قضية معلوم"
            target_dir = dest / REVIEW_NO_CASE
        elif not cls.client:
            rec.status = "للمراجعة"
            cls.review_reason = "بدون اسم موكل مؤكد بعبارة تأسس/تمثيل"
            target_dir = dest / REVIEW_NO_CLIENT
        elif cls.court == UNKNOWN_COURT or cls.needs_review or rec.force_review:
            rec.status = "للمراجعة"
            cls.review_reason = "محكمة غير مؤكدة أو ثقة ضعيفة"
            target_dir = dest / REVIEW_NEEDS
        else:
            rec.status = "مصنف"
            case_folder = safe_component(cls.case_number).replace("/", "-")
            target_dir = (dest / COUNCILS_DIR / safe_component(cls.council)
                          / safe_component(cls.court)
                          / safe_component(cls.section or UNKNOWN_SECTION)
                          / safe_component(cls.client)
                          / case_folder
                          / DOC_CATEGORY.get(cls.doc_type, "09-وثائق-أخرى"))

        rec.new_name = proposed_name(path, cls)
        if dry_run:
            rec.destination = str(target_dir / rec.new_name)
        else:
            target_dir.mkdir(parents=True, exist_ok=True)
            target = unique_dest(target_dir, rec.new_name)
            shutil.copy2(path, target)   # نسخ فقط — الأصل لا يُلمس
            rec.destination = str(target)
            rec.new_name = target.name

    return records


def proposed_name(path: Path, cls: Classification) -> str:
    """YYYY-MM-DD_نوع_الموكل_رقم-القضية_الجهة.ext — الحقول المجهولة تُحذف."""
    parts = []
    if cls.doc_date:
        parts.append(cls.doc_date)
    if cls.doc_type != UNKNOWN_TYPE:
        parts.append(cls.doc_type.replace(" ", "-"))
    if cls.client:
        parts.append(cls.client.replace(" ", "-"))
    if cls.case_number != UNKNOWN_CASE:
        parts.append(cls.case_number.replace("/", "-"))
    if cls.court != UNKNOWN_COURT:
        parts.append(cls.court.replace(" ", "-"))
    if len(parts) < 2:
        return path.name
    return safe_component("_".join(parts)) + path.suffix.lower()


def write_office_outputs(records: list[FileRecord], dest: Path) -> dict:
    """
    مكتب منظم: بطاقة ومتابعة لكل قضية مصنفة، فهرس رئيسي، تنبيهات
    جلسات، وثائق ناقصة، وفهرس بحث نصي. كلها محلية Markdown/CSV/HTML.
    """
    dest.mkdir(parents=True, exist_ok=True)
    cases: dict[str, list[FileRecord]] = {}
    for r in records:
        if r.status == "مصنف":
            key = str(Path(r.destination).parent.parent)
            cases.setdefault(key, []).append(r)

    today = datetime.now().strftime("%Y-%m-%d")
    alerts, index_rows = [], []
    for case_dir, recs in sorted(cases.items()):
        c = recs[0].classification
        card_dir = Path(case_dir) / "00-بطاقة-القضية"
        follow_dir = Path(case_dir) / "01-المتابعة"
        card_dir.mkdir(parents=True, exist_ok=True)
        follow_dir.mkdir(parents=True, exist_ok=True)
        types = sorted({r.classification.doc_type for r in recs})
        missing = []
        if "أحكام وقرارات" not in types:
            missing.append("لا حكم/قرار في الوثائق المتاحة")
        if "عرائض" not in types and "مذكرات" not in types:
            missing.append("لا عريضة/مذكرة في الوثائق المتاحة")
        if not c.opponent:
            missing.append("الخصم غير مستخرج")
        if not c.section:
            missing.append("القسم/الغرفة غير مستخرج")
        hearings = sorted({r.classification.hearing_date for r in recs
                           if r.classification.hearing_date})
        future = [h for h in hearings if h >= today]
        for h in future:
            alerts.append((h, c.client, c.case_number, c.court))
        docs_list = "\n".join(
            f"- {r.new_name} ({r.classification.doc_type}"
            f"{'، ' + r.classification.doc_date if r.classification.doc_date else ''})"
            for r in recs)
        card = f"""# بطاقة تعريف القضية

- رقم القضية: {c.case_number}
- طبيعة القضية: {c.nature or 'غير محددة في الوثائق'}
- المجلس القضائي: {c.council}
- المحكمة: {c.court}
- القسم/الغرفة: {c.section or 'غير محدد في الوثائق'}
- الموكل: {c.client}{f' ({c.client_role})' if c.client_role else ''}
- الخصم: {c.opponent or 'غير مستخرج'}
- المحامي المتأسس: {c.lawyer or 'غير مستخرج'}
- عدد الوثائق: {len(recs)}
- أنواع الوثائق: {'، '.join(types)}

## الوثائق
{docs_list}

## بيانات ناقصة تحتاج مراجعة
{chr(10).join('- ' + m for m in missing) or '- لا نقص ظاهر'}

> بيانات مستخرجة آليًا من الوثائق، تحتاج مراجعة المحامي قبل الاعتماد.
"""
        (card_dir / "بطاقة-تعريف-القضية.md").write_text(card, encoding="utf-8")
        timeline = "\n".join(
            f"| {r.classification.doc_date or 'غير مؤرخ'} | "
            f"{r.classification.doc_type} | {r.new_name} |"
            for r in sorted(recs, key=lambda x: x.classification.doc_date or "9999"))
        follow = f"""# متابعة القضية

## بيانات القضية
- الموكل: {c.client}
- الخصم: {c.opponent or 'غير مستخرج'}
- المحكمة: {c.court} — {c.section or 'قسم غير محدد'}
- رقم القضية: {c.case_number}

## التسلسل الزمني للوثائق
| التاريخ | نوع الوثيقة | الملف |
|---|---|---|
{timeline}

## الجلسة القادمة
{('أقرب تاريخ جلسة مستخرج: ' + future[0]) if future else 'غير محددة في الوثائق المتاحة'}

## وثائق أو معلومات ناقصة
{chr(10).join('- ' + m for m in missing) or '- لا نقص ظاهر'}

## سجل التحديث
| تاريخ التحديث | ما تم |
|---|---|
| {today} | إنشاء آلي من الأرشفة |
"""
        (follow_dir / "متابعة-القضية.md").write_text(follow, encoding="utf-8")
        index_rows.append({
            "الموكل": c.client, "المجلس": c.council, "المحكمة": c.court,
            "القسم": c.section or UNKNOWN_SECTION,
            "رقم القضية": c.case_number, "الطبيعة": c.nature,
            "الخصم": c.opponent, "عدد الوثائق": len(recs),
            "الجلسة القادمة": future[0] if future else "",
            "الحالة": "ناقص" if missing else "مكتمل ظاهريًا",
            "مسار القضية": case_dir,
        })

    reports = dest / REPORTS_DIR
    reports.mkdir(parents=True, exist_ok=True)
    index_csv = reports / "فهرس-القضايا-الرئيسي.csv"
    with open(index_csv, "w", newline="", encoding="utf-8-sig") as fh:
        fields = ["الموكل", "المجلس", "المحكمة", "القسم", "رقم القضية",
                  "الطبيعة", "الخصم", "عدد الوثائق", "الجلسة القادمة",
                  "الحالة", "مسار القضية"]
        writer = csv.DictWriter(fh, fieldnames=fields)
        writer.writeheader()
        writer.writerows(index_rows)
    alerts_path = reports / "تنبيهات-الجلسات.md"
    alerts_path.write_text(
        "# تنبيهات جلسات قادمة مستخرجة من الوثائق\n\n"
        + ("\n".join(f"- {h}: قضية {n} — {court}" for h, _cl, n, court
                     in sorted(alerts))
           or "لا تواريخ جلسات قادمة مستخرجة من الوثائق المتاحة.")
        + "\n\n> تواريخ مستخرجة آليًا، تُتحقق منها قبل الاعتماد.\n",
        encoding="utf-8")
    search_path = reports / "فهرس-بحث.jsonl"
    with open(search_path, "w", encoding="utf-8") as fh:
        for r in records:
            if r.text.strip():
                fh.write(json.dumps(
                    {"file": r.destination, "name": r.new_name,
                     "status": r.status, "text": r.text[:8000]},
                    ensure_ascii=False) + "\n")
    return {"cases": len(cases), "alerts": len(alerts),
            "index": str(index_csv), "search": str(search_path)}


def search_archive(dest: Path, query: str) -> list[str]:
    """بحث نصي محلي في فهرس الأرشيف المنظم."""
    index = Path(dest) / REPORTS_DIR / "فهرس-بحث.jsonl"
    if not index.exists():
        return []
    needle = normalize_text(query)
    hits = []
    for line in index.read_text(encoding="utf-8").splitlines():
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            continue
        if needle in normalize_text(item.get("text", "")) or \
                needle in normalize_text(item.get("name", "")):
            hits.append(item.get("file", ""))
    return hits


def summarize(records: list[FileRecord]) -> dict:
    return {
        "المجموع": len(records),
        "مصنف": sum(1 for r in records if r.status == "مصنف"),
        "للمراجعة": sum(1 for r in records if r.status == "للمراجعة"),
        "مكرر": sum(1 for r in records if r.status == "مكرر"),
        "غير مدعوم": sum(1 for r in records if r.status == "غير مدعوم"),
        "خطأ": sum(1 for r in records if r.status == "خطأ"),
    }


def write_reports(records: list[FileRecord], dest: Path,
                  source: Path, dry_run: bool) -> tuple[Path, Path]:
    dest.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    csv_path = dest / f"تقرير-الأرشفة-{stamp}.csv"
    html_path = dest / f"تقرير-الأرشفة-{stamp}.html"
    summary = summarize(records)

    with open(csv_path, "w", newline="", encoding="utf-8-sig") as fh:
        writer = csv.writer(fh)
        writer.writerow(["الملف الأصلي", "الحالة", "سبب المراجعة", "المجلس",
                         "المحكمة", "القسم", "الموكل", "الخصم", "رقم القضية",
                         "طبيعة القضية", "نوع الوثيقة", "تاريخ الوثيقة",
                         "تاريخ الجلسة", "الثقة", "الاسم الجديد", "الوجهة",
                         "مكرر من", "طريقة الاستخراج", "الحجم (بايت)", "SHA-256"])
        for r in records:
            c = r.classification
            writer.writerow([str(r.source), r.status, c.review_reason,
                             c.council, c.court, c.section, c.client,
                             c.opponent, c.case_number, c.nature, c.doc_type,
                             c.doc_date, c.hearing_date, c.confidence,
                             r.new_name, r.destination, r.duplicate_of,
                             r.extract_method, r.size, r.sha256])

    rows = []
    for r in records:
        c = r.classification
        rows.append(
            "<tr>"
            f"<td>{html.escape(r.source.name)}</td>"
            f"<td>{html.escape(r.status)}</td>"
            f"<td>{html.escape(c.court)}</td>"
            f"<td dir='ltr'>{html.escape(c.case_number)}</td>"
            f"<td>{html.escape(c.doc_type)}</td>"
            f"<td>{html.escape(c.party)}</td>"
            f"<td>{c.confidence:.0%}</td>"
            f"<td>{html.escape(r.destination or r.duplicate_of)}</td>"
            f"<td>{html.escape(r.extract_method)}</td>"
            "</tr>"
        )
    summary_html = " · ".join(f"{k}: <b>{v}</b>" for k, v in summary.items())
    html_doc = f"""<!DOCTYPE html>
<html lang="ar" dir="rtl"><head><meta charset="utf-8">
<title>تقرير الأرشفة</title>
<style>
body{{font-family:'Segoe UI',Tahoma,Arial,sans-serif;margin:24px;color:#1a1a2e}}
h1{{color:#16213e}} table{{border-collapse:collapse;width:100%;font-size:14px}}
th,td{{border:1px solid #ccc;padding:6px 8px;text-align:right}}
th{{background:#16213e;color:#d4af37}} tr:nth-child(even){{background:#f4f4f8}}
.meta{{background:#f4f4f8;padding:12px;border-radius:8px;margin-bottom:16px}}
</style></head><body>
<h1>تقرير أرشفة ملفات المكتب</h1>
<div class="meta">
<p>المصدر: {html.escape(str(source))}<br>
الوجهة: {html.escape(str(dest))}<br>
التاريخ: {datetime.now().strftime('%Y-%m-%d %H:%M')}{' — <b>تجربة دون نسخ (dry-run)</b>' if dry_run else ''}</p>
<p>{summary_html}</p>
<p>الأصل لم يُلمس: تم النسخ فقط. المكرر لم يُنسخ ثانية. المشكوك فيه في مجلد «{REVIEW_DIR}».</p>
</div>
<table><thead><tr><th>الملف</th><th>الحالة</th><th>المحكمة</th><th>رقم القضية</th>
<th>النوع</th><th>طرف محتمل</th><th>الثقة</th><th>الوجهة / مكرر من</th><th>الاستخراج</th>
</tr></thead><tbody>{''.join(rows)}</tbody></table>
</body></html>"""
    html_path.write_text(html_doc, encoding="utf-8")
    return csv_path, html_path


# ---------------------------------------------------------------------------
# سطر الأوامر
# ---------------------------------------------------------------------------
def run_cli(args: argparse.Namespace) -> int:
    source, dest = Path(args.source), Path(args.dest)

    def progress(i, total, path):
        print(f"[{i}/{total}] {path.name}")

    if args.mistral_ocr:
        print(MISTRAL_WARNING)
        if not os.environ.get(MISTRAL_API_KEY_ENV, "").strip():
            print(f"تنبيه: {MISTRAL_API_KEY_ENV} غير مضبوط — الملفات بلا نص "
                  "ستذهب إلى «للمراجعة» مع ذكر السبب، وباقي العمل محلي "
                  "كالمعتاد. اضبط المفتاح في متغيرات البيئة (لا ترسله في "
                  "المحادثة) ثم أعد التشغيل.")
    records = organize(source, dest, dry_run=args.dry_run, progress=progress,
                       mistral_ocr=args.mistral_ocr,
                       waraqa=not args.no_waraqa)
    csv_path, html_path = write_reports(records, dest, source, args.dry_run)
    if not args.dry_run:
        office = write_office_outputs(records, dest)
        print(f"قضايا مصنفة ببطاقة ومتابعة: {office['cases']} — "
              f"تنبيهات جلسات: {office['alerts']}")
        print(f"فهرس القضايا الرئيسي: {office['index']}")
    summary = summarize(records)
    print("\n=== الملخص ===")
    for key, value in summary.items():
        print(f"{key}: {value}")
    print(f"تقرير CSV : {csv_path}")
    print(f"تقرير HTML: {html_path}")
    if args.no_waraqa and not tesseract_available() and not args.mistral_ocr:
        print("ملاحظة: Waraqa معطَّل وtesseract غير مثبّت — الصور "
              "والممسوحات بلا OCR ستذهب غالبًا إلى «للمراجعة».")
    elif not args.no_waraqa and not waraqa_available():
        print("ملاحظة: حزمة waraqa غير مثبّتة — الصور والممسوحات بلا "
              "OCR محلي ستذهب غالبًا إلى «للمراجعة». ثبّتها بـ: "
              "pip install waraqa")
    return 0


# ---------------------------------------------------------------------------
# الواجهة الرسومية (tkinter)
# ---------------------------------------------------------------------------
def _gui_text(text: str) -> str:
    """تشكيل العربية لعرضها في واجهة tkinter على Linux.

    Tk على Linux لا يشكّل الحروف العربية ولا يطبّق اتجاه RTL، فتظهر
    الحروف منفصلة ومقلوبة. arabic-reshaper يصل الحروف وpython-bidi
    يرتبها بصريًا. يُستعمل للعرض في الواجهة فقط: لا يمسّ منطق التصنيف
    ولا أسماء الملفات والمجلدات ولا التقارير. على Windows يعرض Tk
    العربية سليمًا أصلًا، فلا تشكيل حتى لا ينعكس النص مرتين. إن غابت
    الحزمتان ترجع الواجهة بالنص الأصلي دون توقف.
    """
    if not sys.platform.startswith("linux"):
        return text
    try:
        import arabic_reshaper
        from bidi.algorithm import get_display
    except ImportError:
        return text
    return get_display(arabic_reshaper.reshape(text))


def run_gui() -> int:
    try:
        import tkinter as tk
        from tkinter import filedialog, messagebox, ttk
    except ImportError:
        print("tkinter غير متوفر. استعمل وضع سطر الأوامر: "
              "python app.py --cli --source SRC --dest DST", file=sys.stderr)
        return 2

    root = tk.Tk()
    root.title(_gui_text(f"{APP_NAME} — {VERSION}"))
    root.geometry("760x560")
    root.minsize(640, 480)

    style = ttk.Style()
    try:
        style.theme_use("clam")
    except tk.TclError:
        pass

    src_var, dst_var = tk.StringVar(), tk.StringVar()
    dry_var = tk.BooleanVar(value=True)  # التجربة أولًا افتراضيًا
    mistral_var = tk.BooleanVar(value=False)  # Mistral OCR مطفأ افتراضيًا
    waraqa_var = tk.BooleanVar(value=True)    # Waraqa المحلي مفعَّل افتراضيًا

    frame = ttk.Frame(root, padding=16)
    frame.pack(fill="both", expand=True)
    frame.columnconfigure(1, weight=1)

    ttk.Label(frame, text=_gui_text(APP_NAME), font=("", 16, "bold")).grid(
        row=0, column=0, columnspan=3, pady=(0, 4))
    ttk.Label(frame, text=_gui_text("يشتغل محليًا دون إنترنت افتراضيًا. الأصل لا يُلمس: "
                          "نسخ فقط، والمشكوك فيه يذهب إلى «للمراجعة»."),
              wraplength=700).grid(row=1, column=0, columnspan=3, pady=(0, 14))

    def pick(var, title):
        chosen = filedialog.askdirectory(title=_gui_text(title))
        if chosen:
            var.set(chosen)

    ttk.Label(frame, text=_gui_text("مجلد المصدر (الملفات المبعثرة):")).grid(
        row=2, column=0, sticky="e", pady=4)
    ttk.Entry(frame, textvariable=src_var).grid(row=2, column=1, sticky="ew", pady=4)
    ttk.Button(frame, text=_gui_text("اختيار…"),
               command=lambda: pick(src_var, "اختر مجلد المصدر")).grid(
        row=2, column=2, padx=6)

    ttk.Label(frame, text=_gui_text("مجلد الوجهة (الأرشيف المنظم):")).grid(
        row=3, column=0, sticky="e", pady=4)
    ttk.Entry(frame, textvariable=dst_var).grid(row=3, column=1, sticky="ew", pady=4)
    ttk.Button(frame, text=_gui_text("اختيار…"),
               command=lambda: pick(dst_var, "اختر مجلد الوجهة")).grid(
        row=3, column=2, padx=6)

    ttk.Checkbutton(frame, text=_gui_text("تجربة دون نسخ فعلي (dry-run) — يُنصح بها أولًا"),
                    variable=dry_var).grid(row=4, column=0, columnspan=3,
                                           sticky="w", pady=(8, 2))

    ttk.Checkbutton(
        frame,
        text=_gui_text("OCR محلي بـ Waraqa للصور والممسوحات بلا نص (دون إنترنت "
             "بعد تنزيل النماذج أول مرة، ودون مفاتيح)"),
        variable=waraqa_var).grid(row=5, column=0, columnspan=3,
                                  sticky="w", pady=(2, 2))

    ttk.Checkbutton(
        frame,
        text=_gui_text("Mistral OCR للملفات بلا نص فقط (اختياري — يرسلها إلى خوادم "
             "Mistral؛ لملفات موكلي الزملاء يلزم موافقتهم الكتابية)"),
        variable=mistral_var).grid(row=6, column=0, columnspan=3,
                                   sticky="w", pady=(2, 8))

    progress_bar = ttk.Progressbar(frame, mode="determinate")
    progress_bar.grid(row=7, column=0, columnspan=3, sticky="ew", pady=6)

    log = tk.Text(frame, height=14, wrap="word")
    log.grid(row=8, column=0, columnspan=3, sticky="nsew", pady=6)
    log.tag_configure("rtl", justify="right")
    frame.rowconfigure(8, weight=1)

    def say(message: str):
        log.insert("end", _gui_text(message) + "\n", "rtl")
        log.see("end")
        root.update_idletasks()

    def start():
        source, dest = src_var.get().strip(), dst_var.get().strip()
        if not source or not dest:
            messagebox.showwarning(_gui_text(APP_NAME), _gui_text("اختر مجلد المصدر ومجلد الوجهة أولًا."))
            return
        if mistral_var.get():
            say(MISTRAL_WARNING)
            if not os.environ.get(MISTRAL_API_KEY_ENV, "").strip():
                say(f"تنبيه: {MISTRAL_API_KEY_ENV} غير مضبوط — الملفات بلا "
                    "نص ستذهب إلى «للمراجعة» مع ذكر السبب.")
        start_btn.config(state="disabled")
        try:
            def progress(i, total, path):
                progress_bar.config(maximum=total, value=i)
                say(f"[{i}/{total}] {path.name}")
            records = organize(Path(source), Path(dest),
                               dry_run=dry_var.get(), progress=progress,
                               mistral_ocr=mistral_var.get(),
                               waraqa=waraqa_var.get())
            csv_path, html_path = write_reports(
                records, Path(dest), Path(source), dry_var.get())
            if not dry_var.get():
                office = write_office_outputs(records, Path(dest))
                say(f"قضايا ببطاقة ومتابعة: {office['cases']} — "
                    f"تنبيهات جلسات: {office['alerts']}")
            summary = summarize(records)
            say("\n=== الملخص ===")
            for key, value in summary.items():
                say(f"{key}: {value}")
            say(f"التقرير: {html_path}")
            messagebox.showinfo(_gui_text(APP_NAME), _gui_text("انتهى العمل. راجع التقرير ومجلد «للمراجعة»."))
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror(_gui_text(APP_NAME), _gui_text(f"حدث خطأ:\n{exc}"))
            say(f"خطأ: {exc}")
        finally:
            start_btn.config(state="normal")

    start_btn = ttk.Button(frame, text=_gui_text("ابدأ الأرشفة"), command=start)
    start_btn.grid(row=9, column=0, columnspan=3, pady=10)

    if not waraqa_available():
        say("ملاحظة: حزمة waraqa غير مثبّتة — الصور والممسوحات ستذهب "
            "غالبًا إلى «للمراجعة» حتى تُثبَّت (pip install waraqa).")
    root.mainloop()
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=f"{APP_NAME} {VERSION} — أرشفة محلية دون إنترنت افتراضيًا")
    parser.add_argument("--cli", action="store_true", help="وضع سطر الأوامر")
    parser.add_argument("--source", help="مجلد المصدر")
    parser.add_argument("--dest", help="مجلد الوجهة")
    parser.add_argument("--dry-run", action="store_true",
                        help="تجربة: تصنيف وتقرير دون نسخ فعلي")
    parser.add_argument("--mistral-ocr", action="store_true",
                        help="اختياري ومطفأ افتراضيًا: إرسال الملفات بلا نص "
                             "قابل للاستخراج فقط (PDF ممسوح/صور) إلى "
                             "Mistral OCR لقراءتها. تحذير: هذا يرسل تلك "
                             "الوثائق إلى خوادم Mistral — لملفات موكلي "
                             "الزملاء يلزم موافقتهم الكتابية. المفتاح من "
                             "متغير البيئة MISTRAL_API_KEY حصرًا")
    parser.add_argument("--search", metavar="QUERY",
                        help="بحث نصي محلي في أرشيف منظم سابق "
                             "(يحتاج --dest لمجلد الأرشيف)")
    parser.add_argument("--no-waraqa", action="store_true",
                        help="تعطيل OCR المحلي بـ Waraqa للصور وPDF "
                             "الممسوح بلا نص (مفعَّل افتراضيًا؛ محلي "
                             "دون إنترنت بعد تنزيل النماذج أول مرة "
                             "ودون مفاتيح)")
    parser.add_argument("--version", action="version",
                        version=f"{APP_NAME} {VERSION}")
    args = parser.parse_args(argv)

    if args.search:
        if not args.dest:
            parser.error("--search يحتاج --dest لمجلد الأرشيف المنظم")
        hits = search_archive(Path(args.dest), args.search)
        print(f"نتائج: {len(hits)}")
        for hit in hits:
            print(hit)
        return 0
    if args.cli:
        if not args.source or not args.dest:
            parser.error("--cli يحتاج --source و --dest")
        return run_cli(args)
    return run_gui()


if __name__ == "__main__":
    raise SystemExit(main())
