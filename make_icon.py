"""Writes icon.ico (used for the .exe) from the app's built-in icon."""
import sys
from PySide6.QtWidgets import QApplication
import app

qa = QApplication(sys.argv)
ok = app.make_icon().pixmap(256, 256).save("icon.ico", "ICO")
print("icon.ico written" if ok else "failed to write icon.ico")
