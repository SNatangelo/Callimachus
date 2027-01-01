[CmdletBinding()]
param(
    [ValidateSet('All', 'Bootstrap', 'OpenSSL', 'OpenSSLCPython', 'CPython', 'Qt', 'PySide', 'NativeWheels', 'Lingua', 'MuPDF', 'ONNXRuntime', 'PyInstaller', 'FinalInventory')]
    [string[]]$Stage = @('All'),
    [switch]$Build,
    [string]$NativeRoot,
    [string]$ToolsRoot,
    [string]$VsRoot,
    [string]$SdkRoot,
    [string]$BootstrapPython,
    [string]$Perl,
    [string]$RustRoot,
    [string]$NasmRoot,
    [string]$LLVMRoot,
    [string]$QualifiedSecurityWheels
)

$ErrorActionPreference = 'Stop'

$frameworkRuntimeManifest = Get-Content -LiteralPath (Join-Path $PSScriptRoot 'framework-runtime-manifest.json') -Raw | ConvertFrom-Json
$frameworkRuntimeExclusions = @($frameworkRuntimeManifest.dlls | ForEach-Object { [IO.Path]::GetFileName($_.appx_path) }) -join ';'

$projectRoot = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '../../..'))
if (-not $NativeRoot) { $NativeRoot = Join-Path $projectRoot 'build/desktop/native-14.40' }
$NativeRoot = [IO.Path]::GetFullPath($NativeRoot)
if (-not $ToolsRoot) { $ToolsRoot = Join-Path $projectRoot 'build/store-tools' }
$ToolsRoot = [IO.Path]::GetFullPath($ToolsRoot)

if (-not $VsRoot -and (Test-Path -LiteralPath (Join-Path $ToolsRoot 'vs-build-tools/VC/Tools/MSVC/14.39.33519'))) {
    $VsRoot = Join-Path $ToolsRoot 'vs-build-tools'
}
if (-not $SdkRoot) {
    $SdkRoot = Join-Path $ToolsRoot 'windows-sdk-headers-libs/Windows Kits/10'
}
if (-not $Perl) {
    $Perl = Join-Path $ToolsRoot 'strawberry-perl/perl/bin/perl.exe'
}
if (-not $RustRoot) {
    $RustRoot = Join-Path $ToolsRoot 'rust-1.85/prefix'
}
if (-not $NasmRoot) {
    $NasmRoot = Join-Path $ToolsRoot 'nasm/nasm-3.02'
}
if (-not $LLVMRoot) {
    $LLVMRoot = Join-Path $ToolsRoot 'qt-build-tools/clang/libclang'
}
# The pinned Qt libclang 18.1.7 archive is a static LLVM build: shiboken links the CMake
# libclang target (lib/libclang.lib), and PySide copies bin/libclang.dll only on ARM64.
$llvmStaticInputs = @((Join-Path $LLVMRoot 'lib/libclang.lib'), (Join-Path $LLVMRoot 'lib/cmake/clang/ClangConfig.cmake'), (Join-Path $LLVMRoot 'include/clang-c/Index.h'))
if (-not $BootstrapPython) {
    $BootstrapPython = Join-Path $ToolsRoot 'python-3.13.15/tools/python.exe'
}

$scriptRoot = $NativeRoot
$sourceRoot = Join-Path $NativeRoot 'python-sources'
$wheelsRoot = Join-Path $NativeRoot 'wheels'
$logRoot = Join-Path $NativeRoot 'logs/native-rebuild'
$pythonRoot = Join-Path $NativeRoot 'Python-3.13.15'
$bootstrapPythonExe = Join-Path $NativeRoot 'bootstrap/Scripts/python.exe'
$buildPythonExe = Join-Path $pythonRoot 'PCbuild/amd64/python.exe'
$finalPythonExe = Join-Path $NativeRoot 'final-venv/Scripts/python.exe'
$cmakeExe = Join-Path $NativeRoot 'bootstrap/Lib/site-packages/cmake/data/bin/cmake.exe'
$ninjaExe = Join-Path $NativeRoot 'bootstrap/Scripts/ninja.exe'
$delvewheelExe = Join-Path $NativeRoot 'bootstrap/Scripts/delvewheel.exe'
$frameworkStageScript = Join-Path $NativeRoot 'stage-framework-runtime.py'
$frameworkAppx = Join-Path $ToolsRoot 'vclibs-desktop-14.51/Microsoft.VCLibs.x64.14.00.Desktop.appx'
$script:createdRDrive = $false

function Get-ToolPath {
    param([string]$Name)
    $vs = $env:CALLIMACHUS_VS_ROOT
    if (-not $vs) { $vs = $VsRoot }
    if ($vs) {
        $standard = switch ($Name) {
            'cl' { Join-Path $vs 'VC/Tools/MSVC/14.39.33519/bin/Hostx64/x64/cl.exe' }
            'link' { Join-Path $vs 'VC/Tools/MSVC/14.39.33519/bin/Hostx64/x64/link.exe' }
            'nmake' { Join-Path $vs 'VC/Tools/MSVC/14.39.33519/bin/Hostx64/x64/nmake.exe' }
            'msbuild' { Join-Path $vs 'MSBuild/Current/Bin/MSBuild.exe' }
            'vctargets' { Join-Path $vs 'MSBuild/Microsoft/VC/v170' }
        }
        if (Test-Path -LiteralPath $standard) { return $standard }
    }
    $portable = switch ($Name) {
        'cl' { Join-Path $ToolsRoot 'msvc-14.39/VC/Tools/MSVC/14.39.33519/bin/Hostx64/x64/cl.exe' }
        'link' { Join-Path $ToolsRoot 'msvc-14.39/VC/Tools/MSVC/14.39.33519/bin/Hostx64/x64/link.exe' }
        'nmake' { Join-Path $ToolsRoot 'msvc-14.39/VC/Tools/MSVC/14.39.33519/bin/Hostx64/x64/nmake.exe' }
        'msbuild' { Join-Path $ToolsRoot 'msbuild-portable/packages/Microsoft.Build/Contents/MSBuild/Current/Bin/MSBuild.exe' }
        'vctargets' { Join-Path $ToolsRoot 'msbuild-portable/layout/Microsoft/VC/v170' }
    }
    return $portable
}

function Write-Plan {
    param([string]$Label, [string]$Executable, [string[]]$Arguments, [string]$WorkingDirectory)
    $display = (@($Executable) + @($Arguments)) -join ' '
    Write-Output ("PLAN [{0}] (cwd: {1}) {2}" -f $Label, $WorkingDirectory, $display)
}

function Invoke-Logged {
    param([string]$Label, [string]$Executable, [string[]]$Arguments, [string]$WorkingDirectory)
    Write-Plan -Label $Label -Executable $Executable -Arguments $Arguments -WorkingDirectory $WorkingDirectory
    if (-not $Build) { return }
    if (-not (Test-Path -LiteralPath $Executable)) { throw "Required executable is missing for ${Label}: $Executable" }
    if (-not (Test-Path -LiteralPath $WorkingDirectory)) { throw "Required working directory is missing for ${Label}: $WorkingDirectory" }
    New-Item -ItemType Directory -Force -Path $logRoot | Out-Null
    $safeLabel = $Label -replace '[^A-Za-z0-9_.-]', '-'
    $logPath = Join-Path $logRoot ("{0}-{1:yyyyMMdd-HHmmss-fff}.log" -f $safeLabel, (Get-Date))
    Push-Location $WorkingDirectory
    # Windows PowerShell 5.1 turns any redirected native stderr line into a terminating error under 'Stop';
    # tools such as nmake write diagnostics there on success, so the exit code is the failure signal.
    $savedPreference = $ErrorActionPreference
    try {
        $ErrorActionPreference = 'Continue'
        & $Executable @Arguments 2>&1 | ForEach-Object { "$_" } | Tee-Object -FilePath $logPath
        $exitCode = $LASTEXITCODE
        $ErrorActionPreference = $savedPreference
        if ($null -eq $exitCode) { $exitCode = 0 }
        if ($exitCode -ne 0) { throw "$Label failed with exit code $exitCode; see $logPath" }
    }
    finally {
        $ErrorActionPreference = $savedPreference
        Pop-Location
    }
}

function Invoke-Python {
    param([string]$Label, [string]$Python, [string[]]$Arguments, [string]$WorkingDirectory)
    Invoke-Logged -Label $Label -Executable $Python -Arguments $Arguments -WorkingDirectory $WorkingDirectory
}

function Invoke-PowerShellScript {
    param([string]$Label, [string]$Script, [string[]]$Arguments)
    $shell = (Get-Command powershell.exe -ErrorAction Stop).Source
    Invoke-Logged -Label $Label -Executable $shell -Arguments (@('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $Script) + $Arguments) -WorkingDirectory $projectRoot
}

function Assert-Inputs {
    param([string[]]$Paths)
    if (-not $Build) {
        foreach ($path in $Paths) { Write-Output "PLAN preflight input: $path" }
        return
    }
    foreach ($path in $Paths) {
        if (-not (Test-Path -LiteralPath $path)) { throw "Required source or generated input is missing: $path" }
    }
}

function Set-ToolEnvironment {
    if (-not $Build) { return }
    foreach ($path in @($projectRoot, $NativeRoot, $ToolsRoot)) {
        $resolved = [IO.Path]::GetFullPath($path)
        $prefix = $projectRoot.TrimEnd('\', '/') + [IO.Path]::DirectorySeparatorChar
        if (-not [string]::Equals($resolved, $projectRoot, [StringComparison]::OrdinalIgnoreCase) -and
            -not $resolved.StartsWith($prefix, [StringComparison]::OrdinalIgnoreCase)) {
            throw "Build paths must remain inside this checkout: $resolved"
        }
    }
    $env:CALLIMACHUS_PROJECT_ROOT = $projectRoot
    $env:CALLIMACHUS_TOOLS_ROOT = $ToolsRoot
    if ($VsRoot) { $env:CALLIMACHUS_VS_ROOT = [IO.Path]::GetFullPath($VsRoot) }
    else { Remove-Item Env:CALLIMACHUS_VS_ROOT -ErrorAction SilentlyContinue }
    if ($SdkRoot) { $env:CALLIMACHUS_SDK_ROOT = [IO.Path]::GetFullPath($SdkRoot) }
    else { Remove-Item Env:CALLIMACHUS_SDK_ROOT -ErrorAction SilentlyContinue }
    $env:CALLIMACHUS_NATIVE_ROOT = $NativeRoot
    $activation = Join-Path $scriptRoot 'activate.ps1'
    Assert-Inputs @($activation)
    . $activation -ProjectRoot $projectRoot -NativeRoot $NativeRoot -ToolsRoot $ToolsRoot -VsRoot $VsRoot -SdkRoot $SdkRoot
    $env:PATH = @(
        (Split-Path -Parent $Perl),
        (Join-Path $RustRoot 'bin'),
        $NasmRoot,
        (Join-Path $LLVMRoot 'bin'),
        $env:PATH
    ) -join ';'
    $env:RUSTUP_HOME = Join-Path $NativeRoot 'rustup-home'
    $env:CARGO_HOME = Join-Path $NativeRoot 'cargo-home'
    $env:CARGO_TARGET_DIR = Join-Path $NativeRoot 'cargo-target'
    $env:LLVM_INSTALL_DIR = $LLVMRoot
    $env:CALLIMACHUS_VCLIBS_RUNTIME = Join-Path $NativeRoot 'framework-runtime'

    $cl = Get-ToolPath 'cl'
    $link = Get-ToolPath 'link'
    $msbuild = Get-ToolPath 'msbuild'
    foreach ($tool in @(@{ Path = $cl; Version = '^19\.39\.33523(?:\.|$)' },
                         @{ Path = $link; Version = '^14\.39\.33523(?:\.|$)' })) {
        if (-not (Test-Path -LiteralPath $tool.Path)) { throw "Pinned MSVC tool is missing: $($tool.Path)" }
        $version = (Get-Item -LiteralPath $tool.Path).VersionInfo.FileVersion
        if ($version -notmatch $tool.Version) { throw "Pinned MSVC version required; expected $($tool.Version), found $version at $($tool.Path)" }
    }
    $nasmExe = Join-Path $NasmRoot 'nasm.exe'
    if (-not (Test-Path -LiteralPath $nasmExe)) { throw "Pinned NASM executable is missing: $nasmExe" }
    $nasmVersion = & $nasmExe -v 2>&1
    if ($LASTEXITCODE -ne 0 -or ($nasmVersion -join "`n") -notmatch '^NASM version 3\.02(?:\s|$)') {
        throw "NASM 3.02 is required; found '$($nasmVersion -join ' ')' at $nasmExe"
    }
    # The NuGet SDK recovered by prepare_tools.py keeps libraries at the SDK root; a standard install uses Lib/<version>.
    $sdkLibRoot = Join-Path $SdkRoot 'Lib/10.0.26100.0'
    if (-not (Test-Path -LiteralPath (Join-Path $sdkLibRoot 'um/x64/kernel32.lib'))) { $sdkLibRoot = $SdkRoot }
    foreach ($path in @($cl, $link, $msbuild,
                        (Join-Path $NasmRoot 'nasm.exe'),
                        (Join-Path $SdkRoot 'Include/10.0.26100.0/ucrt/stdlib.h'),
                        (Join-Path $sdkLibRoot 'ucrt/x64/ucrt.lib'),
                        (Join-Path $sdkLibRoot 'um/x64/kernel32.lib'))) {
        if (-not (Test-Path -LiteralPath $path)) { throw "Required public build tool/input is missing: $path" }
    }
}

function Ensure-RDrive {
    if (-not $Build) {
        Write-Output "PLAN [workspace-drive] ensure R: maps to $NativeRoot before OpenCV, MuPDF, or ONNX Runtime."
        return
    }
    $entries = @(& subst.exe) | Where-Object { $_ -match '^R:' }
    if ($entries.Count -gt 1) { throw 'R: has more than one existing DOS-device mapping.' }
    if ($entries.Count -eq 1) {
        $actual = ($entries[0] -split '=>', 2)[1].Trim()
        if (-not [string]::Equals([IO.Path]::GetFullPath($actual), $NativeRoot, [StringComparison]::OrdinalIgnoreCase)) {
            throw "R: already maps to another directory ($actual); refusing to overwrite it."
        }
        return
    }
    & subst.exe R: $NativeRoot
    if ($LASTEXITCODE -ne 0) { throw "Could not map R: to $NativeRoot" }
    $script:createdRDrive = $true
}

function Get-Qt612Arguments {
    param([string]$RecipePython)
    $vs = $env:CALLIMACHUS_VS_ROOT
    if (-not $vs) { $vs = $VsRoot }
    if (-not $vs) { $vs = Join-Path $ToolsRoot 'vs-build-tools' }
    return @(
        '--vs', $vs, '--sdk', $SdkRoot, '--cmake', $cmakeExe, '--ninja', $ninjaExe,
        '--python', $RecipePython, '--perl', $Perl, '--clang', $LLVMRoot,
        '--qt', 'R:/qt-sources/qt-everywhere-src-6.12.1',
        '--pdf', 'R:/qt-sources/qtwebengine-everywhere-src-6.140.1',
        '--pyside', 'R:/qt-sources/pyside-setup-everywhere-src-6.12.1',
        '--build', 'R:/qt612-build', '--prefix', 'R:/qt-install'
    )
}

function Stage-FrameworkRuntime {
    $manifestPath = Join-Path $scriptRoot 'framework-runtime-manifest.json'
    $toolManifestPath = Join-Path $projectRoot 'packaging/store/tool-inputs.json'
    Assert-Inputs @($frameworkStageScript, $manifestPath, $frameworkAppx, $toolManifestPath)
    if ($Build) {
        $expected = (Get-Content -LiteralPath $manifestPath -Raw | ConvertFrom-Json).appx_sha256
        $actual = (Get-FileHash -LiteralPath $frameworkAppx -Algorithm SHA256).Hash.ToLowerInvariant()
        if ($actual -ne $expected.ToLowerInvariant()) { throw "VCLibs Appx SHA256 mismatch: expected $expected, got $actual" }
        $stageDirectory = Join-Path (Split-Path -Parent $NativeRoot) 'tools/vclibs-desktop-14.51'
        New-Item -ItemType Directory -Force -Path $stageDirectory | Out-Null
        $stagedAppx = Join-Path $stageDirectory 'Microsoft.VCLibs.x64.14.00.Desktop.appx'
        if (-not (Test-Path -LiteralPath $stagedAppx)) {
            Copy-Item -LiteralPath $frameworkAppx -Destination $stagedAppx
        }
        elseif ((Get-FileHash -LiteralPath $stagedAppx -Algorithm SHA256).Hash.ToLowerInvariant() -ne $expected.ToLowerInvariant()) {
            throw "Existing staged VCLibs Appx has the wrong SHA256: $stagedAppx"
        }
        $toolManifest = Get-Content -LiteralPath $toolManifestPath -Raw | ConvertFrom-Json
        foreach ($auditInput in $toolManifest.framework_audit_inputs) {
            $source = Join-Path (Join-Path $ToolsRoot 'vclibs-desktop-14.51') $auditInput.filename
            $target = Join-Path $stageDirectory $auditInput.filename
            if (-not (Test-Path -LiteralPath $source)) { throw "Required VCLibs audit input is missing: $source" }
            $inputHash = (Get-FileHash -LiteralPath $source -Algorithm SHA256).Hash.ToLowerInvariant()
            if ($inputHash -ne $auditInput.sha256.ToLowerInvariant()) { throw "VCLibs audit input SHA256 mismatch: $source" }
            if (-not (Test-Path -LiteralPath $target)) { Copy-Item -LiteralPath $source -Destination $target }
            elseif ((Get-FileHash -LiteralPath $target -Algorithm SHA256).Hash.ToLowerInvariant() -ne $auditInput.sha256.ToLowerInvariant()) {
                throw "Existing staged VCLibs audit input has the wrong SHA256: $target"
            }
        }
        $appxInPlace = Join-Path $NativeRoot 'framework-runtime-manifest.json'
        if (-not (Test-Path -LiteralPath $appxInPlace)) { throw "Native recipe manifest is missing: $appxInPlace" }
        $python = if (Test-Path -LiteralPath $bootstrapPythonExe) { $bootstrapPythonExe } else { $BootstrapPython }
        Invoke-Python -Label 'stage-framework-runtime' -Python $python -Arguments @($frameworkStageScript) -WorkingDirectory $NativeRoot
    }
    else {
        Write-Output "PLAN [stage-framework-runtime] verify $frameworkAppx against $manifestPath, stage under build/desktop/tools, then copy pinned DLLs into the CPython/final environment."
    }
}

function Ensure-RustEnvironment {
    if (-not $Build) {
        Write-Output "PLAN [rust-toolchain] require rustc.exe and cargo.exe under $(Join-Path $RustRoot 'bin') (Rust 1.85.0)."
        return
    }
    $rustc = Join-Path $RustRoot 'bin/rustc.exe'
    $version = & $rustc --version
    if ($LASTEXITCODE -ne 0 -or $version -notmatch '^rustc 1\.85\.0 \(') { throw "Rust 1.85.0 is required; found '$version' at $rustc" }
}

function Ensure-BootstrapPython {
    if (-not $Build) {
        Write-Output ("PLAN [BootstrapPython] create {0} from the pinned public Python 3.13.15 host package; then install pinned native build tools" -f $bootstrapPythonExe)
        return
    }
    if (-not (Test-Path -LiteralPath $BootstrapPython)) {
        throw "Pinned public bootstrap Python is missing: $BootstrapPython. Run prepare_tools.py first."
    }
    $hostVersion = & $BootstrapPython -c "import sys; print('.'.join(map(str, sys.version_info[:3])))"
    if ($LASTEXITCODE -ne 0 -or $hostVersion.Trim() -ne '3.13.15') { throw "Bootstrap host must be CPython 3.13.15, found '$hostVersion'" }
    if (-not (Test-Path -LiteralPath $bootstrapPythonExe)) {
        Invoke-Logged -Label 'create-bootstrap-venv' -Executable $BootstrapPython -Arguments @('-m', 'venv', (Join-Path $NativeRoot 'bootstrap')) -WorkingDirectory $NativeRoot
    }
    $version = & $bootstrapPythonExe -c "import sys; print('.'.join(map(str, sys.version_info[:3])))"
    if ($LASTEXITCODE -ne 0 -or $version.Trim() -ne '3.13.15') { throw "Native build bootstrap Python must be 3.13.15, found '$version'" }
}

function Run-Stage {
    param([string]$Name)
    Write-Output "=== Stage: $Name ==="
    switch ($Name) {
        'Bootstrap' {
            Ensure-BootstrapPython
            $cmakeWheel = Join-Path $ToolsRoot '_downloads/cmake-4.4.4-py3-none-win_amd64.whl'
            $ninjaWheel = Join-Path $ToolsRoot '_downloads/ninja-1.13.2-py3-none-win_amd64.whl'
            $pipBootstrap = Join-Path $projectRoot 'packaging/bootstrap_pip.py'
            Assert-Inputs @($cmakeWheel, $ninjaWheel, (Join-Path $NativeRoot 'bootstrap-requirements.txt'), (Join-Path $NativeRoot 'bootstrap-lock.txt'), $pipBootstrap)
            Invoke-Python -Label 'secure-bootstrap-pip' -Python $bootstrapPythonExe -Arguments @($pipBootstrap) -WorkingDirectory $projectRoot
            Invoke-Python -Label 'install-hash-verified-cmake-ninja' -Python $bootstrapPythonExe -Arguments @('-m', 'pip', 'install', '--disable-pip-version-check', '--no-input', '--no-index', '--no-deps', $cmakeWheel, $ninjaWheel) -WorkingDirectory $NativeRoot
            Invoke-Python -Label 'bootstrap-pinned-native-build-tools' -Python $bootstrapPythonExe -Arguments @('-m', 'pip', 'install', '--disable-pip-version-check', '--no-input', '--only-binary=:all:', '--require-hashes', '-r', (Join-Path $NativeRoot 'bootstrap-lock.txt')) -WorkingDirectory $NativeRoot
            Invoke-Python -Label 'audit-bootstrap-dependencies' -Python $bootstrapPythonExe -Arguments @((Join-Path $projectRoot 'packaging/dependency_audit.py'), '--report', (Join-Path $logRoot 'bootstrap-dependency-audit.json')) -WorkingDirectory $projectRoot
            foreach ($tool in @(
                @{ Name = 'cmake'; Path = $cmakeExe; Arguments = @('--version'); Pattern = '^cmake version 4\.4\.4(?:\s|$)' },
                @{ Name = 'ninja'; Path = $ninjaExe; Arguments = @('--version'); Pattern = '^1\.13\.2\.git\.kitware\.jobserver-pipe-1$' },
                @{ Name = 'maturin'; Path = (Join-Path $NativeRoot 'bootstrap/Scripts/maturin.exe'); Arguments = @('--version'); Pattern = '^maturin 1\.15\.0$' },
                @{ Name = 'swig'; Path = (Join-Path $NativeRoot 'bootstrap/Scripts/swig.exe'); Arguments = @('-version'); Pattern = 'SWIG Version 4\.4\.1' }
            )) {
                if (-not $Build) {
                    Write-Output "PLAN version gate: $($tool.Name) $($tool.Pattern) at $($tool.Path)"
                    continue
                }
                if (-not (Test-Path -LiteralPath $tool.Path)) { throw "Pinned $($tool.Name) executable is missing: $($tool.Path)" }
                $reported = & $tool.Path @($tool.Arguments) 2>&1
                if ($LASTEXITCODE -ne 0 -or ($reported -join "`n") -notmatch $tool.Pattern) { throw "Unexpected $($tool.Name) build tool version: $($reported -join ' ')" }
            }
        }
        'OpenSSL' {
            $opensslSource = Join-Path $NativeRoot 'openssl-4.1.1'
            $opensslBuild = Join-Path $NativeRoot 'openssl-build'
            $opensslInstall = Join-Path $NativeRoot 'openssl-install'
            $perlExe = $Perl
            $nmakeExe = Get-ToolPath 'nmake'
            Assert-Inputs @((Join-Path $opensslSource 'Configure'), $perlExe, $nmakeExe)
            if ($Build) { New-Item -ItemType Directory -Force -Path $opensslBuild | Out-Null }
            $prefixArgs = @("--prefix=$opensslInstall", '--libdir=.', "--openssldir=$(Join-Path $opensslInstall 'ssl')")
            Invoke-Logged -Label 'openssl-configure' -Executable $perlExe -Arguments (@((Join-Path $opensslSource 'Configure'), 'VC-WIN64A', 'no-shared', 'no-module', 'no-asm', 'no-tests') + $prefixArgs) -WorkingDirectory $opensslBuild
            Invoke-Logged -Label 'openssl-depend' -Executable $nmakeExe -Arguments @('depend') -WorkingDirectory $opensslBuild
            Invoke-Logged -Label 'openssl-build-libs' -Executable $nmakeExe -Arguments @('build_libs') -WorkingDirectory $opensslBuild
            # OpenSSL 4 makes install_sw depend on the command-line programs; install_dev installs only headers and the static libraries.
            Invoke-Logged -Label 'openssl-install-static' -Executable $nmakeExe -Arguments @('install_dev') -WorkingDirectory $opensslBuild
            Assert-Inputs @((Join-Path $opensslInstall 'include/openssl/ssl.h'), (Join-Path $opensslInstall 'libcrypto.lib'), (Join-Path $opensslInstall 'libssl.lib'))
        }
        'OpenSSLCPython' {
            # CPython 3.13.15's _ssl uses TLS version methods removed in OpenSSL 4, so CPython
            # links the pinned OpenSSL 3.5.10 LTS statically; cryptography keeps OpenSSL 4.1.1.
            $opensslSource = Join-Path $NativeRoot 'openssl-3.5.10'
            $opensslBuild = Join-Path $NativeRoot 'openssl35-build'
            $opensslInstall = Join-Path $NativeRoot 'openssl35-install'
            $perlExe = $Perl
            $nmakeExe = Get-ToolPath 'nmake'
            Assert-Inputs @((Join-Path $opensslSource 'Configure'), $perlExe, $nmakeExe)
            if ($Build) { New-Item -ItemType Directory -Force -Path $opensslBuild | Out-Null }
            $prefixArgs = @("--prefix=$opensslInstall", '--libdir=.', "--openssldir=$(Join-Path $opensslInstall 'ssl')")
            Invoke-Logged -Label 'openssl35-configure' -Executable $perlExe -Arguments (@((Join-Path $opensslSource 'Configure'), 'VC-WIN64A', 'no-shared', 'no-module', 'no-asm', 'no-tests') + $prefixArgs) -WorkingDirectory $opensslBuild
            Invoke-Logged -Label 'openssl35-depend' -Executable $nmakeExe -Arguments @('depend') -WorkingDirectory $opensslBuild
            Invoke-Logged -Label 'openssl35-build-libs' -Executable $nmakeExe -Arguments @('build_libs') -WorkingDirectory $opensslBuild
            Invoke-Logged -Label 'openssl35-install-static' -Executable $nmakeExe -Arguments @('install_dev') -WorkingDirectory $opensslBuild
            Assert-Inputs @((Join-Path $opensslInstall 'include/openssl/ssl.h'), (Join-Path $opensslInstall 'libcrypto.lib'), (Join-Path $opensslInstall 'libssl.lib'))
            if ($Build -and -not (Select-String -LiteralPath (Join-Path $opensslInstall 'include/openssl/opensslv.h') -SimpleMatch -Quiet -Pattern '# define OPENSSL_FULL_VERSION_STR "3.5.10"')) {
                throw 'openssl35-install is not OpenSSL 3.5.10'
            }
        }
        'CPython' {
            Ensure-BootstrapPython
            $pcbuild = Join-Path $pythonRoot 'PCbuild'
            Assert-Inputs @((Join-Path $pcbuild 'get_externals.bat'), (Join-Path $pythonRoot 'PC/pyconfig.h.in'), (Join-Path $NativeRoot 'openssl35-install/libcrypto.lib'), $frameworkStageScript, $frameworkAppx)
            Stage-FrameworkRuntime
            $previousExternals = $env:EXTERNALS_DIR
            if ($Build) { $env:EXTERNALS_DIR = Join-Path $pythonRoot 'externals' }
            try {
                Invoke-Logged -Label 'cpython-get-externals' -Executable (Join-Path $pcbuild 'get_externals.bat') -Arguments @('--python', $bootstrapPythonExe, '--no-openssl', '--no-tkinter') -WorkingDirectory $pcbuild
            }
            finally { if ($Build) { $env:EXTERNALS_DIR = $previousExternals } }
            $cpythonArgs = @('-Build', '-NativeRoot', $NativeRoot, '-ToolsRoot', $ToolsRoot, '-ProjectRoot', $projectRoot, '-SdkRoot', $SdkRoot, '-VCLibsRuntime', (Join-Path $NativeRoot 'framework-runtime'))
            if ($VsRoot) { $cpythonArgs += @('-VsRoot', $VsRoot) }
            Invoke-PowerShellScript -Label 'cpython-build' -Script (Join-Path $scriptRoot 'cpython-build.ps1') -Arguments $cpythonArgs
            if ($Build) {
                $include = Join-Path $pythonRoot 'Include'
                $libs = Join-Path $pythonRoot 'libs'
                New-Item -ItemType Directory -Force -Path $include, $libs | Out-Null
                # CPython 3.13 generates pyconfig.h from PC/pyconfig.h.in into the build output directory.
                $generatedPyconfig = Join-Path $pcbuild 'amd64/pyconfig.h'
                Assert-Inputs @($generatedPyconfig)
                Copy-Item -LiteralPath $generatedPyconfig -Destination (Join-Path $include 'pyconfig.h') -Force
                foreach ($name in @('python313.lib', 'python3.lib')) {
                    $from = Join-Path $pcbuild "amd64/$name"
                    Assert-Inputs @($from)
                    Copy-Item -LiteralPath $from -Destination (Join-Path $libs $name) -Force
                }
            }
            if (-not $Build -or -not (Test-Path -LiteralPath $finalPythonExe)) {
                Invoke-Python -Label 'create-final-venv' -Python $buildPythonExe -Arguments @('-m', 'venv', (Join-Path $NativeRoot 'final-venv')) -WorkingDirectory $NativeRoot
            }
            Stage-FrameworkRuntime
            if ($Build) {
                $finalVersion = & $finalPythonExe -c "import sys; print('.'.join(map(str, sys.version_info[:3])))"
                if ($LASTEXITCODE -ne 0 -or $finalVersion.Trim() -ne '3.13.15') { throw "Final venv must use CPython 3.13.15, found '$finalVersion'" }
            }
        }
        'Qt' {
            # Qt 6.12.1 and the separate Qt PDF 6.140.1 source, built with the 14.39 toolset by the candidate recipe.
            $qt612Recipe = Join-Path $NativeRoot 'build-qt612-msvc1439.py'
            Assert-Inputs (@($qt612Recipe, $buildPythonExe, (Join-Path $NativeRoot 'qt-sources/qt-everywhere-src-6.12.1/CMakeLists.txt'), (Join-Path $NativeRoot 'qt-sources/qtwebengine-everywhere-src-6.140.1/CMakeLists.txt'), $cmakeExe, $ninjaExe, $Perl) + $llvmStaticInputs)
            Ensure-RDrive
            foreach ($qtStage in @('configure-qt', 'build-qt', 'install-qt', 'configure-pdf', 'build-pdf', 'install-pdf')) {
                Invoke-Python -Label ("qt612-{0}" -f $qtStage) -Python $buildPythonExe -Arguments (@($qt612Recipe, $qtStage) + (Get-Qt612Arguments -RecipePython $buildPythonExe)) -WorkingDirectory $NativeRoot
            }
        }
        'PySide' {
            $qt612Recipe = Join-Path $NativeRoot 'build-qt612-msvc1439.py'
            $pysideSource = Join-Path $NativeRoot 'qt-sources/pyside-setup-everywhere-src-6.12.1'
            $pysidePython = Join-Path $NativeRoot 'pyside-build/venv/Scripts/python.exe'
            $pipBootstrap = Join-Path $projectRoot 'packaging/bootstrap_pip.py'
            $releaseConstraints = Join-Path $projectRoot 'packaging/release-constraints.txt'
            Assert-Inputs (@($qt612Recipe, (Join-Path $pysideSource 'setup.py'), (Join-Path $NativeRoot 'qt-install/bin/qtpaths6.exe'), $cmakeExe, $ninjaExe, $pipBootstrap, $releaseConstraints, (Join-Path $NativeRoot 'store-build-tools-lock.txt')) + $llvmStaticInputs)
            Ensure-RDrive
            if (-not (Test-Path -LiteralPath $pysidePython)) {
                Invoke-Python -Label 'pyside-venv' -Python $buildPythonExe -Arguments @('-m', 'venv', (Join-Path $NativeRoot 'pyside-build/venv')) -WorkingDirectory $NativeRoot
            }
            Invoke-Python -Label 'secure-pyside-build-pip' -Python $pysidePython -Arguments @($pipBootstrap) -WorkingDirectory $pysideSource
            Invoke-Python -Label 'pyside-build-tools' -Python $pysidePython -Arguments @('-m', 'pip', 'install', '--disable-pip-version-check', '--no-input', '--only-binary=:all:', '--require-hashes', '-r', (Join-Path $NativeRoot 'store-build-tools-lock.txt')) -WorkingDirectory $pysideSource
            Invoke-Python -Label 'audit-pyside-build-dependencies' -Python $pysidePython -Arguments @((Join-Path $projectRoot 'packaging/dependency_audit.py'), '--report', (Join-Path $logRoot 'pyside-build-dependency-audit.json')) -WorkingDirectory $projectRoot
            if ($Build) { $env:LLVM_INSTALL_DIR = $LLVMRoot }
            foreach ($pysideStage in @('build-pyside', 'wheel-pyside')) {
                Invoke-Python -Label ("qt612-{0}" -f $pysideStage) -Python $buildPythonExe -Arguments (@($qt612Recipe, $pysideStage) + (Get-Qt612Arguments -RecipePython $pysidePython)) -WorkingDirectory $NativeRoot
            }
            if ($Build) {
                $pysideWheelRoot = Join-Path $NativeRoot 'qt612-build/pyside-wheels'
                foreach ($prefix in @('PySide6-6.12.1-', 'shiboken6-6.12.1-')) {
                    $built = @(Get-ChildItem -LiteralPath $pysideWheelRoot -Filter ($prefix + '*.whl') -File)
                    if ($built.Count -ne 1) { throw "Expected one $prefix wheel in $pysideWheelRoot, found $($built.Count)" }
                    $targetWheel = Join-Path $wheelsRoot $built[0].Name
                    if (Test-Path -LiteralPath $targetWheel) { throw "Refusing to overwrite an existing native wheel: $targetWheel" }
                    New-Item -ItemType Directory -Force -Path $wheelsRoot | Out-Null
                    Copy-Item -LiteralPath $built[0].FullName -Destination $targetWheel
                }
            }
        }
        'NativeWheels' {
            $pipBootstrap = Join-Path $projectRoot 'packaging/bootstrap_pip.py'
            $releaseConstraints = Join-Path $projectRoot 'packaging/release-constraints.txt'
            Assert-Inputs @($bootstrapPythonExe, (Join-Path $NativeRoot 'prepare-openblas.py'), $pipBootstrap, $releaseConstraints, (Join-Path $NativeRoot 'store-build-tools-lock.txt'))
            Invoke-Python -Label 'secure-native-wheel-pip' -Python $bootstrapPythonExe -Arguments @($pipBootstrap) -WorkingDirectory $projectRoot
            Invoke-Python -Label 'pin-native-wheel-build-tools' -Python $bootstrapPythonExe -Arguments @('-m', 'pip', 'install', '--disable-pip-version-check', '--no-input', '--only-binary=:all:', '--require-hashes', '-r', (Join-Path $NativeRoot 'store-build-tools-lock.txt')) -WorkingDirectory $projectRoot
            Invoke-Python -Label 'audit-native-wheel-build-dependencies' -Python $bootstrapPythonExe -Arguments @((Join-Path $projectRoot 'packaging/dependency_audit.py'), '--report', (Join-Path $logRoot 'native-wheel-build-dependency-audit.json')) -WorkingDirectory $projectRoot
            Ensure-RustEnvironment
            if ($Build) { New-Item -ItemType Directory -Force -Path $wheelsRoot | Out-Null }
            Invoke-Python -Label 'prepare-openblas-pkgconfig' -Python $bootstrapPythonExe -Arguments @((Join-Path $NativeRoot 'prepare-openblas.py')) -WorkingDirectory $NativeRoot
            # Strawberry Perl's pkg-config comes first on PATH and Meson rejects it as broken; use the pinned pkgconf.
            $pkgconfExe = Join-Path (Split-Path -Parent $bootstrapPythonExe) 'pkgconf.exe'
            Assert-Inputs @($pkgconfExe)
            if ($Build) {
                $env:PKG_CONFIG_PATH = Join-Path $NativeRoot 'openblas-pkgconfig'
                $env:PKG_CONFIG = $pkgconfExe
            }

            $geosSource = Join-Path $NativeRoot 'geos-3.13.1'
            $geosBuild = Join-Path $NativeRoot 'geos-build'
            $geosInstall = Join-Path $NativeRoot 'geos-install'
            Assert-Inputs @((Join-Path $geosSource 'CMakeLists.txt'))
            Invoke-Logged -Label 'geos-configure' -Executable $cmakeExe -Arguments @('-S', $geosSource, '-B', $geosBuild, '-G', 'Ninja', "-DCMAKE_MAKE_PROGRAM=$ninjaExe", '-DCMAKE_BUILD_TYPE=Release', "-DCMAKE_INSTALL_PREFIX=$geosInstall", '-DBUILD_TESTING=OFF', '-DBUILD_SHARED_LIBS=ON') -WorkingDirectory $projectRoot
            Invoke-Logged -Label 'geos-build-install' -Executable $cmakeExe -Arguments @('--build', $geosBuild, '--config', 'Release', '--target', 'install', '--parallel', '4') -WorkingDirectory $projectRoot

            $yamlSource = Join-Path $NativeRoot 'libyaml-0.2.5'
            $yamlBuild = Join-Path $NativeRoot 'libyaml-build'
            $yamlInstall = Join-Path $NativeRoot 'libyaml-install'
            Assert-Inputs @((Join-Path $yamlSource 'CMakeLists.txt'))
            # libyaml 0.2.5 declares cmake_minimum_required(VERSION 3.0), which CMake 4 rejects; keep the source untouched.
            Invoke-Logged -Label 'libyaml-configure' -Executable $cmakeExe -Arguments @('-S', $yamlSource, '-B', $yamlBuild, '-G', 'Ninja', "-DCMAKE_MAKE_PROGRAM=$ninjaExe", '-DCMAKE_BUILD_TYPE=Release', "-DCMAKE_INSTALL_PREFIX=$yamlInstall", '-DBUILD_SHARED_LIBS=OFF', '-DYAML_BUILD_SHARED_LIBS=OFF', '-DCMAKE_POLICY_VERSION_MINIMUM=3.5') -WorkingDirectory $projectRoot
            Invoke-Logged -Label 'libyaml-build-install' -Executable $cmakeExe -Arguments @('--build', $yamlBuild, '--config', 'Release', '--target', 'install', '--parallel', '4') -WorkingDirectory $projectRoot

            $reuseQualified = [bool]$QualifiedSecurityWheels
            if ($reuseQualified) {
                $qualifiedManifest = Join-Path $NativeRoot 'qualified-security-wheels.json'
                Assert-Inputs @($qualifiedManifest, $QualifiedSecurityWheels)
                if ($Build) {
                    $qualified = Get-Content -LiteralPath $qualifiedManifest -Raw | ConvertFrom-Json
                    if ($qualified.schema_version -ne 1) { throw "Unsupported qualified security wheel manifest: $qualifiedManifest" }
                    foreach ($row in $qualified.wheels) {
                        $source = Join-Path $QualifiedSecurityWheels $row.relative_path
                        if (-not (Test-Path -LiteralPath $source -PathType Leaf)) { throw "Qualified $($row.name) wheel is missing: $source" }
                        $size = (Get-Item -LiteralPath $source).Length
                        $hash = (Get-FileHash -LiteralPath $source -Algorithm SHA256).Hash.ToLowerInvariant()
                        if ($size -ne [int64]$row.size_bytes -or $hash -ne $row.sha256.ToLowerInvariant()) {
                            throw "Qualified $($row.name) wheel does not match its receipt: $source ($size bytes, $hash)"
                        }
                        $targetWheel = Join-Path $wheelsRoot $row.filename
                        if (Test-Path -LiteralPath $targetWheel) { throw "Refusing to overwrite an existing native wheel: $targetWheel" }
                        Copy-Item -LiteralPath $source -Destination $targetWheel
                        if ((Get-FileHash -LiteralPath $targetWheel -Algorithm SHA256).Hash.ToLowerInvariant() -ne $row.sha256.ToLowerInvariant()) {
                            throw "Copied qualified $($row.name) wheel changed: $targetWheel"
                        }
                        Write-Output "Reused qualified $($row.name) $($row.version) wheel $($row.filename) ($hash)"
                    }
                }
                else {
                    Write-Output "PLAN [reuse-qualified-security-wheels] verify Brotli 1.2.1 and Pillow 13.0.0 against $qualifiedManifest, then copy them from $QualifiedSecurityWheels into $wheelsRoot instead of rebuilding them."
                }
            }

            $pillowSource = Join-Path $sourceRoot 'pillow-source/pillow-13.0.0'
            $pillowWinBuild = Join-Path $pillowSource 'winbuild'
            $pillowBuild = Join-Path $NativeRoot 'pillow-dependencies/build'
            $pillowDepends = Join-Path $NativeRoot 'pillow-dependencies/cache'
            if (-not $reuseQualified) {
            Assert-Inputs @((Join-Path $pillowWinBuild 'build_prepare.py'))
            if ($Build -and (Test-Path -LiteralPath $pillowBuild)) {
                throw "Pillow's build_prepare.py removes its build directory before download; refusing to overwrite existing build artifacts: $pillowBuild"
            }
            Invoke-Python -Label 'pillow-prepare-dependencies' -Python $bootstrapPythonExe -Arguments @((Join-Path $pillowWinBuild 'build_prepare.py'), '-v', '--architecture', 'AMD64', '--build-dir', $pillowBuild, '--depends', $pillowDepends) -WorkingDirectory $pillowWinBuild
            $pillowDepsBatch = Join-Path $pillowBuild 'build_dep_all.cmd'
            if ($Build) {
                $cmdExe = (Get-Command cmd.exe -ErrorAction Stop).Source
                Invoke-Logged -Label 'pillow-build-dependencies' -Executable $cmdExe -Arguments @('/d', '/c', "`"$pillowDepsBatch`"") -WorkingDirectory $pillowWinBuild
                $env:PILLOW_BUILD = $pillowBuild
                $env:PATH = (Join-Path $pillowBuild 'bin') + ';' + $env:PATH
            }
            }

            $sourceMap = @(
                @{ Name = 'brotli'; Dir = 'brotli-source/brotli-1.2.1' },
                @{ Name = 'cffi'; Dir = 'cffi-source/cffi-2.1.1' },
                @{ Name = 'charset-normalizer'; Dir = 'charset-normalizer-source/charset_normalizer-3.5.1' },
                @{ Name = 'cryptography'; Dir = 'cryptography-source/cryptography-51.0.1' },
                @{ Name = 'greenlet'; Dir = 'greenlet-source/greenlet-3.5.6' },
                @{ Name = 'numpy'; Dir = 'numpy-source/numpy-2.5.5' },
                @{ Name = 'pillow'; Dir = 'pillow-source/pillow-13.0.0' },
                @{ Name = 'pyclipper'; Dir = 'pyclipper-source/pyclipper-1.4.0' },
                @{ Name = 'pyyaml'; Dir = 'PyYAML-source/pyyaml-6.0.3' },
                @{ Name = 'shapely'; Dir = 'shapely-source/shapely-2.1.2' }
            )
            foreach ($entry in $sourceMap) {
                if ($reuseQualified -and $entry.Name -in @('brotli', 'pillow')) { continue }
                $packageSource = Join-Path $sourceRoot $entry.Dir
                Assert-Inputs @($packageSource)
                if ($entry.Name -eq 'numpy') {
                    # NumPy 2.5 names the x86-64-v2/v3 levels X86_V2/X86_V3; its option parser reads '-' as exclusion.
                    $numpySettings = @()
                    foreach ($setting in @('-Dbuildtype=release', '-Db_ndebug=if-release', '-Db_vscrt=md', '-Dblas=scipy-openblas', '-Dlapack=scipy-openblas', '-Duse-ilp64=true', '-Dallow-noblas=false', '-Dcpu-baseline=X86_V2', '-Dcpu-dispatch=X86_V3')) { $numpySettings += @('--config-settings', "setup-args=$setting") }
                    # The default .mesonpy-* build dir inside the source tree pushes object paths to MAX_PATH (260),
                    # where MSVC stops with C1083; meson-python builds in a short, new directory instead.
                    $numpyBuildDir = Join-Path $NativeRoot 'nb'
                    if ($Build -and (Test-Path -LiteralPath $numpyBuildDir)) { throw "NumPy build directory already exists: $numpyBuildDir" }
                    $numpySettings += @('--config-settings', "build-dir=$numpyBuildDir")
                    $rawWheelRoot = Join-Path $NativeRoot 'numpy-wheel-raw'
                    if ($Build) { New-Item -ItemType Directory -Force -Path $rawWheelRoot | Out-Null }
                    Invoke-Python -Label 'wheel-numpy' -Python $bootstrapPythonExe -Arguments (@('-m', 'pip', 'wheel', '--no-deps', '--no-build-isolation', '--no-index', '--wheel-dir', $rawWheelRoot) + $numpySettings + @($packageSource)) -WorkingDirectory $NativeRoot
                    if ($Build) {
                        $rawNumpyWheels = @(Get-ChildItem -LiteralPath $rawWheelRoot -Filter 'numpy-2.5.5-*.whl' -File)
                        if ($rawNumpyWheels.Count -ne 1) { throw "Expected one raw NumPy wheel in $rawWheelRoot, found $($rawNumpyWheels.Count)" }
                        $openblasLibDirOutput = @(& $bootstrapPythonExe -c 'import scipy_openblas64 as ob; print(ob.get_lib_dir())' 2>&1)
                        $openblasLibDirExitCode = $LASTEXITCODE
                        if ($openblasLibDirExitCode -ne 0) { throw "Could not locate scipy_openblas64 library directory: $($openblasLibDirOutput -join ' ')" }
                        if ($openblasLibDirOutput.Count -ne 1 -or [string]::IsNullOrWhiteSpace([string]$openblasLibDirOutput[0])) { throw 'scipy_openblas64 returned no single library directory' }
                        $openblasLibDir = [string]$openblasLibDirOutput[0]
                        Invoke-Logged -Label 'repair-numpy-wheel-with-openblas' -Executable $delvewheelExe -Arguments @('repair', '--no-mangle-all', '--exclude', $frameworkRuntimeExclusions, '--add-path', $openblasLibDir, '--wheel-dir', $wheelsRoot, $rawNumpyWheels[0].FullName) -WorkingDirectory $NativeRoot
                    }
                    else {
                        Write-Plan -Label 'repair-numpy-wheel-with-openblas' -Executable $delvewheelExe -Arguments @('repair', '--no-mangle-all', '--exclude', $frameworkRuntimeExclusions, '--add-path', '<scipy_openblas64 library directory>', '--wheel-dir', $wheelsRoot, '<raw numpy wheel>') -WorkingDirectory $NativeRoot
                    }
                    Invoke-Python -Label 'install-source-built-numpy-for-opencv' -Python $bootstrapPythonExe -Arguments @('-m', 'pip', 'install', '--disable-pip-version-check', '--no-input', '--force-reinstall', '--no-deps', '--no-index', '--find-links', $wheelsRoot, 'numpy==2.5.5') -WorkingDirectory $NativeRoot
                }
                elseif ($entry.Name -eq 'charset-normalizer') {
                    if ($Build) { $env:CHARSET_NORMALIZER_USE_CYTHON = '1' }
                    Invoke-Python -Label 'wheel-charset-normalizer-cython' -Python $bootstrapPythonExe -Arguments @('-m', 'pip', 'wheel', '--no-deps', '--no-build-isolation', '--no-index', '--wheel-dir', $wheelsRoot, $packageSource) -WorkingDirectory $NativeRoot
                }
                elseif ($entry.Name -eq 'cryptography') {
                    if ($Build) {
                        $env:OPENSSL_DIR = Join-Path $NativeRoot 'openssl-install'
                        # The OpenSSL stage installs with --libdir=., so openssl-sys must not look in <dir>\lib.
                        $env:OPENSSL_LIB_DIR = Join-Path $NativeRoot 'openssl-install'
                        $env:OPENSSL_INCLUDE_DIR = Join-Path $NativeRoot 'openssl-install/include'
                        $env:OPENSSL_STATIC = '1'
                        $env:CRYPTOGRAPHY_OPENSSL_NO_VENDOR = '1'
                    }
                    Invoke-Python -Label 'wheel-cryptography' -Python $bootstrapPythonExe -Arguments @('-m', 'pip', 'wheel', '--no-deps', '--no-build-isolation', '--no-index', '--wheel-dir', $wheelsRoot, $packageSource) -WorkingDirectory $NativeRoot
                }
                elseif ($entry.Name -eq 'pyyaml') {
                    if ($Build) {
                        $env:PYYAML_FORCE_LIBYAML = '1'
                        $env:INCLUDE = (Join-Path $yamlInstall 'include') + ';' + $env:INCLUDE
                        $env:LIB = (Join-Path $yamlInstall 'lib') + ';' + $env:LIB
                    }
                    # libyaml is static: without YAML_DECLARE_STATIC its yaml.h declares every function dllimport (LNK2001 __imp_yaml_*).
                    $previousCl = $env:CL
                    if ($Build) { $env:CL = (@($previousCl, '/DYAML_DECLARE_STATIC') | Where-Object { $_ }) -join ' ' }
                    try {
                        Invoke-Python -Label 'wheel-pyyaml-libyaml' -Python $bootstrapPythonExe -Arguments @('-m', 'pip', 'wheel', '--no-deps', '--no-build-isolation', '--no-index', '--wheel-dir', $wheelsRoot, $packageSource) -WorkingDirectory $NativeRoot
                    }
                    finally {
                        if ($null -eq $previousCl) { Remove-Item Env:CL -ErrorAction SilentlyContinue } else { $env:CL = $previousCl }
                    }
                }
                elseif ($entry.Name -eq 'shapely') {
                    $rawWheelRoot = Join-Path $NativeRoot 'shapely-wheel-raw'
                    if ($Build) {
                        New-Item -ItemType Directory -Force -Path $rawWheelRoot | Out-Null
                        $env:GEOS_INCLUDE_PATH = Join-Path $geosInstall 'include'
                        $env:GEOS_LIBRARY_PATH = Join-Path $geosInstall 'lib'
                    }
                    Invoke-Python -Label 'wheel-shapely-geos' -Python $bootstrapPythonExe -Arguments @('-m', 'pip', 'wheel', '--no-deps', '--no-build-isolation', '--no-index', '--wheel-dir', $rawWheelRoot, $packageSource) -WorkingDirectory $NativeRoot
                    if ($Build) {
                        $rawWheels = @(Get-ChildItem -LiteralPath $rawWheelRoot -Filter 'shapely-2.1.2-*.whl' -File)
                        if ($rawWheels.Count -ne 1) { throw "Expected one raw Shapely wheel in $rawWheelRoot, found $($rawWheels.Count)" }
                        Invoke-Logged -Label 'repair-shapely-wheel-with-geos' -Executable $delvewheelExe -Arguments @('repair', '--no-mangle-all', '--exclude', $frameworkRuntimeExclusions, '--add-path', (Join-Path $geosInstall 'bin'), '--wheel-dir', $wheelsRoot, $rawWheels[0].FullName) -WorkingDirectory $NativeRoot
                    }
                    else {
                        Write-Plan -Label 'repair-shapely-wheel-with-geos' -Executable $delvewheelExe -Arguments @('repair', '--no-mangle-all', '--exclude', $frameworkRuntimeExclusions, '--add-path', (Join-Path $geosInstall 'bin'), '--wheel-dir', $wheelsRoot, '<raw shapely wheel>') -WorkingDirectory $NativeRoot
                    }
                }
                else {
                    Invoke-Python -Label ("wheel-{0}" -f $entry.Name) -Python $bootstrapPythonExe -Arguments @('-m', 'pip', 'wheel', '--no-deps', '--no-build-isolation', '--no-index', '--wheel-dir', $wheelsRoot, $packageSource) -WorkingDirectory $NativeRoot
                }
            }

            $opencvSource = Join-Path $sourceRoot 'opencv-python-source/opencv_python_headless-5.0.0.93'
            Assert-Inputs @($opencvSource, (Join-Path $NativeRoot 'build-opencv-portable.py'))
            Ensure-RDrive
            # Build through R: like Qt and ONNX Runtime: under the full path CMake's compiler check needs a 263-character
            # object path (limit 250) and declares MSVC broken.
            $opencvShortSource = 'R:/python-sources/opencv-python-source/opencv_python_headless-5.0.0.93'
            Invoke-Python -Label 'wheel-opencv-portable' -Python $bootstrapPythonExe -Arguments @((Join-Path $NativeRoot 'build-opencv-portable.py'), $opencvShortSource) -WorkingDirectory $NativeRoot
        }
        'Lingua' {
            # lingua-language-detector 2.2.0 is built from lingua-rs v1.8.0, whose pyproject declares that distribution.
            # prepare_sources.py recovers the GitHub archive of the pinned commit (release-alignment-inputs.json lingua_source:
            # size, SHA-256, commit in the pax header, single root). Every run extracts it fresh; nothing is cloned.
            $linguaRevision = '77e94d1a2a8e49bed873a7c502bcb51ba803ef0f'
            $linguaArchive = Join-Path $NativeRoot "inputs/lingua-rs-$linguaRevision.tar.gz"
            $linguaSourceTool = Join-Path $NativeRoot 'lingua_source.py'
            $linguaExtract = Join-Path $NativeRoot 'lingua-source'
            $linguaRoot = Join-Path $linguaExtract "lingua-rs-$linguaRevision"
            $linguaOut = Join-Path $NativeRoot 'lingua-wheel'
            $maturinExe = Join-Path $NativeRoot 'bootstrap/Scripts/maturin.exe'
            # lingua-rs v1.8.0 uses let-chains (stable from Rust 1.88). Only this stage uses the separately pinned 1.88.0 prefix,
            # with its own RUSTUP_HOME, CARGO_HOME and target dir; cryptography keeps Rust 1.85.
            $linguaRustRoot = Join-Path $ToolsRoot 'rust-1.88/prefix'
            $cargoExe = Join-Path $linguaRustRoot 'bin/cargo.exe'
            $linguaRustc = Join-Path $linguaRustRoot 'bin/rustc.exe'
            Assert-Inputs @($cargoExe, $linguaRustc, $linguaArchive, $linguaSourceTool, $bootstrapPythonExe)
            $savedRustEnvironment = @{}
            if ($Build) {
                foreach ($name in @('PATH', 'RUSTUP_HOME', 'CARGO_HOME', 'CARGO_TARGET_DIR', 'RUSTC', 'CARGO')) { $savedRustEnvironment[$name] = [Environment]::GetEnvironmentVariable($name, 'Process') }
                $rust185Bin = [IO.Path]::GetFullPath((Join-Path $RustRoot 'bin')).TrimEnd('\')
                $otherPath = @($env:PATH -split ';' | Where-Object { $_ -and (-not [string]::Equals($_.Replace('/', '\').TrimEnd('\'), $rust185Bin, [StringComparison]::OrdinalIgnoreCase)) })
                $env:PATH = (@([IO.Path]::GetFullPath((Join-Path $linguaRustRoot 'bin'))) + $otherPath) -join ';'
                $env:RUSTUP_HOME = Join-Path $NativeRoot 'rustup-home-1.88'
                $env:CARGO_HOME = Join-Path $NativeRoot 'cargo-home-1.88'
                $env:CARGO_TARGET_DIR = Join-Path $NativeRoot 'cargo-target-1.88'
                $env:RUSTC = [IO.Path]::GetFullPath($linguaRustc)
                $env:CARGO = [IO.Path]::GetFullPath($cargoExe)
                $rustcVersion = [string](& $linguaRustc --version)
                if ($LASTEXITCODE -ne 0 -or $rustcVersion -notmatch '^rustc 1\.88\.0 \(') { throw "Lingua requires Rust 1.88.0; found '$rustcVersion' at $linguaRustc" }
                $cargoVersion = [string](& $cargoExe --version)
                if ($LASTEXITCODE -ne 0 -or $cargoVersion -notmatch '^cargo 1\.88\.0 \(') { throw "Lingua requires Cargo 1.88.0; found '$cargoVersion' at $cargoExe" }
                foreach ($leaf in @('rustc.exe', 'cargo.exe')) {
                    $resolved = (Get-Command $leaf -ErrorAction Stop).Source
                    if (-not [string]::Equals([IO.Path]::GetFullPath($resolved), [IO.Path]::GetFullPath((Join-Path $linguaRustRoot "bin/$leaf")), [StringComparison]::OrdinalIgnoreCase)) { throw "$leaf on PATH is not the Rust 1.88.0 prefix: $resolved" }
                }
                Write-Output "LINGUA_RUST=$rustcVersion; $cargoVersion"
            }
            if ($Build) {
                if (Test-Path -LiteralPath $linguaOut) { throw "Refusing to mix lingua wheel outputs: $linguaOut" }
                # lingua-source only ever holds an extraction of the verified archive; drop the previous run's tree.
                if (Test-Path -LiteralPath $linguaExtract) { Remove-Item -LiteralPath $linguaExtract -Recurse -Force }
            }
            # lingua_source.py re-verifies size, SHA-256, commit and root before it extracts into the new directory.
            Invoke-Python -Label 'lingua-extract-verified-archive' -Python $bootstrapPythonExe -Arguments @('-I', $linguaSourceTool, 'extract', '--native-root', $NativeRoot, '--path', $linguaExtract) -WorkingDirectory $NativeRoot
            if ($Build) {
                $pyproject = Get-Content -LiteralPath (Join-Path $linguaRoot 'pyproject.toml') -Raw
                if ($pyproject -notmatch '(?m)^name = "lingua-language-detector"\r?$' -or $pyproject -notmatch '(?m)^version = "2\.2\.0"\r?$') {
                    throw 'lingua-rs v1.8.0 no longer declares lingua-language-detector 2.2.0'
                }
            }
            Assert-Inputs @($maturinExe, $cargoExe, $buildPythonExe, (Join-Path $linguaRoot 'Cargo.lock'))
            Assert-Inputs @((Join-Path $pythonRoot 'PCbuild/amd64/python313.lib'))
            # The pinned Cargo.lock has no python3-dll-a, which pyo3/generate-import-lib enables, so --locked --offline cannot
            # resolve upstream's feature list. Drop only that feature in the extracted tree (never the archive or Cargo.lock) and
            # point PyO3 at our CPython build, which already has python313.lib.
            $linguaPyproject = Join-Path $linguaRoot 'pyproject.toml'
            $linguaUpstreamFeatures = 'features = ["pyo3/extension-module", "pyo3/generate-import-lib", "python"]'
            $linguaPatchedFeatures = 'features = ["pyo3/extension-module", "python"]'
            $linguaPyo3Config = Join-Path $NativeRoot 'lingua-pyo3-config.txt'
            $linguaCheck = Join-Path $NativeRoot 'lingua-wheel-check'
            if ($Build) {
                $pyprojectText = [IO.File]::ReadAllText($linguaPyproject)
                $featureLines = @([regex]::Matches($pyprojectText, '(?m)^features = .*$'))
                if ($featureLines.Count -ne 1 -or $featureLines[0].Value.TrimEnd("`r") -ne $linguaUpstreamFeatures) { throw 'lingua-rs pyproject maturin features are not the expected upstream list' }
                [IO.File]::WriteAllText($linguaPyproject, $pyprojectText.Replace($linguaUpstreamFeatures, $linguaPatchedFeatures), (New-Object Text.UTF8Encoding($false)))
                # Compare the whole tree with the archive members: only pyproject.toml may differ.
                $dirty = @(& $bootstrapPythonExe -I $linguaSourceTool verify --native-root $NativeRoot --path $linguaRoot)
                if ($LASTEXITCODE -ne 0 -or $dirty.Count -ne 1 -or $dirty[0] -ne 'LINGUA_SOURCE_DIFF=M pyproject.toml') { throw "lingua-rs source has changes beyond the pyproject feature patch: $($dirty -join '; ')" }
                Write-Output ("LINGUA_PATCH=pyproject.toml features without pyo3/generate-import-lib sha256={0}" -f (Get-FileHash -LiteralPath $linguaPyproject -Algorithm SHA256).Hash.ToLowerInvariant())
                if (Test-Path -LiteralPath $linguaCheck) { throw "Refusing to mix lingua wheel checks: $linguaCheck" }
                # maturin reads the same file and also needs the interpreter's extension suffix.
                $extSuffixOutput = @(& $buildPythonExe -I -c "import sysconfig; print(sysconfig.get_config_var('EXT_SUFFIX'))" 2>&1)
                if ($LASTEXITCODE -ne 0 -or $extSuffixOutput.Count -ne 1 -or [string]$extSuffixOutput[0] -ne '.cp313-win_amd64.pyd') { throw "Built CPython reports an unexpected EXT_SUFFIX: $($extSuffixOutput -join ' ')" }
                $pyo3ConfigLines = @('implementation=CPython', 'version=3.13', 'shared=true', 'abi3=false', 'lib_name=python313',
                    ('lib_dir=' + (Join-Path $pythonRoot 'PCbuild\amd64')), ('executable=' + $buildPythonExe), 'pointer_width=64', 'build_flags=', 'suppress_build_script_link_lines=false', 'ext_suffix=.cp313-win_amd64.pyd')
                [IO.File]::WriteAllText($linguaPyo3Config, (($pyo3ConfigLines -join "`n") + "`n"), (New-Object Text.UTF8Encoding($false)))
                $env:PYO3_PYTHON = $buildPythonExe
                $env:PYO3_CONFIG_FILE = $linguaPyo3Config
                Remove-Item Env:PYO3_CROSS_LIB_DIR, Env:PYO3_CROSS_PYTHON_VERSION, Env:PYO3_NO_PYTHON -ErrorAction SilentlyContinue
            }
            # Cargo checks every crates.io download against the checksums recorded in the pinned Cargo.lock.
            Invoke-Logged -Label 'lingua-cargo-fetch' -Executable $cargoExe -Arguments @('fetch', '--locked') -WorkingDirectory $linguaRoot
            Invoke-Logged -Label 'lingua-maturin-wheel' -Executable $maturinExe -Arguments @('build', '--release', '--locked', '--offline', '--interpreter', $buildPythonExe, '--out', $linguaOut) -WorkingDirectory $linguaRoot
            if ($Build) {
                $linguaWheels = @(Get-ChildItem -LiteralPath $linguaOut -Filter 'lingua_language_detector-2.2.0-cp313-cp313-win_amd64.whl' -File)
                if ($linguaWheels.Count -ne 1) { throw "Expected one lingua 2.2.0 cp313 wheel in $linguaOut, found $($linguaWheels.Count)" }
                Remove-Item Env:PYO3_PYTHON, Env:PYO3_CONFIG_FILE -ErrorAction SilentlyContinue
                New-Item -ItemType Directory -Path $linguaCheck | Out-Null
                Add-Type -AssemblyName System.IO.Compression.FileSystem
                [IO.Compression.ZipFile]::ExtractToDirectory($linguaWheels[0].FullName, $linguaCheck)
                $linguaPyds = @(Get-ChildItem -LiteralPath $linguaCheck -Recurse -Filter '*.pyd' -File)
                if ($linguaPyds.Count -ne 1) { throw "Expected one lingua extension module, found $($linguaPyds.Count)" }
                $dumpbin = (Get-Command dumpbin.exe -ErrorAction Stop).Source
                if ($dumpbin -notlike '*\VC\Tools\MSVC\14.39.*\bin\Hostx64\x64\dumpbin.exe') { throw "dumpbin is not the private MSVC 14.39 tool: $dumpbin" }
                $dumpOutput = @(& $dumpbin /nologo /dependents $linguaPyds[0].FullName)
                if ($LASTEXITCODE -ne 0) { throw 'dumpbin /dependents failed for the lingua extension module' }
                $dependents = @($dumpOutput | ForEach-Object { $_.Trim() } | Where-Object { $_ -match '\.dll$' } | ForEach-Object { $_.ToLowerInvariant() })
                $systemDll = '^(python313|kernel32|ntdll|advapi32|bcrypt|bcryptprimitives|ws2_32|userenv|user32|ole32|oleaut32|shell32|secur32|crypt32|vcruntime140|vcruntime140_1|api-ms-win-[a-z0-9-]+)\.dll$'
                $unexpected = @($dependents | Where-Object { $_ -notmatch $systemDll })
                if ($dependents -notcontains 'python313.dll' -or $unexpected.Count -gt 0) { throw "lingua extension dependents are not system DLLs plus python313.dll: $($dependents -join ', ')" }
                Write-Output ("LINGUA_DEPENDENTS={0}: {1}" -f $linguaPyds[0].Name, ($dependents -join ', '))
                $headers = @(& $dumpbin /nologo /headers $linguaPyds[0].FullName)
                if ($LASTEXITCODE -ne 0) { throw 'dumpbin /headers failed for the lingua extension module' }
                $peFields = @{}
                foreach ($field in @('linker version', 'operating system version', 'subsystem version')) {
                    $fieldLines = @($headers | Where-Object { $_ -match ('^\s*[0-9]+\.[0-9]+ ' + [regex]::Escape($field) + '\s*$') })
                    if ($fieldLines.Count -ne 1) { throw "dumpbin did not report exactly one PE $field for the lingua extension" }
                    $peFields[$field] = [version]([regex]::Match($fieldLines[0], '[0-9]+\.[0-9]+').Value)
                }
                # Windows 10 1809 is 10.0: the PE may not ask for a newer OS or subsystem. Like cpython-build.ps1, the extension
                # must come from the private MSVC 14.39 linker, so its CRT imports stay within the 14.40 framework package.
                if ($peFields['operating system version'] -gt [version]'10.0' -or $peFields['subsystem version'] -gt [version]'10.0') { throw "lingua extension asks for a newer Windows than 10.0: OS $($peFields['operating system version']), subsystem $($peFields['subsystem version'])" }
                if ($peFields['linker version'] -ne [version]'14.39') { throw "lingua extension was not linked by MSVC 14.39: linker $($peFields['linker version'])" }
                Write-Output ("LINGUA_PE=linker {0}; os {1}; subsystem {2}" -f $peFields['linker version'], $peFields['operating system version'], $peFields['subsystem version'])
                $linguaSmoke = Join-Path $NativeRoot 'lingua-smoke.py'
                $smokeLines = @(
                    'import importlib.metadata, sys',
                    'sys.path.insert(0, sys.argv[1])',
                    'assert importlib.metadata.version("lingua-language-detector") == "2.2.0", importlib.metadata.version("lingua-language-detector")',
                    'from lingua import Language, LanguageDetectorBuilder',
                    'languages = (Language.ENGLISH, Language.GERMAN, Language.FRENCH, Language.SPANISH, Language.ITALIAN, Language.PORTUGUESE, Language.DUTCH)',
                    'detector = LanguageDetectorBuilder.from_languages(*languages).with_minimum_relative_distance(0.2).build()',
                    'english = detector.detect_language_of("The committee published its annual report on public health and education.")',
                    'italian = detector.detect_language_of("Il comitato ha pubblicato la relazione annuale sulla salute pubblica e sull''istruzione.")',
                    'assert english == Language.ENGLISH, english',
                    'assert italian == Language.ITALIAN, italian',
                    'print("LINGUA_SMOKE=PASS version=2.2.0 english=" + english.name + " italian=" + italian.name)')
                [IO.File]::WriteAllText($linguaSmoke, (($smokeLines -join "`n") + "`n"), (New-Object Text.UTF8Encoding($false)))
                Invoke-Python -Label 'lingua-smoke' -Python $buildPythonExe -Arguments @('-I', $linguaSmoke, $linguaCheck) -WorkingDirectory $NativeRoot
                $targetWheel = Join-Path $wheelsRoot $linguaWheels[0].Name
                if (Test-Path -LiteralPath $targetWheel) { throw "Refusing to overwrite an existing native wheel: $targetWheel" }
                Copy-Item -LiteralPath $linguaWheels[0].FullName -Destination $targetWheel
                foreach ($name in $savedRustEnvironment.Keys) { [Environment]::SetEnvironmentVariable($name, $savedRustEnvironment[$name], 'Process') }
            }
        }
        'MuPDF' {
            $original = Join-Path $NativeRoot 'original-inputs/pymupdf/pymupdf'
            Assert-Inputs @($buildPythonExe, (Join-Path $NativeRoot 'build-mupdf-binding.py'), (Join-Path $NativeRoot 'build-pymupdf-wheel/build_pymupdf_wheel.py'), $original)
            Ensure-RDrive
            if ($Build) {
                $env:CALLIMACHUS_ORIGINAL_PYMUPDF = $original
                $env:CALLIMACHUS_NATIVE_ROOT = $NativeRoot
            }
            Invoke-Python -Label 'mupdf-binding' -Python $buildPythonExe -Arguments @((Join-Path $NativeRoot 'build-mupdf-binding.py')) -WorkingDirectory $NativeRoot
            Invoke-Python -Label 'mupdf-wheel' -Python $buildPythonExe -Arguments @((Join-Path $NativeRoot 'build-pymupdf-wheel/build_pymupdf_wheel.py')) -WorkingDirectory $NativeRoot
            if ($Build) {
                $mupdfWheels = @(Get-ChildItem -LiteralPath (Join-Path $NativeRoot 'build-pymupdf-wheel/wheels') -Filter 'pymupdf-1.28.2-cp313-abi3-win_amd64.whl' -File)
                if ($mupdfWheels.Count -ne 1) { throw "Expected one verified MuPDF wheel, found $($mupdfWheels.Count)" }
                $targetWheel = Join-Path $wheelsRoot $mupdfWheels[0].Name
                if (Test-Path -LiteralPath $targetWheel) { throw "Refusing to overwrite an existing native wheel: $targetWheel" }
                Copy-Item -LiteralPath $mupdfWheels[0].FullName -Destination $targetWheel
            }
        }
        'ONNXRuntime' {
            $revision = 'fab30a46491a40f5e4c968b80e8a59acbbb91b53'
            $onnxRoot = Join-Path $NativeRoot 'onnxruntime'
            $onnxBuild = Join-Path $NativeRoot 'onnxruntime-build'
            $onnxConfigure = Join-Path $onnxRoot 'cmake'
            $onnxBuildScript = Join-Path $onnxRoot 'tools/ci_build/build.py'
            $git = if ($Build) { (Get-Command git.exe -ErrorAction Stop).Source } else { 'git.exe' }
            Ensure-RDrive
            if ($Build -and -not [string]::Equals($NativeRoot, (Join-Path $projectRoot 'build/desktop/native-14.40'), [StringComparison]::OrdinalIgnoreCase)) {
                throw 'The checked-in ONNX helper layout currently requires NativeRoot to be the default build/desktop/native-14.40 directory.'
            }
            if (-not (Test-Path -LiteralPath $onnxRoot)) {
                Invoke-Logged -Label 'onnx-clone' -Executable $git -Arguments @('clone', 'https://github.com/microsoft/onnxruntime.git', $onnxRoot) -WorkingDirectory $NativeRoot
            }
            Invoke-Logged -Label 'onnx-fetch-pinned-revision' -Executable $git -Arguments @('-C', $onnxRoot, 'fetch', 'origin', $revision) -WorkingDirectory $NativeRoot
            Invoke-Logged -Label 'onnx-checkout-pinned-revision' -Executable $git -Arguments @('-C', $onnxRoot, 'checkout', '--detach', $revision) -WorkingDirectory $NativeRoot
            Invoke-Logged -Label 'onnx-submodules' -Executable $git -Arguments @('-C', $onnxRoot, 'submodule', 'update', '--init', '--recursive') -WorkingDirectory $NativeRoot
            Assert-Inputs @((Join-Path $onnxConfigure 'CMakeLists.txt'), $onnxBuildScript, $finalPythonExe,
                            (Join-Path $pythonRoot 'Include/Python.h'), (Join-Path $pythonRoot 'libs/python313.lib'),
                            (Join-Path $pythonRoot 'PCbuild/amd64/python313.dll'))
            # C4101: MSVC 14.39 flags locals assigned only under 'if constexpr' (qmoe_shared_layout_*_avx512.cc) as unused;
            # suppress just that warning and keep ONNX Runtime's warnings-as-errors for everything else.
            if ($Build) { $env:CL = '/wd4189 /wd4101 /external:env:INCLUDE' }
            $cmakeDefinitions = @(
                "-DCMAKE_MAKE_PROGRAM=$ninjaExe",
                '-DCMAKE_BUILD_TYPE=Release', '-DCMAKE_MSVC_RUNTIME_LIBRARY=MultiThreadedDLL',
                # The dynamic-CRT defaults tools/ci_build/build.py adds; without them protobuf links protoc with /MT.
                '-DONNX_USE_MSVC_STATIC_RUNTIME=OFF', '-Dprotobuf_MSVC_STATIC_RUNTIME=OFF', '-DABSL_MSVC_STATIC_RUNTIME=OFF', '-Dgtest_force_shared_crt=ON',
                '-Donnxruntime_ENABLE_PYTHON=ON', '-Donnxruntime_BUILD_SHARED_LIB=ON', '-Donnxruntime_BUILD_UNIT_TESTS=ON',
                '-Donnxruntime_BUILD_JAVA=OFF', '-Donnxruntime_BUILD_MS_EXPERIMENTAL_OPS=OFF', '-Donnxruntime_BUILD_NODEJS=OFF',
                '-Donnxruntime_USE_CUDA=OFF', '-Donnxruntime_USE_CUDA_INTERFACE=OFF',
                '-Donnxruntime_USE_DNNL=OFF', '-Donnxruntime_USE_TENSORRT=OFF',
                '-Donnxruntime_USE_TENSORRT_INTERFACE=OFF', '-Donnxruntime_USE_TENSORRT_BUILTIN_PARSER=ON',
                '-Donnxruntime_ENABLE_TRAINING=OFF', '-Donnxruntime_ENABLE_TRAINING_APIS=OFF',
                '-Donnxruntime_ENABLE_TRAINING_E2E_TESTS=OFF', '-Donnxruntime_ENABLE_TRAINING_OPS=OFF',
                '-Donnxruntime_MINIMAL_BUILD=OFF', '-Donnxruntime_EXTENDED_MINIMAL_BUILD=OFF',
                '-Donnxruntime_MINIMAL_BUILD_CUSTOM_OPS=OFF', '-Donnxruntime_REDUCED_OPS_BUILD=OFF',
                '-Donnxruntime_DISABLE_CONTRIB_OPS=OFF', '-Donnxruntime_DISABLE_ML_OPS=OFF',
                '-Donnxruntime_DISABLE_SPARSE_TENSORS=OFF', '-Donnxruntime_ENABLE_CPUINFO=ON',
                # ORT 1.32 maps USE_TELEMETRY=ON with the AUTO backend to 1DS network telemetry; ship none.
                '-Donnxruntime_USE_TELEMETRY=OFF', '-Donnxruntime_USE_VCPKG=OFF',
                '-Donnxruntime_BUILD_CUDA_QUANT_PREPROCESS=OFF', '-Donnxruntime_CUDA_MINIMAL=OFF', '-Donnxruntime_DUMP_TENSOR=OFF',
                '-DCMAKE_C_FLAGS=/MP4', '-DCMAKE_CXX_FLAGS=/MP4',
                '-DCMAKE_C_FLAGS_RELEASE=/O2 /Ob2 /DNDEBUG', '-DCMAKE_CXX_FLAGS_RELEASE=/O2 /Ob2 /DNDEBUG',
                '-DCMAKE_EXE_LINKER_FLAGS=/machine:x64', '-DCMAKE_SHARED_LINKER_FLAGS=/machine:x64',
                '-DCMAKE_MODULE_LINKER_FLAGS=/machine:x64 delayimp.lib',
                '-DCMAKE_EXE_LINKER_FLAGS_RELEASE=/INCREMENTAL:NO',
                '-DCMAKE_SHARED_LINKER_FLAGS_RELEASE=/INCREMENTAL:NO',
                '-DCMAKE_MODULE_LINKER_FLAGS_RELEASE=/INCREMENTAL:NO',
                "-DPython_EXECUTABLE=R:/final-venv/Scripts/python.exe",
                # Without this, find_package(Python3) in the ONNX tree picks up an unpinned system Python.
                "-DPython3_EXECUTABLE=R:/final-venv/Scripts/python.exe",
                '-DPython_INCLUDE_DIR=R:/Python-3.13.15/Include',
                '-DPython_LIBRARY=R:/Python-3.13.15/libs/python313.lib',
                '-DPython_RUNTIME_LIBRARY=R:/Python-3.13.15/PCbuild/amd64/python313.dll'
            )
            Invoke-Python -Label 'audit-onnx-build-dependencies' -Python $bootstrapPythonExe -Arguments @((Join-Path $projectRoot 'packaging/dependency_audit.py'), '--report', (Join-Path $logRoot 'onnx-build-dependency-audit.json')) -WorkingDirectory $projectRoot
            Invoke-Python -Label 'secure-onnx-runtime-pip' -Python $finalPythonExe -Arguments @((Join-Path $projectRoot 'packaging/bootstrap_pip.py')) -WorkingDirectory $projectRoot
            # FindPython's NumPy component imports numpy from Python_EXECUTABLE (final-venv); give it the
            # source-built NumPy 2.5.5 wheel offline, before the runtime audit, as FinalInventory installs it later.
            Invoke-Python -Label 'install-native-numpy-for-onnx' -Python $finalPythonExe -Arguments @('-m', 'pip', 'install', '--disable-pip-version-check', '--no-input', '--no-deps', '--no-index', '--find-links', $wheelsRoot, 'numpy==2.5.5') -WorkingDirectory $NativeRoot
            Invoke-Python -Label 'audit-onnx-runtime-dependencies' -Python $finalPythonExe -Arguments @((Join-Path $projectRoot 'packaging/dependency_audit.py'), '--report', (Join-Path $logRoot 'onnx-runtime-dependency-audit.json')) -WorkingDirectory $projectRoot
            Invoke-Logged -Label 'onnx-fresh-cmake-configure' -Executable $cmakeExe -Arguments (@('-S', 'R:/onnxruntime/cmake', '-B', 'R:/onnxruntime-build/Release', '-G', 'Ninja') + $cmakeDefinitions) -WorkingDirectory $projectRoot
            Invoke-Logged -Label 'onnx-cmake-build' -Executable $cmakeExe -Arguments @('--build', 'R:/onnxruntime-build/Release', '--config', 'Release', '--parallel', '4') -WorkingDirectory $projectRoot
            # '--build' without '--update': package the tree configured above. Without it build.py implies
            # --update and reconfigures with its own defaults (bootstrap Python, 1DS telemetry, memleak checker).
            Invoke-Python -Label 'onnx-runtime-python-wheel' -Python $bootstrapPythonExe -Arguments @($onnxBuildScript, '--build_dir', 'R:/onnxruntime-build', '--config', 'Release', '--build', '--build_wheel', '--skip_tests', '--skip_submodule_sync', '--skip_pip_install', '--cmake_generator', 'Ninja') -WorkingDirectory $NativeRoot
            if ($Build) {
                $onnxWheels = @(Get-ChildItem -LiteralPath $onnxRoot -Filter 'onnxruntime-1.32.0-*.whl' -File -Recurse) + @(Get-ChildItem -LiteralPath $onnxBuild -Filter 'onnxruntime-1.32.0-*.whl' -File -Recurse)
                $onnxWheels = @($onnxWheels | Sort-Object FullName -Unique)
                if ($onnxWheels.Count -ne 1) { throw "Expected one ONNX Runtime 1.32.0 wheel from the pinned source build, found $($onnxWheels.Count)" }
                # Fail closed if any binary in the wheel carries 1DS (cpp_client_telemetry) markers.
                Invoke-Python -Label 'onnx-wheel-no-1ds-telemetry' -Python $bootstrapPythonExe -Arguments @('-I', (Join-Path $projectRoot 'packaging/store/native-recipes/check_onnx_no_1ds.py'), $onnxWheels[0].FullName) -WorkingDirectory $NativeRoot
                $targetWheel = Join-Path $wheelsRoot $onnxWheels[0].Name
                if (Test-Path -LiteralPath $targetWheel) { throw "Refusing to overwrite an existing native wheel: $targetWheel" }
                Copy-Item -LiteralPath $onnxWheels[0].FullName -Destination $targetWheel
            }
        }
        'PyInstaller' {
            $pipBootstrap = Join-Path $projectRoot 'packaging/bootstrap_pip.py'
            $releaseConstraints = Join-Path $projectRoot 'packaging/release-constraints.txt'
            Assert-Inputs @($bootstrapPythonExe, (Join-Path $NativeRoot 'run_waf.py'), (Join-Path $sourceRoot 'pyinstaller-source/pyinstaller-6.22.3/pyproject.toml'), $pipBootstrap, $releaseConstraints, (Join-Path $NativeRoot 'store-build-tools-lock.txt'))
            Invoke-Python -Label 'secure-pyinstaller-pip' -Python $bootstrapPythonExe -Arguments @($pipBootstrap) -WorkingDirectory $projectRoot
            Invoke-Python -Label 'pin-pyinstaller-build-tools' -Python $bootstrapPythonExe -Arguments @('-m', 'pip', 'install', '--disable-pip-version-check', '--no-input', '--only-binary=:all:', '--require-hashes', '-r', (Join-Path $NativeRoot 'store-build-tools-lock.txt')) -WorkingDirectory $projectRoot
            Invoke-Python -Label 'audit-pyinstaller-build-dependencies' -Python $bootstrapPythonExe -Arguments @((Join-Path $projectRoot 'packaging/dependency_audit.py'), '--report', (Join-Path $logRoot 'pyinstaller-build-dependency-audit.json')) -WorkingDirectory $projectRoot
            Invoke-Python -Label 'pyinstaller-bootloader' -Python $bootstrapPythonExe -Arguments @((Join-Path $NativeRoot 'run_waf.py'), 'all') -WorkingDirectory $NativeRoot
            Invoke-Python -Label 'wheel-pyinstaller' -Python $bootstrapPythonExe -Arguments @('-m', 'pip', 'wheel', '--no-deps', '--no-build-isolation', '--no-index', '--wheel-dir', $wheelsRoot, (Join-Path $sourceRoot 'pyinstaller-source/pyinstaller-6.22.3')) -WorkingDirectory $NativeRoot
        }
        'FinalInventory' {
            $pipBootstrap = Join-Path $projectRoot 'packaging/bootstrap_pip.py'
            $releaseConstraints = Join-Path $projectRoot 'packaging/release-constraints.txt'
            # original-distributions.json and final-pure-requirements-no-omega.txt are historical receipts of the 1.1.0 build;
            # the current Store runtime is checked against the separate expected inventory.
            Assert-Inputs @($finalPythonExe, (Join-Path $NativeRoot 'expected-store-inventory.json'), (Join-Path $NativeRoot 'expected-store-pure-requirements.txt'), (Join-Path $NativeRoot 'expected-store-pure-lock.txt'), (Join-Path $NativeRoot 'stage-original-omegaconf.py'), $pipBootstrap, $releaseConstraints)
            Invoke-Python -Label 'secure-final-inventory-pip' -Python $finalPythonExe -Arguments @($pipBootstrap) -WorkingDirectory $NativeRoot
            Invoke-Python -Label 'install-pure-pins' -Python $finalPythonExe -Arguments @('-m', 'pip', 'install', '--disable-pip-version-check', '--no-input', '--only-binary=:all:', '--require-hashes', '--no-deps', '-r', (Join-Path $NativeRoot 'expected-store-pure-lock.txt')) -WorkingDirectory $NativeRoot
            $nativePins = @('brotli==1.2.1', 'cffi==2.1.1', 'charset-normalizer==3.5.1', 'cryptography==51.0.1', 'greenlet==3.5.6', 'numpy==2.5.5', 'onnxruntime==1.32.0', 'opencv-python-headless==5.0.0.93', 'pillow==13.0.0', 'pyclipper==1.4.0', 'pyinstaller==6.22.3', 'pymupdf==1.28.2', 'PyYAML==6.0.3', 'shapely==2.1.2', 'PySide6==6.12.1', 'shiboken6==6.12.1', 'lingua-language-detector==2.2.0')
            foreach ($pin in $nativePins) {
                # A direct URL would be downloaded despite --no-index.
                if ($pin -notmatch '\A[A-Za-z0-9][A-Za-z0-9_.-]*==[0-9]+(\.[0-9]+)*\z') { throw "Native pin must be name==version: $pin" }
                Invoke-Python -Label ("install-native-{0}" -f ($pin -replace '[^A-Za-z0-9.-]', '_')) -Python $finalPythonExe -Arguments @('-m', 'pip', 'install', '--disable-pip-version-check', '--no-input', '--no-deps', '--no-index', '--find-links', $wheelsRoot, $pin) -WorkingDirectory $NativeRoot
            }
            Invoke-Python -Label 'stage-original-omegaconf' -Python $finalPythonExe -Arguments @((Join-Path $NativeRoot 'stage-original-omegaconf.py'), '--original-site-packages', (Join-Path $NativeRoot 'original-inputs/omegaconf'), '--destination-site-packages', (Join-Path $NativeRoot 'final-venv/Lib/site-packages')) -WorkingDirectory $NativeRoot
            Invoke-Python -Label 'audit-final-runtime-dependencies' -Python $finalPythonExe -Arguments @((Join-Path $projectRoot 'packaging/dependency_audit.py'), '--report', (Join-Path $logRoot 'final-runtime-dependency-audit.json')) -WorkingDirectory $projectRoot
            Stage-FrameworkRuntime
            $validation = @'
import importlib.metadata as md, json, re, sys
from packaging.utils import canonicalize_name
from pathlib import Path
root, project = map(Path, sys.argv[1:])
inventory = {canonicalize_name(k): str(v) for k, v in json.loads((root / "expected-store-inventory.json").read_text(encoding="utf-8")).items()}
active = {}
security_packages = {"certifi", "pip", "setuptools", "wheel", "brotli", "pillow"}
security_minimums = {
    "certifi": (2026, 11, 20),
    "pip": (26, 3, 1),
    "setuptools": (84, 2, 1),
    "wheel": (0, 48, 0),
    "brotli": (1, 2, 1),
    "pillow": (13, 0, 0),
}
for raw in (project / "packaging" / "release-constraints.txt").read_text(encoding="utf-8").splitlines():
    line = raw.partition("#")[0].strip()
    match = re.fullmatch(r"([A-Za-z0-9_.-]+)==([A-Za-z0-9_.+-]+)", line)
    if match:
        name = canonicalize_name(match.group(1))
        if name in security_packages:
            active[name] = match.group(2)
for name, minimum in security_minimums.items():
    actual = active.get(name)
    if actual is None or not re.fullmatch(r"\d+(?:\.\d+)*", actual):
        raise SystemExit(f"release constraints are missing a supported active security pin: {name}")
    if tuple(map(int, actual.split("."))) < minimum:
        raise SystemExit(f"active security pin is below the required minimum: {name} {actual}")
expected = dict(inventory)
for name in tuple(expected):
    if name in active:
        expected[name] = active[name]
expected["pip"] = active["pip"]
site = root / "final-venv" / "Lib" / "site-packages"
actual = {canonicalize_name(d.metadata["Name"]): d.version for d in md.distributions(path=[str(site)]) if d.metadata.get("Name")}
diff = {name: (version, actual.get(name)) for name, version in expected.items() if actual.get(name) != version}
if diff:
    raise SystemExit("current runtime inventory mismatch against the expected Store inventory and active security pins: " + repr(diff))
unexpected = sorted(set(actual) - set(expected))
if unexpected:
    raise SystemExit("final runtime has distributions outside the expected Store inventory: " + repr(unexpected))
import hashlib, ssl
import certifi
from cryptography.hazmat.backends.openssl import backend as cryptography_backend
if not ssl.OPENSSL_VERSION.startswith("OpenSSL 3.5.10 "):
    raise SystemExit(f"final runtime _ssl must use statically linked OpenSSL 3.5.10, found {ssl.OPENSSL_VERSION}")
cryptography_openssl = cryptography_backend.openssl_version_text()
if not cryptography_openssl.startswith("OpenSSL 4.1.1 "):
    raise SystemExit(f"cryptography must use statically linked OpenSSL 4.1.1, found {cryptography_openssl}")
context = ssl.create_default_context(cafile=certifi.where())
if context.cert_store_stats()["x509_ca"] < 100:
    raise SystemExit("certifi CA bundle did not load into the default SSL context")
expected_digests = {
    "sha256": "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad",
    "sha3_256": "3a985da74fe225b2045c172d6bd390bd855f086e3e9d525b46bfe24511431532",
    "blake2b": "ba80a53f981c4d0d6a2797b69f12f6e94c212f14685ac4b74b12bb6fdbffa2d17d87c5392aab792dc252d5de4533cc9518d38aa8dbf1925ab92386edd4009923",
}
for name, digest in expected_digests.items():
    if name not in hashlib.algorithms_available or hashlib.new(name, b"abc").hexdigest() != digest:
        raise SystemExit(f"hashlib {name} is unavailable or wrong in the final runtime")
# OpenSSL is static in _ssl/_hashlib and cryptography: the runtime must ship no OpenSSL DLL.
runtime_roots = (Path(sys._base_executable).resolve().parent, root / "final-venv")
shared_openssl = sorted(str(path) for base in runtime_roots for path in base.rglob("*.dll") if re.match(r"(?i)lib(crypto|ssl)", path.name))
if shared_openssl:
    raise SystemExit("final runtime ships OpenSSL DLLs despite the static OpenSSL build: " + repr(shared_openssl))
print("EXPECTED_STORE_DISTRIBUTIONS=" + str(len(inventory)))
print("ACTIVE_PIP=" + actual["pip"])
print("OPENSSL_VERSION=" + ssl.OPENSSL_VERSION)
print("CRYPTOGRAPHY_OPENSSL_VERSION=" + cryptography_openssl)
print("CERTIFI_CA=" + str(context.cert_store_stats()["x509_ca"]))
print("SHARED_OPENSSL_DLLS=0")
'@
            # Windows PowerShell 5.1 drops the double quotes inside a native argument; run it from a file.
            $validationScript = Join-Path $NativeRoot 'validate-current-version-inventory.py'
            if ($Build) { [IO.File]::WriteAllText($validationScript, $validation, (New-Object Text.UTF8Encoding $false)) }
            Invoke-Python -Label 'validate-current-version-inventory' -Python $finalPythonExe -Arguments @($validationScript, $NativeRoot, $projectRoot) -WorkingDirectory $NativeRoot
        }
    }
}

$allStages = @('Bootstrap', 'OpenSSL', 'OpenSSLCPython', 'CPython', 'Qt', 'PySide', 'NativeWheels', 'Lingua', 'MuPDF', 'ONNXRuntime', 'PyInstaller', 'FinalInventory')
$selectedStages = if ($Stage -contains 'All') { $allStages } else { $allStages | Where-Object { $Stage -contains $_ } }
if (-not $selectedStages) { throw 'No rebuild stages were selected.' }

if (-not $Build) {
    Write-Output 'PLAN ONLY: no compiler or native build command will run. Pass -Build to execute the selected stages.'
    Write-Output "Project checkout: $projectRoot"
    Write-Output "Native output root: $NativeRoot"
    Write-Output "Tools root: $ToolsRoot"
    Write-Output 'Historical inputs: CPython 3.13.15; OpenSSL 4.0.2 (active security source 4.1.1); Qt/PySide 6.11.2 (active Qt 6.12.1, Qt PDF 6.140.1, PySide 6.12.1); MSVC 19.39.33523; SDK 10.0.26100.0; VCLibs 14.40.33728.0.'
    Write-Output 'Tool acquisition remains an explicit prerequisite; this script does not install Visual Studio, Windows SDK, VCLibs, Perl, Rust, or LLVM.'
}
else {
    New-Item -ItemType Directory -Force -Path $NativeRoot, $logRoot, $wheelsRoot | Out-Null
    Set-ToolEnvironment
}

try {
    foreach ($selected in $selectedStages) { Run-Stage -Name $selected }
}
finally {
    if ($script:createdRDrive) {
        & subst.exe R: /D
        if ($LASTEXITCODE -ne 0) { Write-Warning 'Could not remove the temporary R: mapping after the build stages.' }
    }
}

if ($Build) { Write-Output 'Native rebuild stages completed; this is not a claim that a fresh MSIX was built or Store-certified.' }
