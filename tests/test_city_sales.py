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


def test_ingest_resolves_uncoded_copies_and_nominal(conn, tmp_path):
    from agent.collectors import city_sales
    from agent.db import store
    pass  # conftest creates the markets
    pid = store.upsert_property(conn, "oahu", "980550230000", "98-1587 KAAHUMANU ST", "98-1587 kaahumanu st")
    f = tmp_path / "Sales.txt"
    f.write_text("\r\n".join([
        "198055023000031-MAR-15   0000001000D 4            ",
        "198055023000011-MAR-15   0000171000D 2            ",
        "198055023000027-AUG-93   0000275000D CV           ",
        "198055023000001-AUG-93 2 0000275000D 7            ",
        "198055023000031-OCT-90   0000065000D CV           ",
    ]) + "\r\n", encoding="latin-1")
    st = city_sales.ingest(conn, f, "city_sales_oahu", {"name": "test", "approved": True})
    assert st["sales_loaded"] == 5 and st["uncoded_copies_of_coded_sales"] == 1
    rows = {r["sale_date"]: r["arms_length"] for r in conn.execute(
        "SELECT sale_date, arms_length FROM transactions WHERE property_id=?", (pid,))}
    assert rows == {"2015-03-31": 0, "2015-03-11": 0, "1993-08-27": 0, "1993-08-01": 0, "1990-10-31": None}
    pf = conn.execute("SELECT last_sale_date, last_sale_price, last_sale_arms_length FROM property_price_fields "
                      "WHERE property_id=?", (pid,)).fetchone()
    assert (pf[0], pf[1], pf[2]) == ("1990-10-31", 65000.0, "unknown (validity not coded)")
