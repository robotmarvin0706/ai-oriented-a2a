"""Optional Ed25519 signatures (``ai_oriented_a2a.ed25519``) and the hooks.

The module needs the ``ed25519`` extra (PyNaCl). Two tests at the top must
pass even without it: the blocked-library import (a core install still imports
``ai_oriented_a2a`` and keeps HMAC working, and the Ed25519 helpers raise
``Ed25519DependencyError`` with the install hint) and the packaging metadata
(no unconditional ``Requires-Dist`` for a crypto library).

Every other test uses the RFC 8032 §7.1 public test vectors TEST 1 and TEST 2
and is skipped when PyNaCl is absent. Those secret keys are public RFC test
vectors, not deployed keys.

HMAC behaviour, ``canonical`` bytes, and the wire schema are unchanged:
an HMAC-only receiver still rejects an Ed25519 packet with the exact reason
``signature verification failed``.
"""

from __future__ import annotations

import copy
import json
import subprocess
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

import ai_oriented_a2a  # noqa: E402
from ai_oriented_a2a import canonical, check_incoming, sign_message, verify_message  # noqa: E402

EXAMPLES = REPO / "examples"
EXAMPLE_ED25519 = EXAMPLES / "experience-packet-with-ed25519.json"

# RFC 8032 §7.1 TEST 1 (empty message) public test-vector secret key.
TEST1_SECRET = "9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60"
TEST1_PUBLIC = "d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a"
TEST1_MESSAGE = b""
TEST1_SIGNATURE = (
    "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e06522490155"
    "5fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b"
)

# RFC 8032 §7.1 TEST 2 (message b"r") public test-vector secret key.
TEST2_SECRET = "4ccd089b28ff96da9db6c346ec114e0f5b8a319f35aba624da8cf6ed4fb8a6fb"
TEST2_PUBLIC = "3d4017c3e843895a92b70aa74d1b7ebc9c982ccf2ec4968cc0cd55f12af4660c"
TEST2_MESSAGE = b"r"
TEST2_SIGNATURE = (
    "92a009a9f0d4cab8720e820b5f642540a2b27b5416503f8fb3762223ebdb69da"
    "085ac1e43e15996e458f3613d0f11d8c387b2eaeb4302aeeb00d291612bb0c00"
)

HMAC_KEY = "test-key"
INSTALL_HINT = "ai-oriented-a2a[ed25519]"
REASON = "signature verification failed"


def _example_packet() -> dict:
    """``examples/experience-packet.json`` as a fresh dict (a legal packet)."""
    return json.loads((EXAMPLES / "experience-packet.json").read_text())


def _body(msg: dict) -> dict:
    return {key: value for key, value in msg.items() if key != "signature"}


def _ed25519():
    """Return the module, skipping the test when PyNaCl is not installed."""
    pytest.importorskip("nacl")
    from ai_oriented_a2a import ed25519

    return ed25519


# ---------------------------------------------------------------------------
# Always run, with or without the extra
# ---------------------------------------------------------------------------

BLOCKED_NACL_SCRIPT = r"""
import sys
sys.modules["nacl"] = None
sys.modules["nacl.signing"] = None
sys.modules["nacl.exceptions"] = None

import ai_oriented_a2a
from ai_oriented_a2a import check_incoming, sign_message, verify_message
from ai_oriented_a2a.ed25519 import (
    Ed25519DependencyError,
    sign_ed25519,
    verify_ed25519,
    verify_ed25519_any,
)

# Importing the package and its Ed25519 module never imported PyNaCl.
assert sys.modules["nacl"] is None, "import ai_oriented_a2a pulled in nacl"

msg = {"id": "pkt-hmac", "version": "0.4"}
signed = sign_message(msg, "k")
assert verify_message(signed, "k") is True
assert check_incoming(signed, sign_key="k") is None
assert check_incoming(signed, "k") is None

hint = "ai-oriented-a2a[ed25519]"
calls = [
    lambda: sign_ed25519(msg, "00" * 32),
    lambda: verify_ed25519(signed, "00" * 32),
    lambda: verify_ed25519_any(signed, ["00" * 32]),
]
for call in calls:
    try:
        call()
    except Ed25519DependencyError as exc:
        assert isinstance(exc, ImportError), "not an ImportError"
        assert hint in str(exc), str(exc)
    except ImportError as exc:
        assert hint in str(exc), str(exc)
    else:
        raise AssertionError("expected a dependency error")
print("BLOCKED_OK")
"""


def test_blocked_nacl_import_keeps_hmac_and_raises_dependency_error():
    """A core install (no PyNaCl) imports the package and stays HMAC-only."""
    completed = subprocess.run(
        [sys.executable, "-c", BLOCKED_NACL_SCRIPT],
        cwd=str(REPO),
        capture_output=True,
        text=True,
    )
    assert completed.returncode == 0, completed.stderr
    assert completed.stdout.strip().endswith("BLOCKED_OK")


def test_top_level_import_does_not_load_nacl():
    code = "import sys, ai_oriented_a2a; print('nacl' in sys.modules)"
    out = subprocess.run(
        [sys.executable, "-c", code], cwd=str(REPO), capture_output=True, text=True, check=True
    ).stdout.strip()
    assert out == "False"


def test_metadata_declares_crypto_dependency_only_as_an_extra():
    """No unconditional Requires-Dist for PyNaCl: the extra stays optional."""
    import importlib.metadata as metadata

    requirements = metadata.requires("ai-oriented-a2a")
    if requirements is None:
        pytest.skip("distribution metadata for ai-oriented-a2a is not available")
    # Core dependencies stay empty, so every requirement carries an extra marker.
    for requirement in requirements:
        assert "extra ==" in requirement, requirement
    crypto = [
        requirement
        for requirement in requirements
        if any(name in requirement.lower() for name in ("nacl", "cryptography", "ed25519"))
    ]
    assert crypto, "the ed25519 extra should require pynacl"
    for requirement in crypto:
        assert "extra ==" in requirement, requirement
        assert "ed25519" in requirement, requirement


def test_ed25519_helpers_are_not_reexported():
    for name in ("sign_ed25519", "verify_ed25519", "verify_ed25519_any", "ALG"):
        assert name not in ai_oriented_a2a.__all__
        assert not hasattr(ai_oriented_a2a, name)


# ---------------------------------------------------------------------------
# RFC 8032 §7.1 test vectors (public) through the raw primitives
# ---------------------------------------------------------------------------


def test_rfc8032_test1_primitive_vector():
    ed = _ed25519()
    assert ed.derive_public_key_hex(TEST1_SECRET) == TEST1_PUBLIC
    assert ed.sign_raw(TEST1_MESSAGE, TEST1_SECRET) == TEST1_SIGNATURE
    assert len(TEST1_SIGNATURE) == 128
    assert ed.verify_raw(TEST1_MESSAGE, TEST1_SIGNATURE, TEST1_PUBLIC) is True
    assert ed.verify_raw(TEST1_MESSAGE, TEST1_SIGNATURE, TEST2_PUBLIC) is False


def test_rfc8032_test2_primitive_vector():
    ed = _ed25519()
    assert ed.derive_public_key_hex(TEST2_SECRET) == TEST2_PUBLIC
    assert ed.sign_raw(TEST2_MESSAGE, TEST2_SECRET) == TEST2_SIGNATURE
    assert ed.verify_raw(TEST2_MESSAGE, TEST2_SIGNATURE, TEST2_PUBLIC) is True
    # A one-byte change to the message no longer verifies.
    assert ed.verify_raw(b"s", TEST2_SIGNATURE, TEST2_PUBLIC) is False


# ---------------------------------------------------------------------------
# Packet-level sign / verify
# ---------------------------------------------------------------------------


def test_sign_then_verify_over_canonical_body():
    ed = _ed25519()
    packet = _example_packet()
    signed = ed.sign_ed25519(packet, TEST1_SECRET)

    assert signed is not packet
    assert "signature" not in packet  # the caller's object is not mutated
    signature = signed["signature"]
    assert signature["alg"] == "ed25519"
    assert isinstance(signature["value"], str)
    assert len(signature["value"]) == 128
    assert signature["value"] == signature["value"].lower()
    int(signature["value"], 16)  # valid lowercase hex

    assert ed.verify_ed25519(signed, TEST1_PUBLIC) is True
    # Not the attached-message form: 64 raw bytes, no message appended.
    assert len(bytes.fromhex(signature["value"])) == 64


def test_signature_covers_the_original_body_bytes():
    ed = _ed25519()
    packet = _example_packet()
    signed = ed.sign_ed25519(packet, TEST1_SECRET)
    assert ed.sign_raw(canonical(packet), TEST1_SECRET) == signed["signature"]["value"]


def test_tampered_content_fails():
    ed = _ed25519()
    signed = ed.sign_ed25519(_example_packet(), TEST1_SECRET)
    tampered = copy.deepcopy(signed)
    tampered["content"]["trigger"] = signed["content"]["trigger"] + "!"
    assert ed.verify_ed25519(tampered, TEST1_PUBLIC) is False
    rejected = check_incoming(tampered, ed25519_keys=TEST1_PUBLIC)
    assert rejected is not None
    assert rejected["status"] == "rejected"
    assert rejected["reason"] == REASON


def test_wrong_public_key_and_wrong_alg_fail():
    ed = _ed25519()
    signed = ed.sign_ed25519(_example_packet(), TEST1_SECRET)

    # TEST 2 is the other RFC test-vector key, not TEST 1.
    assert ed.verify_ed25519(signed, TEST2_PUBLIC) is False

    for alg in ("hmac-sha256", "Ed25519", "ED25519", "", None, 1):
        other = copy.deepcopy(signed)
        other["signature"]["alg"] = alg
        assert ed.verify_ed25519(other, TEST1_PUBLIC) is False


def test_bad_signature_value_never_raises():
    ed = _ed25519()
    signed = ed.sign_ed25519(_example_packet(), TEST1_SECRET)
    good = signed["signature"]["value"]
    bad_values = [
        None,
        1,
        1.5,
        True,
        [],
        {},
        "",
        good[:-1],
        good + "0",
        "not-hex" + "0" * 121,
        " " * 128,
        good.upper().replace("A", "a") + "  ",  # too long after whitespace
    ]
    for value in bad_values:
        other = copy.deepcopy(signed)
        if value is None:
            del other["signature"]["value"]
        else:
            other["signature"]["value"] = value
        assert ed.verify_ed25519(other, TEST1_PUBLIC) is False

    # Missing / non-dict signature, and bad public keys.
    for signature in (None, "deadbeef", [], 0):
        other = copy.deepcopy(signed)
        other["signature"] = signature
        assert ed.verify_ed25519(other, TEST1_PUBLIC) is False
        del other["signature"]
        assert ed.verify_ed25519(other, TEST1_PUBLIC) is False
    for key in (None, "", "00", "zz" * 32, "00" * 31, TEST1_PUBLIC + "00"):
        assert ed.verify_ed25519(signed, key) is False


def test_verify_ed25519_any_accepts_one_key_or_many():
    ed = _ed25519()
    signed = ed.sign_ed25519(_example_packet(), TEST1_SECRET)

    # A bare hex string is one key, never 64 one-character keys.
    assert ed.verify_ed25519_any(signed, TEST1_PUBLIC) is True
    assert ed.verify_ed25519_any(signed, [TEST1_PUBLIC]) is True
    assert ed.verify_ed25519_any(signed, (TEST2_PUBLIC, TEST1_PUBLIC)) is True
    assert ed.verify_ed25519_any(signed, {TEST2_PUBLIC}) is False
    assert ed.verify_ed25519_any(signed, []) is False
    assert ed.verify_ed25519_any(signed, [None, 0, TEST2_PUBLIC]) is False


def test_bad_private_key_raises_value_error():
    ed = _ed25519()
    packet = _example_packet()
    for key in (None, "", "00", "zz" * 32, TEST1_SECRET[:-1], TEST1_SECRET + "00", 5):
        with pytest.raises(ValueError):
            ed.sign_ed25519(packet, key)


def test_uppercase_private_key_is_accepted():
    ed = _ed25519()
    signed = ed.sign_ed25519(_example_packet(), TEST1_SECRET.upper())
    assert ed.verify_ed25519(signed, TEST1_PUBLIC) is True


# ---------------------------------------------------------------------------
# Integral floats: dual-digest verify, same rule as HMAC
# ---------------------------------------------------------------------------


def _packet_with_repro(n=3600, seed=3600):
    packet = _example_packet()
    packet["content"]["repro"] = {"n": n, "seed": seed}
    return packet


def test_integral_float_verifies_and_caller_object_is_not_mutated():
    ed = _ed25519()
    signed = ed.sign_ed25519(_packet_with_repro(), TEST1_SECRET)

    # Sign side signs the original body: canonical bytes keep the integer.
    text = canonical(_body(signed)).decode()
    assert '"n":3600' in text
    assert '"seed":3600' in text
    assert "3600.0" not in text
    assert signed["content"]["repro"] == {"n": 3600, "seed": 3600}

    received = copy.deepcopy(signed)
    received["content"]["repro"]["n"] = 3600.0
    received["content"]["repro"]["seed"] = 3600.0
    assert ed.verify_ed25519(received, TEST1_PUBLIC) is True
    # The caller's copy stays the float: the normalize step works on a copy.
    assert received["content"]["repro"]["n"] == 3600.0
    assert isinstance(received["content"]["repro"]["n"], float)
    assert isinstance(received["content"]["repro"]["seed"], float)
    # And the original signed packet still verifies.
    assert ed.verify_ed25519(signed, TEST1_PUBLIC) is True


def test_signed_as_float_verifies_raw_form():
    ed = _ed25519()
    signed = ed.sign_ed25519(_packet_with_repro(n=3600.0, seed=3600.0), TEST1_SECRET)
    assert '"n":3600.0' in canonical(_body(signed)).decode()
    assert ed.verify_ed25519(signed, TEST1_PUBLIC) is True


def test_non_integral_float_does_not_verify_against_integer_signature():
    ed = _ed25519()
    signed = ed.sign_ed25519(_packet_with_repro(), TEST1_SECRET)
    received = copy.deepcopy(signed)
    received["content"]["repro"]["n"] = 3600.5
    received["content"]["repro"]["seed"] = 3600.5
    assert ed.verify_ed25519(received, TEST1_PUBLIC) is False
    rejected = check_incoming(received, ed25519_keys=[TEST1_PUBLIC])
    assert rejected is not None
    assert rejected["reason"] == REASON


def test_booleans_are_not_normalized_to_integers():
    ed = _ed25519()
    for value, swapped in ((True, 1), (False, 0)):
        signed = ed.sign_ed25519({"id": "pkt-bool", "flag": value}, TEST1_SECRET)
        assert ed.verify_ed25519(signed, TEST1_PUBLIC) is True
        received = copy.deepcopy(signed)
        received["flag"] = swapped
        assert ed.verify_ed25519(received, TEST1_PUBLIC) is False

    signed = ed.sign_ed25519({"id": "pkt-int-one", "flag": 1}, TEST1_SECRET)
    assert ed.verify_ed25519(signed, TEST1_PUBLIC) is True
    received = copy.deepcopy(signed)
    received["flag"] = True
    assert ed.verify_ed25519(received, TEST1_PUBLIC) is False


def test_nested_arrays_and_objects_are_normalized():
    ed = _ed25519()
    signed = ed.sign_ed25519({"id": "p", "vals": [3600, {"n": 3600}]}, TEST1_SECRET)
    assert '"vals":[3600,{"n":3600}]' in canonical(_body(signed)).decode()
    received = copy.deepcopy(signed)
    received["vals"] = [3600.0, {"n": 3600.0}]
    assert ed.verify_ed25519(received, TEST1_PUBLIC) is True
    assert isinstance(received["vals"][0], float)


# ---------------------------------------------------------------------------
# check_incoming dispatch (HMAC stays the default)
# ---------------------------------------------------------------------------


def test_hmac_only_receiver_rejects_ed25519_packet():
    ed = _ed25519()
    signed = ed.sign_ed25519(_example_packet(), TEST1_SECRET)
    rejected = check_incoming(signed, sign_key=HMAC_KEY)
    assert rejected is not None
    assert rejected["status"] == "rejected"
    assert rejected["reason"] == REASON
    assert rejected["packet_ref"] == signed["id"]
    # The positional HMAC calling convention is unchanged.
    assert check_incoming(sign_message(_example_packet(), HMAC_KEY), HMAC_KEY) is None


def test_ed25519_only_receiver_accepts_ed25519_and_rejects_hmac_packet():
    ed = _ed25519()
    signed = ed.sign_ed25519(_example_packet(), TEST1_SECRET)
    assert check_incoming(signed, ed25519_keys=TEST1_PUBLIC) is None
    assert check_incoming(signed, ed25519_keys=[TEST1_PUBLIC]) is None
    assert check_incoming(signed, ed25519_keys={TEST1_PUBLIC}) is None
    assert check_incoming(signed, ed25519_keys=(TEST2_PUBLIC, TEST1_PUBLIC)) is None

    hmac_signed = sign_message(_example_packet(), HMAC_KEY)
    rejected = check_incoming(hmac_signed, ed25519_keys=TEST1_PUBLIC)
    assert rejected is not None
    assert rejected["reason"] == REASON


def test_both_keys_dispatch_on_the_signature_alg():
    ed = _ed25519()
    ed_signed = ed.sign_ed25519(_example_packet(), TEST1_SECRET)
    hmac_signed = sign_message(_example_packet(), HMAC_KEY)

    assert check_incoming(ed_signed, sign_key=HMAC_KEY, ed25519_keys=TEST1_PUBLIC) is None
    assert check_incoming(hmac_signed, sign_key=HMAC_KEY, ed25519_keys=TEST1_PUBLIC) is None
    # An HMAC packet is never verified with the Ed25519 keys...
    assert check_incoming(hmac_signed, sign_key=HMAC_KEY, ed25519_keys=TEST2_PUBLIC) is None
    # ...and an Ed25519 packet is never verified with the HMAC key.
    assert check_incoming(ed_signed, sign_key=HMAC_KEY, ed25519_keys=TEST2_PUBLIC) is not None
    assert check_incoming(ed_signed, sign_key="other-key", ed25519_keys=TEST2_PUBLIC) is not None

    for other_alg in ("ed25519-ish", "hmac", ""):
        other = copy.deepcopy(ed_signed)
        other["signature"]["alg"] = other_alg
        rejected = check_incoming(other, sign_key=HMAC_KEY, ed25519_keys=TEST1_PUBLIC)
        assert rejected is not None
        assert rejected["reason"] == REASON
    missing = copy.deepcopy(ed_signed)
    del missing["signature"]
    rejected = check_incoming(missing, sign_key=HMAC_KEY, ed25519_keys=TEST1_PUBLIC)
    assert rejected is not None
    assert rejected["reason"] == REASON


def test_no_keys_leaves_the_signature_unchecked():
    ed = _ed25519()
    signed = ed.sign_ed25519(_example_packet(), TEST1_SECRET)
    broken = copy.deepcopy(signed)
    broken["signature"]["value"] = "00" * 64
    assert check_incoming(broken) is None
    assert check_incoming(broken, ed25519_keys=None) is None


def test_ed25519_keys_is_keyword_only():
    ed = _ed25519()
    signed = ed.sign_ed25519(_example_packet(), TEST1_SECRET)
    with pytest.raises(TypeError):
        check_incoming(signed, None, None, None, None, [TEST2_PUBLIC])
    # The five existing positional arguments still work.
    assert check_incoming(signed, HMAC_KEY, 300, set(), threading.Lock()) is not None


# ---------------------------------------------------------------------------
# Published example
# ---------------------------------------------------------------------------


def test_published_example_verifies_with_test1_public_key():
    ed = _ed25519()
    instance = json.loads(EXAMPLE_ED25519.read_text())
    assert instance["signature"]["alg"] == "ed25519"
    value = instance["signature"]["value"]
    assert len(value) == 128
    assert value == value.lower()
    # The secret key is never committed in the example file.
    assert TEST1_SECRET not in EXAMPLE_ED25519.read_text()
    assert ed.verify_ed25519(instance, TEST1_PUBLIC) is True
    assert ed.verify_ed25519(instance, TEST2_PUBLIC) is False
    assert check_incoming(instance, ed25519_keys=TEST1_PUBLIC) is None
    # The signature is over the canonical body of the original packet.
    assert ed.sign_raw(canonical(_body(instance)), TEST1_SECRET) == value


def test_published_example_schema_validates_as_an_experience_packet():
    pytest.importorskip("jsonschema")
    from referencing import Registry, Resource

    from ai_oriented_a2a import validate

    resources = []
    for path in (REPO / "schema").glob("*.schema.json"):
        contents = json.loads(path.read_text())
        resource = Resource.from_contents(contents)
        resources.append((path.name, resource))
        if contents.get("$id"):
            resources.append((contents["$id"], resource))
    registry = Registry().with_resources(resources)

    from jsonschema import Draft202012Validator

    schema = json.loads((REPO / "schema" / "experience-packet.schema.json").read_text())
    instance = json.loads(EXAMPLE_ED25519.read_text())
    Draft202012Validator(schema, registry=registry).validate(instance)
    validate(instance, "experience-packet")


# ---------------------------------------------------------------------------
# Transport: request signing and reply signing
# ---------------------------------------------------------------------------


def _absorb(msg):
    return {
        "packet_ref": msg.get("id", "unknown"),
        "status": "absorbed",
        "effect_summary": {"note": "stored as hint"},
    }


@pytest.fixture
def server_url():
    transport = pytest.importorskip("ai_oriented_a2a.transport")
    servers = []

    def _start(on_message=_absorb, **kwargs):
        server = transport.make_server(on_message, **kwargs)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        servers.append(server)
        return f"http://127.0.0.1:{server.server_address[1]}"

    yield _start
    for server in servers:
        server.shutdown()
        server.server_close()


def _raw_post(url, message):
    data = json.dumps(message).encode("utf-8")
    request = urllib.request.Request(
        url + "/a2a/message",
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, json.loads(response.read().decode())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode())


def test_transport_roundtrip_with_ed25519(server_url):
    ed = _ed25519()
    transport = pytest.importorskip("ai_oriented_a2a.transport")

    url = server_url(ed25519_keys=TEST1_PUBLIC)
    reply = transport.send_message(
        url, _example_packet(), ed25519_private_key=TEST1_SECRET
    )
    assert reply["status"] == "absorbed"
    assert reply["packet_ref"] == _example_packet()["id"]

    # A list of trusted keys works the same way.
    url = server_url(ed25519_keys=(TEST2_PUBLIC, TEST1_PUBLIC))
    reply = transport.send_message(url, _example_packet(), ed25519_private_key=TEST1_SECRET)
    assert reply["status"] == "absorbed"


def test_transport_rejects_wrong_ed25519_key_with_http_200(server_url):
    pytest.importorskip("nacl")
    transport = pytest.importorskip("ai_oriented_a2a.transport")
    ed = _ed25519()

    url = server_url(ed25519_keys=TEST2_PUBLIC)
    signed = ed.sign_ed25519(_example_packet(), TEST1_SECRET)
    status, body = _raw_post(url, signed)
    assert status == 200
    assert body["status"] == "rejected"
    assert body["reason"] == REASON

    reply = transport.send_message(url, _example_packet(), ed25519_private_key=TEST1_SECRET)
    assert reply["status"] == "rejected"
    assert reply["reason"] == REASON


def test_transport_hmac_only_server_rejects_ed25519_request(server_url):
    ed = _ed25519()
    transport = pytest.importorskip("ai_oriented_a2a.transport")

    url = server_url(sign_key=HMAC_KEY)
    reply = transport.send_message(url, _example_packet(), ed25519_private_key=TEST1_SECRET)
    assert reply["status"] == "rejected"
    assert reply["reason"] == REASON

    # HMAC request signing is unchanged, and so is HMAC reply signing.
    reply = transport.send_message(url, _example_packet(), sign_key=HMAC_KEY)
    assert reply["status"] == "absorbed"
    assert verify_message(reply, HMAC_KEY) is True


def test_transport_signs_replies_with_ed25519_when_hmac_is_unset(server_url):
    ed = _ed25519()
    transport = pytest.importorskip("ai_oriented_a2a.transport")

    url = server_url(ed25519_keys=TEST1_PUBLIC, ed25519_private_key=TEST1_SECRET)
    status, body = _raw_post(url, ed.sign_ed25519(_example_packet(), TEST1_SECRET))
    assert status == 200
    assert body["status"] == "absorbed"
    assert body["signature"]["alg"] == "ed25519"
    assert ed.verify_ed25519(body, TEST1_PUBLIC) is True
    assert transport.send_message(
        url, _example_packet(), ed25519_private_key=TEST1_SECRET
    )["status"] == "absorbed"


def test_send_message_refuses_two_signing_modes(server_url):
    _ed25519()
    transport = pytest.importorskip("ai_oriented_a2a.transport")

    url = server_url()
    with pytest.raises(ValueError):
        transport.send_message(
            url, _example_packet(), sign_key=HMAC_KEY, ed25519_private_key=TEST1_SECRET
        )


def test_make_handler_assigns_the_ed25519_attributes():
    _ed25519()
    transport = pytest.importorskip("ai_oriented_a2a.transport")

    handler = transport.make_handler(
        _absorb, ed25519_keys=[TEST1_PUBLIC], ed25519_private_key=TEST1_SECRET
    )
    assert handler.ed25519_keys == [TEST1_PUBLIC]
    assert handler.ed25519_private_key == TEST1_SECRET
    assert handler.sign_key is None
    # The defaults stay HMAC-or-nothing, exactly as before.
    assert transport.A2ARequestHandler.ed25519_keys is None
    assert transport.A2ARequestHandler.ed25519_private_key is None
    plain = transport.make_handler(_absorb)
    assert plain.ed25519_keys is None and plain.ed25519_private_key is None
