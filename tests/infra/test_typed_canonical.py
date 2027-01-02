# tests/infra/test_typed_canonical.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
import hashlib
import math
from pathlib import Path

import pytest

from core.infra.integrity import signing
from core.report.sealing import seal_payload
from core.shared.typed_canonical import TYPED_CANONICAL_MARKER, TypedCanonicalError, encode


def test_typed_canonical_and_signing_are_colocated_with_their_subsystems():
    root = Path(__file__).resolve().parents[2]

    assert (root / "core/shared/typed_canonical.py").is_file()
    assert (root / "core/infra/integrity/signing.py").is_file()
    assert not (root / "core/typed_canonical.py").exists()
    assert not (root / "core/infra/signing.py").exists()


@pytest.mark.parametrize(
    ("value", "expected_hex", "expected_sha256"),
    [
        (None, "63616c6c696d61636875733a74797065642d63616e6f6e6963616c3a7632006e303a", "ae7541c6a45c0c25a08532120330a519285aa09db5d2ffae68b57706110e08c8"),
        (True, "63616c6c696d61636875733a74797065642d63616e6f6e6963616c3a76320062313a31", "3a616b25f9993669039ec1728ed74eb7244905c85a7b3d29687ad7c624d11e81"),
        (-12, "63616c6c696d61636875733a74797065642d63616e6f6e6963616c3a76320069333a2d3132", "d090160c83cd68a35ea78c6a141e846d3e276c6cd24f6e8a7cbbe633bcc2110c"),
    ],
)
def test_typed_canonical_scalar_golden_vectors(value, expected_hex, expected_sha256):
    encoded = encode(value)
    assert encoded.hex() == expected_hex
    assert hashlib.sha256(encoded).hexdigest() == expected_sha256


def test_typed_canonical_nested_unicode_map_golden_vector_and_key_order():
    expected_hex = "63616c6c696d61636875733a74797065642d63616e6f6e6963616c3a7632006433363a6b313a6173343af09f98806b323aceb26c31363a73323ac3a964383a6b313a6169313a31"
    expected_sha256 = "ec67d94898be10152dc9be910e1d5be96d649bb22eeef11fbb20502f32bcb895"
    value = {"β": ["é", {"a": 1}], "a": "😀"}
    encoded = encode(value)

    assert encoded.hex() == expected_hex
    assert hashlib.sha256(encoded).hexdigest() == expected_sha256
    assert encoded == encode({"a": "😀", "β": ["é", {"a": 1}]})


def test_typed_canonical_distinguishes_list_tuple_and_negative_zero():
    assert hashlib.sha256(encode(["x", 1])).hexdigest() == "ac58545ac7eeac88085e055ef1a479c2272aa3e9b32031031ec1e7de22e5c3b2"
    assert hashlib.sha256(encode(("x", 1))).hexdigest() == "6a181a722c8efed0a826f0b3a2647092f8455188860b986770430823e082c154"
    assert encode(["x", 1]) != encode(("x", 1))
    assert encode(-0.0).hex() == "63616c6c696d61636875733a74797065642d63616e6f6e6963616c3a76320066383a8000000000000000"
    assert hashlib.sha256(encode(-0.0)).hexdigest() == "d23822b68275d471c6e278584613b96088d72451895947da48d8acbc91ad87e8"
    assert encode(-0.0) != encode(0.0)


@pytest.mark.parametrize("value", [b"raw", {"bad": {1}}, {1: "bad"}, math.nan, math.inf, "\ud800", object()])
def test_typed_canonical_rejects_unsupported_or_ambiguous_values(value):
    with pytest.raises(TypedCanonicalError):
        encode(value)


def test_signing_canonical_uses_the_typed_codec():
    fields = {"b": "x", "a": 1}
    assert signing.canonical(fields) == encode(fields)


def test_report_seal_payload_uses_the_typed_codec():
    payload = seal_payload({"b": "x", "a": 1}, "0" * 64)
    assert payload.startswith(TYPED_CANONICAL_MARKER)
