"""
simulador.py — uma placa de mentira, para usar o app sem hardware.

Imita o firmware v2.0 no nível da memória: mantém uma "flash" (página de
configuração) e uma "RAM" (área ao vivo) e reage aos comandos exatamente como o
config.c faz (valida, grava, reinicia). Serve para:
  - testar o app automaticamente (testes/);
  - mostrar/treinar o uso do app sem placa: python -m configurador --simulador
"""

from __future__ import annotations

import math
import struct
import time

from . import protocolo as P
from . import tabelas as TB


class PlacaSimulada:
    descricao = "Placa simulada (sem hardware)"

    def __init__(self, flash_inicial: bytes | None = None, versao_firmware: int = 0x00020301):
        # versao_firmware permite simular uma placa com o firmware 2.0 (sem conversão).
        self.versao_firmware = versao_firmware
        # Página de configuração "apagada" (0xFF), como numa placa nova.
        self.flash = bytearray(b"\xFF" * 1024)
        if flash_inicial:
            self.flash[:len(flash_inicial)] = flash_inicial
        self.ram = bytearray(256)
        self.flash_tabelas = bytearray(b"\xFF" * (P.NUM_TABELAS * TB.TABELA_TAMANHO))   # fw 2.3
        self.troca = bytearray(2048)                                                      # fw 2.3
        self._envios_can = 0
        self.reinicios = 0
        self._t0 = time.monotonic()
        self._boot()

    # ------------------------------------------------ imita Config_Carregar
    def _boot(self) -> None:
        try:
            self.cfg = P.Config.de_bytes(bytes(self.flash[:P.TAMANHO_CONFIG]))
            origem = 1
        except P.ErroProtocolo:
            self.cfg = P.Config.padrao()
            origem = 0 if self.flash[:4] == b"\xFF\xFF\xFF\xFF" else 2

        self.ram[:] = bytes(256)
        self._t_boot = time.monotonic()
        self._contador = 0
        self._enviados = 0
        self._descartados = 0
        self._origem = origem
        self._resultado = 0
        self.ram[P.OFF_LIVE_CFG_ATIVA:P.OFF_LIVE_CFG_ATIVA + P.TAMANHO_CONFIG] = self.cfg.para_bytes()
        self._atualizar_cabecalho()

    def _atualizar_cabecalho(self, comando: int | None = None) -> None:
        t = time.monotonic() - self._t0
        # Sinais de mentira: senoides lentas com fases diferentes por entrada.
        sensores = [int(2048 + 1500 * math.sin(t * 0.5 + i * 0.6)) for i in range(10)]
        # Entradas de pulso: o firmware publica a frequência (décimos de Hz). Simula uma
        # roda acelerando e freando entre ~20 e ~180 Hz.
        if self.versao_firmware >= P.FW_COM_KALMAN_PULSOS:
            for i, conv in enumerate(self.cfg.conversao):
                if P.eh_pulso(conv):
                    sensores[i] = int((100 + 80 * math.sin(t * 0.3 + i)) * 10)
        v2 = self.versao_firmware >= P.FW_COM_KALMAN_PULSOS
        if self.cfg.usar_termopar:
            termopar, status = int((85 + 5 * math.sin(t * 0.2)) / 0.25), 0
        else:
            termopar, status = 0, 2
        v23 = self.versao_firmware >= P.FW_COM_TABELAS
        taxa = 1200
        if v23 and self.cfg.taxa_amostragem_hz:
            taxa = min(self.cfg.taxa_amostragem_hz, int(0.9 * 14286))
        n_bloco = max(4, min(64, int(taxa * 0.01 + 0.5)))
        if v23:
            self._atualizar_espelho(sensores, termopar)
        cab = struct.pack(
            "<IHHII10HhBBIIBBH",
            P.LIVE_MAGIC, P.LIVE_VERSAO if v2 else P.LIVE_VERSAO_ANTIGA,
            P.TAMANHO_LIVE if v2 else P.TAMANHO_LIVE_V1, self.versao_firmware,
            self._contador, *sensores, termopar, status, self._origem,
            self._enviados, self._descartados,
            self.ram[P.OFF_LIVE_COMANDO] if comando is None else comando,
            self._resultado, taxa if v2 else 0,     # taxa de amostragem (offset 50)
        )
        self.ram[:len(cab)] = cab
        if v2:
            # limite do ADC e amostras por bloco (offsets 244 e 246)
            # limite do ADC (71,5 ciclos), amostras por bloco e carga da CPU (offsets 244..251)
            carga = int(110 + 15 * math.sin(t))
            self.ram[P.OFF_LIVE_TAXA_MAXIMA:P.OFF_LIVE_TAXA_MAXIMA + 8] = struct.pack(
                "<HHHH", 14286, n_bloco, carga, carga + 40)

    # ------------------------------------------- imita EnviarQuadrosCAN + espelho
    def _tabela_do_slot(self, slot: int):
        pagina = bytes(self.flash_tabelas[slot * TB.TABELA_TAMANHO:(slot + 1) * TB.TABELA_TAMANHO])
        if not TB.validar_bytes(pagina):
            return None
        return TB.TabelaPersonalizada.de_bytes(pagina).para_registro()

    def _valor_da_fonte(self, fonte: int, sensores: list[int], termopar: int) -> int:
        """ValorDaFonte() do firmware: os 16 bits que vão no slot."""
        if fonte == P.FONTE_TERMOPAR:
            return termopar & 0xFFFF
        if fonte == P.FONTE_VAZIO:
            return 0
        conv = self.cfg.conversao[fonte]
        if P.eh_pulso(conv):
            return sensores[fonte]                      # já é a frequência em décimos de Hz
        if P.conv_eh_tabela(conv):
            tab = self._tabela_do_slot(conv - P.CONV_TABELA_BASE)
            v = P.converter_com_tabela(tab, sensores[fonte]) if tab else P.NTC_ABERTO
            return v & 0xFFFF
        return P.converter(conv, sensores[fonte]) & 0xFFFF

    def _atualizar_espelho(self, sensores: list[int], termopar: int) -> None:
        self._envios_can += 1
        ids, ativos, dados = [], [], b""
        for q in range(P.NUM_QUADROS):
            cid = self.cfg.can_id_tx[q]
            ativo = cid != P.CAN_ID_DESABILITADO
            corpo = b"".join(struct.pack(">H", self._valor_da_fonte(f, sensores, termopar))
                             for f in self.cfg.mapa[q]) if ativo else bytes(8)
            ids.append(cid)
            ativos.append(1 if ativo else 0)
            dados += corpo
        esp = struct.pack("<II3H3B3B2x", TB.ESPELHO_MAGIC, self._envios_can, *ids, *ativos, *ativos) + dados
        self.troca[:len(esp)] = esp

    # ---------------------------------------- imita Config_ProcessarComandos
    def _processar_comando(self) -> None:
        cmd = self.ram[P.OFF_LIVE_COMANDO]
        if cmd == P.CMD_NENHUM:
            return
        reiniciar = False
        if cmd == P.CMD_SALVAR_CONFIG:
            pend = bytes(self.ram[P.OFF_LIVE_CFG_PENDENTE:P.OFF_LIVE_CFG_PENDENTE + P.TAMANHO_CONFIG])
            try:
                P.Config.de_bytes(pend)            # mesma validação do firmware
                self.flash[:P.TAMANHO_CONFIG] = pend
                self._resultado, reiniciar = 1, True
            except P.ErroProtocolo:
                self._resultado = 2
        elif cmd == P.CMD_RESTAURAR_PADRAO:
            self.flash[:] = b"\xFF" * 1024
            self._resultado, reiniciar = 1, True
        elif cmd == P.CMD_REINICIAR:
            self._resultado, reiniciar = 1, True
        elif cmd in (P.CMD_GRAVAR_TABELA, P.CMD_APAGAR_TABELA) and self.versao_firmware >= P.FW_COM_TABELAS:
            slot = self.troca[TB.OFF_TROCA_SLOT]
            if slot >= P.NUM_TABELAS:
                self._resultado = 2
            elif cmd == P.CMD_APAGAR_TABELA:
                self.flash_tabelas[slot * 1024:(slot + 1) * 1024] = b"\xFF" * 1024
                self._resultado = 1
            else:
                tab = bytes(self.troca[TB.OFF_TROCA_TABELA:TB.OFF_TROCA_TABELA + 1024])
                if TB.validar_bytes(tab):            # mesma validação do firmware
                    self.flash_tabelas[slot * 1024:(slot + 1) * 1024] = tab
                    self._resultado = 1
                else:
                    self._resultado = 2
        else:
            self._resultado = 4
        self.ram[P.OFF_LIVE_COMANDO] = P.CMD_NENHUM
        self._atualizar_cabecalho(comando=P.CMD_NENHUM)
        if reiniciar:
            self.reinicios += 1
            self._boot()

    # -------------------------------------------------- interface "Placa"
    def _passo(self) -> None:
        """A cada acesso, o "firmware" avança conforme o tempo real passado:
        ~100 blocos ADC por segundo, como a placa de verdade."""
        self._processar_comando()
        decorrido = time.monotonic() - self._t_boot
        self._contador = 1 + int(decorrido * 100)    # >0 logo após o boot, como no firmware
        ativos = sum(1 for c in self.cfg.can_id_tx if c != P.CAN_ID_DESABILITADO)
        self._enviados = self._contador * ativos
        self._atualizar_cabecalho()

    def _regiao(self, endereco: int, tamanho: int) -> tuple[bytearray, int]:
        if P.LIVE_RAM_ENDERECO <= endereco and endereco + tamanho <= P.LIVE_RAM_ENDERECO + 256:
            return self.ram, endereco - P.LIVE_RAM_ENDERECO
        if P.CONFIG_FLASH_ENDERECO <= endereco and endereco + tamanho <= P.CONFIG_FLASH_ENDERECO + 1024:
            return self.flash, endereco - P.CONFIG_FLASH_ENDERECO
        fim_tab = TB.TABELAS_FLASH_ENDERECO + len(self.flash_tabelas)
        if TB.TABELAS_FLASH_ENDERECO <= endereco and endereco + tamanho <= fim_tab:
            return self.flash_tabelas, endereco - TB.TABELAS_FLASH_ENDERECO
        if TB.TROCA_RAM_ENDERECO <= endereco and endereco + tamanho <= TB.TROCA_RAM_ENDERECO + 2048:
            return self.troca, endereco - TB.TROCA_RAM_ENDERECO
        raise ValueError(f"simulador: endereço 0x{endereco:08X} fora das áreas simuladas")

    def ler(self, endereco: int, tamanho: int) -> bytes:
        self._passo()
        mem, off = self._regiao(endereco, tamanho)
        return bytes(mem[off:off + tamanho])

    def escrever(self, endereco: int, dados: bytes) -> None:
        mem, off = self._regiao(endereco, len(dados))
        if mem is self.flash or mem is self.flash_tabelas:
            raise ValueError("simulador: a flash só é gravada pelo firmware")
        mem[off:off + len(dados)] = dados

    def desconectar(self) -> None:
        pass
