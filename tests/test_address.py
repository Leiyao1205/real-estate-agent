import pytest

from agent.normalize.address import address_key, match_score

# (a, b, should_match)
CASES = [
    ("2424 Kalākaua Avenue", "2424 Kalakaua Ave", True),
    ("2424 Kalakaua Ave, Honolulu, HI 96815", "2424 kalakaua ave", True),
    ("91-1001 Keaunui Dr", "91-1001 Keaunui Drive", True),
    ("1 Ala Moana Blvd Unit 3", "1 Ala Moana Boulevard #3", True),
    ("45-123 Kam Hwy", "45-123 Kam Highway", True),
    ("123 Main St", "124 Main St", False),
    ("123 Main St", "123 Main St #2", False),
    ("98-1234 Kaahumanu St", "98-1243 Kaahumanu St", False),
    ("500 Ward Ave", "500 Ward Ave Apt 12", False),
    ("ʻEwa Beach Rd 10", "Ewa Beach Rd 10", True),
]


@pytest.mark.parametrize("a,b,expected", CASES)
def test_matching(a, b, expected):
    assert (match_score(a, b) >= 92) == expected


def test_empty():
    assert address_key("") is None and address_key(None) is None
    assert match_score(None, "1 Main St") == 0.0


def test_absentee_rules():
    from agent.discovery.screens import is_absentee
    assert not is_absentee("1016 HOI HOI AVE HONOLULU HI 96816", ["1016 HOIHOI AVE"])
    assert not is_absentee("94-507 LANIKUHANA AVE #12 MILILANI HI", ["94-0507 LANIKUHANA AVE"])
    assert not is_absentee("1325 N SCHOOL ST #D/306 HONOLULU HI", ["1333 N SCHOOL ST"], multi=True)
    assert is_absentee("1325 N SCHOOL ST #D/306 HONOLULU HI", ["1333 N SCHOOL ST"], multi=False)
    assert not is_absentee("3577 PINAO ST", ["3600 FIELDCREST DR", "3577 PINAO ST"])
    assert is_absentee("11415 115TH LN KIRKLAND WA", ["333 WARD AVE"])
def test_typo_in_mailing():
    from agent.discovery.screens import is_absentee
    assert not is_absentee("1914 UNIVERISTY AVE #302 HONOLULU HI", ["1914 UNIVERSITY AVE"])


def test_letter_suffix_same_lot_is_not_absentee():
    from agent.discovery.screens import is_absentee
    assert not is_absentee("20B HOME ST WORCESTER MA 01609", ["20 HOME ST"])
    assert is_absentee("21 HOME ST WORCESTER MA 01609", ["20 HOME ST"])


def test_units_must_match_exactly():
    from agent.normalize.address import split_unit, address_key
    assert match_score("1650 Ala Moana Blvd, Apt 3901", "1650 ALA MOANA BLVD APT 901") == 0
    assert match_score("445 Seaside Ave, Apt 1107", "445 SEASIDE AVE APT 1510") == 0
    assert match_score("383 Kalaimoku St, Unit 1703", "383 KALAIMOKU ST 1703") >= 92
    assert match_score("2648 Kuilei St, Apt C-121", "2648 KUILEI ST C121") >= 92
    assert match_score("756 Iaukea St", "756 IAUKEA ST") >= 92
    assert match_score("2525 Date St", "2525 DATE ST 1706") == 0  # unit missing on one side
    assert split_unit(address_key("95-208 MAHELU PL LOT #56"))[1] == "56"


def test_city_unit_letter_and_asterisk():
    assert match_score("85-152 Ala Walua St Apt B", "85-152 B ALA WALUA ST") >= 92
    assert match_score("85-152 Ala Walua St Apt B", "85-152 A ALA WALUA ST") == 0
    assert match_score("87-1446 Akowai Rd", "87-1446 *AKOWAI RD") >= 92
