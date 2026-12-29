"""出走馬を1頭1行のDataFrameで取得し、絞り込んだ出走馬の着度数を集計するモジュール."""

from collections.abc import Callable
from typing import Any

import pandas as pd
from keiba_domain import (
    NOT_STARTED_IJO_KUBUN_CODES,
    race_shubetsu_from_track_code,
    turf_dirt_from_track_code,
)

from mykeibadb.analytics._cte_helpers import build_payout_ctes
from mykeibadb.analytics._models import ChakudoResult, GroupTally
from mykeibadb.analytics.chakudo_compute import compute_chakudo
from mykeibadb.analytics.data_kubun import FINISHED_DATA_KUBUN_CODES, NOT_HELD_DATA_KUBUN_CODES
from mykeibadb.analytics.entry_rows import ran_entry_condition, tallied_entry_condition
from mykeibadb.analytics.race_name import race_joken_class_expr
from mykeibadb.code_converter.code_converter import (
    convert_kyakushitsu_hantei_code,
    convert_seibetsu_code,
)
from mykeibadb.connection import ConnectionManager
from mykeibadb.exceptions import MykeibaDBError

# 数値に変換する列
_NUMERIC_COLUMNS = (
    "kyori",
    "barei",
    "wakuban",
    "umaban",
    "tansho_ninkijun",
    "tansho_odds",
    "kakutei_chakujun",
    "time_sa",
    "corner4_juni",
    "kohan_3f",
)
# DB が値なしを 0 で表す列。確定着順の 0 は競走中止と失格を表すため含めない
_ZERO_IS_MISSING_COLUMNS = ("tansho_ninkijun", "tansho_odds", "corner4_juni", "kohan_3f")
# DB が 0.1 単位の整数で持つ列
_TENTH_COLUMNS = ("tansho_odds", "time_sa", "kohan_3f")
# DB が値なしを表すタイム差と後3ハロンの値
_MISSING_TIME_SA = 9999
_MISSING_KOHAN_3F = 999

# 名称の列 -> （元にするコードの列, 変換する関数）
_CODE_CONVERTERS: dict[str, tuple[str, Callable[[str], str | None]]] = {
    "turf_dirt": ("track_code", turf_dirt_from_track_code),
    "race_shubetsu": ("track_code", race_shubetsu_from_track_code),
    "seibetsu": ("seibetsu_code", convert_seibetsu_code),
    "kyakushitsu": ("kyakushitsu_hantei", convert_kyakushitsu_hantei_code),
}
# 出走のDataFrameの列
_RUN_COLUMNS = (
    "race_code",
    "kaisai_nengappi",
    "kaisai_nen",
    "kyosomei_hondai",
    "tokubetsu_kyoso_bango",
    "grade_code",
    "keibajo_code",
    "kyori",
    "turf_dirt",
    "race_shubetsu",
    "kyoso_joken_class",
    "ketto_toroku_bango",
    "bamei",
    "seibetsu",
    "barei",
    "kishumei_ryakusho",
    "wakuban",
    "umaban",
    "tansho_ninkijun",
    "tansho_odds",
    "kakutei_chakujun",
    "time_sa",
    "corner4_juni",
    "kyakushitsu",
    "kohan_3f",
    "kohan_3f_juni",
    "is_finished",
)
# 前走の情報として加えない列（馬を表す列と、確定した出走だけを扱うため常に真の列）
_NOT_PREVIOUS_COLUMNS = ("ketto_toroku_bango", "bamei", "seibetsu", "is_finished")


def load_entries(manager: ConnectionManager, race_codes: list[str]) -> pd.DataFrame:
    """対象レースの出走馬を、単勝と複勝の払戻金付きで取得する.

    出走取消・発走除外・競走除外の馬は含めない。競走中止と失格の馬は確定着順を 0 とする。
    結果が出ていないレースの出走馬も返す。

    Args:
        manager (ConnectionManager): DB接続マネージャ
        race_codes (list[str]): 国内のレースのレースコード

    Returns:
        pd.DataFrame: 1頭1行。load_runs と同じ列に、100円あたりの払戻金の列 tansho_payout と
            fukusho_payout を加える。外れと、結果が出ていないレースの払戻金は 0 とする。

    Raises:
        MykeibaDBError: 出走馬がDBに無いレースがある場合、結果が出ているのに単勝の払戻がDBに無い
            レースがある場合、またはDBエラーの場合
    """
    entries = _fetch_runs(
        manager,
        "race_code",
        race_codes,
        f"u.ijo_kubun_code <> ALL(%s) AND {ran_entry_condition('u')}",
        [sorted(NOT_STARTED_IJO_KUBUN_CODES)],
    )
    missing = sorted(set(race_codes) - set(entries["race_code"]))
    if missing:
        raise MykeibaDBError(f"出走馬が見つからないレースがあります: {missing}")

    payouts = _fetch_payouts(manager, race_codes)
    entries = entries.merge(payouts, on=["race_code", "umaban"], how="left", validate="many_to_one")
    payout_columns = ["tansho_payout", "fukusho_payout"]
    entries[payout_columns] = entries[payout_columns].fillna(0).astype(int)

    finished_races = set(entries.loc[entries["is_finished"], "race_code"])
    paid_races = set(payouts.loc[payouts["tansho_payout"] > 0, "race_code"])
    unpaid = sorted(finished_races - paid_races)
    if unpaid:
        raise MykeibaDBError(f"単勝の払戻が見つからないレースがあります: {unpaid}")
    return entries


def load_runs(manager: ConnectionManager, ketto_toroku_bangos: list[str]) -> pd.DataFrame:
    """馬の全出走を、地方と海外を含めて古い順に取得する.

    着順が確定したレースの出走だけを返す。出走取消・発走除外・競走除外は含めない。
    競走中止と失格の出走は確定着順を 0 とする。値が無い項目は欠損値にする。

    Args:
        manager (ConnectionManager): DB接続マネージャ
        ketto_toroku_bangos (list[str]): 血統登録番号

    Returns:
        pd.DataFrame: 1出走1行。列は次のとおり。
            race_code、kaisai_nengappi（YYYYMMDD）、kaisai_nen、kyosomei_hondai、
            tokubetsu_kyoso_bango、grade_code、keibajo_code、kyori、
            turf_dirt（芝 / ダ）、race_shubetsu（平地 / 障害）、kyoso_joken_class（クラス名）、
            ketto_toroku_bango、bamei、seibetsu、barei、kishumei_ryakusho、wakuban、umaban、
            tansho_ninkijun、tansho_odds（倍）、kakutei_chakujun、
            time_sa（勝ち馬との差の秒数。勝ち馬は2着との差を負で表す）、corner4_juni、kyakushitsu、
            kohan_3f（秒）、kohan_3f_juni（着順が付いた全出走馬の中での順位）、is_finished。

    Raises:
        QueryExecutionError: DBエラーが発生した場合
    """
    return _fetch_runs(
        manager,
        "ketto_toroku_bango",
        ketto_toroku_bangos,
        f"u.data_kubun = ANY(%s) AND {tallied_entry_condition('u')}",
        [sorted(FINISHED_DATA_KUBUN_CODES)],
    )


def select_past_runs(entries: pd.DataFrame, runs: pd.DataFrame) -> pd.DataFrame:
    """出走馬ごとに、対象レースの開催日より前の出走だけを取り出す.

    同じ馬が複数の対象レースに出ている場合は、対象レースごとに過去の出走を返す。

    Args:
        entries (pd.DataFrame): load_entries の結果
        runs (pd.DataFrame): load_runs の結果

    Returns:
        pd.DataFrame: 過去の出走。runs の列に、対象レースのレースコード target_race_code を加える。
            対象レースごと、馬ごとに古い順に並べる。
    """
    targets = entries[["race_code", "ketto_toroku_bango", "kaisai_nengappi"]].rename(
        columns={"race_code": "target_race_code", "kaisai_nengappi": "target_nengappi"}
    )
    merged = targets.merge(runs, on="ketto_toroku_bango")
    past = merged[merged["kaisai_nengappi"] < merged["target_nengappi"]]
    return past.drop(columns="target_nengappi").sort_values(
        ["target_race_code", "ketto_toroku_bango", "kaisai_nengappi", "race_code"],
        ignore_index=True,
    )


def attach_previous_run(entries: pd.DataFrame, runs: pd.DataFrame) -> pd.DataFrame:
    """出走馬に、前走の情報を prev_ で始まる列として加える.

    前走は、対象レースの開催日より前の最も新しい出走とする。競走中止と失格の出走も前走に含める。

    Args:
        entries (pd.DataFrame): load_entries の結果
        runs (pd.DataFrame): load_runs の結果

    Returns:
        pd.DataFrame: entries と同じ行数と順番。前走が無い馬の prev_ 列は欠損値になる。
    """
    keys = ["race_code", "ketto_toroku_bango"]
    previous = select_past_runs(entries, runs).drop_duplicates(
        ["target_race_code", "ketto_toroku_bango"], keep="last"
    )
    renamed = {
        column: f"prev_{column}" for column in runs.columns if column not in _NOT_PREVIOUS_COLUMNS
    }
    previous = previous[["target_race_code", "ketto_toroku_bango", *renamed]]
    previous = previous.rename(columns={**renamed, "target_race_code": "race_code"})
    return entries.merge(previous, on=keys, how="left", validate="one_to_one")


def summarize_entries(groups: dict[str, pd.DataFrame]) -> ChakudoResult:
    """グループごとの出走馬から、着度数と回収率を計算する.

    競走中止と失格の出走は着外に数える。

    Args:
        groups (dict[str, pd.DataFrame]): グループ名と、load_entries の結果を絞り込んだ出走馬

    Returns:
        ChakudoResult: グループ別の集計結果。groups の順番を保ち、出走馬がいないグループも返す。

    Raises:
        ValueError: 結果が出ていない出走が含まれる場合
    """
    tally = []
    for group, entries in groups.items():
        if not entries["is_finished"].all():
            raise ValueError(f"結果が出ていない出走が含まれています: {group}")
        wins, second, third = (
            int((entries["kakutei_chakujun"] == chakujun).sum()) for chakujun in (1, 2, 3)
        )
        tally.append(
            GroupTally(
                group=group,
                total=len(entries),
                wins=wins,
                second=second,
                third=third,
                chakugai=len(entries) - wins - second - third,
                tansho_payout_sum=int(entries["tansho_payout"].sum()),
                fukusho_payout_sum=int(entries["fukusho_payout"].sum()),
            )
        )
    return compute_chakudo(tally)


def _fetch_runs(
    manager: ConnectionManager,
    key_column: str,
    keys: list[str],
    condition: str,
    condition_params: list[Any],
) -> pd.DataFrame:
    """key_column が keys に含まれ、condition を満たす出走を開催日の古い順に取得する.

    Args:
        manager (ConnectionManager): DB接続マネージャ
        key_column (str): umagoto_race_joho の列名
        keys (list[str]): key_column の値
        condition (str): umagoto_race_joho（エイリアス u）を絞るSQLの条件式
        condition_params (list[Any]): condition のSQLパラメータ

    Returns:
        pd.DataFrame: 1出走1行
    """
    # 上がりの順位は同じレースの全出走馬の中で付けるため、対象の馬に絞る前に求める
    sql = f"""
        WITH target_races AS (
            SELECT DISTINCT race_code FROM umagoto_race_joho WHERE {key_column} = ANY(%s)
        ),
        kohan_3f_ranks AS (
            SELECT a.race_code, a.ketto_toroku_bango,
                   RANK() OVER (PARTITION BY a.race_code ORDER BY a.kohan_3f) AS kohan_3f_juni
            FROM umagoto_race_joho a
            JOIN target_races t ON t.race_code = a.race_code
            WHERE a.kohan_3f ~ '^[0-9]+$' AND a.kohan_3f NOT IN ('000', '999')
              AND a.kakutei_chakujun ~ '^[0-9]{{2}}$' AND a.kakutei_chakujun != '00'
        )
        SELECT u.race_code,
               r.kaisai_nen || r.kaisai_gappi AS kaisai_nengappi,
               r.kaisai_nen::INTEGER AS kaisai_nen,
               TRIM(r.kyosomei_hondai) AS kyosomei_hondai,
               TRIM(r.tokubetsu_kyoso_bango) AS tokubetsu_kyoso_bango,
               TRIM(r.grade_code) AS grade_code,
               r.keibajo_code,
               r.kyori,
               TRIM(r.track_code) AS track_code,
               {race_joken_class_expr("r")} AS kyoso_joken_class,
               u.ketto_toroku_bango,
               TRIM(u.bamei) AS bamei,
               u.seibetsu_code,
               u.barei,
               RTRIM(TRIM(u.kishumei_ryakusho), '　') AS kishumei_ryakusho,
               u.wakuban,
               u.umaban,
               u.tansho_ninkijun,
               u.tansho_odds,
               u.kakutei_chakujun,
               u.time_sa,
               u.corner4_juni,
               u.kyakushitsu_hantei,
               u.kohan_3f,
               k.kohan_3f_juni,
               u.data_kubun = ANY(%s) AS is_finished
        FROM umagoto_race_joho u
        JOIN race_shosai r ON r.race_code = u.race_code
        LEFT JOIN kohan_3f_ranks k
          ON k.race_code = u.race_code AND k.ketto_toroku_bango = u.ketto_toroku_bango
        WHERE u.{key_column} = ANY(%s)
          AND r.data_kubun <> ALL(%s)
          AND {condition}
        ORDER BY r.kaisai_nen, r.kaisai_gappi, u.race_code, u.umaban, u.ketto_toroku_bango
    """
    params = (
        keys,
        sorted(FINISHED_DATA_KUBUN_CODES),
        keys,
        sorted(NOT_HELD_DATA_KUBUN_CODES),
        *condition_params,
    )
    return _convert_columns(manager.fetch_dataframe(sql, params=params))


def _convert_columns(runs: pd.DataFrame) -> pd.DataFrame:
    """DB の文字列の列を数値と名称に変換し、値なしを表す値を欠損値にする.

    Args:
        runs (pd.DataFrame): _fetch_runs のSQLの結果

    Returns:
        pd.DataFrame: 変換した出走
    """
    converted = runs.copy()
    for column in _NUMERIC_COLUMNS:
        converted[column] = pd.to_numeric(converted[column], errors="coerce")
    for column in _ZERO_IS_MISSING_COLUMNS:
        converted[column] = converted[column].where(converted[column] > 0)
    converted["time_sa"] = converted["time_sa"].where(converted["time_sa"].abs() < _MISSING_TIME_SA)
    converted["kohan_3f"] = converted["kohan_3f"].where(converted["kohan_3f"] < _MISSING_KOHAN_3F)
    for column in _TENTH_COLUMNS:
        converted[column] = converted[column] / 10

    for column, (code_column, converter) in _CODE_CONVERTERS.items():
        names = [converter(code) or None for code in converted[code_column]]
        converted[column] = pd.Series(names, index=converted.index, dtype=object)
    return converted[list(_RUN_COLUMNS)]


def _fetch_payouts(manager: ConnectionManager, race_codes: list[str]) -> pd.DataFrame:
    """的中した馬の単勝と複勝の払戻金を取得する.

    Args:
        manager (ConnectionManager): DB接続マネージャ
        race_codes (list[str]): レースコード

    Returns:
        pd.DataFrame: 1レース1馬番1行。列は race_code、umaban、tansho_payout、fukusho_payout。
    """
    sql = f"""
        WITH {build_payout_ctes()}
        SELECT p.race_code,
               p.umaban::INTEGER AS umaban,
               SUM(p.tansho_payout)::INTEGER AS tansho_payout,
               SUM(p.fukusho_payout)::INTEGER AS fukusho_payout
        FROM (
            SELECT race_code, umaban, payout AS tansho_payout, 0 AS fukusho_payout
            FROM tansho_payouts
            UNION ALL
            SELECT race_code, umaban, 0, payout FROM fukusho_payouts
        ) p
        WHERE p.race_code = ANY(%s)
        GROUP BY p.race_code, p.umaban
    """
    return manager.fetch_dataframe(sql, params=(race_codes,))
