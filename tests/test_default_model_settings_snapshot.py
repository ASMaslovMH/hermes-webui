"""Regression: load_settings() must return a coherent default model/provider pair.

On the first call after config.yaml changes on disk, ``default_model`` and
``default_model_provider`` must both reflect the NEW revision (never the old
model combined with the new provider).  Uses the real config cache refresh with
an isolated YAML file and settings file; no network, no production settings.
"""
import os

import pytest
import yaml

import api.config as config

CLAUDE = "claude-sonnet-5-5[1m]"
CLAUDE_PROVIDER = "claude-subscription-directsdk-experimental"
GPT = "gpt-6.2-sol"
GPT_PROVIDER = "openai-codex"

_MODEL_ENV = ("HERMES_MODEL", "OPENAI_MODEL", "LLM_MODEL")


def _write_config(path, model, provider, mtime):
    tmp = path.with_name(path.name + ".new")
    tmp.write_text(
        yaml.safe_dump({"model": {"default": model, "provider": provider}}),
        encoding="utf-8",
    )
    os.replace(tmp, path)
    os.utime(path, (mtime, mtime))


@pytest.fixture
def cfg_file(tmp_path, monkeypatch):
    path = tmp_path / "config.yaml"
    for name in _MODEL_ENV:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HERMES_CONFIG_PATH", str(path))
    monkeypatch.setattr(config, "SETTINGS_FILE", tmp_path / "settings.json")
    monkeypatch.setattr(config, "DEFAULT_MODEL", "")

    # Isolate global config cache state; restore afterwards.
    saved_cache = dict(config._cfg_cache)
    monkeypatch.setattr(config, "_cfg_mtime", 0.0)
    monkeypatch.setattr(config, "_cfg_path", None)
    monkeypatch.setattr(config, "_cfg_fingerprint", None)
    monkeypatch.setattr(config, "cfg", config._cfg_cache)
    config._cfg_cache.clear()
    try:
        yield path
    finally:
        config._cfg_cache.clear()
        config._cfg_cache.update(saved_cache)


def _switch_and_load(path, old, new):
    _write_config(path, old[0], old[1], 1_700_000_000)
    warm = config.get_config()  # warm the real cache with the old revision
    assert warm["model"]["default"] == old[0]
    assert warm["model"]["provider"] == old[1]
    _write_config(path, new[0], new[1], 1_700_000_500)
    return config.load_settings()  # first read after the switch


def test_claude_to_codex_first_read_returns_new_pair(cfg_file):
    settings = _switch_and_load(
        cfg_file, (CLAUDE, CLAUDE_PROVIDER), (GPT, GPT_PROVIDER)
    )
    assert (settings["default_model"], settings["default_model_provider"]) == (
        GPT,
        GPT_PROVIDER,
    )


def test_codex_to_claude_first_read_returns_new_pair(cfg_file):
    settings = _switch_and_load(
        cfg_file, (GPT, GPT_PROVIDER), (CLAUDE, CLAUDE_PROVIDER)
    )
    assert (settings["default_model"], settings["default_model_provider"]) == (
        CLAUDE,
        CLAUDE_PROVIDER,
    )


def test_pair_is_stable_on_second_read(cfg_file):
    first = _switch_and_load(
        cfg_file, (CLAUDE, CLAUDE_PROVIDER), (GPT, GPT_PROVIDER)
    )
    second = config.load_settings()
    for s in (first, second):
        assert (s["default_model"], s["default_model_provider"]) == (GPT, GPT_PROVIDER)


def test_env_model_override_still_wins_after_switch(cfg_file, monkeypatch):
    monkeypatch.setenv("HERMES_MODEL", "env-forced-model")
    settings = _switch_and_load(
        cfg_file, (CLAUDE, CLAUDE_PROVIDER), (GPT, GPT_PROVIDER)
    )
    assert settings["default_model"] == "env-forced-model"
    # Provider continues to come from the (fresh) config; no new fallback.
    assert settings["default_model_provider"] == GPT_PROVIDER


def test_env_precedence_order_unchanged(cfg_file, monkeypatch):
    monkeypatch.setenv("HERMES_MODEL", "first")
    monkeypatch.setenv("OPENAI_MODEL", "second")
    monkeypatch.setenv("LLM_MODEL", "third")
    settings = _switch_and_load(
        cfg_file, (CLAUDE, CLAUDE_PROVIDER), (GPT, GPT_PROVIDER)
    )
    assert settings["default_model"] == "first"


def test_missing_provider_adds_no_fallback(cfg_file):
    _write_config(cfg_file, CLAUDE, CLAUDE_PROVIDER, 1_700_000_000)
    config.get_config()
    tmp = cfg_file.with_name("config.yaml.new")
    tmp.write_text(yaml.safe_dump({"model": {"default": GPT}}), encoding="utf-8")
    os.replace(tmp, cfg_file)
    os.utime(cfg_file, (1_700_000_500, 1_700_000_500))
    settings = config.load_settings()
    assert settings["default_model"] == GPT
    assert "default_model_provider" not in settings
