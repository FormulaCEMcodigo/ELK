"""
tabelas.py — tabelas de conversão personalizadas (firmware 2.3+).

O usuário digita os pontos do sensor (temperatura °C, resistência Ω). Este módulo:
  1. calcula, para cada ponto, a contagem do ADC que a placa lê com aquela
     resistência (MESMA conta de tools/gerar_tabela_ntc.py, ver contagem_para_resistencia);
  2. escolhe os limites de "sensor em curto" e "sensor aberto";
  3. confere tudo e monta os 1024 bytes no formato TabelaFlash (Core/Inc/tabelas.h).

O firmware só valida, grava e interpola. Por isso a conta do circuito mora aqui:
se o circuito mudar (outro pull-up, outro divisor), muda aqui e no script.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field

from . import protocolo as P

# ---------------------------------------------------------------------------
# Endereços e layout (iguais a tabelas.h / STM32F103C8TX_FLASH.ld)
# ---------------------------------------------------------------------------
TABELAS_FLASH_ENDERECO = 0x0800DC00
TABELA_TAMANHO = 1024
TROCA_RAM_ENDERECO = 0x20004700
OFF_TROCA_SLOT = 64
OFF_TROCA_TABELA = 68
TAMANHO_ESPELHO = 64

TABELA_MAGIC = 0x42415453        # "STAB"
TABELA_VERSAO = 1
TABELA_MAX_PONTOS = 64
TABELA_NOME_MAX = 23             # + 0 final = 24 bytes

_FMT_CABECALHO = "<IHHB3x24sHH"  # 40 bytes
assert struct.calcsize(_FMT_CABECALHO) == 40
OFF_CRC = 1020

# ---------------------------------------------------------------------------
# Circuito das entradas NTC (iguais a tools/gerar_tabela_ntc.py)
# ---------------------------------------------------------------------------
VCC = 5.0
VREF = 3.3
R_PULLUP = 1000.0
R_DIV_SUP = 24900.0
R_DIV_INF = 33200.0
ADC_MAX = 4095


def contagem_para_resistencia(r_ntc: float) -> int:
    """Contagem do ADC que a placa lê com um sensor de r_ntc ohms (pode ser inf).
    Pull-up de 1 kΩ para 5 V; o divisor 24,9k/33,2k fica em paralelo com o sensor."""
    r_div = R_DIV_SUP + R_DIV_INF
    r_eq = r_div if r_ntc == float("inf") else r_ntc * r_div / (r_ntc + r_div)
    v_no = VCC * r_eq / (r_eq + R_PULLUP)
    v_adc = v_no * R_DIV_INF / r_div
    return int(v_adc / VREF * ADC_MAX + 0.5)


CONTAGEM_CIRCUITO_ABERTO = contagem_para_resistencia(float("inf"))   # ~3485


@dataclass
class TabelaPersonalizada:
    nome: str = ""
    pontos: list[tuple[float, float]] = field(default_factory=list)   # (°C, Ω)

    # ----------------------------------------------------------- validação
    def erros(self) -> list[str]:
        e: list[str] = []
        nome = self.nome.strip()
        if not nome:
            e.append("Dê um nome para a tabela.")
        elif len(nome) > TABELA_NOME_MAX:
            e.append(f"Nome com no máximo {TABELA_NOME_MAX} caracteres.")
        elif not all(32 <= ord(ch) < 127 for ch in nome):
            e.append("Use no nome só letras sem acento, números e símbolos simples.")

        if not 2 <= len(self.pontos) <= TABELA_MAX_PONTOS:
            e.append(f"A tabela precisa de 2 a {TABELA_MAX_PONTOS} pontos.")
            return e
        temps = [t for t, _ in self.pontos]
        if len(set(round(t * 10) for t in temps)) != len(temps):
            e.append("Há temperaturas repetidas.")
        for t, r in self.pontos:
            if not -3276.8 <= t <= 3276.7:
                e.append(f"{t} °C está fora da faixa aceita (-3276,8 a 3276,7).")
            if not r > 0:
                e.append(f"A resistência em {t:g} °C precisa ser maior que zero.")
        if e:
            return e

        # Dois pontos não podem cair na mesma leitura do ADC (a interpolação dividiria por zero).
        por_contagem: dict[int, float] = {}
        for t, r in self.pontos:
            c = contagem_para_resistencia(r)
            if c in por_contagem:
                e.append(f"{por_contagem[c]:g} °C e {t:g} °C dão a mesma leitura no ADC ({c}): "
                         "resistências próximas demais para o circuito. Remova um dos pontos.")
            por_contagem[c] = t
        if e:
            return e

        pontos, curto, aberto = self.calcular()
        if curto < 0:
            e.append("A menor resistência é baixa demais: não sobra faixa para detectar curto.")
        if aberto <= pontos[-1][0]:
            e.append("A maior resistência é alta demais para o circuito: o sensor ficaria "
                     "igual a um fio solto. Remova os pontos mais frios.")
        return e

    # --------------------------------------------------------------- conta
    def calcular(self) -> tuple[list[tuple[int, int]], int, int]:
        """(pontos [(contagem, °C x 10)] em ordem crescente de contagem, limite_curto, limite_aberto)."""
        pontos = sorted((contagem_para_resistencia(r), int(round(t * 10))) for t, r in self.pontos)
        r_min = min(r for _, r in self.pontos)
        r_max = max(r for _, r in self.pontos)
        # Curto: um quinto da menor resistência da tabela (sempre abaixo do 1º ponto).
        curto = min(contagem_para_resistencia(r_min / 5.0), pontos[0][0] - 1)
        # Aberto: no meio do caminho entre o ponto mais frio e o fio solto.
        aberto = (contagem_para_resistencia(r_max) + CONTAGEM_CIRCUITO_ABERTO + 1) // 2
        return pontos, curto, aberto

    # ------------------------------------------------------------- binário
    def para_bytes(self) -> bytes:
        problemas = self.erros()
        if problemas:
            raise ValueError(" ".join(problemas))
        pontos, curto, aberto = self.calcular()
        # Resistências na MESMA ordem dos pontos (ordem de contagem), para reabrir a tabela.
        por_contagem = {contagem_para_resistencia(r): r for _, r in self.pontos}
        resist = [int(round(por_contagem[c] * 10)) for c, _ in pontos]

        corpo = bytearray(TABELA_TAMANHO)
        struct.pack_into(_FMT_CABECALHO, corpo, 0, TABELA_MAGIC, TABELA_VERSAO, TABELA_TAMANHO,
                         len(pontos), self.nome.strip().encode("ascii"), curto, aberto)
        for i, (c, t) in enumerate(pontos):
            struct.pack_into("<Hh", corpo, 40 + 4 * i, c, t)
            struct.pack_into("<I", corpo, 296 + 4 * i, resist[i])
        struct.pack_into("<I", corpo, OFF_CRC, P.crc32(bytes(corpo[:OFF_CRC])))
        return bytes(corpo)

    @classmethod
    def de_bytes(cls, dados: bytes) -> "TabelaPersonalizada | None":
        """None se a página estiver apagada (slot vazio). Levanta ErroProtocolo se inválida."""
        dados = bytes(dados[:TABELA_TAMANHO])
        if dados[:4] == b"\xFF\xFF\xFF\xFF":
            return None
        if not validar_bytes(dados):
            raise P.ErroProtocolo("tabela corrompida ou de formato desconhecido")
        _, _, _, n, nome, _, _ = struct.unpack_from(_FMT_CABECALHO, dados, 0)
        pontos = []
        for i in range(n):
            _, t = struct.unpack_from("<Hh", dados, 40 + 4 * i)
            (r,) = struct.unpack_from("<I", dados, 296 + 4 * i)
            pontos.append((t / 10.0, r / 10.0))
        pontos.sort()
        return cls(nome.split(b"\0", 1)[0].decode("ascii", "replace"), pontos)

    def para_registro(self) -> tuple[str, list[tuple[int, int]], int, int]:
        """Formato usado por protocolo.definir_tabelas_da_placa / converter()."""
        pontos, curto, aberto = self.calcular()
        return self.nome.strip(), pontos, curto, aberto

    def para_dict(self) -> dict:
        return {"nome": self.nome, "pontos": [[t, r] for t, r in self.pontos]}

    @classmethod
    def de_dict(cls, d: dict) -> "TabelaPersonalizada":
        return cls(str(d.get("nome", "")), [(float(t), float(r)) for t, r in d.get("pontos", [])])


def validar_bytes(dados: bytes) -> bool:
    """Mesmas regras de Tabela_Validar() no firmware (tabelas.c)."""
    if len(dados) < TABELA_TAMANHO:
        return False
    magic, versao, tamanho, n, nome, curto, aberto = struct.unpack_from(_FMT_CABECALHO, dados, 0)
    if magic != TABELA_MAGIC or versao != TABELA_VERSAO or tamanho != TABELA_TAMANHO:
        return False
    (crc,) = struct.unpack_from("<I", dados, OFF_CRC)
    if P.crc32(dados[:OFF_CRC]) != crc:
        return False
    if not 2 <= n <= TABELA_MAX_PONTOS:
        return False
    cont = [struct.unpack_from("<H", dados, 40 + 4 * i)[0] for i in range(n)]
    if any(b <= a for a, b in zip(cont, cont[1:])) or cont[-1] > 4095:
        return False
    if curto >= cont[0] or aberto <= cont[-1]:
        return False
    return b"\0" in nome


# ---------------------------------------------------------------------------
# Espelho da CAN (área de troca, bytes 0..63)
# ---------------------------------------------------------------------------
ESPELHO_MAGIC = 0x4E414353       # "SCAN"


@dataclass
class QuadroEspelho:
    can_id: int
    ativo: bool
    aceito: bool
    dados: bytes


@dataclass
class EspelhoCAN:
    envios: int
    quadros: list[QuadroEspelho]

    @classmethod
    def de_bytes(cls, dados: bytes) -> "EspelhoCAN | None":
        if len(dados) < TAMANHO_ESPELHO:
            return None
        magic, envios = struct.unpack_from("<II", dados, 0)
        if magic != ESPELHO_MAGIC:
            return None
        ids = struct.unpack_from("<3H", dados, 8)
        ativo = dados[14:17]
        aceito = dados[17:20]
        quadros = [QuadroEspelho(ids[q], bool(ativo[q]), bool(aceito[q]), bytes(dados[22 + 8 * q:30 + 8 * q]))
                   for q in range(P.NUM_QUADROS)]
        return cls(envios, quadros)
