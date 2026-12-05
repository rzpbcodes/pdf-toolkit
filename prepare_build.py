"""Generates build inputs: icon.ico and version_info.txt (Windows file properties)."""
import sys

from PySide6.QtWidgets import QApplication

import app
from version import APP_NAME, GITHUB_REPO, __version__

qa = QApplication(sys.argv)
ok = app.make_icon().pixmap(256, 256).save("icon.ico", "ICO")
print("icon.ico written" if ok else "failed to write icon.ico")

nums = (__version__.split(".") + ["0", "0", "0", "0"])[:4]
vt = ", ".join(str(int(n)) for n in nums)
open("version_info.txt", "w", encoding="utf-8").write(f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers=({vt}), prodvers=({vt}), mask=0x3f, flags=0x0, OS=0x40004,
                    fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('040904B0', [
      StringStruct('CompanyName', '{GITHUB_REPO.split("/")[0]}'),
      StringStruct('FileDescription', '{APP_NAME}'),
      StringStruct('FileVersion', '{__version__}'),
      StringStruct('InternalName', '{APP_NAME}'),
      StringStruct('LegalCopyright', 'GNU AGPL-3.0'),
      StringStruct('OriginalFilename', '{APP_NAME}.exe'),
      StringStruct('ProductName', '{APP_NAME}'),
      StringStruct('ProductVersion', '{__version__}')])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
""")
print("version_info.txt written for", __version__)
