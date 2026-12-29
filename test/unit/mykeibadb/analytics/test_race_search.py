"""find_races の単体テスト."""

import pandas as pd
from pytest_mock import MockerFixture

from mykeibadb.analytics import find_races


# 正常系
def test_find_races_passes_conditions_as_params(mocker: MockerFixture) -> None:
    """競走名の正規表現、開催年、JRAの競馬場、除くデータ区分をパラメータで渡す."""
    manager = mocker.Mock()
    expected = pd.DataFrame({"race_code": ["2025122806050811"]})
    manager.fetch_dataframe.return_value = expected

    result = find_races(manager, "^有馬記念$", 2016, 2025)

    params = manager.fetch_dataframe.call_args.kwargs["params"]
    assert result is expected
    assert params == (
        ["5", "6", "7", "A", "B"],
        "^有馬記念$",
        "2016",
        "2025",
        [f"{code:02d}" for code in range(1, 11)],
        ["0", "9"],
    )
