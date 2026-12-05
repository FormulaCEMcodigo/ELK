"""
gerar_config.py — gera o arquivo binário de configuração do Módulo Expansor (firmware v2.0).

Serve para testar a configuração via ST-Link ANTES de o app existir: o .bin gerado
é gravado no endereço 0x0800FC00 com o STM32CubeProgrammer. Este script também é a
referência de como o app deve montar a struct ConfigModulo (Core/Inc/config.h).

Uso:
    python gerar_config.py                 -> gera config_padrao.bin (valores de fábrica)
    python gerar_config.py minha.bin       -> gera com os valores editados em CONFIG abaixo

Depois, no STM32CubeProgrammer: "Erasing & Programming" -> arquivo .bin,
"Start address" = 0x0800FC00 -> Start Programming -> reset na placa.
"""

import struct
import sys
import zlib

# ---------------------------------------------------------------------------
# Edite aqui. Os valores abaixo são os de fábrica (iguais ao firmware 1.x).
# ---------------------------------------------------------------------------
MEDIA_SIMPLES, MEDIA_TRUNCADA, SLEW_RATE = 0, 1, 2       # TipoFiltro
TERMOPAR, VAZIO = 10, 0xFF                               # fontes especiais do mapa
DESABILITADO = 0xFFFF                                    # ID que desliga um quadro

CONFIG = {
    "can_id_tx": [0x466, 0x467, 0x468],   # ID de cada um dos 3 quadros (0..0x7FF ou DESABILITADO)
    "can_id_rx": 0x2FA,                   # ID aceito pelo filtro de recepção
    "can_bitrate_kbps": 500,              # 125, 250, 500 ou 1000
    "periodo_envio_ms": 0,                # 0 = a cada bloco (~100 Hz); senão intervalo em ms (máx. 10000)
    "usar_termopar": 1,                   # 1 = lê o MAX6675, 0 = não lê (envia 0)
    # filtro de cada Input 1..10
    "filtro": [MEDIA_SIMPLES, MEDIA_SIMPLES, MEDIA_TRUNCADA, MEDIA_TRUNCADA,
               SLEW_RATE, SLEW_RATE, SLEW_RATE,
               MEDIA_SIMPLES, MEDIA_SIMPLES, MEDIA_SIMPLES],
    # parâmetro do filtro por entrada (1..4095): Slew = passo a cada 10 ms; Kalman = dinâmica
    "param_filtro": [20] * 10,
    # o que vai em cada slot (2 bytes) de cada quadro: 0..9 = Input 1..10
    "mapa": [[0, 1, 2, 3],
             [4, 5, 6, 7],
             [8, 9, TERMOPAR, VAZIO]],
    # conversão de cada Input 1..10: 0 = nenhuma (envia ADC), 1 = NTC MTE-4053 (envia °C x 10)
    "conversao": [0] * 10,
}

# ---------------------------------------------------------------------------
# Layout binário — NÃO mexer sem mudar config.h junto (e incrementar CONFIG_VERSAO).
# '<' = little-endian, sem alinhamento automático (os "x" são os bytes reservados).
# ---------------------------------------------------------------------------
CONFIG_MAGIC = 0x47464353      # 'SCFG'
CONFIG_VERSAO = 2
FORMATO_SEM_CRC = "<IHH" "3H" "H" "H" "H" "B3x" "10B2x" "10H" "12B" "10B" "14x"   # 92 bytes
TAMANHO = struct.calcsize(FORMATO_SEM_CRC) + 4                                  # 96 bytes


def montar(cfg: dict) -> bytes:
    corpo = struct.pack(
        FORMATO_SEM_CRC,
        CONFIG_MAGIC, CONFIG_VERSAO, TAMANHO,
        *cfg["can_id_tx"],
        cfg["can_id_rx"],
        cfg["can_bitrate_kbps"],
        cfg["periodo_envio_ms"],
        cfg["usar_termopar"],
        *cfg["filtro"],
        *cfg["param_filtro"],
        *[f for quadro in cfg["mapa"] for f in quadro],
        *cfg["conversao"],
    )
    # CRC32 IEEE (o mesmo que o firmware calcula em Config_CRC32) sobre os 92 bytes.
    return corpo + struct.pack("<I", zlib.crc32(corpo))


if __name__ == "__main__":
    saida = sys.argv[1] if len(sys.argv) > 1 else "config_padrao.bin"
    dados = montar(CONFIG)
    assert len(dados) == 96
    with open(saida, "wb") as f:
        f.write(dados)
    print(f"{saida}: {len(dados)} bytes, CRC32 = 0x{struct.unpack('<I', dados[-4:])[0]:08X}")
    print("Grave no endereço 0x0800FC00 com o STM32CubeProgrammer e dê reset na placa.")
