"""Suchtitel ohne Fassungszusatz (Audit 04.12.2026, Befunde HT-05 und BC-07).

Echt gemessen am 04.12.2026: Hardtunes findet zu 'search=f+the+world+remaster'
nichts, zu 'search=f the world' das Produkt 'Dione - F The World (Remaster)';
Bandcamp liefert zu 'Warp Brothers phatt bass' sechs Treffer, mit dem
Zusatzwort 'remaster' oder 'spotify' keinen. Beide Suchen verlangen JEDES Wort
der Anfrage. Die Anfrage an solche Shops darf deshalb keine Mix-/Fassungsangabe
tragen; ob die Fassung passt, entscheidet weiter der Vergleich mit
clean_base_title/same_version."""
import pytest

from musicautomate.shops.utils import clean_base_title, search_base_title

OHNE_FASSUNG = [
    ("F The World - Remaster", "f the world"),
    ("Door 2 Dreams - Edit Remaster", "door 2 dreams"),
    ("Gatex - 25Y Remaster", "gatex"),
    ("Terracore - Schranz Edit", "terracore"),
    ("The Portal - Techno Version", "the portal"),
    ("The Portal - Psytrance Version", "the portal"),
    ("Take Me Deeper - Peak Mode Mix", "take me deeper"),
    ("Float - Dark Shadows Mix", "float"),
    ("Unbelievable 2026 - 2026 Edit", "unbelievable 2026"),
    ("Jingle Bell Rock - Hardstyle DJ Version", "jingle bell rock"),
    ("Fire (Hardstyle Edit)", "fire"),
    ("Fire (2024 Remaster)", "fire"),
    ("Fire (Remastered 2024)", "fire"),
    ("Fire [Re-Mastered]", "fire"),
    ("Fire | Schranz Edit", "fire"),
]

UNVERAENDERT = [
    "Face Down (Ass Up) [Restricted & Revoxx Rework]",
    "Around The World (La La La La La)",
    "CALL ME BABY (SAY MY NAME)",
    "Lookin' Good (Re Rub)",
    "GIFTIG - Official Toxicator 2026 Anthem",
    "Trip to Valhalla - Noxiouz & Satirized Remix",
    "Brutal 6.0 - Radical's Resurrexion Remix",
    "Recalibrate - Original Mix",
    "Fire (Extended Mix)",
    "Fire (feat. Jabul)",
    "Meditation",
    "Radioactive",
    "Pitch Black",
    "Remastered Soul",
    "Remaster",
    "Hardstyle Edit",
]


@pytest.mark.parametrize("title,expected", OHNE_FASSUNG)
def test_die_fassungsangabe_faellt_aus_dem_suchtitel(title, expected):
    """Ein Stueck hinter ' - '/'|' oder ein Klammerinhalt, der auf ein Mix-Wort
    endet oder ein Remaster-Wort traegt, steht nicht in der Suchanfrage."""
    assert search_base_title(title) == expected


@pytest.mark.parametrize("title,expected", OHNE_FASSUNG)
def test_der_basistitel_fuer_den_vergleich_behaelt_den_fassungsnamen(title, expected):
    """Nur die Suchanfrage aendert sich: der Titelvergleich arbeitet weiter mit
    dem ganzen Basistitel (der Fassungsname gehoert zur Identitaet)."""
    base = clean_base_title(title)
    assert base != expected and base.startswith(expected + " ")
    assert clean_base_title(title, drop_version=False) == base


@pytest.mark.parametrize("title", UNVERAENDERT)
def test_untertitel_remix_und_haupttitel_bleiben_wie_im_basistitel(title):
    """Untertitel ohne Fassungswort ('(Ass Up)', '(La La La La La)'), Titel
    mit Remix-Zusatz (faellt schon im Basistitel) und Woerter des Haupttitels
    ('Remastered Soul', 'Remaster') aendern die Anfrage nicht."""
    assert search_base_title(title) == clean_base_title(title)
    assert search_base_title(title) != ""


def test_bekannte_anfragen_bleiben_woertlich():
    """Die Anfragen, die echt Treffer brachten, bleiben Wort fuer Wort
    (Hardtunes 'face down ass up', 'trip to valhalla', 04.12.2026)."""
    assert search_base_title("Face Down (Ass Up) [Restricted & Revoxx Rework]") == "face down ass up"
    assert search_base_title("Trip to Valhalla - Noxiouz & Satirized Remix") == "trip to valhalla"
    assert search_base_title("Recalibrate - Original Mix") == "recalibrate"


@pytest.mark.parametrize("title", ["(Hardstyle Edit)", "[2024 Remaster]", "- Schranz Edit"])
def test_bleibt_ohne_fassungsangabe_nichts_uebrig_gilt_der_basistitel(title):
    """Ein Titel nur aus der Fassungsangabe: die Anfrage waere leer — dann die
    bisherige (der ganze Basistitel), nie eine leere Suche."""
    assert search_base_title(title) == clean_base_title(title)


@pytest.mark.parametrize("title", [t for t, _ in OHNE_FASSUNG] + UNVERAENDERT)
def test_der_suchtitel_erfindet_kein_wort(title):
    """Jedes Wort des Suchtitels steht auch im Basistitel, in derselben
    Reihenfolge — die Anfrage wird nur kuerzer, nie anders."""
    words = iter(clean_base_title(title).split())
    assert all(any(w == have for have in words) for w in search_base_title(title).split())


def test_leerer_titel():
    assert search_base_title("") == ""
    assert search_base_title(None) == ""
