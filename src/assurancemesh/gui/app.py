"""The window: the pages in the sidebar, the page beside it."""

from typing import Any, List

from PySide6.QtCore import QSize
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from .. import __version__
from ..service import AssuranceMesh
from . import i18n
from .i18n import tr
from .pages import PAGES, ListPage, Page
from .widgets import label


class MainWindow(QMainWindow):
    def __init__(self, am: AssuranceMesh, database: str = ""):
        super().__init__()
        self.am, self.database = am, database
        self.setWindowTitle("AssuranceMesh")
        self.resize(1320, 820)
        self.build()

    def build(self) -> None:
        """Everything in the window, in the chosen language."""
        side = QWidget()
        side.setObjectName("Sidebar")
        side.setFixedWidth(230)
        column = QVBoxLayout(side)
        column.setContentsMargins(12, 16, 12, 12)
        column.addWidget(label("AssuranceMesh", name="Brand"))
        self.nav = QListWidget()
        self.nav.setObjectName("Nav")
        self.nav.setAccessibleName(tr("Pages"))
        column.addWidget(self.nav, 1)
        self.language = QComboBox()
        self.language.setAccessibleName(tr("Language"))
        for code, name in i18n.LANGUAGES.items():
            self.language.addItem(name, code)
        self.language.setCurrentIndex(self.language.findData(i18n.language()))
        column.addWidget(self.language)
        column.addWidget(label(f"AssuranceMesh {__version__}\n{self.database}", name="Footer"))

        self.stack = QStackedWidget()
        self.pages: List[Page] = []
        for _, name, make in PAGES:
            page = make(self.am)
            page.changed.connect(self.refresh)
            page.open_item.connect(self.open_item)
            self.pages.append(page)
            self.stack.addWidget(page)
            item = QListWidgetItem(tr(name))
            item.setSizeHint(QSize(0, 36))
            self.nav.addItem(item)
        whole = QWidget()
        row = QHBoxLayout(whole)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        row.addWidget(side)
        row.addWidget(self.stack, 1)
        self.setCentralWidget(whole)
        self.nav.setCurrentRow(0)
        self.nav.currentRowChanged.connect(self.show_page)
        self.language.activated.connect(self.change_language)
        self.refresh()

    def refresh(self) -> None:
        """Reads the page that is shown again; the others are read when they are opened."""
        self.pages[self.stack.currentIndex()].refresh()

    def show_page(self, index: int) -> None:
        self.stack.setCurrentIndex(index)
        self.refresh()

    def open_item(self, what: str, item_id: str) -> None:
        index = [key for key, _, _ in PAGES].index(what)
        self.nav.setCurrentRow(index)
        page = self.pages[index]
        assert isinstance(page, ListPage)
        page.choose(item_id)

    def change_language(self, *_: Any) -> None:
        code, page = self.language.currentData(), self.nav.currentRow()
        if code == i18n.language():
            return
        i18n.set_language(code)
        i18n.store_language(code)
        self.build()
        self.nav.setCurrentRow(page)
