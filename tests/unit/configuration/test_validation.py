"""Validation unit tests: types, enums, structural rules."""

from __future__ import annotations

import pytest

from greatsage.configuration.validation import apply_env, coerce_env, validate


def test_valid_default_raw_has_no_problems() -> None:
    problems = validate(
        {
            "core": {"name": "x", "data_dir": "C:/GREATSAGE/data"},
            "logging": {"level": "INFO"},
        }
    )
    assert problems == []


def test_fallback_provider_accepts_empty_or_known_name() -> None:
    assert validate({"ai": {"fallback_provider": ""}}) == []
    assert validate({"ai": {"fallback_provider": "local"}}) == []
    assert validate({"ai": {"fallback_provider": "nim"}}) == []


def test_fallback_provider_rejects_unknown_name() -> None:
    problems = validate({"ai": {"fallback_provider": "ghost"}})
    assert len(problems) == 1
    assert problems[0].section == "ai"
    assert problems[0].field == "fallback_provider"


def test_fallback_provider_must_differ_from_default() -> None:
    problems = validate(
        {"ai": {"default_provider": "nim", "fallback_provider": "nim"}}
    )
    assert len(problems) == 1
    assert problems[0].field == "fallback_provider"
    assert "differ" in problems[0].expected


def test_voice_engine_names_are_validated_at_load() -> None:
    assert validate(
        {
            "voice": {
                "wake_word": {"enabled": True, "model": "Fuzzy"},
                "stt": {"engine": "faster-whisper", "model": "base.en", "language": "en"},
                "tts": {"engine": "Kokoro", "voice": "af_heart"},
            }
        }
    ) == []

    problems = validate(
        {
            "voice": {
                "wake_word": {"enabled": True, "model": "magic"},
                "stt": {"engine": "whisper-typo", "model": "base.en", "language": "en"},
                "tts": {"engine": "voice-typo", "voice": "af_heart"},
            }
        }
    )
    by_field = {p.field: p for p in problems}
    assert set(by_field) == {"wake_word.model", "stt.engine", "tts.engine"}
    assert "fuzzy" in by_field["wake_word.model"].expected
    assert "faster-whisper" in by_field["stt.engine"].expected
    assert "kokoro" in by_field["tts.engine"].expected


def test_invalid_log_level() -> None:
    problems = validate({"logging": {"level": "VERBOSE"}})
    assert len(problems) == 1
    assert problems[0].section == "logging"
    assert problems[0].field == "level"
    assert problems[0].value == "VERBOSE"
    assert "DEBUG" in problems[0].expected


def test_invalid_boolean() -> None:
    problems = validate({"memory": {"auto_save_conversations": "true"}})
    assert len(problems) == 1
    assert problems[0].field == "auto_save_conversations"


def test_auto_save_conversations_true_refused() -> None:
    problems = validate({"memory": {"auto_save_conversations": True}})
    assert len(problems) == 1
    assert problems[0].field == "auto_save_conversations"
    assert problems[0].value is True
    assert "false" in problems[0].expected


def test_auto_save_conversations_false_accepted() -> None:
    problems = validate({"memory": {"auto_save_conversations": False}})
    assert problems == []


def test_invalid_security_mode() -> None:
    problems = validate({"security": {"default_mode": "always"}})
    assert problems[0].field == "default_mode"


def test_invalid_tool_security_mode() -> None:
    problems = validate({"security": {"mode": "chaotic"}})
    assert problems[0].field == "mode"
    assert "lockdown" in problems[0].expected


def test_valid_tool_security_modes() -> None:
    for mode in ("lockdown", "normal", "personal", "development"):
        assert validate({"security": {"mode": mode}}) == []


def test_invalid_working_directory() -> None:
    problems = validate({"tools": {"working_directory": "relative"}})
    assert problems[0].field == "working_directory"


def test_invalid_execution_timeout() -> None:
    problems = validate({"tools": {"execution_timeout_seconds": 0}})
    assert problems[0].field == "execution_timeout_seconds"


def test_invalid_max_output_bytes() -> None:
    problems = validate({"tools": {"max_output_bytes": -1}})
    assert problems[0].field == "max_output_bytes"


def test_allowed_roots_rejects_non_list() -> None:
    problems = validate({"tools": {"allowed_roots": "C:/GREATSAGE"}})
    assert problems[0].field == "allowed_roots"


def test_allowed_roots_rejects_relative_item() -> None:
    problems = validate({"tools": {"allowed_roots": ["C:/GREATSAGE", "relative/path"]}})
    assert problems[0].field == "allowed_roots"


def test_allowed_roots_accepts_absolute_list() -> None:
    assert validate({"tools": {"allowed_roots": ["C:/GREATSAGE", "D:/work"]}}) == []


def test_denied_roots_accepts_empty_list() -> None:
    assert validate({"tools": {"denied_roots": []}}) == []


def test_coerce_env_path_list() -> None:
    assert coerce_env("path_list", "C:/a;C:/b") == ["C:/a", "C:/b"]
    with pytest.raises(ValueError):
        coerce_env("path_list", ";;")


def test_coerce_env_string_list() -> None:
    assert coerce_env("string_list", "system.info, filesystem.read") == [
        "system.info",
        "filesystem.read",
    ]
    with pytest.raises(ValueError):
        coerce_env("string_list", " , ")


def test_invalid_risk_level() -> None:
    problems = validate({"tools": {"terminal": {"default_risk": "ALWAYS"}}})
    assert problems[0].field == "terminal.default_risk"


def test_negative_retention() -> None:
    problems = validate({"logging": {"retention_days": -5}})
    assert problems[0].field == "retention_days"


def test_zero_worker_count() -> None:
    problems = validate({"events": {"worker_count": 0}})
    assert problems[0].field == "worker_count"


def test_relative_path_rejected() -> None:
    problems = validate({"core": {"data_dir": "relative/path"}})
    assert problems[0].field == "data_dir"


def test_unknown_provider_name() -> None:
    problems = validate({"ai": {"providers": {"gpt": {"type": "local"}}}})
    assert any("providers.gpt" in p.dotted_path for p in problems)


def test_unknown_provider_field() -> None:
    problems = validate({"ai": {"providers": {"local": {"model": "x", "weird": 1}}}})
    assert any(p.field == "weird" for p in problems)


def test_num_gpu_must_be_an_integer() -> None:
    problems = validate({"ai": {"providers": {"local": {"num_gpu": "0"}}}})
    assert any(p.dotted_path.endswith(".num_gpu") for p in problems)


def test_provider_missing_field() -> None:
    problems = validate({"ai": {"providers": {"opencode": {"base_url": "http://x"}}}})
    assert any("providers.opencode.type" in p.dotted_path for p in problems)


def test_nim_provider_accepts_documented_fields() -> None:
    problems = validate(
        {
            "ai": {
                "providers": {
                    "nim": {
                        "type": "nim",
                        "enabled": True,
                        "base_url": "https://integrate.api.nvidia.com/v1",
                        "api_key_env": "NVIDIA_NIM_API_KEY",
                        "model": "nvidia/nemotron-3.5-lightning-30b-a3b",
                        "timeout_seconds": 120,
                        "max_tokens": 1024,
                    }
                }
            }
        }
    )
    assert problems == []


def test_nim_provider_rejects_secret_fields_and_bad_tokens() -> None:
    problems = validate(
        {
            "ai": {
                "providers": {
                    "nim": {
                        "type": "nim",
                        "enabled": True,
                        "base_url": "https://integrate.api.nvidia.com/v1",
                        "api_key_env": "NVIDIA_NIM_API_KEY",
                        "model": "m",
                        "timeout_seconds": 120,
                        "max_tokens": 0,
                        "api_key": "nvapi-should-never-be-in-config",
                    }
                }
            }
        }
    )
    assert any(p.dotted_path.endswith(".max_tokens") for p in problems)
    assert any(p.field == "api_key" for p in problems)


def test_unknown_top_level_section() -> None:
    problems = validate({"futuristic_hud": {}})
    assert problems[0].section == ""


def test_unknown_nested_key() -> None:
    problems = validate({"core": {"name": "x", "planet": "earth"}})
    assert problems[0].field == "planet"


def test_yaml_dict_where_scalar_expected() -> None:
    problems = validate({"logging": {"level": {"nested": True}}})
    assert problems[0].field == "level"


def test_format_problems_identifies_field_value_expected() -> None:
    from greatsage.configuration.validation import format_problems

    problems = validate({"logging": {"level": 5}})
    rendered = format_problems(problems)
    assert "Configuration error:" in rendered
    assert "logging.level" in rendered
    assert "Expected:" in rendered


def test_coerce_env_types() -> None:
    assert coerce_env("bool", "true") is True
    assert coerce_env("bool", "0") is False
    assert coerce_env("int", "-1") == -1
    assert coerce_env("positive_int", "12") == 12
    assert coerce_env("positive_number", "1.5") == 1.5
    assert coerce_env("nonempty_str", "x") == "x"
    assert coerce_env("int_list", "1, 2,3") == [1, 2, 3]
    assert coerce_env("int_list", "") == []
    with pytest.raises(ValueError):
        coerce_env("bool", "perhaps")
    with pytest.raises(ValueError):
        coerce_env("positive_int", "abc")
    with pytest.raises(ValueError):
        coerce_env("int_list", "1,two")


def test_apply_env_num_gpu_coercion() -> None:
    raw = {"ai": {"providers": {"local": {"num_gpu": -1}}}}
    apply_env(raw, {"GREATSAGE_AI__PROVIDERS__LOCAL__NUM_GPU": "0"})
    assert raw["ai"]["providers"]["local"]["num_gpu"] == 0


def test_apply_env_fallback_provider() -> None:
    raw = {"ai": {"fallback_provider": ""}}
    apply_env(raw, {"GREATSAGE_AI__FALLBACK_PROVIDER": "local"})
    assert raw["ai"]["fallback_provider"] == "local"


def test_apply_env_mcp_allowed_tools_coercion() -> None:
    raw = {"mcp": {"allowed_tools": []}}
    apply_env(
        raw,
        {"GREATSAGE_MCP__ALLOWED_TOOLS": "system.info, filesystem.read"},
    )
    assert raw["mcp"]["allowed_tools"] == ["system.info", "filesystem.read"]


def test_mcp_allowed_tools_rejects_non_strings() -> None:
    problems = validate({"mcp": {"allowed_tools": ["system.info", 3]}})
    assert len(problems) == 1
    assert problems[0].section == "mcp"
    assert problems[0].field == "allowed_tools"


def test_apply_env_int_list_coercion() -> None:
    # GREATSAGE_TELEGRAM__ALLOWED_CHAT_IDS must coerce to a real int list,
    # not stay a raw string (why: telegram validation would reject the string).
    raw = {"telegram": {"allowed_chat_ids": []}}
    apply_env(raw, {"GREATSAGE_TELEGRAM__ALLOWED_CHAT_IDS": "111,222"})
    assert raw["telegram"]["allowed_chat_ids"] == [111, 222]


def test_apply_env_recognized_only() -> None:
    raw = {"logging": {"level": "INFO"}}
    apply_env(raw, {"GREATSAGE_LOGGING__LEVEL": "ERROR", "GREATSAGE_UNRELATED__X": "1"})
    assert raw["logging"]["level"] == "ERROR"

    raw2 = {"ai": {"providers": {"opencode": {"base_url": "http://127.0.0.1:4096"}}}}
    apply_env(raw2, {"GREATSAGE_AI__PROVIDERS__OPENCODE__BASE_URL": "http://127.0.0.1:7777"})
    assert raw2["ai"]["providers"]["opencode"]["base_url"] == "http://127.0.0.1:7777"
