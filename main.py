import os
import sys
import shutil
import subprocess
from pathlib import Path

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QAction, QFont, QPainter, QBrush, QPen, QColor
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QLabel,
    QListWidget, QListWidgetItem, QFileDialog, QMessageBox, QSplitter,
    QLineEdit, QTabWidget, QPlainTextEdit, QPushButton, QGraphicsView,
    QGraphicsScene, QGraphicsRectItem, QGraphicsTextItem, QSlider
)
from PySide6.QtMultimedia import QMediaPlayer, QAudioOutput
from PySide6.QtMultimediaWidgets import QVideoWidget

APP_NAME = "LOQ video Pro"
VIDEO_EXTS = {".mp4", ".mkv", ".mov", ".avi", ".webm", ".m4v", ".wmv"}
AUDIO_EXTS = {".mp3", ".wav", ".flac", ".aac", ".m4a", ".ogg", ".wma"}

PIXELS_PER_SECOND = 14.0
TRACK_HEIGHT = 58
RULER_HEIGHT = 30
LEFT_MARGIN = 120


def app_base_dir():
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def find_ffmpeg():
    candidates = [
        app_base_dir() / "ffmpeg" / "bin" / "ffmpeg.exe",
        Path(getattr(sys, "_MEIPASS", app_base_dir())) / "ffmpeg" / "bin" / "ffmpeg.exe",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return shutil.which("ffmpeg")


class TimelineClip(QGraphicsRectItem):
    def __init__(self, path, kind, track_index, start, duration, owner):
        self.path = path
        self.kind = kind
        self.track_index = track_index
        self.start = float(start)
        self.duration = float(duration)
        self.owner = owner

        super().__init__(0, 0, max(40, self.duration * PIXELS_PER_SECOND), TRACK_HEIGHT - 12)
        fill = QColor("#285b85") if kind == "Видео" else QColor("#276b58")
        self.setBrush(QBrush(fill))
        self.setPen(QPen(QColor("#83bfff"), 1))
        self.setFlags(
            QGraphicsRectItem.GraphicsItemFlag.ItemIsSelectable
            | QGraphicsRectItem.GraphicsItemFlag.ItemIsMovable
        )
        self.setPos(
            LEFT_MARGIN + self.start * PIXELS_PER_SECOND,
            RULER_HEIGHT + track_index * TRACK_HEIGHT + 6,
        )
        self.setZValue(4)

        label = QGraphicsTextItem(Path(path).name, self)
        label.setDefaultTextColor(QColor("#ffffff"))
        label.setPos(5, 4)
        label.setTextWidth(max(35, self.duration * PIXELS_PER_SECOND - 10))

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        self.start = max(0.0, round((self.pos().x() - LEFT_MARGIN) / PIXELS_PER_SECOND, 2))
        max_track = max(0, len(self.owner.tracks) - 1)
        self.track_index = min(
            max(0, round((self.pos().y() - RULER_HEIGHT) / TRACK_HEIGHT)),
            max_track,
        )
        self.setPos(
            LEFT_MARGIN + self.start * PIXELS_PER_SECOND,
            RULER_HEIGHT + self.track_index * TRACK_HEIGHT + 6,
        )
        self.owner.sync_clip_item(self)


class TimelineView(QGraphicsView):
    rulerClicked = Signal(float)

    def __init__(self, scene, parent=None):
        super().__init__(scene, parent)
        self.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.setBackgroundBrush(QColor("#0d1219"))
        self.setMinimumHeight(230)
        self.setDragMode(QGraphicsView.DragMode.RubberBandDrag)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            point = self.mapToScene(event.position().toPoint())
            if point.y() <= RULER_HEIGHT:
                self.rulerClicked.emit(
                    max(0.0, (point.x() - LEFT_MARGIN) / PIXELS_PER_SECOND)
                )
        super().mousePressEvent(event)


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.resize(1440, 900)
        self.setMinimumSize(1050, 680)

        self.media_files = []
        self.tracks = [
            {"kind": "Видео", "name": "Видео 1"},
            {"kind": "Аудио", "name": "Аудио 1"},
        ]
        self.clips = []
        self.playhead_seconds = 0.0

        self._build_ui()
        self._apply_style()
        self._build_menu()
        self.rebuild_timeline()

    def _build_ui(self):
        central = QWidget()
        root = QVBoxLayout(central)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(8)

        header = QHBoxLayout()
        brand = QLabel("LOQ <span style='color:#58a6ff'>video Pro</span>")
        brand.setObjectName("brand")
        tagline = QLabel("Видеомонтаж и аудиостудия")
        tagline.setObjectName("tagline")
        header.addWidget(brand)
        header.addSpacing(16)
        header.addWidget(tagline)
        header.addStretch()

        self.project_name = QLineEdit("Новый проект")
        self.project_name.setMaximumWidth(220)
        header.addWidget(QLabel("Проект:"))
        header.addWidget(self.project_name)
        root.addLayout(header)

        toolbar = QHBoxLayout()
        actions = [
            ("＋ Импорт", self.import_media),
            ("Извлечь аудио", self.extract_audio),
            ("Удалить из списка", self.remove_media),
            ("Экспорт", self.export_help),
        ]
        for label, callback in actions:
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

        hint = QLabel("Дважды щёлкни по файлу, чтобы открыть предпросмотр.")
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
            "Выбери медиафайл для просмотра информации.\n\n"
            "Здесь будут отображаться сведения о выбранном файле."
        )
        insp_layout.addWidget(self.info)
        main_split.addWidget(inspector)
        main_split.setSizes([260, 760, 300])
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
        self.timeline_view = TimelineView(self.timeline_scene)
        self.timeline_view.rulerClicked.connect(self.set_playhead)
        tl_layout.addWidget(self.timeline_view, 1)

        tl_controls = QHBoxLayout()
        self.add_to_timeline_btn = QPushButton("Добавить выбранный файл на таймлайн")
        self.add_to_timeline_btn.clicked.connect(self.add_selected_to_timeline)
        tl_controls.addWidget(self.add_to_timeline_btn)
        tl_controls.addWidget(QLabel("Масштаб:"))

        self.zoom_slider = QSlider(Qt.Orientation.Horizontal)
        self.zoom_slider.setRange(6, 30)
        self.zoom_slider.setValue(int(PIXELS_PER_SECOND))
        self.zoom_slider.setMaximumWidth(170)
        self.zoom_slider.valueChanged.connect(self.change_timeline_zoom)
        tl_controls.addWidget(self.zoom_slider)

        self.time_label = QLabel("Курсор: 00:00.00")
        tl_controls.addWidget(self.time_label)
        tl_controls.addStretch()
        tl_layout.addLayout(tl_controls)
        lower.addTab(timeline_tab, "Монтаж")

        audio_tab = QWidget()
        aud_layout = QVBoxLayout(audio_tab)
        aud_layout.addWidget(QLabel("АУДИОСТУДИЯ"))
        aud_layout.addWidget(QLabel(
            "В этой версии доступны импорт аудио и извлечение звука из видео. "
            "Монтаж звука, эффекты и микшер будут добавляться отдельно."
        ))

        extract_btn = QPushButton("Извлечь аудио из выбранного видео")
        extract_btn.clicked.connect(self.extract_audio)
        aud_layout.addWidget(extract_btn)

        self.audio_log = QPlainTextEdit()
        self.audio_log.setReadOnly(True)
        self.audio_log.setPlaceholderText("Здесь будут отображаться операции аудиообработки.")
        aud_layout.addWidget(self.audio_log, 1)
        lower.addTab(audio_tab, "Аудиостудия")

        root.addWidget(lower, 2)
        self.setCentralWidget(central)

    def _build_menu(self):
        file_menu = self.menuBar().addMenu("Файл")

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
            QMenuBar {
                background: #10151d; color: #e8edf5; padding: 5px;
            }
            QMenuBar::item:selected, QMenu::item:selected {
                background: #26384d;
            }
            QMenu {
                background: #1b2430; color: #e8edf5; border: 1px solid #344255;
            }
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
            QLabel#brand { font-size: 23px; font-weight: 800; }
            QLabel#tagline, QLabel#hint, QLabel#status {
                color: #9eacbd; font-size: 11px;
            }
            QLabel#sectionTitle {
                color: #8ebdf0; font-weight: 700; letter-spacing: 1px;
            }
        """)

    def import_media(self):
        paths, _ = QFileDialog.getOpenFileNames(
            self,
            "Импортировать медиа",
            "",
            "Медиафайлы (*.mp4 *.mkv *.mov *.avi *.webm *.m4v *.wmv "
            "*.mp3 *.wav *.flac *.aac *.m4a *.ogg *.wma);;Все файлы (*.*)",
        )
        added = 0
        for path in paths:
            if path not in self.media_files:
                self.media_files.append(path)
                item = QListWidgetItem(
                    f"{Path(path).name}   [{Path(path).suffix.lower().lstrip('.')}]"
                )
                item.setData(Qt.ItemDataRole.UserRole, path)
                self.media_list.addItem(item)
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
        self.info.setPlainText(
            f"Имя: {Path(path).name}\n"
            f"Путь: {path}\n"
            f"Тип: {kind}\n"
            f"Размер: {os.path.getsize(path) / (1024 * 1024):.2f} МБ\n\n"
            "Выбранный файл готов к добавлению на таймлайн."
        )

    def preview_selected(self, item=None):
        path = self.selected_media_path()
        if not path:
            return
        self.update_media_info(self.media_list.currentItem())
        self.player.setSource(QUrl.fromLocalFile(path))
        self.player.play()
        self.play_btn.setText("❚❚ Пауза")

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
            self.status.setText("Ошибка воспроизведения: проверь формат или кодек.")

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
        track = next(
            (i for i, track_data in enumerate(self.tracks) if track_data["kind"] == kind),
            None,
        )
        if track is None:
            self.add_track(kind)
            track = next(
                i for i, track_data in enumerate(self.tracks) if track_data["kind"] == kind
            )

        self.clips.append({
            "path": path,
            "kind": kind,
            "track": track,
            "start": self.playhead_seconds,
            "duration": 10.0,
        })
        self.rebuild_timeline()
        self.status.setText(
            "Клип добавлен. Пока используется тестовая длительность 10 секунд."
        )

    def rebuild_timeline(self):
        self.timeline_scene.clear()

        total_seconds = max(
            60,
            int(max(
                (clip["start"] + clip["duration"] + 8 for clip in self.clips),
                default=60,
            )),
        )
        height = RULER_HEIGHT + len(self.tracks) * TRACK_HEIGHT + 20
        width = LEFT_MARGIN + total_seconds * PIXELS_PER_SECOND
        self.timeline_scene.setSceneRect(0, 0, width, height)

        for sec in range(0, total_seconds + 1, 5):
            x = LEFT_MARGIN + sec * PIXELS_PER_SECOND
            self.timeline_scene.addLine(
                x, RULER_HEIGHT, x, height, QPen(QColor("#263545"), 1)
            )
            label = self.timeline_scene.addText(f"{sec // 60:02d}:{sec % 60:02d}")
            label.setDefaultTextColor(QColor("#a8b6c7"))
            label.setPos(x + 2, 2)

        for index, track in enumerate(self.tracks):
            y = RULER_HEIGHT + index * TRACK_HEIGHT
            self.timeline_scene.addRect(
                0, y, width, TRACK_HEIGHT,
                QPen(QColor("#273444"), 1),
                QBrush(QColor("#141c26" if index % 2 == 0 else "#101720")),
            )
            label = self.timeline_scene.addText(track["name"])
            label.setDefaultTextColor(QColor("#c5d3e3"))
            label.setPos(7, y + 17)

        for clip in self.clips:
            clip["track"] = min(max(0, clip["track"]), len(self.tracks) - 1)
            item = TimelineClip(
                clip["path"], clip["kind"], clip["track"],
                clip["start"], clip["duration"], self,
            )
            self.timeline_scene.addItem(item)
            clip["_item"] = item

        x = LEFT_MARGIN + self.playhead_seconds * PIXELS_PER_SECOND
        self.timeline_scene.addLine(
            x, 0, x, height, QPen(QColor("#ff6b6b"), 2)
        )
        self.time_label.setText(
            f"Курсор: {self.format_time(self.playhead_seconds)}"
        )

    @staticmethod
    def format_time(seconds):
        minutes = int(seconds // 60)
        remainder = seconds % 60
        return f"{minutes:02d}:{remainder:05.2f}"

    def set_playhead(self, seconds):
        self.playhead_seconds = max(0.0, float(seconds))
        self.rebuild_timeline()

    def change_timeline_zoom(self, value):
        global PIXELS_PER_SECOND
        PIXELS_PER_SECOND = float(value)
        self.rebuild_timeline()

    def sync_clip_item(self, item):
        for clip in self.clips:
            if clip.get("_item") is item:
                clip["start"] = item.start
                clip["track"] = item.track_index
                break
        self.status.setText(f"Клип перемещён на {item.start:.2f} сек.")

    def selected_clip_item(self):
        for item in self.timeline_scene.selectedItems():
            if isinstance(item, TimelineClip):
                return item
        return None

    def split_selected_clip(self):
        item = self.selected_clip_item()
        if item is None:
            QMessageBox.information(self, APP_NAME, "Выбери клип на таймлайне.")
            return

        cut_time = self.playhead_seconds
        offset = cut_time - item.start
        if offset < 0.25 or offset > item.duration - 0.25:
            QMessageBox.information(
                self, APP_NAME,
                "Поставь красный курсор внутрь выбранного клипа.",
            )
            return

        original = next(
            (clip for clip in self.clips if clip.get("_item") is item),
            None,
        )
        if original is None:
            return

        second_duration = original["duration"] - offset
        original["duration"] = offset
        self.clips.append({
            "path": original["path"],
            "kind": original["kind"],
            "track": original["track"],
            "start": cut_time,
            "duration": second_duration,
        })
        self.rebuild_timeline()
        self.status.setText(
            f"Клип разделён в {self.format_time(cut_time)}."
        )

    def remove_timeline_item(self):
        item = self.selected_clip_item()
        if item is None:
            QMessageBox.information(self, APP_NAME, "Выбери клип на таймлайне.")
            return
        self.clips = [
            clip for clip in self.clips if clip.get("_item") is not item
        ]
        self.rebuild_timeline()
        self.status.setText("Клип удалён с таймлайна.")

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_S:
            self.split_selected_clip()
            return
        super().keyPressEvent(event)

    def remove_media(self):
        row = self.media_list.currentRow()
        if row < 0:
            return
        item = self.media_list.takeItem(row)
        path = item.data(Qt.ItemDataRole.UserRole)
        if path in self.media_files:
            self.media_files.remove(path)
        self.status.setText("Удалено из медиатеки. Исходный файл не затронут.")

    def extract_audio(self):
        path = self.selected_media_path()
        if not path:
            QMessageBox.information(
                self, APP_NAME, "Сначала выбери видеофайл в медиатеке."
            )
            return
        if Path(path).suffix.lower() not in VIDEO_EXTS:
            QMessageBox.information(
                self, APP_NAME, "Выбранный файл не распознан как видео."
            )
            return

        ffmpeg = find_ffmpeg()
        if not ffmpeg:
            QMessageBox.warning(
                self, "Не найден FFmpeg",
                "В комплекте не найден FFmpeg. Проверь папку ffmpeg рядом с программой.",
            )
            return

        default_path = str(Path(path).with_suffix(".wav"))
        out_path, selected_filter = QFileDialog.getSaveFileName(
            self,
            "Сохранить извлечённое аудио",
            default_path,
            "WAV (*.wav);;MP3 (*.mp3);;FLAC (*.flac);;AAC (*.m4a)",
        )
        if not out_path:
            return

        ext = Path(out_path).suffix.lower()
        if not ext:
            ext = ".wav"
            out_path += ext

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
                capture_output=True,
                text=True,
                timeout=600,
            )
            if result.returncode != 0:
                raise RuntimeError(result.stderr[-1600:])

            self.audio_log.appendPlainText(f"Извлечено: {out_path}")
            if out_path not in self.media_files:
                self.media_files.append(out_path)
                item = QListWidgetItem(
                    f"{Path(out_path).name} [{Path(out_path).suffix[1:]}]"
                )
                item.setData(Qt.ItemDataRole.UserRole, out_path)
                self.media_list.addItem(item)

            self.status.setText("Аудио успешно извлечено.")
            QMessageBox.information(
                self, APP_NAME, f"Аудио сохранено:\n{out_path}"
            )
        except Exception as exc:
            self.status.setText("Не удалось извлечь аудио.")
            QMessageBox.critical(self, APP_NAME, f"Ошибка FFmpeg:\n{exc}")

    def export_help(self):
        QMessageBox.information(
            self,
            "Экспорт",
            "Экспорт готового смонтированного видео пока не реализован. "
            "Сейчас это ранний прототип таймлайна.",
        )

    def about(self):
        QMessageBox.about(
            self,
            APP_NAME,
            "LOQ video Pro\nРанняя портативная сборка проекта.\n"
            "Это прототип, а не готовая замена Sony Vegas Pro.",
        )


def main():
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setFont(QFont("Segoe UI", 10))
    window = MainWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
