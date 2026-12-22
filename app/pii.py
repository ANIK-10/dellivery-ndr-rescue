"""PII masking. Used for the LLM prompt, application logs and the event timeline."""
import logging
import re

_PHONE = re.compile(r"(?<!\d)(?:\+?91[\s-]?|0)?[6-9]\d{4}[\s-]?\d{5}(?!\d)")
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_KEY = re.compile(r"\b(?:tms_|sk-ant-)[\w-]+")
_LONGNUM = re.compile(r"(?<![\w-])\d{4,}(?![\w-])")
_INDIC = str.maketrans("०१२३४५६७८९௦௧௨௩௪௫௬௭௮௯", "01234567890123456789")

# Words that also occur in ordinary sentences, so masking them would destroy the meaning.
_KEEP = {"road", "nagar", "sector", "lane", "stage", "phase", "colony", "main", "street", "the", "and"}


def mask_phone(phone: str | None) -> str:
    digits = re.sub(r"\D", "", phone or "")
    return f"******{digits[-4:]}" if len(digits) >= 4 else ""


def mask(text: str, known: list[str] | None = None) -> str:
    """Mask pattern-based PII, plus every known value (name, address parts) for this customer."""
    out = str(text).translate(_INDIC)
    out = _KEY.sub("[KEY]", out)
    out = _EMAIL.sub("[EMAIL]", out)
    out = _PHONE.sub("[PHONE]", out)
    for value in known or []:
        for word in re.findall(r"[^\W\d_]{3,}", value or ""):
            if word.lower() not in _KEEP:
                out = re.sub(rf"\b{re.escape(word)}\b", "[PII]", out, flags=re.I)
    return _LONGNUM.sub("[NUMBER]", out)


class MaskingFilter(logging.Filter):
    """Last line of defence: every log record passes through the same mask."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = mask_log(record.getMessage())
        record.args = ()
        if record.exc_info and not record.exc_text:
            record.exc_text = mask_log(logging.Formatter().formatException(record.exc_info))
        return True


def mask_log(text: str) -> str:
    return _PHONE.sub("[PHONE]", _EMAIL.sub("[EMAIL]", _KEY.sub("[KEY]", text)))


def setup_logging() -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
    handler.addFilter(MaskingFilter())
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(logging.INFO)
    logging.getLogger("httpx").setLevel(logging.WARNING)
