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

مساعد Gemini البصري (Google) اختياري ومعطَّل افتراضيًا وثانوي:
القواعد المحلية هي الأصل، ولا يُستدعى إلا لملف ملتبس ذهب إلى
«للمراجعة»، وبعد معاينة دقيقة لما سيُرسَل وتحذير صريح وضغط
المستعمل لكل ملف على حدة. جوابه اقتراح فقط لا تصنيف نهائي إلا
بقبوله. المفتاح يدخله المستعمل بنفسه ويُحفظ مشفرًا في مخزن أسرار
النظام (DPAPI في Windows، وGNOME Keyring/KWallet في لينكس)، ولا
يُدمج أي مفتاح في البرنامج أبدًا ولا يُطبع في السجلات.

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
VERSION = "0.9.1"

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
# مساعد Gemini البصري (Google) — اختياري، معطَّل افتراضيًا، ثانوي
# عند الالتباس فقط. حلّ محل Nemotron في 0.9.0 بعد تعطل فحص الصور
# عند NVIDIA (503 متكرر) ونجاح Gemini على عينة وهمية مشوهة.
GEMINI_MODEL = "gemini-3.5-flash-lite"
GEMINI_URL = ("https://generativelanguage.googleapis.com/v1beta/models/"
              f"{GEMINI_MODEL}:generateContent")
GEMINI_API_KEY_ENV = "GEMINI_API_KEY"
GEMINI_TIMEOUT = 180
GEMINI_MAX_IMAGE_BYTES = 6 * 1024 * 1024
GEMINI_MAX_TEXT_CHARS = 6000
GEMINI_LOG_NAME = "سجل-مساعد-Gemini.csv"
GEMINI_WARNING = (
    "تحذير صريح: سيغادر محتوى هذا الملف جهازك إلى خوادم Google "
    "لفحصه بنموذج Gemini البصري بمفتاحك أنت، ضمن حصة مفتاحك "
    "وحدودها. فلا ترسل ملف موكل إلا بقرارك الواعي. "
    "لن يُرسَل شيء إلا بضغطك «إرسال الآن» لهذا الملف وحده، "
    "وجواب النموذج اقتراح فقط لا تصنيف نهائي إلا بقبولك."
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
# كل النسخ المكررة تُنسخ إلى هذا المجلد الواحد لتكون جاهزة للحذف
# بعد مراجعة المحامي بنفسه — التطبيق لا يحذف أي ملف تلقائيًا أبدًا.
DUPLICATES_DIR = "06-مكررات-جاهزة-للحذف-بعد-المراجعة"
CLIENT_REGISTRY = "سجل-الموكلين.csv"
# ترتيب الأرشيف (طلب أستاذي 2026-12-21): الهيئات الوطنية والمستقلة
# فروع مستقلة في الأعلى مرقمة بترتيبها، ثم بعدها المجالس القضائية
# بالولايات. الترقيم يضمن ظهور الترتيب نفسه في مستكشف الملفات.
BRANCH_SUPREME = "01-المحكمة العليا"
BRANCH_STATE_COUNCIL = "02-مجلس الدولة"
BRANCH_ADMIN_APPEAL = "03-المحاكم الإدارية للاستئناف"
BRANCH_COMMERCIAL = "04-المحاكم التجارية المتخصصة"
BRANCH_CONFLICT = "05-محكمة التنازع"
BRANCH_MILITARY = "06-القضاء العسكري"
COUNCILS_DIR = "07-المجالس القضائية"
BRANCH_ORDER = {
    BRANCH_SUPREME: 1, BRANCH_STATE_COUNCIL: 2, BRANCH_ADMIN_APPEAL: 3,
    BRANCH_COMMERCIAL: 4, BRANCH_CONFLICT: 5, BRANCH_MILITARY: 6,
    COUNCILS_DIR: 7,
}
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
    "محكمة بوينان": "مجلس قضاء البليدة",
    "محكمة الأربعاء": "مجلس قضاء البليدة",
    "محكمة أولاد يعيش": "مجلس قضاء البليدة",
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
    # غرف المحكمة العليا بأسمائها الرسمية (القانون العضوي 11-12)
    ("غرفة شؤون الأسرة والمواريث",
     ["غرفة شؤون الأسرة والمواريث", "غرفة شؤون الأسرة", "غرفة الأحوال الشخصية والمواريث"]),
    ("الغرفة التجارية والبحرية",
     ["الغرفة التجارية والبحرية", "الغرفة التجارية"]),
    ("غرفة الجنح والمخالفات", ["غرفة الجنح والمخالفات"]),
    ("الغرفة الجنائية", ["الغرفة الجنائية"]),
    ("الغرفة المختلطة", ["الغرفة المختلطة"]),
    ("الغرف المجتمعة", ["الغرف المجتمعة", "غرف مجتمعة", "الغرفة المجتمعة"]),
    # غرف مجلس الدولة مرقمة (خمس غرف) والمحكمة الإدارية للاستئناف غرف
    ("الغرفة الأولى", ["الغرفة الأولى", "الغرفة الاولى"]),
    ("الغرفة الثانية", ["الغرفة الثانية"]),
    ("الغرفة الثالثة", ["الغرفة الثالثة"]),
    ("الغرفة الرابعة", ["الغرفة الرابعة"]),
    ("الغرفة الخامسة", ["الغرفة الخامسة"]),
    ("قسم الجنح", ["قسم الجنح", "فرع الجنح"]),
    ("قسم المخالفات", ["قسم المخالفات"]),
    ("القسم المدني", ["القسم المدني", "الفرع المدني", "قسم المدني"]),
    ("قسم شؤون الأسرة", ["شؤون الأسرة", "شؤون الاسرة", "قسم الأسرة"]),
    ("القسم الاجتماعي", ["القسم الاجتماعي", "الفرع الاجتماعي"]),
    ("القسم العقاري", ["القسم العقاري", "الفرع العقاري"]),
    ("القسم التجاري", ["القسم التجاري", "الفرع التجاري"]),
    ("القسم الاستعجالي", ["القسم الاستعجالي", "قسم الاستعجالي", "الاستعجالي",
                           "قضاء الاستعجال", "قاضي الاستعجال",
                           "الأمور المستعجلة", "طلب وقف التنفيذ",
                           "وقف تنفيذ القرار"]),
    ("القسم العادي", ["القسم العادي", "قسم العادي", "الموضوع العادي"]),
    ("قسم الأحداث", ["قسم الأحداث", "قاضي الأحداث"]),
    ("القسم البحري", ["القسم البحري", "الفرع البحري"]),
    ("قسم تطبيق العقوبات",
     ["قسم تطبيق العقوبات", "قاضي تطبيق العقوبات"]),
    ("غرفة الاتهام", ["غرفة الاتهام"]),
    ("غرفة الأحداث", ["غرفة الأحداث"]),
    ("الغرفة الاستعجالية", ["الغرفة الاستعجالية"]),
    ("الغرفة البحرية", ["الغرفة البحرية"]),
    ("غرفة تطبيق العقوبات", ["غرفة تطبيق العقوبات"]),
    ("محكمة الجنايات الاستئنافية", ["محكمة الجنايات الاستئنافية"]),
    ("محكمة الجنايات الابتدائية",
     ["محكمة الجنايات الابتدائية", "محكمة الجنايات"]),
    ("قسم التحقيق", ["قسم التحقيق", "غرفة التحقيق", "قاضي التحقيق",
                       "مكتب التحقيق"]),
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
    "الغرفة الجزائية": "جزائية",
    "القسم المدني": "مدنية", "الغرفة المدنية": "مدنية",
    "قسم شؤون الأسرة": "أسرية", "غرفة شؤون الأسرة": "أسرية",
    "القسم الاجتماعي": "اجتماعية", "الغرفة الاجتماعية": "اجتماعية",
    "القسم العقاري": "عقارية", "الغرفة العقارية": "عقارية",
    "القسم التجاري": "تجارية", "الغرفة التجارية": "تجارية",
    "القسم الاستعجالي": "استعجالية", "القسم العادي": "إدارية",
    "الغرفة الإدارية": "إدارية", "قسم الأحداث": "أحداث",
    "غرفة الأحداث": "أحداث", "غرفة الاتهام": "تحقيق جزائي",
    "محكمة الجنايات الابتدائية": "جزائية (جنايات)",
    "محكمة الجنايات الاستئنافية": "جزائية (جنايات استئناف)",
    "الغرفة الجنائية": "جزائية (جنايات)",
    "غرفة الجنح والمخالفات": "جزائية (جنح ومخالفات)",
    "غرفة شؤون الأسرة والمواريث": "أسرية ومواريث",
    "الغرفة التجارية والبحرية": "تجارية وبحرية",
    "الغرفة المختلطة": "غرفة مختلطة", "الغرف المجتمعة": "غرف مجتمعة",
    "الغرفة الأولى": "إدارية", "الغرفة الثانية": "إدارية",
    "الغرفة الثالثة": "إدارية", "الغرفة الرابعة": "إدارية",
    "الغرفة الخامسة": "إدارية استعجالية",
    "القسم البحري": "بحرية", "الغرفة البحرية": "بحرية",
    "الغرفة الاستعجالية": "استعجالية",
    "قسم تطبيق العقوبات": "تطبيق العقوبات",
    "غرفة تطبيق العقوبات": "تطبيق العقوبات",
    "قسم التحقيق": "تحقيق جزائي",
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
    ("محكمة بئر مراد رايس", ["محكمة بئر مراد رايس", "محكمة بير مراد رايس",
                              "بئر مراد رايس", "بير مراد رايس",
                              "bir mourad rais"]),
    ("محكمة الشراقة", ["محكمة الشراقة", "الشراقة", "cheraga"]),
    ("محكمة الدار البيضاء", ["محكمة الدار البيضاء", "الدار البيضاء الجزائر"]),
    ("محكمة الرويبة", ["محكمة الرويبة", "الرويبة"]),
    ("مجلس قضاء البليدة", ["مجلس قضاء البليدة", "cour de blida"]),
    ("محكمة البليدة", ["محكمة البليدة"]),
    ("محكمة بوفاريك", ["محكمة بوفاريك", "بوفاريك"]),
    ("محكمة العفرون", ["محكمة العفرون", "العفرون"]),
    ("محكمة بوينان", ["محكمة بوينان", "بوينان", "bouinan"]),
    ("محكمة الأربعاء", ["محكمة الأربعاء", "الأربعاء البليدة", "larbaa"]),
    ("محكمة أولاد يعيش", ["محكمة أولاد يعيش", "أولاد يعيش", "ouled yaich"]),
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
    # المحكمة الإدارية للاستئناف هيئة مستقلة عن المحكمة الإدارية
    # الابتدائية، وتُلتقط من الترويسة أعلى الملف؛ ترتيبها قبل
    # «المحكمة الإدارية» لأن اسمها يتضمنه نصًا فيبتلعها البحث العادي.
    ("المحكمة الإدارية للاستئناف بالجزائر",
     ["المحكمة الإدارية للاستئناف بالجزائر",
      "المحكمة الادارية للاستئناف بالجزائر",
      "المحكمة الإدارية للاستئناف في الجزائر"]),
    ("المحكمة الإدارية للاستئناف بوهران",
     ["المحكمة الإدارية للاستئناف بوهران",
      "المحكمة الادارية للاستئناف بوهران"]),
    ("المحكمة الإدارية للاستئناف بقسنطينة",
     ["المحكمة الإدارية للاستئناف بقسنطينة",
      "المحكمة الادارية للاستئناف بقسنطينة"]),
    ("المحكمة الإدارية للاستئناف بورقلة",
     ["المحكمة الإدارية للاستئناف بورقلة",
      "المحكمة الادارية للاستئناف بورقلة"]),
    ("المحكمة الإدارية للاستئناف بتمنراست",
     ["المحكمة الإدارية للاستئناف بتمنراست",
      "المحكمة الادارية للاستئناف بتمنراست"]),
    ("المحكمة الإدارية للاستئناف ببشار",
     ["المحكمة الإدارية للاستئناف ببشار",
      "المحكمة الادارية للاستئناف ببشار"]),
    ("المحكمة الإدارية للاستئناف",
     ["المحكمة الإدارية للاستئناف", "المحكمة الادارية للاستئناف",
      "cour administrative d'appel"]),
    ("المحكمة الإدارية بالجزائر", ["المحكمة الإدارية بالجزائر",
                                    "المحكمة الادارية بالجزائر"]),
    ("المحكمة الإدارية بالبليدة", ["المحكمة الإدارية بالبليدة",
                                    "المحكمة الادارية بالبليدة"]),
    ("المحكمة الإدارية بتيبازة", ["المحكمة الإدارية بتيبازة",
                                   "المحكمة الادارية بتيبازة"]),
    ("المحكمة الإدارية ببومرداس", ["المحكمة الإدارية ببومرداس",
                                    "المحكمة الادارية ببومرداس"]),
    ("المحكمة الإدارية", ["المحكمة الإدارية", "المحكمة الادارية",
                           "tribunal administratif"]),
]


# ---------------------------------------------------------------------------
# هيئات مولّدة من القوائم الرسمية (بحث إنترنت 2026-12-21):
# 58 مجلسًا قضائيًا بمقر كل ولاية (القانون 22-07)، محكمة مقر المجلس،
# المحكمة الإدارية بكل ولاية، 6 محاكم إدارية للاستئناف،
# 12 محكمة تجارية متخصصة (المرسوم التنفيذي 23-53)،
# القضاء العسكري: محكمة عسكرية ومجلس استئناف عسكري بكل ناحية
# (البليدة، وهران، بشار، ورقلة، قسنطينة، تمنراست).
# ---------------------------------------------------------------------------
WILAYAS = ['أدرار', 'الشلف', 'الأغواط', 'أم البواقي', 'باتنة', 'بجاية', 'بسكرة', 'بشار', 'البليدة', 'البويرة', 'تمنراست', 'تبسة', 'تلمسان', 'تيارت', 'تيزي وزو', 'الجزائر', 'الجلفة', 'جيجل', 'سطيف', 'سعيدة', 'سكيكدة', 'سيدي بلعباس', 'عنابة', 'قالمة', 'قسنطينة', 'المدية', 'مستغانم', 'المسيلة', 'معسكر', 'ورقلة', 'وهران', 'البيض', 'إليزي', 'برج بوعريريج', 'بومرداس', 'الطارف', 'تندوف', 'تيسمسيلت', 'الوادي', 'خنشلة', 'سوق أهراس', 'تيبازة', 'ميلة', 'عين الدفلى', 'النعامة', 'عين تموشنت', 'غرداية', 'غليزان', 'تيميمون', 'برج باجي مختار', 'أولاد جلال', 'بني عباس', 'عين صالح', 'إن قزام', 'توقرت', 'جانت', 'المغير', 'المنيعة']
ADMIN_APPEAL_CITIES = ["الجزائر", "وهران", "قسنطينة", "ورقلة",
                       "تمنراست", "بشار"]
COMMERCIAL_CITIES = ["تلمسان", "الجزائر", "سطيف", "عنابة", "قسنطينة",
                     "مستغانم", "ورقلة", "بشار", "تمنراست", "الجلفة",
                     "البليدة", "وهران"]
MILITARY_CITIES = ["البليدة", "وهران", "بشار", "ورقلة", "قسنطينة",
                   "تمنراست"]


def _city_patterns(prefix: str, city: str) -> list[str]:
    return [f"{prefix} ب{city}", f"{prefix} ل{city}",
            f"{prefix} في {city}", f"{prefix} {city}"]


for _w in WILAYAS:
    COURTS.append((f"مجلس قضاء {_w}", [f"مجلس قضاء {_w}"]))
    if _w != "الجزائر":  # محاكم العاصمة بأسماء أحيائها، لا «محكمة الجزائر»
        COURTS.append((f"محكمة {_w}", [f"محكمة {_w}"]))
        COURT_PARENT.setdefault(f"محكمة {_w}", f"مجلس قضاء {_w}")
    COURTS.append((f"المحكمة الإدارية ب{_w}",
                   _city_patterns("المحكمة الإدارية", _w)
                   + _city_patterns("المحكمة الادارية", _w)))
for _c in ADMIN_APPEAL_CITIES:
    COURTS.append((f"المحكمة الإدارية للاستئناف ب{_c}",
                   _city_patterns("المحكمة الإدارية للاستئناف", _c)
                   + _city_patterns("المحكمة الادارية للاستئناف", _c)))
for _c in COMMERCIAL_CITIES:
    COURTS.append((f"المحكمة التجارية المتخصصة ب{_c}",
                   _city_patterns("المحكمة التجارية المتخصصة", _c)))
COURTS.append(("المحكمة التجارية المتخصصة",
               ["المحكمة التجارية المتخصصة"]))
for _c in MILITARY_CITIES:
    COURTS.append((f"مجلس الاستئناف العسكري ب{_c}",
                   _city_patterns("مجلس الاستئناف العسكري", _c)))
    COURTS.append((f"المحكمة العسكرية ب{_c}",
                   _city_patterns("المحكمة العسكرية", _c)))
COURTS.append(("مجلس الاستئناف العسكري", ["مجلس الاستئناف العسكري"]))
COURTS.append(("المحكمة العسكرية", ["المحكمة العسكرية"]))
COURTS.append(("محكمة التنازع", ["محكمة التنازع"]))
del _w, _c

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
        if ext == ".doc":
            return _extract_doc(path, max_chars)
        if ext == ".rtf":
            return _extract_rtf(path, max_chars)
        if ext in (".xlsx", ".xls"):
            return _extract_xlsx(path, max_chars)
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


def _xml_text(xml: str) -> str:
    """نص XML من نوع Word: مقاطع w:t مع سطر جديد عند نهاية كل فقرة."""
    tokens = re.findall(r"<w:t[^>]*>([^<]*)</w:t>|</w:p>", xml)
    parts, line = [], []
    for tok in tokens:
        if tok:
            line.append(html.unescape(tok))
        elif line:
            parts.append("".join(line))
            line = []
    if line:
        parts.append("".join(line))
    # صناديق النص تكرر محتواها في بديل احتياطي: حذف الأسطر المكررة متتالية
    deduped = [ln for i, ln in enumerate(parts)
               if i == 0 or ln.strip() != parts[i - 1].strip()]
    return "\n".join(deduped)


def _extract_docx(path: Path, max_chars: int) -> tuple[str, str]:
    """
    قراءة docx من أرشيفه مباشرة: الترويسات والتذييلات أولًا ثم المتن،
    لأن أسماء الأطراف في المذكرات كثيرًا ما تكون في ترويسة الصفحة
    أو في صندوق نص، وpython-docx لا يقرأها فتضيع الأطراف.
    """
    import zipfile
    try:
        with zipfile.ZipFile(path) as zf:
            names = zf.namelist()
            parts = []
            for part in sorted(n for n in names
                               if re.fullmatch(r"word/header\d*\.xml", n)):
                parts.append(_xml_text(zf.read(part).decode("utf-8", "ignore")))
            if "word/document.xml" in names:
                parts.append(_xml_text(
                    zf.read("word/document.xml").decode("utf-8", "ignore")))
            for part in sorted(n for n in names
                               if re.fullmatch(r"word/footer\d*\.xml", n)):
                parts.append(_xml_text(zf.read(part).decode("utf-8", "ignore")))
        text = "\n".join(p for p in parts if p.strip())
        if text.strip():
            return text[:max_chars], "docx (مع الترويسات)"
    except Exception:  # noqa: BLE001 — نرجع للبديل أسفله
        pass
    try:
        import docx  # python-docx
    except ImportError:
        return "", "تعذّرت قراءة docx"
    document = docx.Document(str(path))
    parts = [p.text for p in document.paragraphs]
    for table in document.tables:
        for row in table.rows:
            parts.extend(cell.text for cell in row.cells)
    return "\n".join(parts)[:max_chars], "docx"


def _extract_doc(path: Path, max_chars: int) -> tuple[str, str]:
    """
    ملف Word قديم (.doc ثنائي): استخراج تقريبي لمقاطع النص العربي
    UTF-16LE وcp1256. يكفي لالتقاط الأطراف ورقم القضية، ولا يدّعي
    استرجاع الوثيقة كاملة.
    """
    raw = path.read_bytes()
    runs = []
    # وحدات UTF-16LE: ASCII ولاّتيني ممتد (بايت عالٍ 00) وعربي (06)
    for m in re.finditer(
            rb"(?:[\x20-\x7e\xa0-\xff]\x00|[\x00-\xff]\x06|[\x0a\x0d]\x00){4,}",
            raw):
        try:
            runs.append(m.group(0).decode("utf-16le"))
        except UnicodeDecodeError:
            continue
    if not any("\u0621" <= ch <= "\u064a" for run in runs for ch in run):
        for m in re.finditer(rb"[\x20-\x7e\xc0-\xff]{8,}", raw):
            try:
                runs.append(m.group(0).decode("cp1256"))
            except UnicodeDecodeError:
                continue
    text = "\n".join(r.strip() for r in runs if r.strip())
    if len(text.strip()) >= 20:
        return text[:max_chars], "doc قديم (استخراج تقريبي)"
    return "", "تعذّرت قراءة doc القديم"


def _extract_rtf(path: Path, max_chars: int) -> tuple[str, str]:
    raw = path.read_bytes().decode("latin-1", "ignore")

    def _uni(m):
        code = int(m.group(1))
        return chr(code if code >= 0 else code + 65536)

    text = re.sub(r"\\u(-?\d+)\??", _uni, raw)
    text = re.sub(r"\\'([0-9a-fA-F]{2})",
                  lambda m: bytes([int(m.group(1), 16)]).decode(
                      "cp1256", "ignore"), text)
    text = re.sub(r"\\par\b", "\n", text)
    text = re.sub(r"\\[a-zA-Z]+-?\d* ?", " ", text)
    text = text.replace("{", " ").replace("}", " ")
    text = re.sub(r"[ \t]+", " ", text)
    if len(text.strip()) >= 20:
        return text[:max_chars], "rtf"
    return "", "تعذّرت قراءة rtf"


def _extract_xlsx(path: Path, max_chars: int) -> tuple[str, str]:
    import zipfile
    try:
        with zipfile.ZipFile(path) as zf:
            if "xl/sharedStrings.xml" not in zf.namelist():
                return "", "xlsx بلا نصوص مشتركة"
            xml = zf.read("xl/sharedStrings.xml").decode("utf-8", "ignore")
        text = "\n".join(html.unescape(t) for t in
                         re.findall(r"<t[^>]*>([^<]*)</t>", xml))
        if text.strip():
            return text[:max_chars], "xlsx"
    except Exception:  # noqa: BLE001
        pass
    return "", "تعذّرت قراءة xlsx (القديم .xls غير مقروء)"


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
    client_number: int = 0          # رقم الموكل في سجل المكتب (0 = غير مرقّم)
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


# اسم عربي محتمل: كلمتان إلى ست (اللقب والاسم و«بن...» كاملًا كما هو)
# كلمات الاسم في سطر واحد فقط: العبور لأسطر تالية يلوّث الاسم
# بكلمات الترويسة الموالية («الخصم»، «محكمة...»).
_NAME = r"([\u0621-\u064A]{2,}(?:[ \t]+[\u0621-\u064A]{2,}){1,5})"
# فاصل بين العبارة والاسم: نقطتان أو شرطة أو مسافة — «في حق: فلان»
# و«في حق فلان» صيغتان معًا في المذكرات، وغياب النقطتين كان سببًا
# رئيسيًا في ضياع اسم الموكل وذهاب الملف إلى «غير محدد».
_SEP = r"(?:\s*[:：\-–—]\s*|\s+)"
_TITLE = r"(?:السيد(?:ة)?|الآنسة|الاستاذ(?:ة)?|الأستاذ(?:ة)?)"
# كلمات تقطع الاسم: أدوار ووظائف تأتي بعد اسم الطرف في الترويسة
# («بن يوسف أمينة متهمة»، «مرابط كريم طرف مدني») فلا تدخل في الاسم.
_STOP_WORDS = {
    "ضد", "بين", "في", "من", "إلى", "الى", "على", "عن", "أن", "ان",
    "ما", "لا", "هو", "هي", "ذو", "ذات", "حيث", "بحضور", "ممثل",
    "ممثلا", "ممثلًا", "وكيله", "وكيلها", "وكيل", "القائم", "القائمة",
    "متهم", "متهمة", "المتهم", "المتهمة", "مدعي", "المدعي", "مدعية",
    "المدعية", "المدعى", "طرف", "الطرف", "مدني", "المدني", "ضحية",
    "الضحية", "شاكي", "الشاكي", "مستأنف", "المستأنف", "طالب",
    "الطالب", "مطلوب", "المطلوب", "محامي", "المحامي", "محامية",
    "المحامية", "بواسطة", "نيابة", "لحساب", "لفائدة", "لصالح",
    "موكل", "الموكل", "موكلنا", "النيابة", "الحق", "العام", "الخصم",
    "يلتمس", "تلتمس", "افتتحت", "حكمت", "قضت", "المحكمة", "مجلس",
    "قسم", "الغرفة", "جلسة", "قضية", "رقم",
}
_TITLES = {"السيد", "السيدة", "الآنسة", "الأستاذ", "الأستاذة",
           "الاستاذ", "الاستاذة"}


def _clean_name(raw: str) -> str:
    words = re.sub(r"\s+", " ", raw or "").strip(" :،.-–—").split()
    kept: list[str] = []
    for word in words:
        if not kept and word in _TITLES:
            continue
        if word in _STOP_WORDS:
            break
        kept.append(word)
    while kept and kept[-1] in ("بن", "ابن", "ولد", "بنت"):
        kept.pop()
    name = " ".join(kept[:6])
    # اسم من كلمة واحدة لا يكفي لإثبات موكل: يبقى للمراجعة بلا تخمين
    return name if len(kept) >= 2 and 3 <= len(name) <= 60 else ""


def _find_name(patterns: list[str], text: str) -> str:
    for pat in patterns:
        for m in re.finditer(pat, text):
            name = _clean_name(m.group(1))
            if name:
                return name
    return ""


_ROLES = ("المدعي", "المدعية", "المدعى عليه", "المدعى عليها", "المتهم",
          "المتهمة", "الضحية", "الطرف المدني", "الشاكي", "الشاكية",
          "المستأنف", "المستأنفة", "المستأنف عليه", "المستأنف عليها",
          "الطالب", "الطالبة", "المطلوب", "المطلوبة", "العارض",
          "المعروض ضده")


def extract_parties(text: str) -> dict:
    """
    الموكل من عبارة التأسس/التمثيل حصرًا: الاسم بعد «في حق» أو
    «الموكل» أو «موكلنا» أو «لفائدة» هو اسم الموكل كاملًا كما هو.
    الخصم من «ضد» أو من الدور المقابل. الأطراف المذكورة بأدوارها
    فقط (المدعي:/المتهم:) تُستخرج وتُعرض، لكنها لا تصبح موكلًا
    بالتخمين: تبقى للمراجعة بسبب يذكر الأطراف المعلومة.
    """
    out = {"client": "", "client_role": "", "opponent": "", "lawyer": "",
           "roles": {}}
    out["lawyer"] = _find_name([
        r"القائم(?:ة)?\s+في\s+حق(?:ه|ها)\s+" + _TITLE + r"\s+" + _NAME,
        r"وكيل(?:ه|ها)\s+" + _TITLE + r"\s+" + _NAME,
        r"الأستاذ(?:ة)?\s+" + _NAME + r"\s*(?:،|,)?\s*(?:متأسس|المحامي|محامي)",
        r"المحامي(?:ة)?\s+الأستاذ(?:ة)?\s+" + _NAME,
    ], text)
    out["client"] = _find_name([
        # تسمية صريحة للموكل
        r"(?:اسم\s+)?الموكل(?:ة)?" + _SEP + r"(?:" + _TITLE + r"\s+)?" + _NAME,
        r"موكل(?:نا|تي|ي|تنا)" + _SEP + r"(?:" + _TITLE + r"\s+)?" + _NAME,
        r"عن\s+الموكل(?:ة)?" + _SEP + r"(?:" + _TITLE + r"\s+)?" + _NAME,
        # عبارة التأسس: الاسم بعد «في حق» هو الموكل
        r"(?:متأسس(?:ة)?|تأسس(?:ت)?|قائم(?:ة)?)\s+في\s+حق" + _SEP
        + r"(?:" + _TITLE + r"\s+)?" + _NAME,
        r"في\s+حق" + _SEP + r"(?:" + _TITLE + r"\s+)?" + _NAME,
        r"(?:نيابة\s+عن|لحساب|لفائدة|لصالح)" + _SEP
        + r"(?:" + _TITLE + r"\s+)?" + _NAME,
        # الاسم قبل عبارة التمثيل: «فلان وكيله الأستاذ...»
        _NAME + r"\s*(?:،|,)?\s*وكيل(?:ه|ها)\s+" + _TITLE,
        _NAME + r"\s*(?:،|,)?\s*القائم(?:ة)?\s+في\s+حق(?:ه|ها)\s+" + _TITLE,
        _NAME + r"\s+بواسطة\s+(?:محامي(?:ه|ها)|" + _TITLE + r")",
    ], text)
    # الأطراف بأدوارها كما وردت في الترويسة
    for role in _ROLES:
        name = _find_name(
            [re.escape(role) + _SEP + r"(?:" + _TITLE + r"\s+)?" + _NAME],
            text)
        if name and name not in out["roles"].values():
            out["roles"][role] = name
    out["opponent"] = _find_name([
        r"(?:^|\s)ضد" + _SEP + r"(?:" + _TITLE + r"\s+)?" + _NAME,
        r"الخصم" + _SEP + r"(?:" + _TITLE + r"\s+)?" + _NAME,
    ], text)
    if not out["opponent"]:
        for role in ("المدعى عليه", "المدعى عليها", "المستأنف عليه",
                     "المستأنف عليها", "المطلوب", "المطلوبة",
                     "الطرف المدني", "المعروض ضده"):
            if role in out["roles"] and out["roles"][role] != out["client"]:
                out["opponent"] = out["roles"][role]
                break
    if out["opponent"] == out["client"]:
        out["opponent"] = ""
    if out["client"]:
        for role, name in out["roles"].items():
            if name == out["client"]:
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
        # تاريخ الجلسة ليس تاريخ الوثيقة: لا يُلتقط من سطر جلسة/تأجيل
        line_start = text.rfind("\n", 0, dm.start()) + 1
        line = text[line_start:dm.start()]
        if any(w in line for w in ("جلسة", "مؤجلة", "أُجلت", "اجلت",
                                   "تأجلت", "تاجلت")):
            continue
        doc_date = _norm_date(dm)
        if doc_date:
            break
    return doc_date, hearing


def _clean_for_extract(text: str) -> str:
    """
    توحيد قبل استخراج الأسماء والأرقام: نص PDF المستخرج كثيرًا ما
    يأتي بحروف عربية مقدَّمة الشكل (ﷲ-﷿) لا تطابق أنماط الأسماء،
    فتضيع الأطراف رغم وجودها. NFKC يعيدها حروفًا عادية مع إبقاء
    الاسم كما هو (لا تحويل ة/إ حتى لا يتغير اسم الموكل).
    """
    cleaned = unicodedata.normalize("NFKC", text or "")
    cleaned = cleaned.replace("ـ", "").replace("\x00", "/")
    return re.sub(r"[\u064B-\u0652]", "", cleaned)


def council_for_court(court: str) -> str:
    """الجهة التابعة لهيئة التسجيل، كما في منطق التصنيف المحلي."""
    if court in COURT_PARENT:
        return COURT_PARENT[court]
    if court.startswith("المحكمة الإدارية للاستئناف"):
        return "المحاكم الإدارية للاستئناف"
    if court.startswith("المحكمة الإدارية"):
        # المحكمة الإدارية الابتدائية داخل ولايتها: جهتها مجلس قضاء
        # ولايتها، فتظهر تحت فرع المجالس القضائية لا فرعًا مستقلًا.
        # بلا مدينة معلومة لا تخمين لولاية: تبقى «المحاكم الإدارية».
        city = court.removeprefix("المحكمة الإدارية").strip()
        city = city.removeprefix("ب").strip()
        if city in WILAYAS:
            return f"مجلس قضاء {city}"
        return "المحاكم الإدارية"
    if court.startswith(("المحكمة العسكرية", "مجلس الاستئناف العسكري")):
        return "القضاء العسكري"
    if court.startswith("المحكمة التجارية المتخصصة"):
        return "المحاكم التجارية المتخصصة"
    if court and court != UNKNOWN_COURT:
        return court
    return ""


def branch_for_court(court: str) -> str:
    """
    الفرع الأعلى في الأرشيف بترتيب أستاذي: الهيئات الوطنية
    والمستقلة أولًا فروعًا مستقلة (المحكمة العليا، مجلس الدولة،
    المحاكم الإدارية للاستئناف، المحاكم التجارية المتخصصة،
    محكمة التنازع، القضاء العسكري)، ثم المجالس القضائية بالولايات.
    """
    if court == "المحكمة العليا":
        return BRANCH_SUPREME
    if court == "مجلس الدولة":
        return BRANCH_STATE_COUNCIL
    if court.startswith("المحكمة الإدارية للاستئناف"):
        return BRANCH_ADMIN_APPEAL
    if court.startswith("المحكمة التجارية المتخصصة"):
        return BRANCH_COMMERCIAL
    if court == "محكمة التنازع":
        return BRANCH_CONFLICT
    if court.startswith(("المحكمة العسكرية", "مجلس الاستئناف العسكري")):
        return BRANCH_MILITARY
    return COUNCILS_DIR


def classified_parts(cls) -> list[str]:
    """
    مكوّنات مسار القضية المصنفة بترتيب الفروع المستقلة ثم الولايات:
    فرع مستقل ← (هيئة الفرع إن تعددت) ← قسم/غرفة ← موكل ← قضية
    ← فئة وثيقة، أو: المجالس القضائية ← مجلس الولاية ← محكمة
    ← قسم ← موكل ← قضية ← فئة وثيقة. الفرع الذي هو هيئة واحدة
    (العليا/مجلس الدولة/التنازع) لا يُكرَّر اسمها، وقسم غير مثبت
    بنص صريح لا يُخترع له مجلد «قسم غير محدد».
    """
    branch = branch_for_court(cls.court)
    parts = [branch]
    if branch == COUNCILS_DIR:
        council = cls.council or council_for_court(cls.court)
        if council:
            parts.append(council)
        if cls.court and cls.court != council:
            parts.append(cls.court)
    elif cls.court not in ("المحكمة العليا", "مجلس الدولة",
                           "محكمة التنازع"):
        parts.append(cls.court)
    if cls.section:
        parts.append(cls.section)
    client_folder = (f"{cls.client_number:03d}-{cls.client}"
                     if cls.client_number else cls.client)
    parts.append(client_folder)
    parts.append(cls.case_number.replace("/", "-"))
    parts.append(DOC_CATEGORY.get(cls.doc_type, "09-وثائق-أخرى"))
    return [safe_component(p) for p in parts if p]


def classify(text: str, filename: str = "") -> Classification:
    result = Classification()
    haystack = normalize_text(text)
    name_hay = normalize_text(filename)
    clean = _clean_for_extract(text)
    score = 0.0

    # 1) رقم القضية — أقوى إشارة (0.45)
    for pattern in CASE_PATTERNS:
        m = pattern.search(clean) or pattern.search(filename)
        if m:
            result.case_number = _format_case(m.group(1), m.group(2))
            result.reasons.append(f"رقم قضية: {result.case_number}")
            score += 0.45
            break

    # 2) الهيئة التي سُجلت فيها القضية — 0.35 (في النص) / 0.2 (الاسم)
    # الترويسة أعلى الملف هي المرجع: «مجلس قضاء عين الدفلى / محكمة
    # عين الدفلى / قسم الجنح» تعني أن الهيئة هي المحكمة والمجلس تابع،
    # و«المحكمة الإدارية للاستئناف» هيئة مستقلة لا محكمة إدارية عادية.
    # في الترويسة لا تُقبل إلا عبارة هيئة صريحة (محكمة/مجلس/المحكمة)
    # حتى لا يلتقط عنوان مكتب المحامي كأنه محكمة.
    def _court_matches(zone: str, explicit_only: bool):
        # (الهيئة، موضعها، طول العبارة) — الموضع يحسم: هيئة الترويسة
        # هي أول هيئة صريحة في أعلى الملف، وذكر هيئة أخرى لاحقًا في
        # الوقائع لا يسرق التصنيف. عند نفس الموضع تفوز العبارة الأطول
        # («المحكمة الإدارية للاستئناف» على «المحكمة الإدارية»).
        found = []
        for court_name, patterns in COURTS:
            best = None
            for pat in patterns:
                npat = normalize_text(pat)
                if explicit_only and not npat.startswith(
                        ("محكمه", "المحكمه", "مجلس")):
                    continue
                pos = zone.find(npat)
                if pos >= 0 and (best is None or pos < best[0]
                                 or (pos == best[0] and len(npat) > best[1])):
                    best = (pos, len(npat))
            if best:
                found.append((court_name, best[0], best[1]))
        return sorted(found, key=lambda x: (x[1], -x[2]))

    def _pick_court(found) -> str:
        if not found:
            return ""
        first, first_pos, _ = found[0]
        # «مجلس قضاء X / محكمة Y / قسم...» في الترويسة: الهيئة هي
        # المحكمة التابعة والمجلس جهتها، بشرط قربها من المجلس وأن
        # تكون فعلًا من محاكمه، لا ذكرًا لحكم درجة أولى في الوقائع.
        if first.startswith("مجلس قضاء"):
            for name, pos, _ln in found[1:]:
                between = _pick_court.zone[first_pos:pos]
                # غرفة/قسم بين المجلس والمحكمة المذكورة يعني أن
                # الهيئة هي المجلس، والمحكمة حكم درجة أولى في الوقائع
                if (name in COURT_PARENT
                        and COURT_PARENT[name] == first
                        and pos - first_pos <= 200
                        and "غرفه" not in between
                        and "قسم" not in between):
                    return name
        return first

    header_zone = haystack[:1200]
    _pick_court.zone = header_zone
    court_name = _pick_court(_court_matches(header_zone, explicit_only=True))
    court_in_text = bool(court_name)
    if not court_name:
        _pick_court.zone = haystack
        court_name = _pick_court(_court_matches(haystack, explicit_only=False))
        court_in_text = bool(court_name)
    if not court_name:
        _pick_court.zone = name_hay
        court_name = _pick_court(_court_matches(name_hay, explicit_only=False))
    if court_name:
        result.court = court_name
        result.reasons.append(f"هيئة التسجيل: {court_name}")
        score += 0.35 if court_in_text else 0.20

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
    m = PARTY_PATTERN.search(clean)
    if m:
        party = re.sub(r"\s+", " ", m.group(1)).strip(" :،.")
        party = re.sub(r"\s+(ضد|بين|لفائدة|لصالح)$", "", party)
        if 3 <= len(party) <= 60:
            result.party = party
            result.reasons.append(f"طرف محتمل (ثقة منخفضة): {party}")
            score += 0.03

    # 5) الجهة التابعة، القسم/الفرع/الغرفة، طبيعة القضية
    # الأقسام مقيدة بهيئتها: المحكمة الإدارية (ابتدائية واستئناف)
    # فيها الاستعجالي والعادي فقط، فلا «قسم غير محدد» ولا أقسام
    # عادية مخترعة؛ المجلس غرف، والمحكمة العادية أقسام. ما لا يثبت
    # بنص صريح يبقى فارغًا ويظهر نقصًا في البطاقة، بلا تخمين.
    is_admin_appeal = result.court.startswith("المحكمة الإدارية للاستئناف")
    is_admin = result.court.startswith("المحكمة الإدارية")
    result.council = council_for_court(result.court)

    if is_admin:
        # المحكمة الإدارية للاستئناف منظمة في غرف (القانون العضوي
        # 22-10): غرفة مرقمة صريحة في الترويسة تُعتمد كما هي،
        # وإلا فالمسار استعجالي/عادي كما في المحكمة الإدارية.
        chamber = ""
        if is_admin_appeal:
            for name, pats in SECTIONS:
                if name in ("الغرفة الأولى", "الغرفة الثانية",
                            "الغرفة الثالثة", "الغرفة الرابعة",
                            "الغرفة الخامسة", "الغرف المجتمعة") and any(
                        normalize_text(p) in header_zone for p in pats):
                    chamber = name
                    break
        urgent = any(normalize_text(p) in haystack
                     for name, pats in SECTIONS
                     if name == "القسم الاستعجالي" for p in pats)
        if chamber:
            result.section = chamber
            result.nature = "إدارية (استئناف)"
        else:
            # غياب الاستعجال في القضاء الإداري يعني المسار العادي بنيويًا
            result.section = "القسم الاستعجالي" if urgent else "القسم العادي"
            result.nature = ("إدارية استعجالية" if urgent else "إدارية")
        result.reasons.append(f"قسم إداري: {result.section}")
        score += 0.05
    elif result.court.startswith(("المحكمة العسكرية",
                                  "مجلس الاستئناف العسكري",
                                  "المحكمة التجارية المتخصصة",
                                  "محكمة التنازع")):
        # هيئات متخصصة بلا أقسام مسماة قانونًا: لا قسم مخترع
        result.nature = {
            "المحكمة العسكرية": "عسكرية",
            "مجلس الاستئناف العسكري": "عسكرية (استئناف)",
            "المحكمة التجارية المتخصصة": "تجارية متخصصة",
            "محكمة التنازع": "تنازع اختصاص",
        }[next(k for k in ("المحكمة العسكرية", "مجلس الاستئناف العسكري",
                           "المحكمة التجارية المتخصصة", "محكمة التنازع")
               if result.court.startswith(k))]
        result.reasons.append(f"هيئة متخصصة: {result.nature}")
        score += 0.05
    else:
        if result.court.startswith("مجلس قضاء"):
            # 11 غرفة (المادة 15 من القانون العضوي 22-10) + محكمة
            # الجنايات الابتدائية والاستئنافية بمقر المجلس
            allowed = {"الغرفة المدنية", "الغرفة الجزائية",
                       "غرفة الاتهام", "الغرفة الاستعجالية",
                       "غرفة شؤون الأسرة", "غرفة الأحداث",
                       "الغرفة الاجتماعية", "الغرفة العقارية",
                       "الغرفة البحرية", "الغرفة التجارية",
                       "غرفة تطبيق العقوبات",
                       "محكمة الجنايات الابتدائية",
                       "محكمة الجنايات الاستئنافية"}
        elif result.court == "المحكمة العليا":
            # 7 غرف (القانون العضوي 11-12) + المختلطة والمجتمعة
            allowed = {"الغرفة المدنية", "الغرفة العقارية",
                       "غرفة شؤون الأسرة والمواريث",
                       "الغرفة التجارية والبحرية",
                       "الغرفة الاجتماعية", "الغرفة الجنائية",
                       "غرفة الجنح والمخالفات", "الغرفة المختلطة",
                       "الغرف المجتمعة"}
        elif result.court == "مجلس الدولة":
            # خمس غرف مرقمة تنقسم إلى أقسام + الغرف مجتمعة
            allowed = {"الغرفة الأولى", "الغرفة الثانية",
                       "الغرفة الثالثة", "الغرفة الرابعة",
                       "الغرفة الخامسة", "الغرف المجتمعة",
                       "القسم الاستعجالي"}
        elif result.court in COURT_PARENT:
            # 10 أقسام (المادة 21 من القانون العضوي 22-10)
            # + قسم تطبيق العقوبات بمحكمة مقر المجلس + التحقيق
            allowed = {"القسم المدني", "قسم الجنح", "قسم المخالفات",
                       "القسم الاستعجالي", "قسم شؤون الأسرة",
                       "قسم الأحداث", "القسم الاجتماعي",
                       "القسم العقاري", "القسم البحري", "القسم التجاري",
                       "قسم تطبيق العقوبات", "قسم التحقيق"}
        else:
            allowed = {name for name, _ in SECTIONS}
        # القسم/الغرفة من الترويسة أولًا، ثم من النص كاملًا
        for zone in (header_zone, haystack):
            for section_name, patterns in SECTIONS:
                if section_name not in allowed:
                    continue
                if any(normalize_text(p) in zone for p in patterns):
                    result.section = section_name
                    result.nature = NATURE_BY_SECTION.get(section_name, "")
                    result.reasons.append(f"قسم/غرفة: {section_name}")
                    score += 0.05
                    break
            if result.section:
                break

    # 6) الموكل والخصم والمحامي والأدوار والتواريخ
    parties = extract_parties(clean)
    result.client = parties["client"]
    result.client_role = parties["client_role"]
    result.opponent = parties["opponent"]
    result.lawyer = parties["lawyer"]
    if result.client:
        result.reasons.append(f"موكل (عبارة تأسس/تمثيل): {result.client}")
        score += 0.10
    elif parties["roles"]:
        # أطراف معلومة بلا عبارة تحدد الموكل: تُعرض ولا تُخمَّن
        known = "، ".join(f"{role}: {name}"
                           for role, name in parties["roles"].items())
        result.party = result.party or next(iter(parties["roles"].values()))
        result.reasons.append(f"أطراف معلومة بلا عبارة تأسس: {known}")
    if result.opponent:
        result.reasons.append(f"خصم: {result.opponent}")
    result.doc_date, result.hearing_date = extract_dates(clean)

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


def partial_hash_of(path: Path, size: int, block: int = 64 * 1024) -> str:
    """بصمة جزئية سريعة: الحجم + أول 64KB + آخر 64KB من الملف."""
    h = hashlib.blake2b(digest_size=16)
    h.update(str(size).encode())
    with open(path, "rb") as fh:
        h.update(fh.read(block))
        if size > block:
            fh.seek(max(0, size - block))
            h.update(fh.read(block))
    return h.hexdigest()


def find_duplicates(files: list[Path]) -> tuple[dict[Path, Path],
                                                dict[Path, str]]:
    """
    كشف المكررات الحرفية بثلاث مراحل مراعاة لجهاز ضعيف وملفات كبيرة:
    1) تجميع بالحجم — الحجم الفريد لا يمكن أن يكون مكررًا فلا يُقرأ.
    2) بصمة جزئية (أول/آخر 64KB) لمتساويي الحجم فقط.
    3) SHA-256 كامل لمتطابقي البصمة الجزئية فقط، وهو الحسم النهائي.
    يرجع (مكرر ← الأصل المحفوظ، بصمة SHA-256 الكاملة لمن حُسبت له).
    """
    by_size: dict[int, list[Path]] = {}
    for path in files:
        try:
            by_size.setdefault(path.stat().st_size, []).append(path)
        except OSError:
            continue
    duplicates: dict[Path, Path] = {}
    full_hashes: dict[Path, str] = {}
    for size, group in by_size.items():
        if len(group) < 2:
            continue
        by_partial: dict[str, list[Path]] = {}
        for path in group:
            try:
                key = partial_hash_of(path, size)
            except OSError:
                continue
            by_partial.setdefault(key, []).append(path)
        for subgroup in by_partial.values():
            if len(subgroup) < 2:
                continue
            by_full: dict[str, list[Path]] = {}
            for path in subgroup:
                try:
                    digest = sha256_of(path)
                except OSError:
                    continue
                full_hashes[path] = digest
                by_full.setdefault(digest, []).append(path)
            for identical in by_full.values():
                if len(identical) < 2:
                    continue
                identical.sort()
                for dup in identical[1:]:
                    duplicates[dup] = identical[0]
    return duplicates, full_hashes


def safe_component(name: str, max_len: int = 60) -> str:
    name = re.sub(r'[\\/:*?"<>|]', "-", name).strip(" .")
    if len(name) > max_len:
        # تقصير آمن: نحتفظ برقم القضية إن وجد داخل الاسم
        ms = re.findall(r"\d{2}[-/]\d{5}", name)
        m = ms[-1] if ms else None
        keep = ("-" + m.replace("/", "-")) if m else ""
        name = name[:max_len - len(keep) - 1].rstrip(" .-_") + "…" + keep
    return name or "غير محدد"


MAX_DEST_PATH = 240  # تحت حد ويندوز 260 بهامش لOneDrive ولواحق التكرار

def shorten_dest(dest: Path, parts: list[str], filename: str) -> tuple[Path, str]:
    """يقصّر أطول المكوّنات حتى يدخل المسار الكامل تحت الحد،
    مع الحفاظ على مكوّن رقم القضية وامتداد الملف ورقم القضية فيه."""
    parts = [safe_component(x) for x in parts]
    stem, suffix = Path(filename).stem, Path(filename).suffix
    stem = safe_component(stem, 80)
    def total():
        return len(str(dest)) + sum(len(x) + 1 for x in parts) + len(stem) + len(suffix) + 1
    while total() > MAX_DEST_PATH:
        # أطول مكوّن قابل للتقصير (ليس رقم قضية وحده)
        cands = [(len(x), i) for i, x in enumerate(parts)
                 if len(x) > 18 and not re.fullmatch(r"\d{2,4}-\d{3,6}", x)]
        if cands and max(cands)[0] >= len(stem):
            i = max(cands)[1]
            parts[i] = safe_component(parts[i], max(18, len(parts[i]) - 10))
        elif len(stem) > 24:
            stem = safe_component(stem, max(24, len(stem) - 10))
        elif cands:
            i = max(cands)[1]
            parts[i] = safe_component(parts[i], max(12, len(parts[i]) - 6))
        else:
            break
    return dest.joinpath(*parts) if parts else dest, stem + suffix


def copy_safely(src: Path, dest: Path, parts: list[str], filename: str) -> Path:
    target_dir, name = shorten_dest(dest, parts, filename)
    target_dir.mkdir(parents=True, exist_ok=True)
    target = unique_dest(target_dir, name)
    shutil.copy2(src, target)  # نسخ فقط — الأصل لا يُلمس
    return target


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


def _load_client_registry(dest: Path) -> dict[str, int]:
    """سجل أرقام الموكلين المحفوظ في الوجهة: الرقم ثابت عبر التشغيلات."""
    registry: dict[str, int] = {}
    path = dest / REPORTS_DIR / CLIENT_REGISTRY
    if path.exists():
        try:
            with open(path, newline="", encoding="utf-8-sig") as fh:
                for row in csv.DictReader(fh):
                    name = (row.get("الموكل") or "").strip()
                    try:
                        number = int(row.get("رقم الموكل") or 0)
                    except ValueError:
                        number = 0
                    if name and number > 0:
                        registry[name] = number
        except OSError:
            pass
    return registry


def _save_client_registry(dest: Path, registry: dict[str, int]) -> None:
    path = dest / REPORTS_DIR / CLIENT_REGISTRY
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8-sig") as fh:
        writer = csv.writer(fh)
        writer.writerow(["رقم الموكل", "الموكل"])
        for name, number in sorted(registry.items(), key=lambda kv: kv[1]):
            writer.writerow([number, name])



def _most_common(values: list[str]) -> str:
    """الأكثر تكرارًا؛ عند التعادل أول ظهور (حتمي بلا عشوائية)."""
    counts: dict[str, int] = {}
    for v in values:
        if v:
            counts[v] = counts.get(v, 0) + 1
    if not counts:
        return ""
    return max(counts.items(), key=lambda kv: kv[1])[0]


def _unify_case_documents(records: list[FileRecord]) -> None:
    """
    تجميع وثائق القضية الواحدة في مجلد واحد (هدف البرنامج):
    الحكم والقرار والمذكرة وأي وثيقة تحمل نفس رقم القضية تجتمع
    في مجلد قضية واحد تحت هيئتها ومجلسها، مهما اختلف نوعها أو
    مصدرها أو غاب في إحداها القسم أو الموكل أو الهيئة.

    هوية القضية = رقم القضية + هيئة التسجيل. رقم واحد قد يتكرر
    عند هيئات مختلفة، فلا دمج عبر الهيئات أبدًا. وثيقة بلا هيئة
    تُربط فقط إن كان لرقمها هيئة واحدة معلومة في كل الوثائق، أو
    إن طابق موكلها قضية واحدة بعينها — وإلا بقيت للمراجعة بلا
    تخمين. داخل القضية الواحدة يُوحَّد الموكل والقسم والمجلس على
    القيمة المؤكدة الأكثر تكرارًا، حتى لا تتفرق وثائقها على
    مجلدات «قسم غير محدد» أو صيغ اسم متقاربة.
    """
    by_case: dict[str, list[FileRecord]] = {}
    for rec in records:
        c = rec.classification
        if rec.status in ("مكرر", "خطأ", "غير مدعوم"):
            continue
        if c.case_number != UNKNOWN_CASE:
            by_case.setdefault(c.case_number, []).append(rec)

    for case_number, recs in by_case.items():
        if len(recs) < 2:
            continue
        courts = {r.classification.court for r in recs
                  if r.classification.court != UNKNOWN_COURT}
        # مجموعات فرعية بهيئة معلومة؛ وبلا هيئة تُوزَّع لاحقًا
        groups: dict[str, list[FileRecord]] = {}
        orphan: list[FileRecord] = []
        for r in recs:
            court = r.classification.court
            if court == UNKNOWN_COURT:
                orphan.append(r)
            else:
                groups.setdefault(court, []).append(r)
        for r in orphan:
            target = ""
            if len(courts) == 1:
                target = next(iter(courts))
            elif r.classification.client or r.classification.party:
                # مطابقة باسم معلوم (موكل أو طرف مذكور بدوره) مع
                # قضية واحدة بعينها تحمل الرقم نفسه عند هيئة معلومة
                names = {r.classification.client, r.classification.party,
                         r.classification.opponent} - {""}
                matching = [court for court, grecs in groups.items()
                            if any(names & {g.classification.client,
                                            g.classification.opponent}
                                   for g in grecs)]
                if len(matching) == 1:
                    target = matching[0]
            if target:
                r.classification.court = target
                r.classification.reasons.append(
                    "هيئة مربوطة بتطابق رقم القضية مع وثائق مؤكدة "
                    f"للهيئة نفسها: {target}")
                groups.setdefault(target, []).append(r)
            # بلا هيئة وحيدة معلومة: تبقى للمراجعة، لا تخمين

        for court, grecs in groups.items():
            if len(grecs) < 2:
                continue
            client = _most_common([g.classification.client for g in grecs])
            section = _most_common([g.classification.section for g in grecs])
            opponent = _most_common(
                [g.classification.opponent for g in grecs])
            lawyer = _most_common([g.classification.lawyer for g in grecs])
            nature = _most_common([g.classification.nature for g in grecs])
            for g in grecs:
                c = g.classification
                linked = []
                if client and c.client != client:
                    if c.client:
                        linked.append(
                            f"موكل موحّد مع وثائق القضية ({c.client} ← "
                            f"{client})")
                    else:
                        linked.append("موكل مربوط بتطابق رقم القضية "
                                      "والهيئة مع وثيقة مؤكدة")
                    c.client = client
                if section and c.section != section:
                    linked.append(
                        f"قسم/غرفة موحّد مع وثائق القضية: {section}")
                    c.section = section
                if opponent and not c.opponent:
                    c.opponent = opponent
                if lawyer and not c.lawyer:
                    c.lawyer = lawyer
                if nature and not c.nature:
                    c.nature = nature
                c.council = council_for_court(court)
                if linked:
                    c.reasons.extend(linked)
                    # ربط مؤكد برقم+هيئة يرفع الثقة فوق عتبة المراجعة
                    c.confidence = max(c.confidence, 0.8)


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
    # كشف المكررات بالبصمة متدرجًا: حجم ← جزئي ← SHA-256 كامل
    supported = [p for p in files if p.suffix.lower() in SUPPORTED_EXTS]
    duplicate_of, full_hashes = find_duplicates(supported)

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
        rec.sha256 = full_hashes.get(path, "")

        if path in duplicate_of:
            # نسخة واحدة تبقى في مجلدها الأصلي، وكل مكرر يُنسخ إلى
            # مجلد واحد معدّ للحذف بعد مراجعة المحامي — بلا حذف فعلي
            # تلقائي أبدًا، والأصل في المصدر لا يُلمس.
            rec.status = "مكرر"
            rec.duplicate_of = str(duplicate_of[path])
            rec.classification.review_reason = (
                "مكرر حرفي لملف محفوظ — نُسخ إلى مجلد المكررات "
                "الجاهزة للحذف بعد المراجعة")
            dup_dir = dest / DUPLICATES_DIR
            if dry_run:
                rec.destination = str(dup_dir / path.name)
            else:
                try:
                    target = copy_safely(path, dest, [DUPLICATES_DIR], path.name)
                    rec.destination = str(target)
                    rec.new_name = target.name
                except OSError as exc:
                    rec.status = "خطأ"
                    rec.classification.review_reason = f"تعذر نسخ المكرر: {exc}"
            records.append(rec)
            continue

        # مفتاح ذاكرة النصوص: البصمة الكاملة إن حُسبت، وإلا الحجم
        # وتاريخ التعديل والاسم — حتى لا نقرأ كل ملف كاملًا للهاش.
        try:
            mtime_ns = path.stat().st_mtime_ns
        except OSError:
            mtime_ns = 0
        cache_key = rec.sha256 or f"{rec.size}-{mtime_ns}-{path.name}"
        if cache_key in text_cache:
            text, how = text_cache[cache_key]
        else:
            text, how = extract_text(path)
            text_cache[cache_key] = (text, how)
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

    # تجميع وثائق القضية الواحدة (نفس الرقم + نفس الهيئة) في
    # مجلد واحد: حكم وقرار ومذكرة وأي وثيقة، مهما اختلف نوعها.
    _unify_case_documents(records)

    # ترقيم الموكلين: رقم ثابت لكل موكل في سجل محفوظ بالوجهة،
    # ومجلد الموكل يحمل رقمه واسمه الكامل كما ورد في الوثيقة.
    client_registry = _load_client_registry(dest)
    for rec in records:
        client = rec.classification.client
        if client and client not in client_registry:
            client_registry[client] = (
                max(client_registry.values(), default=0) + 1)
        if client:
            rec.classification.client_number = client_registry[client]
    if not dry_run and client_registry:
        _save_client_registry(dest, client_registry)

    for rec in records:
        if rec.status in ("مكرر", "خطأ", "غير مدعوم"):
            continue
        path, text, cls = rec.source, rec.text, rec.classification
        # بنية: هيئات مستقلة أولًا ثم مجالس الولايات (classified_parts)
        # والمراجعة مصنفة حسب السبب. لا حذف ولا تخمين.
        if len(text.strip()) < 20:
            rec.status = "للمراجعة"
            cls.review_reason = "غير مقروءة أو بلا نص مستخرج"
            target_parts = [REVIEW_UNREADABLE]
        elif cls.case_number == UNKNOWN_CASE:
            rec.status = "للمراجعة"
            cls.review_reason = "بدون رقم قضية معلوم"
            target_parts = [REVIEW_NO_CASE]
        elif not cls.client:
            rec.status = "للمراجعة"
            known = next((r for r in cls.reasons
                          if r.startswith("أطراف معلومة")), "")
            cls.review_reason = (
                "أطراف معلومة لكن لا عبارة تأسس/تمثيل تحدد الموكل — "
                + known if known else
                "بدون اسم موكل مؤكد بعبارة تأسس/تمثيل (في حق/الموكل/لفائدة)")
            target_parts = [REVIEW_NO_CLIENT]
        elif cls.court == UNKNOWN_COURT or cls.needs_review or rec.force_review:
            rec.status = "للمراجعة"
            cls.review_reason = "محكمة غير مؤكدة أو ثقة ضعيفة"
            target_parts = [REVIEW_NEEDS]
        else:
            rec.status = "مصنف"
            target_parts = classified_parts(cls)

        rec.new_name = proposed_name(path, cls)
        if dry_run:
            d, n = shorten_dest(dest, target_parts, rec.new_name)
            rec.destination = str(d / n); rec.new_name = n
        else:
            try:
                target = copy_safely(path, dest, target_parts, rec.new_name)
                rec.destination = str(target)
                rec.new_name = target.name
            except OSError as exc:
                # خطأ ملف واحد (مسار طويل/صلاحية) لا يوقف التشغيل كله
                rec.status = "خطأ"
                cls.review_reason = f"تعذر النسخ وبقي الأصل في مكانه: {exc}"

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
    مكتب منظم: بطاقة ووثيقة متابعة لكل مجلد قضية (كل وثائق نفس
    الرقم في مجلد واحد تحت هيئتها ومجلسها)، ووثيقة متابعة شاملة
    كبيرة تضم كل القضايا مرتبة بالمجلس والهيئة والموكل والرقم،
    فهرس رئيسي، تنبيهات جلسات، وفهرس بحث نصي. محلية كلها.
    """
    dest.mkdir(parents=True, exist_ok=True)
    cases: dict[str, list[FileRecord]] = {}
    for r in records:
        if r.status == "مصنف":
            key = str(Path(r.destination).parent.parent)
            cases.setdefault(key, []).append(r)

    today = datetime.now().strftime("%Y-%m-%d")
    alerts, index_rows, case_summaries = [], [], []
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
        # كل وثائق القضية مجمعة بفئاتها داخل مجلدها الواحد
        by_category: dict[str, list[FileRecord]] = {}
        for r in recs:
            by_category.setdefault(
                DOC_CATEGORY.get(r.classification.doc_type,
                                 "09-وثائق-أخرى"), []).append(r)
        docs_by_category = "\n".join(
            f"### {category}\n" + "\n".join(
                f"- {r.new_name} ({r.classification.doc_type}"
                f"{'، ' + r.classification.doc_date if r.classification.doc_date else ''})"
                for r in sorted(cat_recs,
                                key=lambda x: x.classification.doc_date or "9999"))
            for category, cat_recs in sorted(by_category.items()))
        card = f"""# بطاقة تعريف القضية

- رقم القضية: {c.case_number}
- طبيعة القضية: {c.nature or 'غير محددة في الوثائق'}
- الجهة: {c.council}
- هيئة التسجيل (المجلس/المحكمة): {c.court}
- القسم/الفرع/الغرفة: {c.section or 'غير مذكور في الوثائق'}
- الموكل: {c.client}{f' ({c.client_role})' if c.client_role else ''}
- رقم الموكل: {c.client_number or 'غير مرقّم'}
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
- رقم الموكل: {c.client_number or 'غير مرقّم'}
- الخصم: {c.opponent or 'غير مستخرج'}
- الجهة: {c.council}
- هيئة التسجيل (المجلس/المحكمة): {c.court}
- القسم/الفرع/الغرفة: {c.section or 'غير مذكور في الوثائق'}
- رقم القضية: {c.case_number}

## وثائق القضية في مجلدها الواحد (حسب الفئة)
{docs_by_category}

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
        # نسخة ظاهرة في جذر مجلد القضية: وثيقة متابعة لكل مجلد
        (Path(case_dir) / "متابعة-القضية.md").write_text(
            follow, encoding="utf-8")
        case_summaries.append({
            "branch": branch_for_court(c.court),
            "council": c.council, "court": c.court,
            "section": c.section or UNKNOWN_SECTION,
            "client": c.client, "client_number": c.client_number,
            "case_number": c.case_number, "nature": c.nature,
            "opponent": c.opponent, "docs": len(recs),
            "types": types, "missing": missing,
            "next_hearing": future[0] if future else "",
            "case_dir": case_dir, "recs": recs,
        })
        index_rows.append({
            "رقم الموكل": c.client_number or "",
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
        fields = ["رقم الموكل", "الموكل", "المجلس", "المحكمة", "القسم", "رقم القضية",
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
    # وثيقة المتابعة الشاملة الكبيرة: كل القضايا في وثيقة واحدة
    # مرتبة بترتيب الفروع: الهيئات المستقلة أولًا ثم مجالس الولايات،
    # وداخل الفرع بالمجلس ثم الهيئة ثم القسم ثم الموكل ثم الرقم،
    # بصيغتين قابلتين للفتح والبحث: Markdown وHTML (RTL).
    ordered = sorted(case_summaries, key=lambda x: (
        BRANCH_ORDER.get(x["branch"], 99),
        x["council"], x["court"], x["section"], x["client"],
        x["case_number"]))
    total_docs = sum(x["docs"] for x in ordered)
    global_md = [
        "# وثيقة المتابعة الشاملة — كل القضايا",
        "",
        f"- تاريخ الإنشاء الآلي: {today}",
        f"- عدد القضايا: {len(ordered)}",
        f"- عدد الوثائق المصنفة: {total_docs}",
        "- الترتيب: الهيئات المستقلة أولًا (المحكمة العليا، مجلس "
        "الدولة، المحاكم الإدارية للاستئناف، المحاكم التجارية "
        "المتخصصة، محكمة التنازع، القضاء العسكري) ثم المجالس "
        "القضائية بالولايات، وداخل الفرع: المجلس ← الهيئة ← "
        "القسم/الغرفة ← الموكل ← رقم القضية",
        "",
        "> بيانات مستخرجة آليًا من الوثائق، تحتاج مراجعة المحامي "
        "قبل الاعتماد. كل وثائق القضية الواحدة (نفس الرقم) في "
        "مجلدها الخاص تحت هيئتها ومجلسها.",
        "",
    ]
    current_branch = current_council = current_court = None
    for x in ordered:
        if x["branch"] != current_branch:
            current_branch = x["branch"]
            current_council = current_court = None
            global_md += [f"## {current_branch}", ""]
        if (x["branch"] == COUNCILS_DIR
                and x["council"] != current_council):
            current_council, current_court = x["council"], None
            global_md += [f"### {current_council}", ""]
        if x["court"] != current_court:
            current_court = x["court"]
            level = "####" if x["branch"] == COUNCILS_DIR else "###"
            global_md += [f"{level} {current_court}", ""]
        global_md += [
            f"##### قضية {x['case_number']} — {x['client']}"
            + (f" (موكل رقم {x['client_number']})"
               if x["client_number"] else ""),
            "",
            f"- القسم/الفرع/الغرفة: {x['section']}",
            f"- طبيعة القضية: {x['nature'] or 'غير محددة في الوثائق'}",
            f"- الخصم: {x['opponent'] or 'غير مستخرج'}",
            f"- عدد الوثائق: {x['docs']} ({'، '.join(x['types'])})",
            f"- الجلسة القادمة: {x['next_hearing'] or 'غير محددة'}",
            f"- الحالة: {'ناقص: ' + '؛ '.join(x['missing']) if x['missing'] else 'مكتمل ظاهريًا'}",
            f"- مجلد القضية: {x['case_dir']}",
            "- الوثائق:",
        ]
        for r in sorted(x["recs"],
                        key=lambda y: y.classification.doc_date or "9999"):
            global_md.append(
                f"  - {r.new_name} ({r.classification.doc_type}"
                f"{'، ' + r.classification.doc_date if r.classification.doc_date else ''})")
        global_md.append("")
    global_md_path = reports / "وثيقة-المتابعة-الشاملة.md"
    global_md_path.write_text("\n".join(global_md), encoding="utf-8")

    rows_html = "".join(
        "<tr>"
        f"<td>{html.escape(x['branch'])}</td>"
        f"<td>{html.escape(x['council'])}</td>"
        f"<td>{html.escape(x['court'])}</td>"
        f"<td>{html.escape(x['section'])}</td>"
        f"<td>{x['client_number'] or ''}</td>"
        f"<td>{html.escape(x['client'])}</td>"
        f"<td>{html.escape(x['case_number'])}</td>"
        f"<td>{html.escape(x['opponent'] or 'غير مستخرج')}</td>"
        f"<td>{x['docs']}</td>"
        f"<td>{html.escape(x['next_hearing'] or '—')}</td>"
        f"<td>{html.escape('ناقص' if x['missing'] else 'مكتمل ظاهريًا')}</td>"
        f"<td>{html.escape(x['case_dir'])}</td>"
        "</tr>" for x in ordered)
    global_html_path = reports / "وثيقة-المتابعة-الشاملة.html"
    global_html_path.write_text(
        "<!DOCTYPE html><html lang='ar' dir='rtl'><head><meta charset='utf-8'>"
        "<title>وثيقة المتابعة الشاملة — كل القضايا</title>"
        "<style>body{font-family:sans-serif;margin:2em}"
        "table{border-collapse:collapse;width:100%}"
        "th,td{border:1px solid #999;padding:.4em;text-align:right}"
        "th{background:#eee}input{margin:1em 0;padding:.5em;width:60%}"
        "</style></head><body>"
        "<h1>وثيقة المتابعة الشاملة — كل القضايا</h1>"
        f"<p>تاريخ الإنشاء الآلي: {today} — القضايا: {len(ordered)} — "
        f"الوثائق المصنفة: {total_docs}. مرتبة بالهيئات المستقلة "
        "أولًا ثم مجالس الولايات، وداخل الفرع بالمجلس والهيئة "
        "والقسم والموكل ورقم القضية. بيانات مستخرجة آليًا تحتاج "
        "مراجعة المحامي قبل الاعتماد.</p>"
        "<input id='q' placeholder='ابحث برقم القضية أو الموكل أو الهيئة…' "
        "oninput=\"document.querySelectorAll('tbody tr').forEach(r=>"
        "r.style.display=r.textContent.includes(this.value)?'':'none')\">"
        "<table><thead><tr><th>الفرع</th><th>المجلس/الجهة</th><th>الهيئة</th>"
        "<th>القسم/الغرفة</th><th>رقم الموكل</th><th>الموكل</th>"
        "<th>رقم القضية</th><th>الخصم</th><th>الوثائق</th>"
        "<th>الجلسة القادمة</th><th>الحالة</th><th>مجلد القضية</th>"
        f"</tr></thead><tbody>{rows_html}</tbody></table>"
        "</body></html>", encoding="utf-8")

    search_path = reports / "فهرس-بحث.jsonl"
    with open(search_path, "w", encoding="utf-8") as fh:
        for r in records:
            if r.text.strip():
                fh.write(json.dumps(
                    {"file": r.destination, "name": r.new_name,
                     "status": r.status, "text": r.text[:8000]},
                    ensure_ascii=False) + "\n")
    return {"cases": len(cases), "alerts": len(alerts),
            "index": str(index_csv), "search": str(search_path),
            "global_followup": str(global_md_path),
            "global_followup_html": str(global_html_path)}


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
                         "المحكمة", "القسم", "رقم الموكل", "الموكل", "الخصم", "رقم القضية",
                         "طبيعة القضية", "نوع الوثيقة", "تاريخ الوثيقة",
                         "تاريخ الجلسة", "الثقة", "الاسم الجديد", "الوجهة",
                         "مكرر من", "طريقة الاستخراج", "الحجم (بايت)", "SHA-256"])
        for r in records:
            c = r.classification
            writer.writerow([str(r.source), r.status, c.review_reason,
                             c.council, c.court, c.section,
                             c.client_number or "", c.client,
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
    write_duplicates_report(records, dest, dry_run)
    return csv_path, html_path


def write_duplicates_report(records: list[FileRecord], dest: Path,
                            dry_run: bool) -> Path | None:
    """
    تقرير المكررات داخل مجلدها الواحد: الأصل المحفوظ ومكان كل نسخة.
    الحذف قرار المحامي وحده بعد المراجعة — التطبيق لا يحذف تلقائيًا.
    """
    duplicates = [r for r in records if r.status == "مكرر"]
    if not duplicates:
        return None
    by_source = {str(r.source): r for r in records}
    lines = [
        "# المكررات الجاهزة للحذف بعد المراجعة",
        "",
        "كل ملف هنا مكرر حرفي (نفس بصمة SHA-256) لملف محفوظ في "
        "مجلده الأصلي. التطبيق لم يحذف شيئًا: راجع القائمة ثم احذف "
        "هذا المجلد بنفسك إن تأكدت.",
        "",
    ]
    if dry_run:
        lines += ["> وضع التجربة: لم يُنسخ أي ملف فعليًا بعد.", ""]
    for r in duplicates:
        kept = by_source.get(r.duplicate_of)
        lines += [
            f"## {r.source.name}",
            f"- النسخة المكررة في المصدر: {r.source}",
            f"- مكانها المعدّ للحذف: {r.destination}",
            f"- الأصل المحفوظ في المصدر: {r.duplicate_of}",
            "- الأصل المحفوظ في الأرشيف: "
            + (kept.destination if kept and kept.destination
               else "يُحسم عند التنظيم الفعلي"),
            f"- بصمة SHA-256: {r.sha256}",
            "",
        ]
    dup_dir = dest / DUPLICATES_DIR
    dup_dir.mkdir(parents=True, exist_ok=True)
    report = dup_dir / "تقرير-المكررات-للحذف.md"
    report.write_text("\n".join(lines), encoding="utf-8")
    return report


# ---------------------------------------------------------------------------
# مساعد Gemini البصري (Google) — اختياري، معطَّل افتراضيًا، ثانوي
# ---------------------------------------------------------------------------
# حدود غير قابلة للتفاوض:
# - القواعد المحلية هي الأصل؛ المساعد للملفات الملتبسة («للمراجعة») فقط.
# - لا إرسال إلا بعد معاينة دقيقة وتحذير صريح وضغط المستعمل لكل ملف.
# - المفتاح يدخله المستعمل بنفسه ويُحفظ مشفرًا في مخزن أسرار النظام؛
#   لا مفتاح مدمجًا في البرنامج أبدًا، ولا يُطبع في السجلات أو الأخطاء.
# - جواب النموذج اقتراح منظم مقيد بقوائم الهيئات والأقسام في التطبيق،
#   يُتحقق منه محليًا، ولا تصنيف نهائي إلا بقبول المستعمل.
# - سجل محلي بكل إرسال: التاريخ واسم الملف وبصمته والنموذج والحالة،
#   دون حفظ نسخة من المحتوى المرسل.

class GeminiError(Exception):
    """خطأ مساعد Gemini برسالة عربية آمنة (بلا مفتاح وبلا محتوى)."""


@dataclass
class GeminiPayload:
    """ما سيُرسَل بالضبط: نص الطلب كاملًا والصور (نوع، بايتات)."""
    prompt: str
    images: list = field(default_factory=list)   # [(mime, bytes), ...]
    kind: str = "نص"                            # نص / صورة / PDF مصوَّر


def gemini_key_path() -> Path:
    """موضع المفتاح المشفر: %APPDATA% في Windows، وإلا مجلد إعدادات."""
    appdata = os.environ.get("APPDATA", "").strip()
    base = Path(appdata) if appdata else Path.home() / ".config"
    return base / "ArchiveOrganizer" / "gemini_api_key.dpapi"


def _dpapi(data: bytes, protect: bool) -> bytes:
    """تشفير/فك DPAPI في Windows عبر ctypes (مكتبة قياسية)."""
    if sys.platform != "win32":
        raise GeminiError(
            "حفظ المفتاح المشفر بـ DPAPI متاح على Windows فقط؛ "
            f"على هذا النظام اضبط متغير البيئة {GEMINI_API_KEY_ENV} بنفسك")
    import ctypes
    from ctypes import wintypes

    class DataBlob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD),
                    ("pbData", ctypes.POINTER(ctypes.c_char))]

    buf = ctypes.create_string_buffer(data, len(data))
    blob_in = DataBlob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    blob_out = DataBlob()
    crypt32 = ctypes.windll.crypt32
    func = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    # وصف اختياري عند التشفير فقط؛ لا بيانات إضافية (entropy) حتى
    # يبقى فك التشفير ممكنًا لنفس مستعمل Windows على نفس الجهاز.
    ok = func(ctypes.byref(blob_in),
              "ArchiveOrganizer Gemini API key" if protect else None,
              None, None, None, 0, ctypes.byref(blob_out))
    if not ok:
        raise GeminiError("تعذّر تشفير/فك مفتاح API بـ DPAPI في Windows")
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(blob_out.pbData)


_SECRET_ATTRS = ["application", "ArchiveOrganizer", "service", "gemini-api"]


def _secret_tool(*args: str, stdin: str | None = None) -> str | None:
    """مخزن أسرار لينكس (GNOME Keyring/KWallet) عبر secret-tool إن وُجد.

    يرجع stdout عند النجاح، وNone عند غياب الأداة أو فشلها.
    المفتاح يمر عبر stdin فقط، لا في وسائط الأمر ولا في السجلات.
    """
    exe = shutil.which("secret-tool")
    if not exe:
        return None
    try:
        proc = subprocess.run(
            [exe, *args], input=stdin, capture_output=True,
            text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    return proc.stdout


def save_gemini_key(api_key: str) -> Path:
    """يحفظ المفتاح مشفرًا: DPAPI في Windows، ومخزن أسرار النظام في لينكس.

    لا يُكتب صريحًا أبدًا، ولا يُدمج في البرنامج.
    """
    key = (api_key or "").strip()
    if not key:
        raise GeminiError("المفتاح فارغ — أدخل مفتاح Gemini API أولًا")
    if sys.platform == "win32":
        path = gemini_key_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(_dpapi(key.encode("utf-8"), protect=True))
        return path
    out = _secret_tool(
        "store", "--label=ArchiveOrganizer Gemini API key",
        *_SECRET_ATTRS, stdin=key)
    if out is None:
        raise GeminiError(
            "مخزن أسرار لينكس (secret-tool / GNOME Keyring) غير متاح "
            "على هذا النظام، فلم يُحفظ شيء صريحًا؛ اضبط متغير البيئة "
            f"{GEMINI_API_KEY_ENV} بنفسك في جلسة التشغيل")
    return gemini_key_path()


def load_gemini_key() -> str:
    """المفتاح من البيئة إن ضُبط، وإلا من مخزن أسرار النظام المشفر."""
    env_key = os.environ.get(GEMINI_API_KEY_ENV, "").strip()
    if env_key:
        return env_key
    if sys.platform == "win32":
        path = gemini_key_path()
        if path.exists():
            try:
                return _dpapi(path.read_bytes(), protect=False).decode(
                    "utf-8", "ignore").strip()
            except GeminiError:
                return ""
        return ""
    out = _secret_tool("lookup", *_SECRET_ATTRS)
    return (out or "").strip()


def delete_gemini_key() -> bool:
    if sys.platform != "win32":
        return _secret_tool("clear", *_SECRET_ATTRS) is not None
    path = gemini_key_path()
    if path.exists():
        path.unlink()
        return True
    return False


def _gemini_image_bytes(path: Path) -> tuple[str, bytes]:
    """صورة واحدة للإرسال: JPEG مضغوطة عند الحاجة، بحارس حجم."""
    raw = path.read_bytes()
    ext = path.suffix.lower()
    mime = {".jpg": "image/jpeg", ".jpeg": "image/jpeg",
            ".png": "image/png", ".webp": "image/webp"}.get(ext, "")
    if mime and len(raw) <= GEMINI_MAX_IMAGE_BYTES:
        return mime, raw
    # صيغة غير مدعومة بصريًا (tif/bmp) أو كبيرة: تحويل/ضغط بـ Pillow
    try:
        import io
        from PIL import Image
    except ImportError:
        raise GeminiError(
            "هذه الصورة بصيغة أو حجم لا يدعمه المساعد البصري، "
            "ومكتبة Pillow غير متاحة لتحويلها — لم يُرسَل شيء") from None
    with Image.open(io.BytesIO(raw)) as img:
        img = img.convert("RGB")
        img.thumbnail((2000, 2000))
        out = io.BytesIO()
        img.save(out, "JPEG", quality=85)
    data = out.getvalue()
    if len(data) > GEMINI_MAX_IMAGE_BYTES:
        raise GeminiError("الصورة أكبر من حد المساعد حتى بعد الضغط — لم يُرسَل شيء")
    return "image/jpeg", data


def _gemini_pdf_images(path: Path, max_pages: int = 2) -> list:
    """تصوير أول صفحتين من PDF محليًا (pypdfium2) لقراءتهما بصريًا."""
    try:
        import io
        import pypdfium2 as pdfium
    except ImportError:
        return []
    images = []
    try:
        pdf = pdfium.PdfDocument(str(path))
        try:
            for i in range(min(max_pages, len(pdf))):
                page = pdf[i]
                bitmap = page.render(scale=2.0)
                pil = bitmap.to_pil().convert("RGB")
                out = io.BytesIO()
                pil.save(out, "JPEG", quality=85)
                data = out.getvalue()
                if len(data) <= GEMINI_MAX_IMAGE_BYTES:
                    images.append(("image/jpeg", data))
        finally:
            pdf.close()
    except Exception:  # noqa: BLE001 — PDF صعب: يبقى النص المستخرج وحده
        return []
    return images


def gemini_allowed_courts() -> list[str]:
    return sorted({name for name, _ in COURTS})


def gemini_allowed_sections() -> list[str]:
    return sorted({name for name, _ in SECTIONS})


def gemini_allowed_doc_types() -> list[str]:
    return [name for name, _ in DOC_TYPES] + [UNKNOWN_TYPE]


def build_gemini_payload(rec: FileRecord) -> GeminiPayload:
    """
    يبني ما سيُرسَل بالضبط لملف ملتبس واحد: طلب مقيد بقوائم
    التطبيق + مقتطف النص العربي المستخرج + صور الصفحات عند وجودها.
    اسم الملف لا يُرسَل (قد يحمل اسم موكل).
    """
    cls = rec.classification
    excerpt = (rec.text or "").strip()[:GEMINI_MAX_TEXT_CHARS]
    images: list = []
    kind = "نص"
    ext = rec.source.suffix.lower()
    if ext in IMAGE_EXTS:
        images = [_gemini_image_bytes(rec.source)]
        kind = "صورة"
    elif ext == ".pdf":
        images = _gemini_pdf_images(rec.source)
        kind = "PDF مصوَّر" if images else "نص"
    if not excerpt and not images:
        raise GeminiError(
            "لا نص مستخرج ولا صورة قابلة للإرسال لهذا الملف — لم يُرسَل شيء")
    courts = "، ".join(gemini_allowed_courts())
    sections = "، ".join(gemini_allowed_sections())
    doc_types = "، ".join(gemini_allowed_doc_types())
    prompt = f"""أنت مساعد ثانوي لتصنيف وثيقة قضائية جزائرية ملتبسة. القواعد المحلية عجزت عن حسمها، وجوابك اقتراح فقط يراجعه المحامي.

اقرأ النص العربي و/أو صور الصفحات المرفقة، وحدد:
- هيئة التسجيل من الترويسة أعلى الوثيقة حصرًا، لا من هيئة مذكورة في الوقائع.
- الموكل فقط ممن ورد بعد «في حق» أو «الموكل» أو «موكلنا» أو «لفائدة» أو «لصالح» أو «نيابة عن»، باسمه الكامل كما هو.
- الخصم فقط ممن ورد بعد «ضد» أو «الخصم».
- رقم القضية بصيغة YY/NNNNN (السنة أولًا ثم الرقم، من اليسار إلى اليمين) كما يظهر، ولا تعكسه بسبب اتجاه النص العربي.
- القسم/الغرفة/الفرع، ونوع الوثيقة، والموضوع كما يظهر، وتاريخ الجلسة إن وُجد بصيغة YYYY-MM-DD.

قيود صارمة:
- court يجب أن تكون حرفيًا واحدة من هذه القائمة أو «غير محدد»: {courts}
- section يجب أن تكون حرفيًا واحدة من هذه القائمة أو «غير محدد»: {sections}
- doc_type يجب أن تكون حرفيًا واحدة من هذه القائمة: {doc_types}
- لا تخترع هيئة أو قسمًا أو اسمًا أو رقمًا. عند الشك اكتب «غير محدد» في الحقل.
- evidence مقتطف قصير حرفي من الوثيقة يدعم جوابك، أو «غير محدد».

أجب بـ JSON فقط دون أي شرح خارجه، بهذه المفاتيح بالضبط:
{{"court": "...", "section": "...", "case_number": "...", "client": "...", "opponent": "...", "doc_type": "...", "subject": "...", "hearing_date": "...", "confidence": 0.0, "evidence": "...", "reason": "..."}}

ما عرفته القواعد المحلية حتى الآن (قد يكون ناقصًا أو خاطئًا):
- هيئة التسجيل: {cls.court}
- القسم/الغرفة: {cls.section or 'غير محدد'}
- رقم القضية: {cls.case_number}
- الموكل: {cls.client or 'غير محدد'}
- الخصم: {cls.opponent or 'غير محدد'}
- نوع الوثيقة: {cls.doc_type}
- سبب الالتباس: {cls.review_reason or 'غير محدد'}

مقتطف النص المستخرج محليًا:
---
{excerpt or '(لا نص مستخرج — اعتمد على صور الصفحات)'}
---"""
    return GeminiPayload(prompt=prompt, images=images, kind=kind)


def gemini_preview_text(rec: FileRecord, payload: GeminiPayload) -> str:
    """معاينة دقيقة لما سيُرسَل، تُعرض قبل أي إرسال."""
    lines = [
        GEMINI_WARNING,
        "",
        f"الملف (محليًا فقط، اسمه لا يُرسَل): {rec.source.name}",
        f"النموذج: {GEMINI_MODEL}",
        f"نقطة الاتصال: {GEMINI_URL}",
        f"نوع الحمولة: {payload.kind} — صور مرفقة: {len(payload.images)}",
    ]
    for mime, data in payload.images:
        lines.append(
            f"  صورة {mime}، {len(data)} بايت، "
            f"SHA-256: {hashlib.sha256(data).hexdigest()}")
    lines += ["", "نص الطلب الذي سيُرسَل حرفيًا:", "", payload.prompt]
    return "\n".join(lines)


def build_gemini_request(payload: GeminiPayload) -> dict:
    """طلب Gemini generateContent: نص + صور inline_data."""
    parts: list = [{"text": payload.prompt}]
    for mime, data in payload.images:
        parts.append({
            "inline_data": {
                "mime_type": mime,
                "data": base64.b64encode(data).decode("ascii")},
        })
    return {
        "contents": [{"role": "user", "parts": parts}],
        "generationConfig": {
            "temperature": 0,
            "maxOutputTokens": 8192,
            "responseMimeType": "application/json",
        },
    }


def _clean_suggestion_name(value) -> str:
    name = re.sub(r"\s+", " ", str(value or "")).strip(" :،.")
    if not name or name == "غير محدد" or len(name) > 80:
        return "غير محدد"
    if len(name.split()) > 6 or any(ch.isdigit() for ch in name):
        return "غير محدد"
    return name


_ARABIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹",
                               "01234567890123456789")


def normalize_case_number(value) -> str:
    """يثبّت رقم القضية بصيغة YY/NNNNN ويعالج انعكاس الاتجاه العربي.

    النماذج البصرية قد ترجع الرقم منعكسًا (01234/26 بدل 26/01234)
    بسبب اتجاه النص العربي، أو بأرقام عربية مشرقية، أو بشرطة/مسافة.
    """
    text = str(value or "").strip().translate(_ARABIC_DIGITS)
    text = re.sub(r"[\s_\-–—]+", "/", text)
    text = re.sub(r"/+", "/", text).strip("/")
    m = re.fullmatch(r"(\d{2})/(\d{5})", text)
    if m:
        return f"{m.group(1)}/{m.group(2)}"
    m = re.fullmatch(r"(\d{5})/(\d{2})", text)  # منعكس الاتجاه
    if m:
        return f"{m.group(2)}/{m.group(1)}"
    return "غير محدد"


def parse_gemini_suggestion(data) -> dict:
    """
    يتحقق محليًا من جواب النموذج: هيئة/قسم/نوع خارج قوائم التطبيق
    تُرفض إلى «غير محدد» حتى لا يخترع النموذج قسمًا غير موجود.
    """
    try:
        parts = data["candidates"][0]["content"]["parts"]
        content = "".join(
            part.get("text", "") for part in parts
            if isinstance(part, dict))
    except (KeyError, IndexError, TypeError):
        raise GeminiError("رد Gemini بشكل غير متوقع") from None
    match = re.search(r"\{.*\}", str(content or ""), re.DOTALL)
    if not match:
        raise GeminiError("Gemini لم يرجع JSON قابلًا للقراءة")
    try:
        raw = json.loads(match.group(0))
    except json.JSONDecodeError:
        raise GeminiError("JSON من Gemini غير صالح") from None
    if not isinstance(raw, dict):
        raise GeminiError("JSON من Gemini بشكل غير متوقع")
    court = str(raw.get("court") or "").strip()
    if court not in gemini_allowed_courts():
        court = "غير محدد"
    section = str(raw.get("section") or "").strip()
    if section not in gemini_allowed_sections():
        section = "غير محدد"
    doc_type = str(raw.get("doc_type") or "").strip()
    if doc_type not in gemini_allowed_doc_types():
        doc_type = UNKNOWN_TYPE
    case = normalize_case_number(raw.get("case_number"))
    try:
        confidence = float(raw.get("confidence") or 0)
    except (TypeError, ValueError):
        confidence = 0.0
    return {
        "court": court,
        "section": section,
        "case_number": case,
        "client": _clean_suggestion_name(raw.get("client")),
        "opponent": _clean_suggestion_name(raw.get("opponent")),
        "doc_type": doc_type,
        "subject": str(raw.get("subject") or "غير محدد").strip()[:200],
        "hearing_date": (str(raw.get("hearing_date") or "").strip()
                         if re.fullmatch(r"\d{4}-\d{2}-\d{2}",
                                         str(raw.get("hearing_date") or "").strip())
                         else "غير محدد"),
        "confidence": max(0.0, min(1.0, confidence)),
        "evidence": str(raw.get("evidence") or "غير محدد").strip()[:300],
        "reason": str(raw.get("reason") or "").strip()[:300],
    }


def append_gemini_log(dest: Path, rec: FileRecord, kind: str,
                        status: str) -> Path:
    """سجل محلي بكل إرسال، دون أي نسخة من المحتوى المرسل."""
    reports = Path(dest) / REPORTS_DIR
    reports.mkdir(parents=True, exist_ok=True)
    path = reports / GEMINI_LOG_NAME
    if not rec.sha256:
        try:
            rec.sha256 = sha256_of(rec.source)
        except OSError:
            rec.sha256 = ""
    new_file = not path.exists()
    with open(path, "a", newline="", encoding="utf-8-sig") as fh:
        writer = csv.writer(fh)
        if new_file:
            writer.writerow(["التاريخ", "اسم الملف", "SHA-256",
                             "النموذج", "نوع الحمولة", "الحالة"])
        writer.writerow([
            datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            rec.source.name, rec.sha256, GEMINI_MODEL, kind, status])
    return path


def gemini_suggest(rec: FileRecord, payload: GeminiPayload,
                     api_key: str, dest: Path, transport=None,
                     timeout: int = GEMINI_TIMEOUT) -> dict:
    """
    يرسل الحمولة المعاينة سلفًا إلى Google Gemini ويرجع اقتراحًا متحققًا منه
    محليًا. يُسجَّل الإرسال محليًا نجاحًا أو فشلًا، بلا محتوى وبلا مفتاح.
    transport قابل للحقن في الاختبارات حتى لا يُتصل بالشبكة إطلاقًا.
    """
    key = (api_key or "").strip()
    if not key:
        raise GeminiError(
            "مفتاح Gemini API غير مضبوط — أدخله في خانة المساعد واحفظه أولًا")
    headers = {
        "x-goog-api-key": key,
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    send = transport or _mistral_http_transport
    try:
        status, data = send(GEMINI_URL, headers,
                            build_gemini_request(payload), timeout)
    except (urllib.error.URLError, socket.timeout, TimeoutError, OSError):
        append_gemini_log(dest, rec, payload.kind, "فشل اتصال")
        raise GeminiError(
            "تعذّر الاتصال بـ Google Gemini (شبكة أو مهلة منتهية)") from None
    if status != 200:
        append_gemini_log(dest, rec, payload.kind, f"خطأ HTTP {status}")
        if status in (401, 403):
            raise GeminiError(
                "Google رفضت المفتاح (401/403) — المفتاح غير صالح أو منتهي")
        if status == 429:
            raise GeminiError("Gemini: تجاوز حد المعدل/الحصة (429) — أعد لاحقًا")
        raise GeminiError(f"Gemini أرجعت خطأ HTTP {status}")
    try:
        suggestion = parse_gemini_suggestion(data)
    except GeminiError:
        append_gemini_log(dest, rec, payload.kind, "رد غير قابل للقراءة")
        raise
    append_gemini_log(dest, rec, payload.kind, "اقتراح مستلم")
    return suggestion


def _classified_target_dir(dest: Path, cls: Classification) -> Path:
    return dest.joinpath(*classified_parts(cls))


def apply_gemini_suggestion(rec: FileRecord, suggestion: dict,
                              dest: Path, dry_run: bool) -> str:
    """
    تطبيق اقتراح قبله المستعمل صراحة: تحديث الحقول، وإن اكتملت
    (موكل + رقم قضية + هيئة) صار مصنفًا ونُقلت نسخة المراجعة التي
    أنشأها التطبيق إلى مجلدها — الأصل في المصدر لا يُلمس أبدًا.
    """
    cls = rec.classification
    if suggestion["court"] != "غير محدد":
        cls.court = suggestion["court"]
        cls.council = council_for_court(cls.court)
    if suggestion["section"] != "غير محدد":
        cls.section = suggestion["section"]
    # الأقسام مقيدة بهيئتها: الإدارية استعجالي/عادي فقط (والاستئناف
    # غرفة مرقمة صريحة)، فلا قسم مخترع من النموذج يدخل المسار.
    if cls.court.startswith("المحكمة الإدارية"):
        allowed = {"القسم الاستعجالي", "القسم العادي"}
        if cls.court.startswith("المحكمة الإدارية للاستئناف"):
            allowed |= {"الغرفة الأولى", "الغرفة الثانية", "الغرفة الثالثة",
                        "الغرفة الرابعة", "الغرفة الخامسة", "الغرف المجتمعة"}
        if cls.section not in allowed:
            cls.section = "القسم العادي"
    if suggestion["case_number"] != "غير محدد":
        cls.case_number = suggestion["case_number"]
    if suggestion["client"] != "غير محدد":
        cls.client = suggestion["client"]
    if suggestion["opponent"] != "غير محدد":
        cls.opponent = suggestion["opponent"]
    if suggestion["doc_type"] != UNKNOWN_TYPE:
        cls.doc_type = suggestion["doc_type"]
    if suggestion.get("hearing_date") not in (None, "", "غير محدد"):
        cls.hearing_date = suggestion["hearing_date"]
    cls.nature = NATURE_BY_SECTION.get(cls.section, cls.nature)
    cls.reasons.append(
        f"اقتراح Gemini قبله المستعمل (ثقة النموذج "
        f"{suggestion['confidence']:.0%}): {suggestion['evidence']}")
    complete = bool(cls.client and cls.case_number != UNKNOWN_CASE
                    and cls.court != UNKNOWN_COURT)
    if not complete:
        return ("قُبل الاقتراح وحُدّثت الحقول، لكن الملف يبقى "
                "«للمراجعة» لنقص موكل أو رقم قضية أو هيئة.")
    cls.confidence = max(cls.confidence, 0.9)
    cls.review_reason = ""
    registry = _load_client_registry(dest)
    if cls.client not in registry:
        registry[cls.client] = max(registry.values(), default=0) + 1
        if not dry_run:
            _save_client_registry(dest, registry)
    cls.client_number = registry[cls.client]
    rec.new_name = proposed_name(rec.source, cls)
    target_dir, short_name = shorten_dest(dest, classified_parts(cls), rec.new_name)
    rec.new_name = short_name
    old_copy = Path(rec.destination) if rec.destination else None
    if dry_run:
        rec.destination = str(target_dir / rec.new_name)
        rec.status = "مصنف"
        return "قُبل الاقتراح: صار الملف مصنفًا في خطة التجربة."
    try:
        target_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return f"تعذر إنشاء مجلد الوجهة وبقي الملف للمراجعة: {exc}"
    target = unique_dest(target_dir, rec.new_name)
    if old_copy and old_copy.exists() and old_copy.resolve() != target.resolve():
        shutil.move(str(old_copy), str(target))  # نسخة التطبيق، لا الأصل
    else:
        shutil.copy2(rec.source, target)
    rec.destination = str(target)
    rec.new_name = target.name
    rec.status = "مصنف"
    return f"قُبل الاقتراح وصار الملف مصنفًا: {target}"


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
        print(f"وثيقة المتابعة الشاملة: {office['global_followup']}")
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
    root.geometry("860x820")
    root.minsize(680, 640)

    style = ttk.Style()
    try:
        style.theme_use("clam")
    except tk.TclError:
        pass

    src_var, dst_var = tk.StringVar(), tk.StringVar()
    dry_var = tk.BooleanVar(value=True)  # التجربة أولًا افتراضيًا
    mistral_var = tk.BooleanVar(value=False)  # Mistral OCR مطفأ افتراضيًا
    waraqa_var = tk.BooleanVar(value=True)    # Waraqa المحلي مفعَّل افتراضيًا
    # مساعد Gemini: اختياري ومعطَّل افتراضيًا، ثانوي عند الالتباس فقط
    gemini_var = tk.BooleanVar(value=False)
    gemini_key_var = tk.StringVar()
    ai_status_var = tk.StringVar(value="مساعد Gemini معطَّل (القواعد المحلية هي الأصل).")
    state = {"records": [], "source": None, "dest": None, "dry": True,
             "review": []}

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

    ttk.Checkbutton(frame, text=_gui_text("وضع التجربة: تقارير فقط دون نسخ أو تنظيم "
                    "(مفعَّل افتراضيًا — ألغِ التفعيل للتنظيم الفعلي)"),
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

    ttk.Checkbutton(
        frame,
        text=_gui_text("مساعد Gemini البصري (Google) للملفات الملتبسة فقط "
             "— اختياري ومعطَّل افتراضيًا، ثانوي والقواعد المحلية هي الأصل؛ "
             "لا إرسال إلا بمعاينة وتحذير وضغطك لكل ملف"),
        variable=gemini_var).grid(row=7, column=0, columnspan=3,
                                     sticky="w", pady=(2, 2))

    ttk.Label(frame, text=_gui_text("مفتاح Gemini API (يُحفظ مشفرًا في مخزن أسرار النظام):")).grid(
        row=8, column=0, sticky="e", pady=4)
    ttk.Entry(frame, textvariable=gemini_key_var, show="*").grid(
        row=8, column=1, sticky="ew", pady=4)
    key_btns = ttk.Frame(frame)
    key_btns.grid(row=8, column=2, padx=6)
    save_key_btn = ttk.Button(key_btns, text=_gui_text("حفظ المفتاح"))
    save_key_btn.pack(side="left", padx=2)
    delete_key_btn = ttk.Button(key_btns, text=_gui_text("حذف"))
    delete_key_btn.pack(side="left", padx=2)

    ttk.Label(frame, textvariable=ai_status_var, wraplength=780).grid(
        row=9, column=0, columnspan=3, sticky="w", pady=(2, 6))

    progress_bar = ttk.Progressbar(frame, mode="determinate")
    progress_bar.grid(row=10, column=0, columnspan=3, sticky="ew", pady=6)

    log = tk.Text(frame, height=10, wrap="word")
    log.grid(row=11, column=0, columnspan=3, sticky="nsew", pady=6)
    log.tag_configure("rtl", justify="right")
    frame.rowconfigure(11, weight=1)

    ttk.Label(frame, text=_gui_text("ملفات «للمراجعة» الملتبسة (اختر ملفًا ثم اطلب اقتراح Gemini):")).grid(
        row=12, column=0, columnspan=3, sticky="w", pady=(6, 2))
    review_list = tk.Listbox(frame, height=5)
    review_list.grid(row=13, column=0, columnspan=3, sticky="ew", pady=2)
    ask_btn = ttk.Button(
        frame,
        text=_gui_text("طلب اقتراح Gemini للملف المختار (معاينة وتحذير قبل أي إرسال)"),
        state="disabled")
    ask_btn.grid(row=14, column=0, columnspan=3, pady=(2, 6))

    def say(message: str):
        log.insert("end", _gui_text(message) + "\n", "rtl")
        log.see("end")
        root.update_idletasks()

    def refresh_key_status():
        if load_gemini_key():
            ai_status_var.set(_gui_text(
                "مفتاح Gemini API محفوظ مشفرًا. المساعد معطَّل حتى تفعّله، "
                "ولا إرسال إلا بمعاينة وضغطك لكل ملف ملتبس."))
        else:
            ai_status_var.set(_gui_text(
                "مساعد Gemini معطَّل (القواعد المحلية هي الأصل). "
                "لاستعماله: فعّله، أدخل مفتاح Gemini API، واضغط «حفظ المفتاح»."))

    def save_key():
        try:
            save_gemini_key(gemini_key_var.get())
        except GeminiError as exc:
            messagebox.showerror(_gui_text(APP_NAME), _gui_text(str(exc)))
            return
        gemini_key_var.set("")  # لا يبقى المفتاح ظاهرًا في الواجهة
        refresh_key_status()
        say("حُفظ مفتاح Gemini API مشفرًا في مخزن أسرار هذا الجهاز.")

    def delete_key():
        if delete_gemini_key():
            say("حُذف مفتاح Gemini API المحفوظ.")
        refresh_key_status()

    save_key_btn.config(command=save_key)
    delete_key_btn.config(command=delete_key)
    refresh_key_status()

    def refresh_review():
        state["review"] = [r for r in state["records"]
                            if r.status == "للمراجعة"]
        review_list.delete(0, "end")
        for rec in state["review"]:
            review_list.insert(
                "end", _gui_text(
                    f"{rec.source.name} — {rec.classification.review_reason}"))
        ask_btn.config(state="normal" if state["review"] else "disabled")

    def show_suggestion(rec, suggestion):
        win = tk.Toplevel(root)
        win.title(_gui_text("اقتراح Gemini — اقتراح فقط، القرار لك"))
        win.geometry("680x520")
        text = tk.Text(win, wrap="word")
        text.pack(fill="both", expand=True, padx=12, pady=12)
        text.insert("end", _gui_text(
            f"الملف: {rec.source.name}\n"
            f"هيئة التسجيل: {suggestion['court']}\n"
            f"القسم/الغرفة: {suggestion['section']}\n"
            f"رقم القضية: {suggestion['case_number']}\n"
            f"الموكل: {suggestion['client']}\n"
            f"الخصم: {suggestion['opponent']}\n"
            f"نوع الوثيقة: {suggestion['doc_type']}\n"
            f"ثقة النموذج: {suggestion['confidence']:.0%}\n"
            f"الدليل من الوثيقة: {suggestion['evidence']}\n"
            f"تعليل النموذج: {suggestion['reason']}\n\n"
            "هذا اقتراح فقط. القبول يحدّث الحقول، وإن اكتملت صار "
            "الملف مصنفًا ونُقلت نسخة المراجعة إلى مجلدها؛ الأصل "
            "في المصدر لا يُلمس."))
        text.config(state="disabled")
        btns = ttk.Frame(win)
        btns.pack(pady=10)

        def accept():
            message = apply_gemini_suggestion(
                rec, suggestion, state["dest"], state["dry"])
            say(message)
            write_reports(state["records"], state["dest"],
                          state["source"], state["dry"])
            if not state["dry"]:
                write_office_outputs(state["records"], state["dest"])
            refresh_review()
            win.destroy()

        ttk.Button(btns, text=_gui_text("قبول الاقتراح"),
                   command=accept).pack(side="left", padx=6)
        ttk.Button(btns, text=_gui_text("رفض — يبقى للمراجعة"),
                   command=win.destroy).pack(side="left", padx=6)

    def ask_gemini():
        if not gemini_var.get():
            messagebox.showwarning(
                _gui_text(APP_NAME),
                _gui_text("فعّل خانة مساعد Gemini أولًا. هو اختياري "
                          "ومعطَّل افتراضيًا، والقواعد المحلية هي الأصل."))
            return
        selection = review_list.curselection()
        if not selection:
            messagebox.showwarning(_gui_text(APP_NAME),
                                   _gui_text("اختر ملفًا ملتبسًا من قائمة «للمراجعة» أولًا."))
            return
        rec = state["review"][selection[0]]
        api_key = load_gemini_key()
        if not api_key:
            messagebox.showwarning(
                _gui_text(APP_NAME),
                _gui_text("أدخل مفتاح Gemini API واحفظه أولًا "
                          "(يُحفظ مشفرًا في مخزن أسرار جهازك)."))
            return
        try:
            payload = build_gemini_payload(rec)
        except GeminiError as exc:
            messagebox.showerror(_gui_text(APP_NAME), _gui_text(str(exc)))
            return
        # معاينة دقيقة وتحذير صريح قبل أي إرسال — لا إرسال صامت أبدًا
        win = tk.Toplevel(root)
        win.title(_gui_text("معاينة ما سيُرسَل إلى Google Gemini — تحذير"))
        win.geometry("760x620")
        text = tk.Text(win, wrap="word")
        text.pack(fill="both", expand=True, padx=12, pady=12)
        text.insert("end", _gui_text(gemini_preview_text(rec, payload)))
        text.config(state="disabled")
        btns = ttk.Frame(win)
        btns.pack(pady=10)

        def send_now():
            win.destroy()
            ask_btn.config(state="disabled")
            ai_status_var.set(_gui_text(
                "الآن نموذج Gemini يستعمل الذكاء الاصطناعي في فحص "
                f"الملف «{rec.source.name}» من أجل أرشفته…"))
            say(f"الآن نموذج Gemini يفحص بالذكاء الاصطناعي: {rec.source.name}")
            progress_bar.config(mode="indeterminate")
            progress_bar.start(12)
            import queue
            import threading
            results: queue.Queue = queue.Queue()

            def worker():
                try:
                    results.put(("ok", gemini_suggest(
                        rec, payload, api_key, state["dest"])))
                except GeminiError as exc:
                    results.put(("error", str(exc)))
                except Exception as exc:  # noqa: BLE001
                    results.put(("error", f"خطأ غير متوقع ({type(exc).__name__})"))

            threading.Thread(target=worker, daemon=True).start()

            def poll():
                try:
                    kind, value = results.get_nowait()
                except queue.Empty:
                    root.after(200, poll)
                    return
                progress_bar.stop()
                progress_bar.config(mode="determinate", value=0)
                ask_btn.config(state="normal")
                if kind == "error":
                    ai_status_var.set(_gui_text(f"مساعد Gemini: {value}"))
                    say(f"مساعد Gemini: {value}")
                    messagebox.showerror(_gui_text(APP_NAME), _gui_text(value))
                else:
                    ai_status_var.set(_gui_text(
                        "وصل اقتراح Gemini. راجعه واقبله أو ارفضه — "
                        "لا تصنيف نهائي إلا بقبولك."))
                    show_suggestion(rec, value)

            root.after(200, poll)

        ttk.Button(btns, text=_gui_text("إرسال الآن إلى Google Gemini"),
                   command=send_now).pack(side="left", padx=6)
        ttk.Button(btns, text=_gui_text("إلغاء — لا ترسل شيئًا"),
                   command=win.destroy).pack(side="left", padx=6)

    ask_btn.config(command=ask_gemini)

    def start():
        source, dest = src_var.get().strip(), dst_var.get().strip()
        if not source or not dest:
            messagebox.showwarning(_gui_text(APP_NAME), _gui_text("اختر مجلد المصدر ومجلد الوجهة أولًا."))
            return
        if dry_var.get():
            say("وضع التجربة مفعَّل: ستُكتب التقارير فقط، دون نسخ أو تنظيم فعلي. "
                "للتنظيم الفعلي ألغِ تفعيل خانة «وضع التجربة» ثم أعد البدء.")
        elif not messagebox.askyesno(
                _gui_text(APP_NAME),
                _gui_text("سيبدأ التنظيم الفعلي: نسخ الملفات إلى مجلد الوجهة "
                          "دون نقل أو حذف الأصول. هل تواصل؟")):
            say("أُلغي التنظيم الفعلي قبل البدء.")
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
            state.update(records=records, source=Path(source),
                         dest=Path(dest), dry=dry_var.get())
            refresh_review()
            if state["review"]:
                say(f"ملفات ملتبسة للمراجعة: {len(state['review'])} — "
                    "يمكنك اختيار ملف وطلب اقتراح Gemini إن فعّلت "
                    "المساعد، بمعاينة وتحذير قبل أي إرسال.")
            csv_path, html_path = write_reports(
                records, Path(dest), Path(source), dry_var.get())
            if not dry_var.get():
                office = write_office_outputs(records, Path(dest))
                say(f"قضايا ببطاقة ومتابعة: {office['cases']} — "
                    f"تنبيهات جلسات: {office['alerts']}")
            say(f"وثيقة المتابعة الشاملة: {office['global_followup']}")
            summary = summarize(records)
            say("\n=== الملخص ===")
            for key, value in summary.items():
                say(f"{key}: {value}")
            say(f"التقرير: {html_path}")
            if dry_var.get():
                messagebox.showinfo(
                    _gui_text(APP_NAME),
                    _gui_text("انتهت التجربة: كُتبت التقارير فقط ولم يُنسخ أو يُنظَّم "
                              "أي ملف. للتنظيم الفعلي ألغِ تفعيل خانة «وضع التجربة» "
                              "ثم اضغط «ابدأ الأرشفة» من جديد."))
            else:
                messagebox.showinfo(_gui_text(APP_NAME), _gui_text("انتهى التنظيم الفعلي. راجع التقرير ومجلدات المراجعة."))
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror(_gui_text(APP_NAME), _gui_text(f"حدث خطأ:\n{exc}"))
            say(f"خطأ: {exc}")
        finally:
            start_btn.config(state="normal")

    start_btn = ttk.Button(frame, text=_gui_text("ابدأ الأرشفة"), command=start)
    start_btn.grid(row=15, column=0, columnspan=3, pady=10)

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
