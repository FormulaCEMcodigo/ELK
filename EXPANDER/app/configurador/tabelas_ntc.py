"""ARQUIVO GERADO por tools/gerar_tabela_ntc.py: NÃO EDITE À MÃO.

Mesma tabela que o firmware usa (Core/Inc/tabela_ntc_mte4053.h), para o app
mostrar exatamente a temperatura que a placa envia no CAN."""

# conversao -> (nome, pontos [(contagem, temp_dC)], limite_curto, limite_aberto)
TABELAS = {
    1: ("NTC MTE-4053", [(370, 1200), (471, 1100), (601, 1000), (773, 900), (972, 800), (1236, 700), (1531, 600), (1841, 500), (2169, 400), (2482, 300), (2756, 200), (2985, 100), (3142, 0)], 69, 3418),
}

# Curva original do sensor (temperatura °C, resistência Ω): mostrada na página Tabelas.
CURVA_MTE4053 = [(0, 9000.0), (10, 5870.0), (20, 3715.0), (30, 2430.0), (40, 1620.0), (50, 1100.0), (60, 770.0), (70, 540.0), (80, 380.0), (90, 280.0), (100, 205.0), (110, 153.6), (120, 116.7)]
