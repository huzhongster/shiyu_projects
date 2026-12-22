"""后端双语支持：请求语言解析、业务译文读取、消息模板与译文回填。"""
from app.i18n.locale import get_locale, normalize_locale, resolve_locale, set_locale, reset_locale, is_en
from app.i18n.messages import enum_text, list_sep, msg, tmsg
from app.i18n.translator import Translator, tr_field

__all__ = [
    "get_locale",
    "normalize_locale",
    "resolve_locale",
    "set_locale",
    "reset_locale",
    "is_en",
    "msg",
    "tmsg",
    "enum_text",
    "list_sep",
    "Translator",
    "tr_field",
]
