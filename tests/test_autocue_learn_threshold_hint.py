"""Hinweistext des Felds "Lernen ab:" (Stufe fein2, 05.12.2026).

Anlass: Der Hinweis sagte nur "Ab so vielen neuen Beispielen lernt autocue
neu." Der Schalter direkt darueber ("Automatisch dazulernen") sagt dagegen
ausdruecklich, dass er nur fuer ein autocue mit automatischer Lernstufe gilt
und das mitgelieferte keine hat.
Ursache (Code gelesen): autocue_learn_threshold geht nie an autocue — die
Bruecke nimmt threshold bei status, lernstand und lernen --auto an und
verwirft ihn (autocue_bridge.status/learning_state/launch_learning: "del
threshold"); der Dienst gibt ihn gar nicht erst mit. Gelesen wird die Zahl
nur in autocue_view als Rueckfall fuer "Lernen: n von {threshold}", wenn
autocue selbst keine Schwelle meldet — und dorthin kommt die Anzeige nur mit
learning.auto == True bzw. im alten Schema. Das mitgelieferte autocue meldet
auto: false (Vertrag 5) und hat keine Lernstufe: dort wirkt die Zahl nicht.
Absicht: Der Hinweis sagt genau das — deutsch und englisch.
"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from tests.test_settings_autocue import cfg_file, make_page, qapp  # noqa: F401  (Fixtures)

DE = ("Gilt nur für ein autocue mit automatischer Lernstufe: Dort zeigt das Modul Auto-Cue mit dieser Zahl "
      "„Lernen: n von …“, solange autocue keine eigene Schwelle meldet – wann neu gelernt wird, entscheidet "
      "autocue selbst. Das mitgelieferte autocue hat keine Lernstufe – dort wirkt diese Zahl nicht.")
EN = ("Applies only to an autocue with an automatic learning stage: there the Auto-Cue module uses this number "
      "for “Learning: n of …” as long as autocue reports no threshold of its own – when it learns again is up "
      "to autocue. The bundled autocue has no learning stage – this number has no effect there.")
EXAMPLES_DE = ("Neue Beispiele sind Tracks, die du selbst gecuet hast, und Tracks, deren Auto-Cues du in Serato "
               "geändert hast. Unveränderte Auto-Cues zählen nie.")
EXAMPLES_EN = ("New examples are tracks you cued yourself and tracks whose auto cues you changed in Serato. "
               "Unchanged auto cues never count.")


def test_the_hint_of_learn_from_says_it_only_counts_for_an_autocue_with_a_learning_stage(make_page):
    tip = make_page()._inputs["autocue_learn_threshold"].toolTip()
    assert tip == DE + " " + EXAMPLES_DE
    assert "Ab so vielen neuen Beispielen lernt autocue neu." not in tip


def test_the_hint_of_learn_from_in_english(make_page):
    tip = make_page("en")._inputs["autocue_learn_threshold"].toolTip()
    assert tip == EN + " " + EXAMPLES_EN
