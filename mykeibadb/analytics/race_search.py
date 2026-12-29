"""レースの検索モジュール."""

import pandas as pd
from keiba_domain import CENTRAL_KEIBAJO_CODES

from mykeibadb.analytics.data_kubun import FINISHED_DATA_KUBUN_CODES, NOT_HELD_DATA_KUBUN_CODES
from mykeibadb.connection import ConnectionManager


def find_races(
    manager: ConnectionManager, name_pattern: str, year_from: int, year_to: int
) -> pd.DataFrame:
    """JRAのレースを、競走名本題の正規表現と開催年で探す.

    競走名本題は前後の空白を除いて比べる。中止になったレースと削除されたレースは返さない。
    名前の一部が一致する別のレースも返し、改称したレースは改称後の名前では返さない。

    Args:
        manager (ConnectionManager): DB接続マネージャ
        name_pattern (str): 競走名本題に対するPostgreSQLの正規表現（例: "^有馬記念$"）
        year_from (int): 開始年
        year_to (int): 終了年

    Returns:
        pd.DataFrame: 1レース1行。開催日の古い順。列は race_code、kaisai_nen、kyosomei_hondai、
            tokubetsu_kyoso_bango、grade_code、keibajo_code、kyori、
            is_finished（全馬の着順が確定しているか）。

    Raises:
        QueryExecutionError: DBエラーが発生した場合
    """
    sql = """
        SELECT r.race_code,
               r.kaisai_nen::INTEGER AS kaisai_nen,
               TRIM(r.kyosomei_hondai) AS kyosomei_hondai,
               TRIM(r.tokubetsu_kyoso_bango) AS tokubetsu_kyoso_bango,
               TRIM(r.grade_code) AS grade_code,
               r.keibajo_code,
               r.kyori::INTEGER AS kyori,
               r.data_kubun = ANY(%s) AS is_finished
        FROM race_shosai r
        WHERE TRIM(r.kyosomei_hondai) ~ %s
          AND r.kaisai_nen BETWEEN %s AND %s
          AND r.keibajo_code = ANY(%s)
          AND r.data_kubun <> ALL(%s)
        ORDER BY r.kaisai_nen, r.kaisai_gappi, r.race_code
    """
    params = (
        sorted(FINISHED_DATA_KUBUN_CODES),
        name_pattern,
        f"{year_from:04d}",
        f"{year_to:04d}",
        sorted(CENTRAL_KEIBAJO_CODES),
        sorted(NOT_HELD_DATA_KUBUN_CODES),
    )
    return manager.fetch_dataframe(sql, params=params)
