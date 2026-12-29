"""出走馬をDataFrameで取得して集計する機能の結合テスト."""

import pandas as pd
import pytest

from mykeibadb.analytics import (
    ChakudoRow,
    RaceColFilter,
    RaceCondition,
    analyze_chakudo,
    attach_previous_run,
    find_races,
    load_entries,
    load_runs,
    select_past_runs,
    summarize_entries,
)
from mykeibadb.connection import ConnectionManager


# 正常系
def test_find_races_returns_only_matching_jra_races(connection_manager: ConnectionManager) -> None:
    """有馬記念を1年に1レースずつ、古い順に返す."""
    races = find_races(connection_manager, "^有馬記念$", 2016, 2025)

    assert races["kaisai_nen"].tolist() == list(range(2016, 2026))
    assert races["is_finished"].all()


def test_summarize_entries_arima_kinen(connection_manager: ConnectionManager) -> None:
    """有馬記念で、年齢と人気、前走の内容で絞った成績を求める."""
    races = find_races(connection_manager, "^有馬記念$", 2016, 2025)
    entries = load_entries(connection_manager, list(races["race_code"]))
    runs = load_runs(connection_manager, list(entries["ketto_toroku_bango"].unique()))
    entries = attach_previous_run(entries, runs)
    young_favorites = entries[(entries["barei"] == 3) & (entries["tansho_ninkijun"] <= 3)]
    from_japan_cup = entries[
        (entries["prev_kyosomei_hondai"] == "ジャパンカップ")
        & entries["prev_kyakushitsu"].isin(["逃", "先"])
        & entries["prev_kakutei_chakujun"].between(1, 9)
    ]

    result = summarize_entries({"3歳": young_favorites, "JC": from_japan_cup})

    assert _to_counts(result.rows[0]) == (5, 1, 1, 3)
    assert (result.rows[0].tansho_kaishuu, result.rows[0].fukusho_kaishuu) == (197.0, 127.0)
    assert _to_counts(result.rows[1]) == (1, 3, 3, 5)
    assert (result.rows[1].tansho_kaishuu, result.rows[1].fukusho_kaishuu) == (15.8, 188.3)


def test_summarize_entries_nhk_mile_cup_matches_analyze_chakudo(
    connection_manager: ConnectionManager,
) -> None:
    """競走中止の馬がいる対象で、過去の実績で絞った成績と、analyze_chakudo と同じ成績を求める."""
    races = find_races(connection_manager, "^(NHK|ＮＨＫ)マイルカップ$", 2017, 2026)
    race_codes = list(races["race_code"])
    entries = load_entries(connection_manager, race_codes)
    runs = load_runs(connection_manager, list(entries["ketto_toroku_bango"].unique()))
    past = select_past_runs(entries, runs)
    asahi = past[past["kyosomei_hondai"].str.contains("朝日杯フューチュリティ")]
    keys = asahi[["target_race_code", "ketto_toroku_bango"]]
    keys = keys.rename(columns={"target_race_code": "race_code"})

    result = summarize_entries({"朝日杯FS": entries.merge(keys), "全体": entries})
    expected = analyze_chakudo(
        connection_manager,
        [RaceColFilter(column="u.race_code", values=race_codes)],
        RaceCondition(),
    )

    assert _to_counts(result.rows[0]) == (6, 1, 4, 38)
    assert (result.rows[0].tansho_kaishuu, result.rows[0].fukusho_kaishuu) == (169.0, 100.6)
    assert expected.success, expected.error
    assert result.rows[1] == expected.rows[0]


def test_load_entries_race_without_fukusho(connection_manager: ConnectionManager) -> None:
    """複勝が発売されなかったレースは、複勝の払戻金が全馬0になる."""
    entries = load_entries(connection_manager, ["2012080401010505"])

    assert entries["tansho_payout"].sum() == 130
    assert entries["fukusho_payout"].sum() == 0


@pytest.mark.parametrize("loader", [load_entries, load_runs])
def test_loaders_return_same_columns_for_empty_keys(
    connection_manager: ConnectionManager, loader: object
) -> None:
    """対象が空のときは、列だけを持つ空のDataFrameを返す."""
    assert callable(loader)
    result = loader(connection_manager, [])

    assert isinstance(result, pd.DataFrame)
    assert result.empty
    assert "kakutei_chakujun" in result.columns


def _to_counts(row: ChakudoRow) -> tuple[int, int, int, int]:
    """集計結果の1行から、1着数・2着数・3着数・着外数を取り出す."""
    return row.wins, row.second, row.third, row.chakugai
