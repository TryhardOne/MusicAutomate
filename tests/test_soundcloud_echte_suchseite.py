"""SoundCloud-Suchseite: echte Seiten vom 04.12.2026 (Audit).

Die Vorlagen unter tests/fixtures/soundcloud/ sind gekuerzte Pruefvorlagen aus
der echten Suchseite (Firefox der App, ohne Login): 'UMEK gatex 25y
remaster' ohne Treffer und 'Warp Brothers phatt bass' mit Treffern.
Uebernommen sind alle Anker der Seite und die Trefferliste samt Klassen.

Gelesen werden sie mit einem echten CSS-Auswerter (BeautifulSoup). Die
uebrigen SoundCloud-Tests beantworten den Leer-Selektor nur als Zeichenkette
und merken nicht, wenn er auf der echten Seite nichts mehr trifft — dann
endete jeder Track ohne SoundCloud-Treffer als 'unvollstaendig' und liefe in
jedem Lauf neu durch alle Shops."""
import pathlib
from unittest import mock
from urllib.parse import urljoin

import pytest
from bs4 import BeautifulSoup
from selenium.webdriver.common.by import By

from musicautomate.shops import soundcloud as sc_mod
from musicautomate.shops.soundcloud import SoundCloudSearch

FIX = pathlib.Path(__file__).parent / "fixtures" / "soundcloud"
LEER = "suche_leer.html"
TREFFER = "suche_treffer.html"


class _Element:
    def __init__(self, tag):
        self._tag = tag

    def get_attribute(self, name):
        value = self._tag.get(name)
        if name == "href" and value:
            return urljoin("https://soundcloud.com/", value)  # wie der Browser: absolute Adresse
        return value


class _SeitenTreiber:
    """Steht fuer den Selenium-Treiber: liest eine gespeicherte Seite."""

    def __init__(self, html: str):
        self._soup = BeautifulSoup(html, "html.parser")

    def find_elements(self, by, value):
        if by == By.TAG_NAME:
            return [_Element(t) for t in self._soup.find_all(value)]
        if by == By.CSS_SELECTOR:
            return [_Element(t) for t in self._soup.select(value)]
        raise AssertionError(f"unerwartete Abfrage: {by}")


def _seite(name: str) -> str:
    return (FIX / name).read_text(encoding="utf-8")


def _links(html: str) -> set:
    search = SoundCloudSearch(log=lambda *_: None)
    with mock.patch.object(sc_mod.time, "sleep"):
        return search._wait_for_search_links(_SeitenTreiber(html))


def _wartezeiten(treiber) -> tuple:
    """(Ergebnis, Liste der Pausen in Sekunden) eines Durchgangs."""
    search = SoundCloudSearch(log=lambda *_: None)
    with mock.patch.object(sc_mod.time, "sleep") as sleep:
        result = search._wait_for_search_links(treiber)
    return result, [c.args[0] for c in sleep.call_args_list]


class _FolgeTreiber:
    """Liefert je Abfrage (ein Durchgang ueber alle Anker) die naechste Seite
    der Folge, die letzte bleibt stehen."""

    def __init__(self, seiten):
        self._seiten = [BeautifulSoup(h, "html.parser") for h in seiten]
        self._nr = -1

    def find_elements(self, by, value):
        if by == By.TAG_NAME:
            self._nr = min(self._nr + 1, len(self._seiten) - 1)
            return [_Element(t) for t in self._seiten[self._nr].find_all(value)]
        if by == By.CSS_SELECTOR:
            return [_Element(t) for t in self._seiten[max(self._nr, 0)].select(value)]
        raise AssertionError(f"unerwartete Abfrage: {by}")


def test_die_echte_leere_suchseite_heisst_keine_treffer_und_ist_kein_fehler():
    """Die echte Seite ohne Treffer traegt den Leer-Hinweis: die Suche ist
    vollstaendig, ohne Ausnahme — der Track darf auf die Skip-Liste."""
    assert _links(_seite(LEER)) == set()


def test_die_echte_trefferseite_liefert_ihre_tracklinks():
    """Von der echten Trefferseite kommen genau die Track-Adressen der
    Trefferliste (Profil-, Tag-, Kommentar- und Kopfleisten-Links nicht)."""
    assert _links(_seite(TREFFER)) == {
        "https://soundcloud.com/warpbrothersofficial/phatt-bass",
        "https://soundcloud.com/warpbrothersofficial/phatt-bass-reloaded",
        "https://soundcloud.com/drakkofficial/phatt-bass-drakk-edit-1",
    }


def test_der_leer_hinweis_steht_auf_der_leeren_seite_und_nur_dort():
    """Der Selektor trifft das echte Element der leeren Seite
    (div.searchList__empty mit zwei p.searchList__emptyText) und nichts auf
    der Trefferseite."""
    css = SoundCloudSearch._EMPTY_SEARCH_CSS
    assert len(BeautifulSoup(_seite(LEER), "html.parser").select(css)) == 3
    assert BeautifulSoup(_seite(TREFFER), "html.parser").select(css) == []


def test_dieselbe_seite_ohne_leer_hinweis_ist_nicht_keine_treffer():
    """Gegenprobe: fehlt der gerenderten Seite der Leer-Hinweis (Liste nicht
    geladen), ist 'keine Treffer' nicht belegt — Ausnahme statt leerer Menge,
    der Aufrufer setzt errored."""
    soup = BeautifulSoup(_seite(LEER), "html.parser")
    soup.select_one(".searchList__empty").decompose()
    with pytest.raises(RuntimeError):
        _links(str(soup))


def test_die_leere_suche_endet_nach_zwei_abfragen_mit_leer_hinweis():
    """Steht der Leer-Hinweis in zwei Abfragen hintereinander, ist die Suche
    leer: 3 s + 1 s statt der ganzen Wartezeit von 10 s."""
    result, pausen = _wartezeiten(_SeitenTreiber(_seite(LEER)))
    assert result == set()
    assert pausen == [3, 1]


def test_die_trefferseite_wartet_nicht_laenger_als_bisher():
    """Treffer: zurueck, sobald eine weitere Abfrage nichts Neues bringt."""
    result, pausen = _wartezeiten(_SeitenTreiber(_seite(TREFFER)))
    assert len(result) == 3
    assert pausen == [3, 1]


def test_ein_einzelnes_aufblitzen_des_leer_hinweises_ist_noch_keine_leere_suche():
    """Gegenprobe: Hinweis in EINER Abfrage, danach erscheinen Treffer — die
    Treffer zaehlen, die Suche ist nicht leer."""
    result, _ = _wartezeiten(_FolgeTreiber([_seite(LEER), _seite(TREFFER)]))
    assert len(result) == 3


def test_leer_hinweis_erst_spaet_wird_trotzdem_erkannt():
    """Kommt der Hinweis erst nach einigen Abfragen (Liste laedt langsam),
    endet die Suche zwei Abfragen spaeter als leer — kein Fehler."""
    soup = BeautifulSoup(_seite(LEER), "html.parser")
    soup.select_one(".searchList__empty").decompose()
    ohne = str(soup)
    result, pausen = _wartezeiten(_FolgeTreiber([ohne, ohne, ohne, _seite(LEER)]))
    assert result == set()
    assert pausen == [3, 1, 1, 1, 1]
