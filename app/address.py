"""Address extraction. Runs entirely on our side: an address is never sent to the LLM."""
import re

from .nlu import _find_days, _find_slots, norm, rx

CITY_BY_PIN = {"110": "Delhi", "226": "Lucknow", "302": "Jaipur", "400": "Mumbai", "411": "Pune", "500": "Hyderabad",
               "560": "Bengaluru", "600": "Chennai", "641": "Coimbatore", "800": "Patna"}
_CITY = re.compile(r"^(?:new )?(?:delhi|lucknow|jaipur|mumbai|bombay|pune|hyderabad|bengaluru|bangalore|chennai|madras|coimbatore|kovai|patna)$", re.I)

_PIN_WORD = r"(?:(?:pin|postal|zip)[ -]?(?:code)?(?: ?(?:no|number))?|पिन ?कोड|पिन|பின் ?கோடு|பின்)"
_PIN_KEYED = re.compile(rf"(?<![a-z\u0900-\u0bff]){_PIN_WORD}[\s:=\-]*(?:is|hai|है|sahi|correct|will be|should be|to|ko)?[\s:=\-]*(\d[\d ]{{1,8}}\d|\d)(?![\d])", re.I)
_PIN_FREE = re.compile(r"(?<![\d/\-])(\d{3}\s\d{3}|\d{5,7})(?![\d/])")
_PHONE = re.compile(r"(?<!\d)(?:\+?91[\s-]?|0)?[6-9]\d{4}[\s-]?\d{5}(?!\d)")

_STREET = re.compile(r"\b(?:road|rd|street|st|nagar|colony|sector|lane|cross|main|layout|vihar|enclave|extension|society|apartments?|apts?|residency|marg|chowk|bazaa?r|phase|stage|puram|salai|theru|gali|mohalla|"
                     r"block|tower|floor|flat|plot|house)\b|रोड|नगर|कॉलोनी|सेक्टर|गली|मोहल्ला|தெரு|நகர்|சாலை", re.I)

_PRE_LANDMARK = re.compile(
    r"(?<![a-z\u0900-\u0bff])(?:(?:the\s+|nearest\s+|nearby\s+)?(?:landmark|land mark|लैंडमार्क|லேண்ட்மார்க்)\s*(?:is|hai|:|-|=)?\s*(?:near\s+|opposite\s+|opp\.?\s+|behind\s+|next to\s+)?|"
    r"(?:near(?:by)?(?: to)?|opposite(?: to)?|opp\.?|behind|next to|beside|besides|close to|in front of|adjacent to|above|across from)\s+)(?:the\s+)?([^,;\n]+)", re.I)
_POST_LANDMARK = re.compile(
    r"([^,;\n]+?)\s+(?:(?:ke|k)\s+(?:paa?s|saa?mne|peeche|piche|bagal\w*|nazdeek|nazdik|upar)|kitta|pakkathula|pakkam|arugil|के\s+(?:पास|सामने|पीछे|बगल|नजदीक|ऊपर)|அருகில்|அருகே|பக்கத்தில்|எதிரில்|எதிரே|பின்னால்|பின்புறம்|கிட்ட)(?![a-z\u0900-\u0bff])", re.I)
_NO_LANDMARK = rx(r"no (?:landmark|nearby|such)\w*|(?:landmark|kuch|koi|aisa)\s+(?:\w+\s+)?(?:nahi+n?|nai|nhi|illa)|(?:don't|dont) (?:have|know)|none|nothing|n/?a|nil|illa|illai|no|nahi+n?",
                  r"(?:लैंडमार्क|कुछ|कोई)\s+(?:\S+\s+)?(?:नहीं|नही)|नहीं", r"இல்லை|எதுவும் இல்லை")

# Words people put before the address itself.
_LEAD = re.compile(
    r"^(?:[\s,:;.\-–]+|(?:hi|hello|hey|update|pls|the|my|our|a|an|and|but|so|actually|sorry|please|pls|plz|note|yes|no(?!\.|\s*\d)|haa?n|ji|ok|okay|it|it's|its|is|was|are|full|complete|correct|corrected|right|actual|new|proper|current|updated|delivery|delivered|deliver|send|bring|come|"
    r"change|update|to|at|on|this|that|here|here's|should|be|will|use|wrong|incorrect|incomplete|missing|address|location|adress|addres|i|live|stay|am|we|have|moved|shifted|in|"
    r"mera|meri|hamara|sahi|galat|pura|poora|naya|pata|yeh|ye|woh|hai|hain|h(?!\.)|tha|likho|likh|lo|lijiye|karo|kar|do|dijiye|par|pe|ko|ka|ki|bhej|bhejo|bhejna|"
    r"en|ennoda|enga|mukavari|mugavari|thappu|sariyana)(?![a-z0-9\-/])|"
    r"(?:मेरा|मेरे|हमारा|सही|गलत|पूरा|नया|पता|पते|यह|ये|है|हैं|हां|जी|माफ कीजिए|कृपया|लिखिए|पर|में|का|की)(?![\u0900-\u097f])|"
    r"(?:என்|எங்கள்|சரியான|தவறு|தவறான|முழு|புதிய|முகவரி|விலாசம்|இது|இதோ|ஆம்|மன்னிக்கவும்)(?![\u0b80-\u0bff]))+", re.I)
_TAIL = re.compile(rf"(?:[\s,:;.\-–]+|(?<![a-z\u0900-\u0bff\d]){_PIN_WORD}|(?<![a-z\d])(?:hai|hain|h|and|aur|or|with|the|is|please|pls|plz|thanks|landmark|near|india|correct|only|bas|ok)|(?:है|और|हैं|மற்றும்|ஆகும்))+$", re.I)
_LANDMARK_TAIL = re.compile(r"(?:\s+(?:hai|h|he|please|pls|is the landmark|है|தான்))+$|[\s.,;:!-]+$", re.I)
_SENTENCE = re.compile(r"(?<=[^\W\d_]{3})[.!?]+(?=\s|$)|[.!?](?=\s+[A-Z])(?<!\b[A-Z][.])(?<!no[.])(?<!No[.])|\n+|(?<=\S)[!?]+")


def _pincode(t: str, expect: str | None) -> tuple[str | None, tuple[int, int] | None]:
    clean = _PHONE.sub(lambda m: "x" * len(m.group()), t)
    options = [(m.start(1), m.group(1), m.start(), m.end()) for m in _PIN_KEYED.finditer(clean)]
    options += [(m.start(1), m.group(1), m.start(), m.end()) for m in _PIN_FREE.finditer(clean) if not any(m.start(1) == o[0] for o in options)]
    if expect == "pincode" and not options:
        options = [(m.start(), m.group(), m.start(), m.end()) for m in re.finditer(r"(?<!\d)\d(?:[ -]?\d){2,8}(?!\d)", clean)]
    keep = []
    for o in options:
        before, after = clean[max(0, o[2] - 12):o[0]].lower(), clean[o[3]:o[3] + 8].lower()
        if re.search(r"(?:\bnot|instead of|isn't)\s*$", before) or re.match(r"\s*(?:nahi|nai|नहीं|இல்லை|is wrong|galat|गलत)", after):
            continue        # "560038 not 560034"
        keep.append(o)
    if not keep:
        return None, None
    best = next((o for o in reversed(keep) if len(re.sub(r"\D", "", o[1])) == 6), keep[-1])
    return re.sub(r"\D", "", best[1]), (best[2], best[3])


def _clean_landmark(s: str) -> str:
    s = re.split(r"\s*(?:,|;|\bpin ?code\b|\bpin\b|पिन|பின்)", s, maxsplit=1, flags=re.I)[0]
    s = re.split(r"(?<=\w{3})[.!?](?:\s|$)", s)[0]
    s = re.sub(r"^(?:is|hai|:|-|the|landmark|near)\s+", "", s.strip(), flags=re.I)
    prev = None
    while prev != s:
        prev, s = s, _LANDMARK_TAIL.sub("", s).strip(" \"'")
    return s[:80]


def _drop_schedule(chunks: list[str]) -> tuple[list[str], list[str]]:
    """Split comma chunks into address parts and delivery-time talk ('come tomorrow evening')."""
    from .config import now_ist
    keep, talk = [], []
    for c in chunks:
        timed = _find_days(c, now_ist(), False) or _find_slots(c, False)
        (talk if timed and not re.search(r"\d", c) and not _STREET.search(c) else keep).append(c)
    return keep, talk


def extract_address(text: str, *, expect_address: bool = False, expect: str | None = None) -> dict:
    """Returns any of line1 / landmark / pincode, plus 'rest' (the text that was not address). {} if there is none.

    A pincode is returned even when malformed, so the agent can reject it explicitly.
    """
    t = norm(text)
    out: dict = {}
    if expect == "landmark" and (_NO_LANDMARK.fullmatch(t.strip(" .!")) or re.search(r"no landmark|landmark (?:nahi|illa)|कोई लैंडमार्क नहीं", t, re.I)):
        return {"landmark": "", "rest": ""}

    pin, span = _pincode(t, expect)
    streety = bool(_STREET.search(t)) and bool(re.search(r"\d", t))
    if not (pin or expect_address or expect or streety):
        return {}
    work = t
    if pin:
        out["pincode"] = pin
        work = t[:span[0]] + " , " + t[span[1]:]
        work = re.sub(r"\b(?:not|instead of)\s+\d{5,7}\b|\b\d{5,7}\s+(?:nahi+n?|nai|नहीं|இல்லை)", " ", work, flags=re.I)
    work = _PHONE.sub(" ", work)

    m = _POST_LANDMARK.search(work)
    if m:
        chunk = m.group(1)
        start = m.start(1)
        cut = re.search(r"(?:^|.*(?:[.!?]\s|\bis\b|\bhai\b|है))\s*(.+)$", chunk)
        lm = cut.group(1) if cut else chunk
        words = lm.split()
        # No comma before the landmark: keep only its last two words, the rest is the street.
        if re.search(r"\d", lm) and len(words) > 3:
            lm = " ".join(words[-2:])
        offset = start + chunk.rfind(lm)
        out["landmark"] = _clean_landmark(lm)
        work = work[:offset] + " , " + work[m.end():]
    else:
        for m in _PRE_LANDMARK.finditer(work):
            lm = _clean_landmark(m.group(1))
            if lm and not re.fullmatch(r"(?:me|my house|my home|here|you|is|missing|galat|wrong|tha|nahi)(?!\w).*", lm, re.I):
                out["landmark"] = lm
                tail = m.group(1)[m.group(1).find(lm) + len(lm):] if lm in m.group(1) else ""
                work = work[:m.start()] + " , " + tail + " " + work[m.end():]
                break
    if not out.get("landmark"):
        out.pop("landmark", None)

    # Sentences that carry no address signal ("House no is missing.") are conversation, not address.
    line_parts, talk = [], []
    for sentence in _SENTENCE.split(re.sub(r"(\baddress|\bpata|पता|முகவரி)\s*(?:is|hai|है)?\s*[:\-]", r"\1. ", work, flags=re.I)):
        if not sentence or not sentence.strip(" ,"):
            continue
        body = _LEAD.sub("", sentence).strip()
        body = _LEAD.sub("", re.sub(r"^[^\d,:]{1,40}:\s*(?=.*\d)", "", body)).strip()      # "Correct one: 45/2, ..."
        signal = re.search(r"\d", body)
        (line_parts if signal else talk).append(body if signal else sentence)
    if line_parts:
        chunks, timed = _drop_schedule([c.strip() for c in ", ".join(line_parts).split(",") if c.strip()])
        talk += timed
        chunks = [c for c in (_TAIL.sub("", _LEAD.sub("", c)) if i == 0 else _TAIL.sub("", c) for i, c in enumerate(chunks)) if c]
        chunks = [c.strip(" .-") for c in chunks if not _CITY.match(c.strip(" .-"))]
        line1 = re.sub(r"\s+", " ", ", ".join(c for c in chunks if c)).strip(" ,.-")
        looks_real = bool(re.search(r"\d", line1)) and (pin or expect_address or expect or _STREET.search(line1)) and re.search(r"[^\W\d_]", line1 + ("x" if expect == "line1" else ""))
        only_time = re.fullmatch(r"(?:(?:after|before|around|at|between|by|till)\s*)?\d{1,2}(?:[:.]\d\d)?\s*(?:-|to|and)?\s*\d{0,2}\s*(?:am|pm|baje|बजे|மணி|days?|din|दिन|%|percent).*", line1, re.I)
        from .config import now_ist
        only_date = not pin and not _STREET.search(line1) and _find_days(line1, now_ist(), True)
        if looks_real and not only_time and not only_date and not re.search(r"%|rupees|₹|\brs\b|\bcash\b|\bpay\b", line1, re.I):
            out["line1"] = line1[:160]
        elif not out:
            return {}
        else:
            talk.append(", ".join(line_parts))
    if expect == "landmark" and not out and 0 < len(t.split()) <= 6 and not re.search(r"\?$", t):
        from .config import now_ist
        if not (_find_days(t, now_ist(), True) or _find_slots(t, True)):
            lm = _clean_landmark(_LEAD.sub("", t))
            if lm:
                return {"landmark": lm, "rest": ""}
    if not out:
        return {}
    out["rest"] = " . ".join(s.strip() for s in talk)
    return out


def city_for(pin: str, fallback: str) -> str:
    return CITY_BY_PIN.get(pin[:3], fallback)


def has_house_number(line1: str) -> bool:
    return bool(re.search(r"\d", line1 or ""))
