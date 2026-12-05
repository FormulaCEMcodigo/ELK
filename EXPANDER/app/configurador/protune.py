"""Arquivos do ProTune Dash Editor: protocolo CAN (.cmc) e canais configuráveis (.INI).

O formato não é documentado pela ProTune. Tudo aqui foi deduzido dos arquivos que
funcionam no carro (MasterOnlyProtocol.cmc, Master&ExpanderProtocol.cmc, MASTERON.INI,
MASTER&E.INI) e dos textos/tabelas embutidos no ProTuneEditor.exe 4.0.0.

.CMC (texto INI, UTF-8, CRLF)
-----------------------------
    [CANCFG]  PNAME (nome), FORMAT (11 ou 29 bits), COMVEL (kbps), TIMEOUT (ms)
    [SEQ0]    quadros sequenciais (não usamos; preservado como veio)
    [CANCn]   um canal por seção, n = 0, 1, 2...:
        CANID   ID do quadro (decimal)
        CSIZE/CID/CMASK  "compound ID" (não usamos: 0/0/255)
        OFFSET  primeiro byte do valor dentro dos 8 bytes
        TIPO    1 = unsigned char, 2 = signed char, 3 = unsigned int (16 bits),
                4 = signed int, 5 = signed long, 6 = unsigned long; +128 = byte order
                Intel (little-endian). Sem o +128 é Motorola: byte alto primeiro, que é
                exatamente o que o nosso firmware envia.
                (Confirmado: 0 = "tipo não selecionado" no editor; o preset CAN_LT4 usa 131.)
        VMASK   máscara do valor (255, 65535 ou bits isolados)
        MULT/DIV/ADDER  valor_no_painel_bruto = valor_CAN * MULT / DIV + ADDER
        VDEF    valor padrão (sem comunicação)
        PID     canal da dash que recebe o valor

Cada PID tem unidade e casas decimais FIXAS na dash (tabela PIDS_PROTUNE, tirada do
editor). O número que chega ao PID é inteiro e a dash põe a vírgula: o PID 20
("O2 S1 Voltage", V, 3 casas) mostra 1234 como 1,234 V. Conferido com os canais da
ECU (RPM ×1, MAP ×10 em kPa com 1 casa, TPS ×200/51 = byte/255×100 % com 1 casa...).

Canais configuráveis (.INI, seções [PIDCFG0]..[PIDCFG9])
---------------------------------------------------------
É o ÚNICO jeito de dar nome livre a um valor na dash. Cada seção tem NAME, SNAME
(nome curto), UNIT, DECPOINT (casas), PID (canal de ORIGEM), 11 pontos REF_i -> ALVO_i
e ENABLE. Os PIDs 195..204 não existem na lista do editor: são as SAÍDAS desses 10
canais (PIDCFG k -> PID 195+k). Evidência: no MASTERON.INI os 3 canais habilitados
(PIDCFG0..2) aparecem no mapa de log como PIDs 195, 196 e 197, e nenhum quadro CAN
escreve neles. Por isso o .cmc NUNCA deve mandar dados para 195..204.

REF_i está na unidade "crua" do PID de origem (o inteiro antes da vírgula) e ALVO_i
é o valor de saída × 10^DECPOINT. Ex. do MASTER&E.INI: "Pressão de Combustível",
REF 50..450 (0,50..4,50 V) -> ALVO 0..1000 (0,00..10,00 bar, DECPOINT 2).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from fractions import Fraction

from . import protocolo as P

# ----------------------------------------------------------------------------- tipos
TIPO_U8, TIPO_S8, TIPO_U16, TIPO_S16, TIPO_S32, TIPO_U32 = 1, 2, 3, 4, 5, 6
TIPO_INTEL = 0x80
NOMES_TIPO = {TIPO_U8: "unsigned char", TIPO_S8: "signed char", TIPO_U16: "unsigned int",
              TIPO_S16: "signed int", TIPO_S32: "signed long", TIPO_U32: "unsigned long"}

PID_NENHUM = 115
PID_CFG_BASE = 195            # PIDCFG k -> PID 195 + k
NUM_CANAIS_CFG = 10
PONTOS_CFG = 11

# ------------------------------------------------------------------- lista de PIDs
# (nome, nome curto, unidade, casas decimais) — copiada da tabela embutida no
# ProTuneEditor.exe 4.0.0. 110..114 e 195..204 não aparecem lá.
PIDS_PROTUNE: dict[int, tuple[str, str, str, int]] = {
    0: ('PIDs supported [01 - 20]', 'PIDs 1-20', '-', 0),
    1: ('Status since DTCs cleared', 'Status', '-', 0),
    2: ('Freeze DTC', 'Freeze DTC', '-', 0),
    3: ('Fuel system status', 'ECU Stats', '-', 0),
    4: ('Engine load', 'Load', '%', 0),
    5: ('Engine Temperature (ET)', 'Eng. Temp.', 'degC', 0),
    6: ('Short term fuel trim Bank 1', 'FAST TRIM 1', '%', 1),
    7: ('Long term fuel trim Bank 1', 'Long trim 1', '%', 1),
    8: ('Short term fuel trim Bank 2', 'FAST TRIM 2', '%', 1),
    9: ('Long term fuel trim Bank 2', 'Long trim 2', '%', 1),
    10: ('Fuel pressure OBD', 'Fuel press.', 'Bar', 2),
    11: ('Manifold Absolute Pressure (MAP)', 'MAP', 'kPa', 1),
    12: ('Engine Speed', 'RPM', 'rpm', 0),
    13: ('Vehicle Speed', 'Speed', 'km/h', 0),
    14: ('Timing advance', 'ADVANCE', 'deg', 1),
    15: ('Intake air temperature (IAT)', 'IAT', 'degC', 0),
    16: ('MAF air flow rate', 'MAF a/f', 'g/s', 1),
    17: ('Throttle position (TP)', 'Acel. pos.', '%', 1),
    18: ('Commanded secondary air status', 'Sec.Air stat', '-', 0),
    19: ('Oxygen sensors present', 'O2 Sensor av', 'sensors', 0),
    20: ('Bank 1, Sensor 1:O2 sensor voltage', 'O2 S1 Voltage', 'V', 3),
    21: ('Bank 1, Sensor 2:O2 sensor voltage', 'O2 S2 Voltage', 'V', 3),
    22: ('Bank 1, Sensor 3:O2 sensor voltage', 'O2 S3 Voltage', 'V', 3),
    23: ('Bank 1, Sensor 4:O2 sensor voltage', 'O2 S4 Voltage', 'V', 3),
    24: ('Bank 2, Sensor 1:O2 sensor voltage', 'O2 S5 Voltage', 'V', 3),
    25: ('Bank 2, Sensor 2:O2 sensor voltage', 'O2 S6 Voltage', 'V', 3),
    26: ('Bank 2, Sensor 3:O2 sensor voltage', 'O2 S7 Voltage', 'V', 3),
    27: ('Bank 2, Sensor 4:O2 sensor voltage', 'O2 S8 Voltage', 'V', 3),
    28: ('OBD standards this vehicle conforms', 'OBD Accepted', '-', 0),
    29: ('Oxygen sensors present', 'O2 Sensor av', 'sensors', 0),
    30: ('Auxiliary input status', 'Aux in stat', '-', 0),
    31: ('Run time since engine start', 'Run Time', 'sec', 0),
    32: ('PIDs supported 21-40', 'PIDs 21-40', '-', 0),
    33: ('Distance traveled with malfunction indicator lamp (MIL) on', 'Dist trv.Err', 'km', 0),
    34: ('Fuel Rail Pressure (relative to manifold vacuum)', 'F Rail Press', 'bar', 3),
    35: ('Fuel Rail Pressure', 'F Rail Press', 'bar', 1),
    36: ('Lambda 1', 'Lambda 1', 'lb', 3),
    37: ('Lambda 2', 'Lambda 2', 'lb', 3),
    38: ('Lambda 3', 'Lambda 3', 'lb', 3),
    39: ('Lambda 4', 'Lambda 4', 'lb', 3),
    40: ('Lambda 5', 'Lambda 5', 'lb', 3),
    41: ('Lambda 6', 'Lambda 6', 'lb', 3),
    42: ('Lambda 7', 'Lambda 7', 'lb', 3),
    43: ('Lambda 8', 'Lambda 8', 'lb', 3),
    44: ('Commanded EGR', 'Target EGR', '%', 0),
    45: ('EGR Error', 'EGR Error', '%', 0),
    46: ('Commanded evaporative purge', 'Target Purge', '%', 0),
    47: ('Fuel Level Input', 'Fuel Level', '%', 0),
    48: ('Number of warm-ups since codes cleared', 'NoErr Ctr', '-', 0),
    49: ('Distance traveled since codes cleared', 'Dist trv.Clr', 'km', 0),
    50: ('Evap. System Vapor Pressure', 'Evap. Press.', 'Pa', 3),
    51: ('Barometric pressure (BP)', 'Baro press.', 'kPa', 0),
    52: ('Ext. Analog Input 1', 'EX_AV1', 'V', 3),
    53: ('Ext. Analog Input 2', 'EX_AV2', 'V', 3),
    54: ('Ext. Analog Input 3', 'EX_AV3', 'V', 3),
    55: ('Ext. Analog Input 4', 'EX_AV4', 'V', 3),
    56: ('Ext. Analog Input 5', 'EX_AV5', 'V', 3),
    57: ('Ext. Analog Input 6', 'EX_AV6', 'V', 3),
    58: ('Ext. Analog Input 7', 'EX_AV7', 'V', 3),
    59: ('Ext. Analog Input 8', 'EX_AV8', 'V', 3),
    60: ('Ext. Digital 1 Freq.', 'EX_DIG1', 'Hz', 1),
    61: ('Ext. Digital 2 Freq.', 'EX_DIG2', 'Hz', 1),
    62: ('Ext. Digital 3 Freq.', 'EX_DIG3', 'Hz', 1),
    63: ('Ext. Digital 4 Freq.', 'EX_DIG4', 'Hz', 1),
    64: ('Ext. Digital 1 Duty', 'EX_DIG1_DT', '%', 1),
    65: ('Ext. Digital 2 Duty', 'EX_DIG2_DT', '%', 1),
    66: ('Ext. Digital 3 Duty', 'EX_DIG3_DT', '%', 1),
    67: ('Ext. Digital 4 Duty', 'EX_DIG4_DT', '%', 1),
    68: ('Ext. Tc Volt. 1', 'EX_TC_V1', 'mV', 2),
    69: ('Ext. Tc Volt. 2', 'EX_TC_V2', 'mV', 2),
    70: ('Ext. Tc Volt. 3', 'EX_TC_V3', 'mV', 2),
    71: ('Ext. Tc Volt. 4', 'EX_TC_V4', 'mV', 2),
    72: ('Ext. Tc Volt. 5', 'EX_TC_V5', 'mV', 2),
    73: ('Ext. Tc Volt. 6', 'EX_TC_V6', 'mV', 2),
    74: ('Ext. Tc Temp. 1', 'EX_TC1', 'degC', 1),
    75: ('Ext. Tc Temp. 2', 'EX_TC2', 'degC', 1),
    76: ('Ext. Tc Temp. 3', 'EX_TC3', 'degC', 1),
    77: ('Ext. Tc Temp. 4', 'EX_TC4', 'degC', 1),
    78: ('Ext. Tc Temp. 5', 'EX_TC5', 'degC', 1),
    79: ('Ext. Tc Temp. 6', 'EX_TC6', 'degC', 1),
    80: ('Ext. Tc Cold J.Temp.', 'EX_COLDJN_TP', 'degC', 1),
    81: ('Ext. Connect Box Temp.', 'CB_TEMP', 'degC', 1),
    82: ('Ext. User Channel 01', 'EX_USER_CH1', 'Usr', 1),
    83: ('Ext. User Channel 02', 'EX_USER_CH2', 'Usr', 1),
    84: ('Ext. User Channel 03', 'EX_USER_CH3', 'Usr', 1),
    85: ('Ext. User Channel 04', 'EX_USER_CH4', 'Usr', 1),
    86: ('Ext. User Channel 05', 'EX_USER_CH5', 'Usr', 1),
    87: ('Ext. User Channel 06', 'EX_USER_CH6', 'Usr', 1),
    88: ('Ext. User Channel 07', 'EX_USER_CH7', 'Usr', 1),
    89: ('Ext. User Channel 08', 'EX_USER_CH8', 'Usr', 1),
    90: ('Ext. User Channel 09', 'EX_USER_CH9', 'Usr', 1),
    91: ('Ext. User Channel 10', 'EX_USER_CH10', 'Usr', 1),
    92: ('Ext. User Channel 11', 'EX_USER_CH11', 'Usr', 1),
    93: ('Ext. User Channel 12', 'EX_USER_CH12', 'Usr', 1),
    94: ('Ext. User Channel 13', 'EX_USER_CH13', 'Usr', 1),
    95: ('Ext. User Channel 14', 'EX_USER_CH14', 'Usr', 1),
    96: ('Ext. User Channel 15', 'EX_USER_CH15', 'Usr', 1),
    97: ('Ext. User Channel 16', 'EX_USER_CH16', 'Usr', 1),
    98: ('Ext. Output 1 Duty', 'OUT1DUTY', '%', 1),
    99: ('Ext. Output 2 Duty', 'OUT2DUTY', '%', 1),
    100: ('Ext. Output 3 Duty', 'OUT3DUTY', '%', 1),
    101: ('Ext. Output 4 Duty', 'OUT4DUTY', '%', 1),
    102: ('Ext. CB UpTime', 'CB_UPTIME', 's', 0),
    103: ('Ext. CB General Errors', 'CB_GENERR', 'Err', 0),
    104: ('Ext. CB Analog In Errors', 'CB_AV_ERR', 'Err', 0),
    105: ('Ext. CB Dig.In Errors', 'CB_DIG_ERR', 'Err', 0),
    106: ('Ext. CB TC. In Errors', 'CB_TCERR', 'Err', 0),
    107: ('Ext. CB User Ch Errors', 'CB_USRCERR', 'Err', 0),
    108: ('Ext. CB Battery Voltage', 'CB_BATT_V', 'V', 3),
    109: ('Ext. CB 5V Sensor Supply', 'CB_5V_PWR', 'V', 3),
    115: ('NONE', '(null)', '-', 0),
    116: ('Acel. Lateral Y', 'Acc.Lat.', 'g-frc', 2),
    117: ('Acel. Longitudinal X', 'Acc.Long.', 'g-frc', 2),
    118: ('Acel. Vertical Z', 'Acc.Vert.', 'g-frc', 2),
    119: ('Analog In 1', 'IAV1', 'V', 3),
    120: ('Analog In 2', 'IAV2', 'V', 3),
    121: ('Target Lambda', 'Tgt EGO', 'lb', 2),
    122: ('ECU Battery Voltage', 'VBatECU', 'V', 3),
    123: ('Inj. Pulse Width 1', 'IPW1', 'mS', 1),
    124: ('Inj. Pulse 2nd Bank', 'IPW Bank2', 'mS', 3),
    125: ('Duty Inj. 1', 'IJ1 DUTY', '%', 0),
    126: ('Duty Inj. 2', 'IJ2 DUTY', '%', 0),
    127: ('EGO Voltage', 'V_EGO', 'V', 3),
    128: ('ECU Aux 1 Input Voltage', 'AV1 ECU', 'V', 3),
    129: ('ECU Aux 2 Input Voltage', 'AV2 ECU', 'V', 3),
    130: ('GPS - Latitude', 'GPS LAT', 'deg', 6),
    131: ('GPS - Longitude', 'GPS LON', 'deg', 6),
    132: ('GPS - Altitude', 'GPS ALT', 'm', 1),
    133: ('GPS - Speed', 'GPS SPD', 'km/h', 1),
    134: ('GPS - Distance', 'GPS DST', 'm', 2),
    135: ('GPS - UTC Time', 'GPS TIME', 'hhmmss.ss', 2),
    136: ('GPS - UTC Date', 'GPS DATE', 'ddmmyy', 0),
    137: ('GPS - Sats Used', 'GPS SATS', 'Sat', 0),
    138: ('Fuel Pressure TDL', 'Fuel Pr', 'Bar', 2),
    139: ('Oil Pressure TDL', 'Oil Pr', 'Bar', 2),
    140: ('Oil Temp', 'Oil T', 'degC', 1),
    141: ('TDL Battery Voltage', 'VBatTDL', 'V', 3),
    142: ('ECU Total Fuel Trim', 'Total F.Trim', '%', 1),
    143: ('Pump Current RMS', 'IPumpRMS', 'A', 1),
    144: ('Lap Time', 'LapTime', 's', 3),
    145: ('Lap Number', 'LapNr', 'Lap', 0),
    146: ('Gear Position', 'GEAR', 'Pos', 0),
    147: ('Differential', 'Diff Mode', 'Mode', 0),
    148: ('ECU Error Codes - Main', 'Err Code', '-', 0),
    149: ('Cur. Time', 'CurTime', 's', 3),
    150: ('Lap Distance', 'LapDist', 'm', 2),
    151: ('Time Difference', 'DiffTime', 's', 3),
    152: ('Oil Pressure ECU', 'Oil Pr (ECU)', 'Bar', 2),
    153: ('Fuel Pressure ECU', 'Fuel Pr (ECU)', 'Bar', 2),
    154: ('Exhaust Temp', 'Exh T', 'degC', 0),
    155: ('Pedal 1 Position', 'TDP1', '%', 1),
    156: ('Pedal 2 Position', 'TDP2', '%', 1),
    157: ('MDC Diff Current Avg', 'Diff. Cur AV.', 'A', 2),
    158: ('MDC Front Wheels Speed', 'Fr. Wheels Spd', 'km/h', 1),
    159: ('MDC Rear Wheels Speed', 'Re. Wheels Spd', 'km/h', 1),
    160: ('MDC Diff Current Min.', 'Diff Cur Min.', 'A', 2),
    161: ('MDC Yaw Rate', 'Yaw Rate', 'deg/seg', 1),
    162: ('MDC Diff Current Max.', 'Diff Cur Max.', 'A', 2),
    163: ('MDC Hydraulic Pressure', 'Hyd. Pres.', 'kPa', 0),
    164: ('MDC Percent Diff Lock', 'Diff Lock %', '%', 1),
    165: ('MDC Steering Angle', 'Steering Angle', 'deg', 0),
    166: ('MDC Diff Voltage', 'Diff Volt.', 'V', 1),
    167: ('MDC Diff PWM Duty', 'Diff PWM Dty', '%', 1),
    168: ('MDC Front Right Wheel Speed', 'Fr.R Wheel Spd', 'km/h', 1),
    169: ('MDC Front Left Wheel Speed', 'Fr.L Wheel Spd', 'km/h', 1),
    170: ('MDC Slip Ctrl(%) Diff Lock', 'Slip Control', '%', 1),
    171: ('MDC Rear Right Wheel Speed', 'Rear R Wheel Spd', 'km/h', 1),
    172: ('MDC Rear Left Wheel Speed', 'Rear L Wheel Spd', 'km/h', 1),
    173: ('MDC Longitudinal Accel', 'MDC ACC_Y', 'g-frc', 3),
    174: ('MDC Lateral Accel', 'MDC ACC_X', 'g-frc', 3),
    175: ('MDC Vehicle Speed', 'MDC Speed', 'km/h', 1),
    176: ('Dash Exp. Analog 1', 'TDLExp AN1', 'V', 3),
    177: ('Dash Exp. Analog 2', 'TDLExp AN2', 'V', 3),
    178: ('Dash Exp. Analog 3', 'TDLExp AN3', 'V', 3),
    179: ('Dash Exp. Analog 4', 'TDLExp AN4', 'V', 3),
    180: ('Dash Exp. Analog 5', 'TDLExp AN5', 'V', 3),
    181: ('Dash Exp. Analog 6', 'TDLExp AN6', 'V', 3),
    182: ('Dash Exp. Pulse 1 Av.', 'Pulse 1 Av.', 'V', 3),
    183: ('Dash Exp. Pulse 1 Fr.', 'Pulse 1 Fr.', 'Hz', 1),
    184: ('Dash Exp. Pulse 2 Av.', 'Pulse 2 Av.', 'V', 3),
    185: ('Dash Exp. Pulse 2 Fr.', 'Pulse 2 Fr.', 'Hz', 1),
    186: ('Dash Exp. Pulse 3 Av.', 'Pulse 3 Av.', 'V', 3),
    187: ('Dash Exp. Pulse 3 Fr.', 'Pulse 3 Fr.', 'Hz', 1),
    188: ('Dash Exp. Pulse 4 Av.', 'Pulse 4 Av.', 'V', 3),
    189: ('Dash Exp. Pulse 4 Fr.', 'Pulse 4 Fr.', 'Hz', 1),
    190: ('Dash Battery Level', 'Batt Level', '%', 0),
    191: ('Analog In 3', 'IAV3', 'V', 3),
    192: ('Analog In 4', 'IAV4', 'V', 3),
    193: ('Digital Input 1', 'Dig Input 1', 'Hz', 1),
    194: ('Digital Input 2', 'Dig Input 2', 'Hz', 1),
    205: ('GPS - Course Over Ground', 'GPS Course', 'deg', 1),
}


def pid_configuravel(pid: int) -> bool:
    return PID_CFG_BASE <= pid < PID_CFG_BASE + NUM_CANAIS_CFG


def info_pid(pid: int) -> tuple[str, str, str, int] | None:
    if pid_configuravel(pid):
        k = pid - PID_CFG_BASE
        return (f"Canal configurável {k + 1}", f"CFG {k + 1}", "-", 0)
    return PIDS_PROTUNE.get(pid)


def descrever_pid(pid: int) -> str:
    info = info_pid(pid)
    if info is None:
        return f"PID {pid} (desconhecido)"
    nome, _curto, un, dec = info
    if pid_configuravel(pid):
        return f"{pid} · {nome}"
    return f"{pid} · {nome} ({un}, {dec} casa{'s' if dec != 1 else ''})"


# ------------------------------------------------------- o que o expansor envia
# Grandeza do valor de 16 bits que o firmware põe no quadro, por fonte.
TENSAO, TEMPERATURA, FREQUENCIA, TERMOPAR = "tensao", "temperatura", "frequencia", "termopar"
NOMES_GRANDEZA = {TENSAO: "Tensão (contagem do ADC)", TEMPERATURA: "Temperatura (°C × 10)",
                  FREQUENCIA: "Frequência (Hz × 10)", TERMOPAR: "Termopar (°C × 4)"}
# Unidade "natural" de cada grandeza e as unidades de PID em que ela faz sentido.
UNIDADES_ACEITAS = {TENSAO: ("V", "mV"), TEMPERATURA: ("degC",), FREQUENCIA: ("Hz",),
                    TERMOPAR: ("degC",)}
# PIDs sugeridos (livres na ECU Master), na ordem de preferência.
PIDS_SUGERIDOS = {
    TENSAO: list(range(52, 60)),                         # Ext. Analog Input 1..8
    TEMPERATURA: [74, 75, 76, 77, 78, 79, 140, 154],     # Ext. Tc Temp 1..6, Oil Temp, Exhaust
    FREQUENCIA: [60, 61, 62, 63, 183, 185, 187, 189],    # Ext. Digital Freq 1..4, Dash Exp Pulse Fr
    TERMOPAR: [74, 75, 76, 77, 78, 79, 154],
}
# Fator exato contagem -> mV no pino do conector (divisor 24,9k/33,2k, VREF 3,3 V):
#   mV = contagem / 4095 × 3300 × 58,1 / 33,2 = contagem × 55/39  (as contas fecham
#   exatamente: 191730/135954 simplifica para 55/39 = 1,410256...).
MV_POR_CONTAGEM = Fraction(55, 39)


def grandeza_da_fonte(cfg: P.Config, fonte: int) -> str | None:
    if fonte == P.FONTE_TERMOPAR:
        return TERMOPAR
    if 0 <= fonte < P.NUM_ENTRADAS:
        conv = cfg.conversao[fonte]
        if conv == P.CONV_FREQUENCIA:
            return FREQUENCIA
        if conv == P.CONV_NENHUMA:
            return TENSAO
        return TEMPERATURA                 # NTC fixo ou tabela: °C × 10
    return None


def tipo_cmc(grandeza: str) -> int:
    """Temperaturas podem ser negativas (e o termopar manda int16): signed int."""
    return TIPO_S16 if grandeza in (TEMPERATURA, TERMOPAR) else TIPO_U16


def escala(grandeza: str, pid: int) -> tuple[int, int] | None:
    """(MULT, DIV) para o PID mostrar a grandeza certa, ou None se a unidade não casa."""
    info = info_pid(pid)
    if info is None or pid_configuravel(pid):
        return None
    _n, _c, un, dec = info
    if un not in UNIDADES_ACEITAS[grandeza]:
        return None
    potencia = Fraction(10) ** dec
    if grandeza == TENSAO:
        f = MV_POR_CONTAGEM * potencia / (1000 if un == "V" else 1)
    elif grandeza in (TEMPERATURA, FREQUENCIA):
        f = potencia / 10
    else:                                  # TERMOPAR: 1 unidade = 0,25 °C
        f = potencia / 4
    return f.numerator, f.denominator


def pids_compativeis(grandeza: str) -> list[int]:
    return [pid for pid in sorted(PIDS_PROTUNE) if escala(grandeza, pid) is not None]


def fontes_mapeadas(cfg: P.Config) -> list[tuple[int, int, int]]:
    """(quadro, slot, fonte) de todos os slots ocupados em quadros habilitados."""
    r = []
    for q in range(P.NUM_QUADROS):
        if cfg.can_id_tx[q] == P.CAN_ID_DESABILITADO:
            continue
        for s in range(P.SLOTS_POR_QUADRO):
            fonte = cfg.mapa[q][s]
            if fonte != P.FONTE_VAZIO:
                r.append((q, s, fonte))
    return r


def sugerir_destinos(cfg: P.Config, ocupados: set[int] = frozenset(),
                     atuais: dict[int, int] | None = None) -> dict[int, int]:
    """PID de destino para cada fonte mapeada. Mantém escolhas atuais que ainda servem."""
    atuais = atuais or {}
    usados = set(ocupados)
    r: dict[int, int] = {}
    fontes = []
    for _q, _s, fonte in fontes_mapeadas(cfg):
        if fonte not in fontes:
            fontes.append(fonte)
    for fonte in fontes:                   # 1º: preserva o que o usuário escolheu
        g = grandeza_da_fonte(cfg, fonte)
        pid = atuais.get(fonte)
        if pid is not None and pid not in usados and escala(g, pid) is not None:
            r[fonte] = pid
            usados.add(pid)
    for fonte in fontes:
        if fonte in r:
            continue
        g = grandeza_da_fonte(cfg, fonte)
        for pid in PIDS_SUGERIDOS[g] + pids_compativeis(g):
            if pid not in usados and escala(g, pid) is not None:
                r[fonte] = pid
                usados.add(pid)
                break
    return r


# ----------------------------------------------------------------------------- .cmc
@dataclass
class CanalCMC:
    canid: int
    offset: int
    tipo: int
    pid: int
    vmask: int = 65535
    mult: int = 1
    div: int = 1
    adder: int = 0
    vdef: int = 0
    csize: int = 0
    cid: int = 0
    cmask: int = 255

    CHAVES = ("CANID", "CSIZE", "CID", "CMASK", "OFFSET", "TIPO", "VMASK", "MULT", "DIV",
              "ADDER", "VDEF", "PID")

    def linhas(self) -> list[str]:
        v = [self.canid, self.csize, self.cid, self.cmask, self.offset, self.tipo, self.vmask,
             self.mult, self.div, self.adder, self.vdef, self.pid]
        return [f"{k}={x}" for k, x in zip(self.CHAVES, v)]

    @classmethod
    def de_dict(cls, d: dict[str, str]) -> "CanalCMC":
        g = lambda k, padrao=0: int(d.get(k, padrao))      # noqa: E731
        return cls(canid=g("CANID"), offset=g("OFFSET"), tipo=g("TIPO"), pid=g("PID"),
                   vmask=g("VMASK", 65535), mult=g("MULT", 1), div=g("DIV", 1), adder=g("ADDER"),
                   vdef=g("VDEF"), csize=g("CSIZE"), cid=g("CID"), cmask=g("CMASK", 255))


def _secoes(texto: str) -> list[tuple[str, list[tuple[str, str]]]]:
    """Lê um INI preservando a ordem e as linhas (chave, valor) de cada seção."""
    r: list[tuple[str, list[tuple[str, str]]]] = []
    for linha in texto.replace("\r\n", "\n").split("\n"):
        linha = linha.strip()
        if not linha:
            continue
        m = re.fullmatch(r"\[(.+)\]", linha)
        if m:
            r.append((m.group(1), []))
        elif "=" in linha and r:
            k, v = linha.split("=", 1)
            r[-1][1].append((k.strip(), v.strip()))
    return r


@dataclass
class ArquivoCMC:
    nome: str = "SensorModule"
    formato: int = 11
    comvel: int = 500
    timeout: int = 500
    seq: list[tuple[str, list[tuple[str, str]]]] = field(default_factory=lambda: [
        ("SEQ0", [("SEQ_ID", "0"), ("SEQ_MASK", "0000000000000000"), ("RESET", "0000000000000000")])])
    canais: list[CanalCMC] = field(default_factory=list)

    @classmethod
    def ler(cls, texto: str) -> "ArquivoCMC":
        secoes = _secoes(texto)
        if not secoes or secoes[0][0] != "CANCFG":
            raise ValueError("não parece um arquivo .cmc do ProTune (falta a seção [CANCFG])")
        cab = dict(secoes[0][1])
        arq = cls(nome=cab.get("PNAME", ""), formato=int(cab.get("FORMAT", 11)),
                  comvel=int(cab.get("COMVEL", 500)), timeout=int(cab.get("TIMEOUT", 500)),
                  seq=[], canais=[])
        for nome, itens in secoes[1:]:
            if nome.startswith("SEQ"):
                arq.seq.append((nome, itens))
            elif re.fullmatch(r"CANC\d+", nome):
                arq.canais.append(CanalCMC.de_dict(dict(itens)))
        return arq

    def texto(self) -> str:
        ls = ["[CANCFG]", f"PNAME={self.nome}", f"FORMAT={self.formato}", f"COMVEL={self.comvel}",
              f"TIMEOUT={self.timeout}", ""]
        for nome, itens in self.seq:
            ls += [f"[{nome}]"] + [f"{k}={v}" for k, v in itens] + [""]
        for i, c in enumerate(self.canais):
            ls += [f"[CANC{i}]"] + c.linhas() + [""]
        return "\r\n".join(ls)

    def pids_usados(self) -> set[int]:
        return {c.pid for c in self.canais}

    def ids_usados(self) -> set[int]:
        return {c.canid for c in self.canais}


def canais_do_expansor(cfg: P.Config, destinos: dict[int, int]) -> tuple[list[CanalCMC], list[str]]:
    canais: list[CanalCMC] = []
    avisos: list[str] = []
    for q, s, fonte in fontes_mapeadas(cfg):
        g = grandeza_da_fonte(cfg, fonte)
        pid = destinos.get(fonte)
        nome = P.nome_fonte(fonte)
        if pid is None:
            avisos.append(f"{nome}: sem PID de destino; ficou fora do arquivo.")
            continue
        esc = escala(g, pid)
        if esc is None:
            avisos.append(f"{nome}: o PID {pid} não tem unidade compatível com "
                          f"{NOMES_GRANDEZA[g].lower()}; ficou fora do arquivo.")
            continue
        canais.append(CanalCMC(canid=cfg.can_id_tx[q], offset=2 * s, tipo=tipo_cmc(g), pid=pid,
                               mult=esc[0], div=esc[1]))
    return canais, avisos


def gerar_cmc(cfg: P.Config, destinos: dict[int, int], base: ArquivoCMC | None = None,
              nome: str = "") -> tuple[ArquivoCMC, list[str]]:
    """Junta os canais da ECU (base, opcional) com os do expansor.

    Da base são descartados os canais nos IDs CAN do expansor (sobra de uma versão
    anterior do arquivo), para o resultado nunca ter o expansor em dobro."""
    novos, avisos = canais_do_expansor(cfg, destinos)
    ids_exp = {i for i in cfg.can_id_tx if i != P.CAN_ID_DESABILITADO}
    if base is not None:
        arq = ArquivoCMC(nome=nome or base.nome, formato=base.formato, comvel=base.comvel,
                         timeout=base.timeout, seq=list(base.seq), canais=[])
        removidos = [c for c in base.canais if c.canid in ids_exp]
        arq.canais = [c for c in base.canais if c.canid not in ids_exp]
        if removidos:
            avisos.append(f"{len(removidos)} canal(is) que já estavam nos IDs do expansor "
                          f"({', '.join(f'0x{i:03X}' for i in sorted({c.canid for c in removidos}))}) "
                          "no arquivo base foram substituídos.")
        if base.comvel != cfg.can_bitrate_kbps:
            avisos.append(f"A ECU está a {base.comvel} kbps e o expansor a {cfg.can_bitrate_kbps} kbps: "
                          "no mesmo barramento precisam ser iguais.")
        ecu = {c.pid: c for c in arq.canais}
        for c in novos:
            if c.pid in ecu:
                avisos.append(f"O PID {c.pid} já recebe dado da ECU (ID 0x{ecu[c.pid].canid:03X}); "
                              "escolha outro para não brigarem.")
        for c in arq.canais:
            if pid_configuravel(c.pid):
                avisos.append(f"O arquivo base manda o ID 0x{c.canid:03X} byte {c.offset} para o PID "
                              f"{c.pid}, que é a saída do canal configurável {c.pid - PID_CFG_BASE + 1}. "
                              "Se esse canal estiver ligado no .INI, os dois brigam pelo valor.")
    else:
        arq = ArquivoCMC(nome=nome or "SensorModule", comvel=cfg.can_bitrate_kbps)
    arq.canais += novos
    repetidos = {c.pid for c in novos if sum(1 for d in novos if d.pid == c.pid) > 1}
    for pid in sorted(repetidos):
        avisos.append(f"O PID {pid} recebe mais de um valor do expansor.")
    return arq, avisos


# -------------------------------------------------------------- canais configuráveis
@dataclass
class CanalConfiguravel:
    nome: str
    curto: str
    unidade: str
    decimais: int
    pid_origem: int
    refs: list[int]
    alvos: list[int]
    habilitado: bool = True

    def erros(self) -> list[str]:
        e = []
        if not self.nome.strip():
            e.append("nome vazio")
        if not self.curto.strip():
            e.append("nome curto vazio")
        if not self.unidade.strip():
            e.append("unidade vazia")
        if not 2 <= len(self.refs) <= PONTOS_CFG or len(self.refs) != len(self.alvos):
            e.append("a tabela precisa de 2 a 11 pontos")
        elif any(b <= a for a, b in zip(self.refs, self.refs[1:])):
            e.append("as referências precisam ser crescentes")
        if not 0 <= self.decimais <= 3:
            e.append("casas decimais de 0 a 3")
        return e


def canal_identidade(nome: str, curto: str, grandeza: str, pid_origem: int) -> CanalConfiguravel:
    """Só dá nome: a saída é o próprio valor do PID de origem (dois pontos, reta y = x)."""
    _n, _c, un, dec = info_pid(pid_origem)
    faixa = {TENSAO: (0, 6), TEMPERATURA: (-50, 300), FREQUENCIA: (0, 5000),
             TERMOPAR: (0, 1300)}[grandeza]
    pts = [round(v * 10 ** dec) for v in faixa]
    unidade = {"degC": "°C"}.get(un, un)
    return CanalConfiguravel(nome, curto, unidade, dec, pid_origem, pts, list(pts))


def canal_linear(nome: str, curto: str, unidade: str, decimais: int, pid_origem: int,
                 x1: float, y1: float, x2: float, y2: float) -> CanalConfiguravel:
    """Reta por dois pontos, com x na unidade do PID de origem (ex.: 0,5 V -> 0 bar)."""
    dec_origem = info_pid(pid_origem)[3]
    pts = sorted([(x1, y1), (x2, y2)])
    return CanalConfiguravel(nome, curto, unidade, decimais, pid_origem,
                             [round(x * 10 ** dec_origem) for x, _ in pts],
                             [round(y * 10 ** decimais) for _, y in pts])


def ler_canais_configuraveis(texto_ini: str) -> list[CanalConfiguravel | None]:
    r: list[CanalConfiguravel | None] = [None] * NUM_CANAIS_CFG
    for nome, itens in _secoes(texto_ini):
        m = re.fullmatch(r"PIDCFG(\d+)", nome)
        if not m or int(m.group(1)) >= NUM_CANAIS_CFG:
            continue
        d = dict(itens)
        refs = [int(d.get(f"REF_{i}", 0)) for i in range(PONTOS_CFG)]
        alvos = [int(d.get(f"ALVO_{i}", 0)) for i in range(PONTOS_CFG)]
        n = PONTOS_CFG                        # pontos finais zerados = não usados
        while n > 0 and refs[n - 1] == 0 and alvos[n - 1] == 0:
            n -= 1
        r[int(m.group(1))] = CanalConfiguravel(
            d.get("NAME", ""), d.get("SNAME", ""), d.get("UNIT", ""), int(d.get("DECPOINT", 0)),
            int(d.get("PID", PID_NENHUM)), refs[:n], alvos[:n], d.get("ENABLE", "0") == "1")
    return r


def _linhas_pidcfg(k: int, c: CanalConfiguravel | None) -> list[str]:
    ls = [f"[PIDCFG{k}]"]
    if c is None or not c.habilitado:        # mesmo formato que o editor grava num slot vazio
        ls += ["DECPOINT=0", "USERSTEP=0", f"PID={PID_NENHUM}"]
        ls += [f"REF_{i}=0" for i in range(PONTOS_CFG)] + [f"ALVO_{i}=0" for i in range(PONTOS_CFG)]
        return ls + ["ENABLE=0"]
    refs = c.refs + [0] * (PONTOS_CFG - len(c.refs))
    alvos = c.alvos + [0] * (PONTOS_CFG - len(c.alvos))
    ls += [f"NAME={c.nome}", f"SNAME={c.curto}", f"UNIT={c.unidade}", f"DECPOINT={c.decimais}",
           "USERSTEP=0", f"PID={c.pid_origem}"]
    ls += [f"REF_{i}={v}" for i, v in enumerate(refs)] + [f"ALVO_{i}={v}" for i, v in enumerate(alvos)]
    return ls + ["ENABLE=1"]


def escrever_canais_configuraveis(texto_ini: str, canais: dict[int, CanalConfiguravel | None]) -> str:
    """Troca só as seções [PIDCFGk] pedidas; o resto do arquivo sai byte a byte igual."""
    linhas = texto_ini.split("\r\n") if "\r\n" in texto_ini else texto_ini.split("\n")
    sep = "\r\n" if "\r\n" in texto_ini else "\n"
    saida: list[str] = []
    i = 0
    vistos: set[int] = set()
    while i < len(linhas):
        m = re.fullmatch(r"\[PIDCFG(\d+)\]", linhas[i].strip())
        if m and int(m.group(1)) in canais:
            k = int(m.group(1))
            vistos.add(k)
            j = i + 1
            while j < len(linhas) and not linhas[j].strip().startswith("["):
                j += 1
            # mantém as linhas em branco que separavam a seção da próxima
            brancos = 0
            while j - brancos - 1 > i and not linhas[j - brancos - 1].strip():
                brancos += 1
            saida += _linhas_pidcfg(k, canais[k]) + [""] * brancos
            i = j
            continue
        saida.append(linhas[i])
        i += 1
    faltando = set(canais) - vistos
    if faltando:
        raise ValueError("o arquivo não tem as seções " + ", ".join(f"[PIDCFG{k}]" for k in sorted(faltando))
                         + "; abra e salve o projeto no Dash Editor antes")
    return sep.join(saida)


def alocar_canais_configuraveis(existentes: list[CanalConfiguravel | None],
                                pedidos: list[CanalConfiguravel]) -> tuple[dict[int, CanalConfiguravel], list[str]]:
    """Escolhe o slot de cada canal com nome: reaproveita o slot que já lê o mesmo PID
    de origem (exportação anterior), senão usa um desligado. Nunca sobrescreve um canal
    ligado de outra coisa."""
    r: dict[int, CanalConfiguravel] = {}
    erros: list[str] = []
    livres = [k for k, c in enumerate(existentes) if c is None or not c.habilitado]
    for ped in pedidos:
        k = next((k for k, c in enumerate(existentes)
                  if c is not None and c.habilitado and c.pid_origem == ped.pid_origem and k not in r), None)
        if k is None:
            k = next((k for k in livres if k not in r), None)
        if k is None:
            erros.append(f"Não há canal configurável livre para \"{ped.nome}\" (a dash tem só 10). "
                         "Desligue algum no Dash Editor e tente de novo.")
            continue
        r[k] = ped
    return r, erros
