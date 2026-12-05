"""
conexao.py — fala com a placa.

Duas camadas:

1. "Placa" (baixo nível): só sabe ler e escrever bytes num endereço.
     - PlacaSTLink: placa real, via ST-Link + pyOCD.
     - PlacaSimulada (simulador.py): imita o firmware, para testar sem hardware.

2. "Configurador" (alto nível): usa uma Placa qualquer para ler a área ao vivo,
   gravar configuração, restaurar o padrão etc., seguindo o protocolo de comandos
   descrito em docs/CONFIGURACAO_VIA_STLINK.md (seção 5).

A interface gráfica só conversa com o Configurador; ela não sabe se a placa é real
ou simulada.
"""

from __future__ import annotations

import functools
import threading
import time
from dataclasses import dataclass
from typing import Protocol

from . import protocolo as P
from . import tabelas as TB


class ErroConexao(Exception):
    """Problema de comunicação com o ST-Link/placa, com mensagem para o usuário."""


# ===========================================================================
# INTERFACE DE BAIXO NÍVEL
# ===========================================================================
class Placa(Protocol):
    descricao: str

    def ler(self, endereco: int, tamanho: int) -> bytes: ...
    def escrever(self, endereco: int, dados: bytes) -> None: ...
    def desconectar(self) -> None: ...


@dataclass
class InfoProbe:
    """Um ST-Link encontrado na USB."""
    id_unico: str
    descricao: str


# ===========================================================================
# ST-LINK REAL (pyOCD)
# ===========================================================================
# Registrador DBGMCU_IDCODE: identifica a família do chip. Os 12 bits de baixo
# (DEV_ID) valem 0x410 nos STM32F10x "medium density" (F103C8/CB, F103RB...).
_DBGMCU_IDCODE = 0xE0042000
_DEV_ID_F103_MEDIUM = 0x410


def listar_stlinks() -> list[InfoProbe]:
    """Lista os ST-Links conectados na USB. Lista vazia se não houver nenhum."""
    try:
        from pyocd.core.helpers import ConnectHelper
    except ImportError as ex:  # pragma: no cover - depende da instalação
        raise ErroConexao("O pyOCD não está instalado (pip install pyocd).") from ex

    probes = ConnectHelper.get_all_connected_probes(blocking=False, print_wait_message=False)
    return [InfoProbe(p.unique_id, f"{p.product_name} ({p.unique_id})") for p in probes]


class PlacaSTLink:
    """Placa real, acessada pelo ST-Link usando o pyOCD.

    Conecta em modo "attach": o processador NÃO é parado nem resetado. A placa segue
    funcionando normalmente enquanto o app lê e escreve a RAM. Isso é possível porque
    o Cortex-M3 deixa o debugger acessar a memória pelo barramento com a CPU rodando.
    """

    def __init__(self, id_unico: str | None = None, frequencia_hz: int = 1_000_000):
        try:
            from pyocd.core.helpers import ConnectHelper
        except ImportError as ex:  # pragma: no cover
            raise ErroConexao("O pyOCD não está instalado (pip install pyocd).") from ex

        try:
            self._sessao = ConnectHelper.session_with_chosen_probe(
                unique_id=id_unico,
                blocking=False,
                # Sem isto, com mais de um ST-Link na USB o pyOCD PERGUNTA no console
                # qual usar, e o app ficaria travado esperando. A interface sempre
                # passa id_unico quando há vários; aqui só pegamos o primeiro.
                return_first=True,
                options={
                    # "cortex_m" = alvo genérico. Só lemos/escrevemos RAM, não precisamos
                    # de algoritmo de flash nem de pacote (CMSIS-Pack) do STM32.
                    "target_override": "cortex_m",
                    # Não para nem reseta a placa ao conectar.
                    "connect_mode": "attach",
                    # Ao desconectar, deixa a placa rodando.
                    "resume_on_disconnect": True,
                    "frequency": frequencia_hz,
                },
            )
        except Exception as ex:
            raise ErroConexao(f"Falha ao abrir o ST-Link: {ex}") from ex

        if self._sessao is None:
            raise ErroConexao("Nenhum ST-Link encontrado. Confira o cabo USB e o driver do ST-Link.")

        try:
            self._sessao.open()
        except Exception as ex:
            self._fechar_silencioso()
            raise ErroConexao(
                "O ST-Link foi encontrado, mas não conseguiu falar com a placa.\n"
                "Confira: placa alimentada, fios SWDIO/SWCLK/GND bem ligados e "
                f"proteção de leitura desativada.\n\nDetalhe técnico: {ex}") from ex

        self._alvo = self._sessao.target
        probe = self._sessao.probe
        self.descricao = f"{probe.product_name} ({probe.unique_id})"

        # Confere se o chip do outro lado é mesmo um STM32F103 medium density.
        dev_id = self._ler32(_DBGMCU_IDCODE) & 0xFFF
        if dev_id != _DEV_ID_F103_MEDIUM:
            self._fechar_silencioso()
            raise ErroConexao(
                f"O chip conectado não parece ser o STM32F103C8 desta placa "
                f"(DEV_ID 0x{dev_id:03X}, esperado 0x410).")

    def _ler32(self, endereco: int) -> int:
        try:
            return self._alvo.read32(endereco)
        except Exception as ex:
            raise ErroConexao(f"Falha de comunicação com a placa: {ex}") from ex

    def ler(self, endereco: int, tamanho: int) -> bytes:
        try:
            return bytes(self._alvo.read_memory_block8(endereco, tamanho))
        except Exception as ex:
            raise ErroConexao(f"Falha de comunicação com a placa: {ex}") from ex

    def escrever(self, endereco: int, dados: bytes) -> None:
        try:
            self._alvo.write_memory_block8(endereco, list(dados))
            self._alvo.flush()
        except Exception as ex:
            raise ErroConexao(f"Falha de comunicação com a placa: {ex}") from ex

    def _fechar_silencioso(self) -> None:
        try:
            self._sessao.close()
        except Exception:
            pass

    def desconectar(self) -> None:
        self._fechar_silencioso()


# ===========================================================================
# ALTO NÍVEL: O QUE O APP FAZ COM A PLACA
# ===========================================================================
def _exclusivo(metodo):
    """Garante que só uma operação por vez use a placa.

    A janela lê a área ao vivo numa thread separada (~10 vezes por segundo, para os
    gráficos) enquanto o usuário pode clicar em "Gravar" na thread principal. O
    ST-Link não aceita duas conversas ao mesmo tempo, então toda operação pega a
    trava antes. É uma RLock (reentrante) porque gravar_config chama ler_ao_vivo.
    """
    @functools.wraps(metodo)
    def envolvido(self, *args, **kwargs):
        with self.trava:
            return metodo(self, *args, **kwargs)
    return envolvido


class Configurador:
    """Operações do app sobre uma Placa (real ou simulada). Seguro entre threads."""

    def __init__(self, placa: Placa):
        self.placa = placa
        self.trava = threading.RLock()

    # ------------------------------------------------------------ leitura
    @_exclusivo
    def ler_ao_vivo(self) -> P.AoVivo:
        dados = self.placa.ler(P.LIVE_RAM_ENDERECO, P.TAMANHO_LIVE)
        return P.AoVivo.de_bytes(dados)

    # ----------------------------------------------------------- comandos
    @_exclusivo
    def _enviar_comando(self, comando: int, timeout_s: float = 2.0) -> int:
        """Escreve o comando e espera o firmware tratá-lo.

        Retorna o código de resultado, ou -1 se a placa reiniciou antes de dar
        tempo de lermos o resultado (o que é normal num comando bem-sucedido).
        """
        self.placa.escrever(P.LIVE_RAM_ENDERECO + P.OFF_LIVE_COMANDO, bytes([comando]))
        limite = time.monotonic() + timeout_s
        while time.monotonic() < limite:
            time.sleep(0.01)
            try:
                cmd, res = self.placa.ler(P.LIVE_RAM_ENDERECO + P.OFF_LIVE_COMANDO, 2)
            except ErroConexao:
                # Durante o reset da placa a leitura pode falhar por um instante.
                continue
            if cmd == P.CMD_NENHUM:
                # Se o firmware já reiniciou, a área foi zerada e o resultado é 0
                # ("ocioso"); a confirmação real vem de _esperar_reinicio().
                return res if res != 0 else -1
        raise ErroConexao("A placa não respondeu ao comando. O firmware está rodando?")

    @_exclusivo
    def _esperar_reinicio(self, timeout_s: float = 3.0) -> P.AoVivo:
        """Espera a placa voltar do reset e publicar a área ao vivo de novo."""
        time.sleep(0.15)
        limite = time.monotonic() + timeout_s
        ultimo_erro: Exception | None = None
        while time.monotonic() < limite:
            try:
                vivo = self.ler_ao_vivo()
                if vivo.contador_blocos > 0:      # ADC já rodando: boot concluído
                    return vivo
            except (ErroConexao, P.ErroProtocolo) as ex:
                ultimo_erro = ex
            time.sleep(0.05)
        raise ErroConexao(f"A placa não voltou depois de reiniciar. {ultimo_erro or ''}".strip())

    @_exclusivo
    def gravar_config(self, cfg: P.Config) -> P.AoVivo:
        """Envia a configuração, manda a placa gravar e confere o resultado.

        Levanta ErroConexao com uma mensagem clara se algo der errado.
        Retorna o estado da placa já reiniciada com a configuração nova.
        """
        # 1) Garante que é o firmware certo e que não há comando em andamento.
        vivo = self.ler_ao_vivo()
        if vivo.comando != P.CMD_NENHUM:
            raise ErroConexao("A placa está ocupada com outro comando. Tente de novo.")

        # Kalman e pulsos só existem a partir do firmware 2.2.
        usa_tabela_ou_taxa = (cfg.taxa_amostragem_hz != 0 or any(P.conv_eh_tabela(c) for c in cfg.conversao))
        if usa_tabela_ou_taxa and vivo.versao_firmware < P.FW_COM_TABELAS:
            raise ErroConexao(
                f"Esta placa está com o firmware {vivo.versao_firmware_texto}, que não tem tabelas "
                "personalizadas nem taxa de amostragem pelo app. Atualize o firmware para 2.3.")
        usa_novidades = (any(f == P.FILTRO_KALMAN for f in cfg.filtro)
                         or any(P.eh_pulso(c) for c in cfg.conversao))
        if usa_novidades and vivo.versao_firmware < P.FW_COM_KALMAN_PULSOS:
            raise ErroConexao(
                f"Esta placa está com o firmware {vivo.versao_firmware_texto}, que não tem filtro de "
                "Kalman nem leitura de pulsos. Atualize o firmware para 2.2 ou mais novo.")

        # O firmware 2.0 só entende o formato v1 (sem conversão por entrada).
        if vivo.versao_firmware < P.FW_COM_CONVERSAO:
            if any(cfg.conversao):
                raise ErroConexao(
                    f"Esta placa está com o firmware {vivo.versao_firmware_texto}, que não tem "
                    "conversão NTC. Atualize o firmware para 2.1 ou mais novo, ou deixe todas "
                    "as entradas em \"Nenhuma\".")
            binario = cfg.para_bytes(P.CONFIG_VERSAO_ANTIGA)
        else:
            binario = cfg.para_bytes()   # valida antes; levanta ValueError se inválida

        # 2) Escreve a config em cfg_pendente e, POR ÚLTIMO, o comando.
        self.placa.escrever(P.LIVE_RAM_ENDERECO + P.OFF_LIVE_CFG_PENDENTE, binario)
        res = self._enviar_comando(P.CMD_SALVAR_CONFIG)
        if res not in (-1, 1):
            raise ErroConexao(P.RESULTADOS.get(res, f"Erro desconhecido ({res})"))

        # 3) Após o reset, confere se a placa está usando exatamente o que mandamos.
        vivo = self._esperar_reinicio()
        if vivo.config_origem != 1 or vivo.cfg_ativa != cfg:
            raise ErroConexao("A placa reiniciou, mas não está usando a configuração enviada. "
                              "Tente gravar de novo.")
        return vivo

    # -------------------------------------------------- tabelas (fw 2.3)
    def _exigir_fw_tabelas(self) -> None:
        vivo = self.ler_ao_vivo()
        if vivo.versao_firmware < P.FW_COM_TABELAS:
            raise ErroConexao(f"Esta placa está com o firmware {vivo.versao_firmware_texto}, que não tem "
                              "tabelas personalizadas. Atualize o firmware para 2.3 ou mais novo.")

    @_exclusivo
    def ler_tabelas(self) -> dict[int, "TB.TabelaPersonalizada | None | str"]:
        """Lê as 8 páginas de tabelas direto da flash (o ST-Link lê a flash como memória).
        Valor por slot: a tabela, None se vazio, ou um texto de erro se estiver corrompida."""
        dados = self.placa.ler(TB.TABELAS_FLASH_ENDERECO, P.NUM_TABELAS * TB.TABELA_TAMANHO)
        resultado = {}
        for slot in range(P.NUM_TABELAS):
            pagina = dados[slot * TB.TABELA_TAMANHO:(slot + 1) * TB.TABELA_TAMANHO]
            try:
                resultado[slot] = TB.TabelaPersonalizada.de_bytes(pagina)
            except P.ErroProtocolo as ex:
                resultado[slot] = str(ex)
        return resultado

    @_exclusivo
    def gravar_tabela(self, slot: int, tabela: "TB.TabelaPersonalizada") -> None:
        """Manda a tabela pela área de troca; o firmware valida e grava a página dela."""
        self._exigir_fw_tabelas()
        binario = tabela.para_bytes()          # valida antes; ValueError com mensagem se inválida
        self.placa.escrever(TB.TROCA_RAM_ENDERECO + TB.OFF_TROCA_SLOT, bytes([slot]))
        self.placa.escrever(TB.TROCA_RAM_ENDERECO + TB.OFF_TROCA_TABELA, binario)
        res = self._enviar_comando(P.CMD_GRAVAR_TABELA)
        if res != 1:
            raise ErroConexao(P.RESULTADOS.get(res, f"Erro desconhecido ({res})"))
        gravado = self.placa.ler(TB.TABELAS_FLASH_ENDERECO + slot * TB.TABELA_TAMANHO, TB.TABELA_TAMANHO)
        if bytes(gravado) != binario:
            raise ErroConexao("A placa respondeu OK, mas a tabela lida de volta não confere.")

    @_exclusivo
    def apagar_tabela(self, slot: int) -> None:
        self._exigir_fw_tabelas()
        self.placa.escrever(TB.TROCA_RAM_ENDERECO + TB.OFF_TROCA_SLOT, bytes([slot]))
        res = self._enviar_comando(P.CMD_APAGAR_TABELA)
        if res != 1:
            raise ErroConexao(P.RESULTADOS.get(res, f"Erro desconhecido ({res})"))
        if self.placa.ler(TB.TABELAS_FLASH_ENDERECO + slot * TB.TABELA_TAMANHO, 4) != b"\xFF" * 4:
            raise ErroConexao("A placa respondeu OK, mas a tabela continua na flash.")

    @_exclusivo
    def ler_espelho(self) -> "TB.EspelhoCAN | None":
        """Bytes exatos dos últimos quadros CAN enviados (fw 2.3), ou None se não houver."""
        return TB.EspelhoCAN.de_bytes(self.placa.ler(TB.TROCA_RAM_ENDERECO, TB.TAMANHO_ESPELHO))

    @_exclusivo
    def restaurar_padrao(self) -> P.AoVivo:
        res = self._enviar_comando(P.CMD_RESTAURAR_PADRAO)
        if res not in (-1, 1):
            raise ErroConexao(P.RESULTADOS.get(res, f"Erro desconhecido ({res})"))
        vivo = self._esperar_reinicio()
        if vivo.config_origem != 0:
            raise ErroConexao("A placa reiniciou, mas não voltou ao padrão de fábrica.")
        return vivo

    @_exclusivo
    def reiniciar(self) -> P.AoVivo:
        self._enviar_comando(P.CMD_REINICIAR)
        return self._esperar_reinicio()

    @_exclusivo
    def desconectar(self) -> None:
        self.placa.desconectar()
