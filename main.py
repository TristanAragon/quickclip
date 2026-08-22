import shutil
import subprocess
import sys
from pathlib import Path

from PySide6.QtCore import Qt, QUrl, QTimer
from PySide6.QtGui import QColor, QPaintEvent, QPainter, QPen
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtMultimediaWidgets import QVideoWidget
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QSlider,
    QStyle,
    QStyleOptionSlider,
    QVBoxLayout,
    QWidget,
)


class TimelineSlider(QSlider):
    def __init__(self, orientation: Qt.Orientation, parent: QWidget | None = None) -> None:
        super().__init__(orientation, parent)
        self.start_marker_ms: int | None = None
        self.end_marker_ms: int | None = None

    def set_start_marker(self, position_ms: int | None) -> None:
        self.start_marker_ms = position_ms
        self.update()

    def set_end_marker(self, position_ms: int | None) -> None:
        self.end_marker_ms = position_ms
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:
        super().paintEvent(event)

        if self.maximum() <= 0:
            return

        option = QStyleOptionSlider()
        self.initStyleOption(option)
        groove = self.style().subControlRect(
            QStyle.ComplexControl.CC_Slider,
            option,
            QStyle.SubControl.SC_SliderGroove,
            self,
        )
        painter = QPainter(self)
        for position_ms, color in (
            (self.start_marker_ms, "#e05252"),
            (self.end_marker_ms, "#4caf72"),
        ):
            if position_ms is None:
                continue

            marker_x = groove.left() + round(
                groove.width() * position_ms / self.maximum()
            )
            painter.setPen(QPen(QColor(color), 3))
            painter.drawLine(
                marker_x,
                groove.top() - 6,
                marker_x,
                groove.bottom() + 6,
            )


class ClipQueueWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()

        self.setWindowTitle("ClipQueue")
        self.resize(1000, 700)

        self.current_file: Path | None = None
        self.start_position_ms: int | None = None
        self.end_position_ms: int | None = None
        self.previewing_trim = False
        self.preview_started = False
        #video queue
        self.video_files: list[Path] = []
        self.current_index = -1

        self.video_extensions = {
            ".mp4",
            ".mov",
            ".mkv",
            ".avi",
            ".webm",
            ".m4v",
        }   
            

        # Video and audio systems
        self.player = QMediaPlayer(self)
        self.audio_output = QAudioOutput(self)
        self.video_widget = QVideoWidget(self)

        self.player.setAudioOutput(self.audio_output)
        self.player.setVideoOutput(self.video_widget)
        self.audio_output.setVolume(0.75)
        self.preview_timer = QTimer(self)  
        self.preview_timer.setInterval(15)
        self.preview_timer.timeout.connect(self.check_preview_end)

        # Buttons
        self.open_button = QPushButton("Open Folder")
        self.previous_button = QPushButton("Previous Clip")
        self.next_button = QPushButton("Next Clip")
        self.previous_button.setEnabled(False)
        self.next_button.setEnabled(False)
        self.play_button = QPushButton("Play")
        self.start_button = QPushButton("Set Start")
        self.end_button = QPushButton("Set End")
        self.delete_button = QPushButton("Delete Clip")
        self.save_button = QPushButton("Save Trimmed Clip")
        self.preview_button = QPushButton("Preview Trim")
        self.volume_slider = QSlider(Qt.Orientation.Horizontal)
        self.volume_slider.setRange(0, 100)
        self.volume_slider.setValue(75)

        self.volume_slider.valueChanged.connect(
            lambda value: self.audio_output.setVolume(value / 100)
        )

        # Video position slider
        self.timeline = TimelineSlider(Qt.Orientation.Horizontal)
        self.timeline.setRange(0, 0)
        self.timeline.setTracking(True)
        # Update the playback UI every 10 milliseconds ( FPS)
        self.ui_timer = QTimer(self)
        self.ui_timer.setInterval(10)
        self.ui_timer.timeout.connect(self.refresh_playback_ui)
        self.ui_timer.start()

        # Information shown underneath the controls
        self.time_label = QLabel("00:00.000 / 00:00.000")
        self.selection_label = QLabel("Selected range: none")
        self.file_label = QLabel("No video selected")

        # Connect controls to methods
        self.open_button.clicked.connect(self.open_folder)
        self.previous_button.clicked.connect(self.previous_clip)
        self.next_button.clicked.connect(self.next_clip)
        self.play_button.clicked.connect(self.toggle_playback)
        self.start_button.clicked.connect(self.set_start_position)
        self.end_button.clicked.connect(self.set_end_position)
        self.delete_button.clicked.connect(self.delete_clip)
        self.save_button.clicked.connect(self.save_trimmed_clip)
        self.preview_button.clicked.connect(self.preview_trim)

        self.timeline.sliderMoved.connect(self.player.setPosition)

        # Update interface when the video changes
    
        self.player.durationChanged.connect(self.update_duration)
        self.player.playbackStateChanged.connect(self.update_play_button)

        # Control row
        controls = QHBoxLayout()

        controls.addWidget(self.open_button)
        controls.addWidget(self.previous_button)
        controls.addWidget(self.play_button)
        controls.addWidget(self.next_button)
        controls.addWidget(self.start_button)
        controls.addWidget(self.end_button)
        controls.addWidget(self.preview_button)
        controls.addWidget(self.save_button)
        controls.addWidget(self.delete_button)
        controls.addWidget(QLabel("Volume:"))
        controls.addWidget(self.volume_slider)

        # Main application layout
        layout = QVBoxLayout()
        layout.addWidget(self.file_label)
        layout.addWidget(self.video_widget, stretch=1)
        layout.addWidget(self.timeline)
        layout.addWidget(self.time_label)
        layout.addLayout(controls)
        layout.addWidget(self.selection_label)

        container = QWidget()
        container.setLayout(layout)
        self.setCentralWidget(container)

    def open_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(
            self,
            "Choose a folder containing videos",
        )

        if not folder:
            return

        folder_path = Path(folder)

        self.video_files = sorted(
            (
                path
                for path in folder_path.iterdir()
                if path.is_file()
                and path.suffix.lower() in self.video_extensions
            ),
            key=lambda path: path.name.lower(),
        )

        if not self.video_files:
            QMessageBox.warning(
                self,
                "No videos found",
                "That folder does not contain any supported video files.",
            )

            self.current_index = -1
            self.current_file = None
            self.previous_button.setEnabled(False)
            self.next_button.setEnabled(False)
            self.file_label.setText("No video selected")
            self.selection_label.setText("Selected range: none")
            self.timeline.setRange(0, 0)
            self.time_label.setText("00:00.000 / 00:00.000")
            self.player.stop()
            return

        self.current_index = 0
        self.load_current_video()

    def load_current_video(self) -> None:
        if not self.video_files:
            return

        if not 0 <= self.current_index < len(self.video_files):
            return

        self.preview_timer.stop()
        self.previewing_trim = False
        self.preview_started = False
        self.player.stop()

        self.current_file = self.video_files[self.current_index]
        self.start_position_ms = None
        self.end_position_ms = None

        self.timeline.setValue(0)
        self.timeline.set_start_marker(None)
        self.timeline.set_end_marker(None)
        self.selection_label.setText("Selected range: none")

        clip_number = self.current_index + 1
        clip_total = len(self.video_files)

        self.file_label.setText(
            f"Clip {clip_number} of {clip_total}: "
            f"{self.current_file.name}"
        )

        self.player.setSource(QUrl.fromLocalFile(str(self.current_file)))
        self.player.play()
        self.update_navigation_buttons()

    def previous_clip(self) -> None:
        if not self.video_files:
            return

        if self.current_index <= 0:
            return

        self.current_index -= 1
        self.load_current_video()

    def next_clip(self) -> None:
        if not self.video_files:
            return

        if self.current_index >= len(self.video_files) - 1:
            return

        self.current_index += 1
        self.load_current_video()

    def update_navigation_buttons(self) -> None:
        if not self.video_files:
            self.previous_button.setEnabled(False)
            self.next_button.setEnabled(False)
            return

        self.previous_button.setEnabled(self.current_index > 0)
        self.next_button.setEnabled(self.current_index < len(self.video_files) - 1)

    def open_file(self, filename: str) -> None:
        if not filename:
            return

        self.current_file = Path(filename)
        self.start_position_ms = None
        self.end_position_ms = None

        self.file_label.setText(f"File: {self.current_file.name}")
        self.selection_label.setText("Selected range: none")

        self.player.setSource(QUrl.fromLocalFile(filename))
        self.player.play()

    def toggle_playback(self) -> None:
        if not self.player.source().isValid():
            return

        if (
            self.player.playbackState()
            == QMediaPlayer.PlaybackState.PlayingState
        ):
            self.player.pause()
        else:
            self.player.play()

    def set_start_position(self) -> None:
        if self.current_file is None:
            self.selection_label.setText("Open a video first.")
            return

        self.start_position_ms = self.player.position()
        self.timeline.set_start_marker(self.start_position_ms)
        self.update_selection_label()

    def set_end_position(self) -> None:
        if self.current_file is None:
            self.selection_label.setText("Open a video first.")
            return

        self.end_position_ms = self.player.position()
        self.timeline.set_end_marker(self.end_position_ms)
        self.update_selection_label()
    def delete_clip(self) -> None:
        if not self.video_files:
            return

        if self.current_index < 0 or self.current_index >= len(self.video_files):
            return

        clip_to_delete = self.video_files[self.current_index]

        self.preview_timer.stop()
        self.previewing_trim = False
        self.preview_started = False
        self.player.stop()
        self.player.setSource(QUrl())

        reply = QMessageBox.question(
            self,
            "Delete Clip",
            f"Are you sure you want to delete '{clip_to_delete.name}'?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )

        if reply != QMessageBox.StandardButton.Yes:
            if self.current_file is not None:
                self.player.setSource(QUrl.fromLocalFile(str(self.current_file)))
                self.player.play()
            return

        try:
            clip_to_delete.unlink()
        except OSError as error:
            QMessageBox.critical(
                self,
                "Delete failed",
                f"Could not delete the clip: {error}",
            )
            return

        del self.video_files[self.current_index]

        if self.current_index >= len(self.video_files):
            self.current_index = len(self.video_files) - 1

        if self.video_files:
            self.load_current_video()
        else:
            self.current_file = None
            self.current_index = -1
            self.previous_button.setEnabled(False)
            self.next_button.setEnabled(False)
            self.file_label.setText("No video selected")
            self.selection_label.setText("Selected range: none")
            self.timeline.setRange(0, 0)
            self.time_label.setText("00:00.000 / 00:00.000")
            self.player.stop()

    def update_selection_label(self) -> None:
        start_text = (
            self.format_time(self.start_position_ms)
            if self.start_position_ms is not None
            else "not set"
        )

        end_text = (
            self.format_time(self.end_position_ms)
            if self.end_position_ms is not None
            else "not set"
        )

        warning = ""

        if (
            self.start_position_ms is not None
            and self.end_position_ms is not None
            and self.end_position_ms <= self.start_position_ms
        ):
            warning = " — End must be after start."

        self.selection_label.setText(
            f"Selected range: {start_text} → {end_text}{warning}"
        )

    def preview_trim(self) -> None:
        if self.current_file is None:
            self.selection_label.setText("Open a video first.")
            return
        if self.start_position_ms is None or self.end_position_ms is None:
            self.selection_label.setText(
                "Set both start and end positions first."
            )
            return
        if self.end_position_ms <= self.start_position_ms:
            self.selection_label.setText(
                "End position must be after start position."
            )
            return

        # Restart the preview every time the button is clicked.
        self.preview_timer.stop()
        self.previewing_trim = True
        self.preview_started = False
        self.player.pause()
        self.player.setPosition(self.start_position_ms)
        self.player.play()
        self.preview_button.setText("Stop Preview")
        self.preview_timer.start()

    def check_preview_end(self) -> None:
        if not self.previewing_trim:
            return

        position_ms = self.player.position()
        if self.end_position_ms is not None and position_ms >= self.end_position_ms:
            self.previewing_trim = False
            self.player.pause()
            self.player.setPosition(self.end_position_ms)
            self.preview_button.setText("Preview Trim")

    def save_trimmed_clip(self) -> None:
        if self.current_file is None:
            self.selection_label.setText("Open a video first.")
            return
        if self.start_position_ms is None or self.end_position_ms is None:
            self.selection_label.setText(
                "Set both start and end positions first."
            )
            return
        if self.end_position_ms <= self.start_position_ms:
            self.selection_label.setText(
                "End position must be after start position."
            )
            return

        # Find ffmpeg.exe on the computer.
        ffmpeg_path = shutil.which("ffmpeg")

        if ffmpeg_path is None:
            QMessageBox.critical(
                self,
                "FFmpeg not found",
                "FFmpeg could not be found.\n\n"
                "Restart VS Code after installing FFmpeg, then try again.",
            )
            return

        default_output = self.current_file.with_name(
            f"{self.current_file.stem}_trimmed.mp4"
        )

        output_filename, _ = QFileDialog.getSaveFileName(
            self,
            "Save trimmed video",
            str(default_output),
            "MP4 Video (*.mp4)",
        )

        if not output_filename:
            return

        output_path = Path(output_filename)

        if output_path.suffix.lower() != ".mp4":
            output_path = output_path.with_suffix(".mp4")

        # Do not allow the original video to be overwritten yet.
        if output_path.resolve() == self.current_file.resolve():
            QMessageBox.warning(
                self,
                "Choose another filename",
                "Do not overwrite the original video yet.\n\n"
                "Save it as a new trimmed file.",
            )
            return

        start_seconds = self.start_position_ms / 1000
        duration_seconds = (
            self.end_position_ms - self.start_position_ms
        ) / 1000

        command = [
            ffmpeg_path,
            "-y",
            "-ss",
            f"{start_seconds:.3f}",
            "-i",
            str(self.current_file),
            "-t",
            f"{duration_seconds:.3f}",
            "-map",
            "0:v:0?",
            "-map",
            "0:a:0?",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "18",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-movflags",
            "+faststart",
            str(output_path),
        ]

        self.player.pause()
        self.save_button.setEnabled(False)
        self.save_button.setText("Exporting...")

        # Make the button update before FFmpeg begins.
        QApplication.processEvents()

        creation_flags = (
            subprocess.CREATE_NO_WINDOW
            if sys.platform == "win32"
            else 0
        )

        try:
            subprocess.run(
                command,
                check=True,
                capture_output=True,
                text=True,
                creationflags=creation_flags,
            )

        except subprocess.CalledProcessError as error:
            error_message = error.stderr or str(error)

            QMessageBox.critical(
                self,
                "Export failed",
                error_message[-2000:],
            )
            return

        except OSError as error:
            QMessageBox.critical(
                self,
                "Export failed",
                str(error),
            )
            return

        finally:
            self.save_button.setEnabled(True)
            self.save_button.setText("Save Trimmed Clip")

        QMessageBox.information(
            self,
            "Export complete",
            f"Your trimmed video was saved to:\n\n{output_path}",
        )

    def refresh_playback_ui(self) -> None:
        position_ms = self.player.position()

        # Do not fight the user while they are dragging the circle.
        if not self.timeline.isSliderDown():
            self.timeline.setValue(position_ms)

        current = self.format_time(position_ms)
        duration = self.format_time(self.player.duration())

        self.time_label.setText(f"{current} / {duration}")

        if (
            self.previewing_trim
            and self.end_position_ms is not None
            and position_ms >= self.end_position_ms
        ):
            # Turn this off before changing position so that the
            # positionChanged signal does not trigger this block again.
            self.previewing_trim = False

            self.player.pause()
            self.player.setPosition(self.end_position_ms)
            self.preview_button.setText("Preview Trim")

    def update_duration(self, duration_ms: int) -> None:
        self.timeline.setRange(0, duration_ms)

    def update_play_button(
        self,
        state: QMediaPlayer.PlaybackState,
    ) -> None:
        if state == QMediaPlayer.PlaybackState.PlayingState:
            self.play_button.setText("Pause")
        else:
            self.play_button.setText("Play")

    @staticmethod
    def format_time(milliseconds: int | None) -> str:
        if milliseconds is None:
            return "00:00.000"

        total_seconds = milliseconds // 1000
        minutes = total_seconds // 60
        seconds = total_seconds % 60
        remaining_ms = milliseconds % 1000

        return f"{minutes:02}:{seconds:02}.{remaining_ms:03}"


def main() -> None:
    app = QApplication(sys.argv)

    window = ClipQueueWindow()
    window.show()

    sys.exit(app.exec())


if __name__ == "__main__":
    main()