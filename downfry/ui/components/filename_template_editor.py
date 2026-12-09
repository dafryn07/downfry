import re
from typing import Dict, List, Optional
from PyQt6.QtCore import QMimeData, QPoint, QRect, QSize, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QDrag, QPainter, QPen
from PyQt6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import (
    BodyLabel,
    CaptionLabel,
    CardWidget,
    ComboBox,
    FlowLayout,
    FluentIcon as FIF,
    LineEdit,
    PushButton,
    SubtitleLabel,
    TransparentToolButton,
)
from downfry.config import config_manager
from downfry.core.filename_template import (
    AVAILABLE_TOKENS,
    DEFAULT_FILENAME_TEMPLATE,
    FILENAME_PRESETS,
    TOKEN_LABELS,
    VALID_TOKEN_KEYS,
    extract_template_tokens,
    render_preview,
    validate_template,
)

_TOKEN_SPAN_RE = re.compile(r"\{([a-zA-Z0-9_]+)\}")
_BRACKETED_TOKENS = {"quality", "id", "duration", "resolution", "fps", "vcodec", "acodec"}
_VISIBLE_TOKEN_CATEGORIES = ("basic", "time")
_HIDDEN_PALETTE_TOKENS = {"year"}
_TOKEN_MIME_TYPE = "application/x-downfry-token-index"


def _cleanup_template_string(raw: str) -> str:
    s = str(raw or "")
    prev = None
    while prev != s:
        prev = s
        s = re.sub(r"\[\s*[-_|•·]*\s*\]", "", s)
        s = re.sub(r"\(\s*[-_|•·]*\s*\)", "", s)
    s = re.sub(r"\s{2,}", " ", s)
    s = re.sub(r"(?:\s+-\s+){2,}", " - ", s)
    s = re.sub(r"^[\s\-_|.]+", "", s)
    s = re.sub(r"[\s\-_|.]+$", "", s)
    return s


class _DraggableTokenChip(QFrame):
    """Chip minimalista arrastrable con clic izquierdo y botón × para quitar."""

    remove_requested = pyqtSignal(int)

    def __init__(self, index: int, token_key: str, parent=None):
        super().__init__(parent)
        self.index = index
        self.token_key = token_key
        self._drag_start_pos: Optional[QPoint] = None

        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self.setStyleSheet(
            "_DraggableTokenChip { "
            "border: 1px solid rgba(128, 128, 128, 0.35); "
            "border-radius: 6px; "
            "background-color: rgba(128, 128, 128, 0.08); "
            "}"
        )

        p_layout = QHBoxLayout(self)
        p_layout.setContentsMargins(10, 3, 4, 3)
        p_layout.setSpacing(4)

        lbl = CaptionLabel(TOKEN_LABELS.get(token_key, token_key), self)
        lbl.setStyleSheet("border: none; background: transparent; font-weight: bold;")
        lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        p_layout.addWidget(lbl)

        self.close_btn = TransparentToolButton(FIF.CLOSE, self)
        self.close_btn.setFixedSize(24, 24)
        self.close_btn.setIconSize(QSize(11, 11))
        self.close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.close_btn.setToolTip("Quitar variable")
        self.close_btn.clicked.connect(lambda _c=False: self.remove_requested.emit(self.index))
        p_layout.addWidget(self.close_btn)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_start_pos = event.position().toPoint()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if (
            event.buttons() & Qt.MouseButton.LeftButton
            and self._drag_start_pos is not None
            and (event.position().toPoint() - self._drag_start_pos).manhattanLength()
            >= QApplication.startDragDistance()
        ):
            drag = QDrag(self)
            mime = QMimeData()
            mime.setData(_TOKEN_MIME_TYPE, str(self.index).encode("utf-8"))
            drag.setMimeData(mime)

            pixmap = self.grab()
            drag.setPixmap(pixmap)
            drag.setHotSpot(event.position().toPoint())

            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            drag.exec(Qt.DropAction.MoveAction)
            self.setCursor(Qt.CursorShape.OpenHandCursor)
            self._drag_start_pos = None
            return
        super().mouseMoveEvent(event)


class _TokenDropZone(QWidget):
    """Contenedor fluido con FlowLayout que acepta Drag & Drop para reordenar chips."""

    token_reordered = pyqtSignal(int, int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAcceptDrops(True)
        self.setMinimumHeight(38)
        self.chips: List[_DraggableTokenChip] = []
        self._drop_indicator_idx: Optional[int] = None

        self.flow_layout = FlowLayout(self, needAni=False, isTight=False)
        self.flow_layout.setContentsMargins(0, 2, 0, 2)
        self.flow_layout.setHorizontalSpacing(8)
        self.flow_layout.setVerticalSpacing(8)

    def clear_items(self):
        self.chips.clear()
        self._drop_indicator_idx = None
        while self.flow_layout.count():
            w = self.flow_layout.takeAt(0)
            if w is not None:
                w.setParent(None)
                w.deleteLater()

    def add_chip(self, chip: _DraggableTokenChip):
        self.chips.append(chip)
        self.flow_layout.addWidget(chip)
        chip.show()

    def add_placeholder(self, widget: QWidget):
        self.flow_layout.addWidget(widget)
        widget.show()

    def relayout(self):
        self.flow_layout.invalidate()
        self.flow_layout.activate()
        w = self.width()
        h = self.flow_layout.heightForWidth(max(1, w)) if w > 0 else 38
        self.setMinimumHeight(max(38, h))
        self.updateGeometry()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        h = self.flow_layout.heightForWidth(max(1, event.size().width()))
        if h > 0:
            target_h = max(38, h)
            if self.minimumHeight() != target_h:
                self.setMinimumHeight(target_h)

    def _compute_insertion_index(self, pos: QPoint) -> int:
        if not self.chips:
            return 0

        # Agrupar chips por filas visuales del FlowLayout
        rows: List[List[_DraggableTokenChip]] = []
        for chip in self.chips:
            r = chip.geometry()
            if not rows or abs(r.center().y() - rows[-1][0].geometry().center().y()) > max(12, r.height() // 2):
                rows.append([chip])
            else:
                rows[-1].append(chip)

        # Seleccionar la fila más cercana al puntero
        target_row = min(
            rows,
            key=lambda row: abs(pos.y() - row[0].geometry().center().y()),
        )

        for chip in target_row:
            if pos.x() < chip.geometry().center().x():
                return chip.index
        return target_row[-1].index + 1

    def _indicator_rect(self) -> Optional[QRect]:
        if self._drop_indicator_idx is None or not self.chips:
            return None
        idx = max(0, min(self._drop_indicator_idx, len(self.chips)))
        if idx < len(self.chips):
            g = self.chips[idx].geometry()
            x = max(0, g.left() - 4)
            return QRect(x, g.top() + 2, 2, max(16, g.height() - 4))
        g = self.chips[-1].geometry()
        x = min(self.width() - 3, g.right() + 4)
        return QRect(x, g.top() + 2, 2, max(16, g.height() - 4))

    def dragEnterEvent(self, event):
        if event.mimeData().hasFormat(_TOKEN_MIME_TYPE):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        if event.mimeData().hasFormat(_TOKEN_MIME_TYPE):
            self._drop_indicator_idx = self._compute_insertion_index(event.position().toPoint())
            self.update()
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragLeaveEvent(self, event):
        self._drop_indicator_idx = None
        self.update()
        super().dragLeaveEvent(event)

    def dropEvent(self, event):
        if not event.mimeData().hasFormat(_TOKEN_MIME_TYPE):
            event.ignore()
            return
        try:
            source_idx = int(bytes(event.mimeData().data(_TOKEN_MIME_TYPE)).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            self._drop_indicator_idx = None
            self.update()
            event.ignore()
            return

        insertion_slot = self._compute_insertion_index(event.position().toPoint())
        self._drop_indicator_idx = None
        self.update()

        target_idx = insertion_slot - 1 if insertion_slot > source_idx else insertion_slot
        if 0 <= source_idx < len(self.chips) and 0 <= target_idx < len(self.chips) and target_idx != source_idx:
            self.token_reordered.emit(source_idx, target_idx)
        event.acceptProposedAction()

    def paintEvent(self, event):
        super().paintEvent(event)
        rect = self._indicator_rect()
        if rect is not None:
            painter = QPainter(self)
            painter.setPen(QPen(QColor("#0078D4"), 2))
            painter.fillRect(rect, QColor("#0078D4"))


class FilenameTemplateEditor(CardWidget):
    """Editor híbrido minimalista para formato de nombres con vista previa, FlowLayout y Drag & Drop."""

    template_changed = pyqtSignal(str)

    def __init__(self, parent=None, show_header: bool = True):
        super().__init__(parent)
        self._syncing = False
        self._show_header = show_header
        self.palette_buttons: Dict[str, PushButton] = {}
        self._init_ui()
        saved = config_manager.get("filename_template", DEFAULT_FILENAME_TEMPLATE)
        self.set_template(saved, emit_signal=False)

    def _init_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(10)

        if self._show_header:
            title = SubtitleLabel("Formato de nombres de archivo", self)
            layout.addWidget(title)

        desc = CaptionLabel(
            "Personaliza los datos y el orden en el nombre de tus descargas.",
            self,
        )
        desc.setWordWrap(True)
        desc.setStyleSheet("color: #888888;")
        layout.addWidget(desc)

        # 1. Estilo rápido
        preset_row = QHBoxLayout()
        preset_lbl = BodyLabel("Estilo rápido:", self)
        self.preset_combo = ComboBox(self)
        for _pid, label, tpl in FILENAME_PRESETS:
            self.preset_combo.addItem(label, userData=tpl)
        self.preset_combo.addItem("Personalizado", userData="__custom__")
        self.preset_combo.currentIndexChanged.connect(self._on_preset_selected)

        self.reset_btn = PushButton(FIF.SYNC, "Restablecer", self)
        self.reset_btn.clicked.connect(self._on_reset_clicked)

        preset_row.addWidget(preset_lbl)
        preset_row.addWidget(self.preset_combo, stretch=1)
        preset_row.addWidget(self.reset_btn)
        layout.addLayout(preset_row)

        # 2. Vista previa en vivo
        self.preview_card = CardWidget(self)
        pv_layout = QVBoxLayout(self.preview_card)
        pv_layout.setContentsMargins(12, 8, 12, 8)
        pv_layout.setSpacing(4)

        pv_title = CaptionLabel("Vista previa:", self.preview_card)
        pv_title.setStyleSheet("color: #0078D4; font-weight: bold;")
        self.video_preview_label = CaptionLabel("", self.preview_card)
        self.video_preview_label.setWordWrap(True)
        self.audio_preview_label = CaptionLabel("", self.preview_card)
        self.audio_preview_label.setWordWrap(True)
        self.audio_preview_label.setStyleSheet("color: #888888;")

        pv_layout.addWidget(pv_title)
        pv_layout.addWidget(self.video_preview_label)
        pv_layout.addWidget(self.audio_preview_label)
        layout.addWidget(self.preview_card)

        # 3. Plantilla en texto
        input_row = QHBoxLayout()
        tpl_lbl = BodyLabel("Plantilla:", self)
        self.template_input = LineEdit(self)
        self.template_input.setPlaceholderText(DEFAULT_FILENAME_TEMPLATE)
        self.template_input.textChanged.connect(self._on_text_changed)
        self.template_input.editingFinished.connect(self._on_editing_finished)
        input_row.addWidget(tpl_lbl)
        input_row.addWidget(self.template_input, stretch=1)
        layout.addLayout(input_row)

        self.validation_label = CaptionLabel("", self)
        self.validation_label.setStyleSheet("color: #D83B01; font-weight: bold;")
        self.validation_label.setVisible(False)
        layout.addWidget(self.validation_label)

        # 4. Orden visual de la plantilla (FlowLayout sin scroll horizontal, reordenamiento Drag & Drop)
        self.chips_lbl = CaptionLabel(
            "Orden visual de la plantilla  •  Arrastra con clic izquierdo para reordenar o pulsa × para quitar:",
            self,
        )
        self.chips_lbl.setStyleSheet("color: #888888;")
        layout.addWidget(self.chips_lbl)

        self.chips_container = _TokenDropZone(self)
        self.chips_container.token_reordered.connect(self.reorder_token)
        layout.addWidget(self.chips_container)

        # 5. Agregar variables sueltas en FlowLayout (se desactivan en gris si ya están en uso)
        self.palette_lbl = CaptionLabel("Agregar variables:", self)
        self.palette_lbl.setStyleSheet("color: #888888;")
        layout.addWidget(self.palette_lbl)

        self.palette_container = QWidget(self)
        self.palette_flow = FlowLayout(self.palette_container, needAni=False, isTight=False)
        self.palette_flow.setContentsMargins(0, 2, 0, 2)
        self.palette_flow.setHorizontalSpacing(8)
        self.palette_flow.setVerticalSpacing(8)

        for cat_key in _VISIBLE_TOKEN_CATEGORIES:
            for tok in AVAILABLE_TOKENS:
                if tok.get("category") != cat_key or tok.get("key") in _HIDDEN_PALETTE_TOKENS:
                    continue
                tok_key = tok["key"]
                tok_label = tok["label"]
                btn = PushButton(f"+ {tok_label}", self.palette_container)
                btn.setFixedHeight(30)
                btn.setToolTip(f"Agregar {tok_label}")
                btn.clicked.connect(lambda _c=False, k=tok_key: self.insert_token(k))
                self.palette_buttons[tok_key] = btn
                self.palette_flow.addWidget(btn)

        layout.addWidget(self.palette_container)

    def get_template(self) -> str:
        return self.template_input.text().strip()

    def is_valid(self) -> bool:
        ok, _ = validate_template(self.template_input.text())
        return ok

    def set_template(self, template: str, emit_signal: bool = False):
        self._syncing = True
        self.template_input.setText(template)
        self._syncing = False
        self._refresh_ui_state()
        if emit_signal and self.is_valid():
            self.template_changed.emit(self.get_template())

    def insert_token(self, token_key: str):
        if token_key not in VALID_TOKEN_KEYS:
            return
        current = self.template_input.text()
        if token_key in extract_template_tokens(current):
            return
        token_expr = f"{{{token_key}}}"
        if not current.strip():
            new_tpl = token_expr
        elif token_key in _BRACKETED_TOKENS:
            new_tpl = f"{current.rstrip()} [{token_expr}]"
        elif token_key in ("channel", "playlist"):
            new_tpl = f"{current.rstrip()} - {token_expr}"
        elif token_key in ("index", "date"):
            new_tpl = f"{token_expr} - {current.lstrip()}"
        else:
            new_tpl = f"{current.rstrip()} {token_expr}"
        self.set_template(new_tpl, emit_signal=True)

    def reorder_token(self, source_idx: int, target_idx: int):
        tpl = self.template_input.text()
        matches: List[re.Match[str]] = [
            m for m in _TOKEN_SPAN_RE.finditer(tpl) if m.group(1) in VALID_TOKEN_KEYS
        ]
        if (
            source_idx < 0
            or target_idx < 0
            or source_idx >= len(matches)
            or target_idx >= len(matches)
            or source_idx == target_idx
        ):
            return

        reordered_exprs = [m.group(0) for m in matches]
        moved = reordered_exprs.pop(source_idx)
        reordered_exprs.insert(target_idx, moved)

        parts: List[str] = []
        last = 0
        for m, expr in zip(matches, reordered_exprs, strict=True):
            parts.append(tpl[last : m.start()])
            parts.append(expr)
            last = m.end()
        parts.append(tpl[last:])
        self.set_template("".join(parts), emit_signal=True)

    def move_token(self, index: int, delta: int):
        self.reorder_token(index, index + delta)

    def remove_token(self, index: int):
        tpl = self.template_input.text()
        matches: List[re.Match[str]] = [
            m for m in _TOKEN_SPAN_RE.finditer(tpl) if m.group(1) in VALID_TOKEN_KEYS
        ]
        if index < 0 or index >= len(matches):
            return
        m = matches[index]
        raw_removed = tpl[: m.start()] + tpl[m.end() :]
        new_tpl = _cleanup_template_string(raw_removed)
        self.set_template(new_tpl, emit_signal=True)

    def _rebuild_chips(self, tpl: str):
        self.chips_container.clear_items()

        tokens = extract_template_tokens(tpl)
        if not tokens:
            empty_lbl = CaptionLabel("Sin variables válidas", self.chips_container)
            empty_lbl.setStyleSheet("color: #888888;")
            self.chips_container.add_placeholder(empty_lbl)
            self.chips_container.relayout()
            return

        for idx, tok in enumerate(tokens):
            chip = _DraggableTokenChip(idx, tok, self.chips_container)
            chip.remove_requested.connect(self.remove_token)
            self.chips_container.add_chip(chip)
        self.chips_container.relayout()

    def _refresh_ui_state(self):
        tpl = self.template_input.text()
        ok, err_msg = validate_template(tpl)

        if ok:
            self.validation_label.setVisible(False)
            v_prev, a_prev = render_preview(tpl)
        else:
            self.validation_label.setText(f"⚠️ {err_msg}")
            self.validation_label.setVisible(True)
            v_prev, a_prev = render_preview(DEFAULT_FILENAME_TEMPLATE)

        self.video_preview_label.setText(f"🎬 Video: {v_prev}")
        self.audio_preview_label.setText(f"🎵 Audio: {a_prev}")

        self._syncing = True
        idx = self.preset_combo.findData(tpl.strip())
        if idx >= 0:
            self.preset_combo.setCurrentIndex(idx)
        else:
            custom_idx = self.preset_combo.findData("__custom__")
            if custom_idx >= 0:
                self.preset_combo.setCurrentIndex(custom_idx)
        self._syncing = False

        active_tokens = set(extract_template_tokens(tpl))
        for tok_key, btn in self.palette_buttons.items():
            in_use = tok_key in active_tokens
            btn.setVisible(True)
            btn.setEnabled(not in_use)
            tok_label = TOKEN_LABELS.get(tok_key, tok_key)
            if in_use:
                btn.setToolTip(f"{tok_label} ya está en la plantilla")
            else:
                btn.setToolTip(f"Agregar {tok_label}")

        self._rebuild_chips(tpl)

    def _on_preset_selected(self, _idx: int):
        if self._syncing:
            return
        data = self.preset_combo.currentData()
        if data and data != "__custom__":
            self.set_template(str(data), emit_signal=True)

    def _on_reset_clicked(self):
        self.set_template(DEFAULT_FILENAME_TEMPLATE, emit_signal=True)

    def _on_text_changed(self, _text: str):
        if self._syncing:
            return
        self._refresh_ui_state()

    def _on_editing_finished(self):
        if self._syncing:
            return
        if self.is_valid():
            self.template_changed.emit(self.get_template())
