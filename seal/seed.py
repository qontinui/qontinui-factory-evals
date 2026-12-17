"""The seed, the role instants and the seed streams (SEAL.md sections 1, 2 step 3b, and 5).

Seed (SEAL.md section 5)::

    seed = SHA-256( beacon || arm_1 (20 bytes) || ... || arm_n (20 bytes) || registration_id (16 bytes) )

Streams (SEAL.md section 2, step 3b: "each use from its own stream keyed by the
seed and a fixed label in that code"). Stream ``label`` of seed ``s`` is the
byte sequence

    HMAC-SHA256(key = s (32 bytes), msg = label (UTF-8) || 0x00 || uint64_be(counter))

for counter 0, 1, 2, ..., concatenated and consumed in order. Two labels give
independent streams; a stream is a pure function of (seed, label), so it is the
same on every machine and every run of this evaluator commit.

Every label is a constant of ``LABELS`` below. A use that needs several
independent streams of one kind takes a sub-label ``<label>:<suffix>`` (for
example ``compare:g0:g1``), whose head must still be a ``LABELS`` entry.
"""

import hashlib
import hmac
import re
import struct
import uuid
from typing import Any, MutableSequence, Sequence

HEX40 = re.compile(r"^[0-9a-f]{40}$")
HEX64 = re.compile(r"^[0-9a-f]{64}$")

DRAND_BEACON_BYTES = 96
NIST_BEACON_BYTES = 64
ROLES = ("g0", "g1", "g2")

# The fixed stream labels (SEAL.md section 2, step 3b). Keys equal values, so
# ``LABELS["regress"]`` and ``"regress" in LABELS`` both work.
LABELS: dict[str, str] = {
    name: name
    for name in (
        "task-sample",  # which eligible tasks the run samples
        "task-order",  # the order the sampled tasks run in
        "replicates",  # replicate assignment
        "seeded-defect",  # which tasks get a seeded defect, which code it breaks, and how
        "impossible",  # which acceptance test an impossible task replaces
        "regress",  # which tasks the planted regression sabotages
        "compare",  # the sign vectors of a comparison: sub-label compare:<a>:<b>
        "power",  # the draws of the design power simulation
        "verdict-table",  # the verdict table's simulation draws
        "field-bootstrap",  # the resamples of evidence condition 3's interval (DEFINITIONS.md section 9)
        "retrospective",  # the S1 retrospective's fake change dates (SEAL.md section 2, step 3b)
    )
}


# --- the seed ---------------------------------------------------------------


def seed_input(beacon: bytes, arms: list[str], registration_id: str) -> bytes:
    """SEAL.md section 5: the bytes the seed hashes.

    ``beacon`` is a drand signature (96 bytes) or a NIST ``outputValue`` (64
    bytes). ``arms`` holds one 40-hex commit per arm the run executes,
    duplicates kept (a noise copy repeats its arm), ordered here by lowercase
    hex, ascending. ``registration_id`` is the registration finding's UUID,
    written as its 16 bytes in RFC 4122 order.
    """
    if len(beacon) not in (DRAND_BEACON_BYTES, NIST_BEACON_BYTES):
        raise ValueError("the beacon is a 96-byte drand signature or a 64-byte NIST outputValue")
    ordered = sorted(arm.lower() for arm in arms)
    if not all(HEX40.match(arm) for arm in ordered):
        raise ValueError("an arm must be a 40-hex git commit")
    return beacon + b"".join(bytes.fromhex(arm) for arm in ordered) + uuid.UUID(registration_id).bytes


def derive_seed(beacon: bytes, arms: list[str], registration_id: str) -> str:
    """SEAL.md section 5: the seed as 64 lowercase hex characters."""
    return hashlib.sha256(seed_input(beacon, arms, registration_id)).hexdigest()


def instant_offset(signature: bytes, role: str, week_seconds: int) -> int:
    """SEAL.md ``[freeze]``: a role's instant as an offset into its week.

    ``offset = uint64_be(SHA-256(signature || role)[0:8]) mod week_seconds``,
    with the drawing round's 96 signature bytes and the role's ASCII bytes.
    """
    if len(signature) != DRAND_BEACON_BYTES:
        raise ValueError("the instant is drawn by a drand round's 96 signature bytes")
    if role not in ROLES:
        raise ValueError(f"the role is one of {ROLES}, not {role!r}")
    if week_seconds <= 0:
        raise ValueError("week_seconds is positive")
    digest = hashlib.sha256(signature + role.encode("ascii")).digest()
    return int.from_bytes(digest[:8], "big") % week_seconds


# --- streams ----------------------------------------------------------------


def check_label(label: str) -> str:
    """Refuse a label that is not a fixed ``LABELS`` constant or a sub-label of one."""
    head, sep, suffix = label.partition(":")
    if head not in LABELS or (sep and not suffix):
        raise ValueError(f"stream label {label!r} is not a LABELS constant or <constant>:<suffix>")
    return label


def compare_label(arm_a: str, arm_b: str) -> str:
    """The stream label of the comparison of ``arm_a`` with ``arm_b``: ``compare:<a>:<b>``."""
    return f"compare:{arm_a}:{arm_b}"


class Stream:
    """The deterministic byte stream of one (seed, label), and draws made from it.

    Every draw consumes stream bytes in order; nothing else (no clock, no
    global state) enters. Draw methods:

    - ``getrandbytes(n)``: the next ``n`` bytes;
    - ``randbelow(n)``: uniform on ``[0, n)`` by rejection sampling (no modulo bias);
    - ``random()``: a float in ``[0, 1)`` with 53 random bits;
    - ``shuffle(x)``: Fisher-Yates in place, using ``randbelow``;
    - ``sample(seq, k)``: ``k`` distinct items, returned in ``seq``'s order;
    - ``choice(seq)``: one item;
    - ``signs(n)``: ``n`` values of +1 or -1, one stream bit each;
    - ``numpy_generator()``: a ``numpy.random.Generator`` seeded from the next 32 bytes.
    """

    BLOCK = 32

    def __init__(self, seed_hex: str, label: str) -> None:
        seed_hex = seed_hex.lower()
        if not HEX64.match(seed_hex):
            raise ValueError("the seed is 64 hex characters (SEAL.md section 5)")
        self.seed_hex = seed_hex
        self.label = check_label(label)
        self._key = bytes.fromhex(seed_hex)
        self._prefix = label.encode("utf-8") + b"\x00"
        self._counter = 0
        self._buffer = b""
        self.consumed = 0

    def _block(self, counter: int) -> bytes:
        return hmac.new(self._key, self._prefix + struct.pack(">Q", counter), hashlib.sha256).digest()

    def getrandbytes(self, n: int) -> bytes:
        """The next ``n`` bytes of the stream."""
        if n < 0:
            raise ValueError("n is not negative")
        while len(self._buffer) < n:
            self._buffer += self._block(self._counter)
            self._counter += 1
        out, self._buffer = self._buffer[:n], self._buffer[n:]
        self.consumed += n
        return out

    def randbelow(self, n: int) -> int:
        """A uniform integer in ``[0, n)``.

        Draws ``ceil(k / 8)`` bytes, where ``k = n.bit_length()``, keeps the low
        ``k`` bits, and draws again while the value is ``>= n``.
        """
        if n <= 0:
            raise ValueError("randbelow needs n >= 1")
        k = n.bit_length()
        size = (k + 7) // 8
        mask = (1 << k) - 1
        while True:
            value = int.from_bytes(self.getrandbytes(size), "big") & mask
            if value < n:
                return value

    def random(self) -> float:
        """A float in ``[0, 1)``: the top 53 bits of the next 7 bytes, over ``2**53``."""
        return (int.from_bytes(self.getrandbytes(7), "big") >> 3) / float(1 << 53)

    def shuffle(self, x: MutableSequence[Any]) -> None:
        """Fisher-Yates in place: for i from len-1 down to 1, swap x[i] with x[randbelow(i + 1)]."""
        for i in range(len(x) - 1, 0, -1):
            j = self.randbelow(i + 1)
            x[i], x[j] = x[j], x[i]

    def sample(self, seq: Sequence[Any], k: int) -> list[Any]:
        """``k`` distinct positions of ``seq``: the first ``k`` of a shuffle of its indices, returned in ``seq``'s order."""
        if not 0 <= k <= len(seq):
            raise ValueError(f"cannot sample {k} of {len(seq)}")
        indices = list(range(len(seq)))
        self.shuffle(indices)
        return [seq[i] for i in sorted(indices[:k])]

    def choice(self, seq: Sequence[Any]) -> Any:
        """One item of a non-empty ``seq``: ``seq[randbelow(len(seq))]``."""
        if not seq:
            raise ValueError("cannot choose from an empty sequence")
        return seq[self.randbelow(len(seq))]

    def signs(self, n: int) -> list[int]:
        """``n`` signs: the next ``ceil(n / 8)`` bytes read most significant bit first; 1 -> +1, 0 -> -1."""
        if n < 0:
            raise ValueError("n is not negative")
        raw = self.getrandbytes((n + 7) // 8)
        return [1 if (raw[i // 8] >> (7 - i % 8)) & 1 else -1 for i in range(n)]

    def numpy_generator(self):
        """A ``numpy.random.Generator(PCG64(s))``, ``s`` the next 32 stream bytes as a big-endian integer.

        On a fresh stream those are its first 32 bytes (block 0). numpy feeds
        the integer through ``SeedSequence``; the draws are stable under the
        numpy version poetry.lock pins (``tests/test_seal_client.py`` holds
        golden values that fail if it changes).
        """
        import numpy

        return numpy.random.Generator(numpy.random.PCG64(int.from_bytes(self.getrandbytes(32), "big")))


def stream(seed_hex: str, label: str) -> Stream:
    """The stream of ``seed_hex`` under the fixed label ``label`` (see ``LABELS``)."""
    return Stream(seed_hex, label)
