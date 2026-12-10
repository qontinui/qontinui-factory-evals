"""pins/ratified.py: each of the four states of DEFINITIONS.md section 2."""

from __future__ import annotations

import json

from pins import ratified

Q1 = ratified.FIRST_QUESTION
Q2 = "11111111-2222-4333-8444-555555555555"
DOCS = {name: {"version": v, "sha256": sha} for name, (v, sha) in ratified.SET_2026_12_07.items()}


def reads(*answers, docs=DOCS, extra_questions=()):
    qs = [{"id": Q1, "set": {k: list(v) for k, v in ratified.SET_2026_12_07.items()}, "answer": answers[0]}]
    qs += list(extra_questions)
    return {"owner_tenant": "t", "documents": docs, "questions": qs}


def test_pending_reads_in_session():
    r = ratified.decide(reads({"status": "pending"}))
    assert r["state"] == ratified.IN_SESSION and r["drift"] == 0


def test_answered_b_reads_in_session():
    assert ratified.decide(reads({"status": "answered", "response": "B", "answered_by": "unknown"}))["state"] \
        == ratified.IN_SESSION


def test_a_through_the_respond_door_is_not_proven():
    r = ratified.decide(reads({"status": "answered", "response": "A", "answered_by": "unknown"}))
    assert r["state"] == ratified.NOT_PROVEN


def test_a_through_sso_is_proven():
    # coord's respond-sso door records the operator's email.
    r = ratified.decide(reads({"status": "answered", "response": "A", "answered_by": "op@example.com"}))
    assert r["state"] == ratified.PROVEN


def test_a_from_a_machine_actor_is_not_proven():
    r = ratified.decide(reads({"status": "answered", "response": "A", "answered_by": "agent:abc"}))
    assert r["state"] == ratified.NOT_PROVEN


def test_unrecognised_or_empty_door_record_is_unknown():
    for who in ("", "sso:someone", "user:x"):
        r = ratified.decide(reads({"status": "answered", "response": "A", "answered_by": who}))
        assert r["state"] == ratified.UNKNOWN, who


def test_withdrawn_question_is_unknown():
    assert ratified.decide(reads({"status": "withdrawn"}))["state"] == ratified.UNKNOWN


def test_unparseable_question_line_is_unknown():
    qs = ratified.parse_status("ratification-question: 5610F541-18AB-40A0-BA00-DA40C30EA939 note\n")
    assert qs[-1]["unparseable"]
    r = ratified.decide({"documents": DOCS, "questions": [
        {**qs[0], "answer": {"status": "pending"}}, {**qs[-1], "answer": None}]})
    assert r["state"] == ratified.UNKNOWN


def test_unreadable_answer_is_unknown():
    assert ratified.decide(reads(None))["state"] == ratified.UNKNOWN


def test_no_question_is_unknown():
    assert ratified.decide({"questions": []})["state"] == ratified.UNKNOWN


def test_absent_door_record_is_unknown():
    assert ratified.decide(reads({"status": "answered", "response": "A"}))["state"] == ratified.UNKNOWN


def test_answer_neither_a_nor_b_is_unknown():
    assert ratified.decide(reads({"status": "answered", "response": "C", "answered_by": "unknown"}))["state"] \
        == ratified.UNKNOWN


def test_newest_a_ratifying_another_horizon_version_is_unknown():
    later = {"id": Q2, "set": {"success_metric/autonomous-task-horizon": [2, "a" * 64]},
             "answer": {"status": "answered", "response": "A", "answered_by": "unknown"}}
    r = ratified.decide(reads({"status": "pending"}, extra_questions=[later]))
    assert r["state"] == ratified.UNKNOWN


def test_drift_counts_edits_since_ratification():
    docs = dict(DOCS)
    docs["initiative/current-initiative"] = {"version": 25, "sha256": "b" * 64}
    r = ratified.decide(reads({"status": "pending"}, docs=docs))
    assert r["drift"] == 3
    assert r["documents"]["initiative/current-initiative"]["body_matches"] is False


def test_unreadable_document_makes_drift_unknown():
    docs = dict(DOCS)
    docs["product_intent/vision"] = None
    assert ratified.decide(reads({"status": "pending"}, docs=docs))["drift"] is None


def test_status_lines_are_parsed_in_order():
    text = (f"registration: x\nratification-question: {Q2} "
            f"set=success_metric/autonomous-task-horizon@1:{'c' * 64}\n"
            "ratification-question: 22222222-2222-4222-8222-222222222222\n")
    qs = ratified.parse_status(text)
    assert [q["id"] for q in qs] == [Q1, Q2, "22222222-2222-4222-8222-222222222222"]
    assert qs[1]["set"] == {"success_metric/autonomous-task-horizon": [1, "c" * 64]}
    assert qs[2]["set"] is None


def test_cli_offline(tmp_path):
    p = tmp_path / "reads.json"
    p.write_text(json.dumps(reads({"status": "pending"})))
    out = tmp_path / "pins.json"
    assert ratified.main(["--reads", str(p), "--out", str(out)]) == 0
    assert json.loads(out.read_text())["state"] == ratified.IN_SESSION


def test_publish_payload_keeps_its_identity():
    from horizon import publish
    p = publish.payload("body\n", "2026-12")
    assert p["source_repo"] == "qontinui-dev-notes/ledgers/horizon"
    assert p["slug"] == "factory-horizon-2026-12" and p["kind"] == "investigation_report"
    assert set(p) >= {"title", "status", "body", "content_sha256", "work_unit_slug", "intent_refs"}
    import pytest
    with pytest.raises(ValueError):
        publish.payload("x", "2026-1")


def test_publish_refuses_a_mismatching_read_back(tmp_path, monkeypatch, capsys):
    from horizon import publish
    md = tmp_path / "table.md"
    md.write_text("body\n")
    monkeypatch.setattr(publish, "post", lambda door, body: "id-1")
    monkeypatch.setattr(publish, "read_back", lambda door, i: "0" * 64)
    assert publish.main([str(md), "--month", "2026-12"]) == 1
    sent = {}
    monkeypatch.setattr(publish, "read_back", lambda door, i: sent["sha"])
    monkeypatch.setattr(publish, "post", lambda door, body: sent.update(sha=body["content_sha256"]) or "id-2")
    assert publish.main([str(md), "--month", "2026-12"]) == 0
    assert "PUBLISHED id-2" in capsys.readouterr().out
