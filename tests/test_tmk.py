import pytest
from hypothesis import given, strategies as st

from agent.normalize.tmk import TMKError, parse_tmk


@pytest.mark.parametrize("raw,key", [
    ("1-2-3-004:005", "230040050000"),
    ("(1) 2-3-004:005", "230040050000"),
    ("2-3-004:005", "230040050000"),
    ("2-3-4:5", "230040050000"),
    ("23004005", "230040050000"),
    ("123004005", "230040050000"),
    ("230040050012", "230040050012"),
    ("1230040050012", "230040050012"),
    ("1-2-3-004:005:0012", "230040050012"),
    ("23004005.0", "230040050000"),
    ("620070190000", "620070190000"),
])
def test_parse_variants(raw, key):
    assert parse_tmk(raw).key == key


@pytest.mark.parametrize("raw", ["", "abc", "2300400", "4-2-3-004:005", "323004005", "12-3-004:005", None])
def test_rejects_bad(raw):
    with pytest.raises(TMKError):
        parse_tmk(raw)


def test_condo_flag_and_display():
    t = parse_tmk("230040050012")
    assert t.is_condo_unit and t.parcel_key == "23004005"
    assert t.display() == "1-2-3-004:005:0012"
    assert not parse_tmk("23004005").is_condo_unit


@given(st.integers(1, 9), st.integers(0, 9), st.integers(0, 999), st.integers(0, 999), st.integers(0, 9999))
def test_roundtrip(z, s, p, q, c):
    key = f"{z}{s}{p:03d}{q:03d}{c:04d}"
    t = parse_tmk(key)
    assert t.key == key
    assert parse_tmk(t.display()).key == key


def test_zoning_classification():
    from agent.normalize.property_class import classify
    t, c = parse_tmk("35074037"), parse_tmk("350740370012")
    assert classify("006 - R-5 Residential", t) == "single_family"
    assert classify("012 - A-2 Medium-density Apartment", t) == "multi_unit"
    assert classify("012 - A-2 Medium-density Apartment", c) == "condo"
    assert classify("032 - B-2 Community Business", t) == "non_residential"
    assert classify("052 - AG-2 General Agriculture", t) == "non_residential"
    assert classify("056 - Country", t) == "single_family"
    assert classify("", t) == "unknown"
