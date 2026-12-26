from __future__ import annotations

import sys

from PySide6.QtWidgets import QApplication, QHBoxLayout, QLabel

import legacy_app as ui
from rust_bridge import install_backend
from web_ui import WebUXMixin
from unified_photo import UnifiedPhotoEditor
from activity_ui import ActivityUXMixin


class FounderWindow(ActivityUXMixin, WebUXMixin, ui.MediaFinderApp):
    def __init__(self) -> None:
        ui.PhotoEditorPage = UnifiedPhotoEditor
        super().__init__()
        self.top_brand = []
        for label in self.findChildren(QLabel):
            if label.text() == "Photo Founder":
                parent = label.parentWidget()
                layout = parent.layout() if parent else None
                if isinstance(layout, QHBoxLayout):
                    self.top_brand.append(label)
                    index = layout.indexOf(label)
                    if index > 0:
                        previous = layout.itemAt(index-1).widget()
                        if isinstance(previous, QLabel) and previous.pixmap() is not None:
                            self.top_brand.append(previous)
                    break
        self.stack.currentChanged.connect(self.update_brand_visibility)
        self.update_brand_visibility(self.stack.currentIndex())
        self.install_activity_ui()

    def update_brand_visibility(self, page: int) -> None:
        for widget in self.top_brand:
            widget.setVisible(page != 0)

def main() -> int:
    install_backend(ui)
    app = QApplication(sys.argv)
    app.setApplicationName("Photo Founder")
    app.setWindowIcon(ui.QIcon(ui.ICON_PATH))
    window = FounderWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())


