from agent.collectors.city_sales import classify_validity, parse_line


def test_parse_line_layout():
    r = parse_line("133018018000008-OCT-15 2 0000875000D 0            \r\n")
    assert r == {"parcel": "330180180000", "date": "2015-10-08", "sale_type": "2", "price": 875000.0,
                 "instrument": "D", "validity": "0"}


def test_two_digit_years_and_blank_price():
    r = parse_line("146020003000029-JUL-87             D CV           ")
    assert r["date"] == "1987-07-29" and r["price"] is None and r["sale_type"] == ""


def test_validity_codes():
    assert classify_validity("0")[0] == 1
    assert classify_validity("12")[0] == 1
    assert classify_validity("0B")[0] == 1
    assert classify_validity("4")[0] == 0
    assert classify_validity("7B")[0] == 0
    assert classify_validity("0A")[0] == 1
    assert classify_validity("33")[0] == 0
    assert classify_validity("5B")[0] == 0
    assert classify_validity("7D")[0] is None
    assert classify_validity("HX")[0] is None
    assert classify_validity("8")[0] == 0
    assert classify_validity("CV")[0] is None
    assert classify_validity("")[0] is None
    assert classify_validity("ZZ")[0] is None


def test_rejects_other_islands_and_junk():
    assert parse_line("211001001000021-JUL-00 2           D 7            ") is None
    assert parse_line("garbage") is None
