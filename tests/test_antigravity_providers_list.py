"""Antigravity is a dashboard quota source only, not a model provider."""
import sys
from pathlib import Path


def _providers_module():
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import api.providers as providers
    return providers


def _ids(providers):
    return [x["id"] for x in providers.get_providers()["providers"]]


def test_antigravity_excluded_from_provider_list_but_display_kept():
    providers = _providers_module()
    assert "antigravity" not in _ids(providers)
    assert providers._PROVIDER_DISPLAY["antigravity"] == "Antigravity"


def test_quota_only_provider_ids_constant():
    providers = _providers_module()
    assert providers._QUOTA_ONLY_PROVIDER_IDS == frozenset({"antigravity"})


def test_regular_providers_still_listed_without_duplicates():
    providers = _providers_module()
    ids = _ids(providers)
    assert "openai-codex" in ids
    assert "anthropic" in ids
    assert len(ids) == len(set(ids))
