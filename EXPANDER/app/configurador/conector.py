"""
conector.py — desenho da face frontal do conector DT13-12PA (TE Connectivity / Deutsch).

ORIENTAÇÃO (conferida no desenho oficial da TE, "DT13-12PX-B016", folha 1, vista
frontal = lado do encaixe, olhando para dentro do conector da placa):

        ┌── HX-Y ──┐
        │  6  │  7 │
        │  5  │  8 │
        │  4  │  9 │
        │  3  │ 10 │
        │  2  │ 11 │
        │  1  │ 12 │
        └─── A ────┘

Numeração "em U": 1→6 subindo pela coluna da esquerda, 7→12 descendo pela direita.
O chicote (plugue DT06-12SA) visto de frente é o ESPELHO disto.

PINOUT DA PLACA (relatório de desenvolvimento, "Conector físico"):
  1-4 NTC 1-4 · 5 Sensor 5 · 6 Sensor 6 · 7 Sensor 10 · 8 Sensor 9 · 9 Sensor 8 ·
  10 Sensor 7 · 11 VCC · 12 GND
"Sensor N"/"NTC N" é a rede SENSORN do esquemático = Input N do firmware.
"""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (
    QBrush, QColor, QFont, QFontMetrics, QLinearGradient, QPainter, QPainterPath, QPen,
    QRadialGradient,
)
from PySide6.QtWidgets import QSizePolicy, QWidget

from . import protocolo as P
from . import tema as T

# pino -> índice da entrada (0..9), ou "vcc"/"gnd"
PINOS: dict[int, int | str] = {
    1: 0, 2: 1, 3: 2, 4: 3, 5: 4, 6: 5,
    7: 9, 8: 8, 9: 7, 10: 6,
    11: "vcc", 12: "gnd",
}
PINO_DA_ENTRADA = {v: k for k, v in PINOS.items() if isinstance(v, int)}

COR_VCC = "#ff5d5d"
COR_GND = "#6b7787"
COR_VEDACAO = "#e0582f"        # anel de vedação (VMQ vermelho-alaranjado)


def posicao_do_pino(pino: int) -> tuple[int, int]:
    """(coluna, linha) na vista frontal. coluna 0 = esquerda; linha 0 = em cima."""
    if pino <= 6:
        return 0, 6 - pino          # 6 em cima ... 1 embaixo
    return 1, pino - 7              # 7 em cima ... 12 embaixo


@dataclass
class InfoPino:
    """O que a etiqueta de um pino de entrada mostra."""
    valor: str = "—"          # ex.: "77.4 °C", "2440", "ABERTO"
    detalhe: str = ""         # ex.: "NTC · MTE-4053"
    alerta: bool = False      # valor em vermelho (sensor aberto/curto)
    pendente: bool = False    # configuração no formulário difere da placa


class FaceConector(QWidget):
    """Face frontal do DT13-12PA, com etiquetas e seleção de pino por clique."""

    entrada_clicada = Signal(int)          # índice 0..9
    LARG_ETIQ = 172                        # largura de cada etiqueta (px)
    ALT_ETIQ = 44                          # altura de cada etiqueta (px)
    FOLGA = 34                             # espaço entre o flange e as etiquetas

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setMinimumSize(560, 420)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.selecionada: int | None = 0
        self.info: list[InfoPino] = [InfoPino() for _ in range(P.NUM_ENTRADAS)]
        self._hover: int | None = None
        self._alvos: list[tuple[QRectF, int]] = []      # áreas clicáveis -> entrada

        self._f_num = QFont(T.FONTE_UI, 8)
        self._f_num.setBold(True)
        self._f_nome = QFont(T.FONTE_UI, 8)
        self._f_nome.setBold(True)
        self._f_nome.setLetterSpacing(QFont.AbsoluteSpacing, 1.2)
        self._f_valor = QFont()
        self._f_valor.setFamilies([s.strip() for s in T.FONTE_NUM.split(",")])
        self._f_valor.setPointSize(11)
        self._f_valor.setBold(True)
        self._f_det = QFont(T.FONTE_UI, 8)

    # ----------------------------------------------------------------- dados
    def definir_info(self, info: list[InfoPino]) -> None:
        self.info = info
        self.update()

    def selecionar(self, entrada: int | None) -> None:
        self.selecionada = entrada
        self.update()

    # ----------------------------------------------------------------- mouse
    def _alvo_em(self, pos: QPointF) -> int | None:
        for r, entrada in self._alvos:
            if r.contains(pos):
                return entrada
        return None

    def mouseMoveEvent(self, ev) -> None:      # noqa: N802
        alvo = self._alvo_em(ev.position())
        if alvo != self._hover:
            self._hover = alvo
            self.setCursor(Qt.PointingHandCursor if alvo is not None else Qt.ArrowCursor)
            self.update()

    def leaveEvent(self, ev) -> None:          # noqa: N802
        self._hover = None
        self.update()

    def mousePressEvent(self, ev) -> None:     # noqa: N802
        alvo = self._alvo_em(ev.position())
        if alvo is not None:
            self.selecionar(alvo)
            self.entrada_clicada.emit(alvo)

    # --------------------------------------------------------------- desenho
    def paintEvent(self, ev) -> None:          # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        self._alvos = []

        # Proporções tiradas do desenho da TE (flange 1,388" x 2,331"). O tamanho se
        # ajusta ao espaço, reservando as colunas de etiquetas dos dois lados.
        H = min(self.height() - 24, (self.width() - 2 * (self.LARG_ETIQ + self.FOLGA)) / 0.595, 600)
        H = max(H, 260)
        W = H * 0.595
        cx, cy = self.width() / 2, self.height() / 2
        u = H / 100.0                                  # "unidade" de desenho

        self._desenhar_flange(p, cx, cy, W, H, u)
        centros = self._desenhar_cavidades(p, cx, cy, u)
        self._desenhar_etiquetas(p, centros, cx, W, u)
        p.end()

    def _desenhar_flange(self, p: QPainter, cx, cy, W, H, u) -> None:
        # Flange com cantos chanfrados
        c = 11 * u
        x0, y0, x1, y1 = cx - W / 2, cy - H / 2, cx + W / 2, cy + H / 2
        flange = QPainterPath()
        flange.moveTo(x0 + c, y0)
        for x, y in [(x1 - c, y0), (x1, y0 + c), (x1, y1 - c), (x1 - c, y1), (x0 + c, y1), (x0, y1 - c), (x0, y0 + c)]:
            flange.lineTo(x, y)
        flange.closeSubpath()
        g = QLinearGradient(x0, y0, x1, y1)
        g.setColorAt(0, QColor("#232c38"))
        g.setColorAt(1, QColor("#151b23"))
        p.setPen(QPen(QColor("#323e4e"), 1.2))
        p.setBrush(QBrush(g))
        p.drawPath(flange)

        # Furos de fixação (#6-19) em cima e embaixo
        for dy in (-41.5 * u, 41.5 * u):
            p.setPen(QPen(QColor("#3a4757"), 1))
            p.setBrush(QColor("#0b0f14"))
            p.drawEllipse(QPointF(cx, cy + dy), 3.4 * u, 3.4 * u)
            p.setBrush(QColor("#1a222c"))
            p.drawEllipse(QPointF(cx, cy + dy), 1.7 * u, 1.7 * u)

        # Corpo do housing
        corpo = QRectF(cx - 23 * u, cy - 33 * u, 46 * u, 66 * u)
        p.setPen(QPen(QColor("#2d3846"), 1))
        p.setBrush(QColor("#1b232d"))
        p.drawRoundedRect(corpo, 9 * u, 9 * u)

        # Anel de vedação (laranja)
        anel = QRectF(cx - 20 * u, cy - 30 * u, 40 * u, 60 * u)
        p.setPen(QPen(QColor(COR_VEDACAO), 1.6 * u))
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(anel, 7.5 * u, 7.5 * u)

        # Chaves: HX-Y em cima, A embaixo
        for texto, y in (("HX-Y", cy - 30 * u), ("A", cy + 30 * u)):
            tab = QRectF(cx - 6 * u, y - 2.6 * u, 12 * u, 5.2 * u)
            p.setPen(QPen(QColor("#3a4757"), 1))
            p.setBrush(QColor("#11171e"))
            p.drawRoundedRect(tab, 1.2 * u, 1.2 * u)
            p.setPen(QColor(T.TEXTO_2))
            f = QFont(T.FONTE_UI)
            f.setPixelSize(max(9, int(3.4 * u)))
            f.setBold(True)
            p.setFont(f)
            p.drawText(tab, Qt.AlignCenter, texto)

    def _desenhar_cavidades(self, p: QPainter, cx, cy, u) -> dict[int, QPointF]:
        # Bloco das cavidades
        bloco = QRectF(cx - 16.5 * u, cy - 26.5 * u, 33 * u, 53 * u)
        p.setPen(QPen(QColor("#2a3543"), 1))
        p.setBrush(QColor("#0d1218"))
        p.drawRoundedRect(bloco, 6 * u, 6 * u)
        p.setPen(QPen(QColor("#1f2833"), 1, Qt.DashLine))
        p.drawLine(QPointF(cx, bloco.top() + 3 * u), QPointF(cx, bloco.bottom() - 3 * u))

        centros: dict[int, QPointF] = {}
        passo = 8.4 * u
        for pino, funcao in PINOS.items():
            col, lin = posicao_do_pino(pino)
            x = cx + (-7.6 * u if col == 0 else 7.6 * u)
            y = cy + (lin - 2.5) * passo
            centro = QPointF(x, y)
            centros[pino] = centro

            if isinstance(funcao, int):
                cor = QColor(T.CORES_SENSORES[funcao])
            else:
                cor = QColor(COR_VCC if funcao == "vcc" else COR_GND)
            ativo = isinstance(funcao, int) and funcao in (self.selecionada, self._hover)

            # Célula da cavidade
            celula = QRectF(x - 6.2 * u, y - 3.6 * u, 12.4 * u, 7.2 * u)
            p.setPen(QPen(QColor("#26313e"), 1))
            p.setBrush(QColor("#141b23"))
            p.drawRoundedRect(celula, 1.8 * u, 1.8 * u)

            # Halo do pino selecionado / em foco
            if ativo:
                halo = QRadialGradient(centro, 6 * u)
                c1 = QColor(cor)
                c1.setAlpha(150 if funcao == self.selecionada else 90)
                c2 = QColor(cor)
                c2.setAlpha(0)
                halo.setColorAt(0, c1)
                halo.setColorAt(1, c2)
                p.setPen(Qt.NoPen)
                p.setBrush(halo)
                p.drawEllipse(centro, 6 * u, 6 * u)

            # Anel colorido + pino metálico
            p.setPen(QPen(cor, 0.9 * u))
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(centro, 2.6 * u, 2.6 * u)
            metal = QRadialGradient(centro - QPointF(0.6 * u, 0.6 * u), 2 * u)
            metal.setColorAt(0, QColor("#e9eef4"))
            metal.setColorAt(1, QColor("#7d8896"))
            p.setPen(Qt.NoPen)
            p.setBrush(metal)
            p.drawEllipse(centro, 1.5 * u, 1.5 * u)

            # Número moldado (à esquerda do pino, como no desenho)
            p.setPen(QColor(T.TEXTO if ativo else T.TEXTO_2))
            f = QFont(T.FONTE_UI)
            # Dois dígitos (10, 11, 12) usam fonte um pouco menor para não encostar no anel.
            f.setPixelSize(max(8, int((2.9 if pino < 10 else 2.4) * u)))
            f.setBold(True)
            p.setFont(f)
            p.drawText(QRectF(x - 6.1 * u, y - 3 * u, 2.7 * u, 6 * u), Qt.AlignRight | Qt.AlignVCenter, str(pino))

            if isinstance(funcao, int):
                self._alvos.append((QRectF(x - 4 * u, y - 4 * u, 8 * u, 8 * u), funcao))
        return centros

    def _desenhar_etiquetas(self, p: QPainter, centros: dict[int, QPointF], cx, W, u) -> None:
        """Etiquetas em duas colunas, com espaçamento próprio (não dependem do passo dos
        pinos, que é menor que a altura delas). Cada uma liga ao seu pino por uma linha
        em cotovelo, como num desenho técnico."""
        larg, alt = self.LARG_ETIQ, self.ALT_ETIQ
        esp = max(8.4 * u, alt + 10)
        cy = self.height() / 2
        for pino, funcao in PINOS.items():
            col, lin = posicao_do_pino(pino)
            c = centros[pino]
            esquerda = col == 0
            y_etiq = cy + (lin - 2.5) * esp
            x_ext = cx - W / 2 - self.FOLGA if esquerda else cx + W / 2 + self.FOLGA
            caixa = QRectF(x_ext - larg if esquerda else x_ext, y_etiq - alt / 2, larg, alt)

            if isinstance(funcao, int):
                cor = T.CORES_SENSORES[funcao]
                info = self.info[funcao]
                ativo = funcao in (self.selecionada, self._hover)
                selecionado = funcao == self.selecionada
            else:
                cor = COR_VCC if funcao == "vcc" else COR_GND
                info = InfoPino("+5 V" if funcao == "vcc" else "0 V",
                                "alimentação dos sensores" if funcao == "vcc" else "referência")
                ativo = selecionado = False

            # Linha guia em cotovelo: sai do pino na horizontal até fora do flange e
            # depois segue até a altura da etiqueta.
            sinal = -1 if esquerda else 1
            borda_pino = QPointF(c.x() + sinal * 6.2 * u, c.y())
            cotovelo = QPointF(cx + sinal * (W / 2 + self.FOLGA * 0.45), c.y())
            ponta = QPointF(caixa.right() if esquerda else caixa.left(), y_etiq)
            linha = QColor(cor)
            linha.setAlpha(255 if ativo else 110)
            p.setPen(QPen(linha, 1.6 if ativo else 1, Qt.SolidLine if ativo else Qt.DotLine))
            p.setBrush(Qt.NoBrush)
            p.drawPolyline([borda_pino, cotovelo, ponta])

            # Caixa
            fundo = QColor(T.PAINEL_2 if ativo else T.PAINEL)
            borda = QColor(cor)
            borda.setAlpha(230 if selecionado else 110 if ativo else 55)
            p.setPen(QPen(borda, 1.6 if selecionado else 1))
            p.setBrush(fundo)
            p.drawRoundedRect(caixa, 8, 8)
            faixa = QRectF(caixa.left(), caixa.top(), 4, caixa.height())
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(cor))
            p.drawRoundedRect(faixa, 2, 2)

            # Textos: "INPUT 3 · PINO 3" / valor / detalhe
            x_txt = caixa.left() + 12
            nome = (f"INPUT {funcao + 1}" if isinstance(funcao, int) else funcao.upper()) + f"  ·  PINO {pino}"
            p.setFont(self._f_nome)
            p.setPen(QColor(cor))
            p.drawText(QPointF(x_txt, caixa.top() + 15), nome)
            if info.pendente:
                p.setPen(QColor(T.ACENTO))
                p.drawText(QPointF(caixa.right() - 16, caixa.top() + 15), "●")

            p.setFont(self._f_valor)
            p.setPen(QColor(T.ERRO if info.alerta else T.TEXTO))
            p.drawText(QPointF(x_txt, caixa.top() + 35), info.valor)
            larg_valor = QFontMetrics(self._f_valor).horizontalAdvance(info.valor)
            p.setFont(self._f_det)
            p.setPen(QColor(T.TEXTO_3))
            det = QFontMetrics(self._f_det).elidedText(info.detalhe, Qt.ElideRight,
                                                       int(caixa.width() - larg_valor - 34))
            p.drawText(QPointF(x_txt + larg_valor + 10, caixa.top() + 34), det)

            if isinstance(funcao, int):
                self._alvos.append((caixa, funcao))
