"""Die Laufsperre der Bandcamp-Suchseite gilt nicht ueber einen Test hinaus
(Zusammenbau, Stufe int, 04.12.2026).

Anlass: BandcampSearch merkt sich eine Sperre der Suchseite (Captcha bzw.
HTTP) als Klassen-Zustand fuer den laufenden Finder-Lauf, erkannt am
Selenium-Slot-Pool. Ursache: in der Suite gibt es keinen Laufstart, der den
Pool erneuert — ein Test, der die Sperre ausloest, sperrte die Suchseite fuer
alle folgenden (wie bei Hardtunes und Blackreaper). Absicht: tests/conftest.py
setzt die Sperre vor und nach jedem Test zurueck; die Paare unten pruefen
beide Reihenfolgen (sperren -> sauber, sauber -> sperren -> sauber).
"""

from __future__ import annotations

from musicautomate.shops.bandcamp import BandcampSearch


def _clean() -> bool:
    return (BandcampSearch._search_blocked is False and BandcampSearch._search_blocked_pool is None
            and BandcampSearch._search_blocked_reason is None)


def test_1_a_test_blocks_the_search_page():
    BandcampSearch._block_search("http")
    assert BandcampSearch._search_is_blocked() and BandcampSearch._search_blocked_reason == "http"


def test_2_the_next_test_starts_unblocked():
    assert _clean()


def test_3_unblocked_before_a_test_that_blocks():
    assert _clean()


def test_4_a_later_test_blocks_again():
    BandcampSearch._block_search("captcha")
    assert BandcampSearch._search_is_blocked() and BandcampSearch._search_blocked_reason == "captcha"


def test_5_and_the_one_after_it_is_unblocked_again():
    assert _clean()
