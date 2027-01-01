# tests/infra/test_fetch_candidate_storage.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
from __future__ import annotations

import sqlite3
import threading
import pytest

from core.infra.db.fetch_candidates import add_event, admit_batch, claim, eligible, freeze_stage, read_candidate, read_record
from core.infra.db.fetch_traces import read_fetch_trace, replace_fetch_trace
from core.infra.db.schema import SCHEMA_SQL


def _conn() -> sqlite3.Connection:
    c = sqlite3.connect(":memory:"); c.row_factory = sqlite3.Row; c.executescript(SCHEMA_SQL)
    c.execute("INSERT INTO operational_references(ref_id,ref_number,provenance_kind,parse_ref_id,note_id,answer_id,created_at) VALUES('r1',1,'raw_parse','r1',NULL,NULL,'t')")
    c.execute("INSERT INTO operational_references(ref_id,ref_number,provenance_kind,parse_ref_id,note_id,answer_id,created_at) VALUES('r2',2,'raw_parse','r2',NULL,NULL,'t')")
    c.execute("INSERT INTO fetch_attempts(ref_id,outcome,challenge_blocked,paywalled,created_at) VALUES('r1','x',0,0,'t')")
    c.execute("INSERT INTO fetch_attempts(ref_id,outcome,challenge_blocked,paywalled,created_at) VALUES('r2','x',0,0,'t')")
    return c


def _candidate(**kw: object) -> dict:
    d = {"method":"landing", "url":"https://a.test/p", "kind":"pdf", "queue_index":1, "batch_index":2,
         "content_version":None, "url_aliases":[], "candidate_keys":["k"],
         "identity_context":{"title":None,"year":2020,"authors":[],"identifiers":{}}, "identity_contexts":[]}
    d.update(kw); return d


def _frozen(c: sqlite3.Connection, ref="r1", candidate=None) -> int:
    return freeze_stage(c, ref, "published", {"doi":"10/x"}, [candidate or _candidate()])[0]

def _deadline(c: sqlite3.Connection, cid: int) -> int:
    candidate = read_candidate(c, cid)
    ref_id = c.execute("""SELECT p.ref_id FROM fetch_frozen_candidates c
        JOIN fetch_candidate_stage_freezes s ON s.stage_freeze_id=c.stage_freeze_id
        JOIN fetch_candidate_plans p ON p.plan_id=s.plan_id
        WHERE c.frozen_candidate_id=?""", (cid,)).fetchone()[0]
    cur = c.execute("""INSERT INTO fetch_attempts(ref_id,method,url,kind,outcome,reason,
        challenge_blocked,paywalled,created_at) VALUES(?,?,?,?,?, ?,0,0,'t')""",
        (ref_id, candidate["method"], candidate["url"], candidate["kind"], "deadline_exceeded", "deadline"))
    attempt_id = int(cur.lastrowid)
    replace_fetch_trace(c, attempt_id, {"queue_index": candidate["queue_index"],
        "batch_index": candidate["batch_index"], "method": candidate["method"],
        "url": candidate["url"], "kind": candidate["kind"], "outcome":"deadline_exceeded",
        "request":"none", "reason":"deadline", "frozen_candidate_id":cid})
    return attempt_id


def _no_request(
    c: sqlite3.Connection,
    cid: int,
    outcome: str = "rate_limit_deferred",
    *,
    reason_code: str | None = None,
) -> int:
    candidate = read_candidate(c, cid)
    ref_id = c.execute("""SELECT p.ref_id FROM fetch_frozen_candidates c
        JOIN fetch_candidate_stage_freezes s ON s.stage_freeze_id=c.stage_freeze_id
        JOIN fetch_candidate_plans p ON p.plan_id=s.plan_id
        WHERE c.frozen_candidate_id=?""", (cid,)).fetchone()[0]
    cur = c.execute("""INSERT INTO fetch_attempts(ref_id,method,url,kind,outcome,reason,
        challenge_blocked,paywalled,created_at) VALUES(?,?,?,?,?, ?,0,0,'t')""",
        (ref_id, candidate["method"], candidate["url"], candidate["kind"], outcome, outcome))
    attempt_id = int(cur.lastrowid)
    replace_fetch_trace(c, attempt_id, {"queue_index": candidate["queue_index"],
        "batch_index": candidate["batch_index"], "method": candidate["method"],
        "url": candidate["url"], "kind": candidate["kind"], "outcome": outcome,
        "request":"none", "reason":outcome, "reason_code":reason_code or outcome,
        "frozen_candidate_id":cid})
    return attempt_id


def _requested(c: sqlite3.Connection, cid: int) -> int:
    candidate = read_candidate(c, cid)
    ref_id = c.execute("""SELECT p.ref_id FROM fetch_frozen_candidates c
        JOIN fetch_candidate_stage_freezes s ON s.stage_freeze_id=c.stage_freeze_id
        JOIN fetch_candidate_plans p ON p.plan_id=s.plan_id
        WHERE c.frozen_candidate_id=?""", (cid,)).fetchone()[0]
    cur = c.execute("""INSERT INTO fetch_attempts(ref_id,method,url,kind,final_url,status_code,
        content_type,outcome,reason,challenge_blocked,paywalled,created_at)
        VALUES(?,?,?,?,?,?,?, ?,?,0,0,'t')""",
        (ref_id, candidate["method"], candidate["url"], candidate["kind"], candidate["url"],
         503, "text/html", "http_error", "failed"))
    attempt_id = int(cur.lastrowid)
    replace_fetch_trace(c, attempt_id, {"queue_index": candidate["queue_index"],
        "batch_index": candidate["batch_index"], "method": candidate["method"],
        "url": candidate["url"], "kind": candidate["kind"], "outcome":"http_error",
        "status": 503, "final_url": candidate["url"], "content_type":"text/html",
        "reason":"failed", "frozen_candidate_id":cid})
    return attempt_id


def test_maximal_and_minimal_candidate_roundtrip_preserves_presence():
    c = _conn(); maximal = _candidate(content_version="v1", fallback_stage="oa", candidate_key="ck", referer="x", profile="p", strategy="s", url_aliases=["u"], candidate_keys=["k","k2"], provenance=["api"], discovery_reasons=["doi"], identity_context={"title":"T","year":2020,"authors":["A"],"identifiers":{"doi":"10/x"}}, identity_contexts=[{"title":"T2","year":"2020","authors":["B"],"identifiers":{"pmid":"1"}}])
    minimal = {"method":"landing", "url":"https://a.test/min", "kind":"pdf", "queue_index":3, "batch_index":0}
    ids = freeze_stage(c, "r1", "published", {"doi":"10/x"}, [maximal, minimal])
    assert read_candidate(c, ids[0]) == maximal and read_candidate(c, ids[1]) == minimal


def test_unknown_fields_malformed_types_and_stage_labels_rejected():
    c = _conn()
    with pytest.raises(ValueError): freeze_stage(c,"r1","unknown",{},[_candidate()])
    with pytest.raises(ValueError): freeze_stage(c,"r1","published",{},[_candidate(extra=True)])
    with pytest.raises(ValueError): freeze_stage(c,"r1","published",{},[_candidate(queue_index="1")])
    with pytest.raises(ValueError): freeze_stage(c,"r1","published",{},[_candidate(identity_context={"bad":1})])

def test_arxiv_html_flag_is_strict_and_round_trips_as_bool():
    from core.resolve.providers import arxiv
    source = arxiv.candidate_items({"doi": "10.48550/arXiv.1706.03762"})[1]
    source = {key: source[key] for key in ("method", "url", "kind", "content_version", "official_arxiv_html", "identity_context")}
    source.update(queue_index=4, batch_index=0)
    c = _conn(); cid = _frozen(c, candidate=source)
    stored = read_candidate(c, cid)
    assert stored["official_arxiv_html"] is True
    false_id = _frozen(c, candidate={**source, "url": "https://arxiv.org/html/other", "official_arxiv_html": False, "queue_index": 5})
    assert read_candidate(c, false_id)["official_arxiv_html"] is False
    for index, value in enumerate((None, 0, 1, "true"), start=10):
        with pytest.raises(ValueError): freeze_stage(c, "r1", "preprint", {}, [{**source, "queue_index": index, "official_arxiv_html": value}])


def test_cited_landing_provenance_is_paired_strict_and_round_trips():
    c = _conn()
    source = _candidate(
        cited_landing_pdf=True,
        cited_landing_url="https://a.test/cited-landing",
    )
    candidate_id = _frozen(c, candidate=source)
    assert read_candidate(c, candidate_id) == source
    c.execute("DROP TRIGGER fetch_frozen_candidates_no_update")
    with pytest.raises(sqlite3.IntegrityError):
        c.execute(
            "UPDATE fetch_frozen_candidates SET cited_landing_pdf=0 WHERE frozen_candidate_id=?",
            (candidate_id,),
        )
    with pytest.raises(sqlite3.IntegrityError):
        c.execute(
            "UPDATE fetch_frozen_candidates SET cited_landing_pdf=NULL WHERE frozen_candidate_id=?",
            (candidate_id,),
        )
    with pytest.raises(sqlite3.IntegrityError):
        c.execute(
            "UPDATE fetch_frozen_candidates SET cited_landing_url=NULL WHERE frozen_candidate_id=?",
            (candidate_id,),
        )
    malformed = (
        {"cited_landing_pdf": True},
        {"cited_landing_url": "https://a.test/cited-landing"},
        {"cited_landing_pdf": False, "cited_landing_url": "https://a.test/cited-landing"},
        {"cited_landing_pdf": None, "cited_landing_url": "https://a.test/cited-landing"},
        {"cited_landing_pdf": True, "cited_landing_url": None},
        {"cited_landing_pdf": True, "cited_landing_url": ""},
        {"cited_landing_pdf": True, "cited_landing_url": "  "},
        {"cited_landing_pdf": 1, "cited_landing_url": "https://a.test/cited-landing"},
        {"cited_landing_pdf": True, "cited_landing_url": 1},
    )
    for queue_index, facts in enumerate(malformed, start=2):
        with pytest.raises(ValueError):
            freeze_stage(c, "r1", "preprint", {}, [{**_candidate(queue_index=queue_index), **facts}])


def test_stage_generations_replay_context_and_corruption_detection():
    c = _conn(); first = _frozen(c); second = freeze_stage(c,"r1","published",{"doi":"10/x"},[_candidate(url="https://a.test/q")])[0]
    assert first != second and freeze_stage(c,"r1","published",{"doi":"10/x"},[_candidate()]) == [first]
    with pytest.raises(ValueError): freeze_stage(c,"r1","published",{"doi":"other"},[_candidate()])
    c.execute("DROP TRIGGER fetch_frozen_candidates_no_update")
    c.execute("UPDATE fetch_frozen_candidates SET candidate_fingerprint=? WHERE frozen_candidate_id=?",("0"*64,first))
    with pytest.raises(RuntimeError):
        freeze_stage(c,"r1","published",{"doi":"10/x"},[_candidate()])
    with pytest.raises(RuntimeError): read_record(c,first)


def test_sql_hash_constraints_and_no_payload_columns():
    c = _conn(); cid = _frozen(c)
    for table, col in (("fetch_candidate_plans","context_fingerprint"),("fetch_candidate_plans","plan_fingerprint"),("fetch_candidate_stage_freezes","stage_fingerprint"),("fetch_frozen_candidates","candidate_fingerprint")):
        row=c.execute(f"SELECT rowid FROM {table} LIMIT 1").fetchone()
        with pytest.raises(sqlite3.IntegrityError): c.execute(f"UPDATE {table} SET {col}=? WHERE rowid=?",("A"*64,row[0]))
    for table in ("fetch_candidate_plans","fetch_candidate_stage_freezes","fetch_frozen_candidates"):
        assert not any(x[1].lower().find("payload")>=0 or x[1].lower().find("json")>=0 or x[1].lower().find("blob")>=0 for x in c.execute(f"PRAGMA table_info({table})"))


def test_candidate_tables_reject_update_and_delete():
    c = _conn()
    cid = _frozen(
        c,
        candidate=_candidate(
            identity_context={
                "authors": ["A"],
                "identifiers": {"doi": "10/x"},
            }
        ),
    )
    add_event(c, cid, "deadline_skipped", fetch_attempt_id=_deadline(c,cid), reason_code="deadline_exceeded", reason_detail="deadline")
    tables = (
        "fetch_candidate_plans",
        "fetch_candidate_stage_freezes",
        "fetch_frozen_candidates",
        "fetch_frozen_candidate_strings",
        "fetch_frozen_candidate_contexts",
        "fetch_frozen_candidate_context_authors",
        "fetch_frozen_candidate_context_identifiers",
        "fetch_frozen_candidate_events",
    )
    for table in tables:
        with pytest.raises(sqlite3.IntegrityError):
            c.execute(f"UPDATE {table} SET rowid=rowid")
        with pytest.raises(sqlite3.IntegrityError):
            c.execute(f"DELETE FROM {table}")


def test_batch_admission_is_idempotent_and_atomic():
    c=_conn(); ids=freeze_stage(c,"r1","published",{},[_candidate(),_candidate(queue_index=2)])
    assert admit_batch(c,ids) is True and admit_batch(c,ids) is False


def test_only_unadmitted_deadline_candidate_is_eligible():
    c=_conn(); cid=_frozen(c)
    assert claim(c,cid) is False
    with pytest.raises(ValueError): add_event(c,cid,"retry_claimed")
    add_event(c,cid,"deadline_skipped",fetch_attempt_id=_deadline(c,cid),reason_code="deadline_exceeded",reason_detail="deadline"); assert eligible(c)==[cid]; assert claim(c,cid) is True; assert eligible(c)==[]


def test_admitted_candidate_ignores_cross_reference_execution_trace():
    c = _conn()
    cid = _frozen(c)
    assert admit_batch(c, [cid]) is True
    attempt_id = _requested(c, cid)
    c.execute("UPDATE fetch_attempts SET ref_id='r2' WHERE fetch_attempt_id=?", (attempt_id,))

    assert eligible(c) == [cid]
    assert claim(c, cid) is True


def test_retry_completion_rejects_no_request_trace_and_invalidates_it():
    c = _conn(); cid = _frozen(c)
    add_event(c, cid, "deadline_skipped", fetch_attempt_id=_deadline(c, cid),
              reason_code="deadline_exceeded", reason_detail="deadline")
    assert claim(c, cid) is True
    attempt_id = _no_request(c, cid)
    with pytest.raises(ValueError):
        add_event(c, cid, "retry_completed", fetch_attempt_id=attempt_id)
    assert add_event(c, cid, "retry_invalidated", fetch_attempt_id=attempt_id,
                     reason_code="replay_request_not_issued",
                     reason_detail="signed URL expired")
    assert eligible(c) == []


def test_retry_deferred_requires_an_exact_host_cooldown_trace():
    c = _conn(); cid = _frozen(c)
    add_event(c, cid, "deadline_skipped", fetch_attempt_id=_deadline(c, cid),
              reason_code="deadline_exceeded", reason_detail="deadline")
    assert claim(c, cid) is True
    wrong_attempt_id = _no_request(c, cid, outcome="signed_url_expired")
    with pytest.raises(ValueError, match="host cooldown trace"):
        add_event(c, cid, "retry_deferred", fetch_attempt_id=wrong_attempt_id,
                  reason_code="host_cooldown", reason_detail="cooldown")
    cooldown_attempt_id = _no_request(
        c, cid, reason_code="host_cooldown"
    )
    assert add_event(c, cid, "retry_deferred", fetch_attempt_id=cooldown_attempt_id,
                     reason_code="host_cooldown", reason_detail="cooldown")
    assert eligible(c) == [cid]


def test_retry_deferred_persists_for_an_exact_rate_limit_response_trace():
    c = _conn(); cid = _frozen(c)
    add_event(c, cid, "deadline_skipped", fetch_attempt_id=_deadline(c, cid),
              reason_code="deadline_exceeded", reason_detail="deadline")
    assert claim(c, cid) is True
    candidate = read_candidate(c, cid)
    ref_id = c.execute("""SELECT p.ref_id FROM fetch_frozen_candidates c
        JOIN fetch_candidate_stage_freezes s ON s.stage_freeze_id=c.stage_freeze_id
        JOIN fetch_candidate_plans p ON p.plan_id=s.plan_id
        WHERE c.frozen_candidate_id=?""", (cid,)).fetchone()[0]
    attempt_id = int(c.execute("""INSERT INTO fetch_attempts(ref_id,method,url,kind,final_url,status_code,
        content_type,outcome,reason,challenge_blocked,paywalled,created_at)
        VALUES(?,?,?,?,?,?,?, ?,?,0,0,'t')""", (ref_id, candidate["method"], candidate["url"],
        candidate["kind"], candidate["url"], 429, "text/html", "rate_limit_deferred",
        "rate_limit_response")).lastrowid)
    replace_fetch_trace(c, attempt_id, {"queue_index": candidate["queue_index"],
        "batch_index": candidate["batch_index"], "method": candidate["method"],
        "url": candidate["url"], "kind": candidate["kind"], "outcome":"rate_limit_deferred",
        "status": 429, "final_url": candidate["url"], "content_type":"text/html",
        "reason":"rate_limit_response", "reason_code":"rate_limit_response",
        "frozen_candidate_id":cid})
    assert add_event(c, cid, "retry_deferred", fetch_attempt_id=attempt_id,
                     reason_code="rate_limit_response", reason_detail="429")
    assert eligible(c) == [cid]


def test_batch_admission_is_scoped_to_one_stage_freeze_generation():
    c = _conn()
    first_generation = freeze_stage(
        c,
        "r1",
        "published",
        {},
        [
            _candidate(url="https://a.test/first", queue_index=0, batch_index=0),
            _candidate(url="https://a.test/second", queue_index=1, batch_index=0),
        ],
    )
    child = freeze_stage(
        c,
        "r1",
        "published",
        {},
        [_candidate(url="https://a.test/child", queue_index=2, batch_index=0)],
    )[0]
    with pytest.raises(ValueError):
        admit_batch(c, [first_generation[0], child])
    assert admit_batch(c, [child]) is True
    assert admit_batch(c, [child]) is False


def test_claim_is_single_use_across_connections(tmp_path):
    path=tmp_path/"run.sqlite"; a=sqlite3.connect(path); a.row_factory=sqlite3.Row; a.executescript(SCHEMA_SQL)
    a.execute("INSERT INTO operational_references(ref_id,ref_number,provenance_kind,parse_ref_id,note_id,answer_id,created_at) VALUES('r1',1,'raw_parse','r1',NULL,NULL,'t')"); a.execute("INSERT INTO fetch_attempts(ref_id,outcome,challenge_blocked,paywalled,created_at) VALUES('r1','x',0,0,'t')")
    cid=freeze_stage(a,"r1","published",{},[_candidate()])[0]; add_event(a,cid,"deadline_skipped",fetch_attempt_id=_deadline(a,cid),reason_code="deadline_exceeded",reason_detail="deadline"); a.commit(); a.close()
    barrier=threading.Barrier(2); results=[]
    def race():
        conn=sqlite3.connect(path); conn.row_factory=sqlite3.Row
        barrier.wait(); results.append(claim(conn,cid)); conn.commit(); conn.close()
    t1=threading.Thread(target=race); t2=threading.Thread(target=race); t1.start(); t2.start(); t1.join(); t2.join()
    assert results.count(True)==1
    check=sqlite3.connect(path); assert eligible(check)==[]; check.close()


def test_event_lifecycle_is_ordered_ref_bound_and_idempotent():
    c=_conn(); cid=_frozen(c)
    with pytest.raises(ValueError): add_event(c,cid,"retry_completed",fetch_attempt_id=1)
    attempt_id=_deadline(c,cid); add_event(c,cid,"deadline_skipped",fetch_attempt_id=attempt_id,reason_code="deadline_exceeded",reason_detail="deadline"); assert add_event(c,cid,"deadline_skipped",fetch_attempt_id=attempt_id,reason_code="deadline_exceeded",reason_detail="deadline") is False; claim(c,cid)
    assert add_event(c,cid,"retry_completed",fetch_attempt_id=_requested(c,cid)) is True


    with pytest.raises(ValueError): add_event(c,cid,"retry_invalidated",reason_code="x")


def test_deadline_event_requires_the_attempt_trace_to_name_that_candidate():
    c = _conn()
    first = _frozen(c)
    second = freeze_stage(c, "r1", "preprint", {"doi": "10/x"}, [_candidate(url="https://a.test/q")])[0]
    attempt_id = _deadline(c, first)
    with pytest.raises(ValueError):
        add_event(c, second, "deadline_skipped", fetch_attempt_id=attempt_id,
                  reason_code="deadline_exceeded", reason_detail="deadline")
    other_ref = _frozen(c, ref="r2")
    with pytest.raises(ValueError):
        add_event(c, other_ref, "deadline_skipped", fetch_attempt_id=attempt_id,
                  reason_code="deadline_exceeded", reason_detail="deadline")


def test_execution_trace_frozen_candidate_id_roundtrip_and_rejects_invalid_values():
    c = _conn()
    cid = _frozen(c)
    attempt_id = _deadline(c, cid)
    assert read_fetch_trace(c, attempt_id)["frozen_candidate_id"] == cid
    candidate = read_candidate(c, cid)
    base = {"queue_index": candidate["queue_index"], "batch_index": candidate["batch_index"],
            "method": candidate["method"], "url": candidate["url"], "kind": candidate["kind"],
            "outcome": "deadline_exceeded", "request": "none", "reason": "deadline"}
    for invalid in (True, 0, -1, "1", cid + 999):
        with pytest.raises(ValueError):
            replace_fetch_trace(c, attempt_id, {**base, "frozen_candidate_id": invalid})
    other = _frozen(c, ref="r2")
    with pytest.raises(ValueError):
        replace_fetch_trace(c, attempt_id, {**base, "frozen_candidate_id": other})
    c.execute("UPDATE fetch_execution_traces SET frozen_candidate_id=? WHERE fetch_attempt_id=?", (other, attempt_id))
    with pytest.raises(RuntimeError):
        read_fetch_trace(c, attempt_id)


def test_read_record_fails_closed_on_corrupt_event_or_ordinals():
    c=_conn(); cid=_frozen(c); assert read_record(c,cid)["candidate_id"]==cid; add_event(c,cid,"deadline_skipped",fetch_attempt_id=_deadline(c,cid),reason_code="deadline_exceeded",reason_detail="deadline"); assert read_record(c,cid)["events"]
    c.execute("DROP TRIGGER fetch_frozen_candidate_strings_no_update")
    c.execute("UPDATE fetch_frozen_candidate_strings SET item_order=9 WHERE frozen_candidate_id=?",(cid,))
    with pytest.raises(RuntimeError): read_record(c,cid)

    c = _conn(); cid = _frozen(c)
    c.execute(
        "INSERT INTO fetch_frozen_candidate_events(frozen_candidate_id,event_type,fetch_attempt_id,reason_code,reason_detail,created_at) VALUES(?, 'retry_completed', 1, NULL, NULL, 't')",
        (cid,),
    )
    with pytest.raises(RuntimeError): read_record(c,cid)

    c = _conn(); cid = _frozen(c)
    c.execute("DROP TRIGGER IF EXISTS fetch_candidate_stage_freezes_no_update")
    c.execute(
        "UPDATE fetch_candidate_stage_freezes SET stage_fingerprint=? WHERE stage_freeze_id=(SELECT stage_freeze_id FROM fetch_frozen_candidates WHERE frozen_candidate_id=?)",
        ("0" * 64, cid),
    )
    with pytest.raises(RuntimeError): read_record(c,cid)
