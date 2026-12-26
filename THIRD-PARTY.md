# Third-party software

Study Ledger's own code is under the MIT licence (see `LICENSE`). The Windows download also contains:

| Component | Licence | Source |
|---|---|---|
| PySide6, Shiboken6 and Qt 6.12.1 | LGPL 3.0 | <https://code.qt.io/cgit/pyside/pyside-setup.git>, <https://download.qt.io/official_releases/qt/> |
| Qt WebEngine, which includes Chromium | LGPL 3.0 and others | <https://doc.qt.io/qt-6/qtwebengine-licensing.html> |
| Qt PDF, which includes PDFium | LGPL 3.0 and others | <https://doc.qt.io/qt-6/qtpdf-licensing.html> |
| NumPy 2.4.6 | BSD 3-Clause and others | <https://github.com/numpy/numpy> |
| Python 3.11 | PSF Licence | <https://www.python.org/downloads/source/> |
| PyInstaller's starter program | GPL 2.0 with an exception for bundled apps | <https://github.com/pyinstaller/pyinstaller> |

The licence texts are in the `licenses` folder. Qt and PySide6 are used unmodified, as separate files in the
`_internal` folder, so you can replace them with your own builds.
