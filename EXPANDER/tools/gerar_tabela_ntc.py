"""
gerar_tabela_ntc.py — gera as tabelas de conversão NTC do firmware e do app.

FONTE ÚNICA DA VERDADE: a curva do sensor e os valores do circuito ficam AQUI.
O script gera dois arquivos que NÃO devem ser editados à mão:
  - Core/Inc/tabela_ntc_mte4053.h       (firmware)
  - app/configurador/tabelas_ntc.py     (app: mostrar a temperatura igual à placa)

Uso (na raiz do projeto):
    python tools/gerar_tabela_ntc.py

Depois, recompile o firmware e o app.

------------------------------------------------------------------------------
O CÁLCULO (feito uma vez, aqui no PC)
------------------------------------------------------------------------------
Circuito de uma entrada NTC (esquemático, ex.: R59/R67/R76 no SENSOR3):

    +5V ──[R_PULLUP]──┬── nó do SENSOR ── NTC ── GND
                      └──[R_DIV_SUP]──┬── pino ADC
                                      └──[R_DIV_INF]── GND

1) O divisor (R_DIV_SUP + R_DIV_INF = 58,1 kΩ) fica em PARALELO com o NTC:
       R_eq = R_ntc * R_div / (R_ntc + R_div)
2) Tensão no nó do sensor (divisor com o pull-up):
       V_no = VCC * R_eq / (R_eq + R_PULLUP)
3) Tensão no pino do ADC (divisor 24,9 k / 33,2 k):
       V_adc = V_no * R_DIV_INF / (R_DIV_SUP + R_DIV_INF)
4) Contagem do ADC de 12 bits com referência de 3,3 V:
       contagem = V_adc / VREF * 4095

Para cada ponto (temperatura, resistência) da curva do sensor, calculamos a
contagem esperada. O firmware só interpola entre esses pontos.

LIMITAÇÃO IMPORTANTE: os resistores são conhecidos, mas as TENSÕES são supostas
exatas: VCC (+5 V do L78M05, ±4% típico), que alimenta o pull-up, e VREF (3,3 V
do AMS1117, ±1,5% típico), que é a referência do ADC (VDDA). A contagem lida é
proporcional a VCC / VREF; um desvio de 2% nessa razão dá ~1 °C de erro a
80-100 °C e ~2 °C a 25 °C (o erro é MAIOR NO FRIO). Para mais precisão, meça as
duas tensões na placa e ajuste VCC e VREF abaixo.
"""

from __future__ import annotations

from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent

# ---------------------------------------------------------------------------
# CIRCUITO (valores do esquemático P1.schdoc)
# ---------------------------------------------------------------------------
VCC = 5.0            # alimentação do pull-up (L78M05)
VREF = 3.3           # referência do ADC (AMS1117-3.3 -> VDDA)
R_PULLUP = 1000.0    # R57..R60 (FRC0603F1001TS, 1,00 kΩ 1%)
R_DIV_SUP = 24900.0  # R64, R66..R74 (0603WAF2492T5E, 24,9 kΩ)
R_DIV_INF = 33200.0  # R65, R75..R83 (FRC0603F3322TS, 33,2 kΩ)
ADC_MAX = 4095

# Resistências usadas para decidir "falha":
R_CURTO = 20.0       # abaixo disto o sensor está em curto com o GND
R_ABERTO = 50000.0   # acima disto o fio está rompido / sensor desconectado
                     # (50 kΩ fica bem abaixo de 0 °C para este sensor)

# ---------------------------------------------------------------------------
# CURVA DO SENSOR MTE-4053 (MHPS-4053)
# Fonte (2026-12-05): valores do fabricante enviados pelo usuário, de 0 a
# 100 °C. Onde havia faixa, usamos o ponto médio. Os pontos batem com o guia de
# calibração da MS2 Racing (~9000 Ω a 0 °C, ~2500 Ω a 27 °C, ~200 Ω a 100 °C).
#
# 110 e 120 °C NÃO vêm do fabricante: são extrapolados pela equação beta
#   R(T) = R(100 °C) * exp(B * (1/T - 1/373,15)),  B = 4130 K
# (média do B medido entre 70 e 100 °C nesta mesma curva: 4056..4258). Servem
# para a leitura continuar subindo num superaquecimento em vez de travar em 100.
#
# HISTÓRICO: a curva de 2026-11-30 (5700 Ω a 0 °C, 2000 Ω a 25 °C, 185 Ω a
# 100 °C) estava deslocada ~10 °C: a placa mostrava ~10 °C a menos entre 20 e
# 60 °C e ~4 °C a menos perto de 100 °C. Corrigida no firmware 2.3.1.
# (temperatura °C, resistência Ω)
# ---------------------------------------------------------------------------
CURVA_MTE4053 = [
    (0,   9000.0),   # ~9000
    (10,  5870.0),   # ~5870
    (20,  3715.0),   # 3700 a 3730
    (30,  2430.0),   # ~2430
    (40,  1620.0),   # ~1620
    (50,  1100.0),   # ~1100
    (60,   770.0),   # ~770
    (70,   540.0),   # ~540
    (80,   380.0),   # ~380
    (90,   280.0),   # ~280
    (100,  205.0),   # 200 a 210
    (110,  153.6),   # extrapolado (beta 4130 K)
    (120,  116.7),   # extrapolado (beta 4130 K)
]


def contagem_para_resistencia(r_ntc: float) -> int:
    """Contagem do ADC que a placa lê com um NTC de r_ntc ohms (pode ser inf)."""
    r_div = R_DIV_SUP + R_DIV_INF
    r_eq = r_div if r_ntc == float("inf") else r_ntc * r_div / (r_ntc + r_div)
    v_no = VCC * r_eq / (r_eq + R_PULLUP)
    v_adc = v_no * R_DIV_INF / r_div
    return int(v_adc / VREF * ADC_MAX + 0.5)       # arredonda (0,5 para cima)


def montar_tabela(curva):
    """Lista de (contagem, temp_dC) em ordem crescente de contagem."""
    pontos = sorted((contagem_para_resistencia(r), int(round(t * 10))) for t, r in curva)
    contagens = [c for c, _ in pontos]
    if len(set(contagens)) != len(contagens):
        raise SystemExit("Dois pontos da curva caíram na mesma contagem: a tabela está densa demais.")
    curto = contagem_para_resistencia(R_CURTO)
    aberto = contagem_para_resistencia(R_ABERTO)
    if not (curto < pontos[0][0] and pontos[-1][0] < aberto):
        raise SystemExit("Limites de curto/aberto se sobrepõem à tabela: revise R_CURTO / R_ABERTO.")
    return pontos, curto, aberto


def gerar_c(pontos, curto, aberto) -> str:
    linhas = [
        "/* ARQUIVO GERADO por tools/gerar_tabela_ntc.py: NÃO EDITE À MÃO.",
        " * Para mudar a curva ou os valores do circuito, edite o script e rode de novo.",
        " *",
        " * Sensor: MTE-4053 / MHPS-4053 (NTC de temperatura de água/óleo)",
        f" * Circuito: pull-up {R_PULLUP:.0f} Ω para {VCC:.2f} V, divisor {R_DIV_SUP:.0f}/{R_DIV_INF:.0f} Ω,",
        f" *           ADC de 12 bits com referência {VREF:.2f} V.",
        " * Cada linha: { contagem do ADC esperada, temperatura em °C x 10 }",
        " */",
        "#ifndef TABELA_NTC_MTE4053_H",
        "#define TABELA_NTC_MTE4053_H",
        "",
        '#include "ntc.h"',
        "",
        f"#define NTC_MTE4053_LIMITE_CURTO   {curto}u    /* R < {R_CURTO:.0f} Ω  */",
        f"#define NTC_MTE4053_LIMITE_ABERTO  {aberto}u  /* R > {R_ABERTO:.0f} Ω */",
        "",
        "static const PontoNTC NTC_MTE4053_PONTOS[] = {",
    ]
    curva = {int(round(t * 10)): r for t, r in CURVA_MTE4053}
    for c, t in pontos:
        linhas.append(f"    {{ {c:4d}, {t:5d} }},   /* {t / 10:6.1f} °C  ~ {curva[t]:7.1f} Ω */")
    linhas += ["};", "", "#endif /* TABELA_NTC_MTE4053_H */", ""]
    return "\n".join(linhas)


def gerar_py(pontos, curto, aberto) -> str:
    return "\n".join([
        '"""ARQUIVO GERADO por tools/gerar_tabela_ntc.py: NÃO EDITE À MÃO.',
        "",
        "Mesma tabela que o firmware usa (Core/Inc/tabela_ntc_mte4053.h), para o app",
        'mostrar exatamente a temperatura que a placa envia no CAN."""',
        "",
        "# conversao -> (nome, pontos [(contagem, temp_dC)], limite_curto, limite_aberto)",
        "TABELAS = {",
        f"    1: (\"NTC MTE-4053\", {pontos!r}, {curto}, {aberto}),",
        "}",
        "",
        "# Curva original do sensor (temperatura °C, resistência Ω): mostrada na página Tabelas.",
        f"CURVA_MTE4053 = {[(t, r) for t, r in CURVA_MTE4053]!r}",
        "",
    ])


if __name__ == "__main__":
    pontos, curto, aberto = montar_tabela(CURVA_MTE4053)
    destino_c = RAIZ / "Core" / "Inc" / "tabela_ntc_mte4053.h"
    destino_py = RAIZ / "app" / "configurador" / "tabelas_ntc.py"
    destino_c.write_text(gerar_c(pontos, curto, aberto), encoding="utf-8")
    destino_py.write_text(gerar_py(pontos, curto, aberto), encoding="utf-8")
    print(f"{len(pontos)} pontos | curto <= {curto} | aberto >= {aberto} "
          f"| circuito aberto real ~ {contagem_para_resistencia(float('inf'))}")
    for c, t in pontos:
        print(f"  {t / 10:6.1f} °C -> ADC {c}")
    print(f"Gerados:\n  {destino_c}\n  {destino_py}")
