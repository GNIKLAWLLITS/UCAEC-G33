# 用 PyInstaller 目录模式构建 Windows 客户端发布目录（README §8）
# 用法：powershell -ExecutionPolicy Bypass -File scripts\build-client.ps1
# 产物：dist\TeachableReality\TeachableReality.exe，双击即可运行
# 注意：TensorFlow 体积大，构建需要几分钟；首次运行需放行未签名 DLL（Smart App Control）。
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

python -c "import PyInstaller" 2>$null
if ($LASTEXITCODE -ne 0) {
    throw "未安装 PyInstaller，请先执行：python -m pip install pyinstaller"
}

$name = "TeachableReality"
$sep = ";"
$data = @(
    "models${sep}models",
    "demo-programs${sep}demo-programs"
)

$arguments = @(
    "--noconfirm", "--clean", "--onedir", "--windowed",
    "--name", $name,
    "--paths", ".",
    "--hidden-import", "PySide6.QtCore",
    "--hidden-import", "PySide6.QtGui",
    "--hidden-import", "PySide6.QtWidgets",
    "--collect-submodules", "backend",
    "--collect-submodules", "frontend",
    "--collect-submodules", "camera",
    "--collect-data", "keras",
    "--collect-data", "tensorflow"
)
foreach ($item in $data) { $arguments += @("--add-data", $item) }

python -m PyInstaller @arguments main.py
if ($LASTEXITCODE -ne 0) { throw "PyInstaller 构建失败" }

$dist = Join-Path $root "dist\$name"
# 示例程序和模型放在主程序旁边，方便用户直接绑定、也便于替换
Copy-Item -Recurse -Force (Join-Path $root "demo-programs") $dist
New-Item -ItemType Directory -Force -Path (Join-Path $dist "models\mobilenetv3-small") | Out-Null
if (Test-Path (Join-Path $root "models\mobilenetv3-small\saved_model.pb")) {
    Copy-Item -Recurse -Force (Join-Path $root "models\mobilenetv3-small\*") (Join-Path $dist "models\mobilenetv3-small")
} else {
    Write-Host "提示：models\mobilenetv3-small 还没有 SavedModel，发布目录仅含占位说明。"
}
New-Item -ItemType Directory -Force -Path (Join-Path $dist "data") | Out-Null

Write-Host "构建完成：$dist"
Write-Host "断网验收请参考 README 第 6 节；项目数据会写入 $dist\data。"
