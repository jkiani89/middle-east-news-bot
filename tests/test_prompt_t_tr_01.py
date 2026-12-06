"""T-TR-01: prompt contract for «مصادر الهجمات» (deterministic only).

These tests verify the editorial prompt's wording. They do NOT call any model
and therefore do not prove live model behaviour.
"""


from app.ai.summarizer import EDITORIAL_SYSTEM_PROMPT, PROMPT_VERSION


def test_t_tr_01_prompt_maps_sources_of_attacks() -> None:
    # Exact intended mapping must be present in the prompt guidance.
    assert "«مصادر الهجمات»←«منابع حملات»" in EDITORIAL_SYSTEM_PROMPT
    # The incorrect rendering must be explicitly called out as forbidden.
    assert "نه «مباحث حملات»" in EDITORIAL_SYSTEM_PROMPT


def test_t_tr_01_prompt_keeps_contextual_qualification() -> None:
    # The mapping is scoped to the attacks/sources context, not a blanket rule.
    assert "در زمینه حملات/منابع حملات" in EDITORIAL_SYSTEM_PROMPT
    # No global replacement directive for the bare word «مصادر».
    assert "هر «مصادر»" not in EDITORIAL_SYSTEM_PROMPT
    assert "تمام «مصادر»" not in EDITORIAL_SYSTEM_PROMPT


def test_t_tr_01_prompt_preserves_unrelated_source_word_example() -> None:
    # Unrelated «مصدر مطلع» example remains intact (negative control).
    assert "«مصدر مطلع»←«منبع آگاه»" in EDITORIAL_SYSTEM_PROMPT


def test_t_tr_01_prompt_preserves_proper_name_rule() -> None:
    # Proper-name handling rule remains intact (negative control).
    assert "نام‌های خاص (اشخاص، سازمان‌ها، رسانه‌ها، مکان‌ها، عنوان‌های رسمی)" in EDITORIAL_SYSTEM_PROMPT


def test_t_tr_01_prompt_version_bumped() -> None:
    # Prompt change must be reflected in the version identifier.
    assert PROMPT_VERSION == "v2-2e78040f"
