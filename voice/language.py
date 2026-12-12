"""
Blob Assistant — Fast Hybrid Language Detector & LLM Language Directive Builder.

Reliably detects the language of even very short or typo-ridden messages
(e.g., "ok lets tallk about the", "what you eman", "wie gehts", "blender ac",
"localhost:9876 burda", "default kupten 100 tane yap ust uste ve parcala")
without false-positive jumps to Danish/Portuguese/Norwegian on ASCII-Turkish commands!
"""

from __future__ import annotations

import re

LANG_NAMES: dict[str, tuple[str, str]] = {
    "tr": ("Turkish", "Yalnızca doğal Türkçe cevap ver. Başka dile geçme."),
    "en": (
        "English",
        "Reply STRICTLY in natural English ONLY. Do NOT reply in Turkish even though the system prompt or earlier messages are in Turkish.",
    ),
    "de": (
        "German",
        "Antworte AUSSCHLIESSLICH auf natürlichem Deutsch. Antworte NICHT auf Türkisch, auch wenn der System-Prompt oder frühere Nachrichten auf Türkisch sind.",
    ),
    "es": (
        "Spanish",
        "Responde ESTRICTAMENTE solo en español natural. NO respondas en turco aunque los mensajes anteriores estén en turco.",
    ),
    "fr": (
        "French",
        "Réponds STRICTEMENT en français naturel uniquement. Ne réponds PAS en turc même si les messages précédents sont en turc.",
    ),
    "ru": (
        "Russian",
        "Отвечай СТРОГО только на естественном русском языке. Не отвечай на турецком.",
    ),
    "ar": (
        "Arabic",
        "أجب باللغة العربية الطبيعية فقط. لا تجب بالتركية.",
    ),
    "it": (
        "Italian",
        "Rispondi ESCLUSIVAMENTE in italiano naturale. Non rispondere in turco.",
    ),
    "nl": (
        "Dutch",
        "Antwoord UITSLUITEND in natuurlijk Nederlands. Antwoord niet in het Turks.",
    ),
    "pt": (
        "Portuguese",
        "Responda ESTRITAMENTE apenas em português natural. Não responda em turco.",
    ),
}

# Distinctive high-frequency words for short/typo'd chat detection
_EN_WORDS = {
    "the", "you", "what", "how", "are", "is", "this", "that", "about", "lets", "let",
    "talk", "tallk", "tell", "me", "my", "your", "can", "could", "would", "should",
    "please", "thanks", "thank", "hello", "hey", "hi", "good", "morning", "night",
    "yes", "no", "why", "where", "when", "who", "want", "need", "like", "love",
    "mean", "eman", "think", "know", "just", "with", "for", "from", "have", "has",
    "do", "does", "did", "dont", "don't", "cant", "can't", "i'm", "im", "we", "they",
    "here", "there", "really", "very", "okay", "sure", "write", "make", "give",
    "show", "help", "english", "speak", "explain", "check", "open", "create",
    "news", "today", "tomorrow", "update", "updates", "latest", "weather", "report",
    "message", "messages", "stop", "reply", "every", "important", "summary", "briefing",
}

_DE_WORDS = {
    "ich", "du", "er", "sie", "wir", "ihr", "und", "oder", "aber", "nicht", "kein",
    "keine", "ist", "sind", "war", "bist", "bin", "haben", "hast", "hat", "wie",
    "was", "wer", "wo", "wann", "warum", "geht", "gehts", "geht's", "gut", "hallo",
    "guten", "morgen", "abend", "danke", "bitte", "ja", "nein", "kann", "kannst",
    "will", "möchte", "machst", "machen", "sag", "mir", "mich", "dich", "dir",
    "das", "der", "die", "den", "dem", "ein", "eine", "einen", "mit", "für", "von",
    "auf", "aus", "über", "schon", "noch", "sehr", "auch", "jetzt", "heute", "deutsch",
    "sprechen", "schreib", "hilfe", "hilf",
}

# Includes both proper Turkish AND ASCII-transliterated everyday/tech Turkish ("ac", "burda", "parcala", "dene", ...)
_TR_WORDS = {
    "ve", "bir", "bu", "şu", "su", "ben", "sen", "biz", "siz", "ama", "fakat", "için", "icin",
    "ile", "gibi", "daha", "çok", "cok", "nasıl", "nasil", "nasılsın", "nasilsin",
    "ne", "neden", "niye", "nerede", "nerde", "kim", "evet", "hayır", "hayir", "tamam", "tmam",
    "selam", "merhaba", "naber", "haber", "haberi", "haberler", "haberleri", "yeni",
    "özet", "ozet", "özeti", "ozeti", "güncel", "guncel", "önemli", "onemli", "ilgili",
    "yolla", "saniye", "saniyede", "dakika", "dakikada", "saat", "mesaj", "mesajlar",
    "iyiyim", "iyi", "kötü", "kotu", "güzel", "guzel",
    "var", "yok", "değil", "degil", "olur", "olmaz", "oldu", "olmus", "olan", "olsun",
    "yap", "yapar", "yapabilir", "yapiyor", "yapmiyor", "yapalım", "yapalim",
    "yaz", "yazdi", "yazdı", "yazma", "anlat", "söyle", "soyle", "gel", "git", "bak", "ver",
    "canım", "canim", "aşkım", "askim", "bugün", "bugun", "yarın", "yarin", "şimdi", "simdi",
    "burada", "burda", "şurada", "surda", "orada", "orda", "buraya", "oraya",
    "bana", "sana", "beni", "seni", "benim", "senin", "bunu", "sunu", "buna", "suna",
    "türkçe", "turkce", "lütfen", "lutfen", "teşekkür", "tesekkur", "sağol", "sagol",
    "mi", "mı", "mu", "mü", "mısın", "misin", "musun", "müsün",
    # Everyday & technical ASCII-Turkish verbs/particles (prevents DA/PT/NO false positives!)
    "aç", "ac", "kapa", "kapat", "ekle", "sil", "dene", "tekrar", "çalıştır", "calistir",
    "gönder", "gonder", "yükle", "yukle", "indir", "göster", "goster", "kur", "başlat", "baslat",
    "durdur", "değiştir", "degistir", "düzenle", "duzenle", "kaydet", "oku", "kontrol", "incele",
    "tane", "üst", "ust", "üste", "uste", "alt", "alta", "altına", "altina", "üzerine", "uzerine",
    "küp", "kup", "küpten", "kupten", "parçala", "parcala", "kır", "kir", "sahne", "sahneyi",
    "diyorsun", "diyor", "dedim", "dedin", "ya", "hani", "yani", "zaten", "falan", "felan",
    "yada", "veya", "sonra", "önce", "once", "hala", "böyle", "boyle", "şöyle", "öyle", "oyle",
    "başka", "baska", "aynı", "ayni", "hepsi", "tümü", "tumu", "biraz", "kadar", "sadece",
    "birşey", "birsey", "bişey", "bisey", "hiç", "hic", "hiçbir", "hicbir", "nasıl",
    "olmuyor", "çalışmıyor", "calismiyor", "lazım", "lazim", "gerek", "gerekli", "gerekiyor",
    "istiyorum", "isterim", "yoksa", "çünkü", "cunku", "eğer", "eger", "mesela", "aslında", "aslinda",
    "dosya", "foto", "resim", "ses", "ekran", "pencere", "eklenti", "kodu", "kod",
    "hata", "hatayi", "hatayı", "cikardi", "çıkardı", "cikti", "çıktı", "arastir", "araştır",
    "kullandigim", "kullandığım", "ajani", "ajanı", "agenti", "yapti", "yaptı",
}

_ES_WORDS = {
    "hola", "como", "cómo", "estas", "estás", "que", "qué", "por", "para", "gracias",
    "buenos", "buenas", "días", "noches", "quiero", "puedes", "hablar", "español",
    "donde", "dónde", "quien", "quién", "pero", "porque", "también", "muy", "bien",
}

_FR_WORDS = {
    "bonjour", "salut", "merci", "comment", "ça", "va", "oui", "non", "je", "tu",
    "nous", "vous", "avec", "pour", "dans", "mais", "très", "bien", "français",
    "parler", "peux", "veux", "quoi", "pourquoi", "où", "suis", "est",
}

_TR_CHARS = re.compile(r"[çğıöşüÇĞİÖŞÜ]")
_DE_CHARS = re.compile(r"[äöüßÄÖÜ]")
_CYRILLIC = re.compile(r"[\u0400-\u04FF]")
_ARABIC = re.compile(r"[\u0600-\u06FF]")
_CJK = re.compile(r"[\u3040-\u30FF\u4E00-\u9FFF]")

# ASCII-Turkish agglutinative verb/case endings (never applied to English/German words)
_TR_ASCII_SUFFIX_RE = re.compile(
    r"^[a-z]{3,}(?:yorum|yorsun|yoruz|miyor|muyor|iyor|uyor|ayla|eyle|uyla|yla|yle|dan|den|tan|ten|lari|leri|inda|inde|sina|sine)$"
)
_URL_HOST_PATH_RE = re.compile(
    r"(?:https?://\S+|(?:localhost|\d{1,3}(?:\.\d{1,3}){3})(?::\d+)?(?:/\S*)?|(?:/[\w.\-]+){2,})",
    re.I,
)
_SUPPORTED_LANGDETECT = set(LANG_NAMES.keys())


def detect_language(
    text: str,
    *,
    explicit_lang: str | None = None,
    stt_lang: str | None = None,
    fallback: str = "tr",
) -> str:
    """
    Determine target ISO-639-1 language code (`tr`, `en`, `de`, `es`, `fr`, `ru`, `ar`, ...).
    Priority:
      1. Explicit user lock (`explicit_lang` != "auto")
      2. Non-Latin script instant detection (Cyrillic, Arabic, CJK)
      3. Explicit language switch phrases ("speak english", "auf deutsch", "türkçe konuş")
      4. Lexical + distinctive-character + Turkish suffix scoring (handles short/typo'd EN/DE/TR/ES/FR cleanly!)
      5. `stt_lang` hint (if text is very short/ambiguous)
      6. High-confidence `langdetect` (>= 0.92 prob, >= 3 alphabetic words, supported language only)
      7. `fallback` (active conversation language, default "tr")
    """
    exp = (explicit_lang or "").strip().lower()
    if exp and exp not in ("auto", "default", ""):
        return exp.split("-")[0]

    clean = (text or "").strip()
    if not clean:
        return (stt_lang or fallback).split("-")[0].lower()

    # Non-Latin scripts
    if _ARABIC.search(clean):
        return "ar"
    if _CYRILLIC.search(clean):
        return "ru"
    if _CJK.search(clean):
        return "ja" if re.search(r"[\u3040-\u30FF]", clean) else "zh"

    # Explicit language switch phrases
    low = clean.lower()
    if any(p in low for p in ("speak english", "in english", "ingilizce konuş", "ingilizce konus", "ingilizce cevap")):
        return "en"
    if any(p in low for p in ("auf deutsch", "sprich deutsch", "almanca konuş", "almanca konus", "almanca cevap")):
        return "de"
    if any(p in low for p in ("türkçe konuş", "turkce konus", "türkçe cevap", "turkce cevap", "in turkish")):
        return "tr"

    # Strip pasted code blocks, (nested) JSON error payloads, UI error boilerplate, and URLs/paths
    # so pasting an English stack trace + asking a Turkish question still detects Turkish!
    prose = re.sub(r"```[\s\S]*?```", " ", clean)
    for _ in range(3):
        nxt = re.sub(r"\{[^{}]{6,}\}", " ", prose)
        if nxt == prose:
            break
        prose = nxt
    prose = re.sub(
        r"(?:❌\s*)?Agent Error|Reason:\s*[^\n]+|Check the Logs panel on the right for full tool outputs\.?|Traceback \(most recent call last\):[\s\S]*?(?=\n\n|$)",
        " ",
        prose,
        flags=re.I,
    )
    prose = _URL_HOST_PATH_RE.sub(" ", prose)
    if len(prose.strip()) < 3:
        prose = _URL_HOST_PATH_RE.sub(" ", clean)
    tokens = re.findall(r"[A-Za-zÇĞİÖŞÜçğıöşüÄÖÜäöüß']+", prose.lower())
    tok_set = [t.strip("'") for t in tokens if t.strip("'")]

    scores: dict[str, float] = {"tr": 0.0, "en": 0.0, "de": 0.0, "es": 0.0, "fr": 0.0}

    # Turkish-exclusive characters (ğ, ı, ş, İ) are a 100% Turkish fingerprint
    if re.search(r"[ğıİşĞŞ]", prose):
        scores["tr"] += 3.5
    if "ß" in prose or re.search(r"[äÄ]", prose):
        scores["de"] += 3.5
    if _TR_CHARS.search(prose):
        scores["tr"] += 0.6
    if _DE_CHARS.search(prose):
        scores["de"] += 0.4

    for tok in tok_set:
        if tok in _TR_WORDS:
            scores["tr"] += 1.5
        elif tok not in _EN_WORDS and tok not in _DE_WORDS and _TR_ASCII_SUFFIX_RE.match(tok):
            scores["tr"] += 1.2
        if tok in _EN_WORDS:
            scores["en"] += 1.5
        if tok in _DE_WORDS:
            scores["de"] += 1.5
        if tok in _ES_WORDS:
            scores["es"] += 1.5
        if tok in _FR_WORDS:
            scores["fr"] += 1.5

    best_lang, best_score = max(scores.items(), key=lambda kv: kv[1])
    sorted_scores = sorted(scores.values(), reverse=True)
    second_score = sorted_scores[1] if len(sorted_scores) > 1 else 0.0

    # Clear lexical winner (even for short ASCII-Turkish like "blender ac", "localhost:9876 burda", "tekrar dene"
    # or typo'd English/German like "what you eman" or "wie gehts"!)
    if best_score >= 1.5 and best_score >= second_score + 0.8:
        return best_lang

    # STT hint for short/ambiguous voice utterances
    if stt_lang and stt_lang.strip().lower() not in ("", "und", "auto"):
        return stt_lang.strip().lower().split("-")[0]

    # Guarded langdetect fallback ONLY for multi-word natural prose (>= 3 words, >= 14 chars, prob >= 0.92, supported lang)
    alpha_prose = " ".join(tok_set)
    if len(tok_set) >= 3 and len(alpha_prose) >= 14:
        try:
            from langdetect import DetectorFactory, detect_langs

            DetectorFactory.seed = 0
            candidates = detect_langs(alpha_prose)
            if candidates:
                top = candidates[0]
                code = str(top.lang).split("-")[0].lower()
                if top.prob >= 0.92 and code in _SUPPORTED_LANGDETECT:
                    return code
        except Exception:
            pass

    if best_score >= 1.2 and best_score > second_score:
        return best_lang
    return fallback.split("-")[0].lower()


def build_language_directive(lang_code: str, *, locked: bool = False) -> str:
    """Build a strong, unambiguous final-position system instruction so local LLMs NEVER stay stuck in Turkish."""
    code = (lang_code or "tr").split("-")[0].lower()
    if code in LANG_NAMES:
        name, rule = LANG_NAMES[code]
    else:
        name = code.upper()
        rule = f"Reply STRICTLY in {name} ONLY. Do NOT reply in Turkish."

    header = (
        f"[MANDATORY LANGUAGE LOCK: {name.upper()}]"
        if locked
        else f"[DETECTED USER LANGUAGE: {name.upper()} — MANDATORY]"
    )
    return f"{header}\n{rule}"
