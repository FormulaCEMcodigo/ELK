# gerar_exe.ps1 — gera dist\ConfiguradorSensorModule.exe (um único arquivo, sem precisar de Python).
#
# Uso (dentro da pasta app):
#   powershell -ExecutionPolicy Bypass -File gerar_exe.ps1
#
# Pré-requisito: ambiente virtual criado com
#   python -m venv .venv
#   .venv\Scripts\python -m pip install -r requirements.txt

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$py = ".\.venv\Scripts\python.exe"

# Por que cada opção:
#   --onefile / --windowed     um .exe só, sem janela preta de console.
#   --collect-submodules pyocd o pyOCD carrega drivers de probe (ST-Link, CMSIS-DAP...)
#                              dinamicamente; sem isto o PyInstaller não os encontra.
#   --copy-metadata pyocd      esses drivers são registrados como "entry points" nos
#                              metadados do pacote; sem eles nenhum probe é listado.
#   --collect-data pyocd       arquivos de dados internos do pyOCD (descrições de alvos).
#   --collect-all libusb_package  a DLL do libusb, que o pyOCD usa para falar com a USB.
#   --collect-all cmsis_pack_manager  o pyOCD importa este pacote ao iniciar; ele tem uma
#                              DLL nativa (e arquivos auxiliares) que precisam ir juntos,
#                              senao o exe falha com "cannot load library ... error 0x7e".
#   --exclude-module ...       módulos grandes do Qt que o app não usa (exe menor).
& $py -m PyInstaller iniciar.py `
    --name ConfiguradorSensorModule `
    --onefile --windowed --noconfirm --clean `
    --collect-submodules pyocd `
    --copy-metadata pyocd `
    --collect-data pyocd `
    --collect-all libusb_package `
    --collect-all cmsis_pack_manager `
    --exclude-module PySide6.QtWebEngineCore `
    --exclude-module PySide6.QtWebEngineWidgets `
    --exclude-module PySide6.QtQml `
    --exclude-module PySide6.QtQuick `
    --exclude-module PySide6.Qt3DCore `
    --exclude-module PySide6.QtPdf `
    --exclude-module tkinter

# Confere se o exe gerado está completo (pyOCD, libusb, Qt e protocolo).
$p = Start-Process -FilePath ".\dist\ConfiguradorSensorModule.exe" -ArgumentList "--autoteste" -Wait -PassThru
if ($p.ExitCode -ne 0) {
    Write-Error "O autoteste do .exe falhou (código $($p.ExitCode))."
}
Write-Host "OK: dist\ConfiguradorSensorModule.exe gerado e conferido."
