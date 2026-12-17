"""The seal client (SEAL.md): pinned parameters, the drand and NIST beacons,
the seed and its labelled streams, and the schedule arithmetic.

Modules:

- ``seal.params``   -- the ``<!-- seal-parameters -->`` block of SEAL.md and THRESHOLDS.toml.
- ``seal.drand``    -- chain check, round arithmetic, BLS verification, fetching (section 3).
- ``seal.nist``     -- the NIST Randomness Beacon 2.0 fallback (section 4).
- ``seal.seed``     -- seed derivation (section 5), role instants, and the seed streams (section 2, step 3b).
- ``seal.schedule`` -- the lattice, role weeks, windows, cutoffs and settle window (sections 1, 2 and 4).
- ``seal.errors``   -- ``SealError``.
"""

from seal.errors import SealError

__all__ = ["SealError"]
