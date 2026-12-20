"""Audit 30.11.2026, Bereich spotify: SpotifySearch.find_upgrade.

Alle Faelle laufen ueber das echte find_upgrade mit einem Fake-Client (kein
Netz). Quelle 180 s, Kandidat deutlich laenger, gleicher Artist — es zaehlt
also nur die Titel-/Versionspruefung und die Auswahl unter den Kandidaten.
"""

import unittest

from musicautomate.shops.spotify_search import SpotifySearch


def _item(tid, name, dur_s, artists=("A",)):
    return {
        "id": tid,
        "name": name,
        "duration_ms": dur_s * 1000,
        "artists": [{"name": a} for a in artists],
        "external_urls": {"spotify": f"https://open.spotify.com/track/{tid}"},
    }


class _FakeSpotify:
    def __init__(self, items):
        self._items = items
        self.queries = []

    def search(self, q, type="track", limit=50):
        self.queries.append(q)
        return {"tracks": {"items": self._items}}


class _BrokenSpotify:
    def search(self, **_kw):
        raise Exception("http 429")


def _find(src_title, items, src_len=180, artist="A", log=None):
    sps = SpotifySearch(_FakeSpotify(items), log=log)
    return sps.find_upgrade(artist, src_title, src_len)


TITEL = ("Rush", "Paranoia", "The Nightmare Man", "Sound of the Underground",
         "Feel The Rhythm Of The Night",
         "Spitting Venom From The Underground",
         "Feel The Rhythm Of The Night Tonight Forever")


class TestBefund1UnbekannteVersionszusaetze(unittest.TestCase):
    """Audit 30.11.2026, spotify_search.py:163: _title_ok liess per
    token_sort_ratio > 90 ein zusaetzliches Titelwort durch, sodass ab
    mittlerer Titellaenge ein VIP, Nachfolger-Song oder 'Reloaded' das
    Original per Swap ersetzte."""

    # Zusaetze aus dem Audit (die der Kern ueber same_version schon kennt)
    # und Woerter, die keine Liste kennt ('Reloaded', 'Redux', 'Again' ...):
    # ein Wort mehr im Basistitel ist ein anderer Track.
    ZUSAETZE = (" - VIP", " VIP", " (VIP)", " II", " (Part II)", " (Re-Edit)",
                " - Dub", " (Remix)", " - Remix", " (Refix)", " - Mixed",
                " (Mixed)", " (Mixed Version)", " (DJ Mix)", " (Album Version)",
                " (Reprise)", " (Mashup)", " (Rework)", " (Karaoke Version)",
                " (Clean)", " (Intro)", " (Outro)", " (Mix Cut)",
                " (Reloaded)", " - Reloaded", " Reloaded", " Redux",
                " (Anthem)", " - Tribute", " (Bonus)", " - Rerub",
                " (Re-Rub)", " Again")

    def test_zusatzwort_wird_verworfen(self):
        for quelle in ("", " - Radio Edit"):
            for titel in TITEL:
                for zusatz in self.ZUSAETZE:
                    with self.subTest(quelle=titel + quelle, kandidat=titel + zusatz):
                        self.assertIsNone(_find(titel + quelle, [_item("c", titel + zusatz, 400)]))

    def test_extended_quelle_gegen_dj_mix(self):
        """Audit 30.11.2026, tests/test_spotify_search.py:40: die
        Spotify-Tests hatten keine Gegenprobe fuer Versionszusaetze; ergaenzt:
        Extended Mix gegen DJ Mix/Mixed."""
        for cand in ("Paranoia (DJ Mix)", "Paranoia - Mixed", "Paranoia (Mixed)"):
            with self.subTest(cand=cand):
                self.assertIsNone(_find("Paranoia - Extended Mix", [_item("c", cand, 400)], src_len=300))

    def test_waechter_gleicher_basistitel_bleibt_fund(self):
        for titel in TITEL:
            for zusatz in (" (Extended Mix)", " - Extended Mix", " (Club Mix)",
                           " - Extended", " (Extended Version)"):
                with self.subTest(kandidat=titel + zusatz):
                    self.assertEqual(_find(titel, [_item("c", titel + zusatz, 400)]),
                                     ("https://open.spotify.com/track/c", 400, "c"))

    def test_waechter_satzzeichen_und_wortfolge(self):
        # Satzzeichen bereinigt clean_base_title, die Wortfolge war schon bei
        # token_sort egal und bleibt es.
        self.assertIsNotNone(_find("Mr. Brightside", [_item("c", "Mr Brightside (Extended Mix)", 400)]))
        self.assertIsNotNone(_find("Rhythm, Feel The", [_item("c", "Feel The Rhythm (Extended Mix)", 400)]))

    def test_title_ok_direkt(self):
        sps = SpotifySearch(_FakeSpotify([]))
        self.assertFalse(sps._title_ok("Spitting Venom From The Underground",
                                       "Spitting Venom From The Underground Reloaded"))
        self.assertTrue(sps._title_ok("Spitting Venom From The Underground",
                                      "Spitting Venom From The Underground - Extended Mix"))


class TestNachtrag1RemixArt(unittest.TestCase):
    """Audit 30.11.2026, Nachtrag 1 (spotify_search.py:173/200-206): die
    Remix-Pruefung verglich nur den Remixer-Namen, ein VIP, Bootleg oder Flip
    desselben Remixers ersetzte den Remix."""

    ANDERE_ART = ("Rush (B VIP Remix)", "Rush - B VIP", "Rush (B VIP)",
                  "Rush (B Bootleg)", "Rush (B Flip)", "Rush (B Rework)")

    def _find(self, src, cand):
        sps = SpotifySearch(_FakeSpotify([_item("c", cand, 330, ("A", "B"))]))
        return sps.find_upgrade("A", src, 200, all_artists=["A", "B"])

    def test_andere_bearbeitungsart_wird_verworfen(self):
        for cand in self.ANDERE_ART:
            with self.subTest(cand=cand):
                self.assertIsNone(self._find("Rush (B Remix)", cand))
        for src in self.ANDERE_ART:
            with self.subTest(src=src):
                self.assertIsNone(self._find(src, "Rush (B Remix)"))

    def test_waechter_extended_desselben_remix(self):
        self.assertIsNotNone(self._find("Rush (B Remix)", "Rush (B Extended Remix)"))
        self.assertIsNotNone(self._find("Rush - B Remix", "Rush (B Remix) (Extended Mix)"))


class TestBefund3NichtLateinischeTitel(unittest.TestCase):
    """Audit 30.11.2026, spotify_search.py:83: Titel in nicht-lateinischer
    Schrift oder nur aus einem Mix-Wort ergaben einen leeren Basistitel, die
    Suche lief nicht und der Track landete ohne errored in der Skip-Liste."""

    def test_titel_wird_gesucht_und_gefunden(self):
        for artist, titel in (("A", "Кукушка"), ("A", "夜に駆ける"),
                              ("Кино", "Кукушка"), ("YOASOBI", "夜に駆ける"),
                              ("A", "Original"), ("A", "Version"), ("A", "Shortcut")):
            with self.subTest(titel=titel, artist=artist):
                fake = _FakeSpotify([_item("c", f"{titel} (Extended Mix)", 400, (artist,))])
                sps = SpotifySearch(fake)
                self.assertEqual(sps.find_upgrade(artist, titel, 180),
                                 ("https://open.spotify.com/track/c", 400, "c"))
                self.assertFalse(sps.errored)
                self.assertTrue(fake.queries and fake.queries[0].strip())


class TestBefund4LaengsterKandidat(unittest.TestCase):
    """Audit 30.11.2026, spotify_search.py:125: ohne Laengen-Obergrenze und
    mit 'der laengste gewinnt' verdraengte ein gleichnamiger 60-Minuten-Track
    den echten Extended Mix."""

    def test_extended_schlaegt_laengeren_gleichnamigen(self):
        items = [_item("ext", "Paranoia - Extended Mix", 300), _item("lang", "Paranoia", 420)]
        self.assertEqual(_find("Paranoia", items)[2], "ext")
        items.reverse()
        self.assertEqual(_find("Paranoia", items)[2], "ext")

    def test_extended_schlaegt_60_minuten_track(self):
        items = [_item("ext", "Paranoia - Extended Mix", 300), _item("mix", "Paranoia", 3600)]
        self.assertEqual(_find("Paranoia", items)[2], "ext")

    def test_ueberlanger_kandidat_allein_wird_verworfen(self):
        self.assertIsNone(_find("Paranoia", [_item("mix", "Paranoia", 3600)]))
        self.assertIsNone(_find("Paranoia", [_item("mix", "Paranoia (Extended Mix)", 900)]))

    def test_waechter_lange_echte_extended(self):
        # 180 s Quelle: bis 780 s (max(2,5-fach, +600 s)) bleibt ein Fund.
        self.assertEqual(_find("Paranoia", [_item("e", "Paranoia (Extended Mix)", 700)])[1], 700)
        # Mehrere Extended: weiter der laengste.
        items = [_item("e1", "Paranoia (Extended Mix)", 300), _item("e2", "Paranoia - Extended Mix", 330)]
        self.assertEqual(_find("Paranoia", items)[2], "e2")


class TestBefund5LogNachSuchfehler(unittest.TestCase):
    """Audit 30.11.2026, spotify_search.py:96: nach einer Such-Exception kam
    zusaetzlich 'keine Suchergebnisse' ins Log, als haette die Suche
    ordentlich stattgefunden."""

    def test_kein_widerspruechliches_log(self):
        logs = []
        sps = SpotifySearch(_BrokenSpotify(), log=logs.append)
        self.assertIsNone(sps.find_upgrade("A", "Paranoia", 180))
        self.assertTrue(sps.errored)
        self.assertTrue(any("Such-Exception" in line for line in logs))
        self.assertFalse(any("keine Suchergebnisse" in line for line in logs))

    def test_waechter_leere_antwort_loggt_weiter(self):
        logs = []
        sps = SpotifySearch(_FakeSpotify([]), log=logs.append)
        self.assertIsNone(sps.find_upgrade("A", "Paranoia", 180))
        self.assertFalse(sps.errored)
        self.assertTrue(any("keine Suchergebnisse" in line for line in logs))


if __name__ == "__main__":
    unittest.main()
