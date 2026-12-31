"""Invariants hold for typed construction as well as wire documents."""

import pickle
from dataclasses import replace

import pytest

from molhub.profiles import (
    DatasetProfile,
    Evaluation,
    ModelDeclaration,
    ModelProfile,
    PluginProfile,
)


class TestModelProfile:
    @pytest.fixture
    def model(self):
        return ModelProfile(
            "torch",
            "pt",
            "energy",
            (),
            (ModelDeclaration("xyz", "tensor"),),
            (ModelDeclaration("energy", "scalar"),),
            {},
            (),
            ("best",),
            (),
        )

    @pytest.mark.parametrize("value", [float("nan"), float("inf"), -9007199254740992, None, [], {}])
    def test_scalar_domain(self, model, value):
        with pytest.raises(ValueError, match="hyperparameters"):
            replace(model, hyperparameters={"rate": value})

    def test_worker_round_trip(self, model):
        original = replace(model, hyperparameters={"flag": False, "code": "001", "rate": 0.001})
        restored = pickle.loads(pickle.dumps(original))
        assert restored == original
        assert restored.hyperparameters is not original.hyperparameters
        assert restored.hyperparameters["flag"] is False
        assert restored.hyperparameters["code"] == "001"
        with pytest.raises(TypeError):
            restored.hyperparameters["flag"] = True

    def test_detached_parameters(self, model):
        parameters = {"max": 9007199254740991, "min": -9007199254740991}
        profile = replace(model, hyperparameters=parameters)
        parameters.clear()
        mapping = profile.to_mapping()
        assert mapping["hyperparameters"] == {"max": 9007199254740991, "min": -9007199254740991}
        assert ModelProfile.from_mapping(mapping) == profile
        with pytest.raises(TypeError):
            profile.hyperparameters["max"] = 1

    @pytest.mark.parametrize(
        "changes",
        [
            {"inputs": ()},
            {"checkpoint_roles": ("a", "a")},
            {"outputs": (1,)},
            {"training_datasets": ("a@1",)},
            {"evaluations": ({},)},
        ],
    )
    def test_invalid_declarations(self, model, changes):
        with pytest.raises(ValueError):
            replace(model, **changes)


class TestEvaluation:
    def test_oversized_integer_is_a_validation_error(self):
        with pytest.raises(ValueError, match="finite"):
            Evaluation("total", 10**400, "paper")

    def test_binary64_evidence(self):
        evaluation = Evaluation("total", 9007199254740993, "paper")
        assert evaluation.to_mapping()["value"] == 9007199254740992

    @pytest.mark.parametrize("value", [float("inf"), float("nan"), "1", False])
    def test_finite_metric(self, value):
        with pytest.raises(ValueError, match="finite"):
            Evaluation("mae", value, "paper")


class TestDatasetProfile:
    def test_unknown_counts_and_elements_are_omitted(self):
        profile = DatasetProfile((), (), (), (), ())
        assert profile.to_mapping() == dict(
            kind="dataset", domains=[], tasks=[], splits=[], roles=[], authors=[]
        )
        with pytest.raises(ValueError, match="sample_count"):
            replace(profile, sample_count=True)


class TestPluginProfile:
    def test_requires_entry_points(self):
        with pytest.raises(ValueError, match="entry_points"):
            PluginProfile("host", "*", (), (), "tool", ())
