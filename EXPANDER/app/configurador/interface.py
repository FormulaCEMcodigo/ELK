"""
interface.py — janela do Configurador (PySide6 / Qt).

Organização:
  ┌──────────────┬──────────────────────────────────────────────┐
  │ LATERAL      │  página atual (Painel / Gráficos / Entradas / │
  │  conexão     │  CAN), dentro de uma área com rolagem         │
  │  navegação   │                                              │
  │  arquivo     ├──────────────────────────────────────────────┤
  │              │  BARRA DE AÇÕES: verificação + Gravar         │
  └──────────────┴──────────────────────────────────────────────┘

Leituras ao vivo: uma thread (LeitorAoVivo) lê a placa ~10 vezes por segundo e
entrega cada leitura por sinal Qt. A janela guarda tudo num Historico, que alimenta
os cards do painel e os gráficos.

Toda a conversa com a placa passa pelo Configurador (conexao.py); a janela não sabe
se a placa é real ou simulada. Cores e estilos vêm de tema.py.
"""

from __future__ import annotations

import json
import re
import time
from collections import deque
from pathlib import Path

from PySide6.QtCore import QSettings, QThread, Qt, Signal
from PySide6.QtGui import QColor, QFont, QGuiApplication
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QButtonGroup, QCheckBox, QComboBox, QFileDialog, QFrame,
    QGridLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMainWindow, QMessageBox,
    QPushButton, QScrollArea, QSizePolicy, QSpinBox, QStackedWidget, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget,
)

from . import __version__
from . import protocolo as P
from . import protune as PT
from . import tabelas as TB
from . import tema as T
from .conector import PINO_DA_ENTRADA, FaceConector, InfoPino
from .conexao import Configurador, ErroConexao, PlacaSTLink, listar_stlinks
from .graficos import GraficoTempoReal, Historico, Serie
from .simulador import PlacaSimulada
from .tabelas_ntc import CURVA_MTE4053

# Não existe mais um "tipo" fixo por entrada (NTC/analógico): há módulos em que
# todas as entradas são analógicas. O que define como a entrada é tratada é a
# conversão configurada (P.NOMES_CONVERSAO), mostrada nos cards e editada em Entradas.
# Nomes curtos para caber nos cards do painel
FILTRO_CURTO = {P.FILTRO_MEDIA_SIMPLES: "Média", P.FILTRO_MEDIA_TRUNCADA: "Média truncada",
                P.FILTRO_SLEW_RATE: "Slew rate"}
INTERVALO_LEITURA_S = 0.1          # 10 leituras/s: gráfico fluido sem pesar no ST-Link
_RE_HEX = re.compile(r"^\s*(0x)?([0-9a-fA-F]{1,3})\s*$")


def texto_para_id(texto: str) -> int | None:
    """'466', '0x466', ' 0X466 ' -> 0x466. None se não for hexadecimal de até 3 dígitos."""
    m = _RE_HEX.match(texto)
    return int(m.group(2), 16) if m else None


# ===========================================================================
# PEÇAS REUTILIZÁVEIS
# ===========================================================================
def novo_card(cor_lateral: str | None = None) -> tuple[QFrame, QVBoxLayout]:
    """Painel arredondado. cor_lateral pinta uma faixa à esquerda (identidade do sensor)."""
    card = QFrame()
    card.setObjectName("Card")
    if cor_lateral:
        card.setStyleSheet(f"#Card {{ border-left:3px solid {cor_lateral}; }}")
    lay = QVBoxLayout(card)
    lay.setContentsMargins(16, 14, 16, 14)
    lay.setSpacing(8)
    return card, lay


def cabecalho_pagina(titulo: str, subtitulo: str) -> tuple[QWidget, QLabel]:
    w = QWidget()
    lay = QVBoxLayout(w)
    lay.setContentsMargins(0, 0, 0, 6)
    lay.setSpacing(2)
    t = QLabel(titulo)
    f = QFont(T.FONTE_UI, 18)
    f.setWeight(QFont.DemiBold)
    t.setFont(f)
    t.setStyleSheet(f"color:{T.TEXTO};")
    s = T.rotulo(subtitulo, T.TEXTO_2, 10)
    s.setWordWrap(True)
    lay.addWidget(t)
    lay.addWidget(s)
    return w, s


def chip(texto: str, cor: str) -> QLabel:
    """Etiqueta pequena com contorno (tipo do sensor, status...)."""
    lbl = QLabel(texto)
    lbl.setFont(QFont(T.FONTE_UI, 8))
    lbl.setFixedHeight(20)
    lbl.setAlignment(Qt.AlignCenter)
    definir_chip(lbl, texto, cor)
    return lbl


def definir_chip(lbl: QLabel, texto: str, cor: str) -> None:
    lbl.setText(texto)
    lbl.setStyleSheet(f"color:{cor}; border:1px solid {T.rgba(cor, 0.45)}; background:{T.rgba(cor, 0.10)};"
                      f"border-radius:9px; padding:1px 8px;")


def ponto(cor: str, tam: int = 10) -> QLabel:
    lbl = QLabel()
    lbl.setFixedSize(tam, tam)
    lbl.setStyleSheet(f"background:{cor}; border-radius:{tam // 2}px;")
    return lbl


def rolavel(conteudo: QWidget) -> QScrollArea:
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setFrameShape(QFrame.NoFrame)
    area.setWidget(conteudo)
    return area


# ===========================================================================
# THREAD DE LEITURA
# ===========================================================================
class LeitorAoVivo(QThread):
    """Lê a área ao vivo em segundo plano e entrega cada leitura por sinal.

    Usa a trava do Configurador, então pausa sozinho enquanto a thread principal
    grava/restaura. Só avisa falha depois de 3 erros seguidos, para não derrubar a
    conexão por um soluço isolado na USB.
    """

    leitura = Signal(object, float, object)   # (P.AoVivo, instante, EspelhoCAN ou None)
    falha = Signal(str)

    def __init__(self, conf: Configurador):
        super().__init__()
        self.conf = conf

    def run(self) -> None:
        erros = 0
        while not self.isInterruptionRequested():
            inicio = time.monotonic()
            try:
                vivo = self.conf.ler_ao_vivo()
                espelho = (self.conf.ler_espelho()
                           if vivo.versao_firmware >= P.FW_COM_TABELAS else None)
                erros = 0
                self.leitura.emit(vivo, time.monotonic(), espelho)
            except (ErroConexao, P.ErroProtocolo) as ex:
                erros += 1
                if erros >= 3:
                    self.falha.emit(str(ex))
                    return
            resto = INTERVALO_LEITURA_S - (time.monotonic() - inicio)
            if resto > 0:
                self.msleep(int(resto * 1000))


# ===========================================================================
# PÁGINA: PAINEL AO VIVO
# ===========================================================================
class CardSensor(QFrame):
    def __init__(self, indice: int):
        super().__init__()
        self.indice = indice
        cor = T.CORES_SENSORES[indice]
        self.setObjectName("Card")
        self.setStyleSheet(f"#Card {{ border-left:3px solid {cor}; }}")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 10)
        lay.setSpacing(2)

        topo = QHBoxLayout()
        nome = QLabel(f"INPUT {indice + 1}")
        f = QFont(T.FONTE_UI, 8)
        f.setBold(True)
        f.setLetterSpacing(QFont.AbsoluteSpacing, 1.4)
        nome.setFont(f)
        nome.setStyleSheet(f"color:{cor};")
        topo.addWidget(nome)
        topo.addStretch(1)
        self.chip_conv = chip(P.NOMES_CONVERSAO_CURTO[P.CONV_NENHUMA], T.TEXTO_3)
        topo.addWidget(self.chip_conv)
        lay.addLayout(topo)

        linha = QHBoxLayout()
        linha.setSpacing(6)
        self.lbl_valor = T.valor("—", 20, T.TEXTO, negrito=True)
        linha.addWidget(self.lbl_valor)
        self.lbl_unidade = T.rotulo("ADC", T.TEXTO_3, 8)
        linha.addWidget(self.lbl_unidade, 0, Qt.AlignBottom)
        linha.addStretch(1)
        lay.addLayout(linha)

        linha2 = QHBoxLayout()
        self.lbl_volts = T.valor("— V", 9, T.TEXTO_2)
        self.lbl_filtro = T.rotulo("", T.TEXTO_3, 8)
        linha2.addWidget(self.lbl_volts)
        linha2.addStretch(1)
        linha2.addWidget(self.lbl_filtro)
        lay.addLayout(linha2)

        self.grafico = GraficoTempoReal(compacto=True)
        self.grafico.setFixedHeight(42)
        lay.addWidget(self.grafico)
        self.conversao = P.CONV_NENHUMA

    def definir_config(self, conversao: int, filtro: int | None) -> None:
        """Ajusta o card à configuração em uso: com conversão, o número grande vira °C."""
        self.conversao = conversao
        self.lbl_filtro.setText(FILTRO_CURTO.get(filtro, "") if filtro is not None else "")
        if P.eh_pulso(conversao):
            self.lbl_filtro.setText("sem filtro")     # pulsos usam as amostras brutas
        if conversao == P.CONV_NENHUMA:
            definir_chip(self.chip_conv, P.NOMES_CONVERSAO_CURTO.get(conversao, "?"), T.TEXTO_3)
            self.lbl_unidade.setText("ADC")
            self.grafico.faixa_y = (0, 4095)
        else:
            definir_chip(self.chip_conv, P.NOMES_CONVERSAO_CURTO.get(conversao, "Tabela vazia"),
                         T.ACENTO if conversao in P.NOMES_CONVERSAO_CURTO else T.ERRO)
            self.lbl_unidade.setText("Hz" if P.eh_pulso(conversao) else "°C")
            self.grafico.faixa_y = None          # escala automática (temperatura ou Hz)

    def atualizar(self, valor: int, hist: Historico, agora: float) -> None:
        cor = T.CORES_SENSORES[self.indice]
        volts = f"{P.contagem_para_volts(valor):.3f} V"
        if self.conversao == P.CONV_NENHUMA:
            self.lbl_valor.setText(f"{valor}")
            self.lbl_valor.setStyleSheet(f"color:{T.TEXTO};")
            self.lbl_volts.setText(volts)
            serie = hist.entradas[self.indice]
        elif P.eh_pulso(self.conversao):
            # Nos canais de pulso o firmware publica a frequência (décimos de Hz).
            texto, _, _ = P.valor_exibicao(self.conversao, valor)
            self.lbl_valor.setText(texto)
            self.lbl_valor.setStyleSheet(f"color:{T.TEXTO};")
            self.lbl_volts.setText("")      # a linha de baixo mostra só "sem filtro"
            serie = hist.frequencias[self.indice]
        else:
            falha = P.falha_ntc(self.conversao, valor)
            if falha:
                self.lbl_valor.setText("ABERTO" if falha == "aberto" else "CURTO")
                self.lbl_valor.setStyleSheet(f"color:{T.ERRO};")
            else:
                self.lbl_valor.setText(f"{P.temperatura_c(self.conversao, valor):.1f}")
                self.lbl_valor.setStyleSheet(f"color:{T.TEXTO};")
            self.lbl_volts.setText(f"ADC {valor}")   # curto: precisa caber ao lado do filtro
            serie = hist.temperaturas[self.indice]
        self.grafico.definir(hist.t, [Serie("", cor, serie)], agora)

    def limpar(self) -> None:
        self.lbl_valor.setText("—")
        self.lbl_volts.setText("— V")
        self.grafico.definir([], [], None)


class PaginaPainel(QWidget):
    def __init__(self):
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(28, 24, 28, 24)
        lay.setSpacing(16)
        cab, self.lbl_sub = cabecalho_pagina("Painel ao vivo", "Conecte uma placa para ver as leituras.")
        lay.addWidget(cab)

        grade = QGridLayout()
        grade.setSpacing(12)
        self.cards = [CardSensor(i) for i in range(P.NUM_ENTRADAS)]
        for i, c in enumerate(self.cards):
            grade.addWidget(c, i // 5, i % 5)
        lay.addLayout(grade)

        baixo = QHBoxLayout()
        baixo.setSpacing(12)

        # --- Termopar
        card_t, lt = novo_card(T.COR_TERMOPAR)
        topo = QHBoxLayout()
        topo.addWidget(T.titulo_secao("Termopar tipo K"))
        topo.addStretch(1)
        self.chip_term = chip("—", T.TEXTO_3)
        topo.addWidget(self.chip_term)
        lt.addLayout(topo)
        self.lbl_temp = T.valor("—", 28, T.TEXTO, negrito=True)
        lt.addWidget(self.lbl_temp)
        self.graf_term = GraficoTempoReal(compacto=True)
        self.graf_term.faixa_y = None
        self.graf_term.janela_s = 60
        self.graf_term.setFixedHeight(56)
        lt.addWidget(self.graf_term)
        lt.addWidget(T.rotulo("últimos 60 s", T.TEXTO_3, 8))
        card_t.setMinimumWidth(320)
        baixo.addWidget(card_t, 2)

        # --- Diagnóstico
        card_d, ld = novo_card()
        ld.addWidget(T.titulo_secao("Diagnóstico"))
        g = QGridLayout()
        g.setHorizontalSpacing(18)
        g.setVerticalSpacing(8)
        self.diag: dict[str, QLabel] = {}
        for linha, (chave, nome) in enumerate([
            ("fw", "Firmware"), ("origem", "Configuração em uso"),
            ("adc", "Leitura dos sensores"), ("amostragem", "Amostragem"),
            ("cpu", "Processamento"), ("can", "Barramento CAN"),
        ]):
            g.addWidget(T.rotulo(nome), linha, 0, Qt.AlignTop)
            v = T.valor("—", 10)
            v.setWordWrap(True)
            g.addWidget(v, linha, 1)
            self.diag[chave] = v
        g.setColumnStretch(1, 1)
        ld.addLayout(g)
        ld.addStretch(1)
        baixo.addWidget(card_d, 3)
        lay.addLayout(baixo)
        lay.addStretch(1)

    def limpar(self) -> None:
        for c in self.cards:
            c.limpar()
        self.lbl_temp.setText("—")
        definir_chip(self.chip_term, "—", T.TEXTO_3)
        self.graf_term.definir([], [], None)
        for v in self.diag.values():
            v.setText("—")
            v.setStyleSheet(f"color:{T.TEXTO};")
        self.lbl_sub.setText("Conecte uma placa para ver as leituras.")

    def definir_config(self, cfg: P.Config | None) -> None:
        for i, c in enumerate(self.cards):
            c.definir_config(cfg.conversao[i] if cfg else P.CONV_NENHUMA, cfg.filtro[i] if cfg else None)

    def atualizar(self, vivo: P.AoVivo, hist: Historico, agora: float, taxas: dict | None) -> None:
        self.lbl_sub.setText("Leituras atualizadas 10 vezes por segundo. Entradas sem conversão em "
                             "contagens do ADC (0–4095), NTC em °C e entradas de pulso em Hz.")
        for i, c in enumerate(self.cards):
            c.atualizar(vivo.sensores[i], hist, agora)

        temp = vivo.termopar_celsius
        self.lbl_temp.setText(f"{temp:.2f} °C" if temp is not None else "—")
        cor_t = T.OK if vivo.termopar_status == 0 else (T.TEXTO_2 if vivo.termopar_status == 2 else T.ERRO)
        definir_chip(self.chip_term, P.STATUS_TERMOPAR.get(vivo.termopar_status, "?"), cor_t)
        self.graf_term.definir(hist.t, [Serie("", T.COR_TERMOPAR, hist.termopar)], agora)

        def pintar(chave: str, texto: str, cor: str = T.TEXTO) -> None:
            self.diag[chave].setText(texto)
            self.diag[chave].setStyleSheet(f"color:{cor};")

        pintar("fw", vivo.versao_firmware_texto)
        if vivo.taxa_amostragem_hz:
            if vivo.taxa_maxima_hz and vivo.taxa_amostragem_hz > vivo.taxa_maxima_hz:
                pintar("amostragem", f"{vivo.taxa_amostragem_hz} Hz por canal: ACIMA do limite do ADC "
                                     f"({vivo.taxa_maxima_hz} Hz). Reduza o TIM3 ou o Sampling Time no .ioc.",
                       T.ERRO)
            else:
                # Curto para caber numa linha: taxa · amostras por intervalo · limite do ADC
                n = f" · {vivo.amostras_por_bloco} amostras/10 ms" if vivo.amostras_por_bloco else ""
                lim = f" · ADC até {vivo.taxa_maxima_hz} Hz" if vivo.taxa_maxima_hz else ""
                pintar("amostragem", f"{vivo.taxa_amostragem_hz} Hz/canal{n}{lim}")
        else:
            pintar("amostragem", "~1200 Hz por canal (firmware antigo não informa)", T.TEXTO_2)
        if vivo.taxa_amostragem_hz:
            # Fração do tempo de cada bloco que a CPU gastou processando (medida na placa).
            media, pico = vivo.carga_media_permil / 10, vivo.carga_pico_permil / 10
            if vivo.carga_pico_permil >= P.CARGA_ALERTA_PERMIL:
                pintar("cpu", f"{media:.0f}% do tempo (pico {pico:.0f}%): NO LIMITE. Reduza a taxa do TIM3 "
                              "ou troque filtros pesados (média truncada/Kalman).", T.ERRO)
            else:
                pintar("cpu", f"{media:.0f}% do tempo de cada bloco (pico {pico:.0f}%)",
                       T.OK if vivo.carga_pico_permil < 500 else T.AVISO)
        else:
            pintar("cpu", "não informado por este firmware", T.TEXTO_2)
        pintar("origem", P.ORIGENS_CONFIG.get(vivo.config_origem, "?"),
               T.AVISO if vivo.config_origem == 2 else T.TEXTO)
        if taxas:
            if taxas["blocos"] < 1:
                pintar("adc", "PARADA — o conversor não está atualizando", T.ERRO)
            else:
                pintar("adc", f"OK · {taxas['blocos']:.0f} atualizações/s", T.OK)
            if taxas["descartados"] > 0.5:
                pintar("can", f"Perdendo {taxas['descartados']:.0f} quadros/s. Verifique outro módulo "
                              "no barramento, o resistor de 120 Ω e se a velocidade é a mesma da rede.", T.ERRO)
            else:
                pintar("can", f"OK · {taxas['enviados']:.0f} quadros/s enviados", T.OK)


# ===========================================================================
# PÁGINA: GRÁFICOS
# ===========================================================================
class PaginaGraficos(QWidget):
    JANELAS = [("10 s", 10), ("30 s", 30), ("1 min", 60), ("5 min", 300)]

    def __init__(self):
        super().__init__()
        self.pausado = False
        self._agora_congelado: float | None = None
        self._hist: Historico | None = None

        lay = QVBoxLayout(self)
        lay.setContentsMargins(28, 24, 28, 24)
        lay.setSpacing(14)
        cab, _ = cabecalho_pagina("Gráficos em tempo real",
                                  "Clique nas etiquetas para mostrar ou esconder cada entrada. "
                                  "Passe o mouse sobre o gráfico para ver os valores daquele instante.")
        lay.addWidget(cab)

        # --- Barra de controles
        card, lc = novo_card()
        linha = QHBoxLayout()
        linha.setSpacing(6)
        self.chips: list[QPushButton] = []
        for i in range(P.NUM_ENTRADAS):
            b = QPushButton(f"Input {i + 1}")
            b.setCheckable(True)
            b.setChecked(True)
            b.setCursor(Qt.PointingHandCursor)
            cor = T.CORES_SENSORES[i]
            b.setStyleSheet(
                f"QPushButton {{ background:transparent; color:{T.TEXTO_3}; border:1px solid {T.BORDA};"
                f" border-radius:13px; padding:4px 12px; min-height:18px; }}"
                f"QPushButton:checked {{ background:{T.rgba(cor, 0.14)}; color:{cor};"
                f" border:1px solid {T.rgba(cor, 0.7)}; font-weight:600; }}"
                f"QPushButton:hover {{ border-color:{cor}; }}")
            b.toggled.connect(self._redesenhar)
            self.chips.append(b)
            linha.addWidget(b)
        linha.addStretch(1)
        lc.addLayout(linha)

        linha2 = QHBoxLayout()
        linha2.setSpacing(10)
        bt_todos = QPushButton("Todos")
        bt_nenhum = QPushButton("Nenhum")
        for b in (bt_todos, bt_nenhum):
            b.setObjectName("Discreto")
        bt_todos.clicked.connect(lambda: self._marcar_todos(True))
        bt_nenhum.clicked.connect(lambda: self._marcar_todos(False))
        linha2.addWidget(bt_todos)
        linha2.addWidget(bt_nenhum)
        linha2.addSpacing(16)
        linha2.addWidget(T.rotulo("Janela"))
        self.cmb_janela = QComboBox()
        for nome, s in self.JANELAS:
            self.cmb_janela.addItem(nome, s)
        self.cmb_janela.setCurrentIndex(1)
        self.cmb_janela.currentIndexChanged.connect(self._mudar_janela)
        linha2.addWidget(self.cmb_janela)
        linha2.addSpacing(10)
        linha2.addWidget(T.rotulo("Unidade"))
        self.cmb_unidade = QComboBox()
        self.cmb_unidade.addItem("Contagens do ADC", "adc")
        self.cmb_unidade.addItem("Tensão no pino (V)", "v")
        self.cmb_unidade.currentIndexChanged.connect(self._mudar_unidade)
        linha2.addWidget(self.cmb_unidade)
        linha2.addStretch(1)
        self.bt_pausa = QPushButton("❚❚  Pausar")
        self.bt_pausa.setObjectName("Discreto")
        self.bt_pausa.clicked.connect(self._alternar_pausa)
        linha2.addWidget(self.bt_pausa)
        lc.addLayout(linha2)
        lay.addWidget(card)

        # --- Gráficos
        card_g, lg = novo_card()
        self.graf = GraficoTempoReal()
        self.graf.titulo = "Entradas"
        self.graf.setMinimumHeight(330)
        lg.addWidget(self.graf)
        lay.addWidget(card_g, 3)

        card_t, lt = novo_card()
        self.graf_t = GraficoTempoReal()
        self.graf_t.titulo = "Temperaturas (termopar e entradas NTC)"
        self.graf_t.faixa_y = None
        self.graf_t.unidade = "°C"
        self.graf_t.formatar = lambda v: f"{v:.1f}"
        self.graf_t.setMinimumHeight(190)
        lt.addWidget(self.graf_t)
        lay.addWidget(card_t, 2)

        # Frequências: só aparece quando alguma entrada está configurada como pulso.
        self.card_f, lf = novo_card()
        self.graf_f = GraficoTempoReal()
        self.graf_f.titulo = "Frequências (entradas de pulso)"
        self.graf_f.faixa_y = None
        self.graf_f.unidade = "Hz"
        self.graf_f.formatar = lambda v: f"{v:.1f}"
        self.graf_f.setMinimumHeight(190)
        lf.addWidget(self.graf_f)
        lay.addWidget(self.card_f, 2)
        self.card_f.setVisible(False)

        self.conversao = [P.CONV_NENHUMA] * P.NUM_ENTRADAS
        self._mudar_janela()
        self._mudar_unidade()

    def definir_config(self, cfg: P.Config | None) -> None:
        self.conversao = list(cfg.conversao) if cfg else [P.CONV_NENHUMA] * P.NUM_ENTRADAS
        self.card_f.setVisible(any(P.eh_pulso(c) for c in self.conversao))
        self._redesenhar()

    def _marcar_todos(self, sim: bool) -> None:
        for b in self.chips:
            b.blockSignals(True)
            b.setChecked(sim)
            b.blockSignals(False)
        self._redesenhar()

    def _mudar_janela(self, *_):
        s = self.cmb_janela.currentData()
        self.graf.janela_s = self.graf_t.janela_s = self.graf_f.janela_s = s
        self._redesenhar()

    def _mudar_unidade(self, *_):
        # Os dados continuam em contagens; só o rótulo do eixo muda. Assim não é preciso
        # converter milhares de pontos a cada quadro.
        if self.cmb_unidade.currentData() == "v":
            self.graf.formatar = lambda v: f"{P.contagem_para_volts(v):.2f}"
            self.graf.unidade = "V"
        else:
            self.graf.formatar = lambda v: f"{v:.0f}"
            self.graf.unidade = "ADC"
        self.graf.update()

    def _alternar_pausa(self):
        self.pausado = not self.pausado
        self.bt_pausa.setText("▶  Continuar" if self.pausado else "❚❚  Pausar")
        self._agora_congelado = self.graf.agora if self.pausado else None

    def _redesenhar(self, *_):
        if self._hist is not None:
            self.atualizar(self._hist, self._agora_congelado or self.graf.agora or time.monotonic(),
                           forcar=True)

    def limpar(self) -> None:
        self._hist = None
        self.graf.definir([], [], None)
        self.graf_t.definir([], [], None)
        self.graf_f.definir([], [], None)

    def atualizar(self, hist: Historico, agora: float, forcar: bool = False) -> None:
        self._hist = hist
        if self.pausado and not forcar:
            return
        if self.pausado:
            agora = self._agora_congelado or agora
        series = [Serie(f"Input {i + 1}", T.CORES_SENSORES[i], hist.entradas[i], self.chips[i].isChecked())
                  for i in range(P.NUM_ENTRADAS)]
        self.graf.definir(hist.t, series, agora)
        temps = [Serie("Termopar", T.COR_TERMOPAR, hist.termopar)]
        temps += [Serie(f"Input {i + 1}", T.CORES_SENSORES[i], hist.temperaturas[i], self.chips[i].isChecked())
                  for i in range(P.NUM_ENTRADAS) if self.conversao[i] in P._TABELAS_NTC]
        self.graf_t.definir(hist.t, temps, agora)
        freqs = [Serie(f"Input {i + 1}", T.CORES_SENSORES[i], hist.frequencias[i], self.chips[i].isChecked())
                 for i in range(P.NUM_ENTRADAS) if P.eh_pulso(self.conversao[i])]
        self.graf_f.definir(hist.t, freqs, agora)


# ===========================================================================
# PÁGINA: ENTRADAS (configuração pelo conector)
# ===========================================================================
class PaginaEntradas(QWidget):
    """Face frontal do conector DT13-12PA à esquerda; clicando num pino, a configuração
    daquela entrada (conversão, filtro) aparece no painel da direita.

    Os editores de cada entrada (convs/combos/spins) existem os 10 ao mesmo tempo, num
    QStackedWidget: só o da entrada selecionada fica visível, mas todos continuam
    valendo para preencher()/aplicar(), exatamente como na tabela antiga.
    """

    def __init__(self, ao_mudar):
        super().__init__()
        self._ao_mudar_externo = ao_mudar
        self._sensores: list[int] | None = None     # última leitura da placa (contagens)
        self._cfg_form: P.Config | None = None      # formulário completo (inclui o CAN)
        self._cfg_placa: P.Config | None = None
        self._taxa = 1200                           # amostragem informada pela placa (Hz)
        self.selecionada = 0

        lay = QVBoxLayout(self)
        lay.setContentsMargins(28, 24, 28, 24)
        lay.setSpacing(16)
        cab, _ = cabecalho_pagina(
            "Entradas",
            "Clique num pino do conector para configurar aquela entrada. Campos com fundo azulado "
            "são editáveis; as mudanças só valem na placa depois de Gravar na placa.")
        lay.addWidget(cab)

        linha = QHBoxLayout()
        linha.setSpacing(14)

        # --- Conector
        card_c, lcc = novo_card()
        topo = QHBoxLayout()
        topo.addWidget(T.titulo_secao("Conector DT13-12PA · vista frontal"))
        topo.addStretch(1)
        topo.addWidget(T.rotulo("lado do encaixe, como você olha para a placa", T.TEXTO_3, 8))
        lcc.addLayout(topo)
        self.conector = FaceConector()
        self.conector.entrada_clicada.connect(self.selecionar)
        lcc.addWidget(self.conector, 1)
        legenda = T.rotulo("O chicote (plugue DT06-12SA) visto de frente é o espelho deste desenho. "
                           "O termopar não passa por este conector.", T.TEXTO_3, 8)
        legenda.setWordWrap(True)
        lcc.addWidget(legenda)
        linha.addWidget(card_c, 1)

        # --- Painel da entrada selecionada
        self.card_editor, le = novo_card()
        self.card_editor.setFixedWidth(330)
        nav = QHBoxLayout()
        self.lbl_titulo = QLabel()
        ft = QFont(T.FONTE_UI, 15)
        ft.setWeight(QFont.DemiBold)
        self.lbl_titulo.setFont(ft)
        self.chip_pino = chip("PINO 1", T.TEXTO_2)
        self.bt_ant = QPushButton("‹")
        self.bt_prox = QPushButton("›")
        for b in (self.bt_ant, self.bt_prox):
            b.setObjectName("Discreto")
            b.setFixedSize(34, 30)
            b.setCursor(Qt.PointingHandCursor)
        self.bt_ant.setToolTip("Entrada anterior")
        self.bt_prox.setToolTip("Próxima entrada")
        self.bt_ant.clicked.connect(lambda: self.selecionar((self.selecionada - 1) % P.NUM_ENTRADAS))
        self.bt_prox.clicked.connect(lambda: self.selecionar((self.selecionada + 1) % P.NUM_ENTRADAS))
        nav.addWidget(self.lbl_titulo)
        nav.addWidget(self.chip_pino)
        nav.addStretch(1)
        nav.addWidget(self.bt_ant)
        nav.addWidget(self.bt_prox)
        le.addLayout(nav)

        le.addWidget(T.titulo_secao("Agora"))
        vl = QHBoxLayout()
        self.lbl_vivo = T.valor("—", 24, T.TEXTO, negrito=True)
        self.lbl_vivo_unid = T.rotulo("", T.TEXTO_3, 9)
        vl.addWidget(self.lbl_vivo)
        vl.addWidget(self.lbl_vivo_unid, 0, Qt.AlignBottom)
        vl.addStretch(1)
        le.addLayout(vl)
        self.lbl_vivo_det = T.valor("conecte uma placa", 9, T.TEXTO_2)
        le.addWidget(self.lbl_vivo_det)
        self.lbl_can = T.rotulo("", T.TEXTO_2, 9)
        self.lbl_can.setWordWrap(True)
        le.addWidget(self.lbl_can)
        le.addSpacing(6)

        self.pilha = QStackedWidget()
        self.convs: list[QComboBox] = []
        self.combos: list[QComboBox] = []
        self.spins: list[QSpinBox] = []
        self.descricoes: list[QLabel] = []        # descrição do filtro
        self.lbl_params: list[QLabel] = []        # rótulo do parâmetro (muda com o filtro)
        self.desc_convs: list[QLabel] = []        # descrição da conversão
        for i in range(P.NUM_ENTRADAS):
            pg = QWidget()
            v = QVBoxLayout(pg)
            v.setContentsMargins(0, 0, 0, 0)
            v.setSpacing(6)

            v.addWidget(T.titulo_secao("Conversão"))
            conv = QComboBox()
            for codigo, nome_c in P.NOMES_CONVERSAO.items():
                conv.addItem(nome_c, codigo)
                conv.setItemData(conv.count() - 1, P.DESCRICAO_CONVERSAO[codigo], Qt.ToolTipRole)
            dconv = T.rotulo("", T.TEXTO_3, 8)
            dconv.setWordWrap(True)
            v.addWidget(conv)
            v.addWidget(dconv)
            v.addSpacing(8)

            v.addWidget(T.titulo_secao("Filtro"))
            combo = QComboBox()
            for codigo, nome_f in P.NOMES_FILTRO.items():
                combo.addItem(nome_f, codigo)
            dfil = T.rotulo("", T.TEXTO_3, 8)
            dfil.setWordWrap(True)
            v.addWidget(combo)
            v.addWidget(dfil)
            v.addSpacing(4)
            lparam = T.rotulo("", T.TEXTO_2, 9)
            v.addWidget(lparam)
            spin = QSpinBox()
            spin.setRange(1, 4095)
            v.addWidget(spin)
            v.addStretch(1)

            conv.currentIndexChanged.connect(lambda _=0, c=conv, d=dconv: d.setText(
                P.DESCRICAO_CONVERSAO.get(c.currentData(), "")))
            combo.currentIndexChanged.connect(lambda _=0, k=i: self._ao_trocar(k))
            conv.currentIndexChanged.connect(lambda _=0, k=i: self._ao_trocar(k))
            for sinal in (conv.currentIndexChanged, combo.currentIndexChanged, spin.valueChanged):
                sinal.connect(self._ao_mudar)
            self.pilha.addWidget(pg)
            self.convs.append(conv)
            self.combos.append(combo)
            self.spins.append(spin)
            self.descricoes.append(dfil)
            self.desc_convs.append(dconv)
            self.lbl_params.append(lparam)
        le.addWidget(self.pilha, 1)
        linha.addWidget(self.card_editor)
        lay.addLayout(linha, 1)

        baixo = QHBoxLayout()
        baixo.setSpacing(14)

        # --- Termopar (fica fora do conector DT)
        card, lc = novo_card(T.COR_TERMOPAR)
        lc.addWidget(T.titulo_secao("Termopar"))
        self.chk_termopar = QCheckBox("Ler o termopar (MAX6675)")
        self.chk_termopar.setFont(QFont(T.FONTE_UI, 10))
        self.chk_termopar.toggled.connect(self._ao_mudar)
        lc.addWidget(self.chk_termopar)
        dt = T.rotulo("Desligue se a placa não tem termopar ligado: o valor enviado no CAN passa a ser 0.",
                      T.TEXTO_3)
        dt.setWordWrap(True)
        lc.addWidget(dt)
        baixo.addWidget(card, 1)

        # --- Amostragem (fw 2.3): sobrepõe o TIM3 do .ioc
        card_a, la = novo_card()
        la.addWidget(T.titulo_secao("Amostragem"))
        la_l = QHBoxLayout()
        la_l.addWidget(T.rotulo("Taxa por canal", T.TEXTO_2, 10))
        self.spin_taxa = QSpinBox()
        self.spin_taxa.setRange(0, 6000)
        self.spin_taxa.setSingleStep(100)
        self.spin_taxa.setSuffix(" Hz")
        self.spin_taxa.setSpecialValueText("a do .ioc (CubeMX)")
        self.spin_taxa.setMinimumWidth(190)
        self.spin_taxa.setToolTip("Amostras por segundo de cada entrada. O CAN continua no máximo a 100/s: "
                                  "uma taxa maior coloca mais amostras em cada intervalo de 10 ms "
                                  "(mais suavização). Exige firmware 2.3.")
        self.spin_taxa.valueChanged.connect(self._ao_mudar)
        la_l.addWidget(self.spin_taxa)
        la_l.addStretch(1)
        la.addLayout(la_l)
        self.lbl_taxa = T.rotulo("", T.TEXTO_3, 9)
        self.lbl_taxa.setWordWrap(True)
        la.addWidget(self.lbl_taxa)
        baixo.addWidget(card_a, 1)
        lay.addLayout(baixo)
        self._taxa_max = 0

        self.selecionar(0)

    # ------------------------------------------------------------ seleção
    def selecionar(self, entrada: int) -> None:
        self.selecionada = entrada
        self.pilha.setCurrentIndex(entrada)
        self.conector.selecionar(entrada)
        cor = T.CORES_SENSORES[entrada]
        self.lbl_titulo.setText(f"Input {entrada + 1}")
        self.lbl_titulo.setStyleSheet(f"color:{cor};")
        definir_chip(self.chip_pino, f"PINO {PINO_DA_ENTRADA[entrada]}", cor)
        self.card_editor.setStyleSheet(f"#Card {{ border-top:3px solid {cor}; }}")
        self._atualizar()

    # -------------------------------------------------------- formulário
    def _ao_trocar(self, i: int) -> None:
        """Ajusta o editor da entrada i ao filtro e à conversão escolhidos."""
        combo, spin, desc, lparam = self.combos[i], self.spins[i], self.descricoes[i], self.lbl_params[i]
        pulso = P.eh_pulso(self.convs[i].currentData())
        codigo = combo.currentData()
        combo.setEnabled(not pulso)
        if pulso:
            # A detecção de pulsos usa as amostras brutas: filtro e parâmetro não têm efeito.
            desc.setText("Não se aplica: a contagem de pulsos usa as amostras brutas do ADC.")
            lparam.setText("Parâmetro do filtro (não se aplica)")
            spin.setEnabled(False)
            spin.setSuffix("")
            return
        desc.setText(P.DESCRICAO_FILTRO.get(codigo, ""))
        if codigo in P.PARAMETRO_FILTRO:
            nome, sufixo = P.PARAMETRO_FILTRO[codigo]
            lparam.setText(nome)
            spin.setSuffix(sufixo)
            spin.setEnabled(True)
            spin.setToolTip("Contagens do ADC que o valor pode andar a cada 10 ms. Menor = mais suave "
                            "e mais lento." if codigo == P.FILTRO_SLEW_RATE else
                            "O quanto o valor REAL do sensor pode mudar (contagens por raiz de segundo).\n"
                            "Maior = acompanha mudanças mais rápido; menor = mais liso.")
        else:
            lparam.setText("Parâmetro do filtro (não usado por este filtro)")
            spin.setSuffix("")
            spin.setEnabled(False)

    def _ao_mudar(self, *_):
        self._ao_mudar_externo()
        self._atualizar()

    def atualizar_conversoes(self) -> None:
        """Remonta a lista de conversões (as tabelas personalizadas da placa mudam)."""
        for conv in self.convs:
            atual = conv.currentData()
            conv.blockSignals(True)
            conv.clear()
            codigos = list(P.NOMES_CONVERSAO)
            if atual is not None and atual not in codigos:
                codigos.append(atual)         # tabela que sumiu: mantém a escolha visível
            for codigo in codigos:
                conv.addItem(P.nome_conversao(codigo), codigo)
                conv.setItemData(conv.count() - 1, P.DESCRICAO_CONVERSAO.get(codigo, ""), Qt.ToolTipRole)
            conv.setCurrentIndex(max(0, conv.findData(atual)))
            conv.blockSignals(False)
        self._atualizar()

    def _garantir_opcao(self, conv: QComboBox, codigo: int) -> None:
        if conv.findData(codigo) < 0:
            conv.addItem(P.nome_conversao(codigo), codigo)

    def preencher(self, cfg: P.Config) -> None:
        self.chk_termopar.setChecked(bool(cfg.usar_termopar))
        self.spin_taxa.setValue(cfg.taxa_amostragem_hz)
        for i in range(P.NUM_ENTRADAS):
            self._garantir_opcao(self.convs[i], cfg.conversao[i])
            self.convs[i].setCurrentIndex(self.convs[i].findData(cfg.conversao[i]))
            self.desc_convs[i].setText(P.DESCRICAO_CONVERSAO.get(cfg.conversao[i], ""))
            self.combos[i].setCurrentIndex(self.combos[i].findData(cfg.filtro[i]))
            self.spins[i].setValue(cfg.param_filtro[i])
            self._ao_trocar(i)
        self._atualizar()

    def aplicar(self, cfg: P.Config) -> None:
        cfg.usar_termopar = self.chk_termopar.isChecked()
        cfg.filtro = [c.currentData() for c in self.combos]
        cfg.param_filtro = [s.value() for s in self.spins]
        cfg.conversao = [c.currentData() for c in self.convs]
        cfg.taxa_amostragem_hz = self.spin_taxa.value()

    # ------------------------------------------------- dados de fora
    def definir_contexto(self, cfg_form: P.Config, cfg_placa: P.Config | None) -> None:
        """Chamado pela janela a cada edição: config completa do formulário e a da placa."""
        self._cfg_form, self._cfg_placa = cfg_form, cfg_placa
        self._atualizar()

    def atualizar_ao_vivo(self, vivo: P.AoVivo | None) -> None:
        self._sensores = list(vivo.sensores) if vivo else None
        self._taxa = (vivo.taxa_amostragem_hz or 1200) if vivo else 1200
        self._taxa_max = vivo.taxa_maxima_hz if vivo else 0
        self._atualizar()

    # ------------------------------------------------------- exibição
    def _texto_valor(self, i: int) -> tuple[str, str, bool]:
        """(valor, unidade, alerta) da entrada i com a conversão escolhida no formulário.

        O significado do número que chega da placa depende da conversão GRAVADA nela:
        nas entradas de pulso o firmware publica Hz, nas outras contagens do ADC. Se o
        formulário trocou entre "pulso" e "não pulso" e ainda não foi gravado, não dá
        para mostrar uma prévia honesta: devolve "grave para ver".
        """
        if self._sensores is None:
            return "—", "", False
        conv = self.convs[i].currentData()
        conv_placa = self._cfg_placa.conversao[i] if self._cfg_placa else conv
        if P.eh_pulso(conv) != P.eh_pulso(conv_placa):
            return "—", "grave para ver", False
        return P.valor_exibicao(conv, self._sensores[i])

    def _onde_no_can(self, i: int) -> str:
        cfg = self._cfg_form
        if cfg is None:
            return ""
        locais = [f"Quadro {q + 1} (0x{cfg.can_id_tx[q]:03X}), bytes {2 * s}–{2 * s + 1}"
                  for q in range(P.NUM_QUADROS) for s in range(P.SLOTS_POR_QUADRO)
                  if cfg.mapa[q][s] == i and cfg.can_id_tx[q] != P.CAN_ID_DESABILITADO]
        return ("Vai no CAN em: " + "; ".join(locais)) if locais else "Não está em nenhum quadro CAN."

    def _texto_taxa(self) -> str:
        pedido = self.spin_taxa.value()
        if pedido == 0:
            base = f"Usando o TIM3 do .ioc: {self._taxa} Hz agora." if self._sensores is not None else \
                   "Usa o valor do TIM3 configurado no .ioc."
        elif 0 < pedido < 100:
            return "Mínimo 100 Hz (ou 0 para usar o .ioc)."
        else:
            n = max(4, min(64, int(pedido * 0.01 + 0.5)))
            base = f"{n} amostras de cada entrada a cada 10 ms."
            if self._taxa_max and pedido > 0.9 * self._taxa_max:
                base += f" Acima de 90% do limite do ADC ({self._taxa_max} Hz): a placa vai reduzir."
        return base + " O CAN continua no máximo a 100 mensagens/s."

    def _atualizar(self) -> None:
        if hasattr(self, "lbl_taxa"):
            self.lbl_taxa.setText(self._texto_taxa())
        infos = []
        for i in range(P.NUM_ENTRADAS):
            valor, unid, alerta = self._texto_valor(i)
            conv = self.convs[i].currentData()
            detalhe = P.NOMES_CONVERSAO_CURTO.get(conv, "")
            pendente = bool(self._cfg_placa) and (
                conv != self._cfg_placa.conversao[i]
                or self.combos[i].currentData() != self._cfg_placa.filtro[i]
                or self.spins[i].value() != self._cfg_placa.param_filtro[i])
            if unid == "ADC":
                infos.append(InfoPino(valor, f"ADC · {detalhe}", alerta, pendente))
            elif unid == "grave para ver":
                infos.append(InfoPino(valor, f"{detalhe} · grave para ver", alerta, pendente))
            else:
                infos.append(InfoPino(f"{valor} {unid}".strip(), detalhe, alerta, pendente))
        self.conector.definir_info(infos)

        i = self.selecionada
        valor, unid, alerta = self._texto_valor(i)
        self.lbl_vivo.setText(valor)
        self.lbl_vivo.setStyleSheet(f"color:{T.ERRO if alerta else T.TEXTO};")
        self.lbl_vivo_unid.setText(unid)
        conv = self.convs[i].currentData()
        if P.eh_pulso(conv):
            # Limite de frequência com a taxa de amostragem REAL desta placa.
            fmax = P.frequencia_maxima_pulso(self._taxa)
            self.desc_convs[i].setText(
                P.DESCRICAO_CONVERSAO[conv] + f" Limiares: sobe em {P.PULSO_LIMIAR_SUBIDA} e desce em "
                f"{P.PULSO_LIMIAR_DESCIDA} contagens (~2,8 V / ~1,7 V no sensor). Com {self._taxa} Hz de "
                f"amostragem, conta com segurança até ~{fmax:.0f} Hz (o filtro RC da entrada também "
                f"limita: ~500 Hz no hardware original).")
        else:
            self.desc_convs[i].setText(P.DESCRICAO_CONVERSAO.get(conv, ""))
        if self._sensores is None:
            self.lbl_vivo_det.setText("conecte uma placa para ver o valor ao vivo")
        elif unid in ("Hz", "grave para ver"):
            self.lbl_vivo_det.setText("frequência medida pela placa")
        else:
            cont = self._sensores[i]
            self.lbl_vivo_det.setText(f"ADC {cont} · {P.contagem_para_volts(cont):.3f} V no pino do STM32")
        self.lbl_can.setText(self._onde_no_can(i))


# ===========================================================================
# PÁGINA: CAN
# ===========================================================================
class PaginaCAN(QWidget):
    def __init__(self, ao_mudar):
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(28, 24, 28, 24)
        lay.setSpacing(16)
        cab, _ = cabecalho_pagina(
            "Barramento CAN",
            "Defina a velocidade e o que vai em cada mensagem. Cada valor ocupa 2 bytes, byte mais "
            "significativo primeiro (big-endian).")
        lay.addWidget(cab)

        # --- Prévia ao vivo (fw 2.3): bytes exatos entregues ao controlador CAN
        card_p, lp = novo_card()
        tp = QHBoxLayout()
        tp.addWidget(T.titulo_secao("Ao vivo · o que a placa está enviando"))
        tp.addStretch(1)
        self.lbl_rodada = T.rotulo("", T.TEXTO_3, 8)
        tp.addWidget(self.lbl_rodada)
        lp.addLayout(tp)
        self.grade_previa = QGridLayout()
        self.grade_previa.setHorizontalSpacing(6)
        self.grade_previa.setVerticalSpacing(4)
        self.previa_id: list[QLabel] = []
        self.previa_estado: list[QLabel] = []
        self.previa_bytes: list[list[QLabel]] = []
        self.previa_valores: list[list[QLabel]] = []
        for q in range(P.NUM_QUADROS):
            lid = T.valor("—", 11, T.TEXTO, negrito=True)
            lid.setMinimumWidth(70)
            self.grade_previa.addWidget(lid, 2 * q, 0)
            bts = []
            for b in range(8):
                lb = T.valor("··", 10, T.TEXTO_3)
                lb.setAlignment(Qt.AlignCenter)
                lb.setMinimumWidth(34)
                self.grade_previa.addWidget(lb, 2 * q, 1 + b + b // 2)
                bts.append(lb)
            vals = []
            for s in range(P.SLOTS_POR_QUADRO):
                lv = T.rotulo("", T.TEXTO_2, 8)
                lv.setAlignment(Qt.AlignCenter)
                self.grade_previa.addWidget(lv, 2 * q + 1, 1 + 3 * s, 1, 2)
                vals.append(lv)
            est = chip("—", T.TEXTO_3)
            self.grade_previa.addWidget(est, 2 * q, 13)
            self.previa_id.append(lid)
            self.previa_bytes.append(bts)
            self.previa_valores.append(vals)
            self.previa_estado.append(est)
        self.grade_previa.setColumnStretch(14, 1)
        lp.addLayout(self.grade_previa)
        self.lbl_previa_nota = T.rotulo("Conecte uma placa com firmware 2.3 para ver os bytes enviados.",
                                        T.TEXTO_3, 8)
        lp.addWidget(self.lbl_previa_nota)
        lay.addWidget(card_p)

        # --- Barramento
        card, lc = novo_card()
        lc.addWidget(T.titulo_secao("Barramento"))
        g = QGridLayout()
        g.setHorizontalSpacing(16)
        g.setVerticalSpacing(10)

        self.cmb_bitrate = QComboBox()
        for kbps in P.BITRATES_KBPS:
            self.cmb_bitrate.addItem(f"{kbps} kbit/s", kbps)
        self.cmb_bitrate.currentIndexChanged.connect(ao_mudar)

        # Mínimo de 10 ms: a rede aceita no máximo 100 mensagens/s (outro dispositivo).
        self.spin_periodo = QSpinBox()
        self.spin_periodo.setRange(10, 10000)
        self.spin_periodo.setSingleStep(10)
        self.spin_periodo.setSuffix(" ms")
        self.spin_periodo.valueChanged.connect(ao_mudar)

        self.ed_rx = QLineEdit()
        self.ed_rx.setPlaceholderText("2FA")
        self.ed_rx.setMaxLength(5)
        self.ed_rx.textChanged.connect(ao_mudar)

        for linha, (nome, campo, ajuda) in enumerate([
            ("Velocidade", self.cmb_bitrate, "Tem que ser IGUAL à da ECU / datalogger."),
            ("Intervalo de envio", self.spin_periodo, "Mínimo 10 ms (100 mensagens/s, limite da rede). "
                                                      "Ex.: 50 ms = 20 por segundo."),
            ("ID de recepção", self._com_prefixo(self.ed_rx), "Mensagens com este ID são aceitas pela placa."),
        ]):
            g.addWidget(T.rotulo(nome, T.TEXTO_2, 10), linha, 0)
            g.addWidget(campo, linha, 1)
            g.addWidget(T.rotulo(ajuda, T.TEXTO_3), linha, 2)
        g.setColumnMinimumWidth(1, 240)
        g.setColumnStretch(2, 1)
        lc.addLayout(g)
        lay.addWidget(card)

        # --- Quadros
        self.chk_ativo: list[QCheckBox] = []
        self.ed_id: list[QLineEdit] = []
        self.slots: list[list[QComboBox]] = []
        self.cards_quadro: list[QFrame] = []
        for q in range(P.NUM_QUADROS):
            card, lc = novo_card()
            topo = QHBoxLayout()
            topo.setSpacing(12)
            chk = QCheckBox(f"Quadro {q + 1}")
            fq = QFont(T.FONTE_UI, 11)
            fq.setBold(True)
            chk.setFont(fq)
            ed = QLineEdit()
            ed.setPlaceholderText("466")
            ed.setMaxLength(5)
            ed.setFixedWidth(90)
            ed.setToolTip("ID CAN padrão (11 bits), em hexadecimal: 000 a 7FF.")
            topo.addWidget(chk)
            topo.addStretch(1)
            topo.addWidget(T.rotulo("ID", T.TEXTO_2, 10))
            topo.addWidget(self._com_prefixo(ed))
            lc.addLayout(topo)

            linha = QHBoxLayout()
            linha.setSpacing(10)
            combos = []
            for s in range(P.SLOTS_POR_QUADRO):
                col = QVBoxLayout()
                col.setSpacing(4)
                col.addWidget(T.rotulo(f"BYTES {2 * s}–{2 * s + 1}", T.TEXTO_3, 8))
                cmb = QComboBox()
                for fonte in P.FONTES_VALIDAS:
                    cmb.addItem(P.nome_fonte(fonte), fonte)
                cmb.currentIndexChanged.connect(lambda _=0, c=cmb: self._colorir_slot(c))
                cmb.currentIndexChanged.connect(ao_mudar)
                col.addWidget(cmb)
                linha.addLayout(col, 1)
                combos.append(cmb)
            lc.addLayout(linha)

            chk.toggled.connect(lambda ligado, qq=q: self._ativar_quadro(qq, ligado))
            chk.toggled.connect(ao_mudar)
            ed.textChanged.connect(ao_mudar)
            self.chk_ativo.append(chk)
            self.ed_id.append(ed)
            self.slots.append(combos)
            self.cards_quadro.append(card)
            lay.addWidget(card)

        nota = T.rotulo("Entradas sem conversão: contagens do ADC (0–4095). NTC: °C × 10 com sinal "
                        "(873 = 87,3 °C; 32767 = aberto; −32768 = curto). Pulsos: quantidade desde a "
                        "mensagem anterior (o intervalo é o período de envio). Frequência: Hz × 10 "
                        "(1234 = 123,4 Hz). Termopar: passos de 0,25 °C (666 = erro, 0 = desabilitado).",
                        T.TEXTO_3)
        nota.setWordWrap(True)
        lay.addWidget(nota)
        lay.addStretch(1)

    def atualizar_previa(self, espelho: "TB.EspelhoCAN | None", cfg: P.Config | None) -> None:
        """Mostra os bytes do espelho da CAN, coloridos e decodificados conforme a config da placa."""
        if espelho is None or cfg is None:
            for q in range(P.NUM_QUADROS):
                self.previa_id[q].setText("—")
                for lb in self.previa_bytes[q]:
                    lb.setText("··")
                    lb.setStyleSheet(f"color:{T.TEXTO_3};")
                for lv in self.previa_valores[q]:
                    lv.setText("")
                definir_chip(self.previa_estado[q], "—", T.TEXTO_3)
            self.lbl_rodada.setText("")
            self.lbl_previa_nota.setVisible(True)
            return
        self.lbl_previa_nota.setVisible(False)
        self.lbl_rodada.setText(f"rodada de envio nº {espelho.envios}")
        for q, quadro in enumerate(espelho.quadros):
            if not quadro.ativo:
                self.previa_id[q].setText("desligado")
                self.previa_id[q].setStyleSheet(f"color:{T.TEXTO_3};")
                for lb in self.previa_bytes[q]:
                    lb.setText("··")
                    lb.setStyleSheet(f"color:{T.TEXTO_3};")
                for lv in self.previa_valores[q]:
                    lv.setText("")
                definir_chip(self.previa_estado[q], "não enviado", T.TEXTO_3)
                continue
            self.previa_id[q].setText(f"0x{quadro.can_id:03X}")
            self.previa_id[q].setStyleSheet(f"color:{T.TEXTO};")
            for s in range(P.SLOTS_POR_QUADRO):
                fonte = cfg.mapa[q][s]
                cor = T.cor_da_fonte(fonte)
                for k in (2 * s, 2 * s + 1):
                    lb = self.previa_bytes[q][k]
                    lb.setText(f"{quadro.dados[k]:02X}")
                    lb.setStyleSheet(f"color:{cor}; background:{T.rgba(cor, 0.10)}; border-radius:4px;")
                bruto = (quadro.dados[2 * s] << 8) | quadro.dados[2 * s + 1]
                self.previa_valores[q][s].setText(_decodificar_slot(fonte, bruto, cfg))
            if quadro.aceito:
                definir_chip(self.previa_estado[q], "enviado", T.OK)
            else:
                definir_chip(self.previa_estado[q], "descartado (sem mailbox)", T.ERRO)

    @staticmethod
    def _com_prefixo(campo: QLineEdit) -> QWidget:
        w = QWidget()
        h = QHBoxLayout(w)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(4)
        h.addWidget(T.valor("0x", 10, T.TEXTO_3))
        h.addWidget(campo)
        return w

    @staticmethod
    def _colorir_slot(cmb: QComboBox) -> None:
        """Faixa lateral com a cor da fonte escolhida: o mapa fica legível de relance."""
        fonte = cmb.currentData()
        cor = T.cor_da_fonte(fonte if fonte is not None else P.FONTE_VAZIO)
        cmb.setStyleSheet(f"QComboBox {{ border-left:4px solid {cor}; }}")

    def _ativar_quadro(self, q: int, ligado: bool) -> None:
        self.ed_id[q].setEnabled(ligado)
        for c in self.slots[q]:
            c.setEnabled(ligado)
        self.cards_quadro[q].setStyleSheet("" if ligado else "#Card { background:#0d1218; }")

    def marcar_invalido(self, campo: QLineEdit, invalido: bool) -> None:
        if campo.property("invalido") != invalido:
            campo.setProperty("invalido", invalido)
            campo.style().unpolish(campo)
            campo.style().polish(campo)

    def preencher(self, cfg: P.Config) -> None:
        self.cmb_bitrate.setCurrentIndex(self.cmb_bitrate.findData(cfg.can_bitrate_kbps))
        self.spin_periodo.setValue(cfg.periodo_envio_ms or 10)    # 0 = padrão = 10 ms
        self.ed_rx.setText(f"{cfg.can_id_rx:03X}")
        for q in range(P.NUM_QUADROS):
            ativo = cfg.can_id_tx[q] != P.CAN_ID_DESABILITADO
            self.chk_ativo[q].setChecked(ativo)
            self._ativar_quadro(q, ativo)     # setChecked só avisa se o valor mudar
            # Quadro desligado: sugere um ID para quando o usuário religar.
            self.ed_id[q].setText(f"{cfg.can_id_tx[q]:03X}" if ativo else f"{0x466 + q:03X}")
            for s in range(P.SLOTS_POR_QUADRO):
                self.slots[q][s].setCurrentIndex(self.slots[q][s].findData(cfg.mapa[q][s]))
                self._colorir_slot(self.slots[q][s])

    def aplicar(self, cfg: P.Config, erros: list[str]) -> None:
        cfg.can_bitrate_kbps = self.cmb_bitrate.currentData()
        # 10 ms é o padrão do firmware; grava 0 ("padrão") para não aparecer como alteração.
        cfg.periodo_envio_ms = 0 if self.spin_periodo.value() == 10 else self.spin_periodo.value()
        rx = texto_para_id(self.ed_rx.text())
        self.marcar_invalido(self.ed_rx, rx is None)
        if rx is None:
            erros.append("ID de recepção: digite um número hexadecimal (ex.: 2FA)")
        else:
            cfg.can_id_rx = rx
        for q in range(P.NUM_QUADROS):
            if not self.chk_ativo[q].isChecked():
                cfg.can_id_tx[q] = P.CAN_ID_DESABILITADO
                self.marcar_invalido(self.ed_id[q], False)
            else:
                cid = texto_para_id(self.ed_id[q].text())
                self.marcar_invalido(self.ed_id[q], cid is None or cid > P.CAN_ID_STD_MAX)
                if cid is None:
                    erros.append(f"Quadro {q + 1}: digite o ID em hexadecimal (ex.: 466)")
                else:
                    cfg.can_id_tx[q] = cid
            cfg.mapa[q] = [c.currentData() for c in self.slots[q]]


# ===========================================================================
# PÁGINA: TABELAS PERSONALIZADAS (firmware 2.3+)
# ===========================================================================
# Curva do MTE-4053 (a mesma do tools/gerar_tabela_ntc.py), oferecida como ponto de partida.
# A tabela do MTE-4053 é fixa no código do firmware (não ocupa slot da flash de tabelas).
# Aparece na página Tabelas como um item só de leitura, com este id no QButtonGroup.
SLOT_FIXA_MTE4053 = 100

# Vem do gerador (tools/gerar_tabela_ntc.py), a mesma fonte da tabela do firmware.
CURVA_EXEMPLO_MTE4053 = CURVA_MTE4053


def _numero(texto: str) -> float | None:
    """'1.234,5' / '1234.5' / ' 1234,5 ' -> 1234.5. None se não for número."""
    t = texto.strip().replace(" ", "")
    if not t:
        return None
    if "," in t and "." in t:                 # 1.234,5 (milhar com ponto, decimal com vírgula)
        t = t.replace(".", "").replace(",", ".")
    else:
        t = t.replace(",", ".")
    try:
        return float(t)
    except ValueError:
        return None


class PaginaTabelas(QWidget):
    """8 slots de tabela na flash da placa. Cada tabela: nome + pontos (°C, Ω).
    A conversão para contagens do ADC é feita por configurador/tabelas.py; o firmware só
    valida, grava e interpola (mesma rotina do MTE-4053)."""

    def __init__(self, ao_gravar, ao_apagar):
        super().__init__()
        self._ao_gravar, self._ao_apagar = ao_gravar, ao_apagar
        self.tabelas: dict[int, object] = {s: None for s in range(P.NUM_TABELAS)}
        self.em_uso: dict[int, list[int]] = {}
        self.pendentes: set[int] = set()      # slots com tabela do .json ainda não gravada
        self.habilitado = False
        self.slot = 0
        self._carregando = False

        lay = QVBoxLayout(self)
        lay.setContentsMargins(28, 24, 28, 24)
        lay.setSpacing(16)
        cab, self.lbl_sub = cabecalho_pagina(
            "Tabelas personalizadas",
            "Crie a curva de outros sensores NTC: digite os pontos (temperatura e resistência) e grave "
            "na placa. A tabela fica na flash e aparece como opção de conversão em Entradas.")
        lay.addWidget(cab)

        linha = QHBoxLayout()
        linha.setSpacing(14)

        # --- Slots
        card_s, ls = novo_card()
        card_s.setFixedWidth(270)
        ls.addWidget(T.titulo_secao("Tabelas na placa"))
        self.grupo_slots = QButtonGroup(self)
        self.btns_slot: list[QPushButton] = []
        # [2.4.1] Tabela fixa do firmware: mesma aparência, borda tracejada, sempre "gravada".
        self.btn_fixa = QPushButton()
        self.btn_fixa.setCheckable(True)
        self.btn_fixa.setCursor(Qt.PointingHandCursor)
        self.btn_fixa.setMinimumHeight(52)
        self.btn_fixa.setStyleSheet(
            f"QPushButton {{ text-align:left; padding:6px 12px; border:1px dashed {T.BORDA}; border-radius:9px;"
            f" background:{T.PAINEL}; }}"
            f"QPushButton:hover {{ border-color:{T.rgba(T.ACENTO, 0.6)}; }}"
            f"QPushButton:checked {{ border:1px solid {T.ACENTO}; background:{T.rgba(T.ACENTO, 0.10)}; }}")
        self.grupo_slots.addButton(self.btn_fixa, SLOT_FIXA_MTE4053)
        ls.addWidget(T.rotulo("No firmware (fixa)", T.TEXTO_3, 9))
        ls.addWidget(self.btn_fixa)
        ls.addWidget(T.rotulo("Na flash (editáveis)", T.TEXTO_3, 9))
        for s in range(P.NUM_TABELAS):
            b = QPushButton()
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.setMinimumHeight(52)
            b.setStyleSheet(
                f"QPushButton {{ text-align:left; padding:6px 12px; border:1px solid {T.BORDA}; border-radius:9px;"
                f" background:{T.PAINEL}; }}"
                f"QPushButton:hover {{ border-color:{T.rgba(T.ACENTO, 0.6)}; }}"
                f"QPushButton:checked {{ border:1px solid {T.ACENTO}; background:{T.rgba(T.ACENTO, 0.10)}; }}")
            self.grupo_slots.addButton(b, s)
            self.btns_slot.append(b)
            ls.addWidget(b)
        ls.addStretch(1)
        self.grupo_slots.idClicked.connect(self.selecionar)
        linha.addWidget(card_s)

        # --- Editor
        card_e, le = novo_card()
        topo = QHBoxLayout()
        self.lbl_slot = T.titulo_secao("Tabela 1")
        topo.addWidget(self.lbl_slot)
        topo.addStretch(1)
        self.chip_estado = chip("vazia", T.TEXTO_3)
        topo.addWidget(self.chip_estado)
        le.addLayout(topo)

        ln = QHBoxLayout()
        ln.addWidget(T.rotulo("Nome", T.TEXTO_2, 10))
        self.ed_nome = QLineEdit()
        self.ed_nome.setMaxLength(23)
        self.ed_nome.setPlaceholderText("ex.: NTC oleo Bosch")
        self.ed_nome.textChanged.connect(self._ao_editar)
        ln.addWidget(self.ed_nome, 1)
        le.addLayout(ln)

        self.grade = QTableWidget(0, 4)
        self.grade.setHorizontalHeaderLabels(["Temperatura (°C)", "Resistência (Ω)", "ADC na placa",
                                              "Resolução (°C/contagem)"])
        self.grade.verticalHeader().setVisible(False)
        self.grade.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.grade.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.grade.setMinimumHeight(300)
        self.grade.itemChanged.connect(self._ao_editar)
        le.addWidget(self.grade, 1)

        bts = QHBoxLayout()
        self.btns_edicao: list[QPushButton] = []
        for texto, func, dica in [
            ("+ Ponto", self._adicionar, "Acrescenta uma linha no fim."),
            ("− Remover", self._remover, "Remove as linhas selecionadas."),
            ("Colar da planilha", self._colar, "Cola duas colunas (temperatura e resistência) copiadas do "
                                               "Excel/planilha. Aceita vírgula decimal."),
            ("Começar do MTE-4053", self._exemplo, "Carrega a curva do MTE-4053 como ponto de partida."),
        ]:
            b = QPushButton(texto)
            b.setObjectName("Discreto")
            b.setToolTip(dica)
            b.clicked.connect(func)
            bts.addWidget(b)
            self.btns_edicao.append(b)
        bts.addStretch(1)
        le.addLayout(bts)

        self.lbl_status = QLabel()
        self.lbl_status.setWordWrap(True)
        self.lbl_status.setTextFormat(Qt.RichText)
        le.addWidget(self.lbl_status)

        acoes = QHBoxLayout()
        acoes.addStretch(1)
        self.bt_apagar = QPushButton("Apagar da placa")
        self.bt_apagar.setObjectName("Perigo")
        self.bt_apagar.clicked.connect(lambda: self._ao_apagar(self.slot))
        self.bt_gravar = QPushButton("Gravar tabela na placa")
        self.bt_gravar.setObjectName("Primario")
        self.bt_gravar.clicked.connect(lambda: self._ao_gravar(self.slot, self.tabela_do_editor()))
        self.bt_copiar = QPushButton("Copiar para um slot vazio")
        self.bt_copiar.setObjectName("Discreto")
        self.bt_copiar.setToolTip("Abre a curva do MTE-4053 no primeiro slot vazio para você editar e gravar.")
        self.bt_copiar.clicked.connect(self._copiar_fixa)
        acoes.addWidget(self.bt_copiar)
        acoes.addWidget(self.bt_apagar)
        acoes.addWidget(self.bt_gravar)
        le.addLayout(acoes)
        linha.addWidget(card_e, 1)
        lay.addLayout(linha, 1)

        nota = T.rotulo("A conta usa o circuito das entradas NTC da placa (pull-up de 1 kΩ para 5 V e "
                        "divisor 24,9k/33,2k). Use estas tabelas só nessas entradas. Resolução alta "
                        "(muitos °C por contagem) indica faixa onde o sensor quase não muda a leitura.",
                        T.TEXTO_3)
        nota.setWordWrap(True)
        lay.addWidget(nota)
        self.btns_slot[0].setChecked(True)
        self._atualizar_slots()
        self.selecionar(0)

    # ------------------------------------------------------------ estado
    def definir(self, tabelas: dict[int, object] | None, em_uso: dict[int, list[int]], habilitado: bool,
                motivo: str = "") -> None:
        self.tabelas = tabelas or {s: None for s in range(P.NUM_TABELAS)}
        self.em_uso, self.habilitado = em_uso, habilitado
        self.lbl_sub.setText(motivo or "Crie a curva de outros sensores NTC: digite os pontos (temperatura e "
                             "resistência) e grave na placa. A tabela fica na flash e aparece como opção "
                             "de conversão em Entradas.")
        self._atualizar_slots()
        self.selecionar(self.slot)

    def _atualizar_slots(self) -> None:
        txt = f"MTE-4053 · {len(CURVA_EXEMPLO_MTE4053)} pontos\nfixa no firmware"
        uso = self.em_uso.get(SLOT_FIXA_MTE4053)
        if uso:
            txt += " · em uso: In " + ", ".join(str(i + 1) for i in uso)
        self.btn_fixa.setText(txt)
        for s, b in enumerate(self.btns_slot):
            t = self.tabelas.get(s)
            if t is None:
                txt = f"Tabela {s + 1}\n— vazia —"
            elif isinstance(t, str):
                txt = f"Tabela {s + 1}\n⚠ corrompida"
            else:
                uso = self.em_uso.get(s)
                txt = f"Tabela {s + 1} · {len(t.pontos)} pontos\n{t.nome}"
                if uso:
                    txt += " · em uso: In " + ", ".join(str(i + 1) for i in uso)
            if s in self.pendentes:
                txt += "  ·  do arquivo, falta gravar"
            b.setText(txt)

    def _fixa(self) -> bool:
        return self.slot == SLOT_FIXA_MTE4053

    def selecionar(self, slot: int) -> None:
        self.slot = slot
        fixa = self._fixa()
        (self.btn_fixa if fixa else self.btns_slot[slot]).setChecked(True)
        self.lbl_slot.setText("MTE-4053 · TABELA DO FIRMWARE" if fixa else f"TABELA {slot + 1}")
        # A fixa é só de leitura: para mudar, copie para um slot da flash.
        self.ed_nome.setReadOnly(fixa)
        self.grade.setEditTriggers(QAbstractItemView.NoEditTriggers if fixa
                                   else QAbstractItemView.DoubleClicked | QAbstractItemView.EditKeyPressed
                                   | QAbstractItemView.AnyKeyPressed)
        for b in self.btns_edicao:
            b.setVisible(not fixa)
        self.bt_apagar.setVisible(not fixa)
        self.bt_gravar.setVisible(not fixa)
        self.bt_copiar.setVisible(fixa)
        t = self.tabelas.get(slot)
        self._carregando = True
        try:
            if fixa:
                self.ed_nome.setText("MTE-4053 / MHPS-4053")
                self._preencher_grade(CURVA_EXEMPLO_MTE4053)
                uso = self.em_uso.get(slot)
                definir_chip(self.chip_estado, "no firmware · em uso" if uso else "no firmware",
                             T.OK if uso else T.ACENTO)
            elif isinstance(t, TB.TabelaPersonalizada):
                self.ed_nome.setText(t.nome)
                self._preencher_grade(t.pontos)
                uso = self.em_uso.get(slot)
                if slot in self.pendentes:
                    definir_chip(self.chip_estado, "do arquivo · falta gravar", T.AVISO)
                else:
                    definir_chip(self.chip_estado, "gravada · em uso" if uso else "gravada na placa",
                                 T.OK if uso else T.ACENTO)
            else:
                self.ed_nome.setText("")
                self._preencher_grade([])
                definir_chip(self.chip_estado, "corrompida" if isinstance(t, str) else "vazia",
                             T.ERRO if isinstance(t, str) else T.TEXTO_3)
        finally:
            self._carregando = False
        self._ao_editar()

    # ------------------------------------------------------------ grade
    def _preencher_grade(self, pontos: list[tuple[float, float]]) -> None:
        self.grade.blockSignals(True)
        self.grade.setRowCount(0)
        for t, r in pontos:
            self._nova_linha(f"{t:g}", f"{r:g}")
        self.grade.blockSignals(False)

    def _nova_linha(self, temp: str = "", res: str = "") -> None:
        lin = self.grade.rowCount()
        self.grade.insertRow(lin)
        self.grade.setItem(lin, 0, QTableWidgetItem(temp))
        self.grade.setItem(lin, 1, QTableWidgetItem(res))
        for col in (2, 3):
            it = QTableWidgetItem("")
            it.setFlags(Qt.ItemIsEnabled)               # calculada: não editável
            it.setForeground(QColor(T.TEXTO_2))
            self.grade.setItem(lin, col, it)

    def _adicionar(self) -> None:
        self._nova_linha()
        self.grade.scrollToBottom()
        self.grade.editItem(self.grade.item(self.grade.rowCount() - 1, 0))

    def _remover(self) -> None:
        linhas = sorted({i.row() for i in self.grade.selectedIndexes()}, reverse=True)
        for lin in linhas:
            self.grade.removeRow(lin)
        self._ao_editar()

    def _colar(self) -> None:
        texto = QGuiApplication.clipboard().text()
        pontos = []
        for linha in texto.splitlines():
            partes = [p for p in re.split(r"[\t;]+", linha.strip()) if p.strip()]
            if len(partes) < 2:
                continue
            t, r = _numero(partes[0]), _numero(partes[1])
            if t is not None and r is not None:
                pontos.append((t, r))
        if not pontos:
            QMessageBox.information(self, "Nada para colar",
                                    "Copie duas colunas da planilha (temperatura e resistência) e tente de novo.")
            return
        self.grade.blockSignals(True)
        for t, r in pontos:
            self._nova_linha(f"{t:g}", f"{r:g}")
        self.grade.blockSignals(False)
        self._ao_editar()

    def _copiar_fixa(self) -> None:
        livre = next((s for s in range(P.NUM_TABELAS) if self.tabelas.get(s) is None), None)
        if livre is None:
            QMessageBox.information(self, "Sem slot vazio", "Os 8 slots estão ocupados. Apague um antes.")
            return
        self.selecionar(livre)
        self.ed_nome.setText("MTE-4053 (copia)")
        self._preencher_grade(CURVA_EXEMPLO_MTE4053)
        self._ao_editar()

    def _exemplo(self) -> None:
        if not self.ed_nome.text():
            self.ed_nome.setText("MTE-4053 (copia)")
        self._preencher_grade(CURVA_EXEMPLO_MTE4053)
        self._ao_editar()

    def tabela_do_editor(self) -> "TB.TabelaPersonalizada":
        pontos = []
        for lin in range(self.grade.rowCount()):
            t = _numero(self.grade.item(lin, 0).text() if self.grade.item(lin, 0) else "")
            r = _numero(self.grade.item(lin, 1).text() if self.grade.item(lin, 1) else "")
            if t is not None and r is not None:
                pontos.append((t, r))
        return TB.TabelaPersonalizada(self.ed_nome.text(), pontos)

    def _ao_editar(self, *_):
        if self._carregando:
            return
        tab = self.tabela_do_editor()
        incompletas = sum(1 for lin in range(self.grade.rowCount())
                          if any(_numero(self.grade.item(lin, c).text() if self.grade.item(lin, c) else "") is None
                                 for c in (0, 1)))
        # Colunas calculadas: contagem do ADC e resolução até o próximo ponto (em temperatura).
        self.grade.blockSignals(True)
        validos = sorted(tab.pontos)
        for lin in range(self.grade.rowCount()):
            t = _numero(self.grade.item(lin, 0).text() if self.grade.item(lin, 0) else "")
            r = _numero(self.grade.item(lin, 1).text() if self.grade.item(lin, 1) else "")
            adc = res = ""
            if t is not None and r is not None and r > 0:
                c = TB.contagem_para_resistencia(r)
                adc = str(c)
                prox = [p for p in validos if p[0] > t]
                if prox:
                    t2, r2 = prox[0]
                    dc = abs(TB.contagem_para_resistencia(r2) - c)
                    res = f"{(t2 - t) / dc:.2f}" if dc else "∞"
            self.grade.item(lin, 2).setText(adc)
            self.grade.item(lin, 3).setText(res)
            ruim = res == "∞" or (res and float(res) > 1.0)
            self.grade.item(lin, 3).setForeground(QColor(T.AVISO if ruim else T.TEXTO_2))
        self.grade.blockSignals(False)

        erros = tab.erros()
        if incompletas:
            erros.insert(0, f"{incompletas} linha(s) com número inválido ou vazio (serão ignoradas).")
        if erros:
            self.lbl_status.setText("<br>".join(f"<span style='color:{T.ERRO}'>×&nbsp; {e}</span>" for e in erros))
        else:
            pts, curto, aberto = tab.calcular()
            self.lbl_status.setText(
                f"<span style='color:{T.OK}'>✓&nbsp; {len(pts)} pontos, de {min(p[0] for p in tab.pontos):g} a "
                f"{max(p[0] for p in tab.pontos):g} °C. Curto abaixo de ADC {curto}, aberto acima de ADC "
                f"{aberto}.</span>")
        if self._fixa():
            self.lbl_status.setText(
                f"<span style='color:{T.TEXTO_2}'>Curva gravada no código do firmware (não ocupa slot da flash). "
                "É a opção \"NTC · MTE-4053\" em Entradas. Para usar uma variação dela, copie para um slot "
                "vazio, ajuste e grave.</span>")
            return
        existente = self.tabelas.get(self.slot)
        self.bt_gravar.setEnabled(self.habilitado and not [e for e in tab.erros()])
        self.bt_apagar.setEnabled(self.habilitado and existente is not None)


class PaginaProTune(QWidget):
    """Gera o protocolo CAN do ProTune (.cmc) e os nomes livres (canais configuráveis do .INI).

    O formato foi deduzido dos arquivos que funcionam no carro; detalhes em protune.py.
    Nada aqui fala com a placa: usa a configuração que está no formulário."""

    COLUNAS = ["Quadro · bytes", "Origem", "Valor enviado", "PID na dash", "Escala", "Nome na dash",
               "Nome curto"]

    def __init__(self, obter_cfg):
        super().__init__()
        self._obter_cfg = obter_cfg
        self.base: PT.ArquivoCMC | None = None
        self.caminho_base = ""
        self._cfg: P.Config | None = None
        self._linhas: list[tuple[int, int, int]] = []     # (quadro, slot, fonte) de cada linha
        self._config = QSettings("SensorModule", "Configurador")
        try:
            salvo = json.loads(self._config.value("protune/canais", "{}"))
        except (TypeError, ValueError):
            salvo = {}
        # Escolhas por fonte (entrada 0..9 ou termopar 10); sobrevivem entre sessões
        self.destinos: dict[int, int] = {int(k): v["pid"] for k, v in salvo.items() if "pid" in v}
        self.nomes: dict[int, tuple[str, str]] = {int(k): (v.get("nome", ""), v.get("curto", ""))
                                                  for k, v in salvo.items()}

        lay = QVBoxLayout(self)
        lay.setContentsMargins(28, 24, 28, 24)
        lay.setSpacing(16)
        cab, _ = cabecalho_pagina(
            "ProTune",
            "Gera o arquivo de protocolo CAN (.cmc) da dash com os canais deste expansor, já com a escala "
            "certa, e grava nomes livres no projeto da dash (.INI).")
        lay.addWidget(cab)

        # --- Base da ECU
        card_b, lb = novo_card(T.ACENTO)
        lb.addWidget(T.titulo_secao("1 · Protocolo da ECU (base)"))
        self.lbl_base = QLabel()
        self.lbl_base.setWordWrap(True)
        self.lbl_base.setTextFormat(Qt.RichText)
        lb.addWidget(self.lbl_base)
        bts = QHBoxLayout()
        b_abrir = QPushButton("Abrir .cmc da ECU…")
        b_abrir.setObjectName("Discreto")
        b_abrir.setToolTip("Use o arquivo SÓ da ECU (ex.: MasterOnlyProtocol.cmc). Os canais do expansor "
                           "são acrescentados nele; se o arquivo já tiver os IDs do expansor, eles são trocados.")
        b_abrir.clicked.connect(self.abrir_base)
        b_sem = QPushButton("Sem ECU (só o expansor)")
        b_sem.setObjectName("Discreto")
        b_sem.setToolTip("Gera um .cmc só com o expansor. No Dash Editor, use Import na tela de CAN para "
                         "juntar com o protocolo da ECU.")
        b_sem.clicked.connect(self.limpar_base)
        bts.addWidget(b_abrir)
        bts.addWidget(b_sem)
        bts.addStretch(1)
        lb.addLayout(bts)
        lay.addWidget(card_b)

        # --- Canais
        card_c, lc = novo_card()
        lc.addWidget(T.titulo_secao("2 · Canais do expansor na dash"))
        dica = T.rotulo("Cada valor que o expansor manda vira um PID da dash. O app só oferece PIDs com a "
                        "unidade certa e calcula MULT/DIV para a dash mostrar volts, °C ou Hz direto. "
                        "Preencha \"Nome na dash\" para o valor aparecer com o seu nome (usa um dos 10 "
                        "canais configuráveis da dash).", T.TEXTO_2)
        dica.setWordWrap(True)
        lc.addWidget(dica)
        self.grade = QTableWidget(0, len(self.COLUNAS))
        self.grade.setHorizontalHeaderLabels(self.COLUNAS)
        self.grade.verticalHeader().setVisible(False)
        self.grade.setSelectionMode(QAbstractItemView.NoSelection)
        cab_h = self.grade.horizontalHeader()
        for c, modo in enumerate([QHeaderView.ResizeToContents] * 3 + [QHeaderView.Stretch]
                                 + [QHeaderView.ResizeToContents] + [QHeaderView.Fixed] * 2):
            cab_h.setSectionResizeMode(c, modo)
        self.grade.setColumnWidth(5, 190)
        self.grade.setColumnWidth(6, 110)
        self.grade.verticalHeader().setDefaultSectionSize(38)
        self.grade.setMinimumHeight(486)
        lc.addWidget(self.grade, 1)
        lay.addWidget(card_c, 1)

        # --- Saída
        card_s, ls = novo_card()
        ls.addWidget(T.titulo_secao("3 · Gerar arquivos"))
        self.lbl_avisos = QLabel()
        self.lbl_avisos.setWordWrap(True)
        self.lbl_avisos.setTextFormat(Qt.RichText)
        ls.addWidget(self.lbl_avisos)
        acoes = QHBoxLayout()
        acoes.addStretch(1)
        self.bt_ini = QPushButton("Gravar nomes no projeto da dash (.INI)…")
        self.bt_ini.setObjectName("Discreto")
        self.bt_ini.setToolTip("Escreve os canais configuráveis no .INI do projeto. Só usa canais que "
                               "estão desligados (ou que já eram deste expansor); um backup .bak é criado.")
        self.bt_ini.clicked.connect(self.gravar_ini)
        self.bt_cmc = QPushButton("Salvar protocolo CAN (.cmc)…")
        self.bt_cmc.setObjectName("Primario")
        self.bt_cmc.clicked.connect(self.salvar_cmc)
        acoes.addWidget(self.bt_ini)
        acoes.addWidget(self.bt_cmc)
        ls.addLayout(acoes)
        lay.addWidget(card_s)

        nota = T.rotulo("Formato deduzido dos seus arquivos e do Dash Editor 4.0.0 (a ProTune não publica). "
                        "Confira na dash antes de usar no carro. Os PIDs 195 a 204 são as saídas dos canais "
                        "configuráveis: o app nunca manda dado CAN para eles.", T.TEXTO_3)
        nota.setWordWrap(True)
        lay.addWidget(nota)
        self._atualizar_base()

    # ------------------------------------------------------------ base
    @staticmethod
    def _pasta_dash() -> str:
        p = Path.home() / "OneDrive" / "Documentos" / "Protune" / "Dash Files"
        if not p.exists():
            p = Path.home() / "Documents" / "ProTune" / "Dash Files"
        return str(p) if p.exists() else ""

    def abrir_base(self) -> None:
        caminho, _ = QFileDialog.getOpenFileName(self, "Protocolo CAN da ECU", self._pasta_dash(),
                                                 "Protocolo CAN do ProTune (*.cmc)")
        if not caminho:
            return
        try:
            self.base = PT.ArquivoCMC.ler(Path(caminho).read_text(encoding="utf-8-sig"))
        except Exception as ex:
            QMessageBox.critical(self, "Arquivo inválido", f"Não consegui ler {caminho}:\n{ex}")
            return
        self.caminho_base = caminho
        self._atualizar_base()
        self.atualizar()

    def limpar_base(self) -> None:
        self.base, self.caminho_base = None, ""
        self._atualizar_base()
        self.atualizar()

    def _atualizar_base(self) -> None:
        if self.base is None:
            self.lbl_base.setText(
                f"<span style='color:{T.TEXTO_2}'>Nenhum arquivo da ECU: o .cmc sai só com o expansor.</span>")
            return
        ids = ", ".join(f"0x{i:03X}" for i in sorted(self.base.ids_usados()))
        self.lbl_base.setText(
            f"<b style='color:{T.TEXTO}'>{Path(self.caminho_base).name}</b> "
            f"<span style='color:{T.TEXTO_2}'>· {self.base.nome} · {self.base.comvel} kbps · "
            f"{len(self.base.canais)} canais nos IDs {ids}</span>")

    # ------------------------------------------------------------ grade
    def atualizar(self) -> None:
        cfg, erros = self._obter_cfg()
        self._cfg = None if erros else cfg
        if self._cfg is None:
            self.grade.setRowCount(0)
            self.lbl_avisos.setText(f"<span style='color:{T.ERRO}'>× Corrija a configuração antes: "
                                    f"{'; '.join(erros)}</span>")
            self.bt_cmc.setEnabled(False)
            self.bt_ini.setEnabled(False)
            return
        ocupados = self.base.pids_usados() if self.base else set()
        self.destinos = {**self.destinos, **PT.sugerir_destinos(cfg, ocupados, self.destinos)}
        self._linhas = PT.fontes_mapeadas(cfg)
        self.grade.blockSignals(True)
        self.grade.setRowCount(len(self._linhas))
        for r, (q, s, fonte) in enumerate(self._linhas):
            g = PT.grandeza_da_fonte(cfg, fonte)
            cor = T.CORES_SENSORES[fonte % len(T.CORES_SENSORES)] if fonte < P.NUM_ENTRADAS else T.AVISO
            self._celula(r, 0, f"0x{cfg.can_id_tx[q]:03X} · {2 * s}-{2 * s + 1}", T.TEXTO_2)
            self._celula(r, 1, P.nome_fonte(fonte), cor)
            self._celula(r, 2, PT.NOMES_GRANDEZA[g], T.TEXTO_2)
            cmb = QComboBox()
            for pid in PT.pids_compativeis(g):
                texto = PT.descrever_pid(pid)
                if pid in ocupados:
                    texto += "  — já usado pela ECU"
                cmb.addItem(texto, pid)
            i = cmb.findData(self.destinos.get(fonte))
            cmb.setCurrentIndex(max(i, 0))
            cmb.currentIndexChanged.connect(lambda _i, f=fonte, c=cmb: self._mudou_pid(f, c))
            self.grade.setCellWidget(r, 3, cmb)
            self._celula(r, 4, self._texto_escala(g, self.destinos.get(fonte)), T.TEXTO_2)
            nome, curto = self.nomes.get(fonte, ("", ""))
            for col, valor, maximo, dica in ((5, nome, 24, "opcional"),
                                             (6, curto, 12, "opcional")):
                ed = QLineEdit(valor)
                ed.setMaxLength(maximo)
                ed.setPlaceholderText(dica)
                ed.textChanged.connect(lambda _t, f=fonte: self._mudou_nome(f))
                self.grade.setCellWidget(r, col, ed)
        self.grade.blockSignals(False)
        self._mostrar_avisos()

    def _celula(self, r: int, c: int, texto: str, cor: str) -> None:
        it = QTableWidgetItem(texto)
        it.setFlags(Qt.ItemIsEnabled)
        it.setForeground(QColor(cor))
        self.grade.setItem(r, c, it)

    @staticmethod
    def _texto_escala(g: str, pid: int | None) -> str:
        esc = PT.escala(g, pid) if pid is not None else None
        if esc is None:
            return "—"
        _n, _c, un, dec = PT.info_pid(pid)
        exemplo = {PT.TENSAO: 2048, PT.TEMPERATURA: 853, PT.FREQUENCIA: 1234, PT.TERMOPAR: 3412}[g]
        bruto = exemplo * esc[0] // esc[1]
        mostrado = f"{bruto / 10 ** dec:.{dec}f}".replace(".", ",")
        return f"×{esc[0]}/{esc[1]}   ({exemplo} → {mostrado} {un.replace('degC', '°C')})"

    def _linha_da_fonte(self, fonte: int) -> int:
        return next(r for r, (_q, _s, f) in enumerate(self._linhas) if f == fonte)

    def _mudou_pid(self, fonte: int, cmb: QComboBox) -> None:
        self.destinos[fonte] = cmb.currentData()
        g = PT.grandeza_da_fonte(self._cfg, fonte)
        for r, (_q, _s, f) in enumerate(self._linhas):     # mesma fonte em dois slots
            if f == fonte:
                self.grade.item(r, 4).setText(self._texto_escala(g, self.destinos[fonte]))
                outro = self.grade.cellWidget(r, 3)
                if outro is not cmb:
                    outro.blockSignals(True)
                    outro.setCurrentIndex(max(outro.findData(self.destinos[fonte]), 0))
                    outro.blockSignals(False)
        self._salvar_escolhas()
        self._mostrar_avisos()

    def _mudou_nome(self, fonte: int) -> None:
        r = self._linha_da_fonte(fonte)
        self.nomes[fonte] = (self.grade.cellWidget(r, 5).text(), self.grade.cellWidget(r, 6).text())
        self._salvar_escolhas()
        self._mostrar_avisos()

    def _salvar_escolhas(self) -> None:
        dados = {str(f): {"pid": self.destinos.get(f), "nome": self.nomes.get(f, ("", ""))[0],
                          "curto": self.nomes.get(f, ("", ""))[1]}
                 for f in set(self.destinos) | set(self.nomes)}
        self._config.setValue("protune/canais", json.dumps(dados))

    # ------------------------------------------------------------ geração
    def _gerar(self) -> tuple[PT.ArquivoCMC, list[str]]:
        nome = self.base.nome if self.base else "SensorModule"
        return PT.gerar_cmc(self._cfg, self.destinos, self.base, nome)

    def canais_com_nome(self) -> tuple[list[PT.CanalConfiguravel], list[str]]:
        r, erros, vistos = [], [], set()
        for _q, _s, fonte in self._linhas:
            nome, curto = (t.strip() for t in self.nomes.get(fonte, ("", "")))
            if fonte in vistos or not (nome or curto):
                continue
            vistos.add(fonte)
            c = PT.canal_identidade(nome, curto or nome[:12], PT.grandeza_da_fonte(self._cfg, fonte),
                                    self.destinos[fonte])
            erros += [f"{P.nome_fonte(fonte)}: {e}" for e in c.erros()]
            r.append(c)
        if len(r) > PT.NUM_CANAIS_CFG:
            erros.append(f"{len(r)} nomes, mas a dash só tem {PT.NUM_CANAIS_CFG} canais configuráveis.")
        return r, erros

    def _mostrar_avisos(self) -> None:
        if self._cfg is None:
            return
        _arq, avisos = self._gerar()
        _canais, erros = self.canais_com_nome()
        partes = [f"<span style='color:{T.ERRO}'>×&nbsp; {e}</span>" for e in erros]
        partes += [f"<span style='color:{T.AVISO}'>▲&nbsp; {a}</span>" for a in avisos]
        if not partes:
            partes = [f"<span style='color:{T.OK}'>✓&nbsp; Pronto para gerar.</span>"]
        self.lbl_avisos.setText("<br>".join(partes))
        self.bt_cmc.setEnabled(True)
        self.bt_ini.setEnabled(not erros and bool(_canais))

    def salvar_cmc(self) -> None:
        arq, _avisos = self._gerar()
        sugestao = str(Path(self._pasta_dash()) / f"{arq.nome or 'SensorModule'}.cmc")
        if self.caminho_base:
            sugestao = str(Path(self.caminho_base).with_name(Path(self.caminho_base).stem + "+Expansor.cmc"))
        caminho, _ = QFileDialog.getSaveFileName(self, "Salvar protocolo CAN", sugestao,
                                                 "Protocolo CAN do ProTune (*.cmc)")
        if not caminho:
            return
        if self.caminho_base and Path(caminho).resolve() == Path(self.caminho_base).resolve():
            Path(caminho + ".bak").write_bytes(Path(caminho).read_bytes())
        Path(caminho).write_bytes(arq.texto().encode("utf-8"))
        QMessageBox.information(
            self, "Salvo", f"Protocolo salvo em:\n{caminho}\n\nNo Dash Editor: tela de CAN → abrir este "
                           "arquivo → enviar para a dash.")

    def gravar_ini(self) -> None:
        pedidos, erros = self.canais_com_nome()
        if erros or not pedidos:
            return
        caminho, _ = QFileDialog.getOpenFileName(self, "Projeto da dash", self._pasta_dash(),
                                                 "Projeto do Dash Editor (*.INI *.ini)")
        if not caminho:
            return
        try:
            texto = Path(caminho).read_bytes().decode("utf-8")
            existentes = PT.ler_canais_configuraveis(texto)
            slots, erros = PT.alocar_canais_configuraveis(existentes, pedidos)
            if erros:
                raise ValueError("\n".join(erros))
            novo = PT.escrever_canais_configuraveis(texto, slots)
        except Exception as ex:
            QMessageBox.critical(self, "Não deu para gravar", f"{caminho}:\n{ex}")
            return
        linhas = []
        for k, c in sorted(slots.items()):
            antigo = existentes[k]
            troca = (f"  (substitui \"{antigo.nome}\")" if antigo is not None and antigo.habilitado else "")
            linhas.append(f"Canal configurável {k + 1} → \"{c.nome}\" lendo o PID {c.pid_origem}; "
                          f"na tela da dash escolha o PID {PT.PID_CFG_BASE + k}{troca}")
        if not self._confirmar_ini(caminho, linhas):
            return
        Path(caminho + ".bak").write_bytes(Path(caminho).read_bytes())
        Path(caminho).write_bytes(novo.encode("utf-8"))
        QMessageBox.information(self, "Projeto atualizado",
                                f"Gravado em {caminho}\nBackup: {Path(caminho).name}.bak\n\nAbra o projeto no "
                                "Dash Editor, confira em Canais Configuráveis e envie para a dash.")

    def _confirmar_ini(self, caminho: str, linhas: list[str]) -> bool:
        return QMessageBox.question(
            self, "Gravar nomes no projeto",
            f"{Path(caminho).name}:\n\n" + "\n".join(linhas) + "\n\nOs outros canais e o resto do projeto "
            "ficam como estão. Continuar?") == QMessageBox.Yes


def _decodificar_slot(fonte: int, bruto: int, cfg: P.Config) -> str:
    """Texto legível dos 16 bits de um slot, como o receptor deve interpretar."""
    com_sinal = bruto - 0x10000 if bruto & 0x8000 else bruto
    if fonte == P.FONTE_VAZIO:
        return "vazio"
    if fonte == P.FONTE_TERMOPAR:
        if com_sinal == 666:
            return "Termopar: erro"
        return f"Termopar {com_sinal * 0.25:.2f} °C"
    nome = f"In {fonte + 1}"
    conv = cfg.conversao[fonte]
    if P.eh_pulso(conv):
        return f"{nome}: {bruto / 10:.1f} Hz"
    if conv in P._TABELAS_NTC or P.conv_eh_tabela(conv):
        if com_sinal == P.NTC_ABERTO:
            return f"{nome}: ABERTO"
        if com_sinal == P.NTC_CURTO:
            return f"{nome}: CURTO"
        return f"{nome}: {com_sinal / 10:.1f} °C"
    return f"{nome}: {bruto} ADC"


# ===========================================================================
# JANELA PRINCIPAL
# ===========================================================================
class JanelaPrincipal(QMainWindow):
    def __init__(self, simulador: bool = False):
        super().__init__()
        self.setWindowTitle("Configurador · Módulo Expansor de Sensores")
        self.resize(1360, 860)
        self.setMinimumSize(1100, 700)

        self.modo_simulador = simulador
        self.conf: Configurador | None = None
        self.leitor: LeitorAoVivo | None = None
        self.cfg_da_placa: P.Config | None = None
        self.hist = Historico()
        self._amostras_taxa: deque = deque()
        self._carregando = False

        raiz = QWidget()
        self.setCentralWidget(raiz)
        h = QHBoxLayout(raiz)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(0)
        h.addWidget(self._montar_lateral())

        direita = QVBoxLayout()
        direita.setContentsMargins(0, 0, 0, 0)
        direita.setSpacing(0)
        self.paginas = QStackedWidget()
        self.pagina_painel = PaginaPainel()
        self.pagina_graficos = PaginaGraficos()
        self.pagina_entradas = PaginaEntradas(self._ao_editar)
        self.pagina_can = PaginaCAN(self._ao_editar)
        self.pagina_tabelas = PaginaTabelas(self.gravar_tabela, self.apagar_tabela)
        self.pagina_protune = PaginaProTune(self.config_do_formulario)
        self.tabelas_placa: dict = {}
        # [2.4.3] Tabelas vindas de um .json aberto: são gravadas junto com "Gravar na placa"
        # (serve para restaurar tudo depois de regravar o firmware). slot -> TabelaPersonalizada
        self.tabelas_arquivo: dict[int, TB.TabelaPersonalizada] = {}
        for pg in (self.pagina_painel, self.pagina_graficos, self.pagina_entradas, self.pagina_can,
                   self.pagina_tabelas, self.pagina_protune):
            self.paginas.addWidget(rolavel(pg))
        direita.addWidget(self.paginas, 1)
        direita.addWidget(self._montar_barra_acoes())
        h.addLayout(direita, 1)

        self.nav.idClicked.connect(self.paginas.setCurrentIndex)
        self.nav.idClicked.connect(lambda i: self.pagina_protune.atualizar() if i == 5 else None)

        # O texto do spinbox mora num QLineEdit interno que ignora o padding do tema;
        # sem esta margem ele fica colado na borda esquerda.
        for sp in self.findChildren(QSpinBox):
            sp.lineEdit().setTextMargins(6, 0, 0, 0)

        self._preencher(P.Config.padrao())
        self._atualizar_estado()
        self.procurar_probes()

    # ------------------------------------------------------------- montagem
    def _montar_lateral(self) -> QFrame:
        lat = QFrame()                  # QFrame pinta o fundo definido no tema
        lat.setObjectName("Lateral")
        lat.setFixedWidth(270)
        v = QVBoxLayout(lat)
        v.setContentsMargins(18, 22, 18, 18)
        v.setSpacing(10)

        marca = QHBoxLayout()
        icone = QLabel()
        icone.setPixmap(T.icone_app().pixmap(38, 38))
        marca.addWidget(icone)
        textos = QVBoxLayout()
        textos.setSpacing(0)
        nome = QLabel("SENSOR MODULE")
        f = QFont(T.FONTE_UI, 11)
        f.setBold(True)
        f.setLetterSpacing(QFont.AbsoluteSpacing, 1.5)
        nome.setFont(f)
        textos.addWidget(nome)
        textos.addWidget(T.rotulo("Configurador", T.TEXTO_2, 9))
        marca.addLayout(textos)
        marca.addStretch(1)
        v.addLayout(marca)
        v.addSpacing(10)

        # --- Conexão
        cc = QFrame()
        cc.setObjectName("CartaoConexao")
        lc = QVBoxLayout(cc)
        lc.setContentsMargins(14, 12, 14, 14)
        lc.setSpacing(8)
        lc.addWidget(T.titulo_secao("Conexão"))
        est = QHBoxLayout()
        self.ponto_estado = ponto(T.TEXTO_3, 9)
        self.lbl_estado = T.rotulo("Desconectado", T.TEXTO_2, 10)
        est.addWidget(self.ponto_estado)
        est.addWidget(self.lbl_estado, 1)
        lc.addLayout(est)
        self.cmb_probe = QComboBox()
        lc.addWidget(self.cmb_probe)
        bts = QHBoxLayout()
        self.btn_procurar = QPushButton("Procurar")
        self.btn_procurar.setObjectName("Discreto")
        self.btn_conectar = QPushButton("Conectar")
        self.btn_conectar.setObjectName("Primario")
        bts.addWidget(self.btn_procurar)
        bts.addWidget(self.btn_conectar, 1)
        lc.addLayout(bts)
        v.addWidget(cc)
        v.addSpacing(8)

        # --- Navegação
        v.addWidget(T.titulo_secao("Monitorar"))
        self.nav = QButtonGroup(self)
        self.btns_nav: list[QPushButton] = []

        def nav(texto: str, idx: int) -> None:
            b = QPushButton(texto)
            b.setObjectName("Nav")
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            self.nav.addButton(b, idx)
            self.btns_nav.append(b)
            v.addWidget(b)

        nav("Painel ao vivo", 0)
        nav("Gráficos", 1)
        v.addSpacing(6)
        v.addWidget(T.titulo_secao("Configurar"))
        nav("Entradas", 2)
        nav("Barramento CAN", 3)
        nav("Tabelas", 4)
        nav("ProTune", 5)
        self.btns_nav[0].setChecked(True)
        v.addSpacing(6)

        v.addWidget(T.titulo_secao("Arquivo"))
        self.btn_abrir = QPushButton("Abrir configuração…")
        self.btn_salvar = QPushButton("Salvar configuração…")
        self.btn_padrao_form = QPushButton("Valores de fábrica")
        for b, dica in [
            (self.btn_abrir, "Carrega um arquivo .json no formulário (não grava na placa)."),
            (self.btn_salvar, "Salva o formulário em .json, para backup ou para usar em outra placa."),
            (self.btn_padrao_form, "Coloca os valores de fábrica no formulário (não grava na placa)."),
        ]:
            b.setObjectName("Discreto")
            b.setToolTip(dica)
            b.setStyleSheet("text-align:left; padding-left:14px;")
            v.addWidget(b)
        v.addStretch(1)
        v.addWidget(T.rotulo(f"App {__version__}", T.TEXTO_3, 8))

        self.btn_procurar.clicked.connect(self.procurar_probes)
        self.btn_conectar.clicked.connect(self.alternar_conexao)
        self.btn_abrir.clicked.connect(self.abrir_arquivo)
        self.btn_salvar.clicked.connect(self.salvar_arquivo)
        self.btn_padrao_form.clicked.connect(lambda: self._preencher(P.Config.padrao()))
        return lat

    def _montar_barra_acoes(self) -> QWidget:
        barra = QFrame()
        barra.setObjectName("BarraAcoes")
        h = QHBoxLayout(barra)
        h.setContentsMargins(28, 12, 28, 12)
        h.setSpacing(10)
        self.lbl_verificacao = QLabel()
        self.lbl_verificacao.setTextFormat(Qt.RichText)
        self.lbl_verificacao.setWordWrap(True)
        self.lbl_verificacao.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        h.addWidget(self.lbl_verificacao, 1)

        self.btn_ler = QPushButton("Ler da placa")
        self.btn_ler.setObjectName("Discreto")
        self.btn_ler.setToolTip("Descarta o que foi editado e mostra a configuração que está na placa.")
        self.btn_restaurar = QPushButton("Restaurar padrão")
        self.btn_restaurar.setObjectName("Perigo")
        self.btn_restaurar.setToolTip("Apaga a configuração gravada; a placa volta aos valores de fábrica.")
        self.btn_gravar = QPushButton("Gravar na placa")
        self.btn_gravar.setObjectName("Primario")
        self.btn_gravar.setToolTip("Envia a configuração. A placa reinicia sozinha em menos de 1 segundo.")
        for b in (self.btn_ler, self.btn_restaurar, self.btn_gravar):
            h.addWidget(b)

        self.btn_ler.clicked.connect(self.ler_da_placa)
        self.btn_restaurar.clicked.connect(self.restaurar_padrao)
        self.btn_gravar.clicked.connect(self.gravar_na_placa)
        return barra

    # ------------------------------------------------------------ formulário
    def _preencher(self, cfg: P.Config) -> None:
        self._carregando = True
        try:
            self.pagina_entradas.preencher(cfg)
            self.pagina_can.preencher(cfg)
        finally:
            self._carregando = False
        self._ao_editar()

    def config_do_formulario(self) -> tuple[P.Config, list[str]]:
        cfg = P.Config.padrao()
        erros: list[str] = []
        self.pagina_entradas.aplicar(cfg)
        self.pagina_can.aplicar(cfg, erros)
        if not erros:
            erros = cfg.erros()
        return cfg, erros

    def _ao_editar(self, *_args) -> None:
        if self._carregando:
            return
        cfg, erros = self.config_do_formulario()
        avisos = [] if erros else cfg.avisos()
        partes = [f"<span style='color:{T.ERRO}'>×&nbsp; {e}</span>" for e in erros]
        partes += [f"<span style='color:{T.AVISO}'>▲&nbsp; {a}</span>" for a in avisos]
        tabelas_pend = self.tabelas_pendentes() if self.conf else {}
        pendente = self.cfg_da_placa is not None and not erros and (cfg != self.cfg_da_placa or bool(tabelas_pend))
        if self.cfg_da_placa is not None and not erros and not pendente:
            partes.insert(0, f"<span style='color:{T.OK}'>✓&nbsp; Formulário igual à configuração da placa.</span>")
        elif pendente:
            extra = (f" ({len(tabelas_pend)} tabela(s) do arquivo vão junto)" if tabelas_pend else "")
            partes.insert(0, f"<b style='color:{T.ACENTO}'>●&nbsp; Alterações ainda não gravadas na placa{extra}.</b>")
        elif not erros and not avisos:
            partes.append(f"<span style='color:{T.OK}'>✓&nbsp; Configuração válida.</span>")
        self.lbl_verificacao.setText("<br>".join(partes))
        self.pagina_entradas.definir_contexto(cfg, self.cfg_da_placa)
        self.btn_gravar.setEnabled(self.conf is not None and not erros)

        # Pontinho ao lado das páginas de configuração quando há algo para gravar
        for b, nome in ((self.btns_nav[2], "Entradas"), (self.btns_nav[3], "Barramento CAN")):
            b.setText(f"{nome}   ●" if pendente else nome)

    # -------------------------------------------------------------- conexão
    def procurar_probes(self) -> None:
        self.cmb_probe.clear()
        if self.modo_simulador:
            self.cmb_probe.addItem("Placa simulada", "simulador")
            return
        try:
            probes = listar_stlinks()
        except Exception as ex:
            self._erro("Não foi possível procurar o ST-Link", str(ex))
            probes = []
        for p in probes:
            self.cmb_probe.addItem(p.descricao, p.id_unico)
        if not probes:
            self.cmb_probe.addItem("Nenhum ST-Link encontrado", None)
        self._atualizar_estado()

    def alternar_conexao(self) -> None:
        if self.conf:
            self.desconectar()
        else:
            self.conectar()

    def conectar(self) -> None:
        id_unico = self.cmb_probe.currentData()
        if id_unico is None:
            self._erro("Nenhum ST-Link selecionado",
                       "Ligue o ST-Link na USB e clique em \"Procurar\".\n\n"
                       "Se ele não aparecer, instale o driver do ST-Link (STSW-LINK009).")
            return
        placa = None
        with CursorEspera():
            try:
                placa = PlacaSimulada() if id_unico == "simulador" else PlacaSTLink(id_unico)
                conf = Configurador(placa)
                vivo = conf.ler_ao_vivo()
            except (ErroConexao, P.ErroProtocolo) as ex:
                if placa is not None:
                    try:
                        placa.desconectar()
                    except Exception:
                        pass
                self._erro("Não foi possível conectar", str(ex))
                return
        self.conf = conf
        self.hist.limpar()
        self._amostras_taxa.clear()
        self._versao_fw = vivo.versao_firmware
        self._carregar_tabelas()           # antes do formulário: as conversões usam as tabelas
        self._receber_config_da_placa(vivo)
        self._atualizar_estado(vivo)

        self.leitor = LeitorAoVivo(conf)
        self.leitor.leitura.connect(self._ao_receber)
        self.leitor.falha.connect(self._perdeu_conexao)
        self.leitor.start()

    def _parar_leitor(self) -> None:
        if self.leitor:
            self.leitor.requestInterruption()
            self.leitor.wait(2000)
            self.leitor = None

    def desconectar(self) -> None:
        self._parar_leitor()
        if self.conf:
            try:
                self.conf.desconectar()
            except Exception:
                pass
        self.conf = None
        self.cfg_da_placa = None
        self.pagina_painel.limpar()
        self.pagina_painel.definir_config(None)
        self.pagina_graficos.definir_config(None)
        self.pagina_graficos.limpar()
        self.pagina_entradas.atualizar_ao_vivo(None)
        self.pagina_can.atualizar_previa(None, None)
        self.tabelas_placa = {}
        self._registrar_tabelas()
        self.pagina_tabelas.pendentes = set(self.tabelas_arquivo)
        self.pagina_tabelas.definir(dict(self.tabelas_arquivo) or None, {}, False,
                                    "Conecte uma placa (firmware 2.3 ou mais novo) para ver e gravar tabelas."
                                    + (" As marcadas \"do arquivo\" vêm do .json aberto." if self.tabelas_arquivo
                                       else ""))
        self._atualizar_estado()

    def _perdeu_conexao(self, mensagem: str) -> None:
        self.desconectar()
        self._erro("A conexão com a placa caiu",
                   f"{mensagem}\n\nConfira o cabo e a alimentação da placa e conecte de novo.")

    def _ao_receber(self, vivo: P.AoVivo, t: float | None = None, espelho=None) -> None:
        """Chamado a cada leitura (thread principal, via sinal)."""
        if not self.conf:
            return
        self.pagina_can.atualizar_previa(espelho, self.cfg_da_placa)
        t = time.monotonic() if t is None else t
        self.hist.adicionar(t, vivo, self.cfg_da_placa.conversao if self.cfg_da_placa else None)
        self.pagina_painel.atualizar(vivo, self.hist, t, self._calcular_taxas(t, vivo))
        self.pagina_graficos.atualizar(self.hist, t)
        self.pagina_entradas.atualizar_ao_vivo(vivo)
        self._atualizar_estado(vivo)

    def _calcular_taxas(self, t: float, vivo: P.AoVivo) -> dict | None:
        """Taxas por segundo, medidas numa janela de ~2 s para não ficarem pulando."""
        amostras = self._amostras_taxa
        if amostras and vivo.contador_blocos < amostras[-1][1]:
            amostras.clear()          # a placa reiniciou: contadores voltaram a zero
        amostras.append((t, vivo.contador_blocos, vivo.can_enviados, vivo.can_descartados))
        while len(amostras) > 2 and t - amostras[0][0] > 2.0:
            amostras.popleft()
        t0, b0, e0, d0 = amostras[0]
        dt = t - t0
        if dt < 0.5:
            return None
        return {"blocos": (vivo.contador_blocos - b0) / dt,
                "enviados": (vivo.can_enviados - e0) / dt,
                "descartados": (vivo.can_descartados - d0) / dt}

    # ------------------------------------------------------------ tabelas
    def _carregar_tabelas(self) -> None:
        """Lê as 8 tabelas da placa e as registra (conversões, nomes, prévia)."""
        if not self.conf or getattr(self, "_versao_fw", 0) < P.FW_COM_TABELAS:
            self.tabelas_placa = {}
            P.definir_tabelas_da_placa({})
            self.pagina_entradas.atualizar_conversoes()
            self.pagina_tabelas.definir(None, {}, False,
                                        "Esta placa está com firmware anterior ao 2.3: atualize para usar "
                                        "tabelas personalizadas.")
            return
        try:
            with CursorEspera():
                self.tabelas_placa = self.conf.ler_tabelas()
        except (ErroConexao, P.ErroProtocolo) as ex:
            self._erro("Não foi possível ler as tabelas", str(ex))
            self.tabelas_placa = {}
        self._registrar_tabelas()
        self._atualizar_tabelas_em_uso()
        if self.cfg_da_placa:
            self.pagina_painel.definir_config(self.cfg_da_placa)
            self.pagina_graficos.definir_config(self.cfg_da_placa)

    def _atualizar_tabelas_em_uso(self) -> None:
        em_uso: dict[int, list[int]] = {}
        if self.cfg_da_placa:
            for i, c in enumerate(self.cfg_da_placa.conversao):
                if P.conv_eh_tabela(c):
                    em_uso.setdefault(c - P.CONV_TABELA_BASE, []).append(i)
                elif c == P.CONV_NTC_MTE4053:
                    em_uso.setdefault(SLOT_FIXA_MTE4053, []).append(i)
        pend = self.tabelas_pendentes()
        self.pagina_tabelas.pendentes = set(pend)
        # As do arquivo aparecem por cima, para dar para conferir antes de gravar.
        self.pagina_tabelas.definir({**self.tabelas_placa, **pend}, em_uso, self.conf is not None)

    def tabelas_pendentes(self) -> dict[int, "TB.TabelaPersonalizada"]:
        """Tabelas do .json aberto que ainda não estão iguais na placa."""
        r = {}
        for s, t in self.tabelas_arquivo.items():
            na_placa = self.tabelas_placa.get(s)
            if not (isinstance(na_placa, TB.TabelaPersonalizada) and na_placa.para_bytes() == t.para_bytes()):
                r[s] = t
        return r

    def _registrar_tabelas(self) -> None:
        """Nomes das tabelas nas conversões: as da placa, com as do arquivo por cima."""
        todas = {s: t for s, t in self.tabelas_placa.items() if isinstance(t, TB.TabelaPersonalizada)}
        todas.update(self.tabelas_arquivo)
        P.definir_tabelas_da_placa({s: t.para_registro() for s, t in todas.items()})
        self.pagina_entradas.atualizar_conversoes()

    def gravar_tabela(self, slot: int, tabela: "TB.TabelaPersonalizada") -> None:
        if not self.conf:
            return
        erros = tabela.erros()
        if erros:
            self._erro("Tabela inválida", "\n".join(erros))
            return
        existe = isinstance(self.tabelas_placa.get(slot), TB.TabelaPersonalizada)
        if not self._confirmar("Gravar tabela?",
                               f"A tabela \"{tabela.nome}\" ({len(tabela.pontos)} pontos) será gravada no "
                               f"slot {slot + 1}" + (" e vai SUBSTITUIR a que está lá." if existe else ".")
                               + "\n\nA placa continua funcionando; entradas que usam este slot passam a "
                                 "usar a tabela nova na hora."):
            return
        if self._executar("Não foi possível gravar a tabela", lambda: self.conf.gravar_tabela(slot, tabela)) is None \
                and not self._ultima_ok:
            return
        self._carregar_tabelas()
        QMessageBox.information(self, "Pronto", f"Tabela gravada no slot {slot + 1} e conferida.")

    def apagar_tabela(self, slot: int) -> None:
        if not self.conf:
            return
        usando = [i + 1 for i, c in enumerate(self.cfg_da_placa.conversao if self.cfg_da_placa else [])
                  if c == P.CONV_TABELA_BASE + slot]
        if usando:
            self._erro("Tabela em uso",
                       "Esta tabela está sendo usada por: " + ", ".join(f"Input {i}" for i in usando)
                       + ".\n\nEm Entradas, troque a conversão dessas entradas e grave a configuração antes "
                         "de apagar a tabela.")
            return
        if not self._confirmar("Apagar tabela?", f"A tabela do slot {slot + 1} será apagada da placa. "
                                                 "Isso não pode ser desfeito (salve antes, se quiser)."):
            return
        if self._executar("Não foi possível apagar a tabela", lambda: self.conf.apagar_tabela(slot)) is None \
                and not self._ultima_ok:
            return
        self._carregar_tabelas()

    def _receber_config_da_placa(self, vivo: P.AoVivo) -> None:
        if vivo.cfg_ativa is None:
            self.cfg_da_placa = None
            self._erro("Configuração ilegível",
                       f"Não consegui interpretar a configuração da placa: {vivo.cfg_ativa_erro}")
            return
        self.cfg_da_placa = vivo.cfg_ativa
        if hasattr(self, "pagina_tabelas"):
            self._atualizar_tabelas_em_uso()
        self.pagina_painel.definir_config(vivo.cfg_ativa)
        self.pagina_graficos.definir_config(vivo.cfg_ativa)
        self._preencher(vivo.cfg_ativa.copia())

    def _atualizar_estado(self, vivo: P.AoVivo | None = None) -> None:
        conectado = self.conf is not None
        self.btn_conectar.setText("Desconectar" if conectado else "Conectar")
        self.btn_conectar.setObjectName("Discreto" if conectado else "Primario")
        self.btn_conectar.style().unpolish(self.btn_conectar)
        self.btn_conectar.style().polish(self.btn_conectar)
        self.cmb_probe.setEnabled(not conectado)
        self.btn_procurar.setEnabled(not conectado and not self.modo_simulador)
        self.btn_ler.setEnabled(conectado)
        self.btn_restaurar.setEnabled(conectado)
        if conectado:
            txt = "Conectado"
            if vivo:
                txt += f" · firmware {vivo.versao_firmware_texto}"
            self.lbl_estado.setText(txt)
            self.lbl_estado.setStyleSheet(f"color:{T.OK}; font-weight:600; background:transparent;")
            self.ponto_estado.setStyleSheet(f"background:{T.OK}; border-radius:4px;")
        else:
            self.lbl_estado.setText("Desconectado")
            self.lbl_estado.setStyleSheet(f"color:{T.TEXTO_2}; background:transparent;")
            self.ponto_estado.setStyleSheet(f"background:{T.TEXTO_3}; border-radius:4px;")
        if vivo is None:
            self._ao_editar()

    # --------------------------------------------------------------- ações
    def _executar(self, titulo: str, operacao):
        """Roda uma operação na placa e mostra erros de forma amigável.
        A thread de leitura espera sozinha (trava do Configurador)."""
        self._ultima_ok = False
        try:
            with CursorEspera():
                r = operacao()
            self._ultima_ok = True
            return r
        except (ErroConexao, P.ErroProtocolo, ValueError) as ex:
            self._erro(titulo, str(ex))
            return None

    def ler_da_placa(self) -> None:
        if not self.conf:
            return
        cfg_form, _ = self.config_do_formulario()
        if self.cfg_da_placa is not None and cfg_form != self.cfg_da_placa:
            if not self._confirmar("Descartar alterações?",
                                   "O formulário tem alterações não gravadas. Ler da placa vai descartá-las."):
                return
        vivo = self._executar("Erro ao ler a placa", self.conf.ler_ao_vivo)
        if vivo:
            self._receber_config_da_placa(vivo)

    def gravar_na_placa(self) -> None:
        if not self.conf:
            return
        cfg, erros = self.config_do_formulario()
        if erros:
            self._erro("Configuração inválida", "\n".join(erros))
            return
        msg = "A configuração será gravada e a placa vai reiniciar (leva menos de 1 segundo)."
        avisos = cfg.avisos()
        if avisos:
            msg += "\n\nAtenção:\n• " + "\n• ".join(avisos)
        if self.cfg_da_placa and cfg.can_bitrate_kbps != self.cfg_da_placa.can_bitrate_kbps:
            msg += (f"\n\nA velocidade do CAN vai mudar de {self.cfg_da_placa.can_bitrate_kbps} "
                    f"para {cfg.can_bitrate_kbps} kbit/s. Ela precisa ser igual à da ECU/datalogger.")
        pendentes = self.tabelas_pendentes()
        if pendentes and getattr(self, "_versao_fw", 0) < P.FW_COM_TABELAS:
            self._erro("Firmware antigo", "O arquivo aberto tem tabelas personalizadas, mas esta placa está "
                                          "com firmware anterior ao 2.3. Atualize o firmware antes.")
            return
        if pendentes:
            msg += "\n\nTabelas do arquivo que também serão gravadas:\n• " + "\n• ".join(
                f"Slot {s + 1}: {t.nome}" + (" (substitui a que está lá)"
                                            if isinstance(self.tabelas_placa.get(s), TB.TabelaPersonalizada) else "")
                for s, t in sorted(pendentes.items()))
        if not self._confirmar("Gravar na placa?", msg):
            return
        # Tabelas primeiro: não reiniciam a placa e a config nova já pode usá-las.
        for s, t in sorted(pendentes.items()):
            self._executar(f"Não foi possível gravar a tabela do slot {s + 1}",
                           lambda s=s, t=t: self.conf.gravar_tabela(s, t))
            if not self._ultima_ok:
                self._carregar_tabelas()
                return
        if pendentes:
            self._carregar_tabelas()
        vivo = self._executar("Não foi possível gravar", lambda: self.conf.gravar_config(cfg))
        if vivo:
            self._receber_config_da_placa(vivo)
            extra = f"\n{len(pendentes)} tabela(s) do arquivo gravada(s) e conferida(s)." if pendentes else ""
            QMessageBox.information(self, "Pronto", "Configuração gravada e conferida.\n"
                                                    "A placa já está usando os valores novos." + extra)

    def restaurar_padrao(self) -> None:
        if not self.conf:
            return
        if not self._confirmar("Restaurar padrão de fábrica?",
                               "A configuração gravada na placa será apagada e ela voltará aos valores "
                               "de fábrica (IDs 0x466/0x467/0x468, 500 kbit/s...).\n\n"
                               "Dica: use \"Salvar configuração…\" antes, se quiser guardar a atual."):
            return
        vivo = self._executar("Não foi possível restaurar", self.conf.restaurar_padrao)
        if vivo:
            self._receber_config_da_placa(vivo)
            QMessageBox.information(self, "Pronto", "A placa voltou ao padrão de fábrica.")

    def abrir_arquivo(self) -> None:
        caminho, _ = QFileDialog.getOpenFileName(self, "Abrir configuração", "", "Configuração (*.json)")
        if not caminho:
            return
        try:
            dados = json.loads(Path(caminho).read_text(encoding="utf-8"))
            cfg = P.Config.de_dict(dados)
            tabelas = tabelas_de_json(dados)
        except Exception as ex:
            self._erro("Arquivo inválido", f"Não consegui ler {caminho}:\n{ex}")
            return
        self.tabelas_arquivo = tabelas
        self._registrar_tabelas()
        if self.conf:
            self._atualizar_tabelas_em_uso()
        else:
            self.pagina_tabelas.pendentes = set(tabelas)
            self.pagina_tabelas.definir(dict(tabelas) or None, {}, False,
                                        "Conecte uma placa para gravar. As marcadas \"do arquivo\" vêm do "
                                        ".json aberto.")
        self._preencher(cfg)
        self.paginas.setCurrentIndex(2)
        self.btns_nav[2].setChecked(True)

    def salvar_arquivo(self) -> None:
        cfg, erros = self.config_do_formulario()
        if erros:
            self._erro("Configuração inválida", "Corrija antes de salvar:\n" + "\n".join(erros))
            return
        caminho, _ = QFileDialog.getSaveFileName(self, "Salvar configuração", "config_sensor_module.json",
                                                 "Configuração (*.json)")
        if not caminho:
            return
        # Tabelas: as da placa (se conectada), com as do arquivo aberto que ainda não foram gravadas.
        tabelas = {s: t for s, t in self.tabelas_placa.items() if isinstance(t, TB.TabelaPersonalizada)}
        tabelas.update(self.tabelas_pendentes() if self.conf else self.tabelas_arquivo)
        dados = cfg.para_dict()
        dados["tabelas"] = tabelas_para_json(tabelas)
        Path(caminho).write_text(json.dumps(dados, indent=2, ensure_ascii=False), encoding="utf-8")
        txt = (f"\n\nInclui {len(tabelas)} tabela(s) personalizada(s). Depois de regravar o firmware, abra "
               "este arquivo e clique em Gravar na placa para restaurar tudo." if tabelas else "")
        QMessageBox.information(self, "Salvo", f"Configuração salva em:\n{caminho}{txt}")

    # ------------------------------------------------------------ diálogos
    def _erro(self, titulo: str, texto: str) -> None:
        QMessageBox.critical(self, titulo, texto)

    def _confirmar(self, titulo: str, texto: str) -> bool:
        return QMessageBox.question(self, titulo, texto) == QMessageBox.Yes

    def closeEvent(self, evento) -> None:   # noqa: N802 (nome do Qt)
        self.desconectar()
        super().closeEvent(evento)


def tabelas_para_json(tabelas: dict[int, "TB.TabelaPersonalizada"]) -> list[dict]:
    """[2.4.3] Tabelas personalizadas no .json de configuração (slot 1..8, como na tela)."""
    return [{"slot": s + 1, "nome": t.nome, "pontos_c_ohm": [[tc, r] for tc, r in t.pontos]}
            for s, t in sorted(tabelas.items())]


def tabelas_de_json(dados: dict) -> dict[int, "TB.TabelaPersonalizada"]:
    """Lê a lista "tabelas" do .json. Arquivos antigos (sem a chave) dão {}."""
    r: dict[int, TB.TabelaPersonalizada] = {}
    for item in dados.get("tabelas", []):
        s = int(item["slot"]) - 1
        if not 0 <= s < P.NUM_TABELAS or s in r:
            raise ValueError(f"slot de tabela inválido ou repetido: {item.get('slot')}")
        t = TB.TabelaPersonalizada(str(item["nome"]), [(float(a), float(b)) for a, b in item["pontos_c_ohm"]])
        erros = t.erros()
        if erros:
            raise ValueError(f"tabela do slot {s + 1} (\"{t.nome}\"): " + " ".join(erros))
        r[s] = t
    return r


class CursorEspera:
    """Mostra a ampulheta enquanto uma operação demorada roda."""

    def __enter__(self):
        QGuiApplication.setOverrideCursor(Qt.WaitCursor)
        QApplication.processEvents()

    def __exit__(self, *exc):
        QGuiApplication.restoreOverrideCursor()
        return False
