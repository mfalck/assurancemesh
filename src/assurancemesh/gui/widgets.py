"""What the pages and dialogs share: the names of the states, tables, messages and form dialogs."""

import datetime as dt
import html
import re
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from coremesh.errors import DomainError
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QComboBox,
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)
from sqlalchemy.exc import SQLAlchemyError

from .i18n import tr, tr_message
from .theme import TINTS

CONCLUSION = {"NOT_ASSESSED": "Not assessed", "EFFECTIVE": "Effective", "PARTIALLY_EFFECTIVE": "Partly effective",
              "INEFFECTIVE": "Not effective", "INSUFFICIENT_EVIDENCE": "Not enough evidence",
              "NOT_APPLICABLE": "Not applicable"}
DIMENSION = {"DESIGN": "Design", "IMPLEMENTATION": "Implementation",
             "OPERATING_EFFECTIVENESS": "Operating effectiveness"}
OBJECTIVE = {"NOT_ASSESSED": "Not assessed", "MET": "Met", "PARTIALLY_MET": "Partly met", "NOT_MET": "Not met",
             "INSUFFICIENT_EVIDENCE": "Not enough evidence"}
COMPARISON = {"AT_LEAST": "At least", "AT_MOST": "At most"}
KIND = {"PREVENTIVE": "Preventive", "DETECTIVE": "Detective", "CORRECTIVE": "Corrective", "DIRECTIVE": "Directive"}
CONTROL_STATE = {"ACTIVE": "Active", "RETIRED": "Retired"}
FREQUENCY = {"CONTINUOUS": "Continuously", "DAILY": "Daily", "WEEKLY": "Weekly", "MONTHLY": "Monthly",
             "QUARTERLY": "Quarterly", "HALF_YEARLY": "Half-yearly", "YEARLY": "Yearly", "AD_HOC": "When needed"}
IMPLEMENTATION_STATE = {"PLANNED": "Planned", "IN_PROGRESS": "In progress", "IMPLEMENTED": "Implemented",
                        "RETIRED": "Retired"}
METHOD = {"INQUIRY": "Inquiry", "OBSERVATION": "Observation", "INSPECTION": "Inspection",
          "REPERFORMANCE": "Reperformance", "AUTOMATED": "Automated test"}
RESULT = {"PASSED": "Passed", "PASSED_WITH_EXCEPTIONS": "Passed with exceptions", "FAILED": "Failed",
          "NOT_PERFORMED": "Not performed"}
SEVERITY = {"LOW": "Low", "MEDIUM": "Medium", "HIGH": "High", "CRITICAL": "Critical"}
SOURCE = {"CONTROL_TEST": "Control test", "INTERNAL_AUDIT": "Internal audit", "EXTERNAL_AUDIT": "External audit",
          "ASSURANCE_REPORT": "Assurance report", "PENETRATION_TEST": "Penetration test",
          "VULNERABILITY_SCAN": "Vulnerability scan", "INCIDENT": "Incident", "SELF_ASSESSMENT": "Self-assessment",
          "OTHER": "Other"}
FINDING_STATE = {"OPEN": "Open", "IN_REMEDIATION": "Being remedied", "REMEDIATED": "Remedied, not verified",
                 "VERIFIED": "Verified", "CLOSED": "Closed", "RISK_ACCEPTED": "Risk accepted"}
TASK_STATE = {"OPEN": "Open", "IN_PROGRESS": "In progress", "DONE": "Done, not approved", "APPROVED": "Approved",
              "CANCELLED": "Cancelled"}
POLICY_VERSION = {"IN_FORCE": "In force", "WAITING": "Waiting for approval", "APPROVED": "Approved, not yet in force",
                  "SENT_BACK": "Sent back", "SUPERSEDED": "Replaced", "NOT_APPROVED": "Never approved"}
POLICY_DECISION = {"APPROVED": "Approved", "SENT_BACK": "Sent back", "CONFIRMED": "Reviewed, still holds"}
POLICY_EXCEPTION = {"REQUESTED": "Waiting for approval", "APPROVED": "Approved, not yet in force",
                    "IN_FORCE": "In force", "EXPIRED": "Past its last day", "REJECTED": "Rejected", "ENDED": "Ended"}
EXCEPTION_DECISION = {"APPROVED": "Approved", "REJECTED": "Rejected", "ENDED": "Ended"}
TASK_DECISION = {"APPROVED": "Approved", "SENT_BACK": "Sent back"}
RULE_KIND = {"FINDINGS_OPEN": "Findings not open for too long",
             "VULNERABILITIES_OPEN": "Vulnerabilities not open for too long",
             "PROOF_AGE": "New enough proof that it ran",
             "TEST_AGE": "New enough test that did not fail", "REPORT_AGE": "New enough assurance report",
             "OBJECTIVE_TARGET": "The measurement reaches the target"}
DATE_ORDER = {"DMY": "The day is first: 3 April", "MDY": "The month is first: 4 March"}
RULE_OUTCOME = {"MET": "Met", "NOT_MET": "Not met", "UNKNOWN": "Unknown"}
REPORT_KIND = {"ISAE_3402": "ISAE 3402", "ISAE_3000": "ISAE 3000", "SOC_1": "SOC 1", "SOC_2": "SOC 2", "SOC_3": "SOC 3",
               "ISO_27001_CERTIFICATE": "ISO 27001 certificate", "PENETRATION_TEST": "Penetration test",
               "INTERNAL_AUDIT": "Internal audit", "SUPPLIER_ASSURANCE": "Supplier's assurance", "OTHER": "Other"}
REPORT_TYPE = {"NOT_APPLICABLE": "Not applicable", "TYPE_1": "Type 1 (design at a date)",
               "TYPE_2": "Type 2 (operation over a period)"}
OPINION = {"NOT_APPLICABLE": "Not applicable", "UNQUALIFIED": "Unqualified", "QUALIFIED": "Qualified",
           "ADVERSE": "Adverse", "DISCLAIMER": "Disclaimer of opinion"}
EVIDENCE = {"REGISTERED": "Registered, not reviewed", "REVIEWED": "Reviewed",
            "SUPPORTS_CONTROL": "Supports the control", "INSUFFICIENT": "Not sufficient", "EXPIRED": "Expired"}
STATEMENT = {"JUDGEMENT": "Judgement", "FACT": "Fact", "ASSUMPTION": "Assumption", "UNVERIFIED": "Unverified"}
ACCEPTANCE = {"INTERNAL": "Internal", "CUSTOMER": "The customer", "REGULATORY": "An authority"}
# how a value is coloured; the cell's text always says the same
COLOUR = {"EFFECTIVE": "good", "PARTIALLY_EFFECTIVE": "warn", "INEFFECTIVE": "bad", "INSUFFICIENT_EVIDENCE": "warn",
          "NOT_ASSESSED": "quiet", "NOT_APPLICABLE": "quiet", "HIGH": "warn", "CRITICAL": "bad",
          "QUALIFIED": "warn", "ADVERSE": "bad", "DISCLAIMER": "bad", "EXPIRED": "bad", "INSUFFICIENT": "warn",
          "SUPPORTS_CONTROL": "good", "MET": "good", "PARTIALLY_MET": "warn", "NOT_MET": "bad",
          "APPROVED": "good", "DONE": "warn", "CANCELLED": "quiet", "IN_FORCE": "good", "WAITING": "warn",
          "REQUESTED": "warn", "SENT_BACK": "bad", "UNKNOWN": "warn", "REJECTED": "quiet", "ENDED": "quiet"}
MIN_STRETCH = 220                             # the narrowest a title is shown
_DAY_MONTH = re.compile(r"(\d{1,2})([./-])(\d{1,2})\2(\d{4})")


def label(text: str = "", role: str = "", name: str = "") -> QLabel:
    """A label that shows its text as it is: what someone wrote is never read as markup."""
    out = QLabel(text)
    out.setTextFormat(Qt.TextFormat.PlainText)
    out.setWordWrap(True)
    if role:
        out.setProperty("role", role)
    if name:
        out.setObjectName(name)
    return out


def button(text: str, slot: Callable[..., Any], primary: bool = False) -> QPushButton:
    out = QPushButton(text)
    out.setAutoDefault(False)
    out.setProperty("primary", primary)
    out.clicked.connect(slot)
    return out


def choice(names: Dict[str, str], current: Optional[str] = None, everything: str = "") -> QComboBox:
    """A list of states by their names. `everything`: a first line that chooses none of them."""
    out = QComboBox()
    if everything:
        out.addItem(everything, None)
    for value, name in names.items():
        out.addItem(tr(name), value)
    out.setCurrentIndex(max(0, out.findData(current)))
    return out


def show_error(parent: Optional[QWidget], error: Exception) -> None:
    text = html.escape(tr_message(str(error))).replace("\n", "<br>")
    QMessageBox.warning(parent, "AssuranceMesh", f"<p>{text}</p>")


def guarded(parent: Optional[QWidget], action: Callable[[], Any]) -> Tuple[bool, Any]:
    """(True, what it gave), or (False, None) after saying what went wrong."""
    QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
    try:
        result = action()
    except (DomainError, SQLAlchemyError, ValueError, OSError) as e:
        QApplication.restoreOverrideCursor()
        show_error(parent, e)
        return False, None
    QApplication.restoreOverrideCursor()
    return True, result


def natural(text: Any) -> Tuple[Tuple[int, int, str], ...]:
    """Sorts 7.2 before 7.10."""
    return tuple((0, int(part), "") if part.isdecimal() else (1, 0, part)
                 for part in re.split(r"(\d+)", str(text).casefold()) if part)


class Cell(QTableWidgetItem):
    def __lt__(self, other: QTableWidgetItem) -> bool:
        return natural(self.text()) < natural(other.text())


class Table(QTableWidget):
    """Rows to read, each with a key. A click on a header sorts."""

    def __init__(self, headers: Sequence[str], stretch: int = 1):
        super().__init__(0, len(headers))
        self.setHorizontalHeaderLabels(list(headers))
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setAlternatingRowColors(True)
        self.setShowGrid(False)
        self.setWordWrap(False)
        self.verticalHeader().setVisible(False)
        self.horizontalHeader().setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.horizontalHeader().setHighlightSections(False)
        self.stretch = stretch

    def fill(self, rows: Sequence[Sequence[Any]], keys: Sequence[Any],
             tints: Optional[Dict[Tuple[int, int], str]] = None) -> None:
        """Shows the rows, and keeps the selected one selected if it is still there."""
        chosen = self.key()
        self.blockSignals(True)
        self.setSortingEnabled(False)
        self.horizontalHeader().setSortIndicator(-1, Qt.SortOrder.AscendingOrder)      # the order they are given in
        self.clearSelection()
        self.setCurrentCell(-1, -1)
        self.setRowCount(len(rows))
        for r, row in enumerate(rows):
            for c, value in enumerate(row):
                text = "" if value is None else " ".join(str(value).split())
                item = Cell(text)
                if len(text) > 60:
                    item.setToolTip(f"<p>{html.escape(text[:1500])}</p>")
                tint = (tints or {}).get((r, c))
                if tint:
                    item.setBackground(QColor(TINTS[tint][0]))
                    item.setForeground(QColor(TINTS[tint][1]))
                if c == 0:
                    item.setData(Qt.ItemDataRole.UserRole, keys[r])
                self.setItem(r, c, item)
        self.resizeColumnsToContents()
        for c in range(self.columnCount()):
            if c != self.stretch and self.columnWidth(c) > 260:
                self.setColumnWidth(c, 260)
        self.widen()
        self.setSortingEnabled(True)
        self.blockSignals(False)
        if chosen is not None:
            self.choose(chosen)

    def widen(self) -> None:
        """Gives the stretched column what the others leave, but never so little that it cannot be read."""
        others = sum(self.columnWidth(c) for c in range(self.columnCount()) if c != self.stretch)
        self.setColumnWidth(self.stretch, max(MIN_STRETCH, self.viewport().width() - others))

    def resizeEvent(self, event: Any) -> None:
        super().resizeEvent(event)
        self.widen()

    def key(self) -> Any:
        item = self.item(self.currentRow(), 0) if self.currentRow() >= 0 else None
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def choose(self, key: Any) -> bool:
        for r in range(self.rowCount()):
            item = self.item(r, 0)
            if item is not None and item.data(Qt.ItemDataRole.UserRole) == key:
                self.setCurrentCell(r, 0)
                self.scrollToItem(item)
                return True
        return False


class Ticks(QListWidget):
    """Things to tick, each with what it stands for."""

    def __init__(self, height: int = 100):
        super().__init__()
        self.setMinimumHeight(height)

    def offer(self, text: str, value: Any, ticked: bool = False) -> None:
        item = QListWidgetItem(text)
        item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsSelectable)
        item.setCheckState(Qt.CheckState.Checked if ticked else Qt.CheckState.Unchecked)
        item.setData(Qt.ItemDataRole.UserRole, value)
        self.addItem(item)

    def ticked(self) -> List[Any]:
        items = [self.item(i) for i in range(self.count())]
        return [i.data(Qt.ItemDataRole.UserRole) for i in items if i.checkState() == Qt.CheckState.Checked]


class Form(QDialog):
    """A dialog with fields. Save calls save(); when that fails, the reason is shown and what was written stays."""

    def __init__(self, parent: Optional[QWidget], title: str, intro: str = ""):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(560)
        self.result_value: Any = None
        layout = QVBoxLayout(self)
        if intro:
            layout.addWidget(label(intro, "muted"))
        self.form = QFormLayout()
        self.form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        layout.addLayout(self.form)
        bar = QHBoxLayout()
        bar.addStretch(1)
        bar.addWidget(button(tr("Cancel"), self.reject))
        self.save_button = button(tr("Save"), self.accept, primary=True)
        self.save_button.setDefault(True)
        bar.addWidget(self.save_button)
        layout.addLayout(bar)

    def line(self, name: str, value: Any = None, hint: str = "") -> QLineEdit:
        out = QLineEdit(str(value) if value is not None else "")
        out.setPlaceholderText(hint)
        self.form.addRow(name, out)
        return out

    def words(self, name: str, value: Optional[str] = None, hint: str = "", height: int = 90) -> QPlainTextEdit:
        out = QPlainTextEdit(value or "")
        out.setPlaceholderText(hint)
        out.setTabChangesFocus(True)
        out.setMinimumHeight(height)
        self.form.addRow(name, out)
        return out

    def _pair(self, name: str, first: Any, hint: str, second: Any, other: str) -> Tuple[QLineEdit, QLineEdit]:
        """Two fields on one line: the form must fit a small screen."""
        row, out = QHBoxLayout(), (QLineEdit(first or ""), QLineEdit(second or ""))
        for field, text in zip(out, (hint, other), strict=True):
            field.setPlaceholderText(text)
            field.setAccessibleName(f"{name}: {text}")
            row.addWidget(field)
        self.form.addRow(name, row)
        return out

    def pick(self, name: str, names: Dict[str, str], current: Optional[str] = None, everything: str = "") -> QComboBox:
        out = choice(names, current, everything)
        self.form.addRow(name, out)
        return out

    def save(self) -> Any:
        raise NotImplementedError

    def accept(self) -> None:
        ok, result = guarded(self, self.save)
        if ok:
            self.result_value = result
            super().accept()


def words_of(field: Any) -> Optional[str]:
    """What is written in a field, or None."""
    text = field.toPlainText() if isinstance(field, QPlainTextEdit) else field.text()
    return str(text).strip() or None


def day_of(field: QLineEdit, what: str) -> Optional[dt.date]:
    """The date written in a field: 2026-03-31 or 31.3.2026. 03/04/2026 could be either of two and is refused."""
    text = words_of(field)
    if text is None:
        return None
    try:
        m = _DAY_MONTH.fullmatch(text)
        if m is None:
            return dt.date.fromisoformat(text)
        day, month = int(m[1]), int(m[3])
        if m[2] != "/" or day > 12 or month > 12 or day == month:
            return dt.date(int(m[4]), month, day)
    except ValueError:
        pass
    raise ValueError(tr("{what}: write the date as 2026-03-31 or 31.3.2026.", what=what))


def number_of(field: QLineEdit, what: str) -> Optional[int]:
    text = words_of(field)
    if text is not None and not (text.isascii() and text.isdecimal()):
        raise ValueError(tr("{what} must be a whole number.", what=what))
    return int(text) if text else None


def decimal_of(field: QLineEdit, what: str) -> Optional[float]:
    """99.5 or 99,5. Nothing between the thousands, so that 1.000 cannot be two different numbers unnoticed."""
    text = words_of(field)
    if text is None:
        return None
    if not re.fullmatch(r"-?[0-9]+([.,][0-9]+)?", text):
        raise ValueError(tr("{what} must be a number, e.g. 99.5.", what=what))
    return float(text.replace(",", "."))


def lines_of(field: QPlainTextEdit) -> List[str]:
    return [x.strip() for x in field.toPlainText().splitlines() if x.strip()]


def listing(rows: List[Tuple[str, Any]]) -> str:
    """Names and values as HTML, everything in them escaped."""
    cells = "".join(f'<tr><td style="color:#64748b; padding:2px 14px 2px 0">{html.escape(n)}</td>'
                    f'<td style="padding:2px 0">{html.escape(str(v))}</td></tr>'
                    for n, v in rows if v not in (None, ""))
    return f"<table>{cells}</table>"
