from housing_watch.keys import building_key, room_key


def test_building_key_ignores_width_and_spaces():
    assert building_key("パークハイツ　Ａ棟", "神奈川県横浜市港北区新横浜１") == building_key(
        "パークハイツ A棟", "神奈川県横浜市港北区新横浜1"
    )


def test_building_key_is_16_hex():
    k = building_key("X", "Y")
    assert len(k) == 16 and int(k, 16) >= 0


def test_room_key_differs_by_floor():
    assert room_key("X", "Y", 2, "1LDK", 40.1) != room_key("X", "Y", 3, "1LDK", 40.1)


def test_room_key_area_rounding():
    assert room_key("X", "Y", 2, "1LDK", 40.1) == room_key("X", "Y", 2, "1LDK", 40.10)


def test_room_key_handles_none():
    assert room_key(None, None, None, None, None) == room_key(None, None, None, None, None)
