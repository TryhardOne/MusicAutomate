"""
SettingsSearchBar — Suchleiste des Einstellungs-Moduls mit Vorschlagsliste.

Beim Tippen (entprellt) rankt core/settings_search.search() die indexierten
Einstellungen; die besten Treffer erscheinen als Popup unter dem Feld
("Label · Gruppe", dazu das getroffene Synonym, wenn es nicht im Label steht).
Pfeiltasten waehlen, Enter/Klick springt zur Einstellung (Signal `activated`
mit dem Config-Key), Esc schliesst. Das Popup ist ein fokusloses Tool-Fenster:
die Tastatur bleibt im Suchfeld, ein Klick auf einen Vorschlag stiehlt keinen
Fokus. Strg+F auf der Seite fokussiert das Feld (QShortcut der Page).
"""

from __future__ import annotations

from PySide6.QtCore import QEvent, QPoint, QTimer, Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QLineEdit, QListWidget, QListWidgetItem, QWidget

from musicautomate.core.i18n import t
from musicautomate.core.settings_search import SearchHit, SettingsEntry, search

KEY_ROLE = Qt.ItemDataRole.UserRole + 1
DEBOUNCE_MS = 120
MAX_HITS = 8
PLACEHOLDER = "Einstellung suchen … z.B. lautstärke, passwort, schrift, duplikate"


class SettingsSearchBar(QWidget):
    activated = Signal(str)   # Config-Key der gewaehlten Einstellung

    def __init__(self, parent=None):
        super().__init__(parent)
        self._entries: list[SettingsEntry] = []
        self._hits: list[SearchHit] = []
        # Optionaler Filter (key -> bool): versteckte Zeilen (z.B. die
        # abweichende zotify-Client-ID) nicht vorschlagen.
        self._entry_filter = None
        # Top-Level-Fenster, dessen Bewegen/Deaktivieren das Popup nachzieht
        # bzw. schliesst — das Popup ist ein eigenes Fenster und wandert
        # sonst nicht mit dem Hauptfenster mit.
        self._watched_window = None

        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        self._edit = QLineEdit()
        self._edit.setObjectName("settingsSearch")
        self._edit.setPlaceholderText(t(PLACEHOLDER))
        self._edit.setClearButtonEnabled(True)
        self._edit.textEdited.connect(self._on_text_edited)
        self._edit.installEventFilter(self)
        row.addWidget(self._edit)

        self._popup = QListWidget()
        self._popup.setObjectName("settingsSearchPopup")
        self._popup.setWindowFlags(
            Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowDoesNotAcceptFocus | Qt.WindowType.NoDropShadowWindowHint
        )
        self._popup.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self._popup.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._popup.setMouseTracking(True)
        self._popup.itemClicked.connect(self._on_item_clicked)
        self._popup.itemEntered.connect(self._popup.setCurrentItem)

        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(DEBOUNCE_MS)
        self._debounce.timeout.connect(self._refresh)

    # ------------------------------------------------------------------
    # API
    # ------------------------------------------------------------------

    def set_entries(self, entries: list[SettingsEntry]) -> None:
        self._entries = list(entries)

    def set_entry_filter(self, fn) -> None:
        self._entry_filter = fn

    def entries(self) -> list[SettingsEntry]:
        return list(self._entries)

    def hits(self) -> list[SearchHit]:
        """Aktuelle Vorschlaege (fuer Tests/Diagnose)."""
        return list(self._hits)

    def focus(self) -> None:
        self._edit.setFocus(Qt.FocusReason.ShortcutFocusReason)
        self._edit.selectAll()

    def set_text(self, text: str) -> None:
        """Programmatisch suchen (ohne Entprellung) — Tests + Shortcut-Pfade."""
        self._edit.setText(text)
        self._refresh()

    def text(self) -> str:
        return self._edit.text()

    def close_popup(self) -> None:
        self._debounce.stop()
        self._popup.hide()

    # ------------------------------------------------------------------
    # Suche + Popup
    # ------------------------------------------------------------------

    def _on_text_edited(self, _text: str) -> None:
        self._debounce.start()

    def _refresh(self) -> None:
        query = self._edit.text()
        entries = self._entries
        if self._entry_filter is not None:
            entries = [e for e in entries if self._entry_filter(e.key)]
        self._hits = search(query, entries, limit=MAX_HITS) if query.strip() else []
        self._popup.clear()
        if not self._hits:
            self._popup.hide()
            return
        for hit in self._hits:
            text = f"{hit.entry.label}   ·   {hit.entry.group}"
            if hit.reason:
                text += f"   ({t('Treffer')}: {hit.reason})"
            item = QListWidgetItem(text)
            item.setData(KEY_ROLE, hit.entry.key)
            item.setToolTip(hit.entry.key)
            self._popup.addItem(item)
        self._popup.setCurrentRow(0)
        self._watch_window()
        self._place_popup()
        if not self._popup.isVisible():
            self._popup.show()

    def _watch_window(self) -> None:
        win = self.window()
        if win is self._watched_window:
            return
        if self._watched_window is not None:
            try:
                self._watched_window.removeEventFilter(self)
            except RuntimeError:
                pass
        self._watched_window = win if win is not self else None
        if self._watched_window is not None:
            self._watched_window.installEventFilter(self)

    def _place_popup(self) -> None:
        edit = self._edit
        width = max(edit.width(), 320)
        rows = self._popup.count()
        row_h = self._popup.sizeHintForRow(0) if rows else 24
        height = rows * max(row_h, 1) + 2 * self._popup.frameWidth() + 4
        self._popup.resize(width, min(height, 360))
        self._popup.move(edit.mapToGlobal(QPoint(0, edit.height() + 2)))

    def _activate_current(self) -> bool:
        item = self._popup.currentItem()
        if item is None or not self._popup.isVisible():
            return False
        key = item.data(KEY_ROLE)
        self.close_popup()
        if key:
            self.activated.emit(key)
        return True

    def _on_item_clicked(self, item: QListWidgetItem) -> None:
        self._popup.setCurrentItem(item)
        self._activate_current()

    def _move_current(self, delta: int) -> None:
        n = self._popup.count()
        if not n:
            return
        row = (self._popup.currentRow() + delta) % n
        self._popup.setCurrentRow(row)

    # ------------------------------------------------------------------
    # Tastatur / Fokus
    # ------------------------------------------------------------------

    def eventFilter(self, obj, event):
        if obj is self._edit:
            et = event.type()
            if et == QEvent.Type.KeyPress:
                key = event.key()
                if key in (Qt.Key.Key_Down, Qt.Key.Key_Up):
                    if (self._debounce.isActive() or not self._popup.isVisible()) and self._edit.text().strip():
                        self._refresh()  # nie auf einer veralteten Liste navigieren
                    self._move_current(1 if key == Qt.Key.Key_Down else -1)
                    return True
                if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                    if (self._debounce.isActive() or not self._popup.isVisible()) and self._edit.text().strip():
                        self._refresh()  # Enter waehrend der Entprellung: erst die aktuelle Eingabe auswerten
                    if self._activate_current():
                        return True
                if key == Qt.Key.Key_Escape:
                    if self._popup.isVisible():
                        self.close_popup()
                        return True
                    if self._edit.text():
                        self._edit.clear()
                        return True
            elif et == QEvent.Type.FocusOut:
                # Klick auf das fokuslose Popup loest keinen FocusOut aus; ein
                # echter Fokuswechsel schliesst es.
                QTimer.singleShot(0, self._close_if_unfocused)
            elif et in (QEvent.Type.Move, QEvent.Type.Resize):
                if self._popup.isVisible():
                    self._place_popup()
        elif obj is self._watched_window and self._popup.isVisible():
            et = event.type()
            if et in (QEvent.Type.Move, QEvent.Type.Resize):
                self._place_popup()
            elif et in (QEvent.Type.WindowDeactivate, QEvent.Type.Hide, QEvent.Type.WindowStateChange):
                self.close_popup()
        return super().eventFilter(obj, event)

    def _close_if_unfocused(self) -> None:
        if not self._edit.hasFocus():
            self.close_popup()

    def hideEvent(self, event) -> None:
        self.close_popup()
        super().hideEvent(event)

    def closeEvent(self, event) -> None:
        self.close_popup()
        super().closeEvent(event)

    def deleteLater(self) -> None:
        # Das Popup ist elternlos (Top-Level) — beim Abbau der Seite
        # (Sprachwechsel) mit entsorgen, sonst bleibt ein Geisterfenster.
        self.close_popup()
        self._popup.deleteLater()
        super().deleteLater()

    def moveEvent(self, event) -> None:
        if self._popup.isVisible():
            self._place_popup()
        super().moveEvent(event)
