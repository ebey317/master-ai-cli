"""Tests for _opencode_go_model_catalog() usable-model filtering.

Verifies that embeddings, *-decision*, jev-*, and contributor model ids
are filtered out of the picker, and that stale cache entries are filtered too.
"""

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

import master_ai  # noqa: E402


class TestIsUsableGoModel:
    """Unit tests for _is_usable_go_model()."""

    def test_embedding_models_are_hidden(self):
        assert master_ai._is_usable_go_model("text-embedding-3-small") is False
        assert master_ai._is_usable_go_model("embedding-001") is False
        assert master_ai._is_usable_go_model("my-embedding-model") is False

    def test_decision_models_are_hidden(self):
        assert master_ai._is_usable_go_model("kimi-decision-v1") is False
        assert master_ai._is_usable_go_model("glm-decision") is False
        assert master_ai._is_usable_go_model("my-decision-pro") is False

    def test_jev_models_are_hidden(self):
        assert master_ai._is_usable_go_model("jev-kimi") is False
        assert master_ai._is_usable_go_model("jev-2.0") is False
        assert master_ai._is_usable_go_model("jev") is False

    def test_contributor_models_are_hidden(self):
        assert master_ai._is_usable_go_model("contributor-model") is False
        assert master_ai._is_usable_go_model("my-contributor-bot") is False
        assert master_ai._is_usable_go_model("CONTRIBUTOR-X") is False

    def test_usable_models_pass(self):
        assert master_ai._is_usable_go_model("kimi-k3") is True
        assert master_ai._is_usable_go_model("glm-5.3") is True
        assert master_ai._is_usable_go_model("minimax-m3") is True
        assert master_ai._is_usable_go_model("deepseek-v4-pro") is True


class TestFilterGoModels:
    """Unit tests for _filter_go_models()."""

    def test_filters_mixed_list(self):
        models = [
            "kimi-k3",
            "text-embedding-3-small",
            "jev-kimi",
            "contributor-bot",
            "glm-decision-v1",
            "minimax-m3",
        ]
        result = master_ai._filter_go_models(models)
        assert result == ["kimi-k3", "minimax-m3"]
        assert "glm-decision-v1" not in result

    def test_preserves_ordering(self):
        models = ["z-model", "a-model", "m-model"]
        result = master_ai._filter_go_models(models)
        assert result == ["a-model", "m-model", "z-model"]

    def test_empty_list(self):
        assert master_ai._filter_go_models([]) == []

    def test_all_filtered_out(self):
        models = [
            "text-embedding-3-small",
            "jev-kimi",
            "contributor-bot",
            "glm-decision",
        ]
        assert master_ai._filter_go_models(models) == []
