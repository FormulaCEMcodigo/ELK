"""
tema.py — identidade visual do Configurador.

Tema escuro "telemetria", com um código de cores que o usuário aprende rápido:

  TÍTULOS DE SEÇÃO   ciano, maiúsculas, espaçados          (onde estou)
  Rótulos            cinza                                 (o que é isto)
  Valores lidos      branco, fonte monoespaçada            (o que a placa diz)
  Campos editáveis   fundo azulado + borda ciano           (o que eu posso mudar)
  Sensores           uma cor fixa por entrada, igual nos cards, gráficos e mapa CAN

Tudo que é cor mora aqui. As outras telas só pedem cores por nome.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QBrush, QColor, QFont, QIcon, QLinearGradient, QPainter, QPainterPath, QPalette, QPen, QPixmap,
)
from PySide6.QtWidgets import QApplication, QLabel

# ===========================================================================
# PALETA
# ===========================================================================
FUNDO = "#0a0e13"          # fundo da janela
LATERAL = "#070a0e"        # barra lateral
PAINEL = "#111720"         # cards
PAINEL_2 = "#161e29"       # cards em destaque / hover
BORDA = "#1f2a37"
TEXTO = "#e6edf3"          # valores e texto principal
TEXTO_2 = "#8b98a9"        # rótulos
TEXTO_3 = "#56657a"        # dicas, eixos
ACENTO = "#22d3ee"         # ciano: títulos, foco, editável
ACENTO_2 = "#3b82f6"       # azul: gradiente do botão principal
OK = "#3fb950"
AVISO = "#f0b429"
ERRO = "#ff6b6b"
EDIT_FUNDO = "#0c1c25"     # fundo dos campos editáveis
EDIT_BORDA = "#1d4b5b"

# Uma cor por entrada: bem distintas entre si e legíveis no fundo escuro.
CORES_SENSORES = [
    "#22d3ee",  # Input 1  ciano
    "#a78bfa",  # Input 2  violeta
    "#a3e635",  # Input 3  lima
    "#fbbf24",  # Input 4  âmbar
    "#f472b6",  # Input 5  rosa
    "#60a5fa",  # Input 6  azul
    "#34d399",  # Input 7  esmeralda
    "#fb923c",  # Input 8  laranja
    "#e879f9",  # Input 9  fúcsia
    "#2dd4bf",  # Input 10 turquesa
]
COR_TERMOPAR = "#ff5d3a"
COR_VAZIO = "#3a4656"

FONTE_UI = "Segoe UI"
FONTE_NUM = "Cascadia Mono, Consolas"   # números: largura fixa, não "dançam" ao atualizar


def cor_da_fonte(fonte: int) -> str:
    """Cor de uma fonte do mapa CAN (0..9 = Input, 10 = termopar, 0xFF = vazio)."""
    if 0 <= fonte <= 9:
        return CORES_SENSORES[fonte]
    if fonte == 10:
        return COR_TERMOPAR
    return COR_VAZIO


def rgba(hex_cor: str, alfa: float) -> str:
    """'#22d3ee', 0.15 -> 'rgba(34,211,238,38)' (para usar em folhas de estilo)."""
    c = QColor(hex_cor)
    return f"rgba({c.red()},{c.green()},{c.blue()},{int(alfa * 255)})"


# ===========================================================================
# RÓTULOS PADRONIZADOS
# ===========================================================================
def titulo_secao(texto: str) -> QLabel:
    """Título de seção: ciano, maiúsculo, com letras espaçadas."""
    lbl = QLabel(texto.upper())
    f = QFont(FONTE_UI, 8)
    f.setBold(True)
    f.setLetterSpacing(QFont.AbsoluteSpacing, 1.8)
    lbl.setFont(f)
    lbl.setStyleSheet(f"color:{ACENTO}; background:transparent;")
    return lbl


def rotulo(texto: str, cor: str = TEXTO_2, tamanho: int = 9) -> QLabel:
    lbl = QLabel(texto)
    lbl.setFont(QFont(FONTE_UI, tamanho))
    lbl.setStyleSheet(f"color:{cor}; background:transparent;")
    return lbl


def valor(texto: str = "—", tamanho: int = 11, cor: str = TEXTO, negrito: bool = False) -> QLabel:
    """Valor lido da placa: fonte monoespaçada, sem borda (não editável)."""
    lbl = QLabel(texto)
    f = QFont()
    f.setFamilies([s.strip() for s in FONTE_NUM.split(",")])
    f.setPointSize(tamanho)
    f.setBold(negrito)
    lbl.setFont(f)
    lbl.setStyleSheet(f"color:{cor}; background:transparent;")
    return lbl


# ===========================================================================
# ÍCONES DESENHADOS EM CÓDIGO
# (o Qt só aceita imagens de arquivo na folha de estilo, então desenhamos
#  setas, "check" e o interruptor em PNG numa pasta temporária)
# ===========================================================================
def _png(caminho: Path, w: int, h: int, desenhar) -> str:
    pm = QPixmap(w, h)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    desenhar(p)
    p.end()
    pm.save(str(caminho))
    return caminho.as_posix()


def _seta(p: QPainter, cor: str, para_baixo: bool, w: int = 10, h: int = 6) -> None:
    p.setPen(QPen(QColor(cor), 1.6, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    if para_baixo:
        p.drawPolyline([QPointF(1, 1), QPointF(w / 2, h - 1), QPointF(w - 1, 1)])
    else:
        p.drawPolyline([QPointF(1, h - 1), QPointF(w / 2, 1), QPointF(w - 1, h - 1)])


def _interruptor(p: QPainter, ligado: bool, habilitado: bool = True) -> None:
    """Chave liga/desliga estilo celular, 40x22."""
    trilho = QColor(ACENTO if ligado else "#2a3544")
    if not habilitado:
        trilho.setAlpha(90)
    p.setPen(Qt.NoPen)
    p.setBrush(trilho)
    p.drawRoundedRect(QRectF(1, 2, 38, 18), 9, 9)
    p.setBrush(QColor("#04121a" if ligado else "#9aa7b8"))
    x = 22 if ligado else 4
    p.drawEllipse(QRectF(x, 5, 12, 12))


def gerar_icones() -> dict[str, str]:
    pasta = Path(tempfile.gettempdir()) / "configurador_sensor_module_icones"
    pasta.mkdir(exist_ok=True)
    return {
        "baixo": _png(pasta / "baixo.png", 10, 6, lambda p: _seta(p, TEXTO_2, True)),
        "baixo_foco": _png(pasta / "baixo_foco.png", 10, 6, lambda p: _seta(p, ACENTO, True)),
        "cima": _png(pasta / "cima.png", 10, 6, lambda p: _seta(p, TEXTO_2, False)),
        "sw_on": _png(pasta / "sw_on.png", 40, 22, lambda p: _interruptor(p, True)),
        "sw_off": _png(pasta / "sw_off.png", 40, 22, lambda p: _interruptor(p, False)),
        "sw_on_dis": _png(pasta / "sw_on_dis.png", 40, 22, lambda p: _interruptor(p, True, False)),
        "sw_off_dis": _png(pasta / "sw_off_dis.png", 40, 22, lambda p: _interruptor(p, False, False)),
    }


def icone_app() -> QIcon:
    """Ícone da janela: quadrado arredondado com gradiente e uma onda de sinal."""
    pm = QPixmap(64, 64)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    g = QLinearGradient(0, 0, 64, 64)
    g.setColorAt(0, QColor("#06b6d4"))
    g.setColorAt(1, QColor(ACENTO_2))
    p.setBrush(QBrush(g))
    p.setPen(Qt.NoPen)
    p.drawRoundedRect(QRectF(2, 2, 60, 60), 14, 14)
    onda = QPainterPath(QPointF(10, 36))
    for x, y in [(18, 36), (23, 18), (30, 48), (37, 24), (42, 36), (54, 36)]:
        onda.lineTo(x, y)
    p.setPen(QPen(QColor("#04121a"), 5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.setBrush(Qt.NoBrush)
    p.drawPath(onda)
    p.end()
    return QIcon(pm)


# ===========================================================================
# FOLHA DE ESTILO
# ===========================================================================
def _qss(ic: dict[str, str]) -> str:
    return f"""
* {{ outline: none; }}
/* Fonte NÃO é definida aqui: no QSS ela venceria o setFont() dos títulos e números
   grandes. A fonte padrão vem de app.setFont() em aplicar_tema(). */
QWidget {{ background:{FUNDO}; color:{TEXTO}; }}
QMainWindow, QDialog, QMessageBox {{ background:{FUNDO}; }}
QLabel {{ background:transparent; }}

/* ---------- barra lateral ---------- */
#Lateral {{ background:{LATERAL}; border-right:1px solid {BORDA}; }}
QPushButton#Nav {{
    text-align:left; padding:10px 14px; border:none; border-radius:8px;
    color:{TEXTO_2}; background:transparent; font-size:10.5pt;
}}
QPushButton#Nav:hover {{ background:{PAINEL}; color:{TEXTO}; }}
QPushButton#Nav:checked {{
    background:{rgba(ACENTO, 0.10)}; color:{ACENTO}; font-weight:600;
    border-left:3px solid {ACENTO}; border-top-left-radius:2px; border-bottom-left-radius:2px;
}}
#CartaoConexao {{ background:{PAINEL}; border:1px solid {BORDA}; border-radius:10px; }}

/* ---------- cards ---------- */
#Card {{ background:{PAINEL}; border:1px solid {BORDA}; border-radius:12px; }}
#Card QWidget {{ background:transparent; }}
#BarraAcoes {{ background:{LATERAL}; border-top:1px solid {BORDA}; }}
#BarraAcoes QWidget {{ background:transparent; }}

/* ---------- campos EDITÁVEIS: fundo azulado + borda ciano ---------- */
QLineEdit, QComboBox, QSpinBox {{
    background:{EDIT_FUNDO}; color:#e8fbff; border:1px solid {EDIT_BORDA};
    border-radius:7px; padding:5px 9px; min-height:20px;
    selection-background-color:{ACENTO}; selection-color:#04121a;
}}
QLineEdit:hover, QComboBox:hover, QSpinBox:hover {{ border-color:{rgba(ACENTO, 0.6)}; }}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QComboBox:on {{
    border:1px solid {ACENTO}; background:#0f2531;
}}
QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled {{
    background:#0d1218; color:{TEXTO_3}; border:1px solid {BORDA};
}}
QLineEdit[invalido="true"] {{ border:1px solid {ERRO}; background:{rgba(ERRO, 0.08)}; }}

QComboBox::drop-down {{ border:none; width:26px; }}
QComboBox::down-arrow {{ image:url({ic["baixo"]}); width:10px; height:6px; }}
QComboBox::down-arrow:on, QComboBox::down-arrow:hover {{ image:url({ic["baixo_foco"]}); }}
QComboBox QAbstractItemView {{
    background:{PAINEL_2}; border:1px solid {ACENTO}; border-radius:6px; padding:4px;
    selection-background-color:{rgba(ACENTO, 0.18)}; selection-color:{TEXTO}; outline:0;
}}

QSpinBox {{ padding:5px 26px 5px 10px; }}
/* O texto do spinbox fica num QLineEdit interno (margem ajustada em interface.py). */
QSpinBox > QLineEdit {{ border:none; background:transparent; padding:0; margin:0; }}
QSpinBox::up-button, QSpinBox::down-button {{
    subcontrol-origin:border; width:22px; border:none; background:transparent;
}}
QSpinBox::up-button {{ subcontrol-position:top right; margin-top:3px; }}
QSpinBox::down-button {{ subcontrol-position:bottom right; margin-bottom:3px; }}
QSpinBox::up-arrow {{ image:url({ic["cima"]}); width:10px; height:6px; }}
QSpinBox::down-arrow {{ image:url({ic["baixo"]}); width:10px; height:6px; }}

/* Interruptor liga/desliga no lugar da caixinha de seleção */
QCheckBox {{ spacing:10px; color:{TEXTO}; background:transparent; }}
QCheckBox::indicator {{ width:40px; height:22px; }}
QCheckBox::indicator:unchecked {{ image:url({ic["sw_off"]}); }}
QCheckBox::indicator:checked {{ image:url({ic["sw_on"]}); }}
QCheckBox::indicator:unchecked:disabled {{ image:url({ic["sw_off_dis"]}); }}
QCheckBox::indicator:checked:disabled {{ image:url({ic["sw_on_dis"]}); }}

/* ---------- botões ---------- */
QPushButton {{
    background:{PAINEL_2}; color:{TEXTO}; border:1px solid {BORDA}; border-radius:8px;
    padding:8px 16px; font-weight:500;
}}
QPushButton:hover {{ border-color:{rgba(ACENTO, 0.6)}; background:#1a2431; }}
QPushButton:pressed {{ background:#0f151d; }}
QPushButton:disabled {{ color:{TEXTO_3}; background:#0e131a; border-color:#161e28; }}
QPushButton#Primario {{
    border:none; color:#03131b; font-weight:700; padding:9px 22px;
    background:qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 #06b6d4, stop:1 {ACENTO_2});
}}
QPushButton#Primario:hover {{
    background:qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 #22d3ee, stop:1 #60a5fa);
}}
QPushButton#Primario:disabled {{ background:#16303a; color:#3e5866; }}
QPushButton#Perigo {{ background:transparent; color:{ERRO}; border:1px solid {rgba(ERRO, 0.45)}; }}
QPushButton#Perigo:hover {{ background:{rgba(ERRO, 0.10)}; border-color:{ERRO}; }}
QPushButton#Perigo:disabled {{ color:{TEXTO_3}; border-color:#161e28; }}
QPushButton#Discreto {{ background:transparent; border:1px solid {BORDA}; color:{TEXTO_2}; padding:6px 12px; }}
QPushButton#Discreto:hover {{ color:{TEXTO}; border-color:{rgba(ACENTO, 0.6)}; }}

/* ---------- tabelas (grade editável) ---------- */
QTableWidget {{
    background:{EDIT_FUNDO}; color:#e8fbff; border:1px solid {EDIT_BORDA}; border-radius:8px;
    gridline-color:{BORDA}; selection-background-color:{rgba(ACENTO, 0.22)}; selection-color:{TEXTO};
}}
QTableWidget:focus {{ border:1px solid {ACENTO}; }}
QHeaderView::section {{
    background:{PAINEL_2}; color:{TEXTO_2}; border:none; border-bottom:1px solid {BORDA};
    padding:6px 8px; font-weight:600;
}}
QTableCornerButton::section {{ background:{PAINEL_2}; border:none; }}
QTableWidget QLineEdit {{ border:1px solid {ACENTO}; border-radius:0; padding:0 4px; background:#0f2531; }}

/* ---------- rolagem, dicas, diálogos ---------- */
QScrollArea {{ border:none; background:transparent; }}
QScrollArea > QWidget > QWidget {{ background:transparent; }}
QScrollBar:vertical {{ background:transparent; width:10px; margin:2px; }}
QScrollBar::handle:vertical {{ background:#253142; border-radius:4px; min-height:30px; }}
QScrollBar::handle:vertical:hover {{ background:#33445a; }}
QScrollBar:horizontal {{ background:transparent; height:10px; margin:2px; }}
QScrollBar::handle:horizontal {{ background:#253142; border-radius:4px; min-width:30px; }}
QScrollBar::handle:horizontal:hover {{ background:#33445a; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height:0; width:0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background:transparent; }}
QToolTip {{
    background:{PAINEL_2}; color:{TEXTO}; border:1px solid {ACENTO}; border-radius:6px; padding:6px 8px;
}}
QMessageBox QLabel {{ color:{TEXTO}; font-size:10pt; }}
QMessageBox QPushButton {{ min-width:80px; }}
QStatusBar {{ background:{LATERAL}; color:{TEXTO_2}; }}
"""


def aplicar_tema(app: QApplication) -> None:
    """Aplica paleta + folha de estilo na aplicação inteira. Chamar logo após criar o QApplication."""
    app.setStyle("Fusion")
    fonte = QFont(FONTE_UI)
    fonte.setPointSizeF(9.5)
    app.setFont(fonte)

    # A paleta cobre o que a folha de estilo não alcança (diálogos padrão, menus).
    pal = QPalette()
    for papel, cor in [
        (QPalette.Window, FUNDO), (QPalette.WindowText, TEXTO), (QPalette.Base, EDIT_FUNDO),
        (QPalette.AlternateBase, PAINEL), (QPalette.Text, TEXTO), (QPalette.Button, PAINEL_2),
        (QPalette.ButtonText, TEXTO), (QPalette.Highlight, ACENTO), (QPalette.HighlightedText, "#04121a"),
        (QPalette.ToolTipBase, PAINEL_2), (QPalette.ToolTipText, TEXTO), (QPalette.PlaceholderText, TEXTO_3),
        (QPalette.Link, ACENTO),
    ]:
        pal.setColor(papel, QColor(cor))
    pal.setColor(QPalette.Disabled, QPalette.Text, QColor(TEXTO_3))
    pal.setColor(QPalette.Disabled, QPalette.ButtonText, QColor(TEXTO_3))
    app.setPalette(pal)
    app.setStyleSheet(_qss(gerar_icones()))
    app.setWindowIcon(icone_app())
