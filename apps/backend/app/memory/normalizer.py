"""Category normalization and Hinglish/English/Devanagari bilingual token normalization."""

from __future__ import annotations

import functools
import re
import unicodedata

KEYWORD_NORMALIZER_VERSION: int = 2

CANONICAL_MEMORY_CATEGORIES: frozenset[str] = frozenset(
    {
        "preference",
        "personal_context",
        "project_context",
        "goal",
        "fact",
        "workflow",
        "alias",
        "other",
    }
)

_CATEGORY_ALIASES: dict[str, str] = {
    "preference": "preference",
    "preferences": "preference",
    "personal context": "personal_context",
    "personal_context": "personal_context",
    "personal-context": "personal_context",
    "project context": "project_context",
    "project_context": "project_context",
    "project-context": "project_context",
    "goal": "goal",
    "goals": "goal",
    "fact": "fact",
    "facts": "fact",
    "workflow": "workflow",
    "workflows": "workflow",
    "alias": "alias",
    "aliases": "alias",
    "other": "other",
}

# Lightweight deterministic Hinglish / English / Devanagari normalization & synonyms (ADR-004).
_SPELLING_CANONICAL: dict[str, str] = {
    "mei": "mein",
    "mai": "mein",
    "kr": "karo",
    "kardo": "karo",
    "mjhe": "mujhe",
    "btao": "batao",
    "bata": "batao",
    "chota": "chhota",
    "chote": "chhota",
    "pasnd": "pasand",
    "rakh": "rakho",
    "rakhna": "rakho",
    "likho": "likho",
    "banao": "banao",
    "kal": "kal",
    "आज": "aaj",
    "कल": "kal",
    "नाम": "naam",
    "बजट": "budget",
    "प्रोजेक्ट": "project",
    "पसंद": "pasand",
    "भाषा": "language",
    "हिंदी": "hindi",
    "हिंग्लिश": "hinglish",
    "मीटिंग": "meeting",
    "नोट्स": "notes",
    "लक्ष्य": "goal",
    "काम": "kaam",
    "संक्षिप्त": "concise",
    "छोटा": "chhota",
    "डेटाबेस": "database",
    "लैपटॉप": "laptop",
    "शहर": "city",
    "थीम": "theme",
    "फ़ॉर्मेट": "format",
    "नियम": "rule",
}

_BILINGUAL_SYNONYMS: dict[str, tuple[str, ...]] = {
    "kal": ("tomorrow", "yesterday"),
    "tomorrow": ("kal",),
    "aaj": ("today",),
    "today": ("aaj",),
    "subah": ("morning",),
    "morning": ("subah",),
    "shaam": ("evening",),
    "evening": ("shaam",),
    "naam": ("name",),
    "name": ("naam",),
    "kharcha": ("budget", "expense"),
    "paise": ("budget", "expense"),
    "budget": ("kharcha", "paise"),
    "kaam": ("project", "work"),
    "project": ("kaam",),
    "pasand": ("prefer", "preference", "like"),
    "prefer": ("pasand",),
    "preference": ("pasand", "prefer"),
    "short": ("concise", "chhota"),
    "concise": ("short", "chhota"),
    "chhota": ("short", "concise"),
    "hindi": ("hinglish",),
    "hinglish": ("hindi",),
    "folder": ("directory",),
    "directory": ("folder",),
    "lakshya": ("goal",),
    "goal": ("lakshya",),
    "bhasha": ("language",),
    "language": ("bhasha",),
    "reply": ("answer", "response"),
    "answer": ("reply", "response"),
    "response": ("reply", "answer"),
}

# Conversational filler words skipped when extracting chat retrieval topic keywords
# so greetings, small talk, prepositions, and pronouns do not inject unrelated memories.
RETRIEVAL_STOPWORDS: frozenset[str] = frozenset(
    {
        "a",
        "about",
        "an",
        "and",
        "are",
        "as",
        "at",
        "aur",
        "baad",
        "bata",
        "batao",
        "be",
        "between",
        "bhai",
        "by",
        "bye",
        "can",
        "chal",
        "check",
        "compute",
        "convert",
        "cool",
        "could",
        "de",
        "do",
        "did",
        "does",
        "doing",
        "explain",
        "follow",
        "for",
        "from",
        "good",
        "great",
        "haan",
        "had",
        "hai",
        "hain",
        "haal",
        "has",
        "have",
        "hello",
        "hey",
        "hi",
        "hii",
        "ho",
        "hoon",
        "how",
        "hua",
        "hui",
        "huye",
        "i",
        "in",
        "into",
        "is",
        "it",
        "ji",
        "ka",
        "kab",
        "kahan",
        "karna",
        "karo",
        "karta",
        "karti",
        "karte",
        "kaunsa",
        "kaunsi",
        "ke",
        "ki",
        "kitna",
        "kitne",
        "kitni",
        "ko",
        "kuch",
        "kya",
        "kaise",
        "kaisa",
        "kaisi",
        "like",
        "main",
        "me",
        "mein",
        "mera",
        "mere",
        "meri",
        "morning",
        "mujhe",
        "my",
        "namaste",
        "nice",
        "night",
        "of",
        "ok",
        "okay",
        "on",
        "onto",
        "or",
        "over",
        "pehle",
        "please",
        "pls",
        "power",
        "raha",
        "rahi",
        "rahe",
        "rakha",
        "rakhi",
        "remind",
        "saarthi",
        "se",
        "should",
        "shukriya",
        "sure",
        "thank",
        "thanks",
        "tha",
        "that",
        "the",
        "theek",
        "there",
        "thi",
        "this",
        "through",
        "to",
        "toh",
        "tum",
        "aap",
        "under",
        "upon",
        "use",
        "used",
        "using",
        "was",
        "we",
        "were",
        "what",
        "when",
        "where",
        "which",
        "who",
        "why",
        "will",
        "with",
        "would",
        "write",
        "ya",
        "ye",
        "yeh",
        "you",
        "your",
        "dhanyavaad",
        "में",
        "है",
        "हैं",
        "था",
        "थी",
        "थे",
        "क्या",
        "कौन",
        "कौनसा",
        "कितना",
        "कितनी",
        "मेरा",
        "मेरी",
        "मेरे",
        "का",
        "की",
        "के",
        "को",
        "से",
        "पर",
        "बाद",
        "हुआ",
        "इस्तेमाल",
        "रखा",
        "कैसे",
        "कब",
        "कहाँ",
        "कहां",
        "करना",
        "करो",
        "करता",
        "करती",
        "करते",
        "करें",
        "करिए",
        "बताओ",
        "बताइए",
        "दिखाओ",
        "दिखाइए",
        "चाहिए",
        "लिए",
        "साथ",
        "हूँ",
        "हो",
        "होता",
        "होती",
        "होते",
        "वाला",
        "वाली",
        "वाले",
        "किस",
        "किसे",
        "किसी",
        "उसका",
        "उसकी",
        "उसके",
        "इसका",
        "इसकी",
        "इसके",
        "अपना",
        "अपनी",
        "अपने",
        "अभी",
        "हमेशा",
        "नहीं",
        "हाँ",
        "जी",
        "नमस्ते",
        "शुक्रिया",
        "धन्यवाद",
        "ठीक",
        "अच्छा",
        "और",
        "या",
        "भी",
        "तो",
        "ही",
        "दोस्त",
        "भाई",
        "रहा",
        "रही",
        "रहे",
        "गया",
        "गई",
        "गए",
    }
)

_GREETING_PHRASE_RE = re.compile(
    r"\bgood\s+(?:morning|afternoon|evening|night|day)\b",
    re.IGNORECASE,
)

_ANAPHORIC_FOLLOWUP_RE = re.compile(
    r"\b(?:it|that|this|those|these|same|above|previous|last|"
    r"continue|elaborate|explain\s+more|iski|iska|iske|isko|uski|uska|uske|usse|woh|wo)\b",
    re.IGNORECASE,
)


def tokenize_unicode_words(text: str) -> list[str]:
    """
    Tokenize alphanumeric/letter words while preserving Unicode combining marks
    (such as Devanagari vowel matras/virama/anusvara and Latin diacritics).
    Underscores and punctuation act as token boundaries so FTS5 operators cannot survive.
    """
    tokens: list[str] = []
    buf: list[str] = []
    for ch in text.lower():
        if ch == "_":
            if buf:
                tokens.append("".join(buf))
                buf.clear()
            continue
        cat = unicodedata.category(ch)
        is_mark = cat.startswith("M")
        if ch.isalnum() or (buf and (is_mark or ch == "\u200d")):
            buf.append(ch)
        else:
            if buf:
                tokens.append("".join(buf))
                buf.clear()
    if buf:
        tokens.append("".join(buf))
    return tokens


_DEVANAGARI_CONSONANTS: dict[str, str] = {
    "क": "k",
    "ख": "kh",
    "ग": "g",
    "घ": "gh",
    "च": "ch",
    "छ": "chh",
    "ज": "j",
    "झ": "jh",
    "ट": "t",
    "ठ": "th",
    "ड": "d",
    "ढ": "dh",
    "ण": "n",
    "त": "t",
    "थ": "th",
    "द": "d",
    "ध": "dh",
    "न": "n",
    "प": "p",
    "फ": "ph",
    "ब": "b",
    "भ": "bh",
    "म": "m",
    "य": "y",
    "र": "r",
    "ल": "l",
    "व": "v",
    "श": "sh",
    "ष": "sh",
    "स": "s",
    "ह": "h",
    "\u0958": "k",  # क़
    "\u0959": "kh",  # ख़
    "\u095a": "g",  # ग़
    "\u095b": "j",  # ज़
    "झ़": "zh",
    "\u095c": "r",  # ड़
    "\u095d": "rh",  # ढ़
    "\u095e": "f",  # फ़
    "\u095f": "y",  # य़
}

_DEVANAGARI_VOWELS: dict[str, str] = {
    "अ": "a",
    "आ": "aa",
    "इ": "i",
    "ई": "i",
    "उ": "u",
    "ऊ": "u",
    "ए": "e",
    "ऐ": "ai",
    "ओ": "o",
    "औ": "au",
    "ऑ": "o",
    "ऍ": "e",
    "ऋ": "ri",
}

_DEVANAGARI_MATRAS: dict[str, str] = {
    "ा": "a",
    "ि": "i",
    "ी": "i",
    "ु": "u",
    "ू": "u",
    "े": "e",
    "ै": "ai",
    "ो": "o",
    "ौ": "au",
    "ृ": "ri",
    "ॉ": "o",
    "ॅ": "e",
}

_DEVANAGARI_LABIALS: frozenset[str] = frozenset("पफबभम\u095e")
_NUKTA_COLLAPSE: tuple[tuple[str, str], ...] = (
    ("\u0915\u093c", "\u0958"),  # क़
    ("\u0916\u093c", "\u0959"),  # ख़
    ("\u0917\u093c", "\u095a"),  # ग़
    ("\u091c\u093c", "\u095b"),  # ज़
    ("\u0921\u093c", "\u095c"),  # ड़
    ("\u0922\u093c", "\u095d"),  # ढ़
    ("\u092b\u093c", "\u095e"),  # फ़
    ("\u092f\u093c", "\u095f"),  # य़
)

_PHON_PREFIX_DROP_RE = re.compile(r"^(?:kn|gn|pn|ps|wr)")
_PHON_SUFFIX_TION_RE = re.compile(r"(?:tion|sion|shun|shan|xan)$")
_PHON_SUFFIX_TURE_RE = re.compile(r"(?:ture|char|cher)$")
_PHON_SUFFIX_DGE_RE = re.compile(r"(?:dge|ge)$")
_PHON_IGHT_RE = re.compile(r"ight")
_MULTI_VOWEL_RE = re.compile(r"a{2,}|i{2,}|u{2,}")


def _normalize_devanagari_text(token: str) -> str:
    norm = unicodedata.normalize("NFC", token.lower())
    for raw_seq, precomposed in _NUKTA_COLLAPSE:
        if raw_seq in norm:
            norm = norm.replace(raw_seq, precomposed)
    return norm


@functools.lru_cache(maxsize=8192)
def devanagari_to_roman(token: str) -> str | None:
    """
    Rule-based Devanagari -> Romanized transliterator supporting English loanword vowels,
    precomposed/decomposed nukta consonants, conjuncts, and nasal labial assimilation.
    Returns None if the token contains no Devanagari characters.
    """
    if not any("\u0900" <= ch <= "\u097f" for ch in token):
        return None
    norm = _normalize_devanagari_text(token)
    out: list[str] = []
    n = len(norm)
    i = 0
    while i < n:
        ch = norm[i]
        if ch in _DEVANAGARI_VOWELS:
            out.append(_DEVANAGARI_VOWELS[ch])
            i += 1
            if i < n and norm[i] in ("ं", "ँ"):
                after = norm[i + 1] if i + 1 < n else ""
                out.append("m" if after in _DEVANAGARI_LABIALS else "n")
                i += 1
            continue
        if ch in _DEVANAGARI_CONSONANTS:
            if i + 2 < n and norm[i + 1] == "्":
                tri = norm[i : i + 3]
                if tri in ("क्ष", "ज्ञ"):
                    out.append("ksh" if tri == "क्ष" else "gy")
                    i += 3
                    if i < n and norm[i] in _DEVANAGARI_MATRAS:
                        out.append(_DEVANAGARI_MATRAS[norm[i]])
                        i += 1
                    elif i < n and norm[i] in ("ं", "ँ"):
                        after = norm[i + 1] if i + 1 < n else ""
                        out.append("am" if after in _DEVANAGARI_LABIALS else "an")
                        i += 1
                    elif i < n and norm[i] not in ("ः", "़"):
                        out.append("a")
                    continue
            out.append(_DEVANAGARI_CONSONANTS[ch])
            nxt = norm[i + 1] if i + 1 < n else ""
            if nxt == "्":
                i += 2
                continue
            if nxt in _DEVANAGARI_MATRAS:
                out.append(_DEVANAGARI_MATRAS[nxt])
                i += 2
                if i < n and norm[i] in ("ं", "ँ"):
                    after = norm[i + 1] if i + 1 < n else ""
                    out.append("m" if after in _DEVANAGARI_LABIALS else "n")
                    i += 1
                continue
            if nxt in ("ं", "ँ"):
                after = norm[i + 2] if i + 2 < n else ""
                out.append("am" if after in _DEVANAGARI_LABIALS else "an")
                i += 2
                continue
            if i + 1 < n and norm[i + 1] not in ("ः", "़"):
                out.append("a")
            i += 1
            continue
        if ch in ("ं", "ँ"):
            after = norm[i + 1] if i + 1 < n else ""
            out.append("m" if after in _DEVANAGARI_LABIALS else "n")
        elif ch == "़":
            pass
        elif ch.isascii() and ch.isalnum():
            out.append(ch)
        i += 1
    roman = _MULTI_VOWEL_RE.sub(lambda m: m.group(0)[0], "".join(out))
    return roman if len(roman) >= 2 else None


def _encode_phonetic_word(word: str) -> tuple[str, ...]:
    w = word.lower()
    if len(w) < 3 or not w.isascii() or not w.isalpha():
        return ()
    lead = "a" if w[0] in "aeiou" else ""
    s = _PHON_PREFIX_DROP_RE.sub("", w)
    s = s.replace("x", "ks").replace("qu", "kv")
    s = _PHON_SUFFIX_TION_RE.sub("XN", s)
    s = _PHON_SUFFIX_TURE_RE.sub("XR", s)
    s = _PHON_SUFFIX_DGE_RE.sub("j", s)
    s = s.replace("ck", "k").replace("ph", "f").replace("sh", "X").replace("zh", "j")
    s = _PHON_IGHT_RE.sub("ait", s).replace("gh", "g")
    s = s.replace("tch", "C").replace("ch", "C")
    s = s.replace("th", "t").replace("dh", "d").replace("rh", "r")

    def _run_pass(*, soft_g: bool, hard_ch: bool, sch_x: bool) -> str:
        t = s
        if sch_x:
            t = t.replace("sC", "X")
        elif "sC" in t:
            t = t.replace("sC", "sk")
        if hard_ch:
            t = t.replace("C", "k")

        cons_buf: list[str] = []
        n = len(t)
        for i, ch in enumerate(t):
            nxt = t[i + 1] if i + 1 < n else ""
            if ch == "c":
                cons_buf.append("s" if nxt and nxt in "eiy" else "k")
            elif ch == "g" and soft_g and nxt and nxt in "eiy":
                cons_buf.append("j")
            elif ch == "q":
                cons_buf.append("k")
            elif ch in ("w", "v"):
                cons_buf.append("v")
            elif ch in ("z",):
                cons_buf.append("s")
            elif ch in "aeiouy" and not (i == 0 and ch == "y"):
                continue
            elif ch == "X":
                cons_buf.append("x")
            elif ch == "C":
                cons_buf.append("c")
            elif ch == "R":
                cons_buf.append("r")
            elif ch == "N":
                cons_buf.append("n")
            elif ch.isalpha():
                cons_buf.append(ch.lower())

        dedup: list[str] = []
        for ch in cons_buf:
            if not dedup or dedup[-1] != ch:
                dedup.append(ch)
        skel = "".join(dedup)
        if len(skel) < 3:
            return ""
        return f"phx{lead}{skel}"

    codes: list[str] = []
    # Emit primary conservative pass first; add soft-g / sch->sh / hard-ch only when pattern exists
    combos: list[tuple[bool, bool, bool]] = [(False, False, False)]
    if "g" in s:
        combos.append((True, False, False))
    if "sC" in s:
        combos.append((False, False, True))
    if "C" in s and len(w) >= 7:
        combos.append((False, True, False))
    for sg, hc, sx in combos:
        code = _run_pass(soft_g=sg, hard_ch=hc, sch_x=sx)
        if code and code not in codes:
            codes.append(code)
    return tuple(codes)


@functools.lru_cache(maxsize=8192)
def phonetic_skeletons(token: str) -> tuple[str, ...]:
    """
    Generate deterministic cross-script phonetic skeletons (`ph_*`) for Latin or Devanagari
    loanwords containing >= 3 consonant slots (safe against short-word collisions).
    Computes both unstemmed and singularized forms so trailing '-s' words (e.g. database/index)
    align cleanly with plurals (buckets/containers).
    """
    raw = token.strip().lower()
    if not raw or raw in RETRIEVAL_STOPWORDS or raw.startswith("phx"):
        return ()
    if any("\u0900" <= ch <= "\u097f" for ch in raw):
        roman = devanagari_to_roman(raw)
        if not roman:
            return ()
    else:
        roman = raw
    if not roman.isascii() or not roman.isalpha():
        return ()

    out: list[str] = []
    stemmed = _singularize_ascii_stem(roman)
    for cand in (stemmed, roman) if stemmed != roman else (roman,):
        for code in _encode_phonetic_word(cand):
            if code not in out:
                out.append(code)
    return tuple(out)


def devanagari_roman_variants(roman: str) -> tuple[str, ...]:
    """
    Generate compact Indic-to-English orthographic rewrite candidates for FTS5 lookup
    (helps short 2-consonant loanwords and legacy un-reindexed rows).
    """
    w = roman.lower()
    if len(w) < 2 or not w.isascii():
        return ()
    out: list[str] = []

    def _add(v: str) -> None:
        if len(v) >= 2 and v != w and v not in out and len(out) < 5:
            out.append(v)

    _add(w.replace("v", "w"))
    _add(w.replace("ai", "a"))
    _add(w.replace("ai", "y"))
    _add(w.replace("ks", "x"))
    if "u" in w and len(w) <= 6:
        _add(w.replace("u", "oo"))
    if w.endswith("k") and len(w) >= 3 and w[-2] in "aeiou":
        _add(f"{w[:-1]}ck")
    if w.endswith("ar") and len(w) >= 4:
        er_form = f"{w[:-2]}er"
        _add(er_form)
        if er_form.endswith("ker") and len(er_form) >= 4 and er_form[-4] in "aeiou":
            _add(f"{er_form[:-3]}cker")
    if w.endswith("ker") and len(w) >= 4 and w[-4] in "aeiou":
        _add(f"{w[:-3]}cker")
    if w.endswith("ket") and len(w) >= 4 and w[-4] in "aeiou":
        _add(f"{w[:-3]}cket")
    if w.endswith("in") and len(w) >= 5:
        _add(f"{w[:-2]}ein")
    if w.endswith(("akshan", "kshan", "shan")):
        _add(re.sub(r"(?:a?k?shan)$", "ction" if "kshan" in w else "tion", w))
    if len(w) == 3 and w[1] in "oa" and w[2] in "dt":
        _add(f"{w}e")
    return tuple(out)


def _singularize_ascii_stem(tok: str) -> str:
    """Return lightweight ASCII singular stem (e.g. replies->reply, prs->pr, reviews->review)."""
    if not tok.isascii() or len(tok) < 3:
        return tok
    if len(tok) > 4 and tok.endswith("ies"):
        return f"{tok[:-3]}y"
    if tok.endswith("s") and not tok.endswith(("ss", "us", "is", "as")):
        return tok[:-1]
    return tok


def _word_tokens(src: str) -> list[str]:
    return tokenize_unicode_words(src)


def normalize_category_name(raw: str) -> str:
    """Map human-readable or snake_case memory category labels to canonical DB values."""
    cleaned = " ".join(raw.strip().lower().split())
    mapped = _CATEGORY_ALIASES.get(cleaned)
    if mapped is None or mapped not in CANONICAL_MEMORY_CATEGORIES:
        allowed = ", ".join(sorted(CANONICAL_MEMORY_CATEGORIES))
        raise ValueError(f"Unsupported memory category '{raw}'. Allowed: {allowed}.")
    return mapped


def build_normalized_keywords(content: str, entities: list[str] | None = None) -> str:
    """
    Generate bilingual normalized keywords stored alongside memory_items for fast offline FTS5
    English/Hinglish/Devanagari and cross-script phonetic recall without local embeddings.
    """
    tokens: list[str] = []
    seen: set[str] = set()

    def _add(tok: str) -> None:
        if tok and tok not in seen and len(tokens) < 96:
            seen.add(tok)
            tokens.append(tok)

    raw_sources = [content, *(entities or [])]
    phonetic_extras: list[str] = []
    for src in raw_sources:
        for raw_tok in _word_tokens(src):
            canon = _SPELLING_CANONICAL.get(raw_tok, raw_tok)
            stem = _singularize_ascii_stem(canon)
            _add(raw_tok)
            _add(canon)
            _add(stem)
            for syn in _BILINGUAL_SYNONYMS.get(stem, ()):
                _add(syn)
            if raw_tok not in RETRIEVAL_STOPWORDS and stem not in RETRIEVAL_STOPWORDS:
                for ph in phonetic_skeletons(stem):
                    if ph not in phonetic_extras:
                        phonetic_extras.append(ph)

    for ph in phonetic_extras:
        _add(ph)

    return " ".join(tokens)


def expand_search_query_for_fts(raw_query: str) -> str:
    """
    Normalize Hinglish/Devanagari variants and append bounded bilingual synonyms & phonetic keys
    before FTS5 quoting. Safe against FTS5 operators via build_safe_fts5_match_query().
    """
    expanded: list[str] = []
    seen: set[str] = set()
    secondary: list[str] = []

    def _push(target: list[str], item: str) -> None:
        if item and item not in seen and len(expanded) + len(target) <= 32:
            target.append(item)

    for tok in _word_tokens(raw_query):
        norm_tok = (
            _normalize_devanagari_text(tok) if any("\u0900" <= c <= "\u097f" for c in tok) else tok
        )
        canon = _SPELLING_CANONICAL.get(norm_tok, _SPELLING_CANONICAL.get(tok, tok))
        roman: str | None = None
        if canon == tok:
            roman = devanagari_to_roman(tok)
            if roman:
                canon = _SPELLING_CANONICAL.get(roman, roman)
        stem = _singularize_ascii_stem(canon)
        for item in (tok, canon, stem):
            if item and item not in seen and len(expanded) < 16:
                seen.add(item)
                expanded.append(item)
        for ph in phonetic_skeletons(tok)[:1]:
            if ph not in seen:
                secondary.append(ph)
        if roman:
            for rv in devanagari_roman_variants(roman)[:1]:
                if rv not in seen:
                    secondary.append(rv)
        for syn in _BILINGUAL_SYNONYMS.get(stem, ())[:2]:
            if syn not in seen:
                secondary.append(syn)

    for item in secondary:
        if len(expanded) >= 16:
            break
        if item not in seen:
            seen.add(item)
            expanded.append(item)
    return " ".join(expanded)


def extract_retrieval_query_terms(
    user_message: str,
    recent_user_messages: list[str] | tuple[str, ...] = (),
    *,
    max_fts_terms: int = 16,
) -> tuple[list[str], list[str], str]:
    """
    Extract normalized retrieval topic terms from the current user message (and selectively
    bounded recent user turns only when short/anaphoric).
    Returns:
      - primary_terms: topical canonical/phonetic terms from current message (stopwords excluded)
      - context_terms: supplementary topical terms from recent turns (if short/anaphoric)
      - fts_query_text: expanded FTS-safe string capped at <= max_fts_terms (<= 16)
    """
    primary_terms: list[str] = []
    primary_seen: set[str] = set()
    fts_terms: list[str] = []
    fts_seen: set[str] = set()
    fts_cap = min(16, max(1, max_fts_terms))
    secondary_fts: list[str] = []

    def _push_fts(term: str) -> None:
        if term and term not in fts_seen and len(fts_terms) < fts_cap:
            fts_seen.add(term)
            fts_terms.append(term)

    cleaned_message = _GREETING_PHRASE_RE.sub(" ", user_message)
    raw_msg_tokens = _word_tokens(cleaned_message)
    for tok in raw_msg_tokens:
        is_dev = any("\u0900" <= c <= "\u097f" for c in tok)
        norm_tok = _normalize_devanagari_text(tok) if is_dev else tok
        if tok in RETRIEVAL_STOPWORDS or norm_tok in RETRIEVAL_STOPWORDS:
            continue
        canon = _SPELLING_CANONICAL.get(norm_tok, _SPELLING_CANONICAL.get(tok, tok))
        roman: str | None = None
        ph_codes: tuple[str, ...] = ()
        if canon == tok and is_dev:
            roman = devanagari_to_roman(tok)
            if roman:
                canon = _SPELLING_CANONICAL.get(roman, roman)
        if is_dev and canon == roman:
            ph_codes = phonetic_skeletons(tok)
        else:
            ph_codes = phonetic_skeletons(_singularize_ascii_stem(canon))

        stem = _singularize_ascii_stem(canon)
        if canon in RETRIEVAL_STOPWORDS or stem in RETRIEVAL_STOPWORDS:
            continue
        if len(tok) == 1 and tok.isascii():
            continue

        # Cross-script Devanagari unmapped loanwords anchor primary scoring on their phonetic
        # skeleton when >=3 consonant slots exist, otherwise their romanized form.
        primary_key = (
            ph_codes[0] if (is_dev and roman is not None and canon == roman and ph_codes) else stem
        )
        if primary_key not in primary_seen:
            primary_seen.add(primary_key)
            primary_terms.append(primary_key)

        # Pass 1: Allocate one highest-signal FTS token + original token per term before
        # filling variants so multi-loanword sentences retain every term within budget.
        if ph_codes and is_dev and canon == roman:
            _push_fts(ph_codes[0])
            secondary_fts.append(canon)
        else:
            _push_fts(stem)
        if tok != stem and tok != primary_key:
            if not is_dev:
                _push_fts(tok)
            else:
                secondary_fts.append(tok)

        for ph in ph_codes:
            secondary_fts.append(ph)
        if roman and canon == roman:
            for rv in devanagari_roman_variants(roman):
                secondary_fts.append(rv)
        if canon != tok and canon != stem:
            secondary_fts.append(canon)
        for syn in _BILINGUAL_SYNONYMS.get(stem, ())[:2]:
            secondary_fts.append(syn)

    for sec in secondary_fts:
        if len(fts_terms) >= fts_cap:
            break
        _push_fts(sec)

    context_terms: list[str] = []
    context_seen: set[str] = set()
    is_short_or_anaphoric = len(primary_terms) <= 4 and (
        len(raw_msg_tokens) <= 6 or bool(_ANAPHORIC_FOLLOWUP_RE.search(user_message))
    )
    if is_short_or_anaphoric and recent_user_messages:
        # Take at most the last 2 user turns (bounded to 240 chars each)
        for turn_text in recent_user_messages[-2:]:
            for tok in _word_tokens(turn_text[-240:]):
                canon = _SPELLING_CANONICAL.get(tok, tok)
                stem = _singularize_ascii_stem(canon)
                if tok in RETRIEVAL_STOPWORDS and canon in RETRIEVAL_STOPWORDS:
                    continue
                if len(tok) == 1 and tok.isascii():
                    continue
                if stem not in primary_seen and stem not in context_seen and len(context_terms) < 4:
                    context_seen.add(stem)
                    context_terms.append(stem)
                    _push_fts(stem)
                    if tok != stem:
                        _push_fts(tok)

    return primary_terms, context_terms, " ".join(fts_terms)
