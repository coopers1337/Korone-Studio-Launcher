"""
Korone Studio Launcher

Layout on disk:
    ~/KoroneStudioLauncher/
        Studio/
            2021/PekoraStudioBeta.exe
            2020/PekoraStudioBeta.exe
            2018/PekoraStudioBeta.exe
            2017/PekoraStudioBeta.exe

Flow:
    - No versions installed  -> show installer dialog (checkboxes, visible
      download progress, visible extraction).
    - Any version installed  -> skip installer, open launcher directly.
    - Launcher               -> one-click buttons per installed version.

Run:
    pip install PyQt6 requests
    python korone_launcher.py
"""

import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import requests
from PyQt6.QtCore import QThread, Qt, pyqtSignal
from PyQt6.QtGui import QFont, QIcon
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

def _resource_path(filename: str) -> Path:
    """
    Resolve a bundled resource's path both when running as a normal
    script and when running as a PyInstaller --onefile exe (where
    bundled files are extracted to a temp dir at sys._MEIPASS).
    """
    if hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS) / filename
    return Path(__file__).resolve().parent / filename


APP_NAME = "Korone Studio Launcher"
EXE_NAME = "PekoraStudioBeta.exe"
ICON_PATH = _resource_path("app_icon.ico")
APP_USER_MODEL_ID = "Korone.StudioLauncher.App.1"


def _fix_windows_taskbar_icon() -> None:
    """
    On Windows, the taskbar groups windows by the process's AppUserModelID,
    not by QIcon. Without this, a Python script always shows the Python
    interpreter icon in the taskbar regardless of setWindowIcon calls.
    """
    if sys.platform == "win32":
        try:
            import ctypes

            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
                APP_USER_MODEL_ID
            )
        except Exception:
            pass

VERSION_URLS = {
    "2021": "https://setup.pekora.zip/PekoraStudio2021.zip",
    "2020": "https://setup.pekora.zip/PekoraStudio2020.zip",
    "2018": "https://setup.pekora.zip/PekoraStudio2018.zip",
    "2017": "https://setup.pekora.zip/PekoraStudio2017.zip",
}

APP_STYLESHEET = """
* {
    font-family: "Segoe UI", "Inter", sans-serif;
}
QDialog, QMainWindow {
    background-color: #09090b;
}
QLabel {
    color: #fafafa;
}
QLabel#mutedLabel {
    color: #a1a1aa;
    font-size: 12px;
}
QCheckBox {
    color: #fafafa;
    spacing: 8px;
    font-size: 13px;
}
QCheckBox::indicator {
    width: 16px;
    height: 16px;
    border-radius: 4px;
    border: 1px solid #3f3f46;
    background-color: #18181b;
}
QCheckBox::indicator:checked {
    background-color: #d4d4d8;
    border: 1px solid #d4d4d8;
}
QCheckBox:disabled {
    color: #52525b;
}
QPushButton {
    background-color: #d4d4d8;
    color: #18181b;
    border: 1px solid #d4d4d8;
    border-radius: 6px;
    padding: 8px 14px;
    font-size: 13px;
    font-weight: 500;
}
QPushButton:hover {
    background-color: #c4c4c9;
}
QPushButton:pressed {
    background-color: #b4b4ba;
}
QPushButton:disabled {
    background-color: #18181b;
    color: #52525b;
    border: 1px solid #27272a;
}
QPushButton#secondaryButton {
    background-color: #18181b;
    color: #fafafa;
    border: 1px solid #27272a;
}
QPushButton#secondaryButton:hover {
    background-color: #27272a;
}
QPushButton#dangerButton {
    background-color: #18181b;
    color: #f87171;
    border: 1px solid #3f2323;
}
QPushButton#dangerButton:hover {
    background-color: #2a1a1a;
    border: 1px solid #7f1d1d;
}
QProgressBar {
    background-color: #18181b;
    border: 1px solid #27272a;
    border-radius: 6px;
    text-align: center;
    color: #fafafa;
    height: 14px;
    font-size: 11px;
}
QProgressBar::chunk {
    background-color: #d4d4d8;
    border-radius: 5px;
}
QPushButton#creditsButton {
    background-color: #d4d4d8;
    color: #18181b;
    border: 1px solid #d4d4d8;
    border-radius: 12px;
    padding: 4px 12px;
    font-size: 11px;
    font-weight: 500;
}
QPushButton#creditsButton:hover {
    background-color: #c4c4c9;
}
QMessageBox {
    background-color: #09090b;
}
QMessageBox QLabel {
    color: #fafafa;
}
"""


def build_header_row(title_widget: QLabel) -> QHBoxLayout:
    """Title on the left, a small 'Made by Cooper' credits button on the right."""
    row = QHBoxLayout()
    row.addWidget(title_widget)
    row.addStretch()

    credits_button = QPushButton("Made by Cooper")
    credits_button.setObjectName("creditsButton")
    credits_button.setCursor(Qt.CursorShape.PointingHandCursor)
    row.addWidget(credits_button)

    return row


class Paths:
    """Single source of truth for where install files live on disk."""

    base = Path.home() / "KoroneStudioLauncher"
    studio_root = base / "Studio"

    @classmethod
    def version_dir(cls, version: str) -> Path:
        return cls.studio_root / version

    @classmethod
    def exe(cls, version: str) -> Path:
        return cls.version_dir(version) / EXE_NAME

    @classmethod
    def is_installed(cls, version: str) -> bool:
        return cls.exe(version).exists()

    @classmethod
    def installed_versions(cls) -> list[str]:
        return [v for v in VERSION_URLS if cls.is_installed(v)]


class StudioInstaller:
    """Downloads a version's zip and lays it out at Studio/<version>/EXE_NAME."""

    CHUNK_SIZE = 256 * 1024

    def __init__(self, version: str, on_progress=None, on_status=None):
        self.version = version
        self.url = VERSION_URLS[version]
        self.on_progress = on_progress or (lambda done, total: None)
        self.on_status = on_status or (lambda text: None)

    def install(self) -> None:
        target_dir = Paths.version_dir(self.version)
        target_dir.mkdir(parents=True, exist_ok=True)
        zip_path = target_dir / f"{self.version}.zip"

        self._download(zip_path)
        self._extract(zip_path, target_dir)
        self._flatten_to_target(target_dir)
        self._verify(target_dir)

    def _download(self, zip_path: Path) -> None:
        self.on_status("Downloading...")
        with requests.get(self.url, stream=True, timeout=30) as response:
            response.raise_for_status()
            total = int(response.headers.get("content-length", 0))
            done = 0
            with open(zip_path, "wb") as f:
                for chunk in response.iter_content(chunk_size=self.CHUNK_SIZE):
                    if not chunk:
                        continue
                    f.write(chunk)
                    done += len(chunk)
                    self.on_progress(done, total)

    def _extract(self, zip_path: Path, target_dir: Path) -> None:
        self.on_status("Extracting...")
        with zipfile.ZipFile(zip_path, "r") as archive:
            archive.extractall(target_dir)
        zip_path.unlink(missing_ok=True)

    def _flatten_to_target(self, target_dir: Path) -> None:
        """
        Zips sometimes nest the exe inside subfolders. Find whichever
        folder directly contains EXE_NAME and move ITS ENTIRE CONTENTS
        (exe + dlls + assets) up to target_dir, then remove leftover
        empty wrapper folders. This keeps dependencies together with
        the exe instead of moving the exe alone and leaving it broken.
        """
        self.on_status("Organizing files...")

        if (target_dir / EXE_NAME).exists():
            return

        source_dir = self._find_folder_containing_exe(target_dir)
        if source_dir is None:
            return  # reported by _verify()

        for item in source_dir.iterdir():
            destination = target_dir / item.name
            if not destination.exists():
                shutil.move(str(item), str(destination))

        self._remove_empty_subfolders(target_dir)

    def _find_folder_containing_exe(self, target_dir: Path) -> Path | None:
        for root, _dirs, files in os.walk(target_dir):
            if EXE_NAME in files:
                return Path(root)
        return None

    def _remove_empty_subfolders(self, target_dir: Path) -> None:
        for root, _dirs, _files in os.walk(target_dir, topdown=False):
            root_path = Path(root)
            if root_path == target_dir:
                continue
            try:
                if not any(root_path.iterdir()):
                    root_path.rmdir()
            except OSError:
                pass

    def _verify(self, target_dir: Path) -> None:
        self.on_status("Verifying...")
        if not (target_dir / EXE_NAME).exists():
            raise RuntimeError(f"{EXE_NAME} was not found in the downloaded files.")
        self.on_status("Done.")

    def repair(self) -> None:
        """Repair = wipe the existing version folder and reinstall from scratch."""
        target_dir = Paths.version_dir(self.version)
        self.on_status("Removing old files...")
        if target_dir.exists():
            shutil.rmtree(target_dir)
        self.install()


class StudioUninstaller:
    """Removes an installed version's folder from disk."""

    def __init__(self, version: str):
        self.version = version

    def uninstall(self) -> None:
        target_dir = Paths.version_dir(self.version)
        if target_dir.exists():
            shutil.rmtree(target_dir)


class InstallWorker(QThread):
    """Runs installs off the UI thread, one version at a time."""

    progress = pyqtSignal(str, int, int)       # version, bytes_done, bytes_total
    status_changed = pyqtSignal(str, str)      # version, status text
    version_done = pyqtSignal(str, bool, str)  # version, success, message
    all_done = pyqtSignal()

    def __init__(self, versions: list[str], repair: bool = False):
        super().__init__()
        self.versions = versions
        self.repair = repair

    def run(self) -> None:
        for version in self.versions:
            installer = StudioInstaller(
                version,
                on_progress=lambda done, total, v=version: self.progress.emit(v, done, total),
                on_status=lambda text, v=version: self.status_changed.emit(v, text),
            )
            try:
                installer.repair() if self.repair else installer.install()
                message = "Repaired successfully." if self.repair else "Installed successfully."
                self.version_done.emit(version, True, message)
            except Exception as error:
                self.version_done.emit(version, False, str(error))
        self.all_done.emit()


class UninstallWorker(QThread):
    version_done = pyqtSignal(str, bool, str)
    all_done = pyqtSignal()

    def __init__(self, versions: list[str]):
        super().__init__()
        self.versions = versions

    def run(self) -> None:
        for version in self.versions:
            try:
                StudioUninstaller(version).uninstall()
                self.version_done.emit(version, True, "Uninstalled successfully.")
            except Exception as error:
                self.version_done.emit(version, False, str(error))
        self.all_done.emit()


class VersionInstallRow(QHBoxLayout):
    """One row in the installer dialog: checkbox + progress bar + status."""

    def __init__(self, version: str):
        super().__init__()
        self.version = version
        already_installed = Paths.is_installed(version)

        self.checkbox = QCheckBox(
            f"Install: {version}" + ("  (already installed)" if already_installed else "")
        )
        self.checkbox.setEnabled(not already_installed)

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setFixedWidth(140)
        self.progress_bar.setVisible(False)

        self.status_label = QLabel()
        self.status_label.setFixedWidth(90)

        self.addWidget(self.checkbox)
        self.addWidget(self.progress_bar)
        self.addWidget(self.status_label)

    def is_selected(self) -> bool:
        return self.checkbox.isChecked() and self.checkbox.isEnabled()

    def begin_progress(self) -> None:
        self.progress_bar.setVisible(True)

    def set_progress(self, done: int, total: int) -> None:
        if total > 0:
            self.progress_bar.setRange(0, 100)
            self.progress_bar.setValue(int(done / total * 100))
        else:
            self.progress_bar.setRange(0, 0)  # indeterminate

    def set_status(self, text: str) -> None:
        self.status_label.setText(text)

    def mark_finished(self, success: bool) -> None:
        self.progress_bar.setRange(0, 100)
        if success:
            self.progress_bar.setValue(100)
        self.status_label.setText("Installed" if success else "Failed")


class InstallerDialog(QDialog):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"{APP_NAME} - Install")
        self.setFixedSize(460, 360)
        if ICON_PATH.exists():
            self.setWindowIcon(QIcon(str(ICON_PATH)))

        self.rows: dict[str, VersionInstallRow] = {}
        self.worker: InstallWorker | None = None
        self.proceed_to_launcher = False

        self._build_ui()

    def _build_ui(self) -> None:
        layout = QVBoxLayout()
        layout.setContentsMargins(24, 24, 24, 24)
        layout.setSpacing(6)

        title = QLabel("Install Studio versions")
        title.setFont(QFont("Segoe UI", 15, QFont.Weight.DemiBold))
        layout.addLayout(build_header_row(title))

        note = QLabel(
            "Downloaded from setup.pekora.zip. Progress is shown for each version."
        )
        note.setObjectName("mutedLabel")
        note.setWordWrap(True)
        layout.addWidget(note)
        layout.addSpacing(12)

        for version in VERSION_URLS:
            row = VersionInstallRow(version)
            self.rows[version] = row
            layout.addLayout(row)

        button_row = QHBoxLayout()
        button_row.setSpacing(8)
        layout.addSpacing(8)
        self.install_button = QPushButton("Install Selected")
        self.install_button.clicked.connect(self._start_install)
        button_row.addWidget(self.install_button)

        self.skip_button = QPushButton("Skip to Launcher")
        self.skip_button.setObjectName("secondaryButton")
        self.skip_button.setEnabled(bool(Paths.installed_versions()))
        self.skip_button.clicked.connect(self._skip_to_launcher)
        button_row.addWidget(self.skip_button)

        layout.addLayout(button_row)
        self.setLayout(layout)

    def _skip_to_launcher(self) -> None:
        self.proceed_to_launcher = True
        self.accept()

    def _selected_versions(self) -> list[str]:
        return [v for v, row in self.rows.items() if row.is_selected()]

    def _start_install(self) -> None:
        selected = self._selected_versions()
        if not selected:
            QMessageBox.information(self, APP_NAME, "Select at least one version to install.")
            return

        for version in selected:
            self.rows[version].begin_progress()

        self.install_button.setEnabled(False)
        self.skip_button.setEnabled(False)

        self.worker = InstallWorker(selected)
        self.worker.progress.connect(lambda v, d, t: self.rows[v].set_progress(d, t))
        self.worker.status_changed.connect(lambda v, s: self.rows[v].set_status(s))
        self.worker.version_done.connect(self._on_version_done)
        self.worker.all_done.connect(self._on_all_done)
        self.worker.start()

    def _on_version_done(self, version: str, success: bool, message: str) -> None:
        self.rows[version].mark_finished(success)
        if not success:
            QMessageBox.warning(self, APP_NAME, f"{version} failed: {message}")

    def _on_all_done(self) -> None:
        self.install_button.setEnabled(True)
        self.skip_button.setEnabled(True)
        if Paths.installed_versions():
            self.proceed_to_launcher = True
            QMessageBox.information(self, APP_NAME, "Installation complete. Opening launcher...")
            self.accept()


class VersionLaunchRow(QHBoxLayout):
    """One row in the launcher window: Launch / Repair / Uninstall for a version."""

    def __init__(self, version: str, on_changed):
        super().__init__()
        self.version = version
        self.on_changed = on_changed  # callback to refresh parent window

        self.launch_button = QPushButton(f"Launch {version}")
        self.launch_button.setMinimumHeight(36)
        self.launch_button.clicked.connect(self._launch)

        self.repair_button = QPushButton("Repair")
        self.repair_button.setObjectName("secondaryButton")
        self.repair_button.clicked.connect(self._repair)

        self.uninstall_button = QPushButton("Uninstall")
        self.uninstall_button.setObjectName("dangerButton")
        self.uninstall_button.clicked.connect(self._uninstall)

        self.status_label = QLabel()

        self.addWidget(self.launch_button, stretch=2)
        self.addWidget(self.repair_button)
        self.addWidget(self.uninstall_button)
        self.addWidget(self.status_label)

        self.repair_worker: InstallWorker | None = None
        self.uninstall_worker: UninstallWorker | None = None

    def _launch(self) -> None:
        exe = Paths.exe(self.version)
        if not exe.exists():
            QMessageBox.warning(None, APP_NAME, f"Executable not found:\n{exe}")
            return
        try:
            if sys.platform == "win32":
                os.startfile(str(exe))  # noqa: S606
            else:
                subprocess.Popen([str(exe)], cwd=str(exe.parent))
        except Exception as error:
            QMessageBox.critical(None, APP_NAME, f"Failed to launch {self.version}:\n{error}")

    def _set_buttons_enabled(self, enabled: bool) -> None:
        self.launch_button.setEnabled(enabled)
        self.repair_button.setEnabled(enabled)
        self.uninstall_button.setEnabled(enabled)

    def _repair(self) -> None:
        confirm = QMessageBox.question(
            None,
            APP_NAME,
            f"Repair {self.version}? This re-downloads and replaces its files.",
        )
        if confirm != QMessageBox.StandardButton.Yes:
            return

        self._set_buttons_enabled(False)
        self.status_label.setText("Repairing...")

        self.repair_worker = InstallWorker([self.version], repair=True)
        self.repair_worker.status_changed.connect(
            lambda v, s: self.status_label.setText(s) if v == self.version else None
        )
        self.repair_worker.version_done.connect(self._on_repair_done)
        self.repair_worker.start()

    def _on_repair_done(self, version: str, success: bool, message: str) -> None:
        self._set_buttons_enabled(True)
        self.status_label.setText("Repaired" if success else "Repair failed")
        if not success:
            QMessageBox.warning(None, APP_NAME, f"Repair failed for {version}: {message}")

    def _uninstall(self) -> None:
        confirm = QMessageBox.question(
            None,
            APP_NAME,
            f"Uninstall {self.version}? This deletes its files permanently.",
        )
        if confirm != QMessageBox.StandardButton.Yes:
            return

        self._set_buttons_enabled(False)
        self.status_label.setText("Uninstalling...")

        self.uninstall_worker = UninstallWorker([self.version])
        self.uninstall_worker.version_done.connect(self._on_uninstall_done)
        self.uninstall_worker.start()

    def _on_uninstall_done(self, version: str, success: bool, message: str) -> None:
        if not success:
            self._set_buttons_enabled(True)
            QMessageBox.warning(None, APP_NAME, f"Uninstall failed for {version}: {message}")
            return
        self.on_changed()  # refresh parent window so the row disappears


class LauncherWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.setFixedSize(460, 380)
        self.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint, False)
        if ICON_PATH.exists():
            self.setWindowIcon(QIcon(str(ICON_PATH)))
        self._build_ui()

    def _build_ui(self) -> None:
        central = QWidget()
        layout = QVBoxLayout()
        layout.setContentsMargins(24, 24, 24, 24)
        layout.setSpacing(6)

        title = QLabel("Korone Studio")
        title.setFont(QFont("Segoe UI", 15, QFont.Weight.DemiBold))
        layout.addLayout(build_header_row(title))

        subtitle = QLabel("Select a version to launch.")
        subtitle.setObjectName("mutedLabel")
        layout.addWidget(subtitle)
        layout.addSpacing(14)

        installed = Paths.installed_versions()
        if not installed:
            layout.addWidget(QLabel("No versions installed yet."))
        else:
            for version in VERSION_URLS:
                if version in installed:
                    row = VersionLaunchRow(version, on_changed=self._open_installer_refresh)
                    row.setSpacing(8)
                    layout.addLayout(row)
                    layout.addSpacing(4)

        layout.addStretch()

        install_more_button = QPushButton("Install More Versions")
        install_more_button.setObjectName("secondaryButton")
        install_more_button.clicked.connect(self._open_installer)
        layout.addWidget(install_more_button)

        central.setLayout(layout)
        self.setCentralWidget(central)

    def _open_installer(self) -> None:
        dialog = InstallerDialog()
        dialog.exec()
        self._open_installer_refresh()

    def _open_installer_refresh(self) -> None:
        self.centralWidget().deleteLater()
        self._build_ui()


def main() -> None:
    _fix_windows_taskbar_icon()
    Paths.studio_root.mkdir(parents=True, exist_ok=True)
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setStyleSheet(APP_STYLESHEET)
    if ICON_PATH.exists():
        app.setWindowIcon(QIcon(str(ICON_PATH)))

    if not Paths.installed_versions():
        dialog = InstallerDialog()
        dialog.exec()
        if not (dialog.proceed_to_launcher and Paths.installed_versions()):
            sys.exit(0)

    window = LauncherWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()