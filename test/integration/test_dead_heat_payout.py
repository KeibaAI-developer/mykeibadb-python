"""同着のレースの払い戻しを集計する結合テスト.

2026052304010705（新潟5R）は1着が同着で、単勝の払い戻しが2頭分ある。
2026011806010710（中山10R）は3着が同着で、複勝の払い戻しが4頭分ある。
"""

import pytest

from mykeibadb.analytics import Entry
from mykeibadb.analytics.chakujun_tally import tally_chakujun
from mykeibadb.connection import ConnectionManager

_FIRST_DEAD_HEAT = "2026052304010705"
_THIRD_DEAD_HEAT = "2026011806010710"


# 正常系
@pytest.mark.parametrize(
    ("race_code", "umaban", "tansho", "fukusho"),
    [
        (_FIRST_DEAD_HEAT, "03", 190, 150),
        (_FIRST_DEAD_HEAT, "13", 340, 230),
        (_FIRST_DEAD_HEAT, "15", 0, 260),
        (_THIRD_DEAD_HEAT, "14", 4170, 490),
        (_THIRD_DEAD_HEAT, "06", 0, 130),
        (_THIRD_DEAD_HEAT, "09", 0, 330),
        (_THIRD_DEAD_HEAT, "16", 0, 240),
    ],
)
def test_tally_chakujun_includes_dead_heat_payouts(
    connection_manager: ConnectionManager,
    race_code: str,
    umaban: str,
    tansho: int,
    fukusho: int,
) -> None:
    """同着で増えた的中馬にも、単勝と複勝の払い戻しが付く."""
    result = tally_chakujun(connection_manager, [Entry("", race_code, umaban, "全体")])

    assert len(result) == 1
    assert result[0].total == 1
    assert result[0].tansho_payout_sum == tansho
    assert result[0].fukusho_payout_sum == fukusho
