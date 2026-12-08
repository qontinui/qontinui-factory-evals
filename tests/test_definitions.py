"""DEFINITIONS.md carries the ratified level verbatim and only names thresholds that exist."""

import hashlib
import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFINITIONS = ROOT / "DEFINITIONS.md"
THRESHOLDS = ROOT / "THRESHOLDS.toml"

RATIFIED_MARKER = "<!-- ratified-body: success_metric/autonomous-task-horizon v1 -->\n"
RATIFIED_SHA256 = "ed8000efa6888c1673e4db612d39fc6a612c70f476542dab4ee3f98048ee7208"

# The ratified set of decision_record/scores-are-read-against-ratified-versions v1.
PINS = {
    "initiative/current-initiative": (
        "22",
        "12e0e055c2e0d1e72e514e62dbae9d065772b76fb93fc00d592dd9f7c2b90e84",
    ),
    "success_metric/autonomous-task-horizon": (
        "1",
        "ed8000efa6888c1673e4db612d39fc6a612c70f476542dab4ee3f98048ee7208",
    ),
    "product_intent/vision": (
        "4",
        "7db77ca3400bc28a9328a806ab0927d58c80b7283720e6327a4f6b015fd718a5",
    ),
    "decision_record/scores-are-read-against-ratified-versions": (
        "1",
        "920397c3a1d0163170b66ae514e5e5c6d63f2aaee282aaddb52c6c00e55f1265",
    ),
}

VERDICT_SLUGS = ["compounding", "improvement-loop", "plateau", "overfit", "unknown"]

# The order of decision in section 9: plateau is decided before condition 3 is
# read, an unresolved condition 2 reads unknown rather than either verdict it
# separates, and unknown closes the set.
DECISION_ORDER = [
    "unknown",
    "plateau",
    "unknown",
    "overfit",
    "compounding",
    "improvement-loop",
    "unknown",
    "unknown",
]

# Section 7: the intake class is the unit's, and every unit has exactly one.
INTAKE_CLASSES = ["held", "drain-class", "not held", "no repository", "unclassified"]

PIN_STATES = [
    "ratified (human proven)",
    "ratified, human not proven",
    "ratified in session, not recorded in coord",
    "pin UNKNOWN",
]

# These THRESHOLDS.toml tables apply to DEFINITIONS.md, so it names every key.
DEFINITIONS_TABLES = ("intervals", "level", "verification", "replay")

# Backticked dotted names that are coord fields, not thresholds.
COORD_FIELDS = {("metadata", "phases"), ("metadata", "repos")}


def _text() -> str:
    return DEFINITIONS.read_text(encoding="utf-8")


def ratified_block(text: str) -> bytes:
    """Return the bytes between the fence after the marker and its closing fence."""
    start = text.index(RATIFIED_MARKER) + len(RATIFIED_MARKER)
    fence_open = "~~~~text\n"
    assert text[start : start + len(fence_open)] == fence_open, "the marker must be followed by the fence"
    body_start = start + len(fence_open)
    body_end = text.index("\n~~~~\n", body_start) + 1
    return text[body_start:body_end].encode("utf-8")


def test_the_ratified_body_is_embedded_byte_for_byte():
    assert hashlib.sha256(ratified_block(_text())).hexdigest() == RATIFIED_SHA256


def test_the_marker_appears_once():
    assert _text().count(RATIFIED_MARKER) == 1


def test_a_changed_body_is_detected():
    text = _text()
    altered = text.replace("28 days of `authored_at`", "29 days of `authored_at`", 1)
    assert altered != text
    assert hashlib.sha256(ratified_block(altered)).hexdigest() != RATIFIED_SHA256


def test_the_pin_table_names_the_ratified_set():
    rows = re.findall(r"^\| `([^`]+)` \| (\d+) \| `([0-9a-f]{64})` \|$", _text(), re.MULTILINE)
    assert {name: (version, digest) for name, version, digest in rows} == PINS


def _between(text: str, start: str, end: str) -> str:
    begin = text.index(start)
    return text[begin : text.index(end, begin)]


def test_the_pin_states_are_exactly_the_four_named():
    section = _between(_text(), "**Pin states.**", "**A note dated 2026-12-08.")
    assert re.findall(r"^- `([^`]+)`:", section, re.MULTILINE) == PIN_STATES


def test_the_dated_note_is_marked_outside_the_definitions():
    assert "**A note dated 2026-12-08. It is not part of the definitions.**" in _text()


def test_the_size_buckets():
    assert "**Buckets:** `1`, `2`, `3`, `4-5`, `6-8`, `9+`." in _text()


def test_the_verdict_table_lists_the_slugs_in_order():
    slugs = re.findall(r"^\| `([a-z-]+)` \| ", _text(), re.MULTILINE)
    verdicts = [slug for slug in slugs if slug in VERDICT_SLUGS]
    assert verdicts == VERDICT_SLUGS


def test_the_order_of_decision():
    section = _between(_text(), "**The order of decision.**", "Rules 1 to 3, 7 and 8")
    assert re.findall(r"^\d+\. `([a-z-]+)`", section, re.MULTILINE) == DECISION_ORDER


def test_an_unresolved_second_gain_has_its_own_reason():
    section = _between(_text(), "**The order of decision.**", "Rules 1 to 3, 7 and 8")
    assert "`unknown`, with reason `second_gain_unresolved`" in section
    assert "condition 2 is unresolved" in section


def test_the_verdict_table_covers_every_verdict_conditions_1_and_2_decide():
    # Section 8: the table gives each outcome's share under each planted truth,
    # so a verdict's false rate is published beside its power.
    section = _between(_text(), "**verdict table**", "- **Selection threat.**")
    for name in ("plateau", "compounding", "improvement-loop", "second_gain_unresolved", "outside_verdict_set"):
        assert f"`{name}`" in section, name
    assert "Monte Carlo standard error" in section


def test_the_out_reasons_are_numbered_and_none_is_dropped():
    section = _between(_text(), "**Out, counted and published.**", "**Membership is frozen.**")
    assert re.findall(r"^  (\d+)\. ", section, re.MULTILINE) == ["1", "2", "3", "4", "5"]


def test_the_intake_classes():
    section = _between(_text(), "**By intake class**", "- **Guards.**")
    assert re.findall(r"^    - `([a-z -]+)`:", section, re.MULTILINE) == INTAKE_CLASSES


def _named() -> list[tuple[str, str]]:
    return re.findall(r"`([a-z_]+)\.([a-z0-9_]+)`", _text())


def test_every_dotted_name_is_a_threshold_or_a_known_coord_field():
    thresholds = tomllib.loads(THRESHOLDS.read_text(encoding="utf-8"))
    named = _named()
    assert named, "DEFINITIONS.md should name the thresholds it applies"
    unknown = [
        f"{s}.{k}"
        for s, k in named
        if (s not in thresholds or k not in thresholds[s]) and (s, k) not in COORD_FIELDS
    ]
    assert unknown == []


def test_every_key_of_the_definitions_tables_is_used():
    thresholds = tomllib.loads(THRESHOLDS.read_text(encoding="utf-8"))
    named = set(_named())
    unused = [
        f"{table}.{key}" for table in DEFINITIONS_TABLES for key in thresholds[table] if (table, key) not in named
    ]
    assert unused == []
