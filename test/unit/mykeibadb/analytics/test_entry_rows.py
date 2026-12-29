"""出走の行を絞る条件式の単体テスト."""

import pytest

from mykeibadb.analytics import ran_entry_condition, tallied_entry_condition


# 正常系
@pytest.mark.parametrize("alias", ["u", "u2", "umagoto_race_joho"])
def test_ran_entry_condition_uses_alias_data_kubun_and_race_code(alias: str) -> None:
    """指定したエイリアスの data_kubun と race_code を使う."""
    condition = ran_entry_condition(alias)

    assert f"{alias}.data_kubun = '1'" in condition
    assert f"= {alias}.race_code" in condition


def test_ran_entry_condition_looks_up_race_shosai_in_subquery() -> None:
    """race_shosai はスキーマ修飾なしのサブクエリで引く."""
    condition = ran_entry_condition("u")

    assert "NOT EXISTS (SELECT 1 FROM race_shosai u_ran_rs" in condition
    assert "u_ran_rs.data_kubun <> '1'" in condition
    assert "public." not in condition


def test_ran_entry_condition_history_looks_up_public_race_shosai() -> None:
    """過去の出走の条件は、race_shosai を public. 付きで引く."""
    condition = ran_entry_condition("u2", history=True)

    assert "NOT EXISTS (SELECT 1 FROM public.race_shosai u2_ran_rs" in condition
    assert "u2.data_kubun = '1'" in condition


@pytest.mark.parametrize("alias", ["ran_rs", "u_ran_rs"])
def test_ran_entry_condition_subquery_alias_differs_from_alias(alias: str) -> None:
    """サブクエリの別名は引数の別名と重ならない."""
    condition = ran_entry_condition(alias)

    assert f"FROM race_shosai {alias} " not in condition
    assert f"AND {alias}.data_kubun = '1'" in condition


def test_ran_entry_condition_does_not_wrap_data_kubun_with_trim() -> None:
    """固定長文字列の data_kubun を TRIM で包まない."""
    assert "TRIM" not in ran_entry_condition("u")


@pytest.mark.parametrize("alias", ["u", "u2"])
def test_tallied_entry_condition_keeps_placed_and_unplaced_entries(alias: str) -> None:
    """着順が付いた出走か、競走中止・失格の出走を残し、出走しなかった馬の行を除く."""
    condition = tallied_entry_condition(alias)

    assert condition == (
        f"(({alias}.kakutei_chakujun ~ '^[0-9]{{2}}$' AND {alias}.kakutei_chakujun != '00') "
        f"OR {alias}.ijo_kubun_code IN ('4', '5')) "
        f"AND {ran_entry_condition(alias)}"
    )
