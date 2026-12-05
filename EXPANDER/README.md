# EXPANDER — Módulo Expansor de Sensores

Placa com **STM32F103C8T6** que lê 10 entradas analógicas e um termopar tipo K (MAX6675) e envia tudo pela rede **CAN**. Inclui um app de Windows que configura a placa pelo **ST-Link**, sem abrir a STM32CubeIDE.

- **Firmware:** 2.3.1 (`Core/Inc/config.h`, `FW_VERSAO`)
- **App configurador:** 2.4.3 (`app/`)

## Por onde começar

| Documento | Para quê |
| --- | --- |
| [`MANUAL_DE_USO.md`](MANUAL_DE_USO.md) | Usar a placa e o app: conectar, configurar, tabelas NTC, dash ProTune, backup |
| [`docs/CONFIGURACAO_VIA_STLINK.md`](docs/CONFIGURACAO_VIA_STLINK.md) | Contrato firmware ↔ app: mapa de memória, estruturas, comandos, histórico de versões |
| [`docs/PROTUNE.md`](docs/PROTUNE.md) | Formato dos arquivos da dash ProTune (`.cmc` / `.INI`) |
| [`app/LEIA-ME.md`](app/LEIA-ME.md) | Usar e manter o app (ambiente Python, testes, gerar o `.exe`) |

## Compilar o firmware

1. Abra a pasta como projeto na **STM32CubeIDE 1.14.1** (`File › Open Projects from File System…`).
2. **Project › Clean…** e depois **Project › Build Project**.
3. Grave com o ST-Link (**Run**).

Não edite à mão `Core/Inc/tabela_ntc_mte4053.h` nem `app/configurador/tabelas_ntc.py`: eles são gerados por `python tools/gerar_tabela_ntc.py`.

## Gerar o app

```powershell
cd app
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
powershell -ExecutionPolicy Bypass -File gerar_exe.ps1
```

O `.exe` sai em `app\dist\`. A versão pronta já está no repositório (`app/dist/ConfiguradorSensorModule.exe`, único executável liberado no `.gitignore`): quem só vai usar o app não precisa do Python. Se ele não abrir, veja [Se o executável não abrir](MANUAL_DE_USO.md#se-o-executável-não-abrir).

## Estrutura

```
EXPANDER/
├── Core/, Drivers/, *.ioc, *.ld   projeto da STM32CubeIDE (firmware)
├── app/                           app configurador (Python + PySide6 + pyOCD)
├── docs/                          documentação técnica
└── tools/                         gerador da tabela NTC
```
