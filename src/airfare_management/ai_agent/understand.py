"""Work out what the user means before searching the help library.

Users type fast and loosely ("whats app perport to managar not coming"). This module fixes the
common misspellings, expands HR shorthand into the words the guides use, recognises what kind of
answer is wanted (steps, a fix, a definition, live numbers) and folds a short follow-up such as
"and for route shift?" or "explain simpler" into the previous question.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

STYLES = ("simple", "steps", "detailed", "example")

_TYPOS = {
    "attendence": "attendance", "attandance": "attendance", "atendance": "attendance",
    "attendace": "attendance", "attendanc": "attendance",
    "perport": "report", "reprot": "report", "raport": "report", "reoprt": "report", "repot": "report",
    "managar": "manager", "manger": "manager", "manegar": "manager", "maneger": "manager",
    "mangers": "managers", "managars": "managers", "managment": "management",
    "salery": "salary", "sallary": "salary", "salry": "salary",
    "emploee": "employee", "employe": "employee", "empolyee": "employee", "employes": "employees",
    "shif": "shift", "shitf": "shift", "shifts": "shifts", "sheft": "shift",
    "overtim": "overtime", "overtme": "overtime",
    "airfair": "airfare", "airefare": "airfare", "arifare": "airfare",
    "ticet": "ticket", "tiket": "ticket", "tickt": "ticket",
    "leav": "leave", "laon": "loan", "lone": "loan", "loane": "loan",
    "contarct": "contract", "contrat": "contract", "contrct": "contract",
    "certifcate": "certificate", "certficate": "certificate", "certificat": "certificate",
    "whatsup": "whatsapp", "watsapp": "whatsapp", "whatsap": "whatsapp", "watsap": "whatsapp",
    "whatapp": "whatsapp", "whtsapp": "whatsapp",
    "biomatric": "biometric", "biometrc": "biometric", "bio-metric": "biometric",
    "pasword": "password", "passwrod": "password", "pasward": "password",
    "diffrent": "different", "diffrect": "different", "explaination": "explanation",
    "setings": "settings", "settigs": "settings", "seting": "setting",
    "delet": "delete", "deleat": "delete", "assigment": "assignment", "asign": "assign",
    "notifcation": "notification", "notfication": "notification",
    "balence": "balance", "ballance": "balance", "blance": "balance",
    "entitelment": "entitlement", "entitlment": "entitlement",
    "comission": "commission", "commision": "commission", "comision": "commission",
    "dashbord": "dashboard", "finace": "finance", "punsh": "punch", "pnch": "punch",
    "absant": "absent", "absnt": "absent", "lateness": "late",
    "recieve": "receive", "recived": "received", "reciept": "receipt",
    "documnet": "document", "documnt": "document", "expiry": "expiry", "expirey": "expiry",
    "gratuty": "gratuity", "gratuity": "gratuity", "vaction": "vacation", "vacaton": "vacation",
    "aproval": "approval", "aprove": "approve", "approvel": "approval",
    "warnning": "warning", "warrning": "warning", "promtion": "promotion",
}

_PHRASES = (
    (re.compile(r"\bwhat'?s\s*app\b|\bwhats\s+app\b", re.IGNORECASE), "whatsapp"),
    (re.compile(r"\bover\s+time\b", re.IGNORECASE), "overtime"),
    (re.compile(r"\bair\s+fare\b", re.IGNORECASE), "airfare"),
    (re.compile(r"\b(late\s+com(e|er|ers|ing)|com(e|es|ing)\s+late|arriv(e|es|ing)\s+late)\b", re.IGNORECASE),
     "late arrival"),
    (re.compile(r"\b(clock|check|sign)(ed)?[\s-]*in\b", re.IGNORECASE), "punch in"),
    (re.compile(r"\b(clock|check|sign)(ed)?[\s-]*out\b", re.IGNORECASE), "punch out"),
    (re.compile(r"\b(day|week)[\s-]*off\b", re.IGNORECASE), "weekly off"),
    (re.compile(r"\bpay\s+slip\b", re.IGNORECASE), "payslip"),
    (re.compile(r"\bself[\s-]+service\b", re.IGNORECASE), "self service"),
    (re.compile(r"\(\s*r\s*\)", re.IGNORECASE), " route shift "),
)

# Shorthand -> words the guides and screens actually use (added to the search, never shown).
_GLOSSARY = {
    "ot": "overtime", "rm": "reporting manager", "wa": "whatsapp message", "hr": "hr human resources",
    "ess": "employee self service", "emi": "loan installment", "eos": "end of service gratuity",
    "eosb": "end of service gratuity", "cpr": "cpr id card document", "cr": "commercial registration",
    "pdf": "pdf print", "id": "identity document", "gosi": "gosi social insurance",
    "lmra": "lmra work permit visa", "roster": "shift assignment roster",
    "route": "route shift", "punch": "punch attendance biometric", "late": "late arrival shift start",
    "absent": "no punch absent not reported", "manager": "reporting manager reporting to",
    "managers": "reporting manager reporting to", "ticket": "airfare ticket",
    "airfare": "airfare allowance ticket", "whatsapp": "whatsapp message alert",
    "alert": "alert whatsapp", "report": "report", "leave": "leave vacation", "vacation": "leave vacation",
    "biometric": "biometric device punch sync", "device": "biometric device", "login": "sign in password",
    "password": "password sign in user", "role": "role permission user", "permission": "role permission",
    "letter": "letter document studio", "fine": "mistake fine deduction", "deduction": "deduction fine loan",
    "salary": "salary basic allowance", "increment": "salary revision", "raise": "salary revision",
}

# Arabic stems -> the English words the guides and screens use. Matched as substrings so prefixes
# such as ال / و / ب and plural forms still hit; the guides themselves are English.
_AR_GLOSSARY = {
    "تذكر": "airfare ticket", "تذاكر": "airfare ticket", "طيران": "airfare ticket", "سفر": "travel ticket",
    "قرض": "loan", "قروض": "loan", "سلف": "loan advance", "قسط": "loan installment", "أقساط": "loan installment",
    "اقساط": "loan installment", "إجاز": "leave vacation", "اجاز": "leave vacation",
    "موظف": "employee", "حضور": "attendance", "انصراف": "punch out attendance",
    "بصم": "punch biometric", "تأخ": "late arrival", "تاخ": "late arrival", "غياب": "absent", "غائب": "absent",
    "إضافي": "overtime", "اضافي": "overtime", "وردي": "shift", "دوام": "shift working hours",
    "راتب": "salary", "رواتب": "salary payroll", "عمول": "commission", "المالية": "finance ledger",
    "سمة": "color theme", "سمات": "color theme", "ثيم": "color theme", "ألوان": "color theme",
    "الوان": "color theme", "مظهر": "color theme", "إعداد": "settings", "اعداد": "settings",
    "واتس": "whatsapp message", "تقرير": "report", "تقارير": "report", "مستند": "document",
    "وثيق": "document", "وثائق": "document", "جواز": "passport document expiry",
    "تأشير": "visa document expiry", "تاشير": "visa document expiry", "خطاب": "letter document studio",
    "شهاد": "certificate letter", "عقد": "contract", "نموذج": "hr form builder", "نماذج": "hr form builder",
    "طلب": "ess request", "طلبات": "ess request", "موافق": "approval approve", "الوارد": "inbox needs attention",
    "كلمة المرور": "password sign in", "كلمة السر": "password sign in", "دخول": "sign in login",
    "صلاحي": "role permission", "مستخدم": "user account", "مدير": "manager reporting manager",
    "استيراد": "import excel", "تصدير": "export excel", "إكسل": "excel", "اكسل": "excel",
    "هاتف": "phone mobile layout", "جوال": "phone mobile layout", "لوحة": "dashboard",
    "الرئيسية": "dashboard home", "مساعد": "help assistant", "ذكاء": "help assistant local ai",
    "نسخ احتياطي": "backup", "سجل التدقيق": "audit log", "شركة": "company",
}
_ARABIC = re.compile(r"[\u0600-\u06FF]")

_AR_INTENTS = {
    "troubleshoot": re.compile(r"لا\s*(يعمل|تعمل|يظهر|تظهر|يصل|تصل|يحفظ|يفتح)|مشكل|خطأ|خطا|فشل|لماذا|عطل"),
    "live_data": re.compile(r"(?:^|\s)كم(?:\s|$)|عدد|حالة|الآن|حالياً|حاليا"),
    "how_to": re.compile(r"كيف|طريقة|خطوات|أريد|اريد|أضيف|اضيف|إضافة|اضافة|تغيير|تعديل|حذف|إصدار|اصدار"),
    "where": re.compile(r"أين|اين|في\s+أي\s+(شاشة|صفحة)"),
    "when": re.compile(r"متى"),
    "what_is": re.compile(r"ما\s+(هو|هي)|ماذا|معنى|الفرق|اشرح"),
}

_INTENTS = (
    ("troubleshoot", re.compile(
        r"\b(not\s+(working|coming|sent|sending|showing|received|receiving|getting|arriving|saving|loading|"
        r"opening|updating)|doesn'?t|didn'?t|isn'?t|aren'?t|won'?t|did\s+not|does\s+not|error|fail\w*|wrong|"
        r"problem|issue|stuck|cannot|can'?t|unable|missing|why\s+(is|are|does|did|do|not|no))\b",
        re.IGNORECASE)),
    ("live_data", re.compile(
        r"\b(how\s+many|count\s+of|number\s+of|total\s+(number|count)|right\s+now|currently|"
        r"current\s+(value|setting)|is\s+(it\s+)?set\s+to|our\s+(late|rule|setting|shift))\b", re.IGNORECASE)),
    ("how_to", re.compile(
        r"\b(how\s+(do|can|to|should|would)|steps?\s+to|where\s+(do|can)\s+i|i\s+want\s+to|i\s+need\s+to|"
        r"add|create|set\s*up|setup|configure|change|update|edit|delete|remove|assign|send|import|upload|"
        r"export|print|generate|enable|disable|register|approve|issue|make)\b", re.IGNORECASE)),
    ("where", re.compile(r"\b(where|which\s+(screen|page|menu|tab))\b", re.IGNORECASE)),
    ("when", re.compile(r"\b(when|what\s+time|how\s+often|schedule[ds]?)\b", re.IGNORECASE)),
    ("what_is", re.compile(
        r"\b(what\s+(is|are|does|do)|meaning|means?|define|definition|difference|explain|purpose)\b",
        re.IGNORECASE)),
)

_STYLE_ASK = (
    ("simple", re.compile(r"\b(simpl\w*|easy|easier|plain|short(er)?|in\s+brief|briefly|layman|basic)\b",
                          re.IGNORECASE)),
    ("steps", re.compile(r"\b(step[\s-]*by[\s-]*step|steps|one\s+by\s+one|procedure)\b", re.IGNORECASE)),
    ("detailed", re.compile(r"\b(more\s+detail\w*|detailed|in\s+detail|deep(er)?|full\s+explanation|"
                            r"elaborate|explain\s+more|tell\s+me\s+more)\b", re.IGNORECASE)),
    ("example", re.compile(r"\b(example|for\s+instance|sample|show\s+me\s+how\s+it\s+looks)\b", re.IGNORECASE)),
)

# A reply like "explain simpler" or "and route shift?" only makes sense with the previous question.
_FOLLOW_UP = re.compile(
    r"^\s*(and|also|but|then|so|ok(ay)?|what\s+about|how\s+about|same\s+for|for|it|this|that|these|those|"
    r"they|why|more|again|explain|simpler|another|else|example)\b",
    re.IGNORECASE,
)
_TOKEN = re.compile(r"[a-z0-9']+")
_STYLE_ONLY_WORDS = frozenset(
    "please explain again simpler simple easy easier plain shorter short in brief briefly more detail detailed "
    "deep deeper give me an a example for instance step by steps it this that way different words with "
    "one show how looks tell can you".split()
)


@dataclass
class Understanding:
    original: str
    cleaned: str
    search_query: str
    intent: str
    style: str
    follow_up: bool = False
    topic: str = ""
    expansions: list[str] = field(default_factory=list)
    arabic: bool = False


def clean_text(text: str) -> str:
    """Fix common misspellings and phrase variants; keeps the user's wording otherwise."""
    out = re.sub(r"\s+", " ", text).strip()
    for pattern, replacement in _PHRASES:
        out = pattern.sub(replacement, out)

    def fix(match: re.Match[str]) -> str:
        word = match.group(0)
        fixed = _TYPOS.get(word.casefold())
        if fixed is None:
            return word
        return fixed.capitalize() if word[:1].isupper() else fixed

    return re.sub(r"\s+", " ", re.sub(r"[A-Za-z][A-Za-z-]*", fix, out)).strip()


def detect_intent(text: str) -> str:
    arabic = bool(_ARABIC.search(text))
    for intent, pattern in _INTENTS:
        if pattern.search(text):
            return intent
        ar = _AR_INTENTS.get(intent)
        if arabic and ar is not None and ar.search(text):
            return intent
    return "general"


def requested_style(text: str) -> str | None:
    for style, pattern in _STYLE_ASK:
        if pattern.search(text):
            return style
    return None


def default_style(intent: str) -> str:
    return "steps" if intent == "how_to" else "simple"


def expansions(text: str) -> list[str]:
    words = set(_TOKEN.findall(text.casefold()))
    extra: list[str] = []
    for word in sorted(words):
        meaning = _GLOSSARY.get(word)
        if meaning and meaning != word:
            extra.append(meaning)
    if _ARABIC.search(text):
        for stem, meaning in _AR_GLOSSARY.items():
            if stem in text and meaning not in extra:
                extra.append(meaning)
    return extra


def is_style_only(text: str) -> bool:
    words = _TOKEN.findall(text.casefold())
    return bool(words) and all(w in _STYLE_ONLY_WORDS for w in words)


def understand(question: str, *, history: list[dict[str, str]] | None = None, style: str | None = None) -> Understanding:
    """Clean the question, merge it with the previous turn when it is a follow-up, pick intent and style."""
    cleaned = clean_text(question)
    previous = ""
    for turn in reversed(history or []):
        if turn.get("question", "").strip():
            previous = clean_text(turn["question"])
            break

    words = _TOKEN.findall(cleaned.casefold())
    style_only = is_style_only(cleaned)
    follow_up = bool(previous) and (style_only or len(words) <= 6 and bool(_FOLLOW_UP.search(cleaned)))
    topic = previous if follow_up else cleaned
    intent_text = previous if style_only and previous else cleaned
    intent = detect_intent(intent_text)
    if intent == "general" and follow_up:
        intent = detect_intent(previous)

    chosen = style if style in STYLES else requested_style(cleaned) or default_style(intent)
    base = cleaned if not follow_up else (previous if style_only else f"{previous} {cleaned}")
    extra = expansions(base)
    return Understanding(
        original=question,
        cleaned=cleaned,
        search_query=" ".join([base, *extra]).strip(),
        intent=intent,
        style=chosen,
        follow_up=follow_up,
        topic=topic,
        expansions=extra,
        arabic=bool(_ARABIC.search(cleaned)),
    )
