$ErrorActionPreference='Stop'
# Historical record of an earlier ONNX Runtime resume build: do not use. It builds from an existing configured tree and
# runs setup.py bdist_wheel without check_onnx_no_1ds.py, so a tree configured with ONNX Runtime 1.32 defaults could ship
# 1DS telemetry. The ONNXRuntime stage of rebuild-native.ps1 replaces it.
throw 'resume-onnxruntime-sdk.ps1 is historical, do not use it: run rebuild-native.ps1 -Build -Stage ONNXRuntime, which builds without telemetry, packages with --build and rejects 1DS before copying the wheel.'
$taskExpected=Join-Path (Get-Location) 'build/desktop/native-14.40'
$taskRLine=@(& subst) | Where-Object { $_ -match '^R:' }
if (-not $taskRLine) { & subst R: $taskExpected; if ($LASTEXITCODE -ne 0) {throw 'Cannot map workspace'}; $taskRLine=@(& subst)|Where-Object {$_ -match '^R:'} }
if (@($taskRLine).Count -ne 1) {throw 'Ambiguous R mapping'}
$taskActual=($taskRLine -split '=>',2)[1].Trim()
if (-not [string]::Equals([IO.Path]::GetFullPath($taskActual),[IO.Path]::GetFullPath($taskExpected),[StringComparison]::OrdinalIgnoreCase)) {throw 'R: must target workspace native directory'}
. build/desktop/native-14.40/activate.ps1
$env:CL='/wd4189 /external:env:INCLUDE'
$taskAuditScript=Join-Path (Get-Location) 'packaging/dependency_audit.py'
$taskBootstrapScript=Join-Path (Get-Location) 'packaging/bootstrap_pip.py'
if (-not (Test-Path -LiteralPath $taskAuditScript)) {throw 'Dependency security gate is missing'}
foreach ($taskAuditPython in @('R:/bootstrap/Scripts/python.exe')) {
    & $taskAuditPython $taskBootstrapScript
    if ($LASTEXITCODE -ne 0) {throw 'Could not qualify the native build environment pip'}
    $taskAuditReport=Join-Path $taskExpected ('dependency-audit-resume-onnxruntime-sdk-' + ([guid]::NewGuid().ToString('N')) + '.json')
    & $taskAuditPython $taskAuditScript --report $taskAuditReport
    if ($LASTEXITCODE -ne 0) {throw 'Dependency security gate blocked the native resume build'}
}
$taskCMake=Join-Path $taskExpected 'bootstrap/Lib/site-packages/cmake/data/bin/cmake.exe'
& $taskCMake --build R:/onnxruntime-build/Release --config Release --target onnxruntime_pybind11_state -- -j4 2>&1 | Tee-Object build/desktop/native-14.40/onnxruntime-build-5.log
if ($LASTEXITCODE -ne 0) {exit $LASTEXITCODE}
Push-Location R:/onnxruntime-build/Release
try { & R:/bootstrap/Scripts/python.exe R:/onnxruntime/setup.py bdist_wheel 2>&1 | Tee-Object R:/onnxruntime-wheel-build.log; exit $LASTEXITCODE } finally { Pop-Location }
