"""Dokumentliste und Detailansicht: wenige Abfragen, Liste ohne Felder der Detailansicht."""

from test_duplicates import _up


def _statements(app, person, monkeypatch, url: str) -> int:
    """Zahl der SQL-Abfragen für einen Aufruf."""
    seen = []
    db = app.state.ctx.db
    connect = type(db)._connect

    def traced(self):
        conn = connect(self)
        conn.set_trace_callback(seen.append)
        return conn
    monkeypatch.setattr(type(db), "_connect", traced)
    assert person.client.get(url).status_code == 200
    monkeypatch.undo()
    return len(seen)


def test_query_count_does_not_grow_with_documents(app, admin, monkeypatch):
    first = admin.upload("private").json()["id"]
    app.state.ctx.ocr.wait(60)
    urls = ("/api/docs", f"/api/docs/{first}", "/api/docs/overview")
    before = [_statements(app, admin, monkeypatch, u) for u in urls]
    for i in range(4):
        admin.upload("shared")
    app.state.ctx.ocr.wait(60)
    assert [_statements(app, admin, monkeypatch, u) for u in urls] == before


def test_list_leaves_out_detail_fields_only(app, family):
    admin, anna = family
    ids = [_up(anna, (1, 2, 3))["id"], _up(admin, (4, 5, 6), "private")["id"]]
    app.state.ctx.ocr.wait(60)
    listed = {d["id"]: d for d in admin.client.get("/api/docs").json()["documents"]}
    for doc_id in ids:
        d = admin.client.get(f"/api/docs/{doc_id}").json()
        del d["text"], d["duplicates"]
        for key in ("items", "extracted", "hashes"):
            assert key in d["meta"] and key not in listed[doc_id]["meta"]
            del d["meta"][key]
        short = {k: v for k, v in listed[doc_id].items() if k not in ("duplicates", "same_file")}
        assert short == d


def test_same_file_shown_in_detail_only_if_visible(app, family):
    """Gleiche Datei privat bei zwei Personen und geteilt: jeder sieht nur, was er sehen darf."""
    admin, anna = family
    mine = _up(admin, (7, 8, 9), "private")["id"]
    shared = _up(anna, (7, 8, 9), "shared")["id"]
    r = admin.client.get(f"/api/docs/{mine}").json()["duplicates"]
    assert [(d["id"], d["title"], d["doc_type"], d["same_file"]) for d in r] == [(shared, "", "Sonstiges", True)]  # die App zeigt die Art in ihrer Sprache
    assert anna.client.get(f"/api/docs/{shared}").json()["duplicates"] == []


def test_detail_restarts_open_job(app, admin, monkeypatch):
    """Nach einem Neustart kann auch die Detailansicht die Texterkennung wieder anstoßen."""
    ctx = app.state.ctx
    enqueue = ctx.ocr.enqueue
    monkeypatch.setattr(ctx.ocr, "enqueue", lambda *a, **k: None)
    doc_id = admin.upload("private").json()["id"]
    monkeypatch.setattr(ctx.ocr, "enqueue", enqueue)
    assert admin.client.get(f"/api/docs/{doc_id}").json()["ocr_status"] == "pending"
    ctx.ocr.wait(60)
    assert admin.client.get(f"/api/docs/{doc_id}").json()["ocr_status"] == "done"


def test_finished_document_is_not_read_again(app, admin, monkeypatch):
    """Die Ansicht fragt alle paar Sekunden nach und kann einen eben erledigten Auftrag nochmals einstellen."""
    from app import ocr
    read = []
    monkeypatch.setattr(ocr, "recognize", lambda pages, **_: read.append(1) or "SPAR")
    ctx = app.state.ctx
    jobs = []
    enqueue = ctx.ocr.enqueue
    monkeypatch.setattr(ctx.ocr, "enqueue", lambda *a, **k: jobs.append(a))
    admin.upload("private")
    for _ in range(2):
        enqueue(*jobs[0])
        ctx.ocr.wait(60)
    assert read == [1]
