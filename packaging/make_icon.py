"""Write build/portwarren.ico from the SVG, for the Windows program and installer."""
from pathlib import Path

from PySide6.QtGui import QGuiApplication, QImage

app = QGuiApplication([])
Path("build").mkdir(exist_ok=True)
image = QImage("portwarren/assets/portwarren.svg").scaled(256, 256)
if not image.save("build/portwarren.ico", "ICO"):
    raise SystemExit("could not write the icon")
