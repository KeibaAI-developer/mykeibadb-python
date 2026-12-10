"""着度数集計フェーズ1: エントリ選択モジュール."""

from collections.abc import Callable
from typing import Any

from mykeibadb.analytics._chokyo_helpers import build_chokyo_match_days_ctes
from mykeibadb.analytics._cte_helpers import (
    SUBJECT_MAP,
    build_course_week_cte,
    build_past_race_top_n_filter_clause,
    build_race_condition_where,
    hinba_gentei_expr,
    kishu_master_name_key_expr,
    konkan_kyori_expr,
    kyori_expr,
    mawari_expr,
    same_jockey_expr,
    sedai_gentei_expr,
    shiba_da_expr,
    stand_mae_hasso_expr,
)
from mykeibadb.analytics._entry_filters import _validate_sql_expr, build_filter_subquery
from mykeibadb.analytics._models import (
    AttrSource,
    Entry,
    EntryFilter,
    EntrySet,
    GroupBy,
    RaceCondition,
    RowsDef,
    TokubetsuKyosoBangoPeriod,
)
from mykeibadb.analytics.entry_rows import ran_entry_condition
from mykeibadb.connection import ConnectionManager

_ENTRY_VALID_PARTS = [
    "u.kakutei_chakujun ~ '^[0-9]{2}$'",
    "u.kakutei_chakujun != '00'",
    ran_entry_condition("u"),
]
_HIST_VALID_PARTS = [
    "kakutei_chakujun ~ '^[0-9]{2}$'",
    "kakutei_chakujun != '00'",
]
# horse_hist CTE を経由して attr_agg を組み立てる type
_HIST_CTE_SOURCE_TYPES = frozenset(
    {
        "career_count",
        "past_race_top_n_count",
        "debut_venue",
        "jockey_continuity",
        "tokubetsu_race_finish",
    }
)
# target_horses CTE のみから attr_agg を組み立てる type（horse_hist 不要）
_TARGET_HORSES_ONLY_SOURCE_TYPES = frozenset({"chokyo_match_days"})
# history/fixed GroupBy で target_horses CTE を使う type 全体
_TARGET_HORSES_SOURCE_TYPES = _HIST_CTE_SOURCE_TYPES | _TARGET_HORSES_ONLY_SOURCE_TYPES

# past_race_top_n_count の filters で指定可能な horse_hist 列
# 列名 -> (SQL式, 数値列か)
_HIST_FILTER_COLUMNS: dict[str, tuple[str, bool]] = {
    "kakutei_chakujun": ("CAST(kakutei_chakujun AS INTEGER)", True),
    "grade_code": ("grade_code", False),
    "keibajo_code": ("keibajo_code", False),
    "kyori_int": ("kyori_int", True),
    "shiba_da": ("shiba_da", False),
    "mawari": ("mawari", False),
    "hinba_gentei": ("hinba_gentei", False),
    "sedai_gentei": ("sedai_gentei", False),
    "stand_mae_hasso": ("stand_mae_hasso", False),
    "konkan_kyori": ("konkan_kyori", False),
    "kyakushitsu_hantei": ("kyakushitsu_hantei", False),
    "tokubetsu_kyoso_bango": ("tokubetsu_kyoso_bango", False),
}


def select_entries(
    manager: ConnectionManager,
    filters: list[EntryFilter],
    condition: RaceCondition | None = None,
    group_by: GroupBy | None = None,
) -> EntrySet:
    """条件を満たす馬×レースエントリのリストを返す.

    Args:
        manager (ConnectionManager): DB接続マネージャ
        filters (list[EntryFilter]): エントリフィルタリスト
        condition (RaceCondition | None): レース絞り込み条件
        group_by (GroupBy | None): グループ分け軸

    Returns:
        EntrySet: エントリリスト

    Raises:
        MykeibaDBError: DBエラーが発生した場合
        ValueError: group_by.kind が未対応の場合
        ValueError: condition.course_kubun と week_in_course のどちらか一方のみ指定した場合
    """
    params: list[Any] = []
    cte_parts: list[str] = []
    cw_join_sql = ""

    _validate_course_week(condition)

    if (
        condition is not None
        and condition.course_kubun is not None
        and condition.week_in_course is not None
    ):
        cte_sql, cw_join_sql = build_course_week_cte(
            condition.keibajo_codes,
            condition.course_kubun,
            condition.week_in_course,
            params,
        )
        cte_parts.append(cte_sql)

    def build_entry_where(where_params: list[Any]) -> list[str]:
        where_parts = list(_ENTRY_VALID_PARTS)
        if condition is not None:
            where_parts.extend(build_race_condition_where(condition, where_params))
        if filters:
            filter_subqs = [build_filter_subquery(f, where_params) for f in filters]
            intersect_sql = "\n            INTERSECT\n            ".join(filter_subqs)
            where_parts.append(
                f"(u.ketto_toroku_bango, u.race_code) IN (\n"
                f"          {intersect_sql}\n"
                f"        )"
            )
        return where_parts

    sql = _build_entry_select_sql(
        group_by, params, cte_parts, cw_join_sql, build_entry_where, history_before_race=False
    )
    df = manager.fetch_dataframe(sql, params=tuple(params))
    return [
        Entry(
            ketto_toroku_bango=str(row["ketto_toroku_bango"]),
            race_code=str(row["race_code"]),
            umaban=str(row["umaban"]),
            group_label=str(row["group_label"]),
        )
        for _, row in df.iterrows()
    ]


def _build_entry_select_sql(
    group_by: GroupBy | None,
    params: list[Any],
    cte_parts: list[str],
    cw_join_sql: str,
    build_entry_where: Callable[[list[Any]], list[str]],
    history_before_race: bool,
) -> str:
    """対象の出走ごとに group_label を返す SQL を組み立てる.

    対象の出走の選び方は build_entry_where で切り替える。
    SQL 内のプレースホルダの順序に合わせて、build_entry_where は必要なタイミングで呼び出される。

    Args:
        group_by (GroupBy | None): グループ分け軸
        params (list[Any]): SQLパラメータリスト（末尾に追加される）
        cte_parts (list[str]): すでに組み立て済みの CTE 文字列のリスト（末尾に追加される）
        cw_join_sql (str): course_week CTE の JOIN 句（不要なら空文字）
        build_entry_where (Callable[[list[Any]], list[str]]): SQLパラメータリストを受け取り、
            対象の出走を選ぶ WHERE 条件のリストを返す関数。AND で連結される。
        history_before_race (bool): sire_condition_finisher の父馬の好走の判定を、
            対象の出走のレースの開催日より前のレースに限るか。

    Returns:
        str: ketto_toroku_bango, race_code, umaban, group_label を返す SQL

    Raises:
        ValueError: group_by.kind が未対応の場合
    """
    extra_joins: list[str] = []
    use_target_horses_cte = (
        group_by is not None
        and group_by.kind in ("history", "fixed")
        and group_by.source is not None
        and group_by.source.type in _TARGET_HORSES_SOURCE_TYPES
    )

    if use_target_horses_cte:
        th_where_clause = "\n          AND ".join(build_entry_where(params))

        assert group_by is not None and group_by.source is not None
        cte_parts.append(_build_target_horses_cte(th_where_clause, cw_join_sql))
        if group_by.source.type in _HIST_CTE_SOURCE_TYPES:
            cte_parts.append(_build_horse_hist_cte())
        cte_parts.extend(_build_attr_agg_cte(group_by.source, params))

        group_label_expr = _build_hist_group_label_expr(group_by, params)
        extra_joins = [
            "LEFT JOIN attr_agg\n"
            "            ON attr_agg.ketto_toroku_bango = u.ketto_toroku_bango\n"
            "            AND attr_agg.target_race_code = u.race_code"
        ]
        where_clause = (
            "(u.ketto_toroku_bango, u.race_code) IN "
            "(SELECT ketto_toroku_bango, race_code FROM target_horses)"
        )
    else:
        group_label_expr, group_extra_joins = _build_group_label_expr(
            group_by, params, history_before_race
        )
        extra_joins.extend(group_extra_joins)
        where_clause = "\n          AND ".join(build_entry_where(params))

    join_lines = ([cw_join_sql] if cw_join_sql else []) + extra_joins
    joins_sql = "\n        ".join(join_lines)

    select_body = (
        f"        SELECT\n"
        f"            u.ketto_toroku_bango,\n"
        f"            u.race_code,\n"
        f"            u.umaban,\n"
        f"            {group_label_expr} AS group_label\n"
        f"        FROM umagoto_race_joho u\n"
        f"        JOIN race_shosai r ON u.race_code = r.race_code\n"
        f"        {joins_sql}\n"
        f"        WHERE {where_clause}"
    )

    if cte_parts:
        return f"WITH RECURSIVE {', '.join(cte_parts)}\n{select_body}"
    return select_body


def _validate_course_week(condition: RaceCondition | None) -> None:
    """course_kubun / week_in_course の組み合わせを検証する.

    Args:
        condition (RaceCondition | None): レース絞り込み条件

    Raises:
        ValueError: course_kubun と week_in_course のどちらか一方のみ指定した場合
    """
    cond_kubun = condition.course_kubun if condition else None
    cond_week = condition.week_in_course if condition else None
    if (cond_kubun is None) != (cond_week is None):
        raise ValueError(
            "condition.course_kubun と condition.week_in_course は"
            "両方同時に指定するか、両方 None にしてください。"
        )


def _build_group_label_expr(
    group_by: GroupBy | None,
    params: list[Any],
    history_before_race: bool,
) -> tuple[str, list[str]]:
    """GroupBy から group_label SQL式と追加JOIN文のリストを返す.

    race_col / subject / sire_condition_finisher(history/fixed) kind に対応。
    _HIST_CTE_SOURCE_TYPES に属する source.type の history/fixed kind は
    select_entries 内の CTE 方式で処理するためここには来ない。

    Args:
        group_by (GroupBy | None): グループ分け軸
        params (list[Any]): SQLパラメータリスト（末尾に追加される）
        history_before_race (bool): sire_condition_finisher の父馬の好走の判定を、
            対象の出走のレースの開催日より前のレースに限るか。

    Returns:
        tuple[str, list[str]]: (group_label_expr, extra_join_list)

    Raises:
        ValueError: group_by.kind が未対応の場合
        ValueError: group_by.kind に必要なフィールドが None の場合
    """
    if group_by is None:
        return "'全体'", []

    if group_by.kind == "race_col":
        if group_by.column is None:
            raise ValueError("GroupBy.kind='race_col' には column が必要です。")
        _validate_sql_expr(group_by.column, "GroupBy.column")
        return f"{group_by.column}::TEXT", []

    if group_by.kind == "subject":
        if group_by.subject is None:
            raise ValueError("GroupBy.kind='subject' には subject が必要です。")
        mapping = SUBJECT_MAP[group_by.subject]
        extra = [mapping.join_sql] if mapping.join_sql else []
        return f"{mapping.group_col}", extra

    if group_by.kind == "history":
        if group_by.source is None:
            raise ValueError("GroupBy.kind='history' には source が必要です。")
        expr = _build_attr_value_expr(group_by.source, params, history_before_race)
        km2_join = _needs_km2_join(group_by.source)
        extra = (
            ["JOIN kyosoba_master2 km2 ON u.ketto_toroku_bango = km2.ketto_toroku_bango"]
            if km2_join
            else []
        )
        return f"({expr})::TEXT", extra

    if group_by.kind == "fixed":
        if group_by.source is None or group_by.rows is None:
            raise ValueError("GroupBy.kind='fixed' には source と rows が必要です。")
        expr = _build_fixed_group_label_expr(
            group_by.source, group_by.rows, params, history_before_race
        )
        km2_join = _needs_km2_join(group_by.source)
        extra = (
            ["JOIN kyosoba_master2 km2 ON u.ketto_toroku_bango = km2.ketto_toroku_bango"]
            if km2_join
            else []
        )
        return expr, extra

    raise ValueError(f"未対応の group_by.kind です: {group_by.kind!r}")


def _needs_km2_join(source: AttrSource) -> bool:
    """AttrSource が kyosoba_master2 JOIN を必要とするか判定する.

    Args:
        source (AttrSource): 属性算出方法

    Returns:
        bool: JOIN が必要な場合は True
    """
    return source.type == "sire_condition_finisher"


def _build_attr_value_expr(
    source: AttrSource, params: list[Any], history_before_race: bool
) -> str:
    """AttrSource に応じた属性値を返す相関サブクエリ式を生成する.

    Args:
        source (AttrSource): 属性算出方法
        params (list[Any]): SQLパラメータリスト（末尾に追加される）
        history_before_race (bool): 父馬の好走の判定を対象の出走のレースの開催日より前に限るか

    Returns:
        str: 属性値を返すSQL式

    Raises:
        ValueError: source.type が未対応の場合
    """
    if source.type == "sire_condition_finisher":
        return _sire_condition_finisher_expr(source, params, history_before_race)
    raise ValueError(f"未対応の source.type です: {source.type!r}")


def _sire_condition_finisher_expr(
    source: AttrSource, params: list[Any], history_before_race: bool
) -> str:
    """sire_condition_finisher 属性値式を生成する.

    Args:
        source (AttrSource): 属性算出方法
        params (list[Any]): SQLパラメータリスト（末尾に追加される）
        history_before_race (bool): 父馬の好走の判定を、対象の出走のレース（エイリアス r）の
            開催日より前のレースに限るか

    Returns:
        str: 父馬の条件戦好走有無（0/1）を返すCASE WHEN式
    """
    sire_parts = [
        "u2.kakutei_chakujun ~ '^[0-9]{2}$'",
        "u2.kakutei_chakujun != '00'",
        ran_entry_condition("u2", history=True),
        "CAST(u2.kakutei_chakujun AS INTEGER) BETWEEN 1 AND %s",
    ]
    params.append(int(source.top_n) if source.top_n is not None else 1)
    if source.condition is not None:
        tmp: list[Any] = []
        sire_parts.extend(build_race_condition_where(source.condition, tmp, race_alias="r2"))
        params.extend(tmp)
    if history_before_race:
        sire_parts.append("(r2.kaisai_nen || r2.kaisai_gappi) < (r.kaisai_nen || r.kaisai_gappi)")
    sire_where = "\n              AND ".join(sire_parts)
    finisher_subq = (
        f"SELECT DISTINCT km2b.ketto1_bamei\n"
        f"              FROM public.umagoto_race_joho u2\n"
        f"              JOIN public.race_shosai r2 ON u2.race_code = r2.race_code\n"
        f"              JOIN kyosoba_master2 km2b\n"
        f"                ON u2.ketto_toroku_bango = km2b.ketto_toroku_bango\n"
        f"              WHERE {sire_where}"
    )
    return (
        f"CASE WHEN km2.ketto1_bamei IN (\n"
        f"          {finisher_subq}\n"
        f"        ) THEN 1 ELSE 0 END"
    )


def _build_fixed_group_label_expr(
    source: AttrSource,
    rows: RowsDef,
    params: list[Any],
    history_before_race: bool,
) -> str:
    """fixed GroupBy のCASE WHEN式を生成する（相関サブクエリ方式）.

    Args:
        source (AttrSource): 属性算出方法
        rows (RowsDef): グループ名→フィルタ条件の辞書
        params (list[Any]): SQLパラメータリスト（末尾に追加される）
        history_before_race (bool): 父馬の好走の判定を対象の出走のレースの開催日より前に限るか

    Returns:
        str: CASE WHEN式
    """
    attr_params: list[Any] = []
    attr_expr = _build_attr_value_expr(source, attr_params, history_before_race)
    when_clauses: list[str] = []
    for label, cond in rows.items():
        params.extend(attr_params)
        if isinstance(cond, tuple):
            min_val, max_val = cond
            params.extend([int(min_val), int(max_val)])
            when_clauses.append(f"WHEN ({attr_expr}) BETWEEN %s AND %s THEN %s")
            params.append(label)
        elif isinstance(cond, int):
            params.extend([cond, label])
            when_clauses.append(f"WHEN ({attr_expr}) = %s THEN %s")
        else:
            params.extend([str(cond), label])
            when_clauses.append(f"WHEN ({attr_expr}) = %s THEN %s")
    whens = "\n          ".join(when_clauses)
    return f"CASE\n          {whens}\n          ELSE NULL\n        END"


def _build_target_horses_cte(where_clause: str, cw_join_sql: str) -> str:
    """target_horses MATERIALIZED CTE の SQL 文字列を返す.

    Args:
        where_clause (str): target_horses の WHERE 句
        cw_join_sql (str): course_week CTE の JOIN 句（不要なら空文字）

    Returns:
        str: target_horses CTE 文字列
    """
    join_part = f"\n        {cw_join_sql}" if cw_join_sql else ""
    return (
        f"target_horses AS MATERIALIZED (\n"
        f"        SELECT DISTINCT\n"
        f"            u.ketto_toroku_bango,\n"
        f"            u.race_code,\n"
        f"            r.kaisai_nen,\n"
        f"            r.kaisai_gappi,\n"
        f"            u.kishu_code,\n"
        f"            {kishu_master_name_key_expr('km.kishumei')} AS kishu_name_key\n"
        f"        FROM umagoto_race_joho u\n"
        f"        JOIN race_shosai r ON u.race_code = r.race_code\n"
        f"        LEFT JOIN kishu_master km ON km.kishu_code = u.kishu_code"
        f"{join_part}\n"
        f"        WHERE {where_clause}\n"
        f"    )"
    )


def _build_horse_hist_cte() -> str:
    """horse_hist CTE の SQL 文字列を返す.

    target_horses の各馬の全履歴（対象レース日より前）を一括取得する。

    Returns:
        str: horse_hist CTE 文字列
    """
    same_jockey = same_jockey_expr("u2", "th.kishu_code", "th.kishu_name_key")
    return (
        "horse_hist AS (\n"
        "        SELECT\n"
        "            th.ketto_toroku_bango,\n"
        "            th.race_code              AS target_race_code,\n"
        "            th.kishu_code             AS target_kishu_code,\n"
        "            th.kaisai_nen             AS target_kaisai_nen,\n"
        "            u2.kishu_code,\n"
        f"            {same_jockey} AS same_jockey,\n"
        "            r2.keibajo_code,\n"
        "            r2.kaisai_nen,\n"
        "            r2.kaisai_gappi,\n"
        "            u2.kakutei_chakujun,\n"
        "            u2.kyakushitsu_hantei,\n"
        "            r2.grade_code,\n"
        f"            {kyori_expr('r2')} AS kyori_int,\n"
        f"            {shiba_da_expr('r2')} AS shiba_da,\n"
        f"            {mawari_expr('r2')} AS mawari,\n"
        f"            {hinba_gentei_expr('r2')} AS hinba_gentei,\n"
        f"            {sedai_gentei_expr('r2')} AS sedai_gentei,\n"
        f"            {stand_mae_hasso_expr('r2')} AS stand_mae_hasso,\n"
        f"            {konkan_kyori_expr('r2')} AS konkan_kyori,\n"
        "            TRIM(r2.tokubetsu_kyoso_bango) AS tokubetsu_kyoso_bango,\n"
        "            TRIM(r2.kyosomei_hondai) AS kyosomei_hondai\n"
        "        FROM target_horses th\n"
        "        JOIN public.umagoto_race_joho u2\n"
        "            ON u2.ketto_toroku_bango = th.ketto_toroku_bango\n"
        "        JOIN public.race_shosai r2 ON u2.race_code = r2.race_code\n"
        "        WHERE (r2.kaisai_nen || r2.kaisai_gappi) < (th.kaisai_nen || th.kaisai_gappi)\n"
        f"          AND {ran_entry_condition('u2', history=True)}\n"
        "    )"
    )


def _build_attr_agg_cte(source: AttrSource, params: list[Any]) -> list[str]:
    """source.type に応じた attr_agg CTE SQL リストを返す.

    Args:
        source (AttrSource): 属性算出方法
        params (list[Any]): SQLパラメータリスト（末尾に追加される）

    Returns:
        list[str]: attr_agg CTE 文字列のリスト（jockey_continuity は1要素）

    Raises:
        ValueError: source.type が未対応の場合
    """
    if source.type == "career_count":
        return [_attr_agg_career_count()]
    if source.type == "past_race_top_n_count":
        return [_attr_agg_past_race_top_n_count(source, params)]
    if source.type == "debut_venue":
        return [_attr_agg_debut_venue()]
    if source.type == "jockey_continuity":
        return [_attr_agg_jockey_continuity()]
    if source.type == "tokubetsu_race_finish":
        return [_attr_agg_tokubetsu_race_finish(source, params)]
    if source.type == "chokyo_match_days":
        return build_chokyo_match_days_ctes(source, params)
    raise ValueError(f"未対応の source.type です: {source.type!r}")


def _attr_agg_career_count() -> str:
    """career_count 用 attr_agg CTE を返す.

    Returns:
        str: attr_agg CTE 文字列
    """
    hist_valid = " AND ".join(_HIST_VALID_PARTS)
    return (
        f"attr_agg AS (\n"
        f"        SELECT ketto_toroku_bango, target_race_code, COUNT(*) AS attr_val\n"
        f"        FROM horse_hist\n"
        f"        WHERE {hist_valid}\n"
        f"        GROUP BY ketto_toroku_bango, target_race_code\n"
        f"    )"
    )


def _attr_agg_past_race_top_n_count(source: AttrSource, params: list[Any]) -> str:
    """past_race_top_n_count 用 attr_agg CTE を返す.

    Args:
        source (AttrSource): 属性算出方法
        params (list[Any]): SQLパラメータリスト（末尾に追加される）

    Returns:
        str: attr_agg CTE 文字列
    """
    filter_parts = list(_HIST_VALID_PARTS)
    if source.top_n is not None:
        filter_parts.append("CAST(kakutei_chakujun AS INTEGER) BETWEEN 1 AND %s")
        params.append(int(source.top_n))
    if source.grade_codes:
        filter_parts.append("grade_code = ANY(%s)")
        params.append(source.grade_codes)
    if source.keibajo_codes:
        filter_parts.append("keibajo_code = ANY(%s)")
        params.append(source.keibajo_codes)
    for filt in source.filters or []:
        filter_parts.append(
            build_past_race_top_n_filter_clause(filt, params, _HIST_FILTER_COLUMNS)
        )
    filter_clause = "\n                AND ".join(filter_parts)
    return (
        f"attr_agg AS (\n"
        f"        SELECT ketto_toroku_bango, target_race_code,\n"
        f"               COUNT(*) FILTER (\n"
        f"                   WHERE {filter_clause}\n"
        f"               ) AS attr_val\n"
        f"        FROM horse_hist\n"
        f"        GROUP BY ketto_toroku_bango, target_race_code\n"
        f"    )"
    )


def _attr_agg_debut_venue() -> str:
    """debut_venue 用 attr_agg CTE を返す.

    Returns:
        str: attr_agg CTE 文字列
    """
    hist_valid = " AND ".join(_HIST_VALID_PARTS)
    return (
        f"attr_agg AS (\n"
        f"        SELECT DISTINCT ON (ketto_toroku_bango, target_race_code)\n"
        f"               ketto_toroku_bango, target_race_code, keibajo_code AS attr_val\n"
        f"        FROM horse_hist\n"
        f"        WHERE {hist_valid}\n"
        f"        ORDER BY ketto_toroku_bango, target_race_code,\n"
        f"                 kaisai_nen ASC, kaisai_gappi ASC\n"
        f"    )"
    )


def _attr_agg_jockey_continuity() -> str:
    """jockey_continuity 用 attr_agg CTE を返す.

    Returns:
        str: attr_agg CTE 文字列
    """
    hist_valid = " AND ".join(_HIST_VALID_PARTS)
    return (
        f"attr_agg AS (\n"
        f"        SELECT\n"
        f"            ketto_toroku_bango,\n"
        f"            target_race_code,\n"
        f"            CASE\n"
        f"                WHEN target_kishu_code IS NULL OR target_kishu_code IN ('', '00000')\n"
        f"                THEN NULL\n"
        f"                WHEN (\n"
        f"                    ARRAY_AGG(same_jockey ORDER BY kaisai_nen DESC, kaisai_gappi DESC)\n"
        f"                )[1]\n"
        f"                THEN '継続'\n"
        f"                WHEN BOOL_OR(same_jockey)\n"
        f"                THEN '乗り戻り'\n"
        f"                ELSE 'テン乗り'\n"
        f"            END AS attr_val\n"
        f"        FROM horse_hist\n"
        f"        WHERE {hist_valid}\n"
        f"        GROUP BY ketto_toroku_bango, target_race_code, target_kishu_code\n"
        f"    )"
    )


def _attr_agg_tokubetsu_race_finish(source: AttrSource, params: list[Any]) -> str:
    """tokubetsu_race_finish 用 attr_agg CTE を返す.

    Args:
        source (AttrSource): 属性算出方法（tokubetsu_kyoso_bango・tokubetsu_kyoso_bango_periods・
            race_names のどれか1つと、year_offset が必須）
        params (list[Any]): SQLパラメータリスト（末尾に追加される）

    Returns:
        str: attr_agg CTE 文字列

    Raises:
        ValueError: source.year_offset が None または負の場合
        ValueError: 特別競走番号の指定が正しくない場合（_tokubetsu_kyoso_bango_clause 参照）
    """
    if source.year_offset is None:
        raise ValueError("tokubetsu_race_finish には year_offset の指定が必要です。")
    if source.year_offset < 0:
        raise ValueError(f"year_offset は0以上の整数でなければなりません: {source.year_offset!r}")
    bango_clause = _tokubetsu_kyoso_bango_clause(source, params)
    params.append(source.year_offset)
    hist_valid = " AND ".join(_HIST_VALID_PARTS)
    return (
        f"attr_agg AS (\n"
        f"        SELECT ketto_toroku_bango, target_race_code,\n"
        f"               MIN(CAST(kakutei_chakujun AS INTEGER)) AS attr_val\n"
        f"        FROM horse_hist\n"
        f"        WHERE {bango_clause}\n"
        f"          AND CAST(kaisai_nen AS INTEGER) = CAST(target_kaisai_nen AS INTEGER) - %s\n"
        f"          AND {hist_valid}\n"
        f"        GROUP BY ketto_toroku_bango, target_race_code\n"
        f"    )"
    )


def _tokubetsu_kyoso_bango_clause(source: AttrSource, params: list[Any]) -> str:
    """tokubetsu_race_finish で参照するレースを特別競走番号で絞る horse_hist の条件式を返す.

    tokubetsu_kyoso_bango_periods を指定した場合は、特別競走番号が期間の番号と一致し、
    開催年がその期間に入る出走のどれかに絞る。
    race_names を指定した場合は、競馬場コードが keibajo_codes のどれかで、
    競走名本題が race_names のどれかである出走に絞る。

    Args:
        source (AttrSource): 属性算出方法
        params (list[Any]): SQLパラメータリスト（末尾に追加される）

    Returns:
        str: 条件式

    Raises:
        ValueError: tokubetsu_kyoso_bango・tokubetsu_kyoso_bango_periods・race_names のうち
            2つ以上を指定した場合かどれも指定していない場合、
            race_names が空の場合、race_names を指定して keibajo_codes が無いか空の場合、
            特別競走番号を指定して keibajo_codes も指定した場合、
            tokubetsu_kyoso_bango_periods が空の場合、
            期間の year_from が year_to より大きい場合、または2つの期間の開催年が重なる場合
    """
    bango = source.tokubetsu_kyoso_bango
    periods = source.tokubetsu_kyoso_bango_periods
    race_names = source.race_names
    specified = [value for value in (bango, periods, race_names) if value is not None]
    if len(specified) != 1:
        raise ValueError(
            "tokubetsu_race_finish には tokubetsu_kyoso_bango・tokubetsu_kyoso_bango_periods・"
            "race_names のどれか1つだけを指定してください。"
        )
    if race_names is not None:
        return _race_name_clause(race_names, source.keibajo_codes, params)
    if source.keibajo_codes is not None:
        raise ValueError(
            "tokubetsu_race_finish で特別競走番号を指定した場合は keibajo_codes を指定できません。"
        )
    if periods is None:
        params.append(bango)
        return "tokubetsu_kyoso_bango = %s"
    _validate_tokubetsu_kyoso_bango_periods(periods)
    clauses: list[str] = []
    for period in periods:
        parts = ["tokubetsu_kyoso_bango = %s"]
        params.append(period.tokubetsu_kyoso_bango)
        if period.year_from is not None:
            parts.append("CAST(kaisai_nen AS INTEGER) >= %s")
            params.append(period.year_from)
        if period.year_to is not None:
            parts.append("CAST(kaisai_nen AS INTEGER) <= %s")
            params.append(period.year_to)
        clauses.append("(" + " AND ".join(parts) + ")")
    return "(" + " OR ".join(clauses) + ")"


def _race_name_clause(
    race_names: list[str], keibajo_codes: list[str] | None, params: list[Any]
) -> str:
    """tokubetsu_race_finish で参照するレースを競馬場コードと競走名本題で絞る条件式を返す.

    Args:
        race_names (list[str]): 競走名本題の候補
        keibajo_codes (list[str] | None): 競馬場コードの候補
        params (list[Any]): SQLパラメータリスト（末尾に追加される）

    Returns:
        str: 条件式

    Raises:
        ValueError: race_names が空の場合、keibajo_codes が None か空の場合
    """
    if not race_names:
        raise ValueError("race_names に競走名が1つもありません。")
    if not keibajo_codes:
        raise ValueError("race_names を指定した場合は keibajo_codes も指定してください。")
    params.append(list(keibajo_codes))
    params.append(list(race_names))
    return "(keibajo_code = ANY(%s) AND kyosomei_hondai = ANY(%s))"


def _validate_tokubetsu_kyoso_bango_periods(periods: list[TokubetsuKyosoBangoPeriod]) -> None:
    """開催年の期間ごとの特別競走番号の指定を検証する.

    Args:
        periods (list[TokubetsuKyosoBangoPeriod]): 期間ごとの特別競走番号

    Raises:
        ValueError: periods が空の場合、期間の year_from が year_to より大きい場合、
            または2つの期間の開催年が重なる場合
    """
    if not periods:
        raise ValueError("tokubetsu_kyoso_bango_periods に期間が1つもありません。")
    for period in periods:
        if (
            period.year_from is not None
            and period.year_to is not None
            and period.year_from > period.year_to
        ):
            raise ValueError(f"期間の year_from が year_to より大きいです: {period!r}")
    for k, first in enumerate(periods):
        for second in periods[k + 1 :]:
            if _periods_overlap(first, second):
                raise ValueError(f"期間の開催年が重なっています: {first!r}, {second!r}")


def _periods_overlap(first: TokubetsuKyosoBangoPeriod, second: TokubetsuKyosoBangoPeriod) -> bool:
    """2つの期間の開催年が重なるかを返す.

    Args:
        first (TokubetsuKyosoBangoPeriod): 1つ目の期間
        second (TokubetsuKyosoBangoPeriod): 2つ目の期間

    Returns:
        bool: 重なる年があれば True
    """
    return not (_starts_after(first, second) or _starts_after(second, first))


def _starts_after(first: TokubetsuKyosoBangoPeriod, second: TokubetsuKyosoBangoPeriod) -> bool:
    """1つ目の期間が2つ目の期間の最後の年より後に始まるかを返す.

    Args:
        first (TokubetsuKyosoBangoPeriod): 1つ目の期間
        second (TokubetsuKyosoBangoPeriod): 2つ目の期間

    Returns:
        bool: 1つ目の year_from が2つ目の year_to より大きければ True。どちらかが None なら False
    """
    if first.year_from is None or second.year_to is None:
        return False
    return first.year_from > second.year_to


def _build_hist_group_label_expr(group_by: GroupBy, params: list[Any]) -> str:
    """history/fixed kind の group_label SQL 式を返す（attr_agg.attr_val を参照）.

    Args:
        group_by (GroupBy): グループ分け軸（history または fixed kind）
        params (list[Any]): SQLパラメータリスト（fixed kind 時に末尾に追加される）

    Returns:
        str: group_label SQL 式

    Raises:
        ValueError: group_by.kind が history/fixed 以外の場合
        ValueError: group_by.kind='fixed' で rows が None の場合
    """
    if group_by.kind == "history":
        source = group_by.source
        if source is not None and source.type == "tokubetsu_race_finish":
            params.append(source.absent_label)
            return "COALESCE(attr_agg.attr_val::TEXT, %s)"
        return "attr_agg.attr_val::TEXT"

    if group_by.kind == "fixed":
        if group_by.rows is None:
            raise ValueError("GroupBy.kind='fixed' には rows が必要です。")
        when_clauses: list[str] = []
        for label, cond in group_by.rows.items():
            if isinstance(cond, tuple):
                min_val, max_val = cond
                params.extend([int(min_val), int(max_val), label])
                when_clauses.append("WHEN attr_agg.attr_val::INTEGER BETWEEN %s AND %s THEN %s")
            elif isinstance(cond, int):
                params.extend([cond, label])
                when_clauses.append("WHEN attr_agg.attr_val::INTEGER = %s THEN %s")
            else:
                params.extend([str(cond), label])
                when_clauses.append("WHEN attr_agg.attr_val::TEXT = %s THEN %s")
        whens = "\n          ".join(when_clauses)
        return f"CASE\n          {whens}\n          ELSE NULL\n        END"

    raise ValueError(f"未対応の group_by.kind: {group_by.kind!r}")
