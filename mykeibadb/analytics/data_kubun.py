"""レースと出走のデータ区分の定義モジュール."""

# 全馬の着順が確定しているデータ区分（5〜7=JRA、A=地方、B=海外）
FINISHED_DATA_KUBUN_CODES: frozenset[str] = frozenset({"5", "6", "7", "A", "B"})

# 行われなかったレースのデータ区分（0=削除、9=レース中止）
NOT_HELD_DATA_KUBUN_CODES: frozenset[str] = frozenset({"0", "9"})
