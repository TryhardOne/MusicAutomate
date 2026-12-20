"""Audit 04.12.2026, Nachtrag vom 05.12.2026: Library-Abgleich, Laenderkuerzel und Artikel im
Schluessel des Artist-Namens.

Anlass: die Datei 'Exceed (UK) - Blinded.mp3' galt fuer den Playlist-Track
'Exceed - Blinded' seit diesem Audit als vorhanden - am veroeffentlichten
Stand davor nicht (Aehnlichkeit 80,0 unter der Schwelle 85). 'Vorhanden' ist
die gefaehrliche Richtung: der Track faellt aus der Playlist und wird nicht
geladen.

Ursache: LI-01 zieht jeden Einzelnamen zu EINEM Token zusammen ('O.B.I_' ->
'obi', 'sin:port' -> 'sinport'). Dabei klebte auch das Laenderkuerzel am
Namen ('exceeduk'); gegen 'exceed' ergab das 85,7 statt 80,0 - ein
Nebeneffekt, den LI-01 nicht wollte. Bei kurzen Namen ('Rein' / 'Rein (NL)',
80,0) blieb das alte Urteil, die Grenze hing nur an der Namenslaenge.
Dasselbe mit dem Artikel: 'therocketman' gegen 'rocketman' ergab 85,7 statt
81,8 - 'Rocketman - ...' galt neu als die Datei von 'The Rocketman'.

Absicht: die beiden Zusaetze, die der Namensvergleich des Shop-Kerns als
harmlos durchlaesst - ein Laenderkuerzel am Namensende, ein 'The' am
Namensanfang -, bleiben im Schluessel eigene Tokens wie vor dem Audit; nur
der Name dazwischen wird zusammengezogen. Ob ein solcher Zusatz auf nur
einer Seite noch dieselbe Datei ist, entscheidet damit wieder die Schwelle
wie am veroeffentlichten Stand; LI-01 bleibt.

Nachtrag 05.12.2026:
- Die eigenen Tokens liefen frei durch den ganzen Credit, weil die Schwelle
  die Tokens sortiert verglich: 'Exceed (UK) & Kai' gegen 'Kai (UK) &
  Exceed' ergab 100 - das Kuerzel am ANDEREN Namen galt als dieselbe Datei,
  der Einzelname 'Exceed (UK)' gegen 'Exceed' dagegen nicht (80,0).
  Absicht: der Schluessel fuehrt jeden Namen als Einheit (Artikel, Name,
  Kuerzel), die Einheiten nach dem Namen geordnet, und wird ohne Sortieren
  verglichen; ein Laenderkuerzel, das am anderen Namen steht, ist wie im
  Shop-Kern ein anderer Credit (dort galt das schon fuer den ungeteilten
  Credit mit 'and').
- Leerzeichen im Namen zaehlten wieder, sobald das letzte Wort wie ein
  Laenderkuerzel aussieht oder das erste 'The' ist ('Say It' gegen 'SayIt'
  54,5, 'The Prodigy' gegen 'TheProdigy' 66,7) - gegen den Satz der
  Anleitung. Absicht: ohne Sortieren liegt die Aehnlichkeit solcher Paare
  ueber der Schwelle (90,9 und 95,2), und Namen, die Buchstabe fuer
  Buchstabe gleich sind, gelten bei jeder Schwelle als gleich.

Zweiter Nachtrag 05.12.2026:
- Die Kuerzel-Regel bekam die schon zerlegten Namen als EINEN String mit
  '&' dazwischen und liess den Shop-Kern neu zerlegen. Der kennt mehr
  Verbinder als der Library-Abgleich ('X', 'Y', 'E', 'Et', 'And', 'With',
  'Vs', 'Feat' zwischen Leerzeichen): 'Mr. X & Kai (DE)' zerfiel in 'Mr.',
  einen leeren Namen und 'Kai (DE)' - der Credit galt als unsauber, und
  derselbe Credit auf beiden Seiten ('Mr. X, Kai (DE)') war bei jeder
  Schwelle nicht vorhanden (am veroeffentlichten Stand vorhanden). Absicht:
  die Regel laeuft auf den Namen, die der Library-Abgleich selbst gebildet
  hat; nichts wird wieder zusammengefuegt (NK2-LIB-1).
- Zerlegte der Kern einen Library-Namen weiter ('Mo and Lang (UK)'), war die
  Zahl der Namen ungleich, und ein gewandertes Kuerzel kam durch. Absicht:
  bei gleicher Zahl der Library-Namen gilt die Eins-zu-eins-Zuordnung dieser
  Namen (NK2-LIB-3).
- Traegt ein Credit denselben Namen zweimal ('Kai (UK), Kai (NL)'), ordnete
  jede Seite ihre zwei Einheiten fuer sich: 'kai nl kai uk' gegen 'kai kai
  nl' ergab 69,6 statt 87,0 (eine Einfuegung) - nicht vorhanden, am
  veroeffentlichten Stand vorhanden. Absicht: gleichnamige Einheiten stehen
  sich paarweise gegenueber, zuerst die mit gleichen Zusaetzen (NK2-LIB-2).

Dritter Nachtrag 05.12.2026 (Fehler der Behebung davor, nie
veroeffentlicht, und ein Rest von vorher):
- Die paarweise Gegenueberstellung hob auch ANDERE Credits ueber die
  Schwelle, sobald mehr als ein Zusatz verschieden war: zwei Zusaetze, die
  sich im umgestellten Schluessel gegenueberstehen, teilen sich Zeichen
  ('Charlie Sparks, Charlie Sparks (UK), The Charlie Sparks (UK)' gegen
  'Charlie Sparks (NL) & Charlie Sparks (UK) & Charlie Sparks (UK)': 95,0
  statt 93,1). Absicht: umgestellt wird nur bei GENAU EINEM einseitigen
  Zusatz an einem mehrfach genannten Namen; sonst bleibt der geordnete
  Schluessel (NK3-LIB-1).
- Bei ungleicher Zahl der Namen kam ein gewandertes Kuerzel durch, wenn der
  eine Name mit dem anderen endet ('Lang (UK), Lu Lang, Mo, Mo' gegen 'Lang,
  Lu Lang (UK), Mo'; am veroeffentlichten Stand ebenso vorhanden). Absicht:
  gleich geschriebene Namen gehoeren zuerst zueinander; tragen danach beide
  Reste Kuerzel in ungleicher Zahl der Namen, ist es ein anderer Credit
  (NK3-LIB-2).
- Zwei Namensvetter mit verschiedenen Kuerzeln galten als dieselbe Datei,
  sobald die Namen lang genug waren ('Rocketman, Rocketman (UK)' gegen
  'Rocketman, Rocketman (NL)': am veroeffentlichten Stand vorhanden).
  Absicht: der gleich geschriebene 'Rocketman' gehoert zu 'Rocketman', und
  'Rocketman (UK)' ist nicht 'Rocketman (NL)'.

Vierter Nachtrag 05.12.2026 (zwei Fehler der Behebung davor,
veroeffentlicht mit Version 1.12 und 1.13):
- Bleiben nach dem Abzug gleich geschriebener Namen auf beiden Seiten gleich
  viele Namen OHNE Kuerzel uebrig, pruefte niemand mehr, ob sie zueinander
  gehoeren: 'Kai Et, Kai, Kai, Mio (UK)' galt mit der Datei 'Kai Et, Kai Et,
  Kai, Mio (UK)' bei jeder Schwelle als vorhanden (am Stand 1.11 bei 85 und
  90, bei 95 nicht). Absicht: traegt der Credit irgendwo ein Kuerzel, gilt
  fuer die uebrigen Namen die Eins-zu-eins-Zuordnung des Kerns auch ohne
  Kuerzel im Rest (NP4-1).
- Bleibt nur auf einer Seite etwas uebrig, entschied immer die Schwelle -
  auch wenn der uebrige Name ein Kuerzel traegt, das kein gemeinsamer Name
  traegt: 'YellowHeads (BE), The Ran-D, Ran-D (UK)' galt mit der Datei
  'YellowHeads (BE) vs The Ran-D' als vorhanden (am Stand 1.11 nicht).
  Absicht: ein uebriger Name mit Kuerzel ist nur dann dieselbe Datei, wenn
  er einen gemeinsamen Namen samt Kuerzel wiederholt (der doppelt genannte
  Gast); sonst ist es ein weiterer Act (NP4-3).

Lauf: py -m pytest tests/test_audit_nachtrag_library_kuerzel.py -v
"""

from musicautomate.core.library_index import _artist_key, _codes_stay_with_library_names, _twin_aligned_keys

from tests.test_audit_library_abgleich_1204 import _LibTestBase


class SchluesselTests(_LibTestBase):

    def test_kuerzel_bleibt_eigenes_token(self):
        for names, key in (
            (("Exceed (UK)",), "exceed uk"),
            (("Exceed [UK]",), "exceed uk"),
            (("Rein NL",), "rein nl"),
            (("Charlie Sparks (UK)",), "charliesparks uk"),
            (("Velo (NL)", "Tarn"), "tarn velo nl"),
            (("Tarn", "Velo (NL)"), "tarn velo nl"),
            (("Kai (UK)", "Exceed"), "exceed kai uk"),
            (("Exceed (UK)", "Kai"), "exceed uk kai"),
        ):
            with self.subTest(names=names):
                self.assertEqual(_artist_key(names), key)

    def test_artikel_am_anfang_bleibt_eigenes_token(self):
        for names, key in (
            (("The Rocketman",), "the rocketman"),
            (("The YellowHeads",), "the yellowheads"),
            (("The Noise Controllers (NL)",), "the noisecontrollers nl"),
            (("Kai", "The Prophet"), "kai the prophet"),
            (("The Prophet", "Kai"), "kai the prophet"),
            (("The Kai", "Rocketman"), "the kai rocketman"),
        ):
            with self.subTest(names=names):
                self.assertEqual(_artist_key(names), key)

    def test_name_bleibt_zusammengezogen(self):
        """LI-01 unveraendert: Satzzeichen und Leerzeichen im Namen fallen."""
        for names, key in (
            (("O.B.I_",), "obi"),
            (("O.B.I.",), "obi"),
            (("sin:port",), "sinport"),
            (("Charlie Sparks",), "charliesparks"),
            (("No Mercy",), "nomercy"),
            (("UK",), "uk"),
            (("Exceed",), "exceed"),
            (("The",), "the"),
            (("The UK",), "the uk"),
            (("Florence and the Machine",), "florenceandthemachine"),
            (("DJ Mad Dog",), "maddog"),
        ):
            with self.subTest(names=names):
                self.assertEqual(_artist_key(names), key)


class KuerzelNurAufEinerSeiteTests(_LibTestBase):
    """Die Schwelle (85) wirkt auf den Namen samt Kuerzel wie vor dem Audit."""

    NICHT_VORHANDEN = (
        ("Exceed", "Exceed (UK)"), ("Exceed (UK)", "Exceed"),
        ("Rein", "Rein (NL)"), ("Rein (NL)", "Rein"),
        ("DBL", "dBL (UK)"), ("dBL (UK)", "DBL"),
        ("Dimitri", "Dimitri (NL)"), ("Vertile", "Vertile UK"),
        ("Abcdefgh", "Abcdefgh (DE)"),
        ("Exceed (UK)", "Exceed (NL)"),
    )
    VORHANDEN = (
        ("Charlie Sparks", "Charlie Sparks (UK)"), ("Charlie Sparks (UK)", "Charlie Sparks"),
        ("Abcdefghi", "Abcdefghi (DE)"),
        ("Exceed (UK)", "Exceed (UK)"), ("Exceed (UK)", "Exceed [UK]"), ("Exceed (UK)", "Exceed UK"),
    )

    def test_kurzer_name_mit_einseitigem_kuerzel_ist_nicht_vorhanden(self):
        for playlist, datei in self.NICHT_VORHANDEN:
            with self.subTest(playlist=playlist, datei=datei):
                self.assertIsNone(self._match(playlist, "Blinded", [f"{datei} - Blinded.mp3"]))

    def test_langer_name_und_gleiches_kuerzel_bleiben_vorhanden(self):
        for playlist, datei in self.VORHANDEN:
            with self.subTest(playlist=playlist, datei=datei):
                self.assertIsNotNone(self._match(playlist, "Blinded", [f"{datei} - Blinded.mp3"]))


class ArtikelNurAufEinerSeiteTests(_LibTestBase):
    """Wie vor dem Audit: 'The' nur auf einer Seite zaehlt erst bei einem
    langen Namen als dieselbe Datei."""

    def test_kurzer_name_ist_nicht_vorhanden(self):
        for playlist, datei in (("The Rocketman", "Rocketman"), ("Rocketman", "The Rocketman"),
                                ("The YellowHeads", "YellowHeads"), ("The Prophet", "Prophet")):
            with self.subTest(playlist=playlist, datei=datei):
                self.assertIsNone(self._match(playlist, "Blinded", [f"{datei} - Blinded.mp3"]))

    def test_langer_name_und_gleicher_artikel_bleiben_vorhanden(self):
        for playlist, datei in (("The Noisecontrollers", "Noisecontrollers"), ("The Rocketman", "The Rocketman"),
                                ("The Rocketman", "The Rocket Man"), ("The Rocketman", "the rocketman")):
            with self.subTest(playlist=playlist, datei=datei):
                self.assertIsNotNone(self._match(playlist, "Blinded", [f"{datei} - Blinded.mp3"]))


class NamensformDesKernsTests(_LibTestBase):
    """Was LI-01 gegenueber dem veroeffentlichten Stand bewusst aendert und
    dieser Nachtrag stehen laesst: die Schwelle misst den Namen in der Form
    des Shop-Kerns. Satzzeichen und Leerzeichen IM Namen zaehlen nicht, ein
    fuehrendes 'DJ'/'MC' faellt weg (Entscheidung 01.12.2026 im Kern: 'DJ
    Mad Dog' ist 'Mad Dog'). Vorher hing auch das an der Namenslaenge: 'DJ
    Paul Elstak' / 'Paul Elstak' lag mit 88,0 ueber der Schwelle, 'DJ Mad
    Dog' / 'Mad Dog' mit 82,4 darunter."""

    def test_dj_mc_und_schreibweise_im_namen(self):
        for playlist, datei in (("DJ Mad Dog", "Mad Dog"), ("Mad Dog", "DJ Mad Dog"), ("DJ Paul Elstak", "Paul Elstak"),
                                ("MC Tha Watcher", "Tha Watcher"), ("Noisecontrollers", "Noise Controllers"),
                                ("No Mercy", "NoMercy"), ("O.B.I.", "OBI"), ("sin:port", "sinport")):
            with self.subTest(playlist=playlist, datei=datei):
                self.assertIsNotNone(self._match(playlist, "Blinded", [f"{datei} - Blinded.mp3"]))

    def test_gegenprobe_anderer_act_bleibt_draussen(self):
        for playlist, datei in (("DJ Mad Dog", "Mad Cat"), ("DJ Mad Dog", "DJ Mad"), ("Noisecontrollers", "Noise Control"),
                                ("DJ Isaac", "DJ Isaak"), ("MC Tha Watcher", "MC Tha Watch")):
            with self.subTest(playlist=playlist, datei=datei):
                self.assertIsNone(self._match(playlist, "Blinded", [f"{datei} - Blinded.mp3"]))


class MehrereNamenTests(_LibTestBase):
    """An '&' und Komma zerlegt der Abgleich den Credit; jeder Name wird
    einzeln bestaetigt, danach misst die Schwelle den ganzen Credit."""

    def test_kuerzel_am_anderen_namen_ist_ein_anderer_credit(self):
        """Nachtrag 05.12.2026: bei jeder Namenslaenge, wie im Shop-Kern
        ('T78 (UK) & dBL' ist nicht 'dBL (UK) & T78')."""
        for playlist, datei in (("Tarn (NL) & Velo", "Velo (NL) & Tarn"), ("Tarn (NL), Velo", "Velo (NL), Tarn"),
                                ("Exceed (UK) & Kai", "Kai (UK) & Exceed"), ("dBL (UK), T78", "dBL, T78 (UK)"),
                                ("Rein (NL) & Kai", "Kai (NL) & Rein"), ("Velo (UK), Tarn", "Velo, Tarn (UK)"),
                                ("Charlotte de Witte (UK) & Amelie Lens", "Charlotte de Witte & Amelie Lens (UK)"),
                                ("Exceed (UK), Kai, Mio", "Exceed, Kai (UK), Mio")):
            with self.subTest(playlist=playlist, datei=datei):
                self.assertIsNone(self._match(playlist, "Beam", [f"{datei} - Beam.mp3"]))

    def test_artikel_am_anderen_namen_zaehlt_auf_beiden_seiten(self):
        """Den Artikel laesst der Shop-Kern an jeder Stelle durch; hier misst
        ihn die Schwelle - an jedem der beiden Namen einmal."""
        for playlist, datei in (("The Rocketman, Kai", "Rocketman, The Kai"), ("The Velo & Tarn", "Velo & The Tarn")):
            with self.subTest(playlist=playlist, datei=datei):
                self.assertIsNone(self._match(playlist, "Beam", [f"{datei} - Beam.mp3"]))

    def test_gleiche_zusaetze_am_selben_namen_bleiben_vorhanden(self):
        for playlist, datei in (("Tarn & Velo (NL)", "Velo (NL) & Tarn"), ("Velo (NL) & Tarn", "Velo [NL], Tarn"),
                                ("Exceed (UK) & Kai", "Kai, Exceed UK"), ("The Rocketman, Kai", "Kai & The Rocketman"),
                                ("Velo & Tarn", "Tarn & Velo"), ("Kai (UK), Kai (NL)", "Kai (NL) & Kai (UK)")):
            with self.subTest(playlist=playlist, datei=datei):
                self.assertIsNotNone(self._match(playlist, "Beam", [f"{datei} - Beam.mp3"]))

    def test_einseitiger_zusatz_misst_den_ganzen_credit_wie_bisher(self):
        """Wie am veroeffentlichten Stand: neben einem zweiten Namen wiegt
        derselbe Zusatz weniger ('tarn velo' / 'tarn velo nl' 85,7; 'j72
        rein' / 'j72 rein nl' 84,2; mit langem Partner 93,3)."""
        for playlist, datei in (("Velo & Tarn", "Velo (NL) & Tarn"), ("Velo (NL) & Tarn", "Velo & Tarn"),
                                ("Charlotte de Witte & Rein (NL)", "Charlotte de Witte & Rein"),
                                ("Charlotte de Witte & Rein", "Rein (NL), Charlotte de Witte"),
                                ("The Noisecontrollers & Kai", "Kai & Noisecontrollers")):
            with self.subTest(playlist=playlist, datei=datei):
                self.assertIsNotNone(self._match(playlist, "Beam", [f"{datei} - Beam.mp3"]))
        for playlist, datei in (("J72 & Rein (NL)", "J72 & Rein"), ("J72 & Rein", "J72 & Rein (NL)"),
                                ("dBL (UK), T78", "dBL, T78"), ("The Kai & Mio", "Kai & Mio")):
            with self.subTest(playlist=playlist, datei=datei):
                self.assertIsNone(self._match(playlist, "Beam", [f"{datei} - Beam.mp3"]))

    def test_ungeteilter_credit_mit_gewandertem_kuerzel_bleibt_draussen(self):
        """'and' zerlegt der Abgleich nicht: der Credit steht als EIN Name im
        Vergleich, und dort darf das Kuerzel nicht den Namen wechseln (Regel
        dieses Audits im Kern)."""
        self.assertIsNone(self._match("Tarn (NL) and Velo", "Beam", ["Velo (NL) and Tarn - Beam.mp3"]))
        self.assertIsNotNone(self._match("Velo (NL) and Tarn", "Beam", ["Velo (NL) and Tarn - Beam.mp3"]))


class LeerzeichenImNamenTests(_LibTestBase):
    """Nachtrag 05.12.2026: 'ohne Leerzeichen im Namen' gilt auch, wenn
    das letzte Wort wie ein Laenderkuerzel aussieht ('It', 'De', 'Be', 'Es',
    'At') oder das erste 'The' ist."""

    PAARE = (("Say It", "SayIt"), ("SayIt", "Say It"), ("The Prodigy", "TheProdigy"), ("Mio De", "MioDe"),
             ("Let It Be", "LetItBe"), ("Sound Es", "SoundEs"), ("Lost At", "LostAt"), ("X It", "XIt"),
             ("The Ab UK", "TheAbUK"), ("Say It", "Say_It"), ("Say It", "Say-It"), ("Kai UK", "KaiUK"),
             # die Form des Kerns auf BEIDEN Seiten, nicht nur das Streichen der Leerzeichen
             ("SayIt", "Say-It"), ("KaiUK", "Kai_UK"), ("TheProdigy", "The.Prodigy"),
             # ein Punkt im Namen ist ein Leerzeichen
             ("Kai. UK", "KaiUK"), ("The Mr. Oizo", "TheMrOizo"))

    def test_zusammen_und_getrennt_ist_dieselbe_datei(self):
        for playlist, datei in self.PAARE:
            with self.subTest(playlist=playlist, datei=datei):
                self.assertIsNotNone(self._match(playlist, "Blinded", [f"{datei} - Blinded.mp3"]))

    def test_auch_bei_strengerer_schwelle(self):
        """Buchstabe fuer Buchstabe gleiche Namen sind bei jeder Schwelle
        gleich; der einseitige Zusatz bleibt Sache der Schwelle."""
        import os
        import tempfile
        from musicautomate.core.library_index import LibraryIndex

        def match(playlist, datei, schwelle):
            with tempfile.TemporaryDirectory() as tmp:
                open(os.path.join(tmp, f"{datei} - Blinded.mp3"), "wb").close()
                idx = LibraryIndex(library_dir=tmp)
                idx.scan()
                return idx.match_tracks([{"id": "x", "artist": playlist, "title": "Blinded"}], threshold=schwelle,
                                        accept_longer_version=True).get("x")

        for schwelle in (85, 95, 100):
            for playlist, datei in self.PAARE + (("Say It & Kai", "Kai, SayIt"), ("Noisecontrollers", "Noise Controllers")):
                with self.subTest(schwelle=schwelle, playlist=playlist, datei=datei):
                    self.assertIsNotNone(match(playlist, datei, schwelle))
        self.assertIsNotNone(match("Charlie Sparks (UK)", "Charlie Sparks", 85))
        self.assertIsNone(match("Charlie Sparks (UK)", "Charlie Sparks", 95))
        self.assertIsNone(match("Exceed UK", "Exceed", 85))
        # Die Abkuerzung gilt erst NACH der Bestaetigung je Name: 'and' ist im
        # Library-Abgleich kein Verbinder, 'Gin and Sonic' also EIN Name - und
        # der ist nicht der Name 'Ginandsonic' (zweiter Nachtrag, NK2-LIB-4).
        for schwelle in (85, 95, 100):
            for playlist, datei in (("Gin and Sonic", "Ginandsonic"), ("Kai and Mio", "Kaiandmio"),
                                    ("Ginandsonic", "Gin and Sonic")):
                with self.subTest(schwelle=schwelle, playlist=playlist, datei=datei):
                    self.assertIsNone(match(playlist, datei, schwelle))

    def test_gegenprobe_anderer_name_bleibt_draussen(self):
        for playlist, datei in (("Say It", "Say"), ("Say It", "SayIts"), ("The Prodigy", "Prodigy"),
                                ("Kai UK", "Kai"), ("Say It", "It Say")):
            with self.subTest(playlist=playlist, datei=datei):
                self.assertIsNone(self._match(playlist, "Blinded", [f"{datei} - Blinded.mp3"]))


class VerbinderwortImNamenTests(_LibTestBase):
    """Zweiter Nachtrag 05.12.2026, NK2-LIB-1 und NK2-LIB-3: die
    Kuerzel-Regel laeuft auf den Namen des Library-Abgleichs. Ein Name, der
    auf ein Verbinder-Wort des Shop-Kerns endet oder damit beginnt, bleibt
    ein Name."""

    GLEICHE_CREDITS = (
        "Mr. X, Kai (DE)", "Lil Nas X, Rein (NL)", "Kai, Generation X, Rein (NL)", "Malcolm X, Charlie Sparks (UK)",
        "Planet E, Rein (NL)", "Mio Et, Kai (FR)", "Dirty And, Kai (UK)", "Play With, Kai (UK)", "Team Vs, Kai (UK)",
        "Kai Feat, Mio (NL)", "Generation Y, Kai (DE)", "Kai (DE), Generation Y", "DJ E, Kai (UK)", "X Ambassadors, Kai (DE)",
        "Kai (DE), X Ambassadors", "Mr. X (UK), Kai", "Mr. X, Kai (DE), Lu", "!!!, Kai (UK)", "Mr. X & Kai (DE)",
    )

    def test_derselbe_credit_ist_vorhanden(self):
        for credit in self.GLEICHE_CREDITS:
            with self.subTest(credit=credit):
                self.assertIsNotNone(self._match(credit, "Beam", [f"{credit} - Beam.mp3"]))

    def test_andere_reihenfolge_und_anderer_verbinder(self):
        for playlist, datei in (("Kai (DE), Mr. X", "Mr. X, Kai (DE)"), ("Mr. X, Kai (DE)", "Mr. X & Kai (DE)"),
                                ("Rein (NL), Lil Nas X", "Lil Nas X, Rein [NL]"),
                                ("Kai, Rein (NL), Generation X", "Generation X, Kai, Rein NL")):
            with self.subTest(playlist=playlist, datei=datei):
                self.assertIsNotNone(self._match(playlist, "Beam", [f"{datei} - Beam.mp3"]))

    def test_kuerzel_am_anderen_namen_bleibt_ein_anderer_credit(self):
        for playlist, datei in (("Mr. X, Kai (UK)", "Mr. X (UK), Kai"), ("Lil Nas X (NL), Rein", "Lil Nas X, Rein (NL)"),
                                ("Gin and Sonic (UK), Kai", "Gin and Sonic, Kai (UK)"),
                                ("Velo with Tarn (NL), Kai", "Velo with Tarn, Kai (NL)")):
            with self.subTest(playlist=playlist, datei=datei):
                self.assertIsNone(self._match(playlist, "Beam", [f"{datei} - Beam.mp3"]))

    def test_name_mit_and_und_gewandertem_kuerzel(self):
        """NK2-LIB-3: 'and' zerlegt der Abgleich nicht, der Shop-Kern schon.
        Die Zahl der Namen war damit ungleich, und das Kuerzel am anderen
        Namen kam durch (auch am veroeffentlichten Stand: vorhanden)."""
        for playlist, datei in (
            ("Mo and Supercalifragilistic (UK), Lu Supercalifragilistic",
             "Mo Supercalifragilistic, Lu Supercalifragilistic (UK)"),
            ("Gin and Heartbreakers (UK), The Heartbreakers", "Gin Heartbreakers, The Heartbreakers (UK)"),
            ("Ko and Hardstyle Brothers (UK), Hardstyle Brothers", "Ko Hardstyle Brothers, Hardstyle Brothers (UK)"),
        ):
            with self.subTest(playlist=playlist, datei=datei):
                self.assertIsNone(self._match(playlist, "Beam", [f"{datei} - Beam.mp3"]))
        # Gegenprobe: das Kuerzel am selben Namen
        self.assertIsNotNone(self._match("Mo and Supercalifragilistic (UK), Lu Supercalifragilistic", "Beam",
                                         ["Mo Supercalifragilistic (UK), Lu Supercalifragilistic - Beam.mp3"]))

    def test_ungleiche_zahl_der_namen(self):
        """Steht ein Name auf einer Seite zweimal, ist die Zahl der Namen
        ungleich; auch dann gilt die Regel auf den Namen des Abgleichs,
        nicht auf einem neu gefuegten Credit. Ein Name mit Verbinder-Wort
        bleibt ein Name, und ein gewandertes Kuerzel bleibt ein anderer
        Credit - auch hinter einem Namen, der auf ein Verbinder-Wort des
        Kerns endet. Der zweite Block bewacht, dass die Namen nicht wieder
        zu EINEM Credit gefuegt werden: mit Komma gefuegt zerfiele '... Y
        (UK)' im Kern am 'Y', das Kuerzel staende an keinem Namen mehr."""
        for playlist, datei in (("Lil Nas X, Rein (DE), Rein", "Lil Nas X, Rein (DE)"),
                                ("Lil Nas X, Rein (DE)", "Lil Nas X, Rein (DE), Rein"),
                                ("Generation X, Rein (DE), Rein", "Generation X, Rein (DE)")):
            with self.subTest(playlist=playlist, datei=datei):
                self.assertIsNotNone(self._match(playlist, "Beam", [f"{datei} - Beam.mp3"]))
        for playlist, datei in (("Mo Supercalifragilistic (UK), Rein, Rein", "Mo Supercalifragilistic, Rein (UK)"),
                                ("Mo Supercalifragilistic, Rein (UK)", "Mo Supercalifragilistic (UK), Rein, Rein"),
                                ("Supercalifragilistic Y (UK), Mo, Mo", "Supercalifragilistic Y, Mo (UK)"),
                                ("Supercalifragilistic Y, Mo (UK)", "Supercalifragilistic Y (UK), Mo, Mo"),
                                ("Supercalifragilistic And (UK), Mo, Mo", "Supercalifragilistic And, Mo (UK)"),
                                ("Supercalifragilistic E (UK), Mo, Mo", "Supercalifragilistic E, Mo (UK)"),
                                ("Supercalifragilistic With (UK), Mo, Mo", "Supercalifragilistic With, Mo (UK)"),
                                ("Supercalifragilistic B2B (NL), Mo, Mo", "Supercalifragilistic B2B, Mo (NL)")):
            with self.subTest(playlist=playlist, datei=datei):
                self.assertIsNone(self._match(playlist, "Beam", [f"{datei} - Beam.mp3"]))
        # Gegenprobe: derselbe Credit, der doppelte Name fehlt auf einer Seite;
        # und das Kuerzel nur auf einer Seite (dann entscheidet die Schwelle)
        for playlist, datei in (("Supercalifragilistic Y (UK), Mo, Mo", "Supercalifragilistic Y (UK), Mo"),
                                ("Supercalifragilistic Y, Mo (UK), Mo", "Supercalifragilistic Y, Mo (UK)"),
                                ("Supercalifragilistic Y (UK), Mo, Mo", "Supercalifragilistic Y, Mo")):
            with self.subTest(playlist=playlist, datei=datei):
                self.assertIsNotNone(self._match(playlist, "Beam", [f"{datei} - Beam.mp3"]))

    def test_kernregel_auf_namenslisten(self):
        """Die Kernregel selbst auf schon gebildeten Namen (shops.utils):
        gleiche und ungleiche Zahl, Kuerzel auf beiden Seiten, auf einer und
        auf keiner. Der Abgleich ruft sie fuer die Namen auf, die nach dem
        Abzug der gleich geschriebenen in gleicher Zahl uebrig bleiben
        (test_regel_des_abgleichs_direkt)."""
        from musicautomate.shops.utils import _codes_stay_in_name_lists as regel
        self.assertFalse(regel(["Generation Y (UK)", "Rein", "Rein"], ["Generation Y", "Rein (UK)"]))
        self.assertTrue(regel(["Generation Y (UK)", "Rein", "Rein"], ["Generation Y (UK)", "Rein"]))
        self.assertTrue(regel(["Generation Y (UK)", "Rein", "Rein"], ["Generation Y", "Rein"]))
        self.assertFalse(regel(["Kai (UK)", "Exceed"], ["Exceed (UK)", "Kai"]))
        self.assertTrue(regel(["Kai (UK)", "Exceed"], ["Exceed", "Kai (UK)"]))
        self.assertTrue(regel(["Kai", "Exceed"], ["Exceed", "Kai (UK)"]))
        self.assertTrue(regel(["Kai", "Exceed"], ["Mio", "Lu"]))
        self.assertFalse(regel(["Kai (UK)", "Exceed"], ["Exceed", "Kai (UK)"], clean=False))

    def test_regel_des_abgleichs_direkt(self):
        """Dritter Nachtrag 05.12.2026: gleich geschriebene
        Namen (derselbe Name, dasselbe Kuerzel oder keines) gehoeren zuerst
        zueinander; die Regel sieht nur, was uebrig bleibt."""
        for playlist, datei, erwartet in (
            (("Kai (UK)", "Exceed"), ("Exceed", "Kai (UK)"), True),
            (("Kai (UK)", "Exceed"), ("Exceed (UK)", "Kai"), False),
            # Namensvetter: der gleich geschriebene gehoert zum gleich geschriebenen
            (("Kai", "Kai (UK)"), ("Kai", "Kai (DE)"), False),
            (("Kai", "Kai (UK)"), ("Kai (UK)", "Kai"), True),
            (("Kai (UK)", "Kai (NL)"), ("Kai", "Kai (NL)"), True),
            (("Kai (UK)", "Kai (NL)"), ("Kai", "Kai"), True),
            (("The Kai", "Kai (UK)"), ("Kai", "The Kai (UK)"), True),
            # ungleiche Zahl: Kuerzel im Rest beider Seiten ist ein anderer Credit
            (("Lang (UK)", "Lu Lang", "Mo", "Mo"), ("Lang", "Lu Lang (UK)", "Mo"), False),
            (("Lang", "Lu Lang (UK)", "Mo"), ("Lang (UK)", "Lu Lang", "Mo", "Mo"), False),
            (("Lang (UK)", "Mo", "Mo"), ("Lang", "Mo (UK)"), False),
            # ungleiche Zahl: Kuerzel im Rest nur einer Seite ueberlaesst der Schwelle
            (("Lang (UK)", "Lu Lang", "Mo", "Mo"), ("Lang (UK)", "Lu Lang", "Mo"), True),
            (("Lang (UK)", "Mo", "Mo"), ("Lang", "Mo"), True),
            (("Kai Et (BE)", "Charlie Sparks", "Kai Et"), ("Kai Et (BE)", "Charlie Sparks", "Kai Et", "Kai Et (BE)"), True),
            (("Kai", "Mio"), ("Mio", "Kai"), True), ((), (), True),
            # vierter Nachtrag: gleich viele Namen ohne Kuerzel bleiben uebrig - traegt der
            # Credit ein Kuerzel, muessen sie zueinander gehoeren; ohne jedes Kuerzel entscheidet die Schwelle
            (("Kai Et", "Kai", "Kai", "Mio (UK)"), ("Kai Et", "Kai Et", "Kai", "Mio (UK)"), False),
            (("Lu Lang", "Lang", "Lang", "Rein (NL)"), ("Lu Lang", "Lu Lang", "Lang", "Rein (NL)"), False),
            (("Kai Et", "Kai", "Kai", "Mio"), ("Kai Et", "Kai Et", "Kai", "Mio"), True),
            (("Charly Sparks", "Mio (UK)"), ("Charlie Sparks", "Mio (UK)"), False),
            (("Sub Zero Project", "Mio (UK)"), ("Subzero Project", "Mio (UK)"), True),
            # NP4-3: nur eine Seite traegt weitere Namen - ohne Kuerzel oder als Wiederholung eines
            # gemeinsamen Namens samt Kuerzel entscheidet die Schwelle, sonst ist es ein weiterer Act
            (("YellowHeads (BE)", "The Ran-D", "Ran-D (UK)"), ("YellowHeads (BE)", "The Ran-D"), False),
            (("YellowHeads (BE)", "The Ran-D"), ("YellowHeads (BE)", "The Ran-D", "Ran-D (UK)"), False),
            (("Kai", "Mio"), ("Kai", "Mio", "Mio (UK)"), False),
            (("Sub Zero Project (NL)",), ("Sub Zero Project (NL)", "Charlie Sparks (UK)"), False),
            (("The YellowHeads", "Kai Et [BE]"), ("YellowHeads", "Kai Et [BE]", "Kai Et [BE]"), True),
            (("Sub Zero Project", "Rein (NL)"), ("Sub Zero Project", "Rein (NL)", "Rein"), True),
            (("Sub Zero Project (NL)",), ("Sub Zero Project (NL)", "Charlie Sparks"), True),
            # NP4-2 / NP4-T3: ungleiche Zahl auf beiden Seiten, Kuerzel im Rest hoechstens einer Seite -
            # die Kernregel fuer ungleiche Zahl sieht ALLE Namen
            (("Rein (NL)", "Kai (UK)", "Kai"), ("Rein (NL)", "Kai", "Kai", "Kai"), False),
            (("Rein (NL)", "Kai", "Kai", "Kai"), ("Rein (NL)", "Kai (UK)", "Kai"), False),
            (("Kai", "Kai (UK)"), ("Kai (UK)", "Kai (UK)", "Kai (NL)"), False),
            # NP4-T4: der Artikel zaehlt beim Abzug gleich geschriebener Namen nicht
            (("Kai (UK)",), ("Kai", "The Kai (UK)"), True),
        ):
            with self.subTest(playlist=playlist, datei=datei):
                self.assertIs(_codes_stay_with_library_names(playlist, datei), erwartet)

    def test_vierter_nachtrag_im_abgleich(self):
        """NP4-1, NP4-2, NP4-3 ueber den ganzen Abgleich, bei jeder Schwelle."""
        for playlist, datei in (("Kai Et, Kai, Kai, Mio (UK)", "Kai Et, Kai Et, Kai, Mio (UK)"),
                                ("Lu Lang, Lang, Lang, Rein (NL)", "Lu Lang, Lu Lang, Lang, Rein (NL)"),
                                ("YellowHeads (BE), The Ran-D, Ran-D (UK)", "YellowHeads (BE) vs The Ran-D"),
                                ("Rein (NL), Kai (UK), Kai", "Rein (NL), Kai, Kai, Kai"),
                                ("Rein (NL), Kai, Kai, Kai", "Rein (NL), Kai (UK), Kai"),
                                ("Charlie Sparks (UK), Sub Zero Project (NL), Sub Zero Project",
                                 "Charlie Sparks (UK), Sub Zero Project, Sub Zero Project, Sub Zero Project")):
            for schwelle in (85, 90, 95):
                with self.subTest(playlist=playlist, datei=datei, schwelle=schwelle):
                    self.assertIsNone(self._match(playlist, "Beam", [f"{datei} - Beam.mp3"], threshold=schwelle))
        # Gegenprobe: der doppelt genannte Gast, der Name ohne Kuerzel mehr, kein Kuerzel im Credit
        for playlist, datei in (("The YellowHeads, Kai Et [BE]", "YellowHeads, Kai Et [BE] feat. Kai Et [BE]"),
                                ("Sub Zero Project, Rein (NL)", "Sub Zero Project, Rein (NL), Rein"),
                                ("Kai Et, Kai, Kai, Mio", "Kai Et, Kai Et, Kai, Mio")):
            with self.subTest(playlist=playlist, datei=datei):
                self.assertIsNotNone(self._match(playlist, "Beam", [f"{datei} - Beam.mp3"]))

    def test_ungleiche_zahl_und_ein_name_der_mit_dem_anderen_endet(self):
        """NK3-LIB-2: 'Lu Supercalifragilistic' endet mit
        'Supercalifragilistic'. Die Kernregel fuer ungleiche Zahl vergleicht
        nur das Ende der Namen vor dem Kuerzel, und das Kuerzel am ANDEREN
        Artist kam durch (so schon am veroeffentlichten Stand: vorhanden)."""
        for playlist, datei in (
            ("Supercalifragilistic (UK), Lu Supercalifragilistic, Mo, Mo",
             "Supercalifragilistic, Lu Supercalifragilistic (UK), Mo"),
            ("Supercalifragilistic, Lu Supercalifragilistic (UK), Mo",
             "Supercalifragilistic (UK), Lu Supercalifragilistic, Mo, Mo"),
            ("Charlotte de Witte (UK), Amelie Charlotte de Witte, Kai, Kai",
             "Charlotte de Witte, Amelie Charlotte de Witte (UK), Kai"),
        ):
            with self.subTest(playlist=playlist, datei=datei):
                self.assertIsNone(self._match(playlist, "Beam", [f"{datei} - Beam.mp3"]))
        # Gegenprobe: das Kuerzel am selben Artist, der doppelte Name fehlt auf einer Seite
        for playlist, datei in (
            ("Supercalifragilistic (UK), Lu Supercalifragilistic, Mo, Mo",
             "Supercalifragilistic (UK), Lu Supercalifragilistic, Mo"),
            ("Kai Et [BE]; Charlie Sparks feat. Kai Et", "Kai Et (BE); Charlie Sparks feat. Kai Et, Kai Et (BE)"),
        ):
            with self.subTest(playlist=playlist, datei=datei):
                self.assertIsNotNone(self._match(playlist, "Beam", [f"{datei} - Beam.mp3"]))


class GleichnamigeActsTests(_LibTestBase):
    """Zweiter Nachtrag 05.12.2026, NK2-LIB-2: derselbe Name zweimal im
    Credit. Die Schwelle misst den einseitigen Zusatz als eine Einfuegung,
    gleich an welchem der beiden Namen er steht. Dritter Nachtrag
    (NK3-LIB-1): nur bei GENAU EINEM einseitigen Zusatz."""

    EIN_ZUSATZ = (
        (("Kai (UK)", "Kai (NL)"), ("Kai", "Kai (NL)"), ("kai nl kai uk", "kai nl kai")),
        (("Kai (UK)", "Kai (NL)"), ("Kai (UK)", "Kai"), ("kai uk kai nl", "kai uk kai")),
        (("Rein (UK)", "Rein (NL)", "Lu"), ("Rein", "Rein (NL)", "Lu"), ("lu rein nl rein uk", "lu rein nl rein")),
        (("The Rocketman", "Rocketman (UK)"), ("Rocketman", "Rocketman (UK)"),
         ("rocketman uk the rocketman", "rocketman uk rocketman")),
        # nur die Datei traegt den Zusatz; der dritte Name steht vor dem Paar
        (("Kai", "Kai (NL)", "Mio"), ("Kai (UK)", "Kai (NL)", "Mio"), ("kai nl mio kai", "kai nl mio kai uk")),
        # der Artikel ist der eine Zusatz, das Kuerzel tragen beide
        (("The Kai (UK)", "Kai (UK)"), ("Kai (UK)", "Kai (UK)"), ("kai uk the kai uk", "kai uk kai uk")),
    )

    def test_schluessel_stehen_sich_paarweise_gegenueber(self):
        for playlist, datei, erwartet in self.EIN_ZUSATZ:
            with self.subTest(playlist=playlist, datei=datei):
                self.assertEqual(_twin_aligned_keys(playlist, datei), erwartet)
                # gleich, welche Seite den Zusatz traegt
                self.assertEqual(_twin_aligned_keys(datei, playlist), erwartet[::-1])

    def test_ohne_gleichnamige_namen_bleibt_der_schluessel(self):
        for playlist, datei in ((("Kai (UK)", "Mio"), ("Kai", "Mio (UK)")), (("Kai",), ("Kai (UK)",)),
                                (("Tarn", "Velo (NL)"), ("Velo", "Tarn")), (("Kai", "Mio"), ("Kai (UK)", "Mio"))):
            with self.subTest(playlist=playlist, datei=datei):
                self.assertIsNone(_twin_aligned_keys(playlist, datei))

    def test_ausrichtung_nur_bei_genau_einem_einseitigen_zusatz(self):
        """NK3-LIB-1: bei jedem weiteren Unterschied bleibt es beim
        geordneten Schluessel."""
        for playlist, datei in (
            # zwei Zusaetze an den gleichnamigen Einheiten
            (("Rocketman (NL)", "The Rocketman"), ("The Rocketman (UK)", "The Rocketman")),
            (("Charlie Sparks", "Charlie Sparks (UK)", "The Charlie Sparks (UK)"),
             ("Charlie Sparks (NL)", "Charlie Sparks (UK)", "Charlie Sparks (UK)")),
            (("Kai (UK)", "Kai (NL)"), ("Kai", "Kai")),
            # Artikel UND Kuerzel an derselben Einheit
            (("Kai", "The Kai (UK)"), ("Kai", "Kai")),
            # eine Seite hat einen Namen mehr
            (("Kai (UK)", "The Rocketman"), ("Kai", "Kai (UK)", "Rocketman")),
            (("Kai", "Kai"), ("Kai",)),
            # zwei verschiedene Kuerzel stehen sich gegenueber
            (("Kai", "Kai (UK)"), ("Kai", "Kai (DE)")),
            (("Kai", "Kai (UK)", "Kai (NL)"), ("Kai", "Kai (DE)", "Kai (NL)")),
            # ein Zusatz am mehrfachen Namen und einer an einem anderen Namen
            (("Kai (NL)", "Kai (DE)", "Mio"), ("Kai (NL)", "Kai", "The Mio")),
            # derselbe Credit
            (("Kai", "Kai"), ("Kai", "Kai")), (("Kai (UK)", "Kai (NL)"), ("Kai (NL)", "Kai (UK)")),
        ):
            for a, b in ((playlist, datei), (datei, playlist)):
                with self.subTest(playlist=a, datei=b):
                    self.assertIsNone(_twin_aligned_keys(a, b))

    def test_anderer_credit_wird_nicht_ueber_die_schwelle_gehoben(self):
        """NK3-LIB-1 ueber den echten Abgleich: diese Dateien galten am
        veroeffentlichten Stand bei der genannten Schwelle nicht als
        vorhanden und duerfen es durch die Umstellung nicht werden."""
        for schwelle, playlist, datei in (
            (85, "Kai (UK), The Rocketman", "Kai, Kai (UK), Rocketman"),
            (85, "Kai, Kai (UK), Rocketman", "Kai (UK), The Rocketman"),
            (85, "Kai (NL), Kai (DE), Mio", "Kai (NL), Kai, The Mio"),
            (95, "Charlie Sparks, Charlie Sparks (UK), The Charlie Sparks (UK)",
             "Charlie Sparks (NL) & Charlie Sparks (UK) & Charlie Sparks (UK)"),
            (95, "Sub Zero Project, Sub Zero Project (UK), The Sub Zero Project (UK)",
             "Sub Zero Project (NL) & Sub Zero Project (UK) & Sub Zero Project (UK)"),
        ):
            with self.subTest(schwelle=schwelle, playlist=playlist, datei=datei):
                self.assertIsNone(self._match(playlist, "Blinded", [f"{datei} - Blinded.mp3"], threshold=schwelle))

    def test_namensvetter_mit_verschiedenen_kuerzeln_sind_ein_anderer_credit(self):
        """Dritter Nachtrag: 'Kai (UK)' ist nicht 'Kai (DE)',
        auch wenn daneben auf beiden Seiten ein 'Kai' ohne Kuerzel steht."""
        for playlist, datei in (("Ozcan, Ozcan (UK)", "Ozcan, Ozcan (DE)"), ("Ozcan, Ozcan (UK)", "Ozcan, Ozcan (US)"),
                                ("Charlie Sparks, Charlie Sparks (UK)", "Charlie Sparks, Charlie Sparks (DE)"),
                                ("Kai, Kai (UK), Kai (NL)", "Kai, Kai (DE), Kai (NL)"),
                                ("Rocketman (NL), The Rocketman", "The Rocketman (UK), The Rocketman"),
                                ("The Rocketman (UK), The Rocketman", "Rocketman (NL), The Rocketman"),
                                ("Rocketman (NL), The Rocketman, Mio", "Mio & The Rocketman (UK) & The Rocketman")):
            with self.subTest(playlist=playlist, datei=datei):
                self.assertIsNone(self._match(playlist, "Blinded", [f"{datei} - Blinded.mp3"]))
        # Gegenprobe: dasselbe Kuerzel; das Kuerzel nur auf einer Seite; Artikel und Kuerzel getauscht
        for playlist, datei in (("Ozcan, Ozcan (UK)", "Ozcan (UK), Ozcan"),
                                ("Charlie Sparks, Charlie Sparks (UK)", "Charlie Sparks, Charlie Sparks"),
                                ("The Charlie Sparks, Charlie Sparks (UK)", "The Charlie Sparks (UK), Charlie Sparks")):
            with self.subTest(playlist=playlist, datei=datei):
                self.assertIsNotNone(self._match(playlist, "Blinded", [f"{datei} - Blinded.mp3"]))

    def test_einseitiger_zusatz_an_einem_der_gleichen_namen_ist_vorhanden(self):
        for playlist, datei in (("Kai (UK), Kai (NL)", "Kai, Kai (NL)"), ("Kai (UK), Kai (NL)", "Kai (UK), Kai"),
                                ("Kai (UK), Kai (NL)", "Kai (NL), Kai"), ("Kai, Kai (NL)", "Kai (UK), Kai (NL)"),
                                ("Rein (UK), Rein (NL), Lu", "Rein, Rein (NL), Lu"),
                                ("Kai (UK), Kai (NL), Kai (DE)", "Kai, Kai (NL), Kai (DE)"),
                                ("The Rocketman, Rocketman (UK)", "Rocketman, Rocketman (UK)"),
                                ("Kai (UK), Kai (NL)", "Kai (NL), Kai (UK)"), ("Kai, Kai", "Kai & Kai")):
            with self.subTest(playlist=playlist, datei=datei):
                self.assertIsNotNone(self._match(playlist, "Blinded", [f"{datei} - Blinded.mp3"]))

    def test_gegenprobe_bleibt_draussen(self):
        """Zwei einseitige Zusaetze (70,0) und ein anderes Kuerzel bleiben
        nicht vorhanden."""
        for playlist, datei in (("Kai (UK), Kai (NL)", "Kai, Kai"), ("Kai (UK), Kai (NL)", "Kai (NL), Kai (NL)"),
                                ("Kai (UK), Kai (NL)", "Kai (UK), Kai (DE)"), ("Rein (UK), Rein (NL)", "Rein, Rein")):
            with self.subTest(playlist=playlist, datei=datei):
                self.assertIsNone(self._match(playlist, "Blinded", [f"{datei} - Blinded.mp3"]))


class AnleitungTests(_LibTestBase):
    """Der Library-Absatz der Anleitung nennt, was am Artist-Namen nicht
    zaehlt und was die Schwelle entscheidet; jedes Beispiel laeuft ueber den
    echten Abgleich mit dem Standardwert 85."""

    def test_satz_und_beispiele(self):
        import os
        readme = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "README.md")
        with open(readme, encoding="utf-8") as fh:
            absatz = next(z for z in fh.read().splitlines() if z.startswith("- **The library check compares titles"))
        self.assertIn("Artist names are compared without accents, punctuation, emoji or spaces inside a name and "
                      "without a leading *DJ* / *MC*, so Zotify's own file *O.B.I_ - ", absatz)
        self.assertIn("* counts for *O.B.I.*, a file by *Noise Controllers* for *Noisecontrollers* and one by *Mad "
                      "Dog* for *DJ Mad Dog*. A *The* in front or a country code at the end that only one side "
                      "carries is left to the *match threshold*: at the default of 85 a file by *Exceed* is not "
                      "taken for a track by *Exceed (UK)*, nor one by *YellowHeads* for *The YellowHeads*, while a "
                      "longer name passes (*Charlie Sparks* for *Charlie Sparks (UK)*); for a single artist, the "
                      "article written together with the name weighs a little less (a file by *TheYellowHeads* "
                      "counts for *YellowHeads*), while in a credit of several artists such a name can weigh more "
                      "(a file by *TheYellowHeads & Uli* does not count for *YellowHeads & Uli*, one by *The "
                      "YellowHeads & Uli* does). "
                      "With several artists the threshold measures the whole credit, so the same addition weighs "
                      "less the longer the credit is (*Exceed & Rein* counts for *Exceed (UK) & Rein*, *J72 & Rein* "
                      "does not count for *J72 & Rein (NL)*); if one artist carries a country code on one side only "
                      "and another artist carries the same code on the other side only, it is a different credit "
                      "(*Kai (UK) & Exceed* is not *Exceed (UK) & Kai*), and so are two artists of the same name "
                      "whose country codes differ (*Kai & Kai (UK)* is not *Kai & Kai (DE)*).", absatz)
        # Dritter Nachtrag 05.12.2026: der zusammengeschriebene Artikel im Credit mehrerer
        # Artists und die Namensvetter mit verschiedenen Kuerzeln, ueber den echten Abgleich.
        for playlist, datei in (("YellowHeads & Uli", "The YellowHeads & Uli"), ("Kai & Kai (UK)", "Kai & Kai (UK)")):
            with self.subTest(playlist=playlist, datei=datei):
                self.assertIsNotNone(self._match(playlist, "Blinded", [f"{datei} - Blinded.mp3"]))
        for playlist, datei in (("YellowHeads & Uli", "TheYellowHeads & Uli"), ("Kai & Kai (UK)", "Kai & Kai (DE)")):
            with self.subTest(playlist=playlist, datei=datei):
                self.assertIsNone(self._match(playlist, "Blinded", [f"{datei} - Blinded.mp3"]))
        self.assertNotIn("that stands at another artist", absatz)
        # Zweiter Nachtrag 05.12.2026: die drei neuen Aussagen, jede ueber den
        # echten Abgleich mit dem Standardwert 85.
        for playlist, datei in (("YellowHeads", "TheYellowHeads"), ("TheYellowHeads", "YellowHeads"),
                                ("Fire \U0001f525", "Fire"), ("Fire", "Fire \U0001f525"),
                                # das Kuerzel steht an 'Exceed' auf BEIDEN Seiten: kein gewandertes Kuerzel
                                ("Kai (UK) & Exceed (UK)", "Exceed (UK) & Kai")):
            with self.subTest(playlist=playlist, datei=datei):
                self.assertIsNotNone(self._match(playlist, "Blinded", [f"{datei} - Blinded.mp3"]))
        for playlist, datei in (("YellowHeads", "The YellowHeads"), ("Kai", "TheKai")):
            with self.subTest(playlist=playlist, datei=datei):
                self.assertIsNone(self._match(playlist, "Blinded", [f"{datei} - Blinded.mp3"]))
        for playlist, datei in (("Charlotte de Witte & Rein (NL)", "Charlotte de Witte & Rein"),
                                ("Exceed (UK) & Rein", "Exceed & Rein"), ("Exceed & Rein", "Exceed (UK) & Rein"),
                                ("\u00d6zcan", "Ozcan"), ("Ummet \u00d6zcan", "Ummet Ozcan"), ("\u00d1u", "Nu")):
            with self.subTest(playlist=playlist, datei=datei):
                self.assertIsNotNone(self._match(playlist, "Blinded", [f"{datei} - Blinded.mp3"]))
        for playlist, datei in (("J72 & Rein (NL)", "J72 & Rein"), ("Exceed (UK) & Kai", "Kai (UK) & Exceed")):
            with self.subTest(playlist=playlist, datei=datei):
                self.assertIsNone(self._match(playlist, "Blinded", [f"{datei} - Blinded.mp3"]))
        for playlist, datei in (("O.B.I.", "O.B.I_"), ("Noisecontrollers", "Noise Controllers"),
                                ("DJ Mad Dog", "Mad Dog"), ("Charlie Sparks (UK)", "Charlie Sparks")):
            with self.subTest(playlist=playlist, datei=datei):
                self.assertIsNotNone(self._match(playlist, "Blinded", [f"{datei} - Blinded.mp3"]))
        for playlist, datei in (("Exceed (UK)", "Exceed"), ("The YellowHeads", "YellowHeads")):
            with self.subTest(playlist=playlist, datei=datei):
                self.assertIsNone(self._match(playlist, "Blinded", [f"{datei} - Blinded.mp3"]))

    def test_mehrere_woerter_und_einseitiges_kuerzel(self):
        """Folge der Namensform ohne Leerzeichen: die Schwelle misst nur noch
        die Buchstaben des Namens. Ein Name aus zwei kurzen Woertern mit
        einseitigem Kuerzel lag am veroeffentlichten Stand knapp ueber 85
        ('lil texas us' / 'lil texas': 85,7), jetzt knapp darunter ('liltexas
        us' / 'liltexas': 84,2) - die sichere Richtung: die Datei gilt nicht
        als vorhanden."""
        self.assertIsNone(self._match("Lil Texas (US)", "Blinded", ["Lil Texas - Blinded.mp3"]))
        self.assertIsNone(self._match("Lil Texas", "Blinded", ["Lil Texas (US) - Blinded.mp3"]))
        self.assertIsNotNone(self._match("Lil Texas (US)", "Blinded", ["Lil Texas (US) - Blinded.mp3"]))
        self.assertIsNotNone(self._match("Lil Texas", "Blinded", ["LilTexas - Blinded.mp3"]))


if __name__ == "__main__":
    import unittest
    unittest.main()
