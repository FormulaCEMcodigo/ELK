"""
graficos.py — histórico das leituras e gráfico em tempo real.

O gráfico é desenhado "na mão" com QPainter em vez de usar uma biblioteca de
gráficos. Motivos: fica leve (o exe não cresce), segue o tema exatamente e faz só
o que precisamos: linhas no tempo, grade, eixo e um cursor que mostra os valores
ao passar o mouse.
"""

from __future__ import annotations

import bisect
import math
from dataclasses import dataclass
from typing import Callable, Sequence

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

from . import protocolo as P
from . import tema as T


# ===========================================================================
# HISTÓRICO
# ===========================================================================
class Historico:
    """Guarda as últimas leituras (tempo, 10 entradas e termopar) em listas paralelas.

    Listas comuns em vez de deque porque o gráfico usa bisect (busca binária) para
    achar o começo da janela de tempo; deque não permite isso de forma eficiente.
    De tempos em tempos as amostras mais velhas que `duracao_s` são descartadas.
    """

    def __init__(self, duracao_s: float = 300.0):
        self.duracao_s = duracao_s
        self.limpar()

    def limpar(self) -> None:
        self.t: list[float] = []
        self.entradas: list[list[float]] = [[] for _ in range(P.NUM_ENTRADAS)]   # contagens ADC
        # °C de cada entrada com conversão NTC (NaN se a entrada não converte ou está em falha)
        self.temperaturas: list[list[float]] = [[] for _ in range(P.NUM_ENTRADAS)]
        # Hz de cada entrada de pulso (NaN nas demais). Nessas entradas, `entradas` fica
        # NaN: o firmware publica a frequência no lugar da contagem do ADC.
        self.frequencias: list[list[float]] = [[] for _ in range(P.NUM_ENTRADAS)]
        self.termopar: list[float] = []          # °C, ou NaN se não houver leitura válida

    def adicionar(self, t: float, vivo: P.AoVivo, conversao: list[int] | None = None) -> None:
        """conversao = config em uso na placa; usada para guardar também os °C."""
        conversao = conversao or [P.CONV_NENHUMA] * P.NUM_ENTRADAS
        self.t.append(t)
        for i, v in enumerate(vivo.sensores):
            pulso = P.eh_pulso(conversao[i])
            self.entradas[i].append(math.nan if pulso else float(v))
            self.frequencias[i].append(v / 10.0 if pulso else math.nan)
            temp = None if pulso else P.temperatura_c(conversao[i], v)
            self.temperaturas[i].append(temp if temp is not None else math.nan)
        c = vivo.termopar_celsius
        self.termopar.append(c if c is not None else math.nan)

        # Corta o excesso em blocos (e não a cada amostra) para não gastar CPU à toa.
        if self.t and self.t[-1] - self.t[0] > self.duracao_s * 1.2:
            corte = bisect.bisect_left(self.t, self.t[-1] - self.duracao_s)
            self.t = self.t[corte:]
            self.entradas = [s[corte:] for s in self.entradas]
            self.temperaturas = [s[corte:] for s in self.temperaturas]
            self.frequencias = [s[corte:] for s in self.frequencias]
            self.termopar = self.termopar[corte:]

    @property
    def vazio(self) -> bool:
        return not self.t


@dataclass
class Serie:
    nome: str
    cor: str
    valores: Sequence[float]       # mesmo tamanho de Historico.t; NaN = sem dado
    visivel: bool = True


# ===========================================================================
# GRÁFICO
# ===========================================================================
class GraficoTempoReal(QWidget):
    """Linhas no tempo, com janela deslizante que termina em "agora".

    compacto=True vira um "sparkline": sem eixos, sem grade e sem cursor, com a área
    abaixo da linha preenchida em degradê. Usado dentro dos cards do painel.
    """

    def __init__(self, compacto: bool = False, parent: QWidget | None = None):
        super().__init__(parent)
        self.compacto = compacto
        self.tempos: Sequence[float] = []
        self.series: list[Serie] = []
        self.janela_s = 10.0 if compacto else 30.0
        self.agora: float | None = None
        self.faixa_y: tuple[float, float] | None = (0, 4095)   # None = automático
        self.formatar: Callable[[float], str] = lambda v: f"{v:.0f}"
        self.unidade = ""
        self.titulo = ""
        self._mouse_x: float | None = None

        self.setMouseTracking(not compacto)
        self.setAttribute(Qt.WA_OpaquePaintEvent, False)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setMinimumHeight(36 if compacto else 160)
        f = QFont()
        f.setFamilies([s.strip() for s in T.FONTE_NUM.split(",")])
        f.setPointSize(8)
        self._fonte_eixo = f

    # --------------------------------------------------------------- dados
    def definir(self, tempos: Sequence[float], series: list[Serie], agora: float | None) -> None:
        self.tempos, self.series, self.agora = tempos, series, agora
        self.update()

    # ------------------------------------------------------------ geometria
    def _area(self) -> QRectF:
        if self.compacto:
            return QRectF(self.rect()).adjusted(1, 3, -1, -2)
        return QRectF(self.rect()).adjusted(52, 28 if self.titulo else 12, -14, -26)

    def _faixa(self, i0: int) -> tuple[float, float]:
        if self.faixa_y is not None:
            return self.faixa_y
        vals = [v for s in self.series if s.visivel for v in s.valores[i0:] if not math.isnan(v)]
        if not vals:
            return 0.0, 1.0
        lo, hi = min(vals), max(vals)
        if hi - lo < 2.0:                 # evita "zoom" exagerado em sinal parado
            meio = (hi + lo) / 2
            lo, hi = meio - 1.0, meio + 1.0
        folga = (hi - lo) * 0.12
        return lo - folga, hi + folga

    # ----------------------------------------------------------------- mouse
    def mouseMoveEvent(self, ev) -> None:   # noqa: N802
        self._mouse_x = ev.position().x()
        self.update()

    def leaveEvent(self, ev) -> None:       # noqa: N802
        self._mouse_x = None
        self.update()

    # --------------------------------------------------------------- desenho
    def paintEvent(self, ev) -> None:       # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        area = self._area()

        if not self.compacto:
            self._desenhar_moldura(p, area)

        if not self.tempos or self.agora is None:
            if not self.compacto:
                p.setPen(QColor(T.TEXTO_3))
                p.setFont(QFont(T.FONTE_UI, 10))
                p.drawText(area, Qt.AlignCenter, "Aguardando leituras da placa…")
            p.end()
            return

        t_fim = self.agora
        t_ini = t_fim - self.janela_s
        i0 = max(0, bisect.bisect_left(self.tempos, t_ini) - 1)
        y_lo, y_hi = self._faixa(i0)
        span_y = (y_hi - y_lo) or 1.0

        def px(t: float) -> float:
            return area.left() + (t - t_ini) / self.janela_s * area.width()

        def py(v: float) -> float:
            return area.bottom() - (v - y_lo) / span_y * area.height()

        if not self.compacto:
            self._desenhar_grade(p, area, y_lo, y_hi, py)

        # Se houver mais pontos do que pixels, pula alguns (o olho não percebe).
        n = len(self.tempos) - i0
        passo = max(1, int(n / max(area.width(), 1)))

        p.save()
        p.setClipRect(area.adjusted(-2, -2, 2, 2))
        for serie in self.series:
            if not serie.visivel:
                continue
            caminho, ultimo = QPainterPath(), None
            aberto = False
            for i in range(i0, len(self.tempos), passo):
                v = serie.valores[i]
                if math.isnan(v):
                    aberto = False             # quebra a linha onde não há dado
                    continue
                pt = QPointF(px(self.tempos[i]), py(v))
                if aberto:
                    caminho.lineTo(pt)
                else:
                    caminho.moveTo(pt)
                    aberto = True
                ultimo = pt
            cor = QColor(serie.cor)

            if self.compacto and ultimo is not None:
                # Degradê sob a linha
                preench = QPainterPath(caminho)
                preench.lineTo(ultimo.x(), area.bottom())
                preench.lineTo(caminho.elementAt(0).x, area.bottom())
                preench.closeSubpath()
                g = QLinearGradient(0, area.top(), 0, area.bottom())
                c1, c2 = QColor(cor), QColor(cor)
                c1.setAlpha(70)
                c2.setAlpha(0)
                g.setColorAt(0, c1)
                g.setColorAt(1, c2)
                p.fillPath(preench, g)

            p.setPen(QPen(cor, 1.6 if self.compacto else 2.0, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            p.setBrush(Qt.NoBrush)
            p.drawPath(caminho)

            if ultimo is not None:
                # Ponto "aceso" no valor mais recente
                halo = QColor(cor)
                halo.setAlpha(60)
                p.setPen(Qt.NoPen)
                p.setBrush(halo)
                p.drawEllipse(ultimo, 6, 6)
                p.setBrush(cor)
                p.drawEllipse(ultimo, 2.8, 2.8)
        p.restore()

        if not self.compacto and self._mouse_x is not None and area.left() <= self._mouse_x <= area.right():
            self._desenhar_cursor(p, area, t_ini, px, py)
        p.end()

    def _desenhar_moldura(self, p: QPainter, area: QRectF) -> None:
        if self.titulo:
            f = QFont(T.FONTE_UI, 8)
            f.setBold(True)
            f.setLetterSpacing(QFont.AbsoluteSpacing, 1.6)
            p.setFont(f)
            p.setPen(QColor(T.ACENTO))
            p.drawText(QRectF(area.left(), 4, area.width(), 18), Qt.AlignLeft | Qt.AlignVCenter,
                       self.titulo.upper())
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#0c1219"))
        p.drawRoundedRect(area, 6, 6)

    def _desenhar_grade(self, p: QPainter, area: QRectF, y_lo: float, y_hi: float, py) -> None:
        p.setFont(self._fonte_eixo)
        fm = QFontMetrics(self._fonte_eixo)
        grade = QPen(QColor("#1a2431"), 1, Qt.DashLine)

        # Horizontais: 5 divisões com o valor à esquerda
        for k in range(6):
            v = y_lo + (y_hi - y_lo) * k / 5
            y = py(v)
            p.setPen(grade)
            p.drawLine(QPointF(area.left(), y), QPointF(area.right(), y))
            p.setPen(QColor(T.TEXTO_3))
            txt = self.formatar(v)
            p.drawText(QRectF(0, y - 8, area.left() - 8, 16), Qt.AlignRight | Qt.AlignVCenter, txt)
        if self.unidade:
            p.setPen(QColor(T.TEXTO_3))
            p.drawText(QRectF(0, area.top() - 22, area.left() - 8, 16),
                       Qt.AlignRight | Qt.AlignVCenter, self.unidade)

        # Verticais: tempo relativo a "agora"
        divs = 6
        for k in range(divs + 1):
            x = area.left() + area.width() * k / divs
            p.setPen(grade)
            p.drawLine(QPointF(x, area.top()), QPointF(x, area.bottom()))
            seg = self.janela_s * (divs - k) / divs
            txt = "agora" if k == divs else f"-{seg:.0f} s"
            w = fm.horizontalAdvance(txt)
            p.setPen(QColor(T.TEXTO_3))
            p.drawText(QPointF(min(max(x - w / 2, area.left()), area.right() - w), area.bottom() + 16), txt)

    def _desenhar_cursor(self, p: QPainter, area: QRectF, t_ini: float, px, py) -> None:
        t = t_ini + (self._mouse_x - area.left()) / area.width() * self.janela_s
        i = bisect.bisect_left(self.tempos, t)
        if i >= len(self.tempos):
            i = len(self.tempos) - 1
        if i > 0 and abs(self.tempos[i - 1] - t) < abs(self.tempos[i] - t):
            i -= 1
        x = px(self.tempos[i])

        p.setPen(QPen(QColor(T.ACENTO), 1, Qt.DashLine))
        p.drawLine(QPointF(x, area.top()), QPointF(x, area.bottom()))

        linhas = []
        for s in self.series:
            if not s.visivel:
                continue
            v = s.valores[i]
            if math.isnan(v):
                continue
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(s.cor))
            p.drawEllipse(QPointF(x, py(v)), 3.5, 3.5)
            linhas.append((s, v))
        if not linhas:
            return

        # Caixa com os valores, do lado que tiver espaço
        fm = QFontMetrics(self._fonte_eixo)
        cab = f"{self.tempos[i] - self.agora:+.1f} s"
        textos = [f"{s.nome}  {self.formatar(v)}" for s, v in linhas]
        larg = max(fm.horizontalAdvance(t) for t in textos + [cab]) + 30
        alt = 18 * (len(linhas) + 1) + 8
        bx = x + 12 if x + 12 + larg < area.right() else x - 12 - larg
        by = area.top() + 8
        caixa = QRectF(bx, by, larg, alt)
        fundo = QColor(T.PAINEL_2)
        fundo.setAlpha(235)
        p.setPen(QPen(QColor(T.BORDA), 1))
        p.setBrush(fundo)
        p.drawRoundedRect(caixa, 6, 6)
        p.setFont(self._fonte_eixo)
        p.setPen(QColor(T.TEXTO_2))
        p.drawText(QPointF(bx + 10, by + 16), cab)
        for k, ((s, _), txt) in enumerate(zip(linhas, textos)):
            yy = by + 16 + 18 * (k + 1)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(s.cor))
            p.drawRoundedRect(QRectF(bx + 10, yy - 8, 8, 8), 2, 2)
            p.setPen(QColor(T.TEXTO))
            p.drawText(QPointF(bx + 24, yy), txt)
