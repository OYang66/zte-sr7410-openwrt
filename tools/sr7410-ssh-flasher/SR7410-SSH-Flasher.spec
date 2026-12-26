# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_data_files

datas = [
    ('assets/app.ico', 'assets'),
    ('assets/app.png', 'assets'),
    ('assets/UBOOT-B-PREFIX-WEB-6B3.bin', 'assets'),
    ('assets/UBOOT-B-PREFIX-WEB-7B4.bin', 'assets'),
    ('assets/UBOOT-B-PREFIX-WEB-8B4.bin', 'assets'),
]
datas += collect_data_files('customtkinter')


a = Analysis(
    ['main.py'],
    pathex=[],
    binaries=[('assets/sr7410_flash_b', 'assets')],
    datas=datas,
    hiddenimports=['paramiko', 'cryptography', 'nacl', 'bcrypt'],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['matplotlib', 'numpy', 'scipy', 'cv2', 'playwright', 'IPython', 'jedi', 'unicorn', 'capstone', 'frida', 'lxml', 'openpyxl', 'pypdf', 'pypdfium2', 'ziglang'],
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
    name='SR7410-SSH-Flasher',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=['assets/app.ico'],
)
