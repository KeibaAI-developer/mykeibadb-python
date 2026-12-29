"""umagoto_race_joho の出走の行を絞るSQL部品モジュール."""

from keiba_domain import IJO_KUBUN_CODE_TO_NAME, IjoKubun

# 出走したが着順が付かなかった馬の異常区分コード（競走中止・失格）
_UNPLACED_IJO_KUBUN_CODES = tuple(
    code
    for code, ijo_kubun in IJO_KUBUN_CODE_TO_NAME.items()
    if ijo_kubun in (IjoKubun.KYOSO_CHUSHI, IjoKubun.SHIKKAKU)
)


def ran_entry_condition(alias: str, *, history: bool = False) -> str:
    """umagoto_race_joho の行のうち、出走しなかった馬の行でない行に絞る SQL の条件式を返す.

    出走馬名表に載ったあと出馬表に載らなかった馬の行（行のデータ区分が 1 で、
    同じレースの race_shosai のデータ区分が 1 でない行）を除く。
    出馬表の発表前（race_shosai のデータ区分も 1）の行と、データ区分が NULL の行
    （apply_virtual_race で差し込んだ仮のレースの行）は残す。
    race_shosai は条件式の中のサブクエリで引くため、呼び出し側で結合する必要はない。
    行のデータ区分の比較をサブクエリの中に置き、NOT EXISTS だけの条件にしている。
    OR でつなぐと、反結合にならず大きな集計の実行計画が遅くなるため。
    history を True にすると、race_shosai を public. 付きで引き、apply_virtual_race で上書きした
    表を読まない。

    Args:
        alias (str): umagoto_race_joho のSQLエイリアス
        history (bool): alias が対象の出走より前の過去の出走か。過去の出走は仮のレースの行を
            含まないので、上書きした表を読まずにインデックスを使えるようにする。

    Returns:
        str: WHERE 句に AND でつなげる条件式
    """
    # サブクエリの別名を引数の別名から作り、外側の別名を隠さないようにする
    rs = f"{alias}_ran_rs"
    table = "public.race_shosai" if history else "race_shosai"
    return (
        f"NOT EXISTS (SELECT 1 FROM {table} {rs} "
        f"WHERE {rs}.race_code = {alias}.race_code "
        f"AND {alias}.data_kubun = '1' AND {rs}.data_kubun <> '1')"
    )


def tallied_entry_condition(alias: str) -> str:
    """着度数集計の対象にする出走に絞る SQL の条件式を返す.

    着順が付いた出走と、競走中止・失格の出走を残す。競走中止と失格は確定着順が 00 になるが、
    馬券は外れになるため、着外として出走数に含める。
    出走取消・発走除外・競走除外の出走と、結果が無い出走（発走前や中止になったレースの出走）は除く。
    ran_entry_condition の条件も含む。

    Args:
        alias (str): umagoto_race_joho のSQLエイリアス

    Returns:
        str: WHERE 句に AND でつなげる条件式
    """
    unplaced_codes = ", ".join(f"'{code}'" for code in _UNPLACED_IJO_KUBUN_CODES)
    return (
        f"(({alias}.kakutei_chakujun ~ '^[0-9]{{2}}$' AND {alias}.kakutei_chakujun != '00') "
        f"OR {alias}.ijo_kubun_code IN ({unplaced_codes})) "
        f"AND {ran_entry_condition(alias)}"
    )
