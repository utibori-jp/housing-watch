from housing_watch.keys import building_key, chome_address, room_key


def test_building_key_ignores_width_and_spaces():
    assert building_key("パークハイツ　Ａ棟", "神奈川県横浜市港北区新横浜１") == building_key(
        "パークハイツ A棟", "神奈川県横浜市港北区新横浜1"
    )


def test_building_key_is_16_hex():
    k = building_key("X", "Y")
    assert len(k) == 16 and int(k, 16) >= 0


def test_chome_address_matches_suumo_and_athome_forms():
    assert chome_address("神奈川県横浜市神奈川区羽沢南２") == "横浜市神奈川区羽沢南2"
    assert chome_address("横浜市神奈川区羽沢南２丁目") == "横浜市神奈川区羽沢南2"


def test_chome_address_reads_kanji_numerals():
    assert chome_address("横浜市保土ケ谷区星川三丁目") == "横浜市保土ケ谷区星川3"
    assert chome_address("横浜市港北区日吉十二丁目") == "横浜市港北区日吉12"


def test_chome_address_drops_block_numbers():
    assert chome_address("横浜市港北区綱島西２丁目１４－３") == "横浜市港北区綱島西2"
    assert chome_address("横浜市港北区綱島西2-14-3") == "横浜市港北区綱島西2"


def test_chome_address_without_chome_is_kept_whole():
    assert chome_address("横浜市保土ケ谷区上菅田町") == "横浜市保土ケ谷区上菅田町"


def test_chome_address_none():
    assert chome_address(None) == ""


def test_room_key_ignores_building_name():
    # SUUMO often hides the name ("相鉄本線 西谷駅 2階建 築2年") for the same room.
    assert room_key("神奈川県横浜市保土ケ谷区上菅田町", 1, "2LDK", 72.5) == room_key(
        "横浜市保土ケ谷区上菅田町", 1, "2LDK", 72.50
    )


def test_room_key_matches_across_sites():
    assert room_key("神奈川県横浜市神奈川区羽沢南１", 2, "2LDK", 62.93) == room_key(
        "横浜市神奈川区羽沢南１丁目", 2, "2LDK", 62.93
    )


def test_room_key_differs_by_floor():
    assert room_key("Y", 2, "1LDK", 40.1) != room_key("Y", 3, "1LDK", 40.1)


def test_room_key_differs_by_area():
    assert room_key("Y", 2, "1LDK", 40.1) != room_key("Y", 2, "1LDK", 40.2)


def test_room_key_handles_none():
    assert room_key(None, None, None, None) == room_key(None, None, None, None)
