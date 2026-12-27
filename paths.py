"""Runtime resource root: PyInstaller onefile extraction or the source directory."""
import sys
from pathlib import Path

PACKAGE=Path(getattr(sys,'_MEIPASS',None) or Path(__file__).resolve().parent)
