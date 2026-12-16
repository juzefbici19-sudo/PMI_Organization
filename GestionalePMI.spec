# Ricetta di PyInstaller per creare GestionalePMI.exe (si usa con CREA_ESEGUIBILE.bat).
from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, collect_submodules

a = Analysis(
    ["avvia.py"],
    datas=[("gestionale/templates", "gestionale/templates"), ("gestionale/schema.sql", "gestionale"),
           ("gestionale/static", "gestionale/static"),
           ("gestionale/cataloghi_dati", "gestionale/cataloghi_dati")]    # cataloghi inclusi (es. PE75TT HI)
          + collect_data_files("pypdfium2") + collect_data_files("pypdfium2_raw"),   # lettura dei PDF dei cataloghi
    binaries=collect_dynamic_libs("pypdfium2_raw"),
    hiddenimports=collect_submodules("gestionale") + collect_submodules("waitress"),
    excludes=["pytest", "tkinter"],
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, a.binaries, a.datas, name="GestionalePMI", console=True, upx=False)
