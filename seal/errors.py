"""The one exception the seal client raises (SEAL.md sections 3 to 5).

Every refusal carries a short machine-readable ``reason`` (for example
``signature_invalid`` or ``chain_hash_mismatch``) and a human ``detail``, so a
caller such as the ``settle`` workflow can log which check failed without
parsing prose.
"""


class SealError(Exception):
    """A seal check failed or a seal input was refused.

    ``SealError("reason")`` and ``SealError("reason", "detail")`` are both
    accepted; ``reason`` is the stable code, ``detail`` the explanation.
    """

    def __init__(self, reason: str, detail: str = "") -> None:
        super().__init__(f"{reason}: {detail}" if detail else reason)
        self.reason = reason
        self.detail = detail
