"""
The desktop program in Danish. Texts are written in English in the code, as `tr("...")`; `locale/da.json` has the
Danish. Only texts that go through tr() are translated, so what the user has written never is.

`tr_message` is for messages from the service, which are English sentences with values in them: a key with `{}`
in the file is a pattern for those. A message without one is shown in English.

tests/test_gui.py reads the code and fails when a text has no Danish.
"""

import json
import locale
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

LANGUAGES = {"da": "Dansk", "en": "English"}
_language = "en"
_texts: Dict[str, str] = {}
_patterns: List[Tuple["re.Pattern[str]", str]] = []


def load(code: str) -> Dict[str, str]:
    path = Path(__file__).with_name("locale") / f"{code}.json"
    return dict(json.loads(path.read_text(encoding="utf-8")))


def language() -> str:
    return _language


def set_language(code: str) -> None:
    global _language, _texts, _patterns
    _language = code if code in LANGUAGES else "en"
    _texts = {} if _language == "en" else load(_language)
    _patterns = [(re.compile("^" + re.escape(k).replace(r"\{\}", "(.*?)") + "$", re.S), v)
                 for k, v in sorted(_texts.items(), key=lambda kv: -len(kv[0])) if "{}" in k]


def tr(text: str, /, **values: Any) -> str:
    """The text in the chosen language, with its values put in: tr("{n} rows", n=3)."""
    text = _texts.get(text, text)
    return text.format(**values) if values else text


def tr_message(message: str) -> str:
    """A message from the service, by its pattern. `{!}` in the Danish is a part that is itself such a message."""
    if message in _texts:
        return _texts[message]
    for pattern, translation in _patterns:
        m = pattern.match(message)
        if m:
            return _with_parts(translation, list(m.groups()))
    return message


def _with_parts(translation: str, parts: List[str]) -> str:
    def part(hole: "re.Match[str]") -> str:
        text = parts.pop(0)
        return tr_message(text) if hole[0] == "{!}" else text
    return re.sub(r"\{!?\}", part, translation)


def _settings() -> Any:
    from PySide6.QtCore import QSettings
    return QSettings("AssuranceMesh", "AssuranceMesh")


def stored_language() -> str:
    """The one chosen before, or the computer's."""
    stored = _settings().value("language")
    if stored in LANGUAGES:
        return str(stored)
    own: Optional[str] = locale.getlocale()[0]
    return "da" if (own or "").lower().startswith("da") else "en"


def store_language(code: str) -> None:
    _settings().setValue("language", code)
