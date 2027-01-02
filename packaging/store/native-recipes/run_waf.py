# packaging/store/native-recipes/run_waf.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Use the already activated portable Microsoft compiler for the upstream Waf build."""
import os
import sys
from pathlib import Path
native_root = Path(__file__).resolve().parent
bootloader = native_root / 'python-sources' / 'pyinstaller-source' / 'pyinstaller-6.22.3' / 'bootloader'
# activate.ps1 exports CC=cl/CXX=cl for other builds; Waf takes CC verbatim and rejects the
# extensionless 'cl', so let its msvc tool find cl.exe on the activated 14.39 PATH instead.
for name in ('CC', 'CXX', 'LD'):
    os.environ.pop(name, None)
os.chdir(bootloader)
sys.path.insert(0, str(bootloader))
from waflib.Tools import msvc
from waflib.Configure import ConfigurationContext
from waflib import Scripting

def portable_msvc(self):
    return ('msvc', '17.9', os.environ['PATH'].split(';'),
            os.environ['INCLUDE'].split(';'), os.environ['LIB'].split(';'), 'amd64')

ConfigurationContext.detect_msvc = portable_msvc
Scripting.waf_entry_point(str(bootloader), '2.0.20', str(bootloader))
