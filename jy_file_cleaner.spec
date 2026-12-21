# -*- mode: python ; coding: utf-8 -*-
# PyInstaller specification for JY File Cleaner v2.5.0
# Developer: JYrun

from PyInstaller.utils.win32.versioninfo import (
    FixedFileInfo,
    StringFileInfo,
    StringStruct,
    StringTable,
    VarFileInfo,
    VarStruct,
    VSVersionInfo,
)

app_name = 'JY_File_Cleaner'
package_name = 'JY_File_Cleaner_v2.5.0'
previous_config = 'JY_File_Cleaner_v2.0_Beta.exe.config'
version_info = VSVersionInfo(
    ffi=FixedFileInfo(filevers=(2, 5, 0, 0), prodvers=(2, 5, 0, 0),
                      mask=0x3F, flags=0, OS=0x40004, fileType=1, subtype=0, date=(0, 0)),
    kids=[
        StringFileInfo([StringTable('040904B0', [
            StringStruct('FileDescription', 'JY File Cleaner'),
            StringStruct('FileVersion', '2.5.0'),
            StringStruct('OriginalFilename', app_name + '.exe'),
            StringStruct('ProductName', 'JY File Cleaner'),
            StringStruct('ProductVersion', '2.5.0'),
        ])]),
        VarFileInfo([VarStruct('Translation', [0x0409, 1200])]),
    ],
)

block_cipher = None

a = Analysis(
    ['main.py'],
    pathex=['.'],
    binaries=[],
    datas=[
        ('jy_cleaner/web', 'jy_cleaner/web'),
        (previous_config, '.'),
    ],
    hiddenimports=[
        'webview',
        'webview.platforms.winforms',
        'webview.platforms.edgechromium',
        'clr',
        'pythonnet',
        'clr_loader',
        'cffi',
        'PIL',
        'PIL.Image',
        'PIL.ImageOps',
        'PIL.ExifTags',
        'ttkbootstrap',
        'tkinter',
        'tkinter.ttk',
        'tkinter.filedialog',
        'tkinter.messagebox',
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['unittest', 'tests', 'pytest', 'numpy'],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)
a.datas = [
    (app_name + '.exe.config' if destination == previous_config else destination, source, typecode)
    for destination, source, typecode in a.datas
]

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name=app_name,
    version=version_info,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,  # Clean Windows desktop application
    disable_windowed_traceback=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name=package_name,
)
