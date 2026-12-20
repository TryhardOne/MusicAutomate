"""SoundCloud: andere Fassung, Fan-Version, Fortsetzung oder Schnipsel ist
kein Fund — und Ausschlusswoerter treffen nicht mehr Titel/Artist-Namen.

Audit 30.11.2026, Bereich soundcloud. Alle Faelle
laufen durch das echte find_download; gemockt sind nur die Selenium-Schritte
(_search, _parse_page, _check_download).
"""

import unittest
from unittest import mock

from musicautomate.shops import soundcloud as sc_mod
from musicautomate.shops.soundcloud import SoundCloudSearch

URL = "https://soundcloud.com/u/t"


def _find(sc_title, sc_artist="Benefice", artist="Benefice", title="Halloween", all_artists=None):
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
        self.assertIsNone(url, f"{sc_title!r} -> Fund ({logs[-3:]})")
        self.assertFalse(checked, sc_title)

    def assert_fund(self, sc_title, **kw):
        url, _checked, err, logs = _find(sc_title, **kw)
        self.assertEqual(url, URL, f"{sc_title!r} verloren ({logs[-3:]})")
        self.assertFalse(err)


class TestFanVersionen(_Base):
    """Audit 30.11.2026, soundcloud.py:87: Nightcore-, Bass-Boosted-,
    Pitched-, Reverbed-, TikTok- und Chipmunk-Fassungen eines Fan-Kanals galten
    als Fund, weil clean_base_title die Woerter aus dem Score nahm und keine
    Fassungs-Pruefung folgte — das Original flog aus der Playlist."""

    def test_fan_fassungen_sind_kein_fund(self):
        for sc_title, uploader in (
            ("Benefice - Halloween (Nightcore)", "NightcoreFan"),
            ("Benefice - Halloween (Bass Boosted)", "BassFan"),
            ("Benefice - Halloween (Pitched)", "Fan"),
            ("Benefice - Halloween (Reverbed)", "Fan"),
            ("Benefice - Halloween (TikTok Version)", "Fan"),
            ("Benefice - Halloween (Chipmunk)", "Fan"),
        ):
            with self.subTest(sc_title=sc_title):
                self.assert_verworfen(sc_title, sc_artist=uploader)

    def test_fan_fassung_bei_langem_titel(self):
        self.assert_verworfen("Never Let Me Go Tonight (Nightcore)", title="Never Let Me Go Tonight")

    def test_artist_und_titel_mit_teilwort_bleiben_fund(self):
        # Ein Teilstring-Vergleich verwarf 'Pitchblack'.
        self.assert_fund("Pitchblack - Halloween", sc_artist="Pitchblack", artist="Pitchblack")
        self.assert_fund("Benefice - Pitch Black [FREE DL]", title="Pitch Black")
        self.assert_fund("Benefice - Reverberation", title="Reverberation")


class TestZusaetzeHinterDemErstenSegment(_Base):
    """Audit 30.11.2026, soundcloud.py:203: der Zweig 'erstes Segment
    vor " - "' wertete nur das erste Segment und ignorierte alles dahinter —
    'Halloween - Part 2', '- VIP', '- Reprise', '- Medley' oder ein Mashup
    galten als Fund fuer 'Halloween'."""

    def test_fortsetzungen_und_andere_fassungen_sind_kein_fund(self):
        for zusatz in ("VIP", "VIP [FREE DL]", "Part 2", "Chapter II [FREE DL]", "Reprise",
                       "Intro", "Interlude", "Outro", "Enfor Edit", "Thriller (Mashup)",
                       "Megamix", "Medley", "2k26 Edit"):
            for title in ("Halloween", "Rave Machine", "Into The Unknown"):
                with self.subTest(zusatz=zusatz, title=title):
                    self.assert_verworfen(f"Benefice - {title} - {zusatz}", title=title)

    def test_mashup_ohne_artist_praefix(self):
        self.assert_verworfen("Halloween - Thriller (Enfor Mashup) [FREE DL]")

    def test_klammer_zusaetze_bei_langem_titel(self):
        for zusatz in ("VIP", "Mashup", "Medley"):
            with self.subTest(zusatz=zusatz):
                self.assert_verworfen(f"Never Let Me Go Tonight ({zusatz})", title="Never Let Me Go Tonight")

    def test_titel_artist_free_dl_format_bleibt_fund(self):
        # Das Format, fuer das der Zweig gedacht ist.
        for sc_title in ("Halloween - Benefice | FREE DL", "Halloween - Benefice [FREE DL]",
                         "Halloween - Benefice", "Halloween - Benefice & Enfor | FREE DOWNLOAD"):
            with self.subTest(sc_title=sc_title):
                self.assert_fund(sc_title, all_artists=["Benefice", "Enfor"])

    def test_spotify_titel_mit_zusatz_findet_sich_selbst(self):
        self.assert_fund("Benefice - Halloween - VIP", title="Halloween - VIP")
        self.assert_fund("Benefice - Halloween (Medley)", title="Halloween (Medley)")

    def test_reine_mix_angabe_als_segment_bleibt_fund(self):
        """Gegenpruefung 01.12.2026: die Segment-Regel verlangte
        hinter dem ersten Segment nur Artists — 'Halloween - Benefice -
        Extended Mix' fiel durch den Titel-Score ('Titel passt nicht') und kam
        in die Skip-Liste, obwohl es genau der Track ist. Eine reine Mix-Angabe
        ist kein Zusatz; Fassung und Kurzfassung prueft danach same_version."""
        for sc_title in ("Halloween - Benefice - Extended Mix", "Halloween - Benefice - Original Mix [FREE DL]",
                         "Halloween - Benefice - Extended Mix | FREE DL"):
            with self.subTest(sc_title=sc_title):
                self.assert_fund(sc_title)
        # Kurzfassung bzw. fremder Remix im Segment bleiben verworfen.
        for sc_title in ("Halloween - Benefice - Radio Edit", "Halloween - Benefice - Enfor Remix",
                         "Halloween - Benefice - VIP"):
            with self.subTest(sc_title=sc_title):
                self.assert_verworfen(sc_title)


class TestRemixMitTagDahinter(_Base):
    """Audit 30.11.2026, soundcloud.py:227: ein fremder Remix mit
    nachgestelltem Tag ('[FREE DL]', '*FREE DOWNLOAD*', 'FREE DL') galt als
    Original, und der richtige Upload mit Tag ('[OUT NOW]', '[HN042]',
    '[200 BPM]') fiel durch den Titel-Score — still in die Skip-Liste."""

    def test_fremder_remix_mit_tag_ist_kein_fund(self):
        for sc_title, uploader in (
            ("Benefice - Halloween - Enfor Remix [FREE DL]", "Enfor"),
            ("Halloween - Enfor Remix | FREE DOWNLOAD", "Benefice"),
            ("Benefice - Halloween - Enfor Bootleg [FREE DL]", "Enfor"),
            ("Benefice - Halloween - Enfor Remix *FREE DOWNLOAD*", "Enfor"),
            ("Benefice - Halloween - Enfor Remix FREE DL", "Enfor"),
            ("Benefice - Halloween - Dr Peacock Remix *FREE DOWNLOAD*", "Dr Peacock"),
            ("Benefice - Halloween (Enfor Remix) [FREE DL]", "Enfor"),
        ):
            with self.subTest(sc_title=sc_title):
                self.assert_verworfen(sc_title, sc_artist=uploader)

    def test_richtiger_remix_mit_tag_ist_fund(self):
        for tag in ("[FREE DL]", "| FREE DOWNLOAD", "*FREE DOWNLOAD*", "FREE DL",
                    "[OUT NOW]", "[HN042]", "[200 BPM]"):
            for sc_title in (f"Benefice - Halloween (Enfor Remix) {tag}", f"Halloween (Enfor Remix) {tag}"):
                with self.subTest(sc_title=sc_title):
                    self.assert_fund(sc_title, sc_artist="Enfor", title="Halloween - Enfor Remix",
                                     all_artists=["Benefice", "Enfor"])

    def test_fassungswort_mit_zahl_ist_kein_tag(self):
        """Gegenpruefung 01.12.2026: die Katalognummer-Regel hielt
        'VIP2024', 'Remix2024', 'Rework2024', 'Dub001' fuer ein Tag, _strip_tags
        machte daraus 'Halloween' — die andere Fassung galt als Fund und der
        Spotify-Track flog raus (am Stand davor: 'Titel passt nicht')."""
        for sc_title, uploader in (
            ("Halloween (VIP2024)", "Benefice"), ("Halloween (Remix2024)", "Benefice"),
            ("Halloween (RMX2024)", "Benefice"), ("Halloween (Edit2024)", "Benefice"),
            ("Halloween (Flip001)", "Benefice"), ("Benefice - Halloween (Rework2024) [FREE DL]", "Benefice"),
            ("Benefice - Halloween (Mashup2024)", "Fan"), ("Halloween (Live2024)", "Benefice"),
            ("Halloween (Dub001)", "Benefice"), ("Halloween (Part2024)", "Benefice"),
            ("Halloween [Edit2024] [FREE DL]", "Benefice"),
        ):
            with self.subTest(sc_title=sc_title):
                self.assert_verworfen(sc_title, sc_artist=uploader)
        self.assert_verworfen("Never Let Me Go Tonight (Remix2024)", title="Never Let Me Go Tonight")
        self.assertEqual(sc_mod._strip_tags("Halloween (Remix2024)"), "Halloween (Remix2024)")
        self.assertEqual(sc_mod._strip_tags("Halloween [HN042]"), "Halloween")

    def test_original_mit_tag_ist_fund(self):
        for tag in ("[OUT NOW]", "[HN042]", "[200 BPM]", "| OUT NOW", "- FREE DL"):
            with self.subTest(tag=tag):
                self.assert_fund(f"Benefice - Halloween {tag}")


class TestKuerzereFassungen(_Base):
    """Audit 30.11.2026, extended_finder.py:983, Titel-Seite: Short
    Edit, Single Version, Cut, Teaser und Intro Edit galten als Fund fuer die
    Originalfassung (mix_types_compatible(None, 'short') ist True)."""

    def test_kurzfassungen_sind_kein_fund(self):
        for sc_title in ("Benefice - Halloween (Short Edit) [FREE DL]", "Benefice - Halloween (Short Mix)",
                         "Benefice - Halloween (Single Version)", "Benefice - Halloween (Cut)"):
            with self.subTest(sc_title=sc_title):
                self.assert_verworfen(sc_title)

    def test_teaser_und_intro_edit_bei_langem_titel(self):
        for sc_title in ("Never Let Me Go Tonight (Teaser)", "Never Let Me Go Tonight (Intro Edit)"):
            with self.subTest(sc_title=sc_title):
                self.assert_verworfen(sc_title, title="Never Let Me Go Tonight")

    def test_gleiche_kurzfassung_und_titelwort_bleiben_fund(self):
        self.assert_fund("Benefice - Halloween (Short Edit)", title="Halloween - Short Edit")
        self.assert_fund("Benefice - Halloween (Radio Edit) [FREE DL]", title="Halloween - Radio Edit")
        self.assert_fund("Benefice - Cut Me Loose [FREE DL]", title="Cut Me Loose")
        self.assert_fund("Benefice - The Teaser", title="The Teaser")
        self.assert_fund("Benefice - Halloween (Extended Mix) [FREE DL]")


class TestAusschlusswoerter(_Base):
    """Audit 30.11.2026, soundcloud.py:184 (bewusst so): die erste
    Ausschlusswort-Pruefung lief auf dem vollen Upload-Titel und ohne
    Spotify-Ausnahme — 'Set Me Free', 'Live It Up', 'Radio Killer - Voila' oder
    der eigene Radio Edit wurden ohne errored verworfen (Skip-Liste)."""

    def test_titelwort_und_artist_name_sind_kein_ausschluss(self):
        for artist, title, sc_title in (
            ("Benefice", "Set Me Free", "Benefice - Set Me Free [FREE DL]"),
            ("Benefice", "Live It Up", "Benefice - Live It Up"),
            ("Benefice", "The Show", "Benefice - The Show (Original Mix)"),
            ("Benefice", "Radio", "Benefice - Radio [FREE DL]"),
            ("Benefice", "Guest List", "Benefice - Guest List"),
            ("Benefice", "Live Forever", "Live Forever (Extended Mix)"),
            ("Benefice", "Session", "Benefice - Session"),
            ("Set Mo", "White Lies", "Set Mo - White Lies [FREE DL]"),
            ("Radio Killer", "Voila", "Radio Killer - Voila"),
            ("Radio Killer", "Voila", "Voila - Radio Killer"),
            ("Live Element", "Be Free", "Live Element - Be Free"),
            ("Benefice", "Halloween - Radio Edit", "Benefice - Halloween (Radio Edit) [FREE DL]"),
            ("Benefice", "Sneak Preview - Original Mix", "Benefice - Sneak Preview (Original Mix)"),
        ):
            with self.subTest(sc_title=sc_title):
                self.assert_fund(sc_title, sc_artist=artist, artist=artist, title=title)

    def test_zusaetzliches_wort_im_upload_bleibt_ausschluss(self):
        for title, sc_title in (
            ("Live Forever", "Live Forever (Live)"),
            ("Halloween", "Benefice - Halloween (Live)"),
            ("Halloween", "Benefice - Halloween (Sped Up)"),
            ("Halloween", "Benefice - Halloween @ Defqon Set"),
            ("Halloween", "Benefice - Halloween (Radio Edit)"),
            ("Sneak Preview - Original Mix", "Benefice - Sneak Preview (Original Mix) PREVIEW"),
        ):
            with self.subTest(sc_title=sc_title):
                self.assert_verworfen(sc_title, title=title)

    def test_zaehlregel_direkt(self):
        self.assertIsNone(sc_mod._bad_word("live forever extended mix", "live forever"))
        self.assertEqual(sc_mod._bad_word("live forever live", "live forever"), "live")
        self.assertEqual(sc_mod._bad_word("halloween teaser", "halloween"), "teaser")


if __name__ == "__main__":
    unittest.main()
