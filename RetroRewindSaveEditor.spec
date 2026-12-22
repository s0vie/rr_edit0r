# -*- mode: python ; coding: utf-8 -*-
# v2 (PySide6). Build with:  pyinstaller RetroRewindSaveEditor.spec --distpath dist\v2.5.2
# (dist\RetroRewindSaveEditor.exe is the v1 build whose hash was sent to Microsoft -- don't overwrite it)

a = Analysis(
    ['app.py'],
    pathex=[],
    binaries=[],
    datas=[('assets', 'assets')],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        'tkinter', 'PIL',
        'PySide6.QtNetwork', 'PySide6.QtQml', 'PySide6.QtQuick', 'PySide6.QtQuickWidgets',
        'PySide6.QtWebEngineCore', 'PySide6.QtWebEngineWidgets', 'PySide6.QtWebChannel',
        'PySide6.QtMultimedia', 'PySide6.QtCharts', 'PySide6.QtPdf', 'PySide6.QtSvg',
        'PySide6.Qt3DCore', 'PySide6.QtOpenGL', 'PySide6.QtSql', 'PySide6.QtTest',
    ],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='RetroRewindSaveEditor',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,          # UPX-packed Qt DLLs can break, and packing adds AV-heuristic weight
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=['assets\\vhs_Logo.ico'],
    version='version_info.txt',
)
