import json
import os
import re
import shutil
import subprocess
import sys
import uuid
from pathlib import Path

from PySide6.QtCore import Qt, QUrl, Signal, QRectF
from PySide6.QtGui import (
    QAction, QFont, QIcon, QPixmap, QPainter, QBrush, QPen, QColor
)
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QLabel,
    QListWidget, QListWidgetItem, QFileDialog, QMessageBox, QSplitter,
    QLineEdit, QTabWidget, QPlainTextEdit, QPushButton, QGraphicsView,
    QGraphicsScene, QGraphicsRectItem, QSlider, QProgressDialog
)
from PySide6.QtMultimedia import QMediaPlayer, QAudioOutput
from PySide6.QtMultimediaWidgets import QVideoWidget

APP_NAME = "LOQ video Pro"
VIDEO_EXTS = {".mp4", ".mkv", ".mov", ".avi", ".webm", ".m4v", ".wmv"}
AUDIO_EXTS = {".mp3", ".wav", ".flac", ".aac", ".m4a", ".ogg", ".wma"}

PIXELS_PER_SECOND = 16.0
TRACK_HEIGHT = 66
RULER_HEIGHT = 34
LEFT_MARGIN = 132
MIN_CLIP_SECONDS = 0.10


def resource_path(relative):
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return base / relative


def app_base_dir():
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def find_tool(name):
    exe = name + (".exe" if os.name == "nt" else "")
    candidates = [
        app_base_dir() / "ffmpeg" / "bin" / exe,
        resource_path(Path("ffmpeg") / "bin" / exe),
    ]
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return shutil.which(name)


def probe_duration(path):
    ffprobe = find_tool("ffprobe")
    if ffprobe:
        try:
            result = subprocess.run(
                [ffprobe, "-v", "error", "-show_entries", "format=duration",
                 "-of", "default=noprint_wrappers=1:nokey=1", path],
                capture_output=True, text=True, timeout=20
            )
            value = float(result.stdout.strip())
            if result.returncode == 0 and value > 0:
                return value
        except (ValueError, OSError, subprocess.SubprocessError):
            pass

    # Fallback for environments where ffprobe is unavailable.
    ffmpeg = find_tool("ffmpeg")
    if ffmpeg:
        try:
            result = subprocess.run(
                [ffmpeg, "-i", path], capture_output=True, text=True, timeout=15
            )
            text = result.stderr
            match = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", text)
            if match:
                hours, minutes, seconds = match.groups()
                return int(hours) * 3600 + int(minutes) * 60 + float(seconds)
        except (OSError, subprocess.SubprocessError):
            pass
    return 10.0


class TimelineClipItem(QGraphicsRectItem):
    """Selectable timeline clip with move and left/right trim handles."""
    HANDLE_WIDTH = 9

    def __init__(self, record, owner):
        self.clip_id = record["id"]
        self.path = record["path"]
        self.kind = record["kind"]
        self.track_index = int(record["track"])
        self.timeline_start = float(record["timeline_start"])
        self.source_in = float(record["source_in"])
        self.duration = float(record["duration"])
        self.media_duration = float(record.get("media_duration", self.source_in + self.duration))
        self.owner = owner
        self.drag_mode = None
        self.drag_origin_x = 0.0
        self.orig_values = None

        width = max(26.0, self.duration * PIXELS_PER_SECOND)
        super().__init__(QRectF(0, 0, width, TRACK_HEIGHT - 14))
        self.setBrush(QBrush(QColor("#285b85" if self.kind == "Видео" else "#276b58")))
        self.setPen(QPen(QColor("#83bfff"), 1.2))
        self.setFlags(
            QGraphicsRectItem.GraphicsItemFlag.ItemIsSelectable
            | QGraphicsRectItem.GraphicsItemFlag.ItemIsMovable
        )
        self.setAcceptHoverEvents(True)
        self.setZValue(5)
        self._place_from_model()

    def _place_from_model(self):
        self.setPos(
            LEFT_MARGIN + self.timeline_start * PIXELS_PER_SECOND,
            RULER_HEIGHT + self.track_index * TRACK_HEIGHT + 7
        )

    def paint(self, painter, option, widget=None):
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = self.rect()
        fill = QColor("#285b85" if self.kind == "Видео" else "#276b58")
        painter.setBrush(QBrush(fill))
        border = QColor("#ffffff") if self.isSelected() else QColor("#83bfff")
        painter.setPen(QPen(border, 2 if self.isSelected() else 1))
        painter.drawRoundedRect(rect, 5, 5)

        # Visible trim grips.
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(QColor("#a8dcff")))
        painter.drawRoundedRect(QRectF(2, 9, 3, max(12, rect.height()-18)), 1, 1)
        painter.drawRoundedRect(QRectF(rect.width()-5, 9, 3, max(12, rect.height()-18)), 1, 1)

        painter.setPen(QColor("#ffffff"))
        text_rect = rect.adjusted(13, 2, -12, -2)
        text = Path(self.path).name
        painter.drawText(
            text_rect,
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            painter.fontMetrics().elidedText(
                text, Qt.TextElideMode.ElideRight, max(5, int(text_rect.width()))
            )
        )
        painter.restore()

    def hoverMoveEvent(self, event):
        x = event.pos().x()
        if x <= self.HANDLE_WIDTH or x >= self.rect().width() - self.HANDLE_WIDTH:
            self.setCursor(Qt.CursorShape.SizeHorCursor)
        else:
            self.setCursor(Qt.CursorShape.SizeAllCursor)
        super().hoverMoveEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            x = event.pos().x()
            if x <= self.HANDLE_WIDTH:
                self.drag_mode = "left"
            elif x >= self.rect().width() - self.HANDLE_WIDTH:
                self.drag_mode = "right"
            else:
                self.drag_mode = "move"

            self.drag_origin_x = event.scenePos().x()
            self.orig_values = (
                self.timeline_start, self.source_in, self.duration,
                self.pos().x(), self.pos().y()
            )
            self.setSelected(True)
            if self.drag_mode != "move":
                self.setFlag(QGraphicsRectItem.GraphicsItemFlag.ItemIsMovable, False)
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self.drag_mode in ("left", "right") and self.orig_values:
            orig_start, orig_source, orig_duration, orig_x, orig_y = self.orig_values
            delta = (event.scenePos().x() - self.drag_origin_x) / PIXELS_PER_SECOND

            if self.drag_mode == "left":
                low = max(-orig_source, -orig_start)
                high = orig_duration - MIN_CLIP_SECONDS
                delta = min(high, max(low, delta))
                new_start = orig_start + delta
                new_source = orig_source + delta
                new_duration = orig_duration - delta
                self.timeline_start = new_start
                self.source_in = new_source
                self.duration = new_duration
                self.setPos(
                    LEFT_MARGIN + new_start * PIXELS_PER_SECOND, orig_y
                )
                self.setRect(QRectF(0, 0, new_duration * PIXELS_PER_SECOND, TRACK_HEIGHT-14))
            else:
                max_duration = max(MIN_CLIP_SECONDS, self.media_duration - orig_source)
                new_duration = min(
                    max_duration,
                    max(MIN_CLIP_SECONDS, orig_duration + delta)
                )
                self.duration = new_duration
                self.setRect(QRectF(0, 0, new_duration * PIXELS_PER_SECOND, TRACK_HEIGHT-14))
            self.update()
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        if self.drag_mode == "move":
            self.timeline_start = max(
                0.0, (self.pos().x() - LEFT_MARGIN) / PIXELS_PER_SECOND
            )
            self.track_index = self.owner.nearest_track_for_kind(
                self.kind, self.pos().y()
            )
            self._place_from_model()
        elif self.drag_mode in ("left", "right"):
            self.setFlag(QGraphicsRectItem.GraphicsItemFlag.ItemIsMovable, True)

        self.drag_mode = None
        self.orig_values = None
        self.owner.clip_item_changed(self)

    def mouseDoubleClickEvent(self, event):
        self.owner.preview_timeline_clip(self.clip_id)
        event.accept()


class TimelineView(QGraphicsView):
    playheadMoved = Signal(float)
    splitRequested = Signal()
    deleteRequested = Signal()

    def __init__(self, scene, parent=None):
        super().__init__(scene, parent)
        self.owner = parent
        self.dragging_playhead = False
        self.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.setBackgroundBrush(QColor("#0d1219"))
        self.setMinimumHeight(250)
        self.setDragMode(QGraphicsView.DragMode.RubberBandDrag)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)

    def _seconds_from_event(self, event):
        point = self.mapToScene(event.position().toPoint())
        return max(0.0, (point.x() - LEFT_MARGIN) / PIXELS_PER_SECOND)

    def mousePressEvent(self, event):
        point = self.mapToScene(event.position().toPoint())
        current_x = LEFT_MARGIN + self.owner.playhead_seconds * PIXELS_PER_SECOND
        near_playhead = abs(point.x() - current_x) <= 7
        if event.button() == Qt.MouseButton.LeftButton and (
            point.y() <= RULER_HEIGHT or near_playhead
        ):
            self.dragging_playhead = True
            self.playheadMoved.emit(self._seconds_from_event(event))
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self.dragging_playhead:
            self.playheadMoved.emit(self._seconds_from_event(event))
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self.dragging_playhead:
            self.playheadMoved.emit(self._seconds_from_event(event))
            self.dragging_playhead = False
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_S:
            self.splitRequested.emit()
            return
        if event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            self.deleteRequested.emit()
            return
        super().keyPressEvent(event)


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.resize(1500, 960)
        self.setMinimumSize(1120, 760)

        self.media_files = []
        self.media_durations = {}
        self.tracks = [
            {"kind": "Видео", "name": "Видео 1"},
            {"kind": "Аудио", "name": "Аудио 1"},
        ]
        self.clips = []
        self.playhead_seconds = 0.0
        self.project_path = None
        self.preview_clip_id = None
        self.pending_seek_ms = 0
        self.pending_autoplay = False

        self._build_ui()
        self._apply_style()
        self._build_menu()
        self._load_branding()
        self.rebuild_timeline()

    def _load_branding(self):
        icon_path = resource_path(Path("assets") / "loq_video_pro.png")
        logo_path = resource_path(Path("assets") / "loq_wordmark.png")
        if icon_path.exists():
            self.setWindowIcon(QIcon(str(icon_path)))
        if logo_path.exists():
            pixmap = QPixmap(str(logo_path))
            self.brand_image.setPixmap(
                pixmap.scaledToHeight(54, Qt.TransformationMode.SmoothTransformation)
            )

    def _build_ui(self):
        central = QWidget()
        root = QVBoxLayout(central)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(8)

        header = QHBoxLayout()
        self.brand_image = QLabel()
        self.brand_image.setFixedHeight(58)
        self.brand_image.setMinimumWidth(235)
        header.addWidget(self.brand_image)
        tagline = QLabel("Видеомонтаж и аудиостудия")
        tagline.setObjectName("tagline")
        header.addWidget(tagline)
        header.addStretch()
        self.project_name = QLineEdit("Новый проект")
        self.project_name.setMaximumWidth(240)
        header.addWidget(QLabel("Проект:"))
        header.addWidget(self.project_name)
        root.addLayout(header)

        toolbar = QHBoxLayout()
        for label, callback in [
            ("＋ Импорт", self.import_media),
            ("Извлечь аудио", self.extract_audio),
            ("Удалить из списка", self.remove_media),
            ("Сохранить проект", self.save_project),
            ("Экспорт", self.export_help),
        ]:
            button = QPushButton(label)
            button.clicked.connect(callback)
            toolbar.addWidget(button)
        toolbar.addStretch()
        self.status = QLabel("Готово к работе")
        self.status.setObjectName("status")
        toolbar.addWidget(self.status)
        root.addLayout(toolbar)

        main_split = QSplitter(Qt.Orientation.Horizontal)

        media_panel = QWidget()
        media_layout = QVBoxLayout(media_panel)
        media_layout.setContentsMargins(0, 0, 0, 0)
        media_title = QLabel("МЕДИАФАЙЛЫ")
        media_title.setObjectName("sectionTitle")
        media_layout.addWidget(media_title)
        self.media_list = QListWidget()
        self.media_list.itemDoubleClicked.connect(self.preview_selected)
        self.media_list.currentItemChanged.connect(self.update_media_info)
        media_layout.addWidget(self.media_list)
        hint = QLabel("Дважды щёлкни по файлу для предпросмотра.")
        hint.setWordWrap(True)
        hint.setObjectName("hint")
        media_layout.addWidget(hint)
        main_split.addWidget(media_panel)

        preview_panel = QWidget()
        preview_layout = QVBoxLayout(preview_panel)
        preview_layout.setContentsMargins(0, 0, 0, 0)
        preview_title = QLabel("ПРЕДПРОСМОТР")
        preview_title.setObjectName("sectionTitle")
        preview_layout.addWidget(preview_title)
        self.video_widget = QVideoWidget()
        self.video_widget.setMinimumSize(420, 250)
        self.video_widget.setStyleSheet("background:#05070a;")
        preview_layout.addWidget(self.video_widget, 1)
        playback = QHBoxLayout()
        self.play_btn = QPushButton("▶ Воспроизвести")
        self.play_btn.clicked.connect(self.toggle_play)
        self.stop_btn = QPushButton("■ Стоп")
        self.stop_btn.clicked.connect(self.stop_playback)
        playback.addWidget(self.play_btn)
        playback.addWidget(self.stop_btn)
        playback.addStretch()
        preview_layout.addLayout(playback)

        self.player = QMediaPlayer(self)
        self.audio_output = QAudioOutput(self)
        self.player.setAudioOutput(self.audio_output)
        self.player.setVideoOutput(self.video_widget)
        self.player.errorOccurred.connect(self.player_error)
        self.player.mediaStatusChanged.connect(self.media_status_changed)
        self.player.positionChanged.connect(self.player_position_changed)
        main_split.addWidget(preview_panel)

        inspector = QWidget()
        insp_layout = QVBoxLayout(inspector)
        insp_layout.setContentsMargins(0, 0, 0, 0)
        insp_title = QLabel("ИНСПЕКТОР")
        insp_title.setObjectName("sectionTitle")
        insp_layout.addWidget(insp_title)
        self.info = QPlainTextEdit()
        self.info.setReadOnly(True)
        self.info.setPlainText(
            "Выбери файл или клип.\n\n"
            "Подсказки:\n"
            "• Перетащи клип мышью, чтобы переместить его.\n"
            "• Потяни за левый или правый край клипа, чтобы обрезать.\n"
            "• Поставь красный курсор внутрь клипа и нажми S, чтобы разделить.\n"
            "• Нажми Delete, чтобы удалить выбранный клип."
        )
        insp_layout.addWidget(self.info)
        main_split.addWidget(inspector)
        main_split.setSizes([270, 760, 320])
        root.addWidget(main_split, 3)

        lower = QTabWidget()
        timeline_tab = QWidget()
        tl_layout = QVBoxLayout(timeline_tab)
        tl_head = QHBoxLayout()
        tl_head.addWidget(QLabel("ТАЙМЛАЙН"))
        tl_head.addStretch()

        self.add_video_track_btn = QPushButton("+ Видеодорожка")
        self.add_video_track_btn.clicked.connect(lambda: self.add_track("Видео"))
        self.add_audio_track_btn = QPushButton("+ Аудиодорожка")
        self.add_audio_track_btn.clicked.connect(lambda: self.add_track("Аудио"))
        self.split_btn = QPushButton("✂ Разрезать (S)")
        self.split_btn.clicked.connect(self.split_selected_clip)
        self.delete_clip_btn = QPushButton("Удалить клип")
        self.delete_clip_btn.clicked.connect(self.remove_timeline_item)
        tl_head.addWidget(self.add_video_track_btn)
        tl_head.addWidget(self.add_audio_track_btn)
        tl_head.addWidget(self.split_btn)
        tl_head.addWidget(self.delete_clip_btn)
        tl_layout.addLayout(tl_head)

        self.timeline_scene = QGraphicsScene(self)
        self.timeline_view = TimelineView(self.timeline_scene, self)
        self.timeline_view.playheadMoved.connect(self.set_playhead)
        self.timeline_view.splitRequested.connect(self.split_selected_clip)
        self.timeline_view.deleteRequested.connect(self.remove_timeline_item)
        self.timeline_scene.selectionChanged.connect(self.timeline_selection_changed)
        tl_layout.addWidget(self.timeline_view, 1)

        tl_controls = QHBoxLayout()
        self.add_to_timeline_btn = QPushButton("Добавить выбранный файл на таймлайн")
        self.add_to_timeline_btn.clicked.connect(self.add_selected_to_timeline)
        tl_controls.addWidget(self.add_to_timeline_btn)
        tl_controls.addWidget(QLabel("Масштаб:"))
        self.zoom_slider = QSlider(Qt.Orientation.Horizontal)
        self.zoom_slider.setRange(6, 36)
        self.zoom_slider.setValue(int(PIXELS_PER_SECOND))
        self.zoom_slider.setMaximumWidth(180)
        self.zoom_slider.valueChanged.connect(self.change_timeline_zoom)
        tl_controls.addWidget(self.zoom_slider)
        self.time_label = QLabel("Курсор: 00:00.00")
        tl_controls.addWidget(self.time_label)
        tl_controls.addStretch()
        tl_layout.addLayout(tl_controls)
        lower.addTab(timeline_tab, "Монтаж")

        audio_tab = QWidget()
        audio_layout = QVBoxLayout(audio_tab)
        audio_layout.addWidget(QLabel("АУДИОСТУДИЯ"))
        audio_layout.addWidget(QLabel(
            "Импорт и извлечение аудио работают. Следующий этап — "
            "волновая форма, монтаж аудиоклипов, громкость и эффекты."
        ))
        extract_btn = QPushButton("Извлечь аудио из выбранного видео")
        extract_btn.clicked.connect(self.extract_audio)
        audio_layout.addWidget(extract_btn)
        self.audio_log = QPlainTextEdit()
        self.audio_log.setReadOnly(True)
        self.audio_log.setPlaceholderText("История операций с аудио.")
        audio_layout.addWidget(self.audio_log, 1)
        lower.addTab(audio_tab, "Аудиостудия")

        root.addWidget(lower, 2)
        self.setCentralWidget(central)

    def _build_menu(self):
        file_menu = self.menuBar().addMenu("Файл")
        new_action = QAction("Новый проект", self)
        new_action.triggered.connect(self.new_project)
        file_menu.addAction(new_action)
        open_action = QAction("Открыть проект…", self)
        open_action.triggered.connect(self.open_project)
        file_menu.addAction(open_action)
        save_action = QAction("Сохранить проект", self)
        save_action.triggered.connect(self.save_project)
        file_menu.addAction(save_action)
        file_menu.addSeparator()
        import_action = QAction("Импортировать медиа…", self)
        import_action.triggered.connect(self.import_media)
        file_menu.addAction(import_action)
        file_menu.addSeparator()
        exit_action = QAction("Выход", self)
        exit_action.triggered.connect(self.close)
        file_menu.addAction(exit_action)

        help_menu = self.menuBar().addMenu("Справка")
        about_action = QAction("О программе", self)
        about_action.triggered.connect(self.about)
        help_menu.addAction(about_action)

    def _apply_style(self):
        self.setStyleSheet("""
            QMainWindow, QWidget {
                background: #151a22; color: #e8edf5; font-size: 13px;
            }
            QMenuBar { background: #10151d; color: #e8edf5; padding: 5px; }
            QMenuBar::item:selected, QMenu::item:selected { background: #26384d; }
            QMenu { background: #1b2430; color: #e8edf5; border: 1px solid #344255; }
            QPushButton {
                background: #26384d; border: 1px solid #3b506a;
                border-radius: 6px; padding: 8px 12px; color: #f4f7fb;
            }
            QPushButton:hover { background: #315174; }
            QListWidget, QPlainTextEdit, QLineEdit {
                background: #0f141b; border: 1px solid #303b49;
                border-radius: 5px; padding: 5px;
                selection-background-color: #28517a;
            }
            QTabWidget::pane { border: 1px solid #303b49; }
            QTabBar::tab {
                background: #202b39; padding: 9px 18px; margin-right: 3px;
            }
            QTabBar::tab:selected { background: #315174; }
            QSplitter::handle { background: #303b49; }
            QLabel#tagline, QLabel#hint, QLabel#status {
                color: #9eacbd; font-size: 11px;
            }
            QLabel#sectionTitle {
                color: #8ebdf0; font-weight: 700; letter-spacing: 1px;
            }
            QGraphicsView { border: 1px solid #303b49; border-radius: 5px; }
        """)

    def add_media_to_list(self, path):
        if path in self.media_files:
            return
        self.media_files.append(path)
        item = QListWidgetItem(
            f"{Path(path).name}   [{Path(path).suffix.lower().lstrip('.')}]"
        )
        item.setData(Qt.ItemDataRole.UserRole, path)
        self.media_list.addItem(item)

    def import_media(self):
        paths, _ = QFileDialog.getOpenFileNames(
            self, "Импортировать медиа", "",
            "Медиафайлы (*.mp4 *.mkv *.mov *.avi *.webm *.m4v *.wmv "
            "*.mp3 *.wav *.flac *.aac *.m4a *.ogg *.wma);;Все файлы (*.*)"
        )
        added = 0
        for path in paths:
            if path not in self.media_files:
                self.add_media_to_list(path)
                self.media_durations[path] = probe_duration(path)
                added += 1
        self.status.setText(f"Импортировано файлов: {added}")

    def selected_media_path(self):
        item = self.media_list.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def update_media_info(self, current=None, previous=None):
        if not current:
            return
        path = current.data(Qt.ItemDataRole.UserRole)
        if not path or not os.path.isfile(path):
            return
        ext = Path(path).suffix.lower()
        kind = "Видео" if ext in VIDEO_EXTS else "Аудио" if ext in AUDIO_EXTS else "Медиа"
        duration = self.media_durations.get(path) or probe_duration(path)
        self.media_durations[path] = duration
        self.info.setPlainText(
            f"Имя: {Path(path).name}\nПуть: {path}\nТип: {kind}\n"
            f"Размер: {os.path.getsize(path)/(1024*1024):.2f} МБ\n"
            f"Длительность: {self.format_time(duration)}\n\n"
            "Файл можно добавить на подходящую дорожку таймлайна."
        )

    def preview_selected(self, item=None):
        path = self.selected_media_path()
        if not path:
            return
        self.preview_clip_id = None
        self.pending_seek_ms = 0
        self.pending_autoplay = True
        self.player.setSource(QUrl.fromLocalFile(path))
        self.status.setText(f"Предпросмотр: {Path(path).name}")

    def preview_timeline_clip(self, clip_id):
        clip = self.find_clip(clip_id)
        if not clip:
            return
        self.preview_clip_id = clip_id
        self.pending_seek_ms = int(clip["source_in"] * 1000)
        self.pending_autoplay = True
        self.player.setSource(QUrl.fromLocalFile(clip["path"]))
        self.status.setText("Предпросмотр клипа с его точки входа.")

    def media_status_changed(self, status):
        if status in (
            QMediaPlayer.MediaStatus.LoadedMedia,
            QMediaPlayer.MediaStatus.BufferedMedia,
        ) and self.pending_autoplay:
            self.player.setPosition(self.pending_seek_ms)
            self.player.play()
            self.pending_autoplay = False
            self.play_btn.setText("❚❚ Пауза")

    def player_position_changed(self, milliseconds):
        if not self.preview_clip_id:
            return
        clip = self.find_clip(self.preview_clip_id)
        if not clip:
            return
        elapsed = milliseconds / 1000.0 - clip["source_in"]
        if elapsed < 0:
            return
        self.set_playhead(clip["timeline_start"] + elapsed)
        if elapsed >= clip["duration"]:
            self.player.pause()
            self.play_btn.setText("▶ Воспроизвести")

    def toggle_play(self):
        if self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.player.pause()
            self.play_btn.setText("▶ Воспроизвести")
        else:
            if self.player.source().isEmpty() and self.selected_media_path():
                self.preview_selected()
            else:
                self.player.play()
            self.play_btn.setText("❚❚ Пауза")

    def stop_playback(self):
        self.player.stop()
        self.play_btn.setText("▶ Воспроизвести")

    def player_error(self, error, message):
        if message:
            self.status.setText(f"Ошибка воспроизведения: {message}")

    def add_track(self, kind):
        count = sum(1 for track in self.tracks if track["kind"] == kind)
        name = f"{kind} {count + 1}"
        self.tracks.append({"kind": kind, "name": name})
        self.rebuild_timeline()
        self.status.setText(f"Добавлена дорожка: {name}")

    def add_selected_to_timeline(self):
        path = self.selected_media_path()
        if not path:
            QMessageBox.information(self, APP_NAME, "Сначала выбери файл в медиатеке.")
            return
        kind = "Видео" if Path(path).suffix.lower() in VIDEO_EXTS else "Аудио"
        track_index = next(
            (i for i, track in enumerate(self.tracks) if track["kind"] == kind),
            None
        )
        if track_index is None:
            self.add_track(kind)
            track_index = next(
                i for i, track in enumerate(self.tracks) if track["kind"] == kind
            )
        duration = self.media_durations.get(path)
        if duration is None:
            duration = probe_duration(path)
            self.media_durations[path] = duration
        duration = max(MIN_CLIP_SECONDS, float(duration))
        clip = {
            "id": uuid.uuid4().hex,
            "path": path,
            "kind": kind,
            "track": track_index,
            "timeline_start": self.playhead_seconds,
            "source_in": 0.0,
            "duration": duration,
            "media_duration": duration,
        }
        self.clips.append(clip)
        self.rebuild_timeline(select_id=clip["id"])
        self.status.setText(
            f"Добавлен клип: {self.format_time(duration)}. "
            "Теперь можно перемещать и обрезать его края."
        )

    def find_clip(self, clip_id):
        return next((clip for clip in self.clips if clip["id"] == clip_id), None)

    def nearest_track_for_kind(self, kind, y):
        eligible = [
            i for i, track in enumerate(self.tracks) if track["kind"] == kind
        ]
        if not eligible:
            return 0
        approx = round((y - RULER_HEIGHT - 7) / TRACK_HEIGHT)
        return min(eligible, key=lambda i: abs(i - approx))

    def rebuild_timeline(self, select_id=None):
        if select_id is None:
            selected = self.selected_clip_item()
            if selected:
                select_id = selected.clip_id

        self.timeline_scene.clear()
        self.clip_items = {}

        max_seconds = max(
            60.0,
            max(
                (clip["timeline_start"] + clip["duration"] + 6 for clip in self.clips),
                default=60.0
            )
        )
        scene_width = LEFT_MARGIN + max_seconds * PIXELS_PER_SECOND
        scene_height = RULER_HEIGHT + len(self.tracks) * TRACK_HEIGHT + 24
        self.timeline_scene.setSceneRect(0, 0, scene_width, scene_height)

        for sec in range(0, int(max_seconds) + 1, 5):
            x = LEFT_MARGIN + sec * PIXELS_PER_SECOND
            self.timeline_scene.addLine(
                x, RULER_HEIGHT, x, scene_height, QPen(QColor("#263545"), 1)
            )
            label = self.timeline_scene.addText(f"{sec//60:02d}:{sec%60:02d}")
            label.setDefaultTextColor(QColor("#a8b6c7"))
            label.setPos(x + 2, 3)

        for index, track in enumerate(self.tracks):
            y = RULER_HEIGHT + index * TRACK_HEIGHT
            self.timeline_scene.addRect(
                0, y, scene_width, TRACK_HEIGHT,
                QPen(QColor("#273444"), 1),
                QBrush(QColor("#141c26" if index % 2 == 0 else "#101720"))
            )
            label = self.timeline_scene.addText(track["name"])
            label.setDefaultTextColor(QColor("#c5d3e3"))
            label.setPos(8, y + 19)

        for clip in self.clips:
            clip["track"] = min(max(0, clip["track"]), len(self.tracks)-1)
            item = TimelineClipItem(clip, self)
            self.timeline_scene.addItem(item)
            self.clip_items[clip["id"]] = item

        self.playhead_line = self.timeline_scene.addLine(
            LEFT_MARGIN + self.playhead_seconds * PIXELS_PER_SECOND,
            0,
            LEFT_MARGIN + self.playhead_seconds * PIXELS_PER_SECOND,
            scene_height,
            QPen(QColor("#ff6666"), 2)
        )
        self.playhead_line.setZValue(10)

        if select_id and select_id in self.clip_items:
            self.clip_items[select_id].setSelected(True)
        self.time_label.setText(f"Курсор: {self.format_time(self.playhead_seconds)}")
        self.timeline_selection_changed()

    def set_playhead(self, seconds):
        self.playhead_seconds = max(0.0, float(seconds))
        if hasattr(self, "playhead_line") and self.playhead_line:
            x = LEFT_MARGIN + self.playhead_seconds * PIXELS_PER_SECOND
            line = self.playhead_line.line()
            self.playhead_line.setLine(x, 0, x, self.timeline_scene.sceneRect().height())
        if hasattr(self, "time_label"):
            self.time_label.setText(
                f"Курсор: {self.format_time(self.playhead_seconds)}"
            )

    @staticmethod
    def format_time(seconds):
        minutes = int(seconds // 60)
        remainder = seconds - minutes * 60
        return f"{minutes:02d}:{remainder:05.2f}"

    def change_timeline_zoom(self, value):
        global PIXELS_PER_SECOND
        selected = self.selected_clip_item()
        selected_id = selected.clip_id if selected else None
        PIXELS_PER_SECOND = float(value)
        self.rebuild_timeline(select_id=selected_id)

    def selected_clip_item(self):
        if not hasattr(self, "timeline_scene"):
            return None
        for item in self.timeline_scene.selectedItems():
            if isinstance(item, TimelineClipItem):
                return item
        return None

    def timeline_selection_changed(self):
        item = self.selected_clip_item()
        if not item:
            return
        clip = self.find_clip(item.clip_id)
        if not clip:
            return
        self.info.setPlainText(
            f"Клип: {Path(clip['path']).name}\n"
            f"Тип: {clip['kind']}\n"
            f"Дорожка: {self.tracks[clip['track']]['name']}\n"
            f"Позиция на таймлайне: {self.format_time(clip['timeline_start'])}\n"
            f"Начало исходника: {self.format_time(clip['source_in'])}\n"
            f"Длительность фрагмента: {self.format_time(clip['duration'])}\n\n"
            "Перемещение: потяни за середину блока.\n"
            "Обрезка: потяни за левый или правый край.\n"
            "Разрезание: поставь красный курсор внутрь и нажми S."
        )

    def clip_item_changed(self, item):
        clip = self.find_clip(item.clip_id)
        if not clip:
            return
        clip["timeline_start"] = max(0.0, float(item.timeline_start))
        clip["source_in"] = max(0.0, float(item.source_in))
        clip["duration"] = max(MIN_CLIP_SECONDS, float(item.duration))
        clip["track"] = int(item.track_index)
        self.status.setText(
            f"Клип изменён: позиция {self.format_time(clip['timeline_start'])}, "
            f"длина {self.format_time(clip['duration'])}."
        )
        self.timeline_selection_changed()

    def split_selected_clip(self):
        item = self.selected_clip_item()
        if not item:
            QMessageBox.information(
                self, APP_NAME, "Сначала щёлкни по клипу, чтобы выделить его."
            )
            return
        clip = self.find_clip(item.clip_id)
        if not clip:
            return
        offset = self.playhead_seconds - clip["timeline_start"]
        if offset < MIN_CLIP_SECONDS or offset > clip["duration"] - MIN_CLIP_SECONDS:
            QMessageBox.information(
                self, APP_NAME,
                "Красный курсор должен находиться внутри выделенного клипа, "
                "не ближе 0,1 секунды к его краям."
            )
            return

        second = {
            "id": uuid.uuid4().hex,
            "path": clip["path"],
            "kind": clip["kind"],
            "track": clip["track"],
            "timeline_start": self.playhead_seconds,
            "source_in": clip["source_in"] + offset,
            "duration": clip["duration"] - offset,
            "media_duration": clip["media_duration"],
        }
        clip["duration"] = offset
        self.clips.append(second)
        self.rebuild_timeline(select_id=second["id"])
        self.status.setText(
            f"Разрезано в {self.format_time(self.playhead_seconds)}. "
            "Получилось два независимых клипа на таймлайне."
        )

    def remove_timeline_item(self):
        item = self.selected_clip_item()
        if not item:
            QMessageBox.information(
                self, APP_NAME, "Сначала выдели клип на таймлайне."
            )
            return
        clip_id = item.clip_id
        self.clips = [clip for clip in self.clips if clip["id"] != clip_id]
        self.rebuild_timeline()
        self.status.setText("Клип удалён с таймлайна. Исходный файл не затронут.")

    def remove_media(self):
        row = self.media_list.currentRow()
        if row < 0:
            return
        item = self.media_list.takeItem(row)
        path = item.data(Qt.ItemDataRole.UserRole)
        if path in self.media_files:
            self.media_files.remove(path)
        self.status.setText("Файл убран из медиатеки; клипы на таймлайне не изменены.")

    def new_project(self):
        if self.clips and QMessageBox.question(
            self, APP_NAME, "Создать новый проект? Несохранённые изменения будут потеряны."
        ) != QMessageBox.StandardButton.Yes:
            return
        self.clips.clear()
        self.tracks = [
            {"kind": "Видео", "name": "Видео 1"},
            {"kind": "Аудио", "name": "Аудио 1"},
        ]
        self.project_path = None
        self.project_name.setText("Новый проект")
        self.playhead_seconds = 0.0
        self.rebuild_timeline()
        self.status.setText("Создан новый проект.")

    def save_project(self):
        if not self.project_path:
            path, _ = QFileDialog.getSaveFileName(
                self, "Сохранить проект", self.project_name.text() + ".loqproj",
                "Проект LOQ video Pro (*.loqproj)"
            )
            if not path:
                return
            if not path.lower().endswith(".loqproj"):
                path += ".loqproj"
            self.project_path = path

        data = {
            "format": "LOQ_VIDEO_PRO_PROJECT",
            "version": 1,
            "project_name": self.project_name.text(),
            "tracks": self.tracks,
            "playhead_seconds": self.playhead_seconds,
            "clips": [
                {key: value for key, value in clip.items() if not key.startswith("_")}
                for clip in self.clips
            ],
        }
        try:
            Path(self.project_path).write_text(
                json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            self.status.setText(f"Проект сохранён: {self.project_path}")
        except OSError as exc:
            QMessageBox.critical(self, APP_NAME, f"Не удалось сохранить проект:\n{exc}")

    def open_project(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Открыть проект", "", "Проект LOQ video Pro (*.loqproj)"
        )
        if not path:
            return
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
            if data.get("format") != "LOQ_VIDEO_PRO_PROJECT":
                raise ValueError("Это не файл проекта LOQ video Pro.")
            tracks = data.get("tracks", [])
            clips = data.get("clips", [])
            if not tracks:
                raise ValueError("В проекте отсутствуют дорожки.")
            for clip in clips:
                for required in (
                    "id", "path", "kind", "track", "timeline_start",
                    "source_in", "duration", "media_duration"
                ):
                    if required not in clip:
                        raise ValueError(f"В клипе отсутствует поле: {required}")
            self.tracks = tracks
            self.clips = clips
            self.playhead_seconds = float(data.get("playhead_seconds", 0.0))
            self.project_name.setText(data.get("project_name", "Проект"))
            self.project_path = path

            self.media_files.clear()
            self.media_list.clear()
            self.media_durations.clear()
            for clip in self.clips:
                media_path = clip["path"]
                if media_path not in self.media_files:
                    self.add_media_to_list(media_path)
                    if Path(media_path).is_file():
                        self.media_durations[media_path] = clip.get("media_duration", 10.0)

            missing = [c["path"] for c in self.clips if not Path(c["path"]).is_file()]
            self.rebuild_timeline()
            self.status.setText(
                "Проект открыт." if not missing
                else f"Проект открыт, но не найдено файлов: {len(missing)}."
            )
            if missing:
                QMessageBox.warning(
                    self, APP_NAME,
                    "Некоторые исходные медиафайлы не найдены. "
                    "Перемести их на прежние пути или повторно импортируй."
                )
        except (OSError, ValueError, json.JSONDecodeError, TypeError) as exc:
            QMessageBox.critical(self, APP_NAME, f"Не удалось открыть проект:\n{exc}")

    def extract_audio(self):
        path = self.selected_media_path()
        if not path:
            QMessageBox.information(self, APP_NAME, "Сначала выбери видеофайл в медиатеке.")
            return
        if Path(path).suffix.lower() not in VIDEO_EXTS:
            QMessageBox.information(self, APP_NAME, "Выбранный файл не распознан как видео.")
            return
        ffmpeg = find_tool("ffmpeg")
        if not ffmpeg:
            QMessageBox.warning(
                self, "Не найден FFmpeg",
                "В комплекте не найден FFmpeg. Проверь папку ffmpeg рядом с программой."
            )
            return

        out_path, _ = QFileDialog.getSaveFileName(
            self, "Сохранить извлечённое аудио",
            str(Path(path).with_suffix(".wav")),
            "WAV (*.wav);;MP3 (*.mp3);;FLAC (*.flac);;AAC (*.m4a)"
        )
        if not out_path:
            return
        ext = Path(out_path).suffix.lower()
        if not ext:
            out_path += ".wav"
            ext = ".wav"
        if ext == ".mp3":
            codec = ["-c:a", "libmp3lame", "-q:a", "2"]
        elif ext == ".flac":
            codec = ["-c:a", "flac"]
        elif ext == ".m4a":
            codec = ["-c:a", "aac", "-b:a", "192k"]
        else:
            codec = ["-c:a", "pcm_s16le"]
            if ext != ".wav":
                out_path += ".wav"

        self.status.setText("Извлечение аудио…")
        QApplication.processEvents()
        try:
            result = subprocess.run(
                [ffmpeg, "-y", "-i", path, "-vn"] + codec + [out_path],
                capture_output=True, text=True, timeout=600
            )
            if result.returncode != 0:
                raise RuntimeError(result.stderr[-2000:])
            self.audio_log.appendPlainText(f"Извлечено: {out_path}")
            self.add_media_to_list(out_path)
            self.media_durations[out_path] = probe_duration(out_path)
            self.status.setText("Аудио успешно извлечено.")
            QMessageBox.information(self, APP_NAME, f"Аудио сохранено:\n{out_path}")
        except Exception as exc:
            self.status.setText("Не удалось извлечь аудио.")
            QMessageBox.critical(self, APP_NAME, f"Ошибка FFmpeg:\n{exc}")

    def export_help(self):
        QMessageBox.information(
            self, "Экспорт",
            "Экспорт многодорожечного проекта пока не готов. "
            "В этой версии проверяются операции таймлайна и сохранение проекта. "
            "Рендерер добавим после проверки монтажа."
        )

    def about(self):
        QMessageBox.about(
            self, APP_NAME,
            "LOQ video Pro\nПрототип монтажной системы.\n"
            "Доступны перемещение, обрезка краёв, разрезание, удаление и проекты."
        )


def main():
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setFont(QFont("Segoe UI", 10))
    icon_path = resource_path(Path("assets") / "loq_video_pro.png")
    if icon_path.exists():
        app.setWindowIcon(QIcon(str(icon_path)))
    window = MainWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
