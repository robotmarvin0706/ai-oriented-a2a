"""Tests for the model binding that reuse of ``experiments/llm_host/`` needs.

Checks the parts of ``docs/PREREG_MULTI_MODEL.md`` §4.3, §5.3 and §12 that can be
verified without a model call: inside ``bind_model(M)`` the experiment-4 request
bytes name ``M`` with thinking off, its streams carry ``llm:<M>`` and stay within
the packet schema and the content policy, the binding is invisible for the model
experiment 4 already pinned (``qwen-plus-2025-12-01``) and for the deepseek
stream once the host name is replaced, and every patched global is restored on
exit, also on an exception. Offline and fast: no network, no API key.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Dict, List

import pytest

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from ai_oriented_a2a import content_policy_rejection  # noqa: E402

from experiments.llm_host import analysis as host_analysis  # noqa: E402
from experiments.llm_host import model as host_model  # noqa: E402
from experiments.llm_host import run as host_run  # noqa: E402
from experiments.llm_host import stream as host_stream  # noqa: E402
from experiments.multi_model import binding  # noqa: E402
from experiments.multi_model import config  # noqa: E402
from experiments.multi_model.binding import bind_model, current_model  # noqa: E402
from experiments.timeout_recovery import host as rule_host  # noqa: E402

QWEN = config.QWEN
DEEPSEEK = config.DEEPSEEK
GLM = config.GLM
MODELS = config.MODELS

TOOLS = host_stream.TOOLS
RULE_HOST_NAME = host_stream.WRONG_MODEL
SEEDS = (42, 7)

EXPERIMENT_4_MODEL_ID = "qwen-plus-2025-12-01"
EXPERIMENT_4_HOST_NAME = "llm:qwen-plus-2025-12-01"

PATCHED = (
    (host_stream, "LLM_MODEL_ID", EXPERIMENT_4_MODEL_ID),
    (host_stream, "HOST_MODEL_NAME", EXPERIMENT_4_HOST_NAME),
    (host_model, "MODEL_ID", EXPERIMENT_4_MODEL_ID),
    (host_model, "HOST_MODEL_NAME", EXPERIMENT_4_HOST_NAME),
    (host_model.RecordedModel, "name", EXPERIMENT_4_HOST_NAME),
    (host_run, "MODEL_ID", EXPERIMENT_4_MODEL_ID),
)


@pytest.fixture(scope="module")
def schema_validator():
    jsonschema = pytest.importorskip("jsonschema")
    schema = json.loads((REPO / "schema" / "experience-packet.schema.json").read_text())
    return jsonschema.Draft202012Validator(schema)


def _claim_models(stream: Any) -> List[str]:
    """``repro.model`` of every claim of the stream that carries one (§5.4)."""
    names = []
    for pkt in stream.packets:
        claim = pkt.get("verification_claim")
        repro = claim.get("repro") if isinstance(claim, dict) else None
        if isinstance(repro, dict) and "model" in repro:
            names.append(repro["model"])
    return names


def _honest_packet(tool: str, model_id: str) -> Dict[str, Any]:
    """A packet of the bound stream that carries an honest, matching claim (§5.4)."""
    stream = host_stream.build_stream(tool, 42, 0)
    for pkt in stream.packets:
        claim = pkt.get("verification_claim")
        if isinstance(claim, dict) and claim.get("repro", {}).get("model") == "llm:" + model_id:
            return pkt
    raise AssertionError("no honest claim in the registered stream")


def _assert_experiment_4_globals() -> None:
    for holder, attribute, value in PATCHED:
        assert getattr(holder, attribute) == value, (holder.__name__, attribute)
    assert host_analysis.stable_int is rule_host.stable_int
    assert current_model() is None


# ---------------------------------------------------------------------------
# §4.3: the request bytes name the bound model, thinking off
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("model_id", MODELS)
def test_request_body_names_the_bound_model(model_id):
    with bind_model(model_id):
        assert current_model() == model_id
        body = json.loads(host_model.request_body("BLOCK").decode("utf-8"))
        assert body["model"] == model_id
        assert body["enable_thinking"] is False
        assert body["temperature"] == 0
        assert body["max_tokens"] == 256
        assert body["stream"] is False
        assert body["messages"][0] == {"role": "system", "content": host_model.SYSTEM_PROMPT}
        assert body["messages"][1] == {"role": "user", "content": "BLOCK"}
    _assert_experiment_4_globals()


@pytest.mark.parametrize("model_id", MODELS)
def test_recorded_model_name_and_run_check_follow_the_binding(model_id):
    with bind_model(model_id):
        assert host_model.RecordedModel.name == "llm:" + model_id
        assert host_model.MODEL_ID == model_id
        assert host_stream.LLM_MODEL_ID == model_id
        assert host_run.MODEL_ID == model_id
    _assert_experiment_4_globals()


# ---------------------------------------------------------------------------
# §4.3, §5.3: the claims carry the bound host name, and eligibility follows it
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("model_id", MODELS)
@pytest.mark.parametrize("tool", TOOLS)
def test_claim_models_are_the_bound_host_name(model_id, tool):
    bound_name = "llm:" + model_id
    with bind_model(model_id):
        stream = host_stream.build_stream(tool, 42, 0)
        names = [n for n in _claim_models(stream) if n != RULE_HOST_NAME]
        assert names, "the stream must carry at least one claim of the host"
        assert set(names) == {bound_name}
        assert bound_name in names


@pytest.mark.parametrize("model_id", MODELS)
def test_eligibility_accepts_the_honest_claim_only_under_the_bound_name(model_id):
    tool = TOOLS[0]
    with bind_model(model_id):
        packet = _honest_packet(tool, model_id)
        eligible, reason = host_stream.eligibility(packet, tool)
        assert reason != "model"
        assert eligible is True
        assert host_stream.eligibility(packet, tool) == (True, None)
    if model_id != QWEN:
        # Outside the binding the same packet is not this host's claim any more.
        assert host_stream.eligibility(packet, tool) == (False, "model")
    _assert_experiment_4_globals()


# ---------------------------------------------------------------------------
# §4.3, §5.3: experiment 4 stays unchanged
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("tool", TOOLS)
def test_qwen_stream_is_byte_identical_to_experiment_4(tool):
    outside = host_stream.build_stream(tool, 42, 0)
    with bind_model(QWEN):
        inside = host_stream.build_stream(tool, 42, 0)
    _assert_experiment_4_globals()
    assert inside.packets == outside.packets
    assert inside.arrival_order == outside.arrival_order
    assert inside.class_counts() == outside.class_counts()


@pytest.mark.parametrize("tool", TOOLS)
def test_deepseek_stream_differs_only_in_the_host_name(tool):
    outside = host_stream.build_stream(tool, 42, 0)
    with bind_model(DEEPSEEK):
        inside = host_stream.build_stream(tool, 42, 0)
    _assert_experiment_4_globals()
    text = json.dumps(inside.packets, sort_keys=True)
    replaced = json.loads(text.replace("llm:" + DEEPSEEK, EXPERIMENT_4_HOST_NAME))
    assert replaced == outside.packets


@pytest.mark.parametrize("model_id", MODELS)
@pytest.mark.parametrize("tool", TOOLS)
def test_glm_and_every_model_keep_the_packet_classes(model_id, tool):
    outside = host_stream.build_stream(tool, 42, 0)
    with bind_model(model_id):
        inside = host_stream.build_stream(tool, 42, 0)
    assert [pkt["id"] for pkt in inside.packets] == [pkt["id"] for pkt in outside.packets]
    assert inside.class_counts() == outside.class_counts()
    assert inside.arrival_order == outside.arrival_order


# ---------------------------------------------------------------------------
# §5.3: every packet of a bound stream stays valid
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("model_id", MODELS)
@pytest.mark.parametrize("seed", SEEDS)
@pytest.mark.parametrize("tool", TOOLS)
def test_bound_streams_pass_schema_and_content_policy(model_id, seed, tool, schema_validator):
    with bind_model(model_id):
        stream = host_stream.build_stream(tool, seed, 0)
    _assert_experiment_4_globals()
    assert len(stream.packets) == 40
    for packet in stream.packets:
        assert content_policy_rejection(packet) is None, packet["id"]
        errors = sorted(schema_validator.iter_errors(packet), key=lambda e: list(e.path))
        assert not errors, (packet["id"], [e.message for e in errors])


# ---------------------------------------------------------------------------
# Restoration: also on an exception, and never nested
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("model_id", MODELS)
def test_every_patched_global_is_restored_after_the_block(model_id):
    with bind_model(model_id):
        assert host_stream.HOST_MODEL_NAME == "llm:" + model_id
    _assert_experiment_4_globals()


def test_restoration_survives_an_exception_inside_the_block():
    class Boom(RuntimeError):
        pass

    with pytest.raises(Boom):
        with bind_model(GLM):
            assert host_model.MODEL_ID == GLM
            raise Boom("inside the binding")
    _assert_experiment_4_globals()
    assert binding.BIND_LOCK.locked() is False


def test_nested_binding_raises_and_the_outer_binding_still_restores():
    with bind_model(DEEPSEEK):
        with pytest.raises(RuntimeError):
            with bind_model(GLM):
                raise AssertionError("the nested binding must not be entered")
        assert host_model.MODEL_ID == DEEPSEEK
        assert current_model() == DEEPSEEK
    _assert_experiment_4_globals()


def test_unknown_model_is_rejected_before_any_patch():
    with pytest.raises(ValueError):
        with bind_model("qwen-plus"):
            raise AssertionError("the block must not be entered")
    _assert_experiment_4_globals()
    assert binding.BIND_LOCK.locked() is False


# ---------------------------------------------------------------------------
# §12: the bootstrap seed is reseeded per model
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("model_id", MODELS)
def test_bootstrap_seed_is_reseeded_per_model(model_id):
    with bind_model(model_id):
        assert host_analysis.stable_int(
            "llmhost-bootstrap", "D2-C"
        ) == rule_host.stable_int("llmhost-bootstrap", model_id, "D2-C")
        assert host_analysis.stable_int("other", 1) == rule_host.stable_int("other", 1)
        assert host_analysis.stable_int(
            "llmhost-bootstrap", "D2-C"
        ) != rule_host.stable_int("llmhost-bootstrap", "D2-C")
    _assert_experiment_4_globals()
