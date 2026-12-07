# 首次安装客户端依赖（乙、丙、丁在自己机器上各跑一次）
# 用法：powershell -ExecutionPolicy Bypass -File scripts\install-client.ps1
# 说明：后端固定 TensorFlow 2.16.1 + Keras 3.15.1（见 backend/requirements.txt），
#       界面依赖 PySide6，采集依赖 OpenCV；三者共用同一解释器。
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

Write-Host "安装后端依赖（乙）：backend/requirements.txt"
python -m pip install -r backend/requirements.txt
Write-Host "安装采集依赖（丁）：camera/requirements.txt"
python -m pip install -r camera/requirements.txt
Write-Host "安装界面依赖（丙）：frontend/requirements.txt"
python -m pip install -r frontend/requirements.txt

Write-Host "自检：python main.py --check"
python main.py --check
