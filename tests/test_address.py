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
