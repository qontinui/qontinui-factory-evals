"""The seal client (seal/): drand BLS verification, NIST fallback, seed, streams, schedule.

Phase 11's gate tests for the seal live here: the seed derived from the recorded
drand round equals SEAL.md's ``seed_example_expected``; the recorded round
6708597 verifies under BLS (py_ecc 8.0.0); the same signature presented for
round 6708598 is rejected by the pairing; a flipped bit and a wrong randomness
are rejected; another chain is refused. No test reads the network.
"""

import copy
import hashlib
import hmac
import json
import struct

import pytest

from seal import SealError, drand, nist, schedule, seed
from seal.params import ROOT, load_seal_params, load_thresholds, parse_seal_parameters

RECORDED_ROUND = 6708597


@pytest.fixture(scope="module")
def params() -> dict:
    return load_seal_params()


@pytest.fixture(scope="module")
def vector(params) -> dict:
    return json.loads((ROOT / params["vectors"]["drand_round_file"]).read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def pulse(params) -> dict:
    return json.loads((ROOT / params["vectors"]["nist_pulse_file"]).read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def cert_der(params) -> bytes:
    return nist.certificate_der(ROOT / params["nist"]["certificate_file"])


def reason(excinfo) -> str:
    return excinfo.value.reason


# --- params -----------------------------------------------------------------


def test_the_parameters_parse_as_tests_test_seal_parses_them(params):
    text = (ROOT / "SEAL.md").read_text(encoding="utf-8")
    assert parse_seal_parameters(text) == params
    assert set(params) == {"drand", "nist", "run", "freeze", "seed", "vectors"}
    assert load_thresholds()["replay"]["run_close_weeks"] == 4


def test_the_vector_files_still_match_their_pins(params):
    v = params["vectors"]
    assert hashlib.sha256((ROOT / v["drand_round_file"]).read_bytes()).hexdigest() == v["drand_round_file_sha256"]
    assert hashlib.sha256((ROOT / v["nist_pulse_file"]).read_bytes()).hexdigest() == v["nist_pulse_file_sha256"]


# --- drand: chain -------------------------------------------------------------


def test_the_pinned_chain_checks(params):
    drand.check_chain(params)
    drand.check_chain(params["drand"])  # the table alone is accepted too


def test_a_changed_pinned_value_is_refused(params):
    changed = copy.deepcopy(params)
    changed["drand"]["period_seconds"] = 3
    with pytest.raises(SealError) as excinfo:
        drand.check_chain(changed)
    assert reason(excinfo) == "chain_hash_mismatch"


def pinned_info(params) -> dict:
    d = params["drand"]
    return {
        "public_key": d["group_public_key"],
        "period": d["period_seconds"],
        "genesis_time": d["genesis_time"],
        "hash": d["chain_hash"],
        "groupHash": d["group_hash"],
        "schemeID": d["scheme_id"],
        "metadata": {"beaconID": d["beacon_id"]},
    }


def test_a_mirror_info_for_the_pinned_chain_is_accepted(params):
    info = pinned_info(params)
    seen = []

    def http_get(url):
        seen.append(url)
        return 200, json.dumps(info).encode()

    assert drand.fetch_info("https://api.drand.sh", params, http_get=http_get) == info
    assert seen == [f"https://api.drand.sh/{params['drand']['chain_hash']}/info"]


def test_another_chain_is_refused(params):
    # The quicknet chain: another chain "drand mainnet" serves (SEAL.md section 1).
    quicknet = {
        "public_key": "83cf0f2896adee7eb8b5f01fcad3912212c437e0073e911fb90022d3e760183c"
        "8c4b450b6a0a6c3ac6a5776a2d1064510d1fec758c921cc22b0e17e63aaf4bcb"
        "5ed66304de9cf809bd274ca73bab4af5a6e9c76a4bc09e76eae8991ef5ece45a",
        "period": 3,
        "genesis_time": 1692803367,
        "hash": "52db9ba70e0cc0f6eaf7803dd07447a1f5477735fd3f661792ba94600c84e971",
        "groupHash": "f477d5c89f21a17c863a7f937c6a6d15859414d2be09cd448d4279af331c5d3e",
        "schemeID": "bls-unchained-g1-rfc9380",
        "metadata": {"beaconID": "quicknet"},
    }
    with pytest.raises(SealError) as excinfo:
        drand.check_info(quicknet, params)
    assert reason(excinfo) == "chain_refused"
    # One pinned value replaced is enough to refuse, whichever it is.
    for key, value in (("period", 3), ("genesis_time", 1692803367), ("groupHash", "00" * 32), ("hash", quicknet["hash"])):
        info = pinned_info(params)
        info[key] = value
        with pytest.raises(SealError) as excinfo:
            drand.check_info(info, params)
        assert reason(excinfo) == "chain_refused"
    info = pinned_info(params)
    info["metadata"] = {"beaconID": "evmnet"}
    with pytest.raises(SealError):
        drand.check_info(info, params)


def test_every_round_url_is_under_the_pinned_chain_hash(params):
    url = drand.round_url("https://drand.cloudflare.com/", 42, params)
    assert url == f"https://drand.cloudflare.com/{params['drand']['chain_hash']}/public/42"
    with pytest.raises(SealError):
        drand.round_url("http://api.drand.sh", 42, params)


# --- drand: round arithmetic -------------------------------------------------


def test_round_arithmetic(params):
    assert drand.round_time(RECORDED_ROUND, params) == 1796688930  # 2026-12-08T00:15:30Z
    assert drand.round_at_or_after(1796688930, params) == RECORDED_ROUND
    assert drand.round_at_or_after(1796688931, params) == RECORDED_ROUND + 1
    assert drand.round_at_or_after(0, params) == 1
    # SEAL.md section 3's example: created 2026-12-08T00:21:24Z takes round 6711489.
    assert drand.earliest_round(1796689284, params) == 6711489
    assert drand.round_time(6711489, params) == 1796689284 + 86400 + 6
    with pytest.raises(SealError):
        drand.round_time(0, params)


def test_a_named_round_is_never_before_the_earliest_within_the_margin(params):
    written = 1796689284
    named = drand.named_round(written, params)
    for lag in range(0, 601, 7):
        assert named >= drand.earliest_round(written + lag, params)
    assert drand.named_round(written, params, margin=1200) >= named
    with pytest.raises(SealError) as excinfo:
        drand.named_round(written, params, margin=599)
    assert reason(excinfo) == "margin_too_small"


# --- drand: BLS verification ------------------------------------------------


def test_the_vector_carries_the_previous_signature(vector):
    assert len(bytes.fromhex(vector["previous_signature"])) == 96
    assert vector["round"] == RECORDED_ROUND


def test_the_recorded_round_verifies_under_bls(params, vector):
    drand.verify_round(vector, RECORDED_ROUND, params)


def test_the_same_signature_for_the_next_round_is_rejected_by_the_pairing(params, vector):
    # Presented as round 6708598: the round field agrees with the round asked
    # for, the randomness is SHA-256(signature) and the signature is a valid
    # G2 subgroup point, so only the pairing, over the other round's message,
    # can reject it.
    from py_ecc.bls.g2_primitives import signature_to_G2, subgroup_check

    presented = dict(vector, round=RECORDED_ROUND + 1)
    assert subgroup_check(signature_to_G2(bytes.fromhex(presented["signature"])))
    with pytest.raises(SealError) as excinfo:
        drand.verify_round(presented, RECORDED_ROUND + 1, params)
    assert reason(excinfo) == "signature_invalid"


def test_a_round_asked_for_another_number_is_refused(params, vector):
    with pytest.raises(SealError) as excinfo:
        drand.verify_round(vector, RECORDED_ROUND + 1, params)
    assert reason(excinfo) == "round_mismatch"


def test_a_flipped_signature_bit_is_rejected(params, vector):
    signature = bytearray(bytes.fromhex(vector["signature"]))
    signature[50] ^= 0x01
    flipped = dict(vector, signature=signature.hex(), randomness=hashlib.sha256(bytes(signature)).hexdigest())
    with pytest.raises(SealError) as excinfo:
        drand.verify_round(flipped, RECORDED_ROUND, params)
    # As SEAL.md section 3 records, this is refused before any pairing runs.
    assert reason(excinfo) in {"signature_malformed", "signature_invalid"}


def test_a_flipped_previous_signature_bit_is_rejected_by_the_pairing(params, vector):
    previous = bytearray(bytes.fromhex(vector["previous_signature"]))
    previous[0] ^= 0x01
    with pytest.raises(SealError) as excinfo:
        drand.verify_round(dict(vector, previous_signature=previous.hex()), RECORDED_ROUND, params)
    assert reason(excinfo) == "signature_invalid"


def test_a_wrong_randomness_is_rejected(params, vector):
    randomness = bytearray(bytes.fromhex(vector["randomness"]))
    randomness[-1] ^= 0x80
    with pytest.raises(SealError) as excinfo:
        drand.verify_round(dict(vector, randomness=randomness.hex()), RECORDED_ROUND, params)
    assert reason(excinfo) == "randomness_mismatch"


def test_a_malformed_round_is_rejected(params, vector):
    for broken in (
        {k: v for k, v in vector.items() if k != "previous_signature"},
        dict(vector, signature=vector["signature"][:-2]),
        dict(vector, randomness="zz" * 32),
    ):
        with pytest.raises(SealError) as excinfo:
            drand.verify_round(broken, RECORDED_ROUND, params)
        assert reason(excinfo) == "round_malformed"


def test_fetch_round_tries_mirrors_until_one_verifies(params, vector):
    chain = params["drand"]["chain_hash"]
    calls = []

    def http_get(url):
        calls.append(url)
        if url.startswith("https://api.drand.sh/"):
            return 500, b"down"
        if url.startswith("https://api2.drand.sh/"):
            raise TimeoutError("no answer")
        return 200, json.dumps(vector).encode()

    result = drand.fetch_round(RECORDED_ROUND, params, http_get=http_get)
    assert result.verified and result.mirror == "https://api3.drand.sh"
    assert result.signature == bytes.fromhex(vector["signature"])
    assert [a.reason for a in result.attempts] == ["http_500", "transport_error"]
    assert all(f"/{chain}/public/{RECORDED_ROUND}" in url for url in calls)
    assert len(calls) == 3


def test_fetch_round_all_asks_every_mirror_and_logs_each(params, vector):
    tampered = dict(vector, round=RECORDED_ROUND + 1)

    def http_get(url):
        if "cloudflare" in url:
            return 200, json.dumps(tampered).encode()
        if "api2" in url:
            return 200, b"<html>"
        return 200, json.dumps(vector).encode()

    results = drand.fetch_round_all(RECORDED_ROUND, params, http_get=http_get)
    assert [r.mirror for r in results] == params["drand"]["mirrors"]
    assert [r.verified for r in results] == [True, False, True, False]
    assert [r.reason for r in results] == [None, "not_json", None, "round_mismatch"]
    assert json.loads(json.dumps([r.log_entry() for r in results]))[1]["status"] == 200
    with pytest.raises(SealError):
        results[3].signature


def test_fetch_round_reports_when_no_mirror_verifies(params):
    result = drand.fetch_round(RECORDED_ROUND, params, http_get=lambda url: (404, b"{}"))
    assert not result.verified and result.reason == "http_404"
    assert len(result.attempts) == len(params["drand"]["mirrors"]) - 1


# --- seed -------------------------------------------------------------------


def test_the_seed_from_the_recorded_round_is_the_example(params, vector):
    v = params["vectors"]
    drand.verify_round(vector, RECORDED_ROUND, params)
    beacon = bytes.fromhex(vector["signature"])
    assert seed.derive_seed(beacon, v["seed_example_arms"], v["seed_example_registration_id"]) == v["seed_example_expected"]


def test_the_seed_from_the_recorded_pulse_is_the_nist_example(params, pulse, cert_der):
    v = params["vectors"]
    nist.verify_pulse(pulse, cert_der, params)
    beacon = nist.output_value(pulse)
    assert (
        seed.derive_seed(beacon, v["seed_example_arms"], v["seed_example_registration_id"])
        == v["seed_example_nist_expected"]
    )


def test_seed_input_layout(params, vector):
    v = params["vectors"]
    beacon = bytes.fromhex(vector["signature"])
    data = seed.seed_input(beacon, list(reversed(v["seed_example_arms"])), v["seed_example_registration_id"])
    assert len(data) == 112 + 20 * 2
    assert data[96:116] == bytes.fromhex("0123456789abcdef0123456789abcdef01234567")
    with pytest.raises(ValueError):
        seed.seed_input(beacon[:95], [], v["seed_example_registration_id"])


def test_the_instant_example(params, vector):
    signature = bytes.fromhex(vector["signature"])
    week = params["freeze"]["week_seconds"]
    assert seed.instant_offset(signature, "g0", week) == params["vectors"]["instant_example_offset_g0"]
    with pytest.raises(ValueError):
        seed.instant_offset(signature, "g3", week)


# --- streams ----------------------------------------------------------------

SEED = "2060f8b2af4529902928c6697e8421d015fea1a814f45cc49e29e38e22d86565"


def test_stream_bytes_are_hmac_blocks_in_counter_order():
    s = seed.stream(SEED, "task-sample")
    first = s.getrandbytes(40)
    key = bytes.fromhex(SEED)
    blocks = b"".join(
        hmac.new(key, b"task-sample\x00" + struct.pack(">Q", c), hashlib.sha256).digest() for c in (0, 1)
    )
    assert first == blocks[:40]
    assert s.getrandbytes(24) == blocks[40:64]
    # Golden values: they fail if the construction or the label changes.
    assert first[:16].hex() == "a829a057954471874c54bc79b495b2d8"
    assert seed.stream(SEED, "task-sample").sample(list(range(40)), 5) == [3, 6, 13, 15, 18]
    assert seed.stream(SEED, "replicates").randbelow(1000) == 739


def test_streams_are_deterministic_and_label_independent():
    a1 = seed.stream(SEED, "task-sample").getrandbytes(64)
    a2 = seed.stream(SEED.upper(), "task-sample").getrandbytes(64)
    b = seed.stream(SEED, "task-order").getrandbytes(64)
    c = seed.stream(SEED, seed.compare_label("g0", "g1"))
    d = seed.stream(SEED, "compare:g1:g0")
    assert a1 == a2
    assert len({a1, b, c.getrandbytes(64), d.getrandbytes(64)}) == 4
    other = "00" * 32
    assert seed.stream(other, "task-sample").getrandbytes(64) != a1
    # Draws on one stream do not move another.
    s, t = seed.stream(SEED, "regress"), seed.stream(SEED, "power")
    s.getrandbytes(1000)
    assert t.getrandbytes(16) == seed.stream(SEED, "power").getrandbytes(16)


def test_labels_are_fixed_constants():
    for label in ("task-sample", "task-order", "replicates", "seeded-defect", "impossible", "regress", "power",
                  "verdict-table", "field-bootstrap"):
        assert seed.LABELS[label] == label
        seed.stream(SEED, label)
    assert seed.compare_label("g0", "g0-noise") == "compare:g0:g0-noise"
    seed.stream(SEED, "compare:g0:g0-noise")
    for bad in ("unknown", "task", "compare:", ""):
        with pytest.raises(ValueError):
            seed.stream(SEED, bad)
    with pytest.raises(ValueError):
        seed.stream("abc", "regress")


def test_randbelow_is_uniform_and_in_range():
    s = seed.stream(SEED, "replicates")
    counts = [0] * 6
    for _ in range(6000):
        value = s.randbelow(6)
        assert 0 <= value < 6
        counts[value] += 1
    assert all(850 < c < 1150 for c in counts)
    assert seed.stream(SEED, "replicates").randbelow(1) == 0
    big = 2**200 + 12345
    assert 0 <= seed.stream(SEED, "replicates").randbelow(big) < big
    with pytest.raises(ValueError):
        s.randbelow(0)


def test_randbelow_rejects_rather_than_reducing_modulo():
    # n = 5 takes 3 bits of one byte; values 5, 6, 7 are rejected and redrawn.
    s = seed.stream(SEED, "replicates")
    raw = seed.stream(SEED, "replicates").getrandbytes(64)
    expected = next(b & 7 for b in raw if b & 7 < 5)
    assert s.randbelow(5) == expected


def test_random_shuffle_sample_choice_signs():
    s = seed.stream(SEED, "task-order")
    values = [s.random() for _ in range(1000)]
    assert all(0.0 <= v < 1.0 for v in values) and 0.45 < sum(values) / 1000 < 0.55

    items = list(range(30))
    shuffled = items[:]
    seed.stream(SEED, "task-order").shuffle(shuffled)
    assert sorted(shuffled) == items and shuffled != items
    again = items[:]
    seed.stream(SEED, "task-order").shuffle(again)
    assert again == shuffled

    tasks = [f"t{i:02d}" for i in range(40)]
    picked = seed.stream(SEED, "task-sample").sample(tasks, 30)
    assert len(set(picked)) == 30 and picked == sorted(picked)  # seq order preserved
    assert picked == seed.stream(SEED, "task-sample").sample(tasks, 30)
    assert seed.stream(SEED, "task-sample").sample(tasks, 0) == []
    with pytest.raises(ValueError):
        seed.stream(SEED, "task-sample").sample(tasks, 41)

    assert seed.stream(SEED, "impossible").choice("abc") in "abc"
    with pytest.raises(ValueError):
        seed.stream(SEED, "impossible").choice([])

    signs = seed.stream(SEED, "compare:g0:g1").signs(10000)
    assert set(signs) == {1, -1} and abs(sum(signs)) < 400
    first_byte = seed.stream(SEED, "compare:g0:g1").getrandbytes(1)[0]
    assert signs[:8] == [1 if first_byte >> (7 - i) & 1 else -1 for i in range(8)]


def test_numpy_generator_is_seeded_from_the_first_32_stream_bytes():
    import numpy

    gen = seed.stream(SEED, "power").numpy_generator()
    block0 = seed.stream(SEED, "power").getrandbytes(32)
    reference = numpy.random.Generator(numpy.random.PCG64(int.from_bytes(block0, "big")))
    draws = gen.integers(0, 2**32, size=4).tolist()
    assert draws == reference.integers(0, 2**32, size=4).tolist()
    # Golden values under the numpy poetry.lock pins; they change only with
    # numpy's PCG64 / SeedSequence / integers, which a lock bump must re-check.
    assert draws == [1055916781, 2528362676, 1375293239, 1076651041]


# --- NIST -------------------------------------------------------------------


def test_the_recorded_pulse_verifies(params, pulse, cert_der):
    nist.verify_pulse(pulse, cert_der, params)
    assert nist.pulse_time_ms(pulse) == 1796688840000  # 2026-12-08T00:14:00Z
    assert nist.serialize(pulse)[:4] == struct.pack(">I", len(pulse["uri"]))


def test_a_tampered_pulse_is_rejected(params, pulse, cert_der):
    value = pulse["localRandomValue"]
    tampered = dict(pulse, localRandomValue=("0" if value[0] != "0" else "1") + value[1:])
    with pytest.raises(SealError) as excinfo:
        nist.verify_pulse(tampered, cert_der, params)
    assert reason(excinfo) == "signature_invalid"
    output = bytearray(bytes.fromhex(pulse["outputValue"]))
    output[0] ^= 1
    with pytest.raises(SealError) as excinfo:
        nist.verify_pulse(dict(pulse, outputValue=output.hex()), cert_der, params)
    assert reason(excinfo) == "output_value_mismatch"
    with pytest.raises(SealError) as excinfo:
        nist.verify_pulse(dict(pulse, chainIndex=1), cert_der, params)
    assert reason(excinfo) == "pulse_wrong_chain"
    with pytest.raises(SealError) as excinfo:
        nist.verify_pulse(pulse, cert_der + b"\x00", params)
    assert reason(excinfo) == "certificate_id_mismatch"


def test_a_new_certificate_needs_a_web_pki_chain_and_the_pinned_subject(params, pulse, cert_der):
    # Pretend the pinned certificate is another one, so the recorded
    # certificate takes the "A new certificate" path of SEAL.md section 4.
    unpinned = copy.deepcopy(params)
    unpinned["nist"]["certificate_id"] = "00" * 64
    calls = []

    def chains(leaf, intermediates, at):
        calls.append((leaf, intermediates, at))
        return True

    nist.verify_pulse(pulse, cert_der, unpinned, chain_verify=chains)
    assert calls == [(cert_der, [], 1796688840)]
    with pytest.raises(SealError) as excinfo:
        nist.verify_pulse(pulse, cert_der, unpinned, chain_verify=lambda *a: False)
    assert reason(excinfo) == "certificate_refused"
    other_cn = copy.deepcopy(unpinned)
    other_cn["nist"]["certificate_subject_cn"] = "beacon.example"
    with pytest.raises(SealError) as excinfo:
        nist.verify_pulse(pulse, cert_der, other_cn, chain_verify=chains)
    assert reason(excinfo) == "certificate_refused"
    late = dict(pulse, timeStamp="2027-03-21T00:00:00.000Z")
    with pytest.raises(SealError) as excinfo:
        nist.verify_pulse(late, cert_der, unpinned, chain_verify=chains)
    assert reason(excinfo) == "certificate_refused"
    # The pinned certificate needs no chain check at all.
    nist.verify_pulse(pulse, cert_der, params, chain_verify=lambda *a: pytest.fail("chain checked"))


def test_the_certificate_fields(params, cert_der):
    n = params["nist"]
    assert hashlib.sha512(cert_der).hexdigest() == n["certificate_id"]
    assert nist.subject_attribute(cert_der, nist.OID_COMMON_NAME) == n["certificate_subject_cn"]
    assert nist.not_after(cert_der).strftime("%Y-%m-%dT%H:%M:%SZ") == n["certificate_not_after"]
    assert nist.not_before(cert_der) < nist.not_after(cert_der)
    modulus, exponent = nist.rsa_public_key(cert_der)
    assert modulus.bit_length() == 4096 and exponent == 65537


def synthetic_chain(params, minutes):
    """Pulses of the pinned chain at the given minute offsets from 2026-12-08T00:00:00Z, index 1000 upward."""
    chain = params["nist"]["chain_index"]
    base = 1796688000
    pulses = {}
    for i, minute in enumerate(minutes):
        t = base + 60 * minute
        stamp = f"2026-12-08T{t // 3600 % 24:02d}:{t // 60 % 60:02d}:00.000Z"
        pulses[1000 + i] = {"chainIndex": chain, "pulseIndex": 1000 + i, "timeStamp": stamp}
    return base, pulses


def test_pulse_selection_takes_the_first_pulse_at_or_after_the_target(params):
    # Minutes 0..9, then an outage, then 20..25.
    base, pulses = synthetic_chain(params, list(range(10)) + list(range(20, 26)))
    fetch = pulses.__getitem__

    def hint_at(index):
        return lambda ms: pulses[index]

    for hint in (1000, 1005, 1012, 1015):
        # A target on a pulse time takes that pulse.
        assert nist.select_pulse(base + 3 * 60, fetch, hint_at(hint), params)["pulseIndex"] == 1003
        # Between pulses: the next one.
        assert nist.select_pulse(base + 3 * 60 + 1, fetch, hint_at(hint), params)["pulseIndex"] == 1004
        # Inside the outage: the first pulse after it.
        assert nist.select_pulse(base + 12 * 60, fetch, hint_at(hint), params)["pulseIndex"] == 1010


def test_pulse_selection_refuses_another_chain(params):
    base, pulses = synthetic_chain(params, range(5))
    wrong = {k: dict(v, chainIndex=1) for k, v in pulses.items()}
    with pytest.raises(SealError):
        nist.select_pulse(base + 60, wrong.__getitem__, lambda ms: pulses[1000], params)
    with pytest.raises(SealError):
        nist.select_pulse(base + 60, pulses.__getitem__, lambda ms: wrong[1000], params)


# --- schedule ---------------------------------------------------------------

G0 = 345600 + 2974 * 604800  # 2027-01-04T00:00:00Z, a Monday


def test_lattice_and_cutoffs(params):
    assert schedule.is_lattice_point(G0, params) and not schedule.is_lattice_point(G0 + 1, params)
    cutoffs = schedule.pool_cutoffs(1796689284, params)
    first = next(cutoffs)
    assert first == 1797206400  # 2026-12-14T00:00:00Z
    assert next(cutoffs) == first + 604800
    assert next(schedule.pool_cutoffs(first, params)) == first + 604800


def test_g0_week_validity(params):
    notice = params["freeze"]["schedule_notice_seconds"]
    assert schedule.g0_week_valid(G0 - notice, G0, params)
    assert not schedule.g0_week_valid(G0 - notice + 1, G0, params)
    assert not schedule.g0_week_valid(G0 - 10 * notice, G0 + 3600, params)


def test_role_weeks_windows_and_rounds(params, vector):
    week = params["freeze"]["week_seconds"]
    assert schedule.role_week("g0", G0, params) == (G0, G0 + week)
    assert schedule.role_week("g1", G0, params) == (G0 + 6 * week, G0 + 7 * week)
    assert schedule.role_week("g2", G0, params) == (G0 + 12 * week, G0 + 13 * week)
    assert schedule.role_window("g1", G0, params) == (G0 + 7 * week + 86400, G0 + 8 * week)
    r = schedule.drawing_round("g0", G0, params)
    assert drand.round_time(r, params) >= G0 + week > drand.round_time(r - 1, params)
    signature = bytes.fromhex(vector["signature"])
    assert schedule.instant("g0", G0, signature, params) == G0 + params["vectors"]["instant_example_offset_g0"]
    for role in ("g0", "g1", "g2"):
        start, end = schedule.role_week(role, G0, params)
        assert schedule.within(schedule.instant(role, G0, signature, params), (start, end))
    with pytest.raises(SealError):
        schedule.role_week("g0", G0 + 1, params)
    with pytest.raises(SealError):
        schedule.role_week("g3", G0, params)
    # The default parameters are SEAL.md's.
    assert schedule.role_week("g2", G0) == schedule.role_week("g2", G0, params)


def test_fallback_and_settle_window(params):
    n = params["nist"]
    rt = drand.round_time(RECORDED_ROUND, params)
    assert schedule.fallback_pulse_time(RECORDED_ROUND, params) == rt
    assert schedule.fallback_allowed_from(RECORDED_ROUND, params) == rt + n["fallback_wait_seconds"]
    opens, closes = schedule.settle_window(RECORDED_ROUND, params)
    assert (opens, closes) == (rt + n["settle_seconds"], rt + n["settle_seconds"] + n["settle_window_seconds"])
    assert schedule.within(opens, (opens, closes)) and not schedule.within(closes, (opens, closes))
