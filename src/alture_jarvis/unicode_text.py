"""UTF-8로 건네는 JSON과 SQLite에 단독 서로게이트를 남기지 않는다."""
import re

_SURROGATE = re.compile(r"[\ud800-\udfff]")


def scalar_text(text: str) -> str:
    if _SURROGATE.search(text):
        return text.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace")
    return text
