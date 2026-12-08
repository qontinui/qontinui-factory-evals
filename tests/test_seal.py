"""SEAL.md's pinned parameters are self-consistent and verify against recorded vectors.

Everything here uses the standard library only. The BLS signature check of the
drand round is Phase 11's (SEAL.md section 3); the NIST RSA check is done here.
"""

import base64
import datetime
import hashlib
import json
import math
import re
import struct
import tomllib
import uuid
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SEAL = ROOT / "SEAL.md"
THRESHOLDS = ROOT / "THRESHOLDS.toml"

HEX40 = re.compile(r"^[0-9a-f]{40}$")
# DigestInfo prefix for SHA-512 (RFC 8017 section 9.2, note 1).
SHA512_DIGEST_INFO = bytes.fromhex("3051300d060960864801650304020305000440")
OID_COMMON_NAME = bytes.fromhex("550403")
OID_ORGANIZATION = bytes.fromhex("55040a")


def seal_parameters(text: str) -> dict:
    marker = "<!-- seal-parameters -->\n```toml\n"
    start = text.index(marker) + len(marker)
    end = text.index("\n```\n", start)
    return tomllib.loads(text[start:end])


@pytest.fixture(scope="module")
def seal_text() -> str:
    return SEAL.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def params(seal_text) -> dict:
    return seal_parameters(seal_text)


# --- drand ------------------------------------------------------------------


def chain_hash(period: int, genesis: int, public_key: bytes, group_hash: bytes) -> str:
    data = struct.pack(">I", period) + struct.pack(">q", genesis) + public_key + group_hash
    return hashlib.sha256(data).hexdigest()


def round_time(r: int, genesis: int, period: int) -> int:
    return genesis + (r - 1) * period


def round_at_or_after(t: int, genesis: int, period: int) -> int:
    return max(1, math.ceil((t - genesis) / period) + 1)


def seed_input(beacon: bytes, arms: list[str], registration_id: str) -> bytes:
    """SEAL.md section 5: a drand signature (96 bytes) or a NIST outputValue (64 bytes)."""
    if len(beacon) not in (96, 64):
        raise ValueError("the beacon is a 96-byte drand signature or a 64-byte NIST outputValue")
    # One entry per arm the run executes: duplicates are kept, never folded into a set.
    ordered = sorted(arm.lower() for arm in arms)
    if not all(HEX40.match(arm) for arm in ordered):
        raise ValueError("an arm must be a 40-hex git commit")
    return beacon + b"".join(bytes.fromhex(arm) for arm in ordered) + uuid.UUID(registration_id).bytes


def derive_seed(beacon: bytes, arms: list[str], registration_id: str) -> str:
    return hashlib.sha256(seed_input(beacon, arms, registration_id)).hexdigest()


def drand_vector(params: dict) -> dict:
    return json.loads((ROOT / params["vectors"]["drand_round_file"]).read_text(encoding="utf-8"))


def test_the_chain_hash_recomputes_from_the_pinned_values(params):
    d = params["drand"]
    public_key = bytes.fromhex(d["group_public_key"])
    group_hash = bytes.fromhex(d["group_hash"])
    assert len(public_key) == 48 and len(group_hash) == 32
    assert chain_hash(d["period_seconds"], d["genesis_time"], public_key, group_hash) == d["chain_hash"]


def test_a_changed_parameter_breaks_the_chain_hash(params):
    d = params["drand"]
    public_key = bytes.fromhex(d["group_public_key"])
    group_hash = bytes.fromhex(d["group_hash"])
    assert chain_hash(3, d["genesis_time"], public_key, group_hash) != d["chain_hash"]


def test_the_pinned_chain_is_the_default_chained_beacon(params):
    d = params["drand"]
    assert d["beacon_id"] == "default"
    assert d["scheme_id"] == "pedersen-bls-chained"
    assert d["signature_dst"] == "BLS_SIG_BLS12381G2_XMD:SHA-256_SSWU_RO_NUL_"
    assert d["round_delay_seconds"] == 86400
    assert d["mirrors"] and all(m.startswith("https://") for m in d["mirrors"])
    assert "{chain_hash}" in d["round_path"] and "{round}" in d["round_path"]


def test_the_round_choice_example_in_the_text(params, seal_text):
    d = params["drand"]
    created = int(datetime.datetime(2026, 12, 8, 0, 21, 24, tzinfo=datetime.timezone.utc).timestamp())
    assert created == 1796689284
    r = round_at_or_after(created + d["round_delay_seconds"], d["genesis_time"], d["period_seconds"])
    published = round_time(r, d["genesis_time"], d["period_seconds"])
    stamp = datetime.datetime.fromtimestamp(published, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    assert f"takes round {r}, published at {stamp}." in seal_text
    assert published >= created + d["round_delay_seconds"]
    assert round_time(r - 1, d["genesis_time"], d["period_seconds"]) < created + d["round_delay_seconds"]


def test_a_named_round_from_now_plus_the_margin_is_never_too_early(params):
    # SEAL.md section 3: coord stamps created_at after the body is written, so
    # a session names the round for now + 10 minutes. Whenever the post lands
    # within those 10 minutes, the named round is at or after the earliest one.
    d = params["drand"]
    delay, genesis, period = d["round_delay_seconds"], d["genesis_time"], d["period_seconds"]
    written = 1796689284
    named = round_at_or_after(written + 600 + delay, genesis, period)
    for lag in range(0, 601, 7):
        earliest = round_at_or_after(written + lag + delay, genesis, period)
        assert named >= earliest
    # A post that lands later than the margin can make the named round too early.
    late = round_at_or_after(written + 600 + period + delay, genesis, period)
    assert named < late


def first_cutoff_after(t: int, anchor: int, interval: int) -> int:
    """SEAL.md section 2, step 3a: the first scheduled pool cutoff strictly after t."""
    return anchor + ((t - anchor) // interval + 1) * interval


def test_the_pool_cutoffs_fall_on_monday_midnight_utc(params):
    r = params["run"]
    anchor, interval = r["pool_cutoff_anchor"], r["pool_cutoff_interval_seconds"]
    assert interval == 7 * 86400
    start = datetime.datetime.fromtimestamp(anchor, datetime.timezone.utc)
    assert (start.weekday(), start.hour, start.minute, start.second) == (0, 0, 0, 0)
    cutoff = first_cutoff_after(1796689284, anchor, interval)  # 2026-12-08T00:21:24Z
    stamp = datetime.datetime.fromtimestamp(cutoff, datetime.timezone.utc)
    assert stamp.isoformat() == "2026-12-14T00:00:00+00:00"


def test_no_session_chooses_the_pool_cutoff(params):
    # A freeze at any second has one first cutoff, strictly after it and at
    # most a week later; a freeze exactly on a cutoff takes the next one.
    r = params["run"]
    anchor, interval = r["pool_cutoff_anchor"], r["pool_cutoff_interval_seconds"]
    for freeze in (1796689284, anchor + 52 * interval, anchor + 52 * interval - 1, anchor + 52 * interval + 1):
        cutoff = first_cutoff_after(freeze, anchor, interval)
        assert freeze < cutoff <= freeze + interval
        assert (cutoff - anchor) % interval == 0
    # Any window of whole weeks after a freeze holds one cutoff per week, so the
    # eligible-pool wait of DEFINITIONS.md section 8 sees a fixed number of them.
    freeze = 1796689284
    weeks = 6
    inside = [c for c in range(anchor, freeze + weeks * interval + 1, interval) if freeze < c <= freeze + weeks * interval]
    assert len(inside) == weeks


def test_a_drand_seed_input_never_has_a_nist_seed_input_length(params, seal_text):
    # SEAL.md section 5: 112 + 20n bytes under drand, 80 + 20m under NIST, so
    # the two sources cannot produce one input, whatever the arm counts.
    assert "`96 + 20n + 16 = 112 + 20n`" in seal_text
    assert "`64 + 20m + 16 = 80 + 20m`" in seal_text
    v = params["vectors"]
    registration = v["seed_example_registration_id"]
    arm = v["seed_example_arms"][0]
    drand = {len(seed_input(bytes(96), [arm] * n, registration)) for n in range(0, 41)}
    nist = {len(seed_input(bytes(64), [arm] * m, registration)) for m in range(0, 41)}
    assert drand == {112 + 20 * n for n in range(0, 41)}
    assert nist == {80 + 20 * m for m in range(0, 41)}
    assert {size % 20 for size in drand} == {12} and {size % 20 for size in nist} == {0}
    assert drand.isdisjoint(nist)


def test_a_round_on_an_exact_round_time_is_that_round(params):
    d = params["drand"]
    t = round_time(100, d["genesis_time"], d["period_seconds"])
    assert round_at_or_after(t, d["genesis_time"], d["period_seconds"]) == 100
    assert round_at_or_after(t + 1, d["genesis_time"], d["period_seconds"]) == 101


def test_the_vector_files_match_their_pins(params):
    v = params["vectors"]
    for file_key, digest_key in (
        ("drand_round_file", "drand_round_file_sha256"),
        ("nist_pulse_file", "nist_pulse_file_sha256"),
    ):
        assert hashlib.sha256((ROOT / v[file_key]).read_bytes()).hexdigest() == v[digest_key]
    cert = ROOT / params["nist"]["certificate_file"]
    assert hashlib.sha256(cert.read_bytes()).hexdigest() == v["nist_certificate_file_sha256"]


def test_the_recorded_round_is_well_formed(params):
    d = params["drand"]
    vec = drand_vector(params)
    signature = bytes.fromhex(vec["signature"])
    previous = bytes.fromhex(vec["previous_signature"])
    assert len(signature) == 96 and len(previous) == 96
    assert hashlib.sha256(signature).hexdigest() == vec["randomness"]
    published = round_time(vec["round"], d["genesis_time"], d["period_seconds"])
    assert published == 1796688930  # 2026-12-08T00:15:30Z


def test_the_seed_example(params):
    v = params["vectors"]
    signature = bytes.fromhex(drand_vector(params)["signature"])
    seed = derive_seed(signature, v["seed_example_arms"], v["seed_example_registration_id"])
    assert seed == v["seed_example_expected"]


def test_the_seed_ignores_arm_order_and_binds_every_input(params):
    v = params["vectors"]
    signature = bytes.fromhex(drand_vector(params)["signature"])
    arms = v["seed_example_arms"]
    registration = v["seed_example_registration_id"]
    expected = v["seed_example_expected"]
    assert derive_seed(signature, list(reversed(arms)), registration) == expected
    assert derive_seed(signature, [a.upper() for a in arms], registration) == expected
    assert derive_seed(signature, arms, "00000000-0000-4000-8000-000000000002") != expected
    assert derive_seed(signature, arms[:1], registration) != expected
    flipped = bytes([signature[0] ^ 1]) + signature[1:]
    assert derive_seed(flipped, arms, registration) != expected
    with pytest.raises(ValueError):
        derive_seed(signature, ["abc"], registration)
    with pytest.raises(ValueError):
        derive_seed(signature[:95], arms, registration)


def test_a_noise_copy_changes_the_seed(params):
    # The calibration executes g0 three times; its arm list repeats g0's commit.
    v = params["vectors"]
    signature = bytes.fromhex(drand_vector(params)["signature"])
    arms = v["seed_example_arms"]
    registration = v["seed_example_registration_id"]
    assert derive_seed(signature, arms + arms[:1], registration) != v["seed_example_expected"]
    assert derive_seed(signature, [arms[0]] * 3, registration) != derive_seed(signature, [arms[0]], registration)


def test_a_registration_with_no_arms_has_a_seed(params):
    v = params["vectors"]
    signature = bytes.fromhex(drand_vector(params)["signature"])
    seed = derive_seed(signature, [], v["seed_example_registration_id"])
    assert seed == hashlib.sha256(signature + uuid.UUID(v["seed_example_registration_id"]).bytes).hexdigest()


# --- NIST -------------------------------------------------------------------


def der_read(data: bytes, pos: int) -> tuple[int, bytes, int]:
    tag = data[pos]
    length = data[pos + 1]
    pos += 2
    if length & 0x80:
        count = length & 0x7F
        length = int.from_bytes(data[pos : pos + count], "big")
        pos += count
    return tag, data[pos : pos + length], pos + length


def der_children(value: bytes) -> list[tuple[int, bytes]]:
    children, pos = [], 0
    while pos < len(value):
        tag, content, pos = der_read(value, pos)
        children.append((tag, content))
    return children


def certificate_der(path: Path) -> bytes:
    lines = path.read_text(encoding="ascii").strip().splitlines()
    assert lines[0] == "-----BEGIN CERTIFICATE-----" and lines[-1] == "-----END CERTIFICATE-----"
    return base64.b64decode("".join(lines[1:-1]), validate=True)


def tbs_fields(der: bytes) -> list[tuple[int, bytes]]:
    tag, certificate, _ = der_read(der, 0)
    assert tag == 0x30
    tbs_tag, tbs = der_children(certificate)[0]
    assert tbs_tag == 0x30
    fields = der_children(tbs)
    assert fields[0][0] == 0xA0, "a v3 certificate starts with its explicit version"
    return fields


def rsa_public_key(der: bytes) -> tuple[int, int]:
    spki_tag, spki = tbs_fields(der)[6]
    assert spki_tag == 0x30
    _, bit_string = der_children(spki)[1]
    assert bit_string[0] == 0, "no unused bits"
    _, rsa_key, _ = der_read(bit_string[1:], 0)
    (_, modulus), (_, exponent) = der_children(rsa_key)
    return int.from_bytes(modulus, "big"), int.from_bytes(exponent, "big")


def subject_attribute(der: bytes, oid: bytes) -> str:
    _, subject = tbs_fields(der)[5]
    for _, rdn in der_children(subject):
        for _, attribute in der_children(rdn):
            (oid_tag, oid_value), (_, value) = der_children(attribute)
            if oid_tag == 0x06 and oid_value == oid:
                return value.decode("utf-8")
    raise KeyError(oid.hex())


def not_after(der: bytes) -> datetime.datetime:
    _, validity = tbs_fields(der)[4]
    tag, value = der_children(validity)[1]
    fmt = "%y%m%d%H%M%SZ" if tag == 0x17 else "%Y%m%d%H%M%SZ"
    return datetime.datetime.strptime(value.decode("ascii"), fmt).replace(tzinfo=datetime.timezone.utc)


def length_prefixed(data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + data


def nist_serialize(pulse: dict) -> bytes:
    out = length_prefixed(pulse["uri"].encode("utf-8"))
    out += length_prefixed(pulse["version"].encode("utf-8"))
    out += struct.pack(">I", pulse["cipherSuite"]) + struct.pack(">I", pulse["period"])
    out += length_prefixed(bytes.fromhex(pulse["certificateId"]))
    out += struct.pack(">Q", pulse["chainIndex"]) + struct.pack(">Q", pulse["pulseIndex"])
    out += length_prefixed(pulse["timeStamp"].encode("utf-8"))
    out += length_prefixed(bytes.fromhex(pulse["localRandomValue"]))
    external = pulse["external"]
    out += length_prefixed(bytes.fromhex(external["sourceId"]))
    out += struct.pack(">I", external["statusCode"])
    out += length_prefixed(bytes.fromhex(external["value"]))
    for item in pulse["listValues"]:
        out += length_prefixed(bytes.fromhex(item["value"]))
    out += length_prefixed(bytes.fromhex(pulse["precommitmentValue"]))
    out += struct.pack(">I", pulse["statusCode"])
    return out


def rsa_pkcs1v15_sha512_verifies(message: bytes, signature: bytes, modulus: int, exponent: int) -> bool:
    size = (modulus.bit_length() + 7) // 8
    if len(signature) != size:
        return False
    encoded = pow(int.from_bytes(signature, "big"), exponent, modulus).to_bytes(size, "big")
    tail = SHA512_DIGEST_INFO + hashlib.sha512(message).digest()
    expected = b"\x00\x01" + b"\xff" * (size - 3 - len(tail)) + b"\x00" + tail
    return encoded == expected


@pytest.fixture(scope="module")
def pulse(params) -> dict:
    return json.loads((ROOT / params["vectors"]["nist_pulse_file"]).read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def cert_der(params) -> bytes:
    return certificate_der(ROOT / params["nist"]["certificate_file"])


def test_the_certificate_id_is_the_sha512_of_its_der(params, cert_der):
    n = params["nist"]
    assert hashlib.sha512(cert_der).hexdigest() == n["certificate_id"]
    assert hashlib.sha256(cert_der).hexdigest() == n["certificate_sha256_fingerprint"]


def test_the_certificate_subject_and_expiry(params, cert_der):
    n = params["nist"]
    assert subject_attribute(cert_der, OID_COMMON_NAME) == n["certificate_subject_cn"]
    assert subject_attribute(cert_der, OID_ORGANIZATION) == n["certificate_subject_o"]
    pinned = datetime.datetime.strptime(n["certificate_not_after"], "%Y-%m-%dT%H:%M:%SZ").replace(
        tzinfo=datetime.timezone.utc
    )
    assert not_after(cert_der) == pinned


def test_the_recorded_pulse_belongs_to_the_pinned_chain(params, pulse):
    n = params["nist"]
    assert pulse["certificateId"] == n["certificate_id"]
    assert pulse["chainIndex"] == n["chain_index"]
    assert pulse["period"] == n["period_ms"]
    assert pulse["cipherSuite"] == n["cipher_suite"]
    assert pulse["uri"] == f"{n['base_url']}/chain/{n['chain_index']}/pulse/{pulse['pulseIndex']}"
    assert [item["type"] for item in pulse["listValues"]] == ["previous", "hour", "day", "month", "year"]
    assert n["fallback_wait_seconds"] == 86400


def test_the_settling_read_is_fixed_in_advance(params, seal_text):
    # SEAL.md section 4: a NIST-seeded run is provisional until the first
    # drand read in a window fixed by the round time, which opens after the
    # fallback could first be taken.
    n = params["nist"]
    assert n["settle_seconds"] > n["fallback_wait_seconds"] > 0
    assert 0 < n["settle_window_seconds"] <= n["settle_seconds"]
    assert "No read outside the window decides anything" in " ".join(seal_text.split())


def test_a_settled_run_has_time_to_run_again_before_its_closing_deadline(params):
    # SEAL.md section 4: a drand outage that recovers spends nothing, because a
    # NIST-seeded run whose round verifies at its settling read is run again on
    # the drand seed. That holds only if the run can then be run again and
    # closed before THRESHOLDS.toml's closing deadline voids it, so the
    # settling window closes at least two weeks before that deadline.
    n = params["nist"]
    close_weeks = tomllib.loads(THRESHOLDS.read_text(encoding="utf-8"))["replay"]["run_close_weeks"]
    settled = n["settle_seconds"] + n["settle_window_seconds"]
    assert settled + 14 * 86400 <= close_weeks * 7 * 86400


def test_the_role_weeks_and_windows_are_fixed_by_the_schedule(params):
    # DEFINITIONS.md section 8: every role's week starts on the lattice, g2's
    # twice as far from g0's as g1's, and a freeze's window opens after its
    # week ends and closes a week later, on a lattice point, so every pool
    # cutoff of a run falls after the windows of all its arms. The schedule
    # names g0's week at least a window's length ahead (SEAL.md section 2,
    # step 1).
    r, f = params["run"], params["freeze"]
    interval = r["pool_cutoff_interval_seconds"]
    assert set(f) == {
        "schedule_notice_seconds",
        "g1_offset_seconds",
        "g2_offset_seconds",
        "week_seconds",
        "window_open_seconds",
        "window_close_seconds",
    }
    assert f["week_seconds"] == interval
    assert f["g1_offset_seconds"] == 6 * interval and f["g2_offset_seconds"] == 2 * f["g1_offset_seconds"]
    assert 0 < f["window_open_seconds"] < f["window_close_seconds"] == interval
    assert f["schedule_notice_seconds"] >= f["window_close_seconds"]
    g0 = r["pool_cutoff_anchor"] + 2974 * interval  # 2027-01-04T00:00:00Z, a Monday
    for offset in (0, f["g1_offset_seconds"], f["g2_offset_seconds"]):
        week = g0 + offset
        close = week + f["week_seconds"] + f["window_close_seconds"]
        assert (week - r["pool_cutoff_anchor"]) % interval == 0
        assert first_cutoff_after(close, r["pool_cutoff_anchor"], interval) == close + interval


def instant_offset(signature: bytes, role: str, week_seconds: int) -> int:
    """SEAL.md [freeze]: a role's instant, as an offset into its week."""
    return int.from_bytes(hashlib.sha256(signature + role.encode("ascii")).digest()[:8], "big") % week_seconds


def test_the_instant_example(params):
    # The recorded drand round draws g0's offset as SEAL.md states it, the
    # offset lies inside the week, and the three roles draw independently.
    signature = bytes.fromhex(drand_vector(params)["signature"])
    week = params["freeze"]["week_seconds"]
    offsets = [instant_offset(signature, role, week) for role in ("g0", "g1", "g2")]
    assert offsets[0] == params["vectors"]["instant_example_offset_g0"]
    assert all(0 <= o < week for o in offsets) and len(set(offsets)) == 3


def test_the_nist_seed_example(params, pulse):
    v = params["vectors"]
    output = bytes.fromhex(pulse["outputValue"])
    assert len(output) == 64
    seed = derive_seed(output, v["seed_example_arms"], v["seed_example_registration_id"])
    assert seed == v["seed_example_nist_expected"]
    assert seed != v["seed_example_expected"]


def test_the_output_value_hashes_the_serialization_and_signature(pulse):
    expected = hashlib.sha512(nist_serialize(pulse) + bytes.fromhex(pulse["signatureValue"])).hexdigest()
    assert expected == pulse["outputValue"].lower()


def test_the_pulse_signature_verifies_under_the_pinned_certificate(pulse, cert_der):
    modulus, exponent = rsa_public_key(cert_der)
    assert modulus.bit_length() == 4096 and exponent == 65537
    signature = bytes.fromhex(pulse["signatureValue"])
    assert rsa_pkcs1v15_sha512_verifies(nist_serialize(pulse), signature, modulus, exponent)


def test_a_tampered_pulse_is_rejected(pulse, cert_der):
    modulus, exponent = rsa_public_key(cert_der)
    signature = bytes.fromhex(pulse["signatureValue"])
    tampered = dict(pulse)
    value = pulse["localRandomValue"]
    tampered["localRandomValue"] = ("0" if value[0] != "0" else "1") + value[1:]
    assert not rsa_pkcs1v15_sha512_verifies(nist_serialize(tampered), signature, modulus, exponent)
    flipped = bytes([signature[0] ^ 1]) + signature[1:]
    assert not rsa_pkcs1v15_sha512_verifies(nist_serialize(pulse), flipped, modulus, exponent)
