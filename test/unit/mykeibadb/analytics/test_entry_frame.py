"""出走馬のDataFrameを扱う関数の単体テスト."""

from typing import Any

import pandas as pd
import pytest
from pytest_mock import MockerFixture

from mykeibadb.analytics import (
    attach_previous_run,
    load_entries,
    load_runs,
    select_past_runs,
    summarize_entries,
)
from mykeibadb.exceptions import MykeibaDBError

_RACE = "2025122806050811"


# 正常系
def test_load_entries_converts_columns_and_attaches_payouts(mocker: MockerFixture) -> None:
    """値を数値と名称に変換し、的中した馬に払戻金を、外れた馬に0を付ける."""
    raw = pd.DataFrame([_raw_run(), _raw_run(ketto_toroku_bango="B", umaban="02")])
    payouts = pd.DataFrame(
        {"race_code": [_RACE], "umaban": [1], "tansho_payout": [450], "fukusho_payout": [180]}
    )
    manager = mocker.Mock()
    manager.fetch_dataframe.side_effect = [raw, payouts]

    result = load_entries(manager, [_RACE])

    first = result.iloc[0]
    assert (first["turf_dirt"], first["race_shubetsu"]) == ("芝", "平地")
    assert (first["seibetsu"], first["kyakushitsu"]) == ("牡", "先")
    assert (first["barei"], first["umaban"], first["corner4_juni"]) == (3, 1, 3)
    assert first["tansho_odds"] == pytest.approx(4.5)
    assert first["time_sa"] == pytest.approx(-0.1)
    assert first["kohan_3f"] == pytest.approx(35.2)
    assert result["tansho_payout"].tolist() == [450, 0]
    assert result["fukusho_payout"].tolist() == [180, 0]
    assert "track_code" not in result.columns


def test_load_entries_returns_unfinished_race_without_payout(mocker: MockerFixture) -> None:
    """結果が出ていないレースは、払戻が無くても出走馬を返す."""
    manager = mocker.Mock()
    manager.fetch_dataframe.side_effect = [
        pd.DataFrame([_raw_run(kakutei_chakujun="00", is_finished=False)]),
        _no_payouts(),
    ]

    result = load_entries(manager, [_RACE])

    assert result["tansho_payout"].tolist() == [0]
    assert not result["is_finished"].any()


def test_load_runs_converts_missing_values(mocker: MockerFixture) -> None:
    """値なしを表す値を欠損値にし、競走中止の着順の0は残す."""
    raw = _raw_run(
        track_code="00",
        kakutei_chakujun="00",
        tansho_ninkijun="00",
        tansho_odds="0000",
        time_sa="9999",
        corner4_juni="00",
        kyakushitsu_hantei="0",
        kohan_3f="999",
        kohan_3f_juni=None,
    )
    manager = mocker.Mock()
    manager.fetch_dataframe.return_value = pd.DataFrame([raw])

    run = load_runs(manager, ["A"]).iloc[0]

    missing = ["turf_dirt", "race_shubetsu", "tansho_ninkijun", "tansho_odds", "time_sa"]
    missing += ["corner4_juni", "kyakushitsu", "kohan_3f", "kohan_3f_juni"]
    assert run[missing].isna().all()
    assert run["kakutei_chakujun"] == 0


def test_select_past_runs_excludes_same_day_and_later_runs() -> None:
    """対象レースより前の日の出走だけを、対象レースごとに古い順で返す."""
    runs = _runs(
        ("A", "r1", "20240101", 1),
        ("A", "r2", "20240201", 2),
        ("A", "r3", "20240301", 3),
        ("B", "r1", "20240101", 4),
    )
    entries = _runs(("A", "r2", "20240201", 2), ("A", "r3", "20240301", 3))

    result = select_past_runs(entries, runs)

    assert result[["target_race_code", "race_code"]].to_numpy().tolist() == [
        ["r2", "r1"],
        ["r3", "r1"],
        ["r3", "r2"],
    ]


def test_attach_previous_run_uses_latest_run_and_keeps_entries() -> None:
    """競走中止も含む最も新しい過去走を前走とし、前走が無い馬は欠損値にする."""
    runs = _runs(("A", "r1", "20240101", 1), ("A", "r2", "20240201", 0))
    entries = _runs(("B", "r3", "20240301", 5), ("A", "r3", "20240301", 3))

    result = attach_previous_run(entries, runs)

    assert result["ketto_toroku_bango"].tolist() == ["B", "A"]
    assert result["prev_race_code"].isna().tolist() == [True, False]
    assert result["prev_race_code"].iloc[1] == "r2"
    assert result["prev_kakutei_chakujun"].iloc[1] == 0
    assert "prev_bamei" not in result.columns


def test_summarize_entries_counts_chushi_as_chakugai_and_keeps_order() -> None:
    """競走中止を着外に数え、グループの順番と出走馬がいないグループを保つ."""
    entries = _entries([1, 2, 3, 0], [400, 0, 0, 0], [200, 100, 300, 0])

    result = summarize_entries({"全体": entries, "なし": entries.iloc[:0]})

    assert [row.group for row in result.rows] == ["全体", "なし"]
    row = result.rows[0]
    assert (row.wins, row.second, row.third, row.chakugai, row.total) == (1, 1, 1, 1, 4)
    assert (row.win_rate, row.fukusho_rate) == (25.0, 75.0)
    assert (row.tansho_kaishuu, row.fukusho_kaishuu) == (100.0, 150.0)
    assert result.rows[1].total == 0


# 準正常系
def test_load_entries_raises_when_race_has_no_entries(mocker: MockerFixture) -> None:
    """出走馬がDBに無いレースがあると例外になる."""
    manager = mocker.Mock()
    manager.fetch_dataframe.return_value = pd.DataFrame([_raw_run()])

    with pytest.raises(MykeibaDBError, match="出走馬が見つからない.*9999"):
        load_entries(manager, [_RACE, "9999"])


def test_load_entries_raises_when_finished_race_has_no_payout(mocker: MockerFixture) -> None:
    """結果が出ているのに単勝の払戻が無いレースがあると例外になる."""
    manager = mocker.Mock()
    manager.fetch_dataframe.side_effect = [pd.DataFrame([_raw_run()]), _no_payouts()]

    with pytest.raises(MykeibaDBError, match=f"単勝の払戻が見つからない.*{_RACE}"):
        load_entries(manager, [_RACE])


def test_load_runs_raises_for_non_numeric_value(mocker: MockerFixture) -> None:
    """数字として読めない値があると例外になる."""
    manager = mocker.Mock()
    manager.fetch_dataframe.return_value = pd.DataFrame([_raw_run(kakutei_chakujun="xx")])

    with pytest.raises(ValueError, match="xx"):
        load_runs(manager, ["A"])


def test_summarize_entries_raises_for_unfinished_entries() -> None:
    """結果が出ていない出走が含まれると例外になる."""
    entries = _entries([0], [0], [0]).assign(is_finished=False)

    with pytest.raises(ValueError, match="結果が出ていない.*今年"):
        summarize_entries({"今年": entries})


def _raw_run(**overrides: Any) -> dict[str, Any]:
    """DBから取得した変換前の1出走を返す."""
    run: dict[str, Any] = {
        "race_code": _RACE,
        "kaisai_nengappi": "20251228",
        "kaisai_nen": 2025,
        "kyosomei_hondai": "有馬記念",
        "tokubetsu_kyoso_bango": "0008",
        "grade_code": "A",
        "keibajo_code": "06",
        "kyori": "2500",
        "track_code": "17",
        "kyoso_joken_class": "オープン",
        "ketto_toroku_bango": "A",
        "bamei": "馬A",
        "seibetsu_code": "1",
        "barei": "03",
        "kishumei_ryakusho": "騎手",
        "wakuban": "1",
        "umaban": "01",
        "tansho_ninkijun": "02",
        "tansho_odds": "0045",
        "kakutei_chakujun": "01",
        "time_sa": "-001",
        "corner4_juni": "03",
        "kyakushitsu_hantei": "2",
        "kohan_3f": "352",
        "kohan_3f_juni": 1,
        "is_finished": True,
    }
    return {**run, **overrides}


def _runs(*rows: tuple[str, str, str, int]) -> pd.DataFrame:
    """（馬, レースコード, 開催年月日, 着順）から変換後の出走を作る."""
    columns = ["ketto_toroku_bango", "race_code", "kaisai_nengappi", "kakutei_chakujun"]
    return pd.DataFrame(rows, columns=columns).assign(bamei="馬", is_finished=True)


def _entries(chakujun: list[int], tansho: list[int], fukusho: list[int]) -> pd.DataFrame:
    """着順と払戻金から集計用の出走馬を作る."""
    return pd.DataFrame(
        {
            "kakutei_chakujun": chakujun,
            "tansho_payout": tansho,
            "fukusho_payout": fukusho,
            "is_finished": True,
        }
    )


def _no_payouts() -> pd.DataFrame:
    """払戻が1件も無い場合の取得結果を返す."""
    columns = ["race_code", "umaban", "tansho_payout", "fukusho_payout"]
    return pd.DataFrame(columns=columns).astype(
        {"umaban": int, "tansho_payout": int, "fukusho_payout": int}
    )
