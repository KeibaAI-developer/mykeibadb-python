"""着度数集計SQLで使用するCTE生成ヘルパーモジュール."""

from typing import Any, NamedTuple

from mykeibadb.analytics._models import RaceCondition, Subject
from mykeibadb.analytics.race_name import race_joken_code_expr


class SubjectMapping(NamedTuple):
    """Subject別の列・JOIN情報.

    Attributes:
        group_col (str): GROUP BY / SELECT に使う列式
        name_col (str): 名称フィルタ列（LIKE フィルタ用）
        code_col (str | None): コードフィルタ列。None の場合はコード指定不可
        join_sql (str | None): 追加JOIN SQL。None の場合はJOIN不要
    """

    group_col: str
    name_col: str
    code_col: str | None
    join_sql: str | None


_KM2_JOIN = "JOIN kyosoba_master2 km2 ON u.ketto_toroku_bango = km2.ketto_toroku_bango"

# 馬毎レース情報の騎手名略称・調教師名略称は、全角4文字に満たない名前の末尾を全角空白で埋めている
# （'武豊　　'）。騎手マスタ・調教師マスタの略称（'武豊'）と同じ値にするため、末尾の全角空白を除く。
_KISHU_NAME_EXPR = "RTRIM(u.kishumei_ryakusho, '　')"
_CHOKYOSHI_NAME_EXPR = "RTRIM(u.chokyoshimei_ryakusho, '　')"

SUBJECT_MAP: dict[Subject, SubjectMapping] = {
    Subject.UMA: SubjectMapping(
        group_col="u.bamei",
        name_col="u.bamei",
        code_col="u.ketto_toroku_bango",
        join_sql=None,
    ),
    Subject.KISHU: SubjectMapping(
        group_col=_KISHU_NAME_EXPR,
        name_col=_KISHU_NAME_EXPR,
        code_col="u.kishu_code",
        join_sql=None,
    ),
    Subject.CHOKYOSHI: SubjectMapping(
        group_col=_CHOKYOSHI_NAME_EXPR,
        name_col=_CHOKYOSHI_NAME_EXPR,
        code_col="u.chokyoshi_code",
        join_sql=None,
    ),
    Subject.BANUSHI: SubjectMapping(
        group_col="u.banushimei_hojinkaku_nashi",
        name_col="u.banushimei_hojinkaku_nashi",
        code_col="u.banushi_code",
        join_sql=None,
    ),
    Subject.SIRE: SubjectMapping(
        group_col="km2.ketto1_bamei",
        name_col="km2.ketto1_bamei",
        code_col=None,
        join_sql=_KM2_JOIN,
    ),
    Subject.SEISANSHA: SubjectMapping(
        group_col="km2.seisanshamei_hojinkaku_nashi",
        name_col="km2.seisanshamei_hojinkaku_nashi",
        code_col=None,
        join_sql=_KM2_JOIN,
    ),
}


# track_code → 左右 のマッピングを逆引きしたセット
_SAYUU_TRACK_CODES: dict[str, tuple[str, ...]] = {
    "左": ("11", "12", "13", "14", "15", "16", "23", "25", "27", "53"),
    "右": ("17", "18", "19", "20", "21", "22", "24", "26", "28"),
    "直": ("10", "29"),
}

# 馬場状態コードの有効値（「1」=良、「2」=稍重、「3」=重、「4」=不良）
_VALID_BABAJOTAI_CODES: frozenset[str] = frozenset({"1", "2", "3", "4"})


def _babajotai_code_expr(race_alias: str) -> str:
    """有効な馬場状態コードを取得するSQL式を返す.

    shiba_babajotai_code / dirt_babajotai_code のうち、空文字・'0'を除いた
    有効な方の値を返す。

    Args:
        race_alias (str): race_johoテーブルのSQLエイリアス

    Returns:
        str: COALESCEによる馬場状態コード取得式
    """
    a = race_alias
    return (
        "COALESCE("
        f"NULLIF(NULLIF(TRIM({a}.shiba_babajotai_code), ''), '0'), "
        f"NULLIF(NULLIF(TRIM({a}.dirt_babajotai_code), ''), '0')"
        ")"
    )


def build_race_condition_where(
    condition: RaceCondition,
    params: list[Any],
    race_alias: str = "r",
) -> list[str]:
    """RaceConditionからWHERE句のpartsリストを生成する.

    course_kubun / week_in_course の組み合わせは build_course_week_cte でCTE処理するため
    ここでは扱わない。course_kubun のみ（week_in_course=None）は WHERE 句として追加する。

    Args:
        condition (RaceCondition): レースフィルタ条件
        params (list[Any]): SQLパラメータリスト（末尾に追加される）
        race_alias (str): race_johoテーブルのSQLエイリアス（デフォルト: "r"）

    Returns:
        list[str]: WHERE句のpartsリスト

    Raises:
        ValueError: race_shubetsu / shiba_da / sayuu / babajotai_codes に未対応の値が指定された場合
    """
    a = race_alias
    where_parts: list[str] = []
    if condition.keibajo_codes:
        where_parts.append(f"{a}.keibajo_code = ANY(%s::TEXT[])")
        params.append(list(condition.keibajo_codes))
    if condition.kyori:
        where_parts.append(f"TRIM({a}.kyori)::INTEGER = %s")
        params.append(int(condition.kyori))
    if condition.year_from:
        where_parts.append(f"{a}.kaisai_nen >= %s")
        params.append(condition.year_from)
    if condition.year_to:
        where_parts.append(f"{a}.kaisai_nen <= %s")
        params.append(condition.year_to)
    if condition.grade_code:
        where_parts.append(f"{a}.grade_code = %s")
        params.append(condition.grade_code)
    if condition.kyoso_joken_codes:
        where_parts.append(f"{race_joken_code_expr(a)} = ANY(%s::INTEGER[])")
        params.append([int(c) for c in condition.kyoso_joken_codes])
    if condition.race_shubetsu:
        if condition.race_shubetsu == "平地":
            where_parts.append(f"TRIM({a}.track_code) BETWEEN '10' AND '29'")
        elif condition.race_shubetsu == "障害":
            where_parts.append(f"TRIM({a}.track_code) BETWEEN '51' AND '59'")
        else:
            raise ValueError(f"未対応の race_shubetsu です: {condition.race_shubetsu!r}")
    if condition.shiba_da:
        if condition.shiba_da == "芝":
            where_parts.append(
                f"(TRIM({a}.track_code) BETWEEN '10' AND '22' "
                f"OR TRIM({a}.track_code) BETWEEN '51' AND '59')"
            )
        elif condition.shiba_da == "ダ":
            where_parts.append(f"TRIM({a}.track_code) BETWEEN '23' AND '29'")
        else:
            raise ValueError(f"未対応の shiba_da です: {condition.shiba_da!r}")
    if condition.sayuu:
        codes = _SAYUU_TRACK_CODES.get(condition.sayuu)
        if codes is None:
            raise ValueError(f"未対応の sayuu です: {condition.sayuu!r}")
        placeholders = ", ".join(["%s"] * len(codes))
        where_parts.append(f"TRIM({a}.track_code) IN ({placeholders})")
        params.extend(list(codes))
    if condition.course_kubun and condition.week_in_course is None:
        where_parts.append(f"{a}.course_kubun = %s")
        params.append(condition.course_kubun)
    if condition.tokubetsu_kyoso_bango:
        where_parts.append(f"TRIM({a}.tokubetsu_kyoso_bango) = %s")
        params.append(condition.tokubetsu_kyoso_bango)
    if condition.kaisai_nichime:
        where_parts.append(f"{a}.kaisai_nichime::INTEGER = ANY(%s::INTEGER[])")
        params.append([int(v) for v in condition.kaisai_nichime])
    if condition.babajotai_codes:
        for code in condition.babajotai_codes:
            if code not in _VALID_BABAJOTAI_CODES:
                raise ValueError(f"未対応の babajotai_codes です: {code!r}")
        where_parts.append(f"{_babajotai_code_expr(a)} = ANY(%s::TEXT[])")
        params.append(list(condition.babajotai_codes))
    return where_parts


def build_course_week_cte(
    keibajo_codes: list[str] | None,
    course_kubun: str,
    week_in_course: int,
    cte_params: list[Any],
) -> tuple[str, str]:
    """コース区分・週番号フィルタ用CTEとJOIN句を生成する.

    同一コース区分内で前回開催日との差が2日超の場合に週番号を+1し、
    14日以上空いた場合は週番号を1にリセットする。
    3日間開催にも対応する。

    Args:
        keibajo_codes (list[str] | None): 競馬場コードフィルタ（複数指定可）。
            Noneまたは空リストの場合は全競馬場が対象。
        course_kubun (str): コース区分（例: 'C'）
        week_in_course (int): コース使用開始からの週番号（1以上の整数）
        cte_params (list[Any]): SQLパラメータリスト（末尾に追加される）

    Returns:
        str: CTE SQL文字列（WITHキーワードなし）
        str: JOIN句

    Raises:
        ValueError: week_in_course が1未満の場合
    """
    if week_in_course < 1:
        raise ValueError(f"week_in_course は1以上の整数を指定してください: {week_in_course!r}")
    keibajo_filter = "AND keibajo_code = ANY(%s::TEXT[])" if keibajo_codes else ""
    if keibajo_codes:
        cte_params.append(list(keibajo_codes))
    cte_params.extend([course_kubun, week_in_course])

    cte_sql = f"""
        cw_daily AS (
            SELECT DISTINCT
                keibajo_code, kaisai_nen, kaisai_kai, kaisai_nichime, course_kubun,
                TO_DATE(kaisai_nen || kaisai_gappi, 'YYYYMMDD') AS race_date
            FROM race_shosai
            WHERE course_kubun != '' {keibajo_filter}
        ),
        cw_with_group AS (
            SELECT *,
                SUM(CASE WHEN course_kubun != COALESCE(
                    LAG(course_kubun) OVER (
                        PARTITION BY keibajo_code, kaisai_nen ORDER BY kaisai_kai, kaisai_nichime
                    ), '_'
                ) THEN 1 ELSE 0 END)
                OVER (PARTITION BY keibajo_code, kaisai_nen ORDER BY kaisai_kai, kaisai_nichime)
                AS cw_group_id
            FROM cw_daily
        ),
        cw_with_rn AS (
            SELECT *,
                ROW_NUMBER() OVER (
                    PARTITION BY keibajo_code, kaisai_nen, cw_group_id
                    ORDER BY kaisai_kai, kaisai_nichime
                ) AS rn_in_group
            FROM cw_with_group
        ),
        cw_weeks(keibajo_code, kaisai_nen, kaisai_kai, kaisai_nichime, course_kubun,
                 cw_group_id, rn_in_group, race_date, week_in_course) AS (
            SELECT keibajo_code, kaisai_nen, kaisai_kai, kaisai_nichime, course_kubun,
                   cw_group_id, rn_in_group, race_date, 1
            FROM cw_with_rn
            WHERE rn_in_group = 1
            UNION ALL
            SELECT curr.keibajo_code, curr.kaisai_nen, curr.kaisai_kai, curr.kaisai_nichime,
                   curr.course_kubun, curr.cw_group_id, curr.rn_in_group, curr.race_date,
                CASE
                    WHEN (curr.race_date - prev.race_date) >= 14 THEN 1
                    WHEN (curr.race_date - prev.race_date) > 2 THEN prev.week_in_course + 1
                    ELSE prev.week_in_course
                END
            FROM cw_with_rn curr
            JOIN cw_weeks prev ON curr.keibajo_code = prev.keibajo_code
                AND curr.kaisai_nen = prev.kaisai_nen
                AND curr.cw_group_id = prev.cw_group_id
                AND curr.rn_in_group = prev.rn_in_group + 1
        ),
        cw_target AS (
            SELECT keibajo_code, kaisai_nen, kaisai_kai, kaisai_nichime
            FROM cw_weeks
            WHERE course_kubun = %s AND week_in_course = %s
        )"""

    join_sql = """JOIN cw_target ON r.keibajo_code = cw_target.keibajo_code
            AND r.kaisai_nen = cw_target.kaisai_nen
            AND r.kaisai_kai = cw_target.kaisai_kai
            AND r.kaisai_nichime = cw_target.kaisai_nichime"""

    return cte_sql, join_sql


def build_payout_ctes() -> str:
    """単勝・複勝払い戻しJOIN用のCTE SQL文字列を返す.

    haraimodoshiテーブルから単勝・複勝の払い戻し金額を正規化するCTEを生成する。
    CTE名: tansho_payouts, fukusho_payouts

    Returns:
        str: CTE SQL文字列（WITHキーワードなし、複数CTE）
    """
    return """fukusho_payouts AS (
            SELECT race_code, fukusho1_umaban AS umaban,
                   CAST(TRIM(fukusho1_haraimodoshikin) AS INTEGER) AS payout
            FROM haraimodoshi
            WHERE TRIM(fukusho1_haraimodoshikin) ~ '^[0-9]+$'
              AND TRIM(fukusho1_haraimodoshikin)::INTEGER > 0
            UNION ALL
            SELECT race_code, fukusho2_umaban,
                   CAST(TRIM(fukusho2_haraimodoshikin) AS INTEGER)
            FROM haraimodoshi WHERE TRIM(fukusho2_haraimodoshikin) ~ '^[0-9]+$'
              AND TRIM(fukusho2_haraimodoshikin)::INTEGER > 0
            UNION ALL
            SELECT race_code, fukusho3_umaban,
                   CAST(TRIM(fukusho3_haraimodoshikin) AS INTEGER)
            FROM haraimodoshi WHERE TRIM(fukusho3_haraimodoshikin) ~ '^[0-9]+$'
              AND TRIM(fukusho3_haraimodoshikin)::INTEGER > 0
        ),
        tansho_payouts AS (
            SELECT race_code, tansho1_umaban AS umaban,
                   CAST(TRIM(tansho1_haraimodoshikin) AS INTEGER) AS payout
            FROM haraimodoshi WHERE TRIM(tansho1_haraimodoshikin) ~ '^[0-9]+$'
              AND TRIM(tansho1_haraimodoshikin)::INTEGER > 0
        )"""


def shiba_da_expr(race_alias: str) -> str:
    """平地競走のトラックコードを芝ダ区分（'芝' / 'ダ'）に変換するSQL式を返す.

    障害競走など平地以外のトラックコードは NULL になる。

    Args:
        race_alias (str): race_shosaiテーブルのSQLエイリアス

    Returns:
        str: CASE式による芝ダ区分取得式
    """
    a = race_alias
    return (
        f"CASE WHEN TRIM({a}.track_code) BETWEEN '10' AND '22' THEN '芝' "
        f"WHEN TRIM({a}.track_code) BETWEEN '23' AND '29' THEN 'ダ' END"
    )


def overseas_condition(race_alias: str) -> str:
    """海外のレースかどうかを判定するSQLの条件式を返す.

    海外の競馬場の競馬場コードは英字で始まる（A6 イギリス、A8 フランスなど）。
    中央・地方の競馬場の競馬場コードは数字で始まる。

    Args:
        race_alias (str): race_shosaiテーブルのSQLエイリアス

    Returns:
        str: 競馬場コードが英字で始まる場合に真になる条件式
    """
    return f"{race_alias}.keibajo_code ~ '^[A-Z]'"


def kyori_expr(race_alias: str) -> str:
    """判定に使う距離（m）を返すSQL式を返す.

    海外のレースの距離は実際の距離をメートルにした値（2390m・1990m など）で入っているため、
    100m単位に四捨五入する（2390m → 2400m、2050m → 2100m）。
    中央・地方競馬の距離はそのまま返す。

    Args:
        race_alias (str): race_shosaiテーブルのSQLエイリアス

    Returns:
        str: 距離（整数）を返すSQL式
    """
    kyori = f"TRIM({race_alias}.kyori)::INTEGER"
    return (
        f"(CASE WHEN {overseas_condition(race_alias)} "
        f"THEN (ROUND({kyori} / 100.0) * 100)::INTEGER ELSE {kyori} END)"
    )


def mawari_expr(race_alias: str) -> str:
    """トラックコードを回り（'右' / '左'）に変換するSQL式を返す.

    中央競馬と海外のレースを判定する。
    直線コース（10, 29）と障害競走、地方競馬は NULL になる。

    Args:
        race_alias (str): race_shosaiテーブルのSQLエイリアス

    Returns:
        str: CASE式による回り取得式
    """
    a = race_alias
    return (
        f"CASE WHEN {a}.keibajo_code BETWEEN '01' AND '10' OR {overseas_condition(a)} THEN "
        f"(CASE WHEN TRIM({a}.track_code) IN "
        f"('17', '18', '19', '20', '21', '22', '24', '26', '28') THEN '右' "
        f"WHEN TRIM({a}.track_code) IN "
        f"('11', '12', '13', '14', '15', '16', '23', '25', '27') THEN '左' END) END"
    )


def hinba_gentei_expr(race_alias: str) -> str:
    """競走記号コードを牝馬限定の有無（'あり' / 'なし'）に変換するSQL式を返す.

    競走記号コードの2文字目が '2' のとき牝馬限定（020〜024、A20〜A24 など）となる。
    地方・海外競馬は NULL になる。

    Args:
        race_alias (str): race_shosaiテーブルのSQLエイリアス

    Returns:
        str: CASE式による牝馬限定取得式
    """
    a = race_alias
    return _jra_only_expr(
        a,
        f"(CASE WHEN SUBSTRING(TRIM({a}.kyoso_kigo_code) FROM 2 FOR 1) = '2' "
        f"THEN 'あり' ELSE 'なし' END)",
    )


def sedai_gentei_expr(race_alias: str) -> str:
    """競走種別コードを世代限定の有無（'あり' / 'なし'）に変換するSQL式を返す.

    2歳（11）・3歳（12）は世代限定あり、3歳以上（13, 18）・4歳以上（14, 19）は世代限定なし、
    それ以外（障害競走など）と地方・海外競馬は NULL になる。

    Args:
        race_alias (str): race_shosaiテーブルのSQLエイリアス

    Returns:
        str: CASE式による世代限定取得式
    """
    a = race_alias
    return _jra_only_expr(
        a,
        f"(CASE WHEN TRIM({a}.kyoso_shubetsu_code) IN ('11', '12') THEN 'あり' "
        f"WHEN TRIM({a}.kyoso_shubetsu_code) IN ('13', '14', '18', '19') THEN 'なし' END)",
    )


def stand_mae_hasso_expr(race_alias: str) -> str:
    """スタンド前発走の有無（'あり' / 'なし'）を判定するSQL式を返す.

    corner1〜4 は通過順に並んだコーナー番号、shukaisu1〜4 は各コーナーを最後に通過した周回数を表す。
    スタンド前から発走するレースは最初に通過するコーナーが1コーナーであり、
    4つのコーナーすべてで周回数が等しくなる。
    向正面から発走するレースでは3・4コーナーを1回多く通過するため、
    1-1, 2-1, 3-2, 4-2 のように周回数が揃わない。
    平地競走（トラックコード10〜29）のみ判定し、障害競走と地方・海外競馬は NULL になる。

    Args:
        race_alias (str): race_shosaiテーブルのSQLエイリアス

    Returns:
        str: CASE式によるスタンド前発走取得式
    """
    a = race_alias
    return _jra_only_expr(
        a,
        f"(CASE WHEN TRIM({a}.track_code) BETWEEN '10' AND '29' THEN "
        f"CASE WHEN TRIM({a}.corner1) = '1' "
        f"AND TRIM({a}.shukaisu1) = TRIM({a}.shukaisu2) "
        f"AND TRIM({a}.shukaisu2) = TRIM({a}.shukaisu3) "
        f"AND TRIM({a}.shukaisu3) = TRIM({a}.shukaisu4) "
        f"THEN 'あり' ELSE 'なし' END END)",
    )


def konkan_kyori_expr(race_alias: str) -> str:
    """距離を根幹距離かどうか（'あり' / 'なし'）に変換するSQL式を返す.

    根幹距離は400mで割り切れる距離（1200m・1600m・2000m・2400mなど）で、割り切れない距離
    （1400m・1800m・2200m・2500mなど）は非根幹距離となる。距離が0のレースは NULL になる。
    距離は kyori_expr() の値を使う。
    距離だけで決まるため、地方・海外競馬と障害競走も判定する。

    Args:
        race_alias (str): race_shosaiテーブルのSQLエイリアス

    Returns:
        str: CASE式による根幹距離取得式
    """
    kyori = kyori_expr(race_alias)
    return (
        f"(CASE WHEN {kyori} = 0 THEN NULL "
        f"WHEN MOD({kyori}, 400) = 0 THEN 'あり' ELSE 'なし' END)"
    )


def jockey_name_key_expr(ryakusho_expr: str) -> str:
    """騎手名略称から騎手名で比べるときのキーを返すSQL式を返す.

    海外のレースで騎手コードが '00000' の出走は、騎手名略称に姓のカタカナの先頭4文字が
    入っている（ビュイック → 'ビュイッ'）。空白（全角を含む）を除いた値をキーにする。

    Args:
        ryakusho_expr (str): 騎手名略称のSQL式

    Returns:
        str: 空白を除いた騎手名略称を返すSQL式
    """
    return f"REGEXP_REPLACE({ryakusho_expr}, '[ 　]', '', 'g')"


def kishu_master_name_key_expr(kishumei_expr: str) -> str:
    """騎手マスタの騎手名から騎手名で比べるときのキーを返すSQL式を返す.

    騎手名のうち最後の '．' より後ろ（'Ｗ．ビュイック' なら 'ビュイック'）から空白（全角を含む）を
    除き、先頭4文字をキーにする。'．' が無い騎手は騎手名全体から作る（'武　豊' なら '武豊'）。

    Args:
        kishumei_expr (str): kishu_master.kishumei のSQL式

    Returns:
        str: jockey_name_key_expr() のキーと比べられる騎手名のSQL式
    """
    surname = f"REGEXP_REPLACE({kishumei_expr}, '^.*．', '')"
    return f"LEFT({jockey_name_key_expr(surname)}, 4)"


def same_jockey_expr(
    past_alias: str,
    target_kishu_code_expr: str,
    target_name_key_expr: str,
) -> str:
    """過去走の騎手が対象の出走の騎手と同じかを判定するSQLの条件式を返す.

    過去走の騎手コードが '00000' の場合は騎手名で比べ、それ以外は騎手コードで比べる。
    騎手名で比べるため、姓の先頭4文字が同じ騎手（M.デムーロ騎手とC.デムーロ騎手など）は
    同じ騎手とみなす。

    Args:
        past_alias (str): 過去走の umagoto_race_joho テーブルのSQLエイリアス
        target_kishu_code_expr (str): 対象の出走の騎手コードのSQL式
        target_name_key_expr (str): 対象の出走の騎手の kishu_master_name_key_expr() のSQL式

    Returns:
        str: 同じ騎手のとき真になる条件式
    """
    p = past_alias
    return (
        f"(CASE WHEN {p}.kishu_code = '00000' "
        f"THEN {jockey_name_key_expr(f'{p}.kishumei_ryakusho')} = {target_name_key_expr} "
        f"ELSE {p}.kishu_code = {target_kishu_code_expr} END)"
    )


PAST_RACE_TOP_N_FILTER_OPS = frozenset({"==", "!=", ">=", "<=", ">", "<", "in", "not_in"})


def build_past_race_top_n_filter_clause(
    filt: dict[str, Any],
    params: list[Any],
    column_map: dict[str, tuple[str, bool]],
) -> str:
    """past_race_top_n_count の filters 1要素からWHERE句を返す.

    Args:
        filt (dict[str, Any]): {"column": str, "op": str, "value": Any} 形式のフィルタ定義
        params (list[Any]): SQLパラメータリスト（末尾に追加される）
        column_map (dict[str, tuple[str, bool]]): 列名 -> (SQL式, 数値列か) のマップ

    Returns:
        str: WHERE句に使える比較述語

    Raises:
        ValueError: column が column_map に存在しない場合
        ValueError: op が PAST_RACE_TOP_N_FILTER_OPS に存在しない場合
        ValueError: op が in/not_in で value が空でないリスト・タプル以外の場合
    """
    column = filt["column"]
    op = filt["op"]
    value = filt["value"]
    if column not in column_map:
        raise ValueError(f"past_race_top_n_count の filters で未対応の column です: {column!r}")
    if op not in PAST_RACE_TOP_N_FILTER_OPS:
        raise ValueError(f"past_race_top_n_count の filters で未対応の op です: {op!r}")
    sql_expr, is_numeric = column_map[column]
    if op in ("in", "not_in"):
        if not isinstance(value, (list, tuple)) or not value:
            raise ValueError(
                "past_race_top_n_count の filters: "
                "in/not_inには空リストではないリストかタプルを指定してください"
            )
        placeholders = ", ".join(["%s"] * len(value))
        params.extend(int(v) if is_numeric else str(v) for v in value)
        return f"{sql_expr} {'IN' if op == 'in' else 'NOT IN'} ({placeholders})"
    sql_op = "=" if op == "==" else op
    params.append(int(value) if is_numeric else str(value))
    return f"{sql_expr} {sql_op} %s"


def _jra_only_expr(race_alias: str, case_expr: str) -> str:
    """中央競馬（keibajo_code '01'〜'10'）のレースに限定して式を評価するSQL式を返す.

    地方・海外競馬は条件を判定できないため NULL になる。

    Args:
        race_alias (str): race_shosaiテーブルのSQLエイリアス
        case_expr (str): 中央競馬のレースで評価する式

    Returns:
        str: 中央競馬以外で NULL になるCASE式
    """
    return f"CASE WHEN {race_alias}.keibajo_code BETWEEN '01' AND '10' THEN {case_expr} END"
