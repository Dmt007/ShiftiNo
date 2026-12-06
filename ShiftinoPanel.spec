# -*- mode: python ; coding: utf-8 -*-


a = Analysis(
    ['start_shiftino_panel.py'],
    pathex=[],
    binaries=[],
    datas=[
        ('shifts-template (3).xlsx', '.'),
        ('shiftino_platform/schema.sql', 'shiftino_platform'),
        ('shiftino_platform/assets/shiftino-logo.png', 'shiftino_platform/assets'),
        ('shiftino_platform/assets/navigation.svg', 'shiftino_platform/assets'),
        ('shiftino_platform/assets/shiftino-warning-sms-template.xlsx', 'shiftino_platform/assets'),
        ('shiftino_platform/assets/sms-test-contact.json', 'shiftino_platform/assets'),
    ],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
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
    name='ShiftinoPanel',
    icon='shiftino_platform/assets/shiftino-logo.png',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
