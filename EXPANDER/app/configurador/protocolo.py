"""
protocolo.py — formato binário compartilhado entre o app e o firmware v2.0.

Este módulo é a versão em Python de Core/Inc/config.h. Ele NÃO conversa com o
hardware: só converte bytes <-> objetos e valida valores. Por isso dá para testá-lo
sem placa nenhuma (ver testes/test_protocolo.py).

Se o layout mudar no firmware (config.h), este arquivo precisa mudar junto.
Referência completa: docs/CONFIGURACAO_VIA_STLINK.md
"""

from __future__ import annotations

import struct
import zlib
from dataclasses import dataclass, field

from .tabelas_ntc import TABELAS as _TABELAS_FIXAS

# Tabelas de conversão em uso: as fixas (MTE-4053) + as personalizadas lidas da placa
# (códigos 16..23), registradas por definir_tabelas_da_placa().
_TABELAS_NTC = dict(_TABELAS_FIXAS)

# ===========================================================================
# ENDEREÇOS FIXOS NA PLACA (iguais a config.h / STM32F103C8TX_FLASH.ld)
# ===========================================================================
CONFIG_FLASH_ENDERECO = 0x0800FC00   # página de configuração na flash
LIVE_RAM_ENDERECO = 0x20004F00       # área ao vivo na RAM

# Offsets dentro da área ao vivo (AreaAoVivo)
OFF_LIVE_COMANDO = 48
OFF_LIVE_RESULTADO = 49
OFF_LIVE_CFG_ATIVA = 52
OFF_LIVE_CFG_PENDENTE = 148

# ===========================================================================
# CONSTANTES
# ===========================================================================
NUM_ENTRADAS = 10
NUM_QUADROS = 3
SLOTS_POR_QUADRO = 4

CONFIG_MAGIC = 0x47464353   # "SCFG"
CONFIG_VERSAO = 2           # v2 (firmware 2.1): campo conversao[]
CONFIG_VERSAO_ANTIGA = 1    # v1 (firmware 2.0): mesmo layout, sem conversao[]
FW_COM_CONVERSAO = 0x00020100   # primeiro firmware que entende conversao[] (2.1.0)
FW_COM_KALMAN_PULSOS = 0x00020200   # primeiro com Kalman, pulsos e taxa livre (2.2.0)
FW_COM_TABELAS = 0x00020300         # tabelas personalizadas, prévia CAN, taxa pelo app (2.3.0)
LIVE_MAGIC = 0x45564C53     # "SLVE"
LIVE_VERSAO = 2             # v2 (fw 2.2): amostragem, limite do ADC, N e carga da CPU; 252 bytes
LIVE_VERSAO_ANTIGA = 1      # v1 (fw 2.0/2.1): 244 bytes

# Tipos de filtro (enum TipoFiltro). O número é o que vai gravado na flash.
FILTRO_MEDIA_SIMPLES = 0
FILTRO_MEDIA_TRUNCADA = 1
FILTRO_SLEW_RATE = 2
FILTRO_KALMAN = 3
NOMES_FILTRO = {
    FILTRO_MEDIA_SIMPLES: "Média simples",
    FILTRO_MEDIA_TRUNCADA: "Média truncada",
    FILTRO_SLEW_RATE: "Slew rate (limita variação)",
    FILTRO_KALMAN: "Kalman adaptativo",
}
DESCRICAO_FILTRO = {
    FILTRO_MEDIA_SIMPLES: "Média das amostras de cada bloco de 10 ms. Bom para a maioria dos sensores.",
    FILTRO_MEDIA_TRUNCADA: "Ignora 1/6 das amostras de cada ponta (as maiores e as menores) e faz "
                           "a média do resto. Bom contra picos de ruído.",
    FILTRO_SLEW_RATE: "Média + limite de quanto o valor pode mudar a cada 10 ms (passo). "
                      "Deixa o sinal mais suave, mas mais lento para reagir.",
    FILTRO_KALMAN: "Estima o ruído do próprio sinal a cada bloco e decide sozinho o quanto "
                   "confiar em cada leitura: suaviza mais quando há ruído e responde rápido "
                   "quando o sinal está limpo. Ajuste a dinâmica: maior = acompanha mudanças "
                   "mais rápido.",
}
# O que o "parâmetro do filtro" (param_filtro) significa em cada filtro: (rótulo, sufixo)
PARAMETRO_FILTRO = {
    FILTRO_SLEW_RATE: ("Passo máximo", " contagens / 10 ms"),
    FILTRO_KALMAN: ("Dinâmica do sinal", ""),
}

# Conversão aplicada a cada entrada (enum TipoConversao). Gravada na flash.
CONV_NENHUMA = 0
CONV_NTC_MTE4053 = 1
CONV_FREQUENCIA = 2      # fw 2.2: frequência dos pulsos em décimos de Hz (wheel speed etc.)
CONVERSOES_PULSO = (CONV_FREQUENCIA,)
NOMES_CONVERSAO = {
    CONV_NENHUMA: "Nenhuma (envia ADC)",
    CONV_NTC_MTE4053: "NTC MTE-4053 (envia °C)",
    CONV_FREQUENCIA: "Frequência de pulsos (envia Hz)",
}
NOMES_CONVERSAO_CURTO = {CONV_NENHUMA: "Sem conversão", CONV_NTC_MTE4053: "NTC · MTE-4053",
                         CONV_FREQUENCIA: "Frequência"}
# Limiares do comparador de pulsos no firmware (processamento.h), em contagens do ADC.
PULSO_LIMIAR_SUBIDA = 2000
PULSO_LIMIAR_DESCIDA = 1200
DESCRICAO_CONVERSAO = {
    CONV_NENHUMA: "Envia a contagem do ADC filtrada (0–4095).",
    CONV_NTC_MTE4053: "Converte pela tabela do sensor MTE-4053 (pull-up 1 kΩ) e envia "
                      "a temperatura em °C × 10, com sinal. Ex.: 873 = 87,3 °C.",
    CONV_FREQUENCIA: "Detecta os pulsos do sensor (wheel speed, Hall / 5 V) e envia a frequência "
                     "em Hz × 10 (1234 = 123,4 Hz), medida pelo tempo entre pulsos. O filtro não "
                     "se aplica.",
}


def eh_pulso(conversao: int) -> bool:
    return conversao in CONVERSOES_PULSO


def frequencia_maxima_pulso(taxa_amostragem_hz: float) -> float:
    """Maior frequência de pulso confiável pela amostragem: ~2 amostras em cada nível
    (taxa/4). O filtro RC da entrada também limita: ~500 Hz no hardware original."""
    return taxa_amostragem_hz / 4.0


def valor_exibicao(conversao: int, valor_live: int) -> tuple[str, str, bool]:
    """Como mostrar um valor da área ao vivo: (texto, unidade, alerta).

    valor_live é AreaAoVivo.sensores[i]: contagem do ADC, ou décimos de Hz se a
    entrada for de pulso (o firmware publica a frequência nesses canais)."""
    if eh_pulso(conversao):
        return f"{valor_live / 10:.1f}", "Hz", False
    if conversao == CONV_NENHUMA:
        return f"{valor_live}", "ADC", False
    if conversao not in _TABELAS_NTC:
        # Tabela personalizada que não existe (mais) na placa: a placa envia 32767.
        return ("—", "tabela vazia", True) if conv_eh_tabela(conversao) else (f"{valor_live}", "ADC", False)
    falha = falha_ntc(conversao, valor_live)
    if falha:
        return ("ABERTO" if falha == "aberto" else "CURTO"), "", True
    return f"{temperatura_c(conversao, valor_live):.1f}", "°C", False
NTC_ABERTO = 32767       # sensor desconectado (valor enviado no CAN)
NTC_CURTO = -32768       # sensor em curto com o GND


def _div_c(a: int, b: int) -> int:
    """Divisão inteira que trunca em direção ao zero, como o operador / do C.
    (O // do Python arredonda para baixo, o que dá diferente com números negativos.)"""
    q = abs(a) // abs(b)
    return -q if (a < 0) != (b < 0) else q


def converter(conversao: int, contagem: int) -> int:
    """Mesmo cálculo de Conversao_Aplicar()/NTC_Converter() no firmware (ntc.c).

    Retorna o valor que a placa envia no CAN, já como inteiro com sinal no caso NTC
    (°C x 10, ou NTC_ABERTO / NTC_CURTO), ou a própria contagem sem conversão.
    """
    if conversao not in _TABELAS_NTC:
        return contagem
    return converter_com_tabela(_TABELAS_NTC[conversao], contagem)


def converter_com_tabela(tabela: tuple, contagem: int) -> int:
    """NTC_Converter() do firmware para uma tabela (nome, pontos, curto, aberto)."""
    _, pontos, curto, aberto = tabela
    if contagem >= aberto:
        return NTC_ABERTO
    if contagem <= curto:
        return NTC_CURTO
    if contagem <= pontos[0][0]:
        return pontos[0][1]
    if contagem >= pontos[-1][0]:
        return pontos[-1][1]
    i = 0
    while contagem >= pontos[i + 1][0]:
        i += 1
    (c0, t0), (c1, t1) = pontos[i], pontos[i + 1]
    return t0 + _div_c((contagem - c0) * (t1 - t0), c1 - c0)


def temperatura_c(conversao: int, contagem: int) -> float | None:
    """Temperatura em °C, ou None se a entrada não é NTC ou o sensor está em falha."""
    if conversao not in _TABELAS_NTC:
        return None
    v = converter(conversao, contagem)
    return None if v in (NTC_ABERTO, NTC_CURTO) else v / 10.0


def falha_ntc(conversao: int, contagem: int) -> str | None:
    """'aberto', 'curto' ou None."""
    if conversao not in _TABELAS_NTC:
        return None
    v = converter(conversao, contagem)
    return "aberto" if v == NTC_ABERTO else "curto" if v == NTC_CURTO else None


# Fontes que podem ir nos slots dos quadros CAN
FONTE_TERMOPAR = 10
FONTE_VAZIO = 0xFF

def nome_fonte(fonte: int) -> str:
    if 0 <= fonte <= 9:
        return f"Input {fonte + 1}"
    if fonte == FONTE_TERMOPAR:
        return "Termopar"
    return "(vazio)"

FONTES_VALIDAS = list(range(10)) + [FONTE_TERMOPAR, FONTE_VAZIO]

CAN_ID_DESABILITADO = 0xFFFF
CAN_ID_STD_MAX = 0x7FF
BITRATES_KBPS = (125, 250, 500, 1000)

# Comandos e resultados da caixa de comandos
CMD_NENHUM = 0
CMD_SALVAR_CONFIG = 1
CMD_RESTAURAR_PADRAO = 2
CMD_REINICIAR = 3
CMD_GRAVAR_TABELA = 4
CMD_APAGAR_TABELA = 5

RESULTADOS = {
    0: "Nenhum comando executado",
    1: "OK",
    2: "A placa recusou a configuração (falhou na validação)",
    3: "Erro ao gravar a memória flash da placa",
    4: "Comando desconhecido pelo firmware",
}

ORIGENS_CONFIG = {
    0: "Padrão de fábrica (placa nunca configurada)",
    1: "Configuração salva na placa",
    2: "Padrão de fábrica (a configuração salva estava corrompida)",
}

STATUS_TERMOPAR = {
    0: "OK",
    1: "Termopar desconectado / aberto",
    2: "Desabilitado na configuração",
    3: "Erro de comunicação com o MAX6675",
}

# ===========================================================================
# LAYOUT BINÁRIO
# '<' = little-endian, sem preenchimento automático. 'x' = byte reservado (0).
# ===========================================================================
_FMT_CONFIG_SEM_CRC = "<IHH3HHHHB3x10B2x10H12B10BH12x"   # v2: 10B = conversao[], H = taxa (2.3)
TAMANHO_CONFIG = struct.calcsize(_FMT_CONFIG_SEM_CRC) + 4    # 96
assert TAMANHO_CONFIG == 96

_FMT_LIVE_CABECALHO = "<IHHII10HhBBIIBBH"                    # bytes 0..51
assert struct.calcsize(_FMT_LIVE_CABECALHO) == OFF_LIVE_CFG_ATIVA
TAMANHO_LIVE_V1 = OFF_LIVE_CFG_PENDENTE + TAMANHO_CONFIG      # 244 (fw 2.0/2.1)
OFF_LIVE_TAXA_MAXIMA = TAMANHO_LIVE_V1                          # 244: uint16 (v2)
TAMANHO_LIVE = TAMANHO_LIVE_V1 + 8                              # 252 (fw 2.2)
CARGA_ALERTA_PERMIL = 700       # acima de 70 % do tempo do bloco a CPU está no limite


class ErroProtocolo(Exception):
    """Os bytes lidos não são uma configuração/área ao vivo válida."""


def crc32(dados: bytes) -> int:
    """CRC32 IEEE: o mesmo que Config_CRC32() no firmware."""
    return zlib.crc32(dados) & 0xFFFFFFFF


# ===========================================================================
# CONFIGURAÇÃO
# ===========================================================================
@dataclass
class Config:
    """Espelho de ConfigModulo (config.h), com nomes iguais aos do firmware."""

    can_id_tx: list[int] = field(default_factory=lambda: [0x466, 0x467, 0x468])
    can_id_rx: int = 0x2FA
    can_bitrate_kbps: int = 500
    periodo_envio_ms: int = 0
    usar_termopar: bool = True
    filtro: list[int] = field(default_factory=lambda: [0, 0, 1, 1, 2, 2, 2, 0, 0, 0])
    param_filtro: list[int] = field(default_factory=lambda: [20] * NUM_ENTRADAS)
    mapa: list[list[int]] = field(default_factory=lambda: [
        [0, 1, 2, 3],
        [4, 5, 6, 7],
        [8, 9, FONTE_TERMOPAR, FONTE_VAZIO],
    ])
    conversao: list[int] = field(default_factory=lambda: [CONV_NENHUMA] * NUM_ENTRADAS)
    taxa_amostragem_hz: int = 0      # fw 2.3: 0 = TIM3 do .ioc; senão 100..6000 Hz por canal

    # ---------------------------------------------------------------- padrão
    @classmethod
    def padrao(cls) -> "Config":
        """Valores de fábrica, iguais a Config_Padrao() no firmware."""
        return cls()

    def copia(self) -> "Config":
        return Config.de_dict(self.para_dict())

    # ------------------------------------------------------------ binário
    def para_bytes(self, versao: int = CONFIG_VERSAO) -> bytes:
        """Monta os 96 bytes exatamente como o firmware espera, com CRC.

        versao=CONFIG_VERSAO_ANTIGA gera o formato do firmware 2.0 (só permitido se
        nenhuma entrada usar conversão, porque a v1 não tem esse campo).
        """
        problemas = self.erros()
        if problemas:
            raise ValueError("Configuração inválida: " + "; ".join(problemas))
        if versao == CONFIG_VERSAO_ANTIGA and any(self.conversao):
            raise ValueError("o formato v1 (firmware 2.0) não suporta conversão nas entradas")
        corpo = struct.pack(
            _FMT_CONFIG_SEM_CRC,
            CONFIG_MAGIC, versao, TAMANHO_CONFIG,
            *self.can_id_tx,
            self.can_id_rx,
            self.can_bitrate_kbps,
            self.periodo_envio_ms,
            1 if self.usar_termopar else 0,
            *self.filtro,
            *self.param_filtro,
            *[f for quadro in self.mapa for f in quadro],
            *(self.conversao if versao == CONFIG_VERSAO else [0] * NUM_ENTRADAS),
            self.taxa_amostragem_hz if versao == CONFIG_VERSAO else 0,
        )
        return corpo + struct.pack("<I", crc32(corpo))

    @classmethod
    def de_bytes(cls, dados: bytes) -> "Config":
        """Interpreta 96 bytes. Levanta ErroProtocolo se não for uma config válida."""
        if len(dados) < TAMANHO_CONFIG:
            raise ErroProtocolo(f"esperava {TAMANHO_CONFIG} bytes, recebi {len(dados)}")
        dados = bytes(dados[:TAMANHO_CONFIG])
        campos = struct.unpack(_FMT_CONFIG_SEM_CRC, dados[:-4])
        (crc_lido,) = struct.unpack("<I", dados[-4:])

        magic, versao, tamanho = campos[0:3]
        if magic != CONFIG_MAGIC:
            raise ErroProtocolo("assinatura (magic) da configuração não confere")
        if versao not in (CONFIG_VERSAO, CONFIG_VERSAO_ANTIGA):
            raise ErroProtocolo(f"versão de configuração {versao} não suportada "
                                f"(este app entende as versões 1 e {CONFIG_VERSAO})")
        if tamanho != TAMANHO_CONFIG:
            raise ErroProtocolo("tamanho da configuração não confere")
        if crc32(dados[:-4]) != crc_lido:
            raise ErroProtocolo("CRC não confere (dados corrompidos)")

        i = 3
        can_id_tx = list(campos[i:i + 3]); i += 3
        can_id_rx, bitrate, periodo, termopar = campos[i:i + 4]; i += 4
        filtro = list(campos[i:i + 10]); i += 10
        slew = list(campos[i:i + 10]); i += 10
        mapa_plano = list(campos[i:i + 12]); i += 12
        mapa = [mapa_plano[q * 4:(q + 1) * 4] for q in range(NUM_QUADROS)]
        # Na v1 estes 10 bytes eram reservados (sempre 0) = "sem conversão".
        conversao = list(campos[i:i + 10]) if versao == CONFIG_VERSAO else [CONV_NENHUMA] * NUM_ENTRADAS
        i += 10
        taxa = campos[i] if versao == CONFIG_VERSAO else 0

        cfg = cls(can_id_tx, can_id_rx, bitrate, periodo, bool(termopar), filtro, slew, mapa, conversao, taxa)
        # O firmware só aceita configs dentro da faixa; conferimos também.
        problemas = cfg.erros()
        if problemas or termopar > 1:
            raise ErroProtocolo("campo fora da faixa: " + "; ".join(problemas or ["usar_termopar"]))
        return cfg

    # ---------------------------------------------------------- validação
    def erros(self) -> list[str]:
        """Mesmas regras de Config_Validar() no firmware, com mensagens para o usuário.
        Lista vazia = a placa vai aceitar."""
        e: list[str] = []
        if len(self.can_id_tx) != NUM_QUADROS:
            e.append("devem existir 3 quadros CAN")
        for q, cid in enumerate(self.can_id_tx):
            if not (0 <= cid <= CAN_ID_STD_MAX or cid == CAN_ID_DESABILITADO):
                e.append(f"Quadro {q + 1}: ID 0x{cid:X} inválido (use 0x000 a 0x7FF)")
        if not 0 <= self.can_id_rx <= CAN_ID_STD_MAX:
            e.append(f"ID de recepção 0x{self.can_id_rx:X} inválido (use 0x000 a 0x7FF)")
        if self.can_bitrate_kbps not in BITRATES_KBPS:
            e.append(f"Velocidade {self.can_bitrate_kbps} kbit/s não suportada")
        if self.periodo_envio_ms != 0 and not 10 <= self.periodo_envio_ms <= 10000:
            e.append("Intervalo de envio: mínimo 10 ms (a rede aceita no máximo 100 mensagens/s) "
                     "e máximo 10000 ms")
        if len(self.filtro) != NUM_ENTRADAS or len(self.param_filtro) != NUM_ENTRADAS:
            e.append("devem existir 10 entradas")
        else:
            for i in range(NUM_ENTRADAS):
                if self.filtro[i] not in NOMES_FILTRO:
                    e.append(f"Input {i + 1}: tipo de filtro inválido")
                if not 1 <= self.param_filtro[i] <= 4095:
                    e.append(f"Input {i + 1}: passo do slew rate deve ser 1 a 4095")
        if len(self.conversao) != NUM_ENTRADAS:
            e.append("devem existir 10 conversões")
        else:
            for i, c in enumerate(self.conversao):
                if c not in NOMES_CONVERSAO and not conv_eh_tabela(c):
                    e.append(f"Input {i + 1}: tipo de conversão inválido")
        if self.taxa_amostragem_hz != 0 and not 100 <= self.taxa_amostragem_hz <= 6000:
            e.append("Taxa de amostragem: 0 (usar o .ioc) ou de 100 a 6000 Hz")
        if len(self.mapa) != NUM_QUADROS or any(len(q) != SLOTS_POR_QUADRO for q in self.mapa):
            e.append("mapa de quadros com tamanho errado")
        else:
            for q, quadro in enumerate(self.mapa):
                for s, fonte in enumerate(quadro):
                    if fonte not in FONTES_VALIDAS:
                        e.append(f"Quadro {q + 1}, posição {s + 1}: fonte inválida")
        return e

    def avisos(self) -> list[str]:
        """Situações permitidas pela placa, mas que provavelmente são engano do usuário."""
        a: list[str] = []
        ativos = [cid for cid in self.can_id_tx if cid != CAN_ID_DESABILITADO]
        if not ativos:
            a.append("Todos os quadros estão desligados: a placa não vai transmitir nada.")
        if len(set(ativos)) != len(ativos):
            a.append("Dois quadros estão com o mesmo ID CAN.")
        if self.can_id_rx in ativos:
            a.append("O ID de recepção é igual a um ID de transmissão.")

        enviadas = set()
        for q, quadro in enumerate(self.mapa):
            if self.can_id_tx[q] == CAN_ID_DESABILITADO:
                continue
            enviadas.update(f for f in quadro if f != FONTE_VAZIO)
        faltando = [f"Input {i + 1}" for i in range(NUM_ENTRADAS) if i not in enviadas]
        if faltando:
            a.append("Estas entradas não são enviadas em nenhum quadro: " + ", ".join(faltando) + ".")
        for i, c in enumerate(self.conversao):
            if conv_eh_tabela(c) and c not in _TABELAS_NTC:
                a.append(f"Input {i + 1} usa a Tabela {c - CONV_TABELA_BASE + 1}, que está vazia na placa: "
                         "vai enviar 32767 (como sensor aberto).")
        if FONTE_TERMOPAR in enviadas and not self.usar_termopar:
            a.append("O termopar está no mapa, mas desabilitado: vai ser enviado como 0.")
        if self.usar_termopar and FONTE_TERMOPAR not in enviadas:
            a.append("O termopar está habilitado, mas não está em nenhum quadro.")
        return a

    # ------------------------------------------------------------ arquivo
    def para_dict(self) -> dict:
        """Formato legível para salvar em .json (backup / compartilhar configs)."""
        return {
            "formato": "sensor-module-config",
            "versao": CONFIG_VERSAO,
            "can_id_tx": [("desligado" if c == CAN_ID_DESABILITADO else f"0x{c:03X}")
                          for c in self.can_id_tx],
            "can_id_rx": f"0x{self.can_id_rx:03X}",
            "can_bitrate_kbps": self.can_bitrate_kbps,
            "periodo_envio_ms": self.periodo_envio_ms,
            "usar_termopar": bool(self.usar_termopar),
            "filtro": list(self.filtro),
            "param_filtro": list(self.param_filtro),
            "mapa": [list(q) for q in self.mapa],
            "conversao": list(self.conversao),
            "taxa_amostragem_hz": self.taxa_amostragem_hz,
        }

    @classmethod
    def de_dict(cls, d: dict) -> "Config":
        def id_de_texto(v) -> int:
            if isinstance(v, int):
                return v
            if str(v).strip().lower() == "desligado":
                return CAN_ID_DESABILITADO
            return int(str(v), 0)

        if d.get("formato", "sensor-module-config") != "sensor-module-config":
            raise ValueError("arquivo não é uma configuração do Sensor Module")
        return cls(
            can_id_tx=[id_de_texto(v) for v in d["can_id_tx"]],
            can_id_rx=id_de_texto(d["can_id_rx"]),
            can_bitrate_kbps=int(d["can_bitrate_kbps"]),
            periodo_envio_ms=int(d["periodo_envio_ms"]),
            usar_termopar=bool(d["usar_termopar"]),
            filtro=[int(v) for v in d["filtro"]],
            # "slew_passo" era o nome até a v2.1 (mesmo campo).
            param_filtro=[int(v) for v in d.get("param_filtro", d.get("slew_passo", [20] * NUM_ENTRADAS))],
            mapa=[[int(v) for v in q] for q in d["mapa"]],
            # Arquivos salvos antes da conversão existir não têm a chave: "sem conversão".
            conversao=[int(v) for v in d.get("conversao", [CONV_NENHUMA] * NUM_ENTRADAS)],
            taxa_amostragem_hz=int(d.get("taxa_amostragem_hz", 0)),
        )


# ===========================================================================
# ÁREA AO VIVO
# ===========================================================================
@dataclass
class AoVivo:
    """Espelho de AreaAoVivo (config.h): o que a placa está fazendo agora."""

    versao_firmware: int
    contador_blocos: int
    sensores: list[int]
    termopar_bruto: int
    termopar_status: int
    config_origem: int
    can_enviados: int
    can_descartados: int
    comando: int
    resultado: int
    cfg_ativa: Config | None          # None se a cópia estiver ilegível
    cfg_ativa_erro: str = ""
    taxa_amostragem_hz: int = 0       # 0 = firmware antigo (não informa); era 1200 Hz
    taxa_maxima_hz: int = 0           # limite do ADC; 0 = não informado
    amostras_por_bloco: int = 0       # N amostras por bloco de ~10 ms; 0 = não informado (era 12)
    carga_media_permil: int = 0       # tempo de processamento / duração do bloco (milésimos)
    carga_pico_permil: int = 0        # idem, pico do último ~1 s

    @property
    def versao_firmware_texto(self) -> str:
        v = self.versao_firmware
        return f"{(v >> 16) & 0xFF}.{(v >> 8) & 0xFF}.{v & 0xFF}"

    @property
    def termopar_celsius(self) -> float | None:
        """Temperatura em °C, ou None se não houver leitura válida."""
        if self.termopar_status != 0:
            return None
        return self.termopar_bruto * 0.25

    @classmethod
    def de_bytes(cls, dados: bytes) -> "AoVivo":
        if len(dados) < TAMANHO_LIVE_V1:
            raise ErroProtocolo(f"área ao vivo curta: {len(dados)} bytes")
        c = struct.unpack(_FMT_LIVE_CABECALHO, bytes(dados[:OFF_LIVE_CFG_ATIVA]))
        magic, versao, tamanho = c[0:3]
        if magic != LIVE_MAGIC:
            raise ErroProtocolo(
                "não encontrei o firmware v2.0 na placa (assinatura ausente). "
                "A placa está com o firmware antigo, ainda está ligando ou travou.")
        if (versao, tamanho) not in ((LIVE_VERSAO, TAMANHO_LIVE), (LIVE_VERSAO_ANTIGA, TAMANHO_LIVE_V1)):
            raise ErroProtocolo(f"versão da área ao vivo ({versao}) não suportada por este app")
        taxa = c[22] if versao >= 2 else 0           # offset 50 (era reservado na v1)
        taxa_max = amostras = carga_media = carga_pico = 0
        if versao >= 2 and len(dados) >= TAMANHO_LIVE:
            taxa_max, amostras, carga_media, carga_pico = struct.unpack(
                "<HHHH", bytes(dados[OFF_LIVE_TAXA_MAXIMA:OFF_LIVE_TAXA_MAXIMA + 8]))

        cfg, erro = None, ""
        try:
            cfg = Config.de_bytes(dados[OFF_LIVE_CFG_ATIVA:OFF_LIVE_CFG_ATIVA + TAMANHO_CONFIG])
        except ErroProtocolo as ex:
            erro = str(ex)

        return cls(
            versao_firmware=c[3],
            contador_blocos=c[4],
            sensores=list(c[5:15]),
            termopar_bruto=c[15],
            termopar_status=c[16],
            config_origem=c[17],
            can_enviados=c[18],
            can_descartados=c[19],
            comando=c[20],
            resultado=c[21],
            cfg_ativa=cfg,
            cfg_ativa_erro=erro,
            taxa_amostragem_hz=taxa,
            taxa_maxima_hz=taxa_max,
            amostras_por_bloco=amostras,
            carga_media_permil=carga_media,
            carga_pico_permil=carga_pico,
        )


# ===========================================================================
# TABELAS PERSONALIZADAS (fw 2.3): códigos 16..23 em conversao[]
# ===========================================================================
CONV_TABELA_BASE = 16
NUM_TABELAS = 8


def conv_eh_tabela(conversao: int) -> bool:
    return CONV_TABELA_BASE <= conversao < CONV_TABELA_BASE + NUM_TABELAS


def definir_tabelas_da_placa(registros: dict[int, tuple[str, list, int, int] | None]) -> None:
    """Registra as tabelas personalizadas lidas da placa (slot -> (nome, pontos, curto,
    aberto) ou None se vazio). Depois disso converter(), valor_exibicao() e os nomes das
    conversões passam a conhecê-las, como conhecem a tabela fixa do MTE-4053."""
    for slot in range(NUM_TABELAS):
        codigo = CONV_TABELA_BASE + slot
        reg = registros.get(slot)
        if reg is None:
            _TABELAS_NTC.pop(codigo, None)
            NOMES_CONVERSAO.pop(codigo, None)
            NOMES_CONVERSAO_CURTO.pop(codigo, None)
            DESCRICAO_CONVERSAO.pop(codigo, None)
        else:
            nome, pontos, curto, aberto = reg
            _TABELAS_NTC[codigo] = (nome, pontos, curto, aberto)
            NOMES_CONVERSAO[codigo] = f"Tabela {slot + 1}: {nome} (envia °C)"
            NOMES_CONVERSAO_CURTO[codigo] = f"Tab. {slot + 1} · {nome}"
            DESCRICAO_CONVERSAO[codigo] = (
                f"Tabela personalizada \"{nome}\" ({len(pontos)} pontos, "
                f"{pontos[-1][1] / 10:g} a {pontos[0][1] / 10:g} °C), gravada na placa. Mesmo "
                "formato do NTC: °C × 10 com sinal; 32767 = aberto, −32768 = curto.")


def nome_conversao(conversao: int) -> str:
    """Nome para exibir, inclusive de tabela que não existe mais na placa."""
    if conversao in NOMES_CONVERSAO:
        return NOMES_CONVERSAO[conversao]
    if conv_eh_tabela(conversao):
        return f"Tabela {conversao - CONV_TABELA_BASE + 1}: (vazia na placa)"
    return f"Conversão {conversao}"


def contagem_para_volts(contagem: int, vref: float = 3.3) -> float:
    """Converte a contagem do ADC (0..4095) para a tensão NO PINO do microcontrolador."""
    return contagem * vref / 4095.0
