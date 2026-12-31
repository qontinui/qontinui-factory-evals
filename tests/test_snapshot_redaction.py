"""weekly/snapshot.py's redaction rules, string by string, over the stand-in scanner (tests/scanner_stub.py).

The whole procedure (take, status, verify, redact, scan) is exercised in tests/snapshot_fixes.py. Every address here is
made up, and written in two halves.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

REPO = Path(__file__).resolve().parent.parent


def load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


snap = load("weekly_snapshot_redaction", REPO / "weekly" / "snapshot.py")
scan = load("scanner_stub", REPO / "tests" / "scanner_stub.py")
A, B, OK = "jo" + "@one-host.com", "al" + "@two-host.org", "desk" + "@allowed-host.com"
ALLOW = {hashlib.sha256(OK.encode()).hexdigest()}


def redact(value):
    counts = {"changed": 0, "withheld": 0}
    return snap.redact_value(scan, ALLOW, value, counts), counts


@pytest.mark.parametrize("text, want", [
    ("no address, only @ and 100%", "no address, only @ and 100%"),
    (f"{OK} and n@example.com", f"{OK} and n@example.com"),
    (f"{A} {B} {A}", "[EMAIL-1] [EMAIL-2] [EMAIL-1]"),
    (A.upper() + " " + A, "[EMAIL-1] [EMAIL-1]"),
    (f"{A}.", "[EMAIL-1]."),
    (f"{A}.2026-12", "[EMAIL-1].2026-12"),
    (A.replace("@", "%40"), "[EMAIL-1]"),
    (A.replace("@", "%2540"), "[EMAIL-1]"),
    (f"[EMAIL-3] {A}", "[EMAIL-3] [EMAIL-4]"),
    (f"{A} beside {OK}", f"[EMAIL-1] beside {OK}"),
    (f"é \ud800 {A} é", "é \ud800 [EMAIL-1] é"),
])
def test_a_string_is_redacted_by_the_scanners_answer(text, want):
    got, counts = redact(text)
    assert got == want
    assert counts == {"changed": int(text != want), "withheld": 0}
    assert redact(got) == (want, {"changed": 0, "withheld": 0}), "a redacted string redacts to itself"


def test_an_allowed_address_after_a_newline_is_read_as_the_file_holds_it():
    # A JSON file writes the newline as \n, whose n joins the local part: the scanner then refuses an address that is
    # not the allowed one, so every address of the string is replaced.
    assert redact(f"x\n{OK}")[0] == "x\n[EMAIL-1]"


def test_a_string_no_replacement_clears_is_withheld_whole():
    stubborn = SimpleNamespace(**{**vars(scan), "address_matches": lambda text, pct40=False: iter(())})
    counts = {"changed": 0, "withheld": 0}
    assert snap.redact_string(stubborn, ALLOW, f"to {A}", counts) == snap.WITHHELD
    assert counts == {"changed": 1, "withheld": 1}


def test_names_that_redact_to_one_are_kept_apart():
    got, _ = redact({A: 1, B: 2, "[EMAIL-1]": 3, "n": {A: [A, None, 4.5, True]}})
    assert got == {"[EMAIL-1]": 3, "[EMAIL-1]#2": 2, "[EMAIL-1]#3": 1, "n": {"[EMAIL-1]": ["[EMAIL-1]", None, 4.5, True]}}


def test_the_redacted_forms_pass_the_scan_in_either_json_spelling():
    got, _ = redact([f"x\n{A}", f"\t{B}\n{A}", f"é{A}"])
    for ascii_only in (True, False):
        assert snap.refused_in(scan, ALLOW, json.dumps(got, ensure_ascii=ascii_only).encode(), "f.json") == 0


def manifest(**redaction):
    field = {"ran": True, "repo": snap.RULES_REPO, "commit": "a" * 40,
             "scanner": {"path": snap.SCANNER_PATH, "sha256": "b" * 64},
             "allowlist": {"path": snap.ALLOWLIST_PATH, "sha256": "c" * 64},
             "files": {"manifest.json": {"changed": 0, "withheld": 0}, "tips.jsonl.gz": {"changed": 1, "withheld": 0}}}
    return {"files": {"tips": {"path": "tips.jsonl.gz"}, "edges": {"path": None}}, "redaction": {**field, **redaction}}


def test_a_redaction_field_names_its_rules_and_every_file():
    procedure = {"repo": snap.EVALS_REPO, "commit": "a" * 40, "path": snap.PROCEDURE_PATH, "sha256": "b" * 64}
    assert snap.redaction_problem(manifest()) is None
    assert snap.redaction_problem(manifest(procedure=procedure, seed_manifest_sha256="d" * 64)) is None
    for bad in ({"ran": False}, {"repo": "o/r"}, {"commit": "a" * 12}, {"scanner": {"path": snap.SCANNER_PATH}},
                {"allowlist": None}, {"files": {}}, {"files": {"manifest.json": {"changed": -1, "withheld": 0}}}):
        assert next(iter(bad)) in str(snap.redaction_problem(manifest(**bad))), bad
    # A rewritten snapshot names both the procedure that rewrote it and the hash it replaced.
    assert "seed_manifest_sha256" in str(snap.redaction_problem(manifest(procedure=procedure)))
    assert "procedure" in str(snap.redaction_problem(manifest(seed_manifest_sha256="d" * 64)))


RULES = (REPO / "tests" / "scanner_stub.py").read_bytes()


@pytest.mark.parametrize("child, said", [
    ("import time; time.sleep(60)", "gave none in"),
    ("print('{\"refused\": 1', end='')", "ended without an answer"),
    ("print('{\"refused\": 1')", "not one"),
    ("print('[1]')", "not one"),
    ("print('{\"values\": []}')", "not one"),
    ("print('{\"error\": \"KeyError\"}')", "raised KeyError"),
])
def test_a_process_that_does_not_answer_is_a_rules_error(monkeypatch, tmp_path, child, said):
    monkeypatch.setattr(snap, "RULES_CHILD", child)
    monkeypatch.setattr(snap, "ANSWER_SECONDS", 0.5 if "sleep" in child else 30)
    rules = snap.Rules("a" * 40, RULES, b"")
    try:
        with pytest.raises(snap.RulesError, match=said):
            rules.answer("refused")
    finally:
        rules.close()


def test_a_slug_that_changed_changes_the_digest_of_the_walks_that_served_it():
    rows = [{"slug": f"ask-{A}"}, {"slug": "other"}]
    was = snap.slug_digest(rows)
    entry = {"detail_slugs_sha256": was, "detail_reconciliation": [
        {"attempt": 1, "walks": [{"walked": 1, "slugs_sha256": "e" * 64}]},
        {"attempt": 2, "walks": [{"walked": 2, "slugs_sha256": was}, {"walked": 2, "slugs_sha256": was}]}]}
    after = redact(rows)[0]
    fields = snap.restated("work-units", entry, after)
    now = snap.slug_digest(after)
    assert now != was and fields["detail_slugs_sha256"] == now
    assert [[w["slugs_sha256"] for w in a["walks"]] for a in fields["detail_reconciliation"]] == [[None], [now, now]]
    assert "detail_reconciliation" not in snap.restated("work-units", entry, rows)


def test_a_write_the_process_never_reads_ends_at_the_deadline(monkeypatch):
    monkeypatch.setattr(snap, "RULES_CHILD", "import time; time.sleep(60)")
    monkeypatch.setattr(snap, "ANSWER_SECONDS", 0.5)
    rules = snap.Rules("a" * 40, RULES, b"")
    try:
        with pytest.raises(snap.RulesError, match="process is gone"):
            rules.ask({"values": ["x" * 4_000_000]}, "values")
    finally:
        rules.close()


def test_the_process_is_given_no_variable_that_could_hold_a_credential(monkeypatch):
    monkeypatch.setenv("COORD_DEVICE_JWT", "a-made-up-token")
    monkeypatch.setattr(snap, "RULES_CHILD", "import json, os; print(json.dumps({'env': sorted(os.environ)}))")
    rules = snap.Rules("a" * 40, RULES, b"")
    try:
        held = set(rules.answer("env")["env"])
    finally:
        rules.close()
    assert held <= {"PATH", "LANG", "LC_ALL", "LC_CTYPE", "TMPDIR", "SYSTEMROOT"}


def test_a_file_the_scanner_did_not_read_is_not_one_it_passed():
    unread = SimpleNamespace(**{**vars(scan), "Coverage": lambda: SimpleNamespace(binary=1, members_not_read=0)})
    with pytest.raises(ValueError, match="did not read the whole file"):
        snap.refused_in(unread, ALLOW, b"text", "f.bin")


def test_a_unit_whose_slug_was_redacted_is_not_asked_for():
    assert snap.compare_redacted_unit(None, "u3 [EMAIL-1]", {})[0] == "NOTE"
