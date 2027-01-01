# packaging/store/native-recipes/build-mupdf-binding.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Rebuild the MuPDF Python binding against the unchanged older-toolset engine."""
import os,sys,shutil,types
from pathlib import Path
root=Path('R:/')
source=root/'mupdf-1.28.2-source'
original=Path(os.environ['CALLIMACHUS_ORIGINAL_PYMUPDF'])
engine_dir=source/'platform/win32/x64/Release'
engine_dir.mkdir(parents=True,exist_ok=True)
for name in ('mupdfcpp64.lib','libmuthreads.lib'):
    shutil.copy2(original/'mupdf-devel/lib'/name,engine_dir/name)
build_dir=source/'build/shared-tesseract-release-Py_LIMITED_API_0x030d0000-x64-py3.13'
build_dir.mkdir(parents=True,exist_ok=True)
shutil.copy2(original/'mupdfcpp64.dll',build_dir/'mupdfcpp64.dll')
noop=root/'mupdf-portable-vcvars.cmd'
noop.write_text('@echo off\nexit /b 0\n')
vc=Path(os.environ['VCToolsInstallDir'])/'bin/Hostx64/x64'
vs=types.SimpleNamespace(vcvars=str(noop),cl=str(vc/'cl.exe'),link=str(vc/'link.exe'),devenv=str(root/'unused-devenv.exe'),year=2022,grade='Portable',version='14.39.33519')
# MuPDF 1.28.2 moved wdev into pipcl and calls autovenv.enter(), which would create a venv and
# pip-install pipcl from the network. Use the pinned bootstrap pipcl and stay in this interpreter.
bootstrap_site=root/'bootstrap/Lib/site-packages'
sys.path.insert(0,str(bootstrap_site))
sys.path.insert(0,str(source/'scripts'))
import pipcl
if Path(pipcl.__file__).resolve().parent.parent!=bootstrap_site.resolve():
    raise RuntimeError(f'pipcl must come from the pinned bootstrap: {pipcl.__file__}')
if (source/'scripts/wdev.py').exists():
    raise RuntimeError('Unexpected scripts/wdev.py in MuPDF 1.28.2 source')
import autovenv
autovenv.enter=lambda *args,**kwargs:None
pipcl.wdev.WindowsVS=lambda *args,**kwargs:vs
pipcl.wdev.windows_vs=lambda *args,**kwargs:vs
# MuPDF 1.28.2 sets win32_infix only inside action '1' (the devenv engine build we skip because the
# engine is reused), so actions '023' hit UnboundLocalError. Load wrap/__main__.py with that one
# assignment added in memory; the extracted source stays unchanged. vs_upgrade is false, so 'win32'.
import importlib.util
import wrap
wrap_main=source/'scripts/wrap/__main__.py'
wrap_text=wrap_main.read_text(encoding='utf-8')
libdir_line="                    libdir = f'{build_dirs.dir_mupdf}/platform/{win32_infix}/'\n"
if wrap_text.count(libdir_line)!=1:
    raise RuntimeError('MuPDF wrap libdir line not found exactly once')
wrap_text=wrap_text.replace(libdir_line,"                    win32_infix = _windows_vs_upgrade( vs_upgrade, build_dirs, devenv)\n"+libdir_line)
wrap_spec=importlib.util.spec_from_file_location('wrap.__main__',wrap_main)
upstream=importlib.util.module_from_spec(wrap_spec)
sys.modules['wrap.__main__']=upstream
exec(compile(wrap_text,str(wrap_main),'exec'),upstream.__dict__)
os.chdir(source)
sys.argv=[str(source/'scripts/mupdfwrap.py'),'-d',str(build_dir),'--swig',str(root/'bootstrap/Scripts/swig.exe'),'-b','-f','023']
upstream.main()
print('MuPDF Python binding build completed:',build_dir)
