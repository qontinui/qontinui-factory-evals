"""The drand client (SEAL.md section 3).

The pinned chain is the League of Entropy ``default`` chain: 30 s rounds,
chained BLS signatures on BLS12-381 (public key on G1, signature on G2, the IETF
"basic" scheme with ``signature_dst``). A round is accepted only when

- it was fetched by ``round_path`` under the PINNED chain hash (``fetch_round``
  builds every URL from the pinned value and never from a mirror's answer);
- its ``round`` field is the round asked for;
- ``randomness == SHA-256(signature)``;
- its signature verifies under ``group_public_key`` for
  ``message = SHA-256(previous_signature || uint64_be(round))``.

Every ``p`` argument is the seal parameter dict of ``seal.params.load_seal_params``
(the ``drand`` table alone is accepted too). Mirrors are not trusted: only the
checks decide.
"""

import hashlib
import json
import math
import struct
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Callable

from seal.errors import SealError
from seal.params import table

# The smallest margin a session may add to the current time when it names a
# round (SEAL.md section 3, "The named round": at least ten minutes).
MIN_NAMED_ROUND_MARGIN = 600

HTTP_TIMEOUT_SECONDS = 30
USER_AGENT = "qontinui-factory-evals-seal/1"

# http_get(url) -> (HTTP status, body bytes). A transport failure raises.
HttpGet = Callable[[str], tuple[int, bytes]]


def _drand(p: dict) -> dict:
    return table(p, "drand")


# --- the chain --------------------------------------------------------------


def chain_hash(period: int, genesis: int, public_key: bytes, group_hash: bytes) -> str:
    """SEAL.md section 3, "Chain check".

    ``SHA-256(uint32_be(period) || int64_be(genesis_time) || public_key (48) || group_hash (32))``
    as lowercase hex.
    """
    if len(public_key) != 48:
        raise SealError("chain_parameters_malformed", "the group public key is 48 bytes (compressed G1)")
    if len(group_hash) != 32:
        raise SealError("chain_parameters_malformed", "the group hash is 32 bytes")
    data = struct.pack(">I", period) + struct.pack(">q", genesis) + public_key + group_hash
    return hashlib.sha256(data).hexdigest()


def check_chain(p: dict) -> None:
    """Recompute the pinned chain hash from the pinned values; raise SealError if they disagree.

    The client runs this before trusting any other drand parameter (SEAL.md
    section 3).
    """
    d = _drand(p)
    recomputed = chain_hash(
        d["period_seconds"],
        d["genesis_time"],
        bytes.fromhex(d["group_public_key"]),
        bytes.fromhex(d["group_hash"]),
    )
    if recomputed != d["chain_hash"].lower():
        raise SealError(
            "chain_hash_mismatch",
            f"the pinned values hash to {recomputed}, not the pinned chain hash {d['chain_hash']}",
        )


def check_info(info: dict, p: dict) -> None:
    """Check a mirror's ``/{chain_hash}/info`` answer against the pinned chain (SEAL.md section 3).

    The four values that make the chain hash (period, genesis time, public key,
    group hash) must equal the pinned ones, and the answer's own ``hash`` must be
    the pinned chain hash. Any other chain is refused with ``chain_refused``.
    """
    d = _drand(p)
    check_chain(p)
    expected = {
        "period": d["period_seconds"],
        "genesis_time": d["genesis_time"],
        "public_key": d["group_public_key"].lower(),
        "groupHash": d["group_hash"].lower(),
        "hash": d["chain_hash"].lower(),
    }
    for key, want in expected.items():
        got = info.get(key)
        if isinstance(got, str):
            got = got.lower()
        if got != want:
            raise SealError("chain_refused", f"info field {key!r} is {got!r}, the pinned chain has {want!r}")
    # The scheme and beacon id, when the answer carries them, must be the pinned ones too.
    if "schemeID" in info and info["schemeID"] != d["scheme_id"]:
        raise SealError("chain_refused", f"scheme {info['schemeID']!r} is not the pinned {d['scheme_id']!r}")
    beacon_id = (info.get("metadata") or {}).get("beaconID")
    if beacon_id is not None and beacon_id != d["beacon_id"]:
        raise SealError("chain_refused", f"beacon {beacon_id!r} is not the pinned {d['beacon_id']!r}")
    # The four values must also hash to the chain hash the answer names.
    served = chain_hash(
        int(info["period"]),
        int(info["genesis_time"]),
        bytes.fromhex(info["public_key"]),
        bytes.fromhex(info["groupHash"]),
    )
    if served != d["chain_hash"].lower():
        raise SealError("chain_refused", "the served values do not hash to the pinned chain hash")


# --- round arithmetic -------------------------------------------------------


def round_time(r: int, p: dict) -> int:
    """The Unix time at which round ``r`` is published: ``genesis_time + (r - 1) * period``."""
    if r < 1:
        raise SealError("round_out_of_range", f"drand rounds start at 1, not {r}")
    d = _drand(p)
    return d["genesis_time"] + (r - 1) * d["period_seconds"]


def round_at_or_after(t: int, p: dict) -> int:
    """The first round whose time is at or after Unix time ``t`` (round 1 at the earliest)."""
    d = _drand(p)
    return max(1, math.ceil((t - d["genesis_time"]) / d["period_seconds"]) + 1)


def earliest_round(created_at_unix: int, p: dict) -> int:
    """SEAL.md section 3: the earliest round a registration created at ``created_at_unix`` may name.

    ``ceil((t + round_delay_seconds - genesis_time) / period_seconds) + 1``.
    """
    return round_at_or_after(created_at_unix + _drand(p)["round_delay_seconds"], p)


def named_round(now_unix: int, p: dict, margin: int = MIN_NAMED_ROUND_MARGIN) -> int:
    """SEAL.md section 3, "The named round": the round a session names when it writes a body at ``now_unix``.

    Coord stamps ``created_at`` after the body is written, so the round is
    computed from now plus a margin of at least ten minutes. If the post lands
    within the margin the named round is at or after ``earliest_round`` of the
    real ``created_at``.
    """
    if margin < MIN_NAMED_ROUND_MARGIN:
        raise SealError("margin_too_small", f"the margin is at least {MIN_NAMED_ROUND_MARGIN} s, not {margin}")
    return earliest_round(now_unix + margin, p)


# --- verification -----------------------------------------------------------


def round_message(previous_signature: bytes, round_number: int) -> bytes:
    """The chained scheme's signed message: ``SHA-256(previous_signature || uint64_be(round))``."""
    return hashlib.sha256(previous_signature + struct.pack(">Q", round_number)).digest()


def _hex_field(round_json: dict, key: str, size: int) -> bytes:
    value = round_json.get(key)
    if not isinstance(value, str):
        raise SealError("round_malformed", f"the round has no {key!r} hex string")
    try:
        raw = bytes.fromhex(value)
    except ValueError as exc:
        raise SealError("round_malformed", f"{key!r} is not hex") from exc
    if len(raw) != size:
        raise SealError("round_malformed", f"{key!r} is {len(raw)} bytes, not {size}")
    return raw


def verify_round(round_json: dict, round_number: int, p: dict) -> None:
    """Accept ``round_json`` as round ``round_number`` of the pinned chain, or raise SealError.

    SEAL.md section 3, "Signature check". Reasons, in the order checked:

    - ``chain_hash_mismatch``: the pinned parameters do not hash to the pinned chain;
    - ``round_mismatch``: the round's ``round`` field is not the round asked for;
    - ``round_malformed``: a missing or wrongly sized hex field;
    - ``randomness_mismatch``: ``randomness != SHA-256(signature)``;
    - ``signature_malformed``: the signature is not a point of G2's prime-order
      subgroup, so it is refused before any pairing runs;
    - ``signature_invalid``: the pairing check rejects the signature for the
      message of THIS round (``G2Basic`` semantics of py_ecc 8.0.0).
    """
    d = _drand(p)
    check_chain(p)
    served = round_json.get("round")
    if not isinstance(served, int) or isinstance(served, bool) or served != round_number:
        raise SealError("round_mismatch", f"asked for round {round_number}, the answer is round {served!r}")
    signature = _hex_field(round_json, "signature", 96)
    previous = _hex_field(round_json, "previous_signature", 96)
    randomness = _hex_field(round_json, "randomness", 32)
    if hashlib.sha256(signature).digest() != randomness:
        raise SealError("randomness_mismatch", "randomness is not SHA-256(signature)")

    # py_ecc is imported here so that modules needing only the arithmetic do not pay for it.
    from py_ecc.bls import G2Basic
    from py_ecc.bls.g2_primitives import signature_to_G2, subgroup_check

    dst = d["signature_dst"].encode("ascii")
    if G2Basic.DST != dst:
        raise SealError("scheme_mismatch", f"py_ecc G2Basic uses {G2Basic.DST!r}, the pinned DST is {dst!r}")
    try:
        point = signature_to_G2(signature)
    except Exception as exc:  # py_ecc raises ValidationError, ValueError or AssertionError
        raise SealError("signature_malformed", f"the signature does not decode to a G2 point: {exc}") from exc
    if not subgroup_check(point):
        raise SealError("signature_malformed", "the signature is not in G2's prime-order subgroup")
    public_key = bytes.fromhex(d["group_public_key"])
    if not G2Basic.KeyValidate(public_key):
        raise SealError("public_key_invalid", "the pinned group public key does not validate")
    if not G2Basic.Verify(public_key, round_message(previous, round_number), signature):
        raise SealError("signature_invalid", f"the signature does not verify for round {round_number}")


# --- fetching ---------------------------------------------------------------


def default_http_get(url: str) -> tuple[int, bytes]:
    """GET ``url`` with urllib; return (status, body). An HTTP error status is returned, not raised."""
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=HTTP_TIMEOUT_SECONDS) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


def round_url(mirror: str, round_number: int, p: dict) -> str:
    """The URL of round ``round_number`` on ``mirror``, under the PINNED chain hash (``round_path``)."""
    d = _drand(p)
    if not mirror.startswith("https://"):
        raise SealError("mirror_refused", f"a mirror is an https:// origin, not {mirror!r}")
    path = d["round_path"].format(chain_hash=d["chain_hash"].lower(), round=int(round_number))
    return mirror.rstrip("/") + path


@dataclass
class FetchResult:
    """One request of a round from one mirror, and what the checks made of it.

    ``verified`` is True only when ``verify_round`` accepted the answer.
    ``reason`` is the SealError reason (or ``http_<status>``, ``transport_error``,
    ``not_json``) when it did not. ``attempts`` holds the earlier failed
    requests when ``fetch_round`` tried several mirrors.
    """

    round_number: int
    mirror: str
    url: str
    status: int | None = None
    body: bytes | None = None
    round_json: dict | None = None
    verified: bool = False
    reason: str | None = None
    detail: str = ""
    attempts: list["FetchResult"] = field(default_factory=list)

    @property
    def signature(self) -> bytes:
        """The verified round's 96 signature bytes (the drand beacon of SEAL.md section 5)."""
        if not self.verified or self.round_json is None:
            raise SealError("round_unverified", f"round {self.round_number} from {self.mirror} did not verify")
        return bytes.fromhex(self.round_json["signature"])

    def log_entry(self) -> dict:
        """A JSON-ready record of this request, for a settle or closing log."""
        return {
            "round": self.round_number,
            "mirror": self.mirror,
            "url": self.url,
            "status": self.status,
            "body": self.body.decode("utf-8", "replace") if self.body is not None else None,
            "verified": self.verified,
            "reason": self.reason,
            "detail": self.detail,
        }


def _fetch_one(round_number: int, p: dict, http_get: HttpGet, mirror: str) -> FetchResult:
    url = round_url(mirror, round_number, p)
    result = FetchResult(round_number=round_number, mirror=mirror, url=url)
    try:
        status, body = http_get(url)
    except Exception as exc:  # a mirror that does not answer is logged, never fatal
        result.reason, result.detail = "transport_error", f"{type(exc).__name__}: {exc}"
        return result
    result.status, result.body = status, body
    if status != 200:
        result.reason = f"http_{status}"
        return result
    try:
        parsed = json.loads(body)
    except ValueError as exc:
        result.reason, result.detail = "not_json", str(exc)
        return result
    if not isinstance(parsed, dict):
        result.reason, result.detail = "not_json", "the answer is not a JSON object"
        return result
    result.round_json = parsed
    try:
        verify_round(parsed, round_number, p)
    except SealError as exc:
        result.reason, result.detail = exc.reason, exc.detail
        return result
    result.verified = True
    return result


def fetch_round(
    round_number: int,
    p: dict,
    http_get: HttpGet | None = None,
    mirror: str | None = None,
) -> FetchResult:
    """Fetch round ``round_number`` of the pinned chain and verify it (SEAL.md section 3).

    With ``mirror`` given, one request to it. Without, the pinned mirrors are
    asked in their pinned order until one serves a round that verifies; the
    returned result is that one (or the last failure), with every earlier
    failed request in ``attempts``. The URL is always built from the pinned
    chain hash, so no answer can redirect the client to another chain.
    """
    get = http_get or default_http_get
    check_chain(p)
    if mirror is not None:
        return _fetch_one(round_number, p, get, mirror)
    failures: list[FetchResult] = []
    for candidate in _drand(p)["mirrors"]:
        result = _fetch_one(round_number, p, get, candidate)
        if result.verified:
            result.attempts = failures
            return result
        failures.append(result)
    last = failures[-1]
    last.attempts = failures[:-1]
    return last


def fetch_round_all(round_number: int, p: dict, http_get: HttpGet | None = None) -> list[FetchResult]:
    """Request round ``round_number`` from EVERY pinned mirror, in pinned order (SEAL.md section 4, settle mode)."""
    get = http_get or default_http_get
    check_chain(p)
    return [_fetch_one(round_number, p, get, m) for m in _drand(p)["mirrors"]]


def fetch_info(mirror: str, p: dict, http_get: HttpGet | None = None) -> dict:
    """GET ``{mirror}/{pinned chain_hash}/info`` and check it against the pinned chain (``check_info``)."""
    get = http_get or default_http_get
    if not mirror.startswith("https://"):
        raise SealError("mirror_refused", f"a mirror is an https:// origin, not {mirror!r}")
    url = f"{mirror.rstrip('/')}/{_drand(p)['chain_hash'].lower()}/info"
    try:
        status, body = get(url)
    except Exception as exc:
        raise SealError("transport_error", f"{url}: {type(exc).__name__}: {exc}") from exc
    if status != 200:
        raise SealError(f"http_{status}", url)
    try:
        info = json.loads(body)
    except ValueError as exc:
        raise SealError("not_json", url) from exc
    if not isinstance(info, dict):
        raise SealError("not_json", f"{url}: not a JSON object")
    check_info(info, p)
    return info
