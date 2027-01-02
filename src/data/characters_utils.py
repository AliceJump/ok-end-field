from typing import Any

from src.data.characters import characters
from src.data.lang import get_lang_module_value
from src.image.combo_skill_detector import load_combo_portraits


def _get_localized_character_name(lang_accessor: Any, char_key: str, fallback: str) -> str:
    """Get localized character name from self.lang.characters with fallback."""
    # Use centralized accessor to respect LangNode/build_matcher semantics.
    if lang_accessor is None:
        return fallback
    try:
        val = get_lang_module_value(lang_accessor, "characters", char_key, fallback)
        # Normalize to a string: prefer plain str, else extract pattern if regex-like.
        if isinstance(val, str):
            return val
        # compiled regex (has pattern attribute)
        if hasattr(val, "pattern"):
            try:
                return val.pattern
            except Exception:
                pass
        # list/terms or LangNode fallback to string conversion
        if val is not None:
            try:
                return str(val)
            except Exception:
                pass
    except Exception:
        pass
    return fallback


def get_contact_list_with_feature_list(lang_accessor=None) -> dict[str, str]:
    """Get a mapping of localized character names to their feature labels for contact interactions."""
    aliases = load_combo_portraits().aliases
    return {
        _get_localized_character_name(lang_accessor, key, info["zh"]): "contact_" + info["en"]
        for key, info in characters.items()
        if len(aliases.get(info["en"], ())) == 1
    }


def get_localized_name_by_canonical(lang_accessor: Any, canonical_zh: str) -> str | None:
    """Given a canonical Chinese name, return the localized display/pattern.

    Returns localized string when found, otherwise None.
    """
    if not canonical_zh:
        return None
    try:
        for char_key, info in characters.items():
            if canonical_zh == info.get("zh"):
                return _get_localized_character_name(lang_accessor, char_key, info.get("zh"))
    except Exception:
        pass
    return None
