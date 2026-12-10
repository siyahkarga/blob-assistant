"""
Blob Assistant — Pre-TTS Text Normalizer (Turkish + Multilingual).
Cleans markdown/code/URLs and expands Turkish times, percentages, units, and numbers
so local neural TTS models pronounce them naturally instead of stumbling.
"""

from __future__ import annotations

import re

_TR_ONES = ["", "bir", "iki", "üç", "dört", "beş", "altı", "yedi", "sekiz", "dokuz"]
_TR_TENS = ["", "on", "yirmi", "otuz", "kırk", "elli", "altmış", "yetmiş", "seksen", "doksan"]


def number_to_turkish(n: int) -> str:
    if n == 0:
        return "sıfır"
    if n < 0:
        return "eksi " + number_to_turkish(-n)
    parts: list[str] = []
    if n >= 1_000_000:
        millions, n = divmod(n, 1_000_000)
        parts.append(f"{number_to_turkish(millions)} milyon")
    if n >= 1000:
        thousands, n = divmod(n, 1000)
        parts.append("bin" if thousands == 1 else f"{number_to_turkish(thousands)} bin")
    if n >= 100:
        hundreds, n = divmod(n, 100)
        parts.append("yüz" if hundreds == 1 else f"{_TR_ONES[hundreds]} yüz")
    if n >= 10:
        tens, n = divmod(n, 10)
        parts.append(_TR_TENS[tens])
    if n > 0:
        parts.append(_TR_ONES[n])
    return " ".join(p for p in parts if p)


_TR_ABBREV = [
    (re.compile(r"\bvb\.", re.I), "ve benzeri"),
    (re.compile(r"\börn\.", re.I), "örneğin"),
    (re.compile(r"\bdk\b\.?", re.I), "dakika"),
    (re.compile(r"\bsn\b\.?", re.I), "saniye"),
    (re.compile(r"\bsa\b\.", re.I), "saat"),
    (re.compile(r"\bdr\.", re.I), "doktor"),
    (re.compile(r"°\s*C\b"), " derece"),
    (re.compile(r"\bGB\b"), " gigabayt"),
    (re.compile(r"\bMB\b"), " megabayt"),
    (re.compile(r"\bTL\b"), " lira"),
    (re.compile(r"€"), " euro"),
    (re.compile(r"\$"), " dolar"),
]


_ASCII_EMOTICONS = re.compile(
    r"(?<!\w)(?:[:;=8xX][\-o\*']?[\)\]\(\[dDpP/:\}\{@\|\\3*]|<3|</3|\^\^|\^_\^|o_O|O_o|T_T|;-?\)|:-?\)|:-?\(|:-?D|:-?P)(?!\w)"
)
_UNICODE_EMOJI = re.compile(
    "["
    "\U0001F1E0-\U0001F1FF"  # flags
    "\U0001F300-\U0001F5FF"  # symbols & pictographs
    "\U0001F600-\U0001F64F"  # emoticons
    "\U0001F680-\U0001F6FF"  # transport & map
    "\U0001F700-\U0001FAFF"  # extended pictographs
    "\U00002600-\U000027BF"  # misc symbols & dingbats
    "\U0000FE00-\U0000FE0F"  # variation selectors
    "\U0000200D"             # ZWJ
    "]+",
    flags=re.UNICODE,
)


def normalize_for_tts(text: str, lang: str = "tr") -> str:
    if not text:
        return ""
    # Strip think tags, fenced code blocks, inline code, URLs, emojis, ASCII emoticons (:) ;) :D <3), markdown
    t = re.sub(r"<\s*think\s*>.*?<\s*/\s*think\s*>", "", text, flags=re.I | re.S)
    t = re.sub(r"```.*?```", " ", t, flags=re.S)
    t = re.sub(r"`([^`]+)`", r"\1", t)
    t = re.sub(r"https?://\S+", "", t)
    t = re.sub(r"\[([^\]]+)\]\([^\)]+\)", r"\1", t)
    t = _UNICODE_EMOJI.sub(" ", t)
    t = _ASCII_EMOTICONS.sub(" ", t)
    t = re.sub(r"[*_#~>|•●▪▫]", " ", t)
    # Remove assistant prefixes like "Asistan:"
    t = re.sub(r"^(Asistan|Assistant|Assistent)\s*:\s*", "", t.strip(), flags=re.I)

    # Preserve line/paragraph breaks as spoken pauses instead of gluing lines flat together
    lines = [ln.strip() for ln in t.splitlines() if ln.strip()]
    rebuilt: list[str] = []
    for ln in lines:
        if ln and ln[-1] not in ".!?…,:;":
            rebuilt.append(ln + ".")
        else:
            rebuilt.append(ln)
    t = " ".join(rebuilt)

    # Spoken punctuation normalization so TTS pauses naturally instead of reading flat:
    # 1. Word/word slashes: "duymayı/yazmanı" -> "duymayı, yazmanı"
    t = re.sub(r"([A-Za-zÇĞİÖŞÜçğıöşü]+)\s*/\s*([A-Za-zÇĞİÖŞÜçğıöşü]+)", r"\1, \2", t)
    # 2. Parentheticals -> gentle comma pauses
    t = re.sub(r"\(\s*([^()]+?)\s*\)", r", \1, ", t)
    # 3. Em-dash, en-dash, spaced hyphen, semicolons -> comma pauses
    t = re.sub(r"\s*[—–;]\s*", ", ", t)
    t = re.sub(r"\s+-\s+", ", ", t)

    if lang.lower().startswith("tr"):
        # Percentages: %25 -> yüzde yirmi beş
        def _pct(m: re.Match) -> str:
            return f"yüzde {number_to_turkish(int(m.group(1)))}"

        t = re.sub(r"%\s*(\d{1,3})\b", _pct, t)
        t = re.sub(r"\b(\d{1,3})\s*%", _pct, t)

        # Clock times: 14:30 -> on dört otuz (must run BEFORE colon->comma conversion!)
        def _clock(m: re.Match) -> str:
            h, mn = int(m.group(1)), int(m.group(2))
            if mn == 0:
                return f"saat {number_to_turkish(h)}"
            return f"{number_to_turkish(h)} {number_to_turkish(mn)}"

        t = re.sub(r"\b([01]?\d|2[0-3]):([0-5]\d)\b", _clock, t)

        # Abbreviations & units
        for pat, repl in _TR_ABBREV:
            t = pat.sub(repl, t)

        # Standalone integers up to 999999
        def _num(m: re.Match) -> str:
            val = int(m.group(0))
            if val <= 999_999:
                return number_to_turkish(val)
            return m.group(0)

        t = re.sub(r"\b\d{1,6}\b", _num, t)

    # Colons (outside clock times already converted above) -> brief comma pause
    t = re.sub(r"\s*:\s*", ", ", t)
    # Ensure space after punctuation when followed by a letter (e.g. "tam.Günün" -> "tam. Günün")
    t = re.sub(r"([,!?;])([A-Za-zÇĞİÖŞÜçğıöşü])", r"\1 \2", t)
    t = re.sub(r"\.{3,}", "… ", t)
    # Collapse duplicate/stray punctuation
    t = re.sub(r"(?:,\s*){2,}", ", ", t)
    t = re.sub(r"\s+([,.!?…])", r"\1", t)
    t = re.sub(r"^\s*[,;]+\s*", "", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t[:2500]
