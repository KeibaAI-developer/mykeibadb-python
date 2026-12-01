"""騎手・調教師で分けるときの名前の結合テスト.

2025120707050211（2025年チャンピオンズC）の馬毎レース情報では、メイショウハリオの騎手名略称が
'武豊　　'、セラフィックコールの調教師名略称が '寺島良　' と、末尾を全角空白で埋めている。
"""

from mykeibadb.analytics import GroupBy, Subject, get_race_entry_groups
from mykeibadb.connection import ConnectionManager

_RACE_CODE = "2025120707050211"


# 正常系
def test_kishu_group_label_has_no_trailing_fullwidth_space(
    connection_manager: ConnectionManager,
) -> None:
    """騎手で分けると、末尾の全角空白を除いた騎手マスタと同じ略称になる."""
    groups = get_race_entry_groups(
        connection_manager, _RACE_CODE, GroupBy(kind="subject", subject=Subject.KISHU)
    )

    assert groups[3] == "武豊"


def test_chokyoshi_group_label_has_no_trailing_fullwidth_space(
    connection_manager: ConnectionManager,
) -> None:
    """調教師で分けると、末尾の全角空白を除いた調教師マスタと同じ略称になる."""
    groups = get_race_entry_groups(
        connection_manager, _RACE_CODE, GroupBy(kind="subject", subject=Subject.CHOKYOSHI)
    )

    assert groups[4] == "寺島良"
