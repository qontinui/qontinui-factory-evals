"""SEAL.md's pinned parameters and THRESHOLDS.toml (SEAL.md section 1).

The client reads its parameters from the ``<!-- seal-parameters -->`` toml
block of SEAL.md and from nowhere else, so a changed parameter is a changed
SEAL.md, whose sha256 the definitions registration names (section 2, step 5).
The block is located exactly as ``tests/test_seal.py`` locates it.
"""

import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SEAL_PATH = ROOT / "SEAL.md"
THRESHOLDS_PATH = ROOT / "THRESHOLDS.toml"

PARAMETERS_MARKER = "<!-- seal-parameters -->\n```toml\n"
PARAMETERS_END = "\n```\n"


def parse_seal_parameters(text: str) -> dict:
    """Parse the toml block that follows the seal-parameters marker in SEAL.md's text."""
    start = text.index(PARAMETERS_MARKER) + len(PARAMETERS_MARKER)
    end = text.index(PARAMETERS_END, start)
    return tomllib.loads(text[start:end])


def load_seal_params(path: Path | str = SEAL_PATH) -> dict:
    """Read SEAL.md (UTF-8) and return its pinned parameters as a dict of tables.

    The tables are ``drand``, ``nist``, ``run``, ``freeze``, ``seed`` and
    ``vectors`` (SEAL.md section 1).
    """
    return parse_seal_parameters(Path(path).read_text(encoding="utf-8"))


def load_thresholds(path: Path | str = THRESHOLDS_PATH) -> dict:
    """Read THRESHOLDS.toml and return it as a dict."""
    with Path(path).open("rb") as handle:
        return tomllib.load(handle)


def table(p: dict, name: str) -> dict:
    """Return table ``name`` of the seal parameters ``p``.

    ``p`` may be the whole parameter dict (as ``load_seal_params`` returns it)
    or already that table, so functions documented as taking ``p`` accept
    either.
    """
    if name in p and isinstance(p[name], dict):
        return p[name]
    return p
