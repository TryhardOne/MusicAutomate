"""SoundCloud: ein Genre-Anhang hinter einem Schraegstrich am Titelende
('... [FREE DOWNLOAD] / Hard Techno Industrial') ist ein Tag wie
'[FREE DOWNLOAD]' und gehoert nicht zum Titel.

Echtlauf-Vergleich 01.12.2026 (echte Seiten): drei von fuenf echten
Free-Download-Faellen (S1 'Benefice, Enfor - Halloween', S2 'Benefice -
Sweat', S5 'Benefice - Let's Play') wurden in beiden Code-Staenden nicht
erkannt. Alle Faelle laufen durch das echte find_download; gemockt sind nur
die Selenium-Schritte (_search, _parse_page, _check_download).
"""

import unittest
from unittest import mock

from musicautomate.shops import soundcloud as sc_mod
from musicautomate.shops.soundcloud import SoundCloudSearch

URL = "https://soundcloud.com/u/t"


def _find(sc_title, sc_artist="Benefice", artist="Benefice", title="Sweat", all_artists=None):
    """(url, _check_download aufgerufen, errored, Log)"""
    logs = []
    sc = SoundCloudSearch(log=logs.append)
    with mock.patch.object(sc, "_search", return_value=[URL]), \
         mock.patch.object(sc, "_parse_page", return_value=(sc_title, sc_artist)), \
         mock.patch.object(sc, "_check_download", return_value=URL) as check:
        url = sc.find_download(artist, title, all_artists=all_artists or [artist])
    return url, check.called, sc.errored, logs


class _Base(unittest.TestCase):
    def assert_verworfen(self, sc_title, **kw):
        url, checked, _err, logs = _find(sc_title, **kw)
        self.assertIsNone(url, f"{sc_title!r} -> Fund ({logs[-4:]})")
        self.assertFalse(checked, sc_title)

    def assert_fund(self, sc_title, **kw):
        url, _checked, err, logs = _find(sc_title, **kw)
        self.assertEqual(url, URL, f"{sc_title!r} verloren ({logs[-4:]})")
        self.assertFalse(err)


class TestEchteUploadsMitGenreAnhang(_Base):
    """soundcloud.py:276/294 (echter Free Download verpasst und
    still in die Skip-Liste): _strip_tags nahm nur '[FREE DOWNLOAD]' weg, der
    Anhang '/ Hard Techno' blieb im Titel; base_title_ratio('sweat',
    'sweat hard techno industrial') = 0.0 -> 'Titel passt nicht'. Titel und
    Artist-Felder sind die echten der aufgezeichneten Uploads."""

    def test_echte_faelle_s1_s2_s5(self):
        for sc_title, title, all_artists in (
            ("Benefice, Enfor - Halloween [FREE DOWNLOAD] / Hard Techno", "Halloween", ["Benefice", "Enfor"]),
            ("Benefice - Sweat [FREE DOWNLOAD] / Hard Techno Industrial", "Sweat", ["Benefice"]),
            ("Benefice - Let's play [FREE DOWNLOAD] / Hard Techno", "Let's Play", ["Benefice"]),
        ):
            with self.subTest(sc_title=sc_title):
                self.assert_fund(sc_title, title=title, all_artists=all_artists)

    def test_log_zeigt_titel_ohne_anhang(self):
        _url, _c, _e, logs = _find("Benefice - Sweat [FREE DOWNLOAD] / Hard Techno Industrial")
        self.assertIn("SC title stripped: Sweat", logs)

    def test_weitere_genre_anhaenge(self):
        for sc_title in (
            "Benefice - Sweat / Schranz",
            "Benefice - Sweat // Hardcore",
            "Benefice - Sweat / Uptempo Frenchcore",
            "Benefice - Sweat / Drum & Bass",
            "Benefice - Sweat / Hard-Techno, Industrial",
            "Benefice - Sweat [FREE DL] / Hard Techno / Industrial",
            "Benefice - Sweat / HARD TECHNO [FREE DOWNLOAD]",
            "Sweat - Benefice [FREE DL] / Rawstyle",
        ):
            with self.subTest(sc_title=sc_title):
                self.assert_fund(sc_title)


class TestGegenproben(_Base):
    """Praezision: nur ein reiner Genre-Anhang ist ein Tag. Alles andere
    bleibt Teil des Titels (fail-closed) und laeuft durch die bestehenden
    Pruefungen."""

    def test_zweiter_titel_bleibt(self):
        for sc_title in ("Benefice - Sweat / Halloween", "Benefice - Sweat / Let's Play [FREE DL]"):
            with self.subTest(sc_title=sc_title):
                self.assert_verworfen(sc_title)

    def test_anhang_mit_fremdem_wort_bleibt(self):
        for sc_title in ("Benefice - Sweat / Hard Techno Banger", "Benefice - Sweat / Hard Techno and More",
                         "Benefice - Sweat / Hard"):
            with self.subTest(sc_title=sc_title):
                self.assert_verworfen(sc_title)

    def test_fassungswort_im_anhang_bleibt(self):
        for sc_title in ("Benefice - Sweat / Hard Techno Remix", "Benefice - Sweat / Live",
                         "Benefice - Sweat / Hard Techno Edit [FREE DL]", "Benefice - Sweat / Techno VIP",
                         "Benefice - Sweat / Hardstyle Bootleg", "Benefice - Sweat / Rave Mix"):
            with self.subTest(sc_title=sc_title):
                self.assert_verworfen(sc_title)

    def test_schraegstrich_im_titel_ist_kein_anhang(self):
        # 'Love/Techno' ist ein Titel, kein 'Love' mit Anhang.
        self.assert_verworfen("Benefice - Love/Techno", title="Love")
        self.assert_verworfen("Benefice - Love /Techno", title="Love")
        self.assert_fund("Benefice - Love/Hate [FREE DL]", title="Love/Hate")
        self.assert_fund("Benefice - AC/DC [FREE DL] / Hard Techno", title="AC/DC")

    def test_spotify_titel_mit_anhang_passt_weiter(self):
        self.assert_fund("Benefice - Sweat [FREE DOWNLOAD] / Hard Techno", title="Sweat / Hard Techno")
        self.assert_fund("Benefice - Sweat / Hard Techno", title="Sweat / Hard Techno")

    def test_nur_genre_ist_kein_leerer_titel(self):
        # Ein Titel, der selbst nur aus Genre-Woertern besteht, wird nicht leer.
        self.assert_fund("Benefice - Hard Techno / Industrial", title="Hard Techno / Industrial")
        self.assert_verworfen("Benefice - Industrial / Hard Techno", title="Sweat")

    def test_artistpruefung_unveraendert(self):
        self.assert_verworfen("Other - Sweat [FREE DOWNLOAD] / Hard Techno", sc_artist="Other")

    def test_strip_tags_direkt(self):
        self.assertEqual(sc_mod._strip_tags("Sweat [FREE DOWNLOAD] / Hard Techno Industrial"), "Sweat")
        self.assertEqual(sc_mod._strip_tags("Sweat / Hard Techno Remix"), "Sweat / Hard Techno Remix")
        self.assertEqual(sc_mod._strip_tags("Love/Hate"), "Love/Hate")
        self.assertEqual(sc_mod._strip_tags("Hard Techno"), "Hard Techno")


class TestSchraegstrichInKlammer(_Base):
    """soundcloud.py:_GENRE_SUFFIX_RE / _strip_genre_suffix (aufgerufen in
    _strip_tags), 01.12.2026: die Anhang-Regel
    pruefte nicht, ob der Schraegstrich ausserhalb einer Klammer steht. Aus
    '... (Festival Mix / Hard Techno)' wurde '... (Festival Mix' mit offener
    Klammer; clean_base_title/same_version erkannten den Mixnamen nicht mehr,
    eine andere Fassung wurde zum Fund. Ein Strich in einer Klammer ist kein
    Anhang am Titelende."""

    LANG = "Into The Darkness Of The Night Forever More"

    def test_fassung_in_klammer_mit_genre_bleibt_verworfen(self):
        for sc_title in (
            "Benefice - " + self.LANG + " (Festival Mix / Hard Techno)",
            "Benefice - " + self.LANG + " (Hardstyle Mix / Hard Techno)",
            "Benefice - " + self.LANG + " (Techno Mix / Hard Techno)",
            "Benefice - " + self.LANG + " [Techno Mix / Techno]",
            "Benefice - " + self.LANG + " (Enfor Remix / Hard Techno)",
            "Benefice - " + self.LANG + " (Festival Mix / Hard Techno) [FREE DL]",
        ):
            with self.subTest(sc_title=sc_title):
                self.assert_verworfen(sc_title, title=self.LANG)

    def test_sternchen_block_und_geschweifte_klammer_bleiben_ganz(self):
        """Nachtrag 01.12.2026 (soundcloud.py:_GENRE_SUFFIX_RE / _brackets_closed):
        die Behebung deckte nur runde und eckige Klammern ab. Stand der
        Schraegstrich in einem Sternchen-Block ('*Festival Mix / Hard Techno*',
        den _TAG_BLOCK_RE selbst als Klammer kennt) oder in geschweiften
        Klammern, wurde weiter mitten im Block abgeschnitten — lange Titel
        einer anderen Fassung wurden zum Fund."""
        for sc_title in (
            "Benefice - " + self.LANG + " *Festival Mix / Hard Techno*",
            "Benefice - " + self.LANG + " **Enfor Remix / Techno**",
            "Benefice - " + self.LANG + " {Festival Mix / Hard Techno}",
        ):
            with self.subTest(sc_title=sc_title):
                self.assert_verworfen(sc_title, title=self.LANG)
        for t in ("Fire *Festival Mix / Hard Techno*", "Fire {Festival Mix / Hard Techno}",
                  "Fire *Festival Mix / Hard Techno", "Fire {Festival Mix / Hard Techno"):
            with self.subTest(t=t):
                self.assertEqual(sc_mod._strip_tags(t), t)
        # Anhang hinter einem geschlossenen Block bleibt ein Anhang.
        self.assertEqual(sc_mod._strip_tags("Fire *Festival Mix* / Hard Techno"), "Fire *Festival Mix*")
        self.assertEqual(sc_mod._strip_tags("Fire {Festival Mix} / Hard Techno"), "Fire {Festival Mix}")

    def test_strip_tags_laesst_klammer_ganz(self):
        for t in ("Fire (Festival Mix / Hard Techno)", "Fire [Techno Mix / Techno]",
                  "Fire (Festival Mix / Hard Techno"):
            with self.subTest(t=t):
                self.assertEqual(sc_mod._strip_tags(t), t)
        # Anhang hinter einer geschlossenen Klammer bleibt ein Anhang.
        self.assertEqual(sc_mod._strip_tags("Fire (Festival Mix) / Hard Techno"), "Fire (Festival Mix)")


if __name__ == "__main__":
    unittest.main()
