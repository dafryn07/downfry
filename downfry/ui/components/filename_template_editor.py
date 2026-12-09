import re
from typing import List
from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import (
    BodyLabel,
    CaptionLabel,
    CardWidget,
    ComboBox,
    FluentIcon as FIF,
    LineEdit,
    PushButton,
    SubtitleLabel,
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


class FilenameTemplateEditor(CardWidget):
    """Editor híbrido (presets, chips ordenables, paleta y texto) para formato de nombres."""

    template_changed = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._syncing = False
        self._init_ui()
        saved = config_manager.get("filename_template", DEFAULT_FILENAME_TEMPLATE)
        self.set_template(saved, emit_signal=False)

    def _init_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(10)

        title = SubtitleLabel("Formato de nombres de archivo", self)
        desc = CaptionLabel(
            "Personaliza los datos y el orden en el nombre de tus descargas. Los campos vacíos (ej. códec de video en audio) se limpian automáticamente.",
            self,
        )
        desc.setWordWrap(True)
        desc.setStyleSheet("color: #888888;")
        layout.addWidget(title)
        layout.addWidget(desc)

        # Fila 1: Presets y Restablecer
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

        # Fila 2: Orden actual de tokens (chips con mover izquierda/derecha/quitar)
        order_lbl = CaptionLabel("Orden actual en la plantilla (usa ◀ / ▶ para reordenar o × para quitar):", self)
        order_lbl.setStyleSheet("color: #888888;")
        layout.addWidget(order_lbl)

        self.chips_scroll = QScrollArea(self)
        self.chips_scroll.setWidgetResizable(True)
        self.chips_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.chips_scroll.setFixedHeight(44)
        self.chips_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.chips_scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")

        self.chips_container = QWidget(self.chips_scroll)
        self.chips_container.setStyleSheet("background: transparent;")
        self.chips_layout = QHBoxLayout(self.chips_container)
        self.chips_layout.setContentsMargins(0, 2, 0, 2)
        self.chips_layout.setSpacing(6)
        self.chips_scroll.setWidget(self.chips_container)
        layout.addWidget(self.chips_scroll)

        # Fila 3: Paleta de tokens por categoría para añadir
        palette_lbl = CaptionLabel("Agregar variables:", self)
        palette_lbl.setStyleSheet("color: #888888;")
        layout.addWidget(palette_lbl)

        for cat_key, cat_title in (("basic", "Básicos:"), ("time", "Tiempo:"), ("tech", "Técnicos:")):
            row = QHBoxLayout()
            row.setSpacing(6)
            lbl = CaptionLabel(cat_title, self)
            lbl.setFixedWidth(64)
            lbl.setStyleSheet("color: #888888; font-weight: bold;")
            row.addWidget(lbl)
            for tok in [t for t in AVAILABLE_TOKENS if t["category"] == cat_key]:
                btn = PushButton(f"+ {tok['label']}", self)
                btn.setToolTip(f"Inserta {{{tok['key']}}} (ej. {tok['example']})")
                btn.setFixedHeight(28)
                btn.clicked.connect(lambda _chk=False, k=tok["key"]: self.insert_token(k))
                row.addWidget(btn)
            row.addStretch()
            layout.addLayout(row)

        # Fila 4: Campo editable directo + validación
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

        # Fila 5: Vista previa en vivo
        preview_card = CardWidget(self)
        pv_layout = QVBoxLayout(preview_card)
        pv_layout.setContentsMargins(12, 8, 12, 8)
        pv_layout.setSpacing(4)

        pv_title = CaptionLabel("Vista previa en vivo:", preview_card)
        pv_title.setStyleSheet("color: #0078D4; font-weight: bold;")
        self.video_preview_label = CaptionLabel("", preview_card)
        self.video_preview_label.setWordWrap(True)
        self.audio_preview_label = CaptionLabel("", preview_card)
        self.audio_preview_label.setWordWrap(True)
        self.audio_preview_label.setStyleSheet("color: #888888;")

        pv_layout.addWidget(pv_title)
        pv_layout.addWidget(self.video_preview_label)
        pv_layout.addWidget(self.audio_preview_label)
        layout.addWidget(preview_card)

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

    def move_token(self, index: int, delta: int):
        tpl = self.template_input.text()
        matches: List[re.Match[str]] = [
            m for m in _TOKEN_SPAN_RE.finditer(tpl) if m.group(1) in VALID_TOKEN_KEYS
        ]
        target = index + delta
        if index < 0 or target < 0 or index >= len(matches) or target >= len(matches):
            return

        m_a = matches[index]
        m_b = matches[target]
        lo, hi = (m_a, m_b) if m_a.start() < m_b.start() else (m_b, m_a)
        new_tpl = (
            tpl[: lo.start()]
            + hi.group(0)
            + tpl[lo.end() : hi.start()]
            + lo.group(0)
            + tpl[hi.end() :]
        )
        self.set_template(new_tpl, emit_signal=True)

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
        while self.chips_layout.count():
            item = self.chips_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        tokens = extract_template_tokens(tpl)
        if not tokens:
            empty_lbl = CaptionLabel("Sin variables válidas", self.chips_container)
            empty_lbl.setStyleSheet("color: #888888;")
            self.chips_layout.addWidget(empty_lbl)
            self.chips_layout.addStretch()
            return

        total = len(tokens)
        for idx, tok in enumerate(tokens):
            pill = QFrame(self.chips_container)
            pill.setStyleSheet(
                "QFrame { border: 1px solid rgba(128,128,128,0.35); border-radius: 6px; padding: 1px 4px; }"
            )
            p_layout = QHBoxLayout(pill)
            p_layout.setContentsMargins(6, 2, 4, 2)
            p_layout.setSpacing(2)

            lbl = CaptionLabel(TOKEN_LABELS.get(tok, tok), pill)
            lbl.setStyleSheet("border: none; font-weight: bold;")
            p_layout.addWidget(lbl)

            left_btn = PushButton("◀", pill)
            left_btn.setFixedSize(22, 22)
            left_btn.setEnabled(idx > 0)
            left_btn.setToolTip("Mover a la izquierda")
            left_btn.clicked.connect(lambda _c=False, i=idx: self.move_token(i, -1))
            p_layout.addWidget(left_btn)

            right_btn = PushButton("▶", pill)
            right_btn.setFixedSize(22, 22)
            right_btn.setEnabled(idx < total - 1)
            right_btn.setToolTip("Mover a la derecha")
            right_btn.clicked.connect(lambda _c=False, i=idx: self.move_token(i, 1))
            p_layout.addWidget(right_btn)

            del_btn = PushButton("×", pill)
            del_btn.setFixedSize(22, 22)
            del_btn.setToolTip("Quitar variable")
            del_btn.clicked.connect(lambda _c=False, i=idx: self.remove_token(i))
            p_layout.addWidget(del_btn)

            self.chips_layout.addWidget(pill)

        self.chips_layout.addStretch()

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
