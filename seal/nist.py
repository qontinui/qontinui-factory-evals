"""The NIST Randomness Beacon 2.0 fallback (SEAL.md section 4).

The fallback pulse is the pulse of the pinned chain whose ``timeStamp`` is the
earliest at or after the target (the named drand round's time). Verification,
cipher suite 0:

- ``certificateId`` equals the SHA-512 of the certificate's DER encoding;
- the signature is RSA PKCS#1 v1.5 with SHA-512, under that certificate's key,
  over ``serialize(pulse)``;
- ``outputValue == SHA-512(serialize(pulse) || signatureValue)``.

A pulse signed by a certificate other than the pinned one is accepted only per
SEAL.md section 4, "A new certificate": its SHA-512 is the pulse's
``certificateId``, it chains to a public Web PKI root, its subject is the pinned
O / CN, and its validity covers the pulse's ``timeStamp``.

The DER and RSA arithmetic is the standard-library code ``tests/test_seal.py``
checks the recorded pulse with; this module is that code made reusable.
Every ``p`` is the seal parameter dict (the ``nist`` table alone is accepted).
"""

import base64
import datetime
import hashlib
import os
import struct
import subprocess
import tempfile
from pathlib import Path
from typing import Callable, Iterable

from seal.errors import SealError
from seal.params import table

# DigestInfo prefix for SHA-512 (RFC 8017 section 9.2, note 1).
SHA512_DIGEST_INFO = bytes.fromhex("3051300d060960864801650304020305000440")
OID_COMMON_NAME = bytes.fromhex("550403")
OID_ORGANIZATION = bytes.fromhex("55040a")

PEM_BEGIN = "-----BEGIN CERTIFICATE-----"
PEM_END = "-----END CERTIFICATE-----"

# How far select_pulse walks from the time hint before it gives up.
MAX_PULSE_WALK = 10_000

# chain_verify(leaf_der, intermediates_der, at_unix) -> True when the leaf
# chains to a public Web PKI root at that time.
ChainVerify = Callable[[bytes, list[bytes], int], bool]


def _nist(p: dict) -> dict:
    return table(p, "nist")


# --- DER --------------------------------------------------------------------


def der_read(data: bytes, pos: int) -> tuple[int, bytes, int]:
    """Read one DER TLV at ``pos``: (tag, content, next position)."""
    if pos + 2 > len(data):
        raise SealError("certificate_malformed", "truncated DER")
    tag = data[pos]
    length = data[pos + 1]
    pos += 2
    if length & 0x80:
        count = length & 0x7F
        length = int.from_bytes(data[pos : pos + count], "big")
        pos += count
    if pos + length > len(data):
        raise SealError("certificate_malformed", "a DER length runs past the data")
    return tag, data[pos : pos + length], pos + length


def der_children(value: bytes) -> list[tuple[int, bytes]]:
    """The TLVs directly inside a constructed DER value."""
    children, pos = [], 0
    while pos < len(value):
        tag, content, pos = der_read(value, pos)
        children.append((tag, content))
    return children


def pem_certificates(text: str) -> list[bytes]:
    """Every certificate of a PEM text, as DER, in order (a served chain: leaf first)."""
    certs: list[bytes] = []
    body: list[str] | None = None
    for line in text.strip().splitlines():
        line = line.strip()
        if line == PEM_BEGIN:
            body = []
        elif line == PEM_END:
            if body is None:
                raise SealError("certificate_malformed", "an END line with no BEGIN")
            certs.append(base64.b64decode("".join(body), validate=True))
            body = None
        elif body is not None:
            body.append(line)
    if body is not None or not certs:
        raise SealError("certificate_malformed", "no complete PEM certificate")
    return certs


def certificate_der(path: Path | str) -> bytes:
    """The DER of a one-certificate PEM file (the pinned ``certificate_file``)."""
    certs = pem_certificates(Path(path).read_text(encoding="ascii"))
    if len(certs) != 1:
        raise SealError("certificate_malformed", f"{path} holds {len(certs)} certificates, not 1")
    return certs[0]


def tbs_fields(der: bytes) -> list[tuple[int, bytes]]:
    """The fields of a v3 certificate's TBSCertificate."""
    tag, certificate, _ = der_read(der, 0)
    if tag != 0x30:
        raise SealError("certificate_malformed", "a certificate is a SEQUENCE")
    tbs_tag, tbs = der_children(certificate)[0]
    if tbs_tag != 0x30:
        raise SealError("certificate_malformed", "TBSCertificate is a SEQUENCE")
    fields = der_children(tbs)
    if fields[0][0] != 0xA0:
        raise SealError("certificate_malformed", "a v3 certificate starts with its explicit version")
    return fields


def rsa_public_key(der: bytes) -> tuple[int, int]:
    """(modulus, exponent) of the certificate's RSA subject public key."""
    spki_tag, spki = tbs_fields(der)[6]
    if spki_tag != 0x30:
        raise SealError("certificate_malformed", "SubjectPublicKeyInfo is a SEQUENCE")
    _, bit_string = der_children(spki)[1]
    if bit_string[0] != 0:
        raise SealError("certificate_malformed", "the key bit string has unused bits")
    _, rsa_key, _ = der_read(bit_string[1:], 0)
    (_, modulus), (_, exponent) = der_children(rsa_key)
    return int.from_bytes(modulus, "big"), int.from_bytes(exponent, "big")


def subject_attribute(der: bytes, oid: bytes) -> str:
    """The value of the subject attribute ``oid`` (raw OID bytes)."""
    _, subject = tbs_fields(der)[5]
    for _, rdn in der_children(subject):
        for _, attribute in der_children(rdn):
            (oid_tag, oid_value), (_, value) = der_children(attribute)
            if oid_tag == 0x06 and oid_value == oid:
                return value.decode("utf-8")
    raise SealError("certificate_malformed", f"the subject has no attribute {oid.hex()}")


def _der_time(tag: int, value: bytes) -> datetime.datetime:
    fmt = "%y%m%d%H%M%SZ" if tag == 0x17 else "%Y%m%d%H%M%SZ"
    return datetime.datetime.strptime(value.decode("ascii"), fmt).replace(tzinfo=datetime.timezone.utc)


def not_before(der: bytes) -> datetime.datetime:
    """The certificate's notBefore, UTC."""
    _, validity = tbs_fields(der)[4]
    return _der_time(*der_children(validity)[0])


def not_after(der: bytes) -> datetime.datetime:
    """The certificate's notAfter, UTC."""
    _, validity = tbs_fields(der)[4]
    return _der_time(*der_children(validity)[1])


# --- the pulse --------------------------------------------------------------


def _length_prefixed(data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + data


def serialize(pulse: dict) -> bytes:
    """SEAL.md section 4, "Serialization": the bytes a cipher-suite-0 pulse signs.

    Each string (UTF-8) and hex byte string (decoded) is preceded by its length
    as a uint32 big-endian; integers are uint32 or uint64 as listed there.
    """
    out = _length_prefixed(pulse["uri"].encode("utf-8"))
    out += _length_prefixed(pulse["version"].encode("utf-8"))
    out += struct.pack(">I", pulse["cipherSuite"]) + struct.pack(">I", pulse["period"])
    out += _length_prefixed(bytes.fromhex(pulse["certificateId"]))
    out += struct.pack(">Q", pulse["chainIndex"]) + struct.pack(">Q", pulse["pulseIndex"])
    out += _length_prefixed(pulse["timeStamp"].encode("utf-8"))
    out += _length_prefixed(bytes.fromhex(pulse["localRandomValue"]))
    external = pulse["external"]
    out += _length_prefixed(bytes.fromhex(external["sourceId"]))
    out += struct.pack(">I", external["statusCode"])
    out += _length_prefixed(bytes.fromhex(external["value"]))
    for item in pulse["listValues"]:
        out += _length_prefixed(bytes.fromhex(item["value"]))
    out += _length_prefixed(bytes.fromhex(pulse["precommitmentValue"]))
    out += struct.pack(">I", pulse["statusCode"])
    return out


def rsa_pkcs1v15_sha512_verifies(message: bytes, signature: bytes, modulus: int, exponent: int) -> bool:
    """RSASSA-PKCS1-v1_5 verification with SHA-512 (RFC 8017 section 8.2.2), by full re-encoding."""
    size = (modulus.bit_length() + 7) // 8
    if len(signature) != size:
        return False
    value = int.from_bytes(signature, "big")
    if value >= modulus:
        return False
    encoded = pow(value, exponent, modulus).to_bytes(size, "big")
    tail = SHA512_DIGEST_INFO + hashlib.sha512(message).digest()
    expected = b"\x00\x01" + b"\xff" * (size - 3 - len(tail)) + b"\x00" + tail
    return encoded == expected


def pulse_time_ms(pulse: dict) -> int:
    """A pulse's ``timeStamp`` (e.g. ``2026-12-08T00:14:00.000Z``) as Unix milliseconds."""
    stamp = pulse["timeStamp"]
    if not stamp.endswith("Z"):
        raise SealError("pulse_malformed", f"timeStamp {stamp!r} is not UTC")
    parsed = datetime.datetime.fromisoformat(stamp[:-1]).replace(tzinfo=datetime.timezone.utc)
    return round(parsed.timestamp() * 1000)


def output_value(pulse: dict) -> bytes:
    """The pulse's 64 ``outputValue`` bytes, the NIST beacon of SEAL.md section 5."""
    raw = bytes.fromhex(pulse["outputValue"])
    if len(raw) != 64:
        raise SealError("pulse_malformed", "outputValue is 64 bytes")
    return raw


# --- the Web PKI chain (a new certificate only) -----------------------------


def openssl_chain_verify(leaf_der: bytes, intermediates_der: list[bytes], at_unix: int) -> bool:
    """``openssl verify`` the leaf against the system trust store at ``at_unix``.

    The intermediates the beacon served are passed as untrusted; the roots come
    only from the system store. Returns False when openssl refuses or is
    missing.
    """

    def pem(der: bytes) -> str:
        b64 = base64.b64encode(der).decode("ascii")
        return PEM_BEGIN + "\n" + "\n".join(b64[i : i + 64] for i in range(0, len(b64), 64)) + "\n" + PEM_END + "\n"

    with tempfile.TemporaryDirectory(prefix="seal-nist-") as scratch:
        leaf = os.path.join(scratch, "leaf.pem")
        Path(leaf).write_text(pem(leaf_der), encoding="ascii")
        command = ["openssl", "verify", "-attime", str(int(at_unix)), "-purpose", "any"]
        if intermediates_der:
            chain = os.path.join(scratch, "untrusted.pem")
            Path(chain).write_text("".join(pem(d) for d in intermediates_der), encoding="ascii")
            command += ["-untrusted", chain]
        command.append(leaf)
        try:
            completed = subprocess.run(command, capture_output=True, text=True, timeout=60, check=False)
        except (OSError, subprocess.SubprocessError):
            return False
        return completed.returncode == 0 and completed.stdout.strip().endswith(": OK")


# --- verification -----------------------------------------------------------


def verify_pulse(
    pulse: dict,
    cert_der: bytes,
    p: dict,
    now: int | None = None,
    *,
    intermediates: Iterable[bytes] = (),
    chain_verify: ChainVerify | None = None,
) -> None:
    """Accept ``pulse`` signed by ``cert_der`` under SEAL.md section 4, or raise SealError.

    Reasons: ``pulse_wrong_chain`` (chain index, cipher suite or period not the
    pinned ones), ``certificate_id_mismatch``, ``certificate_refused`` (a
    non-pinned certificate failing a "new certificate" condition),
    ``signature_invalid``, ``output_value_mismatch``.

    ``now`` is the Unix time at which a non-pinned certificate's Web PKI chain is
    evaluated; by default the pulse's own time, since its validity must cover
    the pulse. ``chain_verify`` replaces ``openssl_chain_verify`` (tests inject
    it). The pinned certificate needs no chain check: it is pinned by hash.
    """
    n = _nist(p)
    if pulse.get("chainIndex") != n["chain_index"]:
        raise SealError("pulse_wrong_chain", f"chainIndex {pulse.get('chainIndex')!r} is not {n['chain_index']}")
    if pulse.get("cipherSuite") != n["cipher_suite"]:
        raise SealError("pulse_wrong_chain", f"cipherSuite {pulse.get('cipherSuite')!r} is not {n['cipher_suite']}")
    if pulse.get("period") != n["period_ms"]:
        raise SealError("pulse_wrong_chain", f"period {pulse.get('period')!r} is not {n['period_ms']}")
    certificate_id = hashlib.sha512(cert_der).hexdigest()
    if pulse["certificateId"].lower() != certificate_id:
        raise SealError("certificate_id_mismatch", "certificateId is not the SHA-512 of the certificate's DER")

    if certificate_id != n["certificate_id"].lower():
        # SEAL.md section 4, "A new certificate".
        if subject_attribute(cert_der, OID_ORGANIZATION) != n["certificate_subject_o"]:
            raise SealError("certificate_refused", "the subject organization is not the pinned one")
        if subject_attribute(cert_der, OID_COMMON_NAME) != n["certificate_subject_cn"]:
            raise SealError("certificate_refused", "the subject common name is not the pinned one")
        stamp = pulse_time_ms(pulse) / 1000
        if not (not_before(cert_der).timestamp() <= stamp <= not_after(cert_der).timestamp()):
            raise SealError("certificate_refused", "the certificate's validity does not cover the pulse's timeStamp")
        verify = chain_verify or openssl_chain_verify
        at = int(stamp) if now is None else int(now)
        if not verify(cert_der, list(intermediates), at):
            raise SealError("certificate_refused", "the certificate does not chain to a public Web PKI root")

    modulus, exponent = rsa_public_key(cert_der)
    message = serialize(pulse)
    signature = bytes.fromhex(pulse["signatureValue"])
    if not rsa_pkcs1v15_sha512_verifies(message, signature, modulus, exponent):
        raise SealError("signature_invalid", "the RSA PKCS#1 v1.5 SHA-512 signature does not verify")
    if hashlib.sha512(message + signature).digest() != output_value(pulse):
        raise SealError("output_value_mismatch", "outputValue is not SHA-512(serialization || signatureValue)")


# --- selection --------------------------------------------------------------


def select_pulse(
    target_unix: int,
    fetch_pulse: Callable[[int], dict],
    fetch_by_time: Callable[[int], dict],
    p: dict,
) -> dict:
    """The fallback pulse for ``target_unix`` (SEAL.md section 4): the earliest of the pinned chain at or after it.

    ``fetch_by_time(ms)`` (``{base_url}/pulse/time/{ms}``) is only a hint for
    where to start; ``fetch_pulse(index)`` (``{base_url}/chain/{chain}/pulse/{index}``)
    reads pulses by index. The returned pulse satisfies the checks that
    decide: its ``timeStamp`` is at or after the target and its predecessor's
    (``pulseIndex - 1``) is before it. Its signature is checked separately by
    ``verify_pulse``.
    """
    n = _nist(p)
    target_ms = int(target_unix) * 1000

    def fetch(index: int) -> dict:
        pulse = fetch_pulse(index)
        if pulse.get("chainIndex") != n["chain_index"] or pulse.get("pulseIndex") != index:
            raise SealError("pulse_wrong_chain", f"asked for pulse {index} of chain {n['chain_index']}")
        return pulse

    hint = fetch_by_time(target_ms)
    if hint.get("chainIndex") != n["chain_index"]:
        raise SealError("pulse_wrong_chain", "the time hint names another chain")
    index = int(hint["pulseIndex"])
    current = fetch(index)
    steps = 0
    while pulse_time_ms(current) < target_ms:
        steps += 1
        if steps > MAX_PULSE_WALK:
            raise SealError("pulse_not_found", "no pulse at or after the target within the walk bound")
        index += 1
        current = fetch(index)
    while True:
        if index <= 1:
            raise SealError("pulse_not_found", "the selected pulse has no predecessor")
        previous = fetch(index - 1)
        if pulse_time_ms(previous) < target_ms:
            return current
        steps += 1
        if steps > MAX_PULSE_WALK:
            raise SealError("pulse_not_found", "no pulse with a predecessor before the target within the walk bound")
        index -= 1
        current = previous
