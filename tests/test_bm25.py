"""Unit tests for the BM25 baseline."""

from __future__ import annotations

import pytest

from recruiter.bm25 import BM25, tokenize


def test_tokenize_keeps_tech_terms_and_drops_noise() -> None:
    assert tokenize("[NAME] built Node.js and C++ services, with C# and the FastAPI.") == \
        ["built", "node.js", "c++", "services", "c#", "fastapi"]


def test_rare_term_beats_common_term() -> None:
    docs = {"a": "python sql", "b": "python kubernetes", "c": "python sql", "d": "python sql"}
    ranking = BM25(docs).rank("kubernetes sql")
    assert ranking[0][0] == "b", "kubernetes is in 1 doc, sql in 3: the rarer term should weigh more"


def test_longer_document_is_penalised() -> None:
    docs = {"short": "fastapi", "long": "fastapi " + " ".join(f"filler{i}" for i in range(50)), "x": "other"}
    scores = dict(BM25(docs).rank("fastapi"))
    assert scores["short"] > scores["long"] > 0 == scores["x"]


def test_ties_are_broken_by_id_and_query_repeats_do_not_count() -> None:
    bm = BM25({"b": "sql", "a": "sql", "c": "excel"})
    assert [d for d, _ in bm.rank("sql")] == ["a", "b", "c"]
    assert bm.rank("sql sql sql") == bm.rank("sql")


def test_needs_documents() -> None:
    with pytest.raises(ValueError):
        BM25({})
