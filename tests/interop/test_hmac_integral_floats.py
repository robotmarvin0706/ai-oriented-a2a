"""Integral-float normalization on the HMAC verify path (both implementations).

A signed integer field such as ``content.repro.n == 3600`` may come back from
an official A2A SDK / protobuf ``Value`` round trip as the double ``3600.0``.
``canonical`` / ``sign_message`` (and ``canonical_bytes`` / ``sign`` in
``second_impl``) are unchanged: integers still sign as ``3600``. The verifier
recomputes the digest over a normalized *copy* of the body, so integral floats
verify, non-integral floats (``3600.5``) do not, and JSON booleans are never
turned into ``1`` / ``0``.

No official SDK / ``JsonRpcTransport`` interop test lives here: the SDK is not
a required dependency, and these unit tests pin the same behaviour. The real
SDK round trip lives in ``tests/interop/test_official_a2a_sdk.py`` (needs the
``official-a2a`` extra).
"""

from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from ai_oriented_a2a.protocol import (  # noqa: E402
    canonical,
    check_incoming,
    sign_message,
    verify_message,
)
from second_impl import a2a_core as core  # noqa: E402

EXAMPLES = REPO / "examples"
KEY = "secret"

INT_N = 3600
FLOAT_N = 3600.0
NON_INTEGRAL = 3600.5


def _packet_with_repro(n=INT_N, seed=INT_N, packet_id=None):
    """``examples/experience-packet.json`` with a schema-legal ``repro``."""
    packet = json.loads((EXAMPLES / "experience-packet.json").read_text())
    if packet_id:
        packet["id"] = packet_id
    packet["content"]["repro"] = {"n": n, "seed": seed}
    return packet


def _body(msg):
    return {k: v for k, v in msg.items() if k != "signature"}


# ---------------------------------------------------------------------------
# Reference implementation: ai_oriented_a2a.protocol
# ---------------------------------------------------------------------------


def test_sign_integer_repro_still_canonicalizes_as_integer():
    signed = sign_message(_packet_with_repro(), KEY)
    text = canonical(_body(signed)).decode()
    assert '"n":3600' in text
    assert '"seed":3600' in text
    assert "3600.0" not in text
    # The signed packet itself keeps the integers.
    assert signed["content"]["repro"] == {"n": 3600, "seed": 3600}
    assert verify_message(signed, KEY)


def test_integral_float_repro_verifies_and_does_not_mutate_caller():
    signed = sign_message(_packet_with_repro(), KEY)
    received = copy.deepcopy(signed)
    received["content"]["repro"]["n"] = FLOAT_N
    received["content"]["repro"]["seed"] = FLOAT_N

    assert verify_message(received, KEY) is True
    # The caller's copy is untouched: still the float, not the int.
    assert received["content"]["repro"]["n"] == FLOAT_N
    assert isinstance(received["content"]["repro"]["n"], float)
    assert received["content"]["repro"]["seed"] == FLOAT_N
    assert isinstance(received["content"]["repro"]["seed"], float)
    # And the original signed packet still verifies.
    assert verify_message(signed, KEY) is True
    assert check_incoming(received, sign_key=KEY) is None


def test_non_integral_float_repro_fails_signature():
    signed = sign_message(_packet_with_repro(), KEY)
    received = copy.deepcopy(signed)
    received["content"]["repro"]["n"] = NON_INTEGRAL
    received["content"]["repro"]["seed"] = NON_INTEGRAL

    assert verify_message(received, KEY) is False
    rejected = check_incoming(received, sign_key=KEY)
    assert rejected is not None
    assert rejected["status"] == "rejected"
    assert rejected["reason"] == "signature verification failed"
    assert rejected["packet_ref"] == received["id"]


def test_booleans_are_not_normalized_to_integers():
    for value, swapped in ((True, 1), (False, 0)):
        signed = sign_message({"id": "pkt-bool", "flag": value}, KEY)
        assert verify_message(signed, KEY) is True

        received = copy.deepcopy(signed)
        received["flag"] = swapped
        assert verify_message(received, KEY) is False
        rejected = check_incoming(received, sign_key=KEY)
        assert rejected is not None
        assert rejected["reason"] == "signature verification failed"

    # The other direction: signed as the integer 1, received as JSON true.
    signed = sign_message({"id": "pkt-int-one", "flag": 1}, KEY)
    assert verify_message(signed, KEY) is True
    received = copy.deepcopy(signed)
    received["flag"] = True
    assert verify_message(received, KEY) is False


def test_nested_arrays_and_objects_are_normalized():
    signed = sign_message({"id": "p", "vals": [3600, {"n": 3600}]}, KEY)
    assert '"vals":[3600,{"n":3600}]' in canonical(_body(signed)).decode()

    received = copy.deepcopy(signed)
    received["vals"] = [FLOAT_N, {"n": FLOAT_N}]
    assert verify_message(received, KEY) is True
    assert received["vals"] == [FLOAT_N, {"n": FLOAT_N}]
    assert isinstance(received["vals"][0], float)
    assert isinstance(received["vals"][1]["n"], float)
    assert check_incoming(received, sign_key=KEY) is None

    # Non-integral floats nested the same way still fail.
    broken = copy.deepcopy(signed)
    broken["vals"] = [NON_INTEGRAL, {"n": FLOAT_N}]
    assert verify_message(broken, KEY) is False


# ---------------------------------------------------------------------------
# Second implementation: second_impl.a2a_core
# ---------------------------------------------------------------------------


def test_second_impl_signs_integers_and_normalizes_on_verify():
    body = _packet_with_repro()
    signed = core.sign(body, KEY)
    text = core.canonical_bytes(signed).decode()
    assert '"n":3600' in text
    assert '"seed":3600' in text
    assert "3600.0" not in text
    assert core.verify(signed, KEY) is True
    assert core.check_incoming(signed, sign_key=KEY) is None

    received = copy.deepcopy(signed)
    received["content"]["repro"]["n"] = FLOAT_N
    received["content"]["repro"]["seed"] = FLOAT_N
    # ``content`` is free-form in the schema, so the schema check passes and
    # the normalized signature check decides.
    assert core.schema_problem(received) is None
    assert core.verify(received, KEY) is True
    assert received["content"]["repro"]["n"] == FLOAT_N
    assert isinstance(received["content"]["repro"]["n"], float)
    assert isinstance(received["content"]["repro"]["seed"], float)
    assert core.check_incoming(received, sign_key=KEY) is None


def test_second_impl_rejects_non_integral_float():
    signed = core.sign(_packet_with_repro(), KEY)
    received = copy.deepcopy(signed)
    received["content"]["repro"]["n"] = NON_INTEGRAL
    received["content"]["repro"]["seed"] = NON_INTEGRAL

    assert core.verify(received, KEY) is False
    # ``content`` is free-form, so the schema check passes here too and the
    # rejection reason is the signature one.
    assert core.schema_problem(received) is None
    rejected = core.check_incoming(received, sign_key=KEY)
    assert rejected is not None
    assert rejected["status"] == "rejected"
    assert rejected["reason"] == core.REASON_SIGNATURE
    assert rejected["packet_ref"] == received["id"]


def test_second_impl_booleans_are_not_normalized_to_integers():
    for value, swapped in ((True, 1), (False, 0)):
        signed = core.sign({"id": "pkt-bool", "flag": value}, KEY)
        assert core.verify(signed, KEY) is True
        received = copy.deepcopy(signed)
        received["flag"] = swapped
        assert core.verify(received, KEY) is False
        rejected = core.check_incoming(received, sign_key=KEY, schema=False)
        assert rejected is not None
        assert rejected["reason"] == core.REASON_SIGNATURE

    signed = core.sign({"id": "pkt-int-one", "flag": 1}, KEY)
    assert core.verify(signed, KEY) is True
    received = copy.deepcopy(signed)
    received["flag"] = True
    assert core.verify(received, KEY) is False


def test_second_impl_normalizes_nested_arrays_and_objects():
    signed = core.sign({"id": "p", "vals": [3600, {"n": 3600}]}, KEY)
    assert '"vals":[3600,{"n":3600}]' in core.canonical_bytes(signed).decode()

    received = copy.deepcopy(signed)
    received["vals"] = [FLOAT_N, {"n": FLOAT_N}]
    assert core.verify(received, KEY) is True
    assert received["vals"] == [FLOAT_N, {"n": FLOAT_N}]
    assert isinstance(received["vals"][0], float)
    assert isinstance(received["vals"][1]["n"], float)
    assert core.check_incoming(received, sign_key=KEY, schema=False) is None

    broken = copy.deepcopy(signed)
    broken["vals"] = [NON_INTEGRAL, {"n": FLOAT_N}]
    assert core.verify(broken, KEY) is False


# ---------------------------------------------------------------------------
# Both forms are accepted: signed-as-float (raw digest) and signed-as-integer
# received-as-float (normalized digest)
# ---------------------------------------------------------------------------


def test_sign_float_repro_verifies_raw_form():
    """Signed with the Python float ``3600.0``: canonical bytes keep ``3600.0``."""
    signed = sign_message(_packet_with_repro(n=FLOAT_N, seed=FLOAT_N), KEY)
    text = canonical(_body(signed)).decode()
    assert '"n":3600.0' in text
    assert '"seed":3600.0' in text
    assert verify_message(signed, KEY) is True
    assert check_incoming(signed, sign_key=KEY) is None


def test_second_impl_sign_float_repro_verifies_raw_form():
    signed = core.sign(_packet_with_repro(n=FLOAT_N, seed=FLOAT_N), KEY)
    text = core.canonical_bytes(signed).decode()
    assert '"n":3600.0' in text
    assert '"seed":3600.0' in text
    assert core.verify(signed, KEY) is True
    assert core.check_incoming(signed, sign_key=KEY) is None


def test_body_signed_as_1_0_does_not_verify_when_rewritten_to_2_0():
    """Raw form only: a float-signed body must not gain a false match."""
    signed = sign_message({"id": "p-float", "metrics": {"absorbed": 1.0}}, KEY)
    assert '"absorbed":1.0' in canonical(_body(signed)).decode()
    assert verify_message(signed, KEY) is True

    # A different float-signed body does not verify.
    other = sign_message({"id": "p-float", "metrics": {"absorbed": 2.0}}, KEY)
    assert verify_message(other, KEY) is True
    tampered = copy.deepcopy(signed)
    tampered["metrics"]["absorbed"] = 2.0
    assert verify_message(tampered, KEY) is False

    second = core.sign({"id": "p-float", "metrics": {"absorbed": 1.0}}, KEY)
    assert '"absorbed":1.0' in core.canonical_bytes(second).decode()
    assert core.verify(second, KEY) is True
    broken = copy.deepcopy(second)
    broken["metrics"]["absorbed"] = 2.0
    assert core.verify(broken, KEY) is False
