"""着度数集計の対象にする出走の結合テスト.

2021050905020611（NHKマイルC）は18頭が出走し、4番のバスラットレオンが競走中止になった。
2020110705050104（東京4R）は1位入線のソーヴァリアントが失格になった。
"""

import pytest

from mykeibadb.analytics import (
    AttrSource,
    EntryFilter,
    GroupBy,
    RaceColFilter,
    RaceCondition,
    Subject,
    SubjectFilter,
    analyze_chakudo,
    tallied_entry_condition,
)
from mykeibadb.connection import ConnectionManager

_NHK_MILE_CUP_2021 = "2021050905020611"
_CHUSHI_BAMEI = "バスラットレオン"
_SHIKKAKU_RACE = "2020110705050104"


# 正常系
def test_analyze_chakudo_counts_chushi_as_chakugai(
    connection_manager: ConnectionManager,
) -> None:
    """競走中止の馬を着外に数え、出走数が18になる."""
    filters: list[EntryFilter] = [RaceColFilter(column="u.race_code", values=[_NHK_MILE_CUP_2021])]

    result = analyze_chakudo(connection_manager, filters, RaceCondition())

    assert result.success, result.error
    assert len(result.rows) == 1
    row = result.rows[0]
    assert (row.wins, row.second, row.third, row.chakugai, row.total) == (1, 1, 1, 15, 18)


def test_analyze_chakudo_with_filters_and_group_keeps_chushi_entry(
    connection_manager: ConnectionManager,
) -> None:
    """フィルタを重ね、過去の実績で分けた集計でも、競走中止の馬が残る."""
    filters: list[EntryFilter] = [
        RaceColFilter(column="u.race_code", values=[_NHK_MILE_CUP_2021]),
        SubjectFilter(subject=Subject.UMA, name=_CHUSHI_BAMEI),
    ]
    group_by = GroupBy(kind="history", source=AttrSource(type="career_count"))

    result = analyze_chakudo(connection_manager, filters, RaceCondition(), group_by)

    assert result.success, result.error
    assert [(row.total, row.chakugai) for row in result.rows] == [(1, 1)]


def test_tallied_entry_condition_keeps_shikkaku(connection_manager: ConnectionManager) -> None:
    """失格の馬を残す."""
    where = f"u.race_code = '{_SHIKKAKU_RACE}' AND u.ijo_kubun_code = '5'"

    condition = tallied_entry_condition("u")
    assert _count_entries(connection_manager, f"{where} AND {condition}") == 1


@pytest.mark.parametrize(
    "where",
    [
        "u.ijo_kubun_code IN ('1', '2', '3')",
        "u.kakutei_chakujun = '00' AND u.ijo_kubun_code = '0'",
        "u.data_kubun IN ('1', '2')",
    ],
    ids=["not_started", "no_result", "before_race"],
)
def test_tallied_entry_condition_excludes_entries_without_result(
    connection_manager: ConnectionManager, where: str
) -> None:
    """出走取消・除外の馬と、結果が無い出走を除く."""
    condition = tallied_entry_condition("u")
    assert _count_entries(connection_manager, where) > 0
    assert _count_entries(connection_manager, f"{where} AND {condition}") == 0


def _count_entries(connection_manager: ConnectionManager, where: str) -> int:
    """where に当たる出走の数を返す."""
    sql = f"SELECT COUNT(*) AS n FROM umagoto_race_joho u WHERE {where}"
    return int(connection_manager.fetch_dataframe(sql).iloc[0]["n"])
