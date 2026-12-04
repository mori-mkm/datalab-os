"""Evaluator (ANALYTICS-001) regression tests: each case reproduced a real defect found adversarially (parser
misreads answered as SP revenue, large-object writes); all were fixed in the same sprint.

Parser cases are pure (no DB). The privilege case needs the analytics test DB (skips like test_analytics_db).
"""

from __future__ import annotations

import pytest

from datalab.analytics_db.analysis import parse_question

# Questions about another region that the parser answers with SP figures (review then APPROVES them).
OTHER_REGION = [
    "Qual foi a receita do R.J. em novembro de 2026?",
    "Qual foi a receita do R J em novembro de 2026?",
    "Qual foi a receita do Ceará em novembro de 2026?",
    "Qual foi a receita do Espírito Santo em novembro de 2026?",
    "Qual a receita de novembro de 2026 da filial carioca?",
    "Qual foi a receita fora de SP em novembro de 2026?",
    "Qual foi a receita de novembro de 2026 sem SP?",
]


@pytest.mark.parametrize("question", OTHER_REGION)
def test_other_region_is_never_answered_as_sp(question):
    assert parse_question(question)["outcome"] != "supported"


# Periods the two monthly templates cannot express: answering them with a whole month (or a 2-month
# comparison) is a wrong answer for the question asked.
WRONG_PERIOD = [
    "Qual foi a receita em 15 de novembro de 2026?",  # one day -> whole month
    "Qual foi a receita na primeira semana de novembro de 2026?",  # one week -> whole month
    "Qual foi a receita acumulada até novembro de 2026?",  # cumulative -> November only
    "Qual a receita de outubro a dezembro de 2026?",  # 3-month range -> Oct vs Dec comparison, Nov dropped
    "Qual a receita de outubro e novembro de 2026 somadas?",  # sum -> comparison
]


@pytest.mark.parametrize("question", WRONG_PERIOD)
def test_unsupported_period_shapes_are_not_answered(question):
    assert parse_question(question)["outcome"] != "supported"


def test_tax_id_with_hyphen_is_flagged_sensitive():
    assert parse_question("Qual foi a receita de novembro de 2026 e o tax-id?")["outcome"] == "forbidden"


@pytest.mark.analytics_db
def test_runtime_role_cannot_create_large_objects():
    """V03: the runtime role must not be able to write anything. Large objects bypass table privileges."""
    import os

    TEST_DSN = os.environ.get("DATALAB_ANALYTICS_TEST_DSN")
    if not TEST_DSN:
        pytest.skip("analytics DB not configured: set DATALAB_ANALYTICS_TEST_DSN")
    import psycopg

    with psycopg.connect(TEST_DSN, autocommit=True) as conn:
        conn.execute("SET default_transaction_read_only = off")
        try:
            oid = conn.execute("SELECT lo_create(0)").fetchone()[0]
        except psycopg.Error as exc:
            assert exc.sqlstate == "42501"
            return
        conn.execute("SELECT lo_unlink(%s)", [oid])  # clean up before failing
        pytest.fail("runtime role created a large object (write outside table privileges)")
