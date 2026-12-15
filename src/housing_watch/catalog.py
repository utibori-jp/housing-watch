"""catalog.duckdb: views and comments over the parquet files, no data of its own.

The daily job never opens this file. It only writes parquet, and the views pick
new files up through their globs, so the MCP server's read-only connection and
the job never contend for a lock.
"""

from __future__ import annotations

from pathlib import Path

import duckdb

from .store import DETAIL_COLUMNS, RUN_COLUMNS, SNAPSHOT_COLUMNS, TRADE_COLUMNS, _write_parquet

ALLOWED_STATEMENTS = {"SELECT", "EXPLAIN"}
# An all-NULL row-free file per dataset, so the views bind before the first run.
EMPTY_PARTITION = "dt=1970-01-01"


class QueryRejected(Exception):
    pass


VIEW_COMMENTS = {
    "snapshots": "日次スナップショット。1行 = ある日にある検索結果に載っていた1掲載。同じ部屋でも仲介会社ごとに別の listing_id で別の行になる。金額はすべて円の整数、面積は㎡。",
    "room_daily": "部屋 (room_key) × 日の集計。その日の掲載のうち最安のもの。latest / room_history / events の材料。",
    "latest": "最新の取得日に掲載されている部屋。room_key で名寄せし、複数の掲載があれば total_monthly_yen が最安の掲載を代表にする。listing_count は名寄せした掲載の数。最新日に失敗した検索の部屋はここに出ないので、runs も見ること。",
    "room_history": "部屋ごとの掲載履歴。first_seen は初めて見た日、last_seen は最後に見た日。gone_date は、その部屋が載っていた検索が last_seen の後に初めて動いた日で、まだ掲載中なら NULL。検索が失敗した日や止めた検索は数えない。gone は「この検索結果から消えた」という意味で、成約とは限らない (max_pages での打ち切り、条件外への賃料変更、その日の取得失敗でも起きる)。",
    "events": "日次の差分。event_type は new (初めて見た。その検索が最初に動いた日の分は出さない) / gone (検索結果から消えた。成約とは限らない) / price_down / price_up (total_monthly_yen が前回の取得日から変わった)。",
    "details": "詳細ページから読んだ掲載ごとの情報。1行 = 1掲載 (同じ掲載を何度取っても最新の1行)。詳細は掲載ごとに一度だけ取る。latest にも同じ列が付いている。",
    "trades": "不動産情報ライブラリ (国土交通省) の不動産取引価格。1行 = 1件の売買。賃料ではなく売買価格。price_kind は trade (取引価格: 登記と買主アンケートから) / contract (成約価格: レインズの成約、2021年から)。同じ売買が両方に載ることがあるので、件数は種類ごとに数える。個別の取引が特定されないよう地区 (町名) 単位で、価格は上から2桁に丸められている。賃貸専用の建物は部屋単位で売買されないので出てこない。月1回の取得。",
    "district_stations": "地区 (町名) と駅の対応。SUUMO で見た部屋の住所と最寄り駅 (徒歩15分以内) から作る。部屋を見たことのない地区は出てこない。rooms_seen はその地区・駅で見た部屋の数。",
    "trade_districts": "地区ごとの分譲マンション (中古マンション等) の売買の集計。family は 45㎡以上かつ 2部屋以上の間取り。ファミリー向けの分譲が多い地区ほど分譲賃貸が出やすい、という目安に使う。stations は district_stations から、見た部屋の多い順。",
    "station_supply": "駅ごとのまとめ。売買の件数は、その駅が district_stations に出る地区の合計 (地区は複数の駅にまたがるので、駅をまたいで足すと二重に数える)。family_trades_last_4q は取得済みデータの最新4四半期。rooms_listed_now は latest のうち徒歩10分以内、rooms_seen はこれまでの snapshots 全体で徒歩10分以内に見た部屋の数。",
    "runs": "実行ログ。1行 = 1回の実行の1検索。status は ok / partial (リクエスト上限で途中まで) / failed。件数の急減はここで見る。search_id が _details の行は詳細ページの取得で、message に翌日に回った件数が出る。",
}

COLUMN_COMMENTS = {
    "snapshots": {
        "snapshot_date": "取得日 (JST)",
        "listing_id": "掲載ID。URL 中の ID。同じ部屋でも仲介会社ごとに別",
        "room_key": "同じ部屋の名寄せキー。住所(丁目まで)・階・間取り・面積を正規化してハッシュ化したもの。建物名は使わないのでサイトをまたいで一致する",
        "building_key": "建物名と住所のハッシュ",
        "rent_yen": "賃料 (円/月)。NULL はパース失敗で、元の文字列は rent_raw",
        "admin_fee_yen": "管理費・共益費 (円/月)。「-」は 0",
        "total_monthly_yen": "賃料 + 管理費 (円/月)",
        "deposit_months": "敷金 (賃料の何か月分)。「-」は 0。元の文字列は deposit_raw",
        "key_money_months": "礼金 (賃料の何か月分)。「-」は 0。元の文字列は key_money_raw",
        "area_sqm": "専有面積 (㎡)",
        "floor": "所在階。地下は負数、メゾネットは下の階",
        "floors_total": "建物の地上階数",
        "built_ym": "築年月。一覧ページには出ないので現状は常に NULL",
        "building_age_years": "築年数。新築は 0",
        "stations": "駅アクセス (最大3件)。walk_min はバス・車の場合 NULL",
        "nearest_walk_min": "徒歩で行ける駅のうち最短の徒歩分",
        "url": "掲載ページの URL",
        "page_no": "検索結果の何ページ目に載っていたか",
        "rank_in_page": "ページ内の順位 (1始まり)",
    },
    "latest": {
        "listing_count": "この部屋を載せている掲載の数",
        "search_id": "代表掲載が載っていた検索の1つ (名前順で最初)。エリア別に数えるときは search_ids を使う",
        "search_ids": "この部屋が載っていた検索すべて。検索の範囲が重なると複数になる。エリア別の集計は list_contains(search_ids, '...') で",
        "total_monthly_yen": "代表掲載の賃料 + 管理費 (円/月)",
        "built_ym": "築年月 (詳細ページから。未取得なら NULL)",
        "structure": "構造 (鉄筋コン / 鉄骨 / 木造 など、SUUMO の表記のまま)",
        "direction": "向き (主要採光面)",
        "gas": "都市ガス / プロパンガス。設備欄に書いていなければ NULL",
        "features": "部屋の特徴・設備の一覧",
        "conditions": "入居条件 (二人入居可、ペット相談 など)",
        "move_in": "入居可能時期",
        "deposit_yen": "敷金 (円)",
        "key_money_yen": "礼金 (円)",
        "guarantor_initial_yen": "保証会社の初回保証料 (円)。読めなければ NULL、元の文は guarantor_raw",
        "guarantor_monthly_yen": "保証会社の毎月の保証料 (円/月)。年額は12で割った値",
        "other_initial_yen": "ほか初期費用 (清掃・鍵交換など、円)。元の文は other_initial_raw",
        "other_monthly_yen": "ほか諸費用のうち毎月かかる分 (円/月)。期間が書かれていない金額があると NULL、元の文は other_costs_raw",
        "other_one_time_yen": "ほか諸費用のうち期間の書かれていない金額 (退去時清掃など一度きり、円)",
        "insurance_yen": "火災保険 2年分 (円)。「要」とだけ書かれて金額がないものは 2万円 と仮定",
        "renewal_months": "更新料 (賃料の何か月分)。備考に書いてあるときだけ。NULL は不明で、0 ではない",
        "cost_complete": "費用の欄をすべて読めたか。false の部屋は実質月額が実際より低く出ている可能性がある",
        "effective_monthly_yen": "実質月額 (円/月) = 賃料 + 管理費 + 毎月の保証料 + 毎月の諸費用 + (礼金 + ほか初期費用 + ほか諸費用の一度きりの分 + 初回保証料 + 火災保険2年 + 更新料) / 24。敷金は戻る前提で入れない。仲介手数料は入れない",
        "effective_monthly_with_brokerage_yen": "実質月額に仲介手数料 (賃料 1.1 か月分と仮定) の 1/24 を足したもの",
        "best_effective_monthly_yen": "この部屋の掲載のうち実質月額が最も安いもの。仲介会社によって初期費用が違う",
        "best_effective_listing_id": "best_effective_monthly_yen の掲載ID",
        "details_fetched_date": "詳細ページを取った日。NULL はまだ取っていない",
    },
    "trade_districts": {
        "condo_trades": "中古マンション等の取引価格の件数 (全期間、全サイズ)",
        "family_trades": "そのうち 45㎡以上・2部屋以上の件数",
        "family_contracts": "成約価格 (レインズ) のうち 45㎡以上・2部屋以上の件数。取引価格と同じ売買を含みうる",
        "family_median_price_yen": "45㎡以上・2部屋以上の売買価格の中央値 (円、両方の種類)",
        "family_median_price_per_sqm_yen": "同じく㎡単価の中央値 (円/㎡)",
        "family_median_building_year": "同じく建築年の中央値",
    },
    "room_history": {
        "days_listed": "first_seen から last_seen までの日数 (両端を含む)",
        "price_history": "取得日ごとの最安 total_monthly_yen の推移",
        "tracked_since": "この部屋が載る検索が初めて動いた日。first_seen がこれより後なら新着",
    },
}


def _q(s: str) -> str:
    return s.replace("'", "''")


def _ensure_empty_partition(data_dir: Path) -> None:
    for kind, columns, name in (
        ("snapshots", SNAPSHOT_COLUMNS, "_empty.parquet"),
        ("runs", RUN_COLUMNS, "_empty.parquet"),
        ("details", DETAIL_COLUMNS, "_empty.parquet"),
        ("trades", TRADE_COLUMNS, "_empty.parquet"),
    ):
        # Rewritten every time, so it carries the columns of this version even
        # when every file written before an upgrade lacks the new ones.
        _write_parquet(data_dir / kind / EMPTY_PARTITION / name, columns, [])


def _view_sql(data_dir: Path) -> list[str]:
    snaps = _q((data_dir / "snapshots").as_posix() + "/**/*.parquet")
    runs = _q((data_dir / "runs").as_posix() + "/**/*.parquet")
    details = _q((data_dir / "details").as_posix() + "/**/*.parquet")
    trades = _q((data_dir / "trades").as_posix() + "/**/*.parquet")
    return [
        f"""CREATE OR REPLACE VIEW snapshots AS
            SELECT * EXCLUDE (dt) FROM read_parquet('{snaps}', hive_partitioning = true, union_by_name = true)""",
        f"""CREATE OR REPLACE VIEW runs AS
            SELECT * EXCLUDE (dt) FROM read_parquet('{runs}', hive_partitioning = true, union_by_name = true)""",
        """CREATE OR REPLACE VIEW room_daily AS
            SELECT snapshot_date, room_key,
                   arg_min(listing_id, total_monthly_yen) AS listing_id,
                   min(total_monthly_yen) AS total_monthly_yen,
                   arg_min(rent_yen, total_monthly_yen) AS rent_yen,
                   arg_min(url, total_monthly_yen) AS url,
                   any_value(building_name) AS building_name,
                   any_value(layout) AS layout
            FROM snapshots
            GROUP BY snapshot_date, room_key""",
        f"""CREATE OR REPLACE VIEW details AS
            SELECT * EXCLUDE (dt) FROM read_parquet('{details}', hive_partitioning = true, union_by_name = true)
            WHERE listing_id IS NOT NULL
            QUALIFY row_number() OVER (PARTITION BY listing_id ORDER BY fetched_date DESC, fetched_at DESC NULLS LAST) = 1""",
        """CREATE OR REPLACE VIEW latest AS
            WITH today AS (
                SELECT * FROM snapshots
                WHERE snapshot_date = (SELECT max(snapshot_date) FROM snapshots)
            ),
            room_searches AS (
                SELECT room_key, list(DISTINCT search_id ORDER BY search_id) AS search_ids
                FROM today GROUP BY room_key
            ),
            cur AS (
                SELECT * FROM today
                QUALIFY row_number() OVER (PARTITION BY listing_id ORDER BY search_id) = 1
            ),
            ranked AS (
                SELECT cur.*,
                       row_number() OVER (PARTITION BY room_key ORDER BY total_monthly_yen NULLS LAST, listing_id) AS rn,
                       count(*) OVER (PARTITION BY room_key) AS listing_count,
                       min(d.effective_monthly_yen) OVER (PARTITION BY room_key) AS best_effective_monthly_yen,
                       arg_min(cur.listing_id, d.effective_monthly_yen) OVER (PARTITION BY room_key) AS best_effective_listing_id
                FROM cur LEFT JOIN details d USING (listing_id)
            )
            SELECT r.* EXCLUDE (rn, built_ym), rs.search_ids,
                   coalesce(d.built_ym, r.built_ym) AS built_ym,
                   d.structure, d.direction, d.total_units, d.gas, d.features, d.move_in, d.conditions,
                   d.deposit_yen, d.key_money_yen,
                   d.guarantor_raw, d.guarantor_initial_yen, d.guarantor_monthly_yen,
                   d.other_initial_raw, d.other_initial_yen, d.other_costs_raw, d.other_monthly_yen, d.other_one_time_yen,
                   d.insurance_yen, d.renewal_months, d.cost_complete,
                   d.effective_monthly_yen, d.effective_monthly_with_brokerage_yen,
                   d.fetched_date AS details_fetched_date
            FROM ranked r LEFT JOIN details d USING (listing_id) JOIN room_searches rs USING (room_key)
            WHERE r.rn = 1""",
        # A room is judged only against the days its own searches ran. Otherwise
        # adding a search would mark everything on it new, and a search that
        # failed or was disabled would mark everything on it gone.
        """CREATE OR REPLACE VIEW room_history AS
            WITH search_days AS (SELECT DISTINCT search_id, snapshot_date AS d FROM snapshots),
            room_searches AS (SELECT DISTINCT room_key, search_id FROM snapshots),
            room_days AS (
                SELECT DISTINCT rs.room_key, sd.d
                FROM room_searches rs JOIN search_days sd USING (search_id)
            ),
            h AS (
                SELECT room_key,
                       any_value(building_name) AS building_name,
                       any_value(layout) AS layout,
                       min(snapshot_date) AS first_seen,
                       max(snapshot_date) AS last_seen,
                       list(struct_pack(snapshot_date, total_monthly_yen) ORDER BY snapshot_date) AS price_history,
                       arg_max(url, snapshot_date) AS url
                FROM room_daily GROUP BY room_key
            ),
            bounds AS (
                SELECT h.room_key,
                       min(rd.d) AS tracked_since,
                       min(rd.d) FILTER (WHERE rd.d > h.last_seen) AS gone_date
                FROM h JOIN room_days rd USING (room_key)
                GROUP BY h.room_key
            )
            SELECT h.room_key, h.building_name, h.layout, h.first_seen, h.last_seen, b.gone_date,
                   (h.last_seen - h.first_seen) + 1 AS days_listed,
                   h.price_history, h.url, b.tracked_since
            FROM h JOIN bounds b USING (room_key)""",
        """CREATE OR REPLACE VIEW events AS
            WITH changes AS (
                SELECT snapshot_date, room_key, url,
                       lag(total_monthly_yen) OVER w AS old_total,
                       total_monthly_yen AS new_total,
                       lag(rent_yen) OVER w AS old_rent,
                       rent_yen AS new_rent,
                       lag(snapshot_date) OVER w AS prev_date
                FROM room_daily
                WINDOW w AS (PARTITION BY room_key ORDER BY snapshot_date)
            )
            SELECT first_seen AS event_date, 'new' AS event_type, room_key, building_name, layout,
                   NULL::INTEGER AS old_total_monthly_yen,
                   (price_history[1]).total_monthly_yen AS new_total_monthly_yen, url
            FROM room_history WHERE first_seen > tracked_since
            UNION ALL
            SELECT gone_date, 'gone', room_key, building_name, layout,
                   price_history[-1].total_monthly_yen, NULL::INTEGER, url
            FROM room_history WHERE gone_date IS NOT NULL
            UNION ALL
            SELECT c.snapshot_date,
                   CASE WHEN c.new_total < c.old_total THEN 'price_down' ELSE 'price_up' END,
                   c.room_key, h.building_name, h.layout, c.old_total, c.new_total, c.url
            FROM changes c JOIN room_history h USING (room_key)
            WHERE c.prev_date IS NOT NULL AND c.new_total IS DISTINCT FROM c.old_total
              AND c.old_total IS NOT NULL AND c.new_total IS NOT NULL""",
        f"""CREATE OR REPLACE VIEW trades AS
            SELECT * REPLACE (translate(municipality, 'ヶヵ', 'ケカ') AS municipality,
                              translate(district_name, 'ヶヵ', 'ケカ') AS district_name)
            FROM read_parquet('{trades}', hive_partitioning = false, union_by_name = true)
            WHERE period_year IS NOT NULL""",
        # The district part of a listing's address: what follows the city, up to
        # the first digit or the kanji 丁目. 不動産情報ライブラリ names districts the same way,
        # except that SUUMO writes 保土ヶ谷 with a small ヶ and MLIT with ケ; both
        # sides are folded to the large one.
        """CREATE OR REPLACE VIEW district_stations AS
            WITH rooms AS (
                SELECT DISTINCT room_key, translate(city, 'ヶヵ', 'ケカ') AS municipality, stations,
                       translate(regexp_replace(
                           regexp_replace(substr(address, length(prefecture) + length(city) + 1), '[0-9０-９].*$', ''),
                           '[一二三四五六七八九十]+丁目.*$', ''), 'ヶヵ', 'ケカ') AS district_name
                FROM snapshots
                WHERE starts_with(address, prefecture || city)
            )
            SELECT municipality, district_name, st.station,
                   count(DISTINCT room_key) AS rooms_seen,
                   min(st.walk_min) AS min_walk_min
            FROM rooms, unnest(stations) AS t(st)
            WHERE district_name <> '' AND st.walk_min <= 15
            GROUP BY ALL""",
        """CREATE OR REPLACE VIEW trade_districts AS
            WITH c AS (
                SELECT *, area_sqm >= 45 AND regexp_matches(coalesce(floor_plan, ''), '^[2-9]') AS family
                FROM trades WHERE type = '中古マンション等'
            ),
            ds AS (
                SELECT municipality, district_name, list(station ORDER BY rooms_seen DESC, station) AS stations
                FROM district_stations GROUP BY ALL
            )
            SELECT c.municipality, c.district_name,
                   count(*) FILTER (WHERE price_kind = 'trade') AS condo_trades,
                   count(*) FILTER (WHERE price_kind = 'trade' AND family) AS family_trades,
                   count(*) FILTER (WHERE price_kind = 'contract' AND family) AS family_contracts,
                   median(trade_price_yen) FILTER (WHERE family) AS family_median_price_yen,
                   median(price_per_sqm_yen) FILTER (WHERE family) AS family_median_price_per_sqm_yen,
                   median(building_year) FILTER (WHERE family) AS family_median_building_year,
                   min(period_year) AS from_year, max(period_year) AS to_year,
                   any_value(ds.stations) AS stations
            FROM c LEFT JOIN ds USING (municipality, district_name)
            GROUP BY c.municipality, c.district_name""",
        """CREATE OR REPLACE VIEW station_supply AS
            WITH ds AS (SELECT DISTINCT municipality, district_name, station FROM district_stations),
            c AS (
                SELECT ds.station, t.*,
                       t.area_sqm >= 45 AND regexp_matches(coalesce(t.floor_plan, ''), '^[2-9]') AS family,
                       t.period_year * 4 + t.period_quarter
                           > (SELECT max(period_year * 4 + period_quarter) FROM trades) - 4 AS recent
                FROM trades t JOIN ds USING (municipality, district_name)
                WHERE t.type = '中古マンション等'
            ),
            sales AS (
                SELECT station,
                       count(DISTINCT district_name) AS districts,
                       count(*) FILTER (WHERE price_kind = 'trade' AND family) AS family_trades,
                       count(*) FILTER (WHERE price_kind = 'trade' AND family AND recent) AS family_trades_last_4q,
                       count(*) FILTER (WHERE price_kind = 'contract' AND family) AS family_contracts,
                       median(trade_price_yen) FILTER (WHERE family) AS family_median_price_yen,
                       median(price_per_sqm_yen) FILTER (WHERE family) AS family_median_price_per_sqm_yen
                FROM c GROUP BY station
            ),
            now AS (
                SELECT st.station, count(DISTINCT room_key) AS rooms_listed_now,
                       median(effective_monthly_yen) AS median_effective_monthly_yen
                FROM latest, unnest(stations) AS t(st) WHERE st.walk_min <= 10 GROUP BY 1
            ),
            seen AS (
                SELECT st.station, count(DISTINCT room_key) AS rooms_seen
                FROM snapshots, unnest(stations) AS t(st) WHERE st.walk_min <= 10 GROUP BY 1
            ),
            names AS (SELECT station FROM sales UNION SELECT station FROM now UNION SELECT station FROM seen)
            SELECT names.station, sales.* EXCLUDE (station),
                   coalesce(now.rooms_listed_now, 0) AS rooms_listed_now, now.median_effective_monthly_yen,
                   coalesce(seen.rooms_seen, 0) AS rooms_seen
            FROM names LEFT JOIN sales USING (station) LEFT JOIN now USING (station) LEFT JOIN seen USING (station)""",
    ]


def init_catalog(data_dir: Path) -> Path:
    """(Re)create catalog.duckdb next to the parquet it describes."""
    data_dir = Path(data_dir).resolve()
    data_dir.mkdir(parents=True, exist_ok=True)
    _ensure_empty_partition(data_dir)
    # Made here, as the app user, before the MCP container mounts it by subPath.
    (data_dir / "searches").mkdir(exist_ok=True)
    db = data_dir / "catalog.duckdb"
    tmp = db.with_name(db.name + ".tmp")
    tmp.unlink(missing_ok=True)
    con = duckdb.connect(str(tmp))
    try:
        for sql in _view_sql(data_dir):
            con.execute(sql)
        for view, text in VIEW_COMMENTS.items():
            con.execute(f"COMMENT ON VIEW {view} IS '{_q(text)}'")
        for view, cols in COLUMN_COMMENTS.items():
            for col, text in cols.items():
                con.execute(f"COMMENT ON COLUMN {view}.{col} IS '{_q(text)}'")
        con.execute("CHECKPOINT")
    finally:
        con.close()
    db.unlink(missing_ok=True)
    tmp.replace(db)
    return db


def _connect(db_path: Path) -> duckdb.DuckDBPyConnection:
    data_dir = Path(db_path).resolve().parent
    con = duckdb.connect(str(db_path), read_only=True)
    # Only the parquet the views read, nothing else on the pod's disk. The
    # order matters: allowed_directories cannot change once external access
    # is off, and nothing can change once the configuration is locked.
    dirs = [(data_dir / kind).as_posix() + "/" for kind in ("snapshots", "runs", "details", "trades")]
    con.execute("SET allowed_directories = ?", [dirs])
    con.execute("SET enable_external_access = false")
    con.execute("SET lock_configuration = true")
    return con


def run_query(db_path: Path, sql: str, max_rows: int = 500) -> dict:
    con = _connect(db_path)
    try:
        try:
            statements = con.extract_statements(sql)
        except duckdb.Error as e:
            raise QueryRejected(str(e)) from e
        if len(statements) != 1:
            raise QueryRejected("send exactly one statement")
        kind = statements[0].type.name
        if kind not in ALLOWED_STATEMENTS:
            raise QueryRejected(f"only SELECT is allowed, got {kind}")
        try:
            cur = con.execute(sql)
            columns = [d[0] for d in cur.description]
            rows = cur.fetchmany(max_rows + 1)
        except duckdb.Error as e:
            raise QueryRejected(str(e)) from e
    finally:
        con.close()
    return {
        "columns": columns,
        "rows": [list(r) for r in rows[:max_rows]],
        "truncated": len(rows) > max_rows,
    }


def describe(db_path: Path) -> str:
    con = _connect(db_path)
    try:
        views = con.execute(
            "SELECT view_name, comment FROM duckdb_views() WHERE NOT internal ORDER BY view_name"
        ).fetchall()
        cols = con.execute(
            "SELECT table_name, column_name, data_type, comment FROM duckdb_columns() "
            "WHERE NOT internal ORDER BY table_name, column_index"
        ).fetchall()
    finally:
        con.close()
    out = []
    for name, comment in views:
        out.append(f"## {name}\n{comment or ''}")
        for t, c, typ, cc in cols:
            if t == name:
                out.append(f"- {c} {typ}" + (f": {cc}" if cc else ""))
        out.append("")
    return "\n".join(out)
