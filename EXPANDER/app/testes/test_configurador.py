"""
Testes do Configurador (rodam sem placa).

    cd app
    .venv\\Scripts\\python -m unittest discover -s testes -v
"""

import os
import re
import struct
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")   # permite testar a janela sem monitor

from configurador import protocolo as P
from configurador import protune as PT
from configurador.conexao import Configurador, ErroConexao
from configurador.simulador import PlacaSimulada


class TestProtocolo(unittest.TestCase):
    def test_padrao_bate_com_firmware(self):
        # 0x7F43A0D6 é o CRC que o firmware 2.1 (Config_Padrao) calcula; conferido
        # compilando config.c no PC e com tools/gerar_config.py.
        b = P.Config.padrao().para_bytes()
        self.assertEqual(len(b), 96)
        self.assertEqual(b[:4], b"SCFG")
        self.assertEqual(struct.unpack("<I", b[-4:])[0], 0x7F43A0D6)
        # Formato antigo (firmware 2.0): mesmo conteúdo com versão 1 -> CRC da v2.0
        self.assertEqual(struct.unpack("<I", P.Config.padrao().para_bytes(1)[-4:])[0], 0x870C78FD)

    def test_ida_e_volta(self):
        cfg = P.Config.padrao()
        cfg.can_id_tx = [0x100, P.CAN_ID_DESABILITADO, 0x7FF]
        cfg.can_bitrate_kbps = 1000
        cfg.periodo_envio_ms = 50
        cfg.usar_termopar = False
        cfg.filtro[9] = P.FILTRO_SLEW_RATE
        cfg.param_filtro[9] = 4095
        cfg.mapa[0] = [9, P.FONTE_TERMOPAR, P.FONTE_VAZIO, 0]
        cfg.conversao[2] = P.CONV_NTC_MTE4053
        self.assertEqual(P.Config.de_bytes(cfg.para_bytes()), cfg)
        self.assertEqual(P.Config.de_dict(cfg.para_dict()), cfg)

    def test_rejeita_corrompido(self):
        b = bytearray(P.Config.padrao().para_bytes())
        b[10] ^= 1
        with self.assertRaises(P.ErroProtocolo):
            P.Config.de_bytes(bytes(b))
        with self.assertRaises(P.ErroProtocolo):
            P.Config.de_bytes(b"\xFF" * 96)

    def test_validacao_igual_ao_firmware(self):
        # Mesmos casos testados no config.c compilado no PC.
        casos = [
            ("filtro", lambda c: c.filtro.__setitem__(3, 7), False),
            ("bitrate", lambda c: setattr(c, "can_bitrate_kbps", 300), False),
            ("id 0x800", lambda c: c.can_id_tx.__setitem__(1, 0x800), False),
            ("desligado", lambda c: c.can_id_tx.__setitem__(1, 0xFFFF), True),
            ("fonte 11", lambda c: c.mapa[0].__setitem__(0, 11), False),
            ("slew 0", lambda c: c.param_filtro.__setitem__(0, 0), False),
            ("periodo", lambda c: setattr(c, "periodo_envio_ms", 10001), False),
        ]
        for nome, mudar, valido in casos:
            with self.subTest(nome):
                c = P.Config.padrao()
                mudar(c)
                self.assertEqual(c.erros() == [], valido)

    def test_config_v1_continua_legivel(self):
        cfg = P.Config.padrao()
        cfg.can_id_tx[0] = 0x321
        v1 = cfg.para_bytes(P.CONFIG_VERSAO_ANTIGA)
        self.assertEqual(P.Config.de_bytes(v1), cfg)       # conversão = nenhuma
        cfg.conversao[0] = P.CONV_NTC_MTE4053
        with self.assertRaises(ValueError):                # v1 não tem onde guardar conversão
            cfg.para_bytes(P.CONFIG_VERSAO_ANTIGA)

    def test_json_com_nome_antigo_slew_passo(self):
        d = P.Config.padrao().para_dict()
        d["slew_passo"] = d.pop("param_filtro")
        d["slew_passo"][0] = 77
        self.assertEqual(P.Config.de_dict(d).param_filtro[0], 77)

    def test_kalman_e_pulsos_validos(self):
        c = P.Config.padrao()
        c.filtro[0] = P.FILTRO_KALMAN
        c.conversao[4] = P.CONV_FREQUENCIA
        self.assertEqual(c.erros(), [])
        self.assertEqual(P.Config.de_bytes(c.para_bytes()), c)

    def test_can_no_maximo_100_hz(self):
        c = P.Config.padrao()
        for ms, ok in [(0, True), (10, True), (9, False), (5, False), (100, True), (10000, True), (10001, False)]:
            with self.subTest(ms=ms):
                c.periodo_envio_ms = ms
                self.assertEqual(c.erros() == [], ok)

    def test_exibicao(self):
        self.assertEqual(P.valor_exibicao(P.CONV_FREQUENCIA, 1234), ("123.4", "Hz", False))
        self.assertEqual(P.valor_exibicao(P.CONV_NENHUMA, 812), ("812", "ADC", False))
        self.assertEqual(P.valor_exibicao(P.CONV_NTC_MTE4053, 2756), ("20.0", "°C", False))
        self.assertEqual(P.frequencia_maxima_pulso(1200), 300)
        self.assertEqual(P.frequencia_maxima_pulso(4800), 1200)

    def test_json_antigo_sem_conversao(self):
        d = P.Config.padrao().para_dict()
        del d["conversao"]
        self.assertEqual(P.Config.de_dict(d).conversao, [0] * 10)

    def test_avisos(self):
        c = P.Config.padrao()
        self.assertEqual(c.avisos(), [])
        c.can_id_tx[1] = P.CAN_ID_DESABILITADO
        self.assertTrue(any("Input 5" in a for a in c.avisos()))


class TestConversaoNTC(unittest.TestCase):
    """O app precisa mostrar exatamente o número que a placa envia."""

    def test_tabela_do_app_igual_a_do_firmware(self):
        # Lê os pontos direto do .h gerado para o firmware e compara com tabelas_ntc.py.
        h = (Path(__file__).resolve().parents[2] / "Core" / "Inc" / "tabela_ntc_mte4053.h").read_text(encoding="utf-8")
        pontos_c = [(int(a), int(b)) for a, b in re.findall(r"\{\s*(\d+),\s*(-?\d+)\s*\}", h)]
        curto = int(re.search(r"LIMITE_CURTO\s+(\d+)u", h).group(1))
        aberto = int(re.search(r"LIMITE_ABERTO\s+(\d+)u", h).group(1))
        from configurador.tabelas_ntc import TABELAS
        _, pontos_py, curto_py, aberto_py = TABELAS[P.CONV_NTC_MTE4053]
        self.assertEqual(pontos_c, pontos_py)
        self.assertEqual((curto, aberto), (curto_py, aberto_py))

    def test_pontos_e_interpolacao(self):
        conv = P.CONV_NTC_MTE4053
        self.assertEqual(P.converter(conv, 2756), 200)            # ponto da tabela: 20,0 °C
        self.assertEqual(P.converter(conv, 3142), 0)              # 0,0 °C
        self.assertEqual(P.converter(conv, 3300), 0)              # abaixo de 0 °C: limita em 0
        # Entre 2482 (30,0 °C) e 2756 (20,0 °C): 300 + (118 * -100) / 274 = 300 - 43 (trunca p/ zero)
        self.assertEqual(P.converter(conv, 2600), 257)
        self.assertEqual(P.converter(conv, 3418), P.NTC_ABERTO)   # fio solto
        self.assertEqual(P.converter(conv, 69), P.NTC_CURTO)      # curto com GND
        self.assertEqual(P.converter(conv, 200), 1200)            # mais quente que a tabela: limita
        self.assertEqual(P.converter(P.CONV_NENHUMA, 1234), 1234)
        self.assertAlmostEqual(P.temperatura_c(conv, 2600), 25.7)
        self.assertIsNone(P.temperatura_c(conv, 4000))
        self.assertEqual(P.falha_ntc(conv, 4000), "aberto")

    def test_monotonica(self):
        # Mais contagem = mais frio, sempre (entre os limites de falha).
        conv = P.CONV_NTC_MTE4053
        v = [P.converter(conv, c) for c in range(70, 3418)]
        self.assertTrue(all(a >= b for a, b in zip(v, v[1:])))


class TestConector(unittest.TestCase):
    """Face do DT13-12PA: orientação conferida no desenho da TE e pinout do relatório."""

    def test_pinout_do_relatorio(self):
        from configurador.conector import PINOS
        # Relatório: 1-4 NTC1-4, 5 S5, 6 S6, 7 S10, 8 S9, 9 S8, 10 S7, 11 VCC, 12 GND
        esperado = {1: 0, 2: 1, 3: 2, 4: 3, 5: 4, 6: 5, 7: 9, 8: 8, 9: 7, 10: 6, 11: "vcc", 12: "gnd"}
        self.assertEqual(PINOS, esperado)

    def test_numeracao_em_u(self):
        from configurador.conector import posicao_do_pino
        self.assertEqual(posicao_do_pino(1), (0, 5))    # esquerda, embaixo
        self.assertEqual(posicao_do_pino(6), (0, 0))    # esquerda, em cima
        self.assertEqual(posicao_do_pino(7), (1, 0))    # direita, em cima (ao lado do 6)
        self.assertEqual(posicao_do_pino(12), (1, 5))   # direita, embaixo (ao lado do 1)


class TestTabelasPersonalizadas(unittest.TestCase):
    from configurador.tabelas_ntc import CURVA_MTE4053 as CURVA

    def tearDown(self):
        P.definir_tabelas_da_placa({})

    def test_conta_igual_ao_gerador_do_firmware(self):
        from configurador.tabelas import TabelaPersonalizada
        from configurador.tabelas_ntc import TABELAS
        pontos, _, _ = TabelaPersonalizada("x", self.CURVA).calcular()
        self.assertEqual(pontos, TABELAS[P.CONV_NTC_MTE4053][1])

    def test_ida_e_volta_e_validacao(self):
        from configurador.tabelas import TabelaPersonalizada, validar_bytes
        t = TabelaPersonalizada("Oleo", self.CURVA)
        b = t.para_bytes()
        self.assertEqual(len(b), 1024)
        self.assertTrue(validar_bytes(b))
        self.assertEqual(TabelaPersonalizada.de_bytes(b), t)
        self.assertIsNone(TabelaPersonalizada.de_bytes(bytes([0xFF]) * 1024))        # slot vazio
        ruim = bytearray(b); ruim[50] ^= 1
        self.assertFalse(validar_bytes(bytes(ruim)))

    def test_erros_para_o_usuario(self):
        from configurador.tabelas import TabelaPersonalizada
        casos = [
            TabelaPersonalizada("", self.CURVA),                          # sem nome
            TabelaPersonalizada("Óleo", self.CURVA),                      # acento
            TabelaPersonalizada("x", [(0, 5700)]),                        # 1 ponto
            TabelaPersonalizada("x", [(0, 5700), (0, 3000)]),             # temperatura repetida
            TabelaPersonalizada("x", [(0, 5700), (1, 5701)]),             # mesma leitura no ADC
            TabelaPersonalizada("x", [(0, 5700), (10, -5)]),              # resistência negativa
            TabelaPersonalizada("x", [(-40, 5e6), (0, 5700)]),            # alta demais: igual a fio solto
        ]
        for t in casos:
            with self.subTest(t=t):
                self.assertNotEqual(t.erros(), [])

    def test_registro_e_conversao(self):
        from configurador.tabelas import TabelaPersonalizada
        P.definir_tabelas_da_placa({3: TabelaPersonalizada("Oleo", self.CURVA).para_registro()})
        codigo = P.CONV_TABELA_BASE + 3
        self.assertIn("Oleo", P.nome_conversao(codigo))
        self.assertEqual(P.valor_exibicao(codigo, 2756), ("20.0", "°C", False))
        c = P.Config.padrao(); c.conversao[0] = codigo
        self.assertEqual(c.erros(), [])
        P.definir_tabelas_da_placa({})
        self.assertEqual(P.valor_exibicao(codigo, 2337)[1], "tabela vazia")
        self.assertTrue(any("vazia na placa" in a for a in c.avisos()))

    def test_taxa_de_amostragem_na_config(self):
        c = P.Config.padrao()
        for hz, ok in [(0, True), (50, False), (100, True), (5000, True), (6000, True), (6001, False)]:
            with self.subTest(hz=hz):
                c.taxa_amostragem_hz = hz
                self.assertEqual(c.erros() == [], ok)
        c.taxa_amostragem_hz = 4800
        self.assertEqual(P.Config.de_bytes(c.para_bytes()).taxa_amostragem_hz, 4800)


class TestSimulador(unittest.TestCase):
    def setUp(self):
        self.placa = PlacaSimulada()
        self.conf = Configurador(self.placa)

    def test_placa_nova_usa_padrao(self):
        vivo = self.conf.ler_ao_vivo()
        self.assertEqual(vivo.config_origem, 0)
        self.assertEqual(vivo.cfg_ativa, P.Config.padrao())
        self.assertEqual(vivo.versao_firmware_texto, "2.3.1")

    def test_gravar_e_restaurar(self):
        cfg = P.Config.padrao()
        cfg.can_id_tx = [0x500, 0x501, P.CAN_ID_DESABILITADO]
        cfg.mapa[1] = [4, 5, 6, P.FONTE_TERMOPAR]
        vivo = self.conf.gravar_config(cfg)
        self.assertEqual(vivo.config_origem, 1)
        self.assertEqual(vivo.cfg_ativa, cfg)
        self.assertEqual(bytes(self.placa.flash[:96]), cfg.para_bytes())
        self.assertEqual(self.placa.reinicios, 1)

        vivo = self.conf.restaurar_padrao()
        self.assertEqual(vivo.config_origem, 0)
        self.assertEqual(vivo.cfg_ativa, P.Config.padrao())

    def test_gravar_conversao(self):
        cfg = P.Config.padrao()
        cfg.conversao[:4] = [P.CONV_NTC_MTE4053] * 4
        vivo = self.conf.gravar_config(cfg)
        self.assertEqual(vivo.cfg_ativa.conversao[:5], [1, 1, 1, 1, 0])

    def test_firmware_2_1_recusa_kalman_e_pulsos(self):
        conf = Configurador(PlacaSimulada(versao_firmware=0x00020100))
        vivo = conf.ler_ao_vivo()                                 # área ao vivo v1 (244 bytes)
        self.assertEqual(vivo.taxa_amostragem_hz, 0)
        cfg = P.Config.padrao()
        cfg.filtro[0] = P.FILTRO_KALMAN
        with self.assertRaises(ErroConexao):
            conf.gravar_config(cfg)
        cfg = P.Config.padrao()
        cfg.conversao[4] = P.CONV_FREQUENCIA
        with self.assertRaises(ErroConexao):
            conf.gravar_config(cfg)

    def test_firmware_2_2_informa_amostragem(self):
        vivo = self.conf.ler_ao_vivo()
        self.assertEqual((vivo.taxa_amostragem_hz, vivo.taxa_maxima_hz, vivo.amostras_por_bloco),
                         (1200, 14286, 12))
        self.assertTrue(0 < vivo.carga_media_permil < vivo.carga_pico_permil < P.CARGA_ALERTA_PERMIL)
        cfg = P.Config.padrao()
        cfg.conversao[4] = P.CONV_FREQUENCIA
        cfg.filtro[5] = P.FILTRO_KALMAN
        vivo = self.conf.gravar_config(cfg)
        self.assertEqual(vivo.cfg_ativa, cfg)
        self.assertTrue(200 <= vivo.sensores[4] <= 1800)          # simulador: 20..180 Hz em décimos

    def test_tabela_na_placa_e_espelho_can(self):
        import struct
        from configurador.tabelas import TabelaPersonalizada
        t = TabelaPersonalizada("Oleo", TestTabelasPersonalizadas.CURVA)
        self.conf.gravar_tabela(5, t)
        lidas = self.conf.ler_tabelas()
        self.assertEqual(lidas[5], t)
        P.definir_tabelas_da_placa({5: t.para_registro()})
        try:
            cfg = P.Config.padrao(); cfg.conversao[0] = P.CONV_TABELA_BASE + 5
            vivo = self.conf.gravar_config(cfg)
            esp = self.conf.ler_espelho()
            self.assertEqual(esp.quadros[0].can_id, 0x466)
            enviado = struct.unpack(">h", esp.quadros[0].dados[:2])[0]
            self.assertAlmostEqual(enviado, P.converter(P.CONV_TABELA_BASE + 5, vivo.sensores[0]), delta=40)
        finally:
            P.definir_tabelas_da_placa({})
        self.conf.apagar_tabela(5)
        self.assertIsNone(self.conf.ler_tabelas()[5])

    def test_firmware_2_2_recusa_tabela_e_taxa(self):
        from configurador.tabelas import TabelaPersonalizada
        conf = Configurador(PlacaSimulada(versao_firmware=0x00020200))
        with self.assertRaises(ErroConexao):
            conf.gravar_tabela(0, TabelaPersonalizada("x", TestTabelasPersonalizadas.CURVA))
        cfg = P.Config.padrao(); cfg.taxa_amostragem_hz = 2400
        with self.assertRaises(ErroConexao):
            conf.gravar_config(cfg)

    def test_taxa_pelo_app(self):
        cfg = P.Config.padrao(); cfg.taxa_amostragem_hz = 2400
        vivo = self.conf.gravar_config(cfg)
        self.assertEqual((vivo.taxa_amostragem_hz, vivo.amostras_por_bloco), (2400, 24))

    def test_firmware_2_0(self):
        conf = Configurador(PlacaSimulada(versao_firmware=0x00020000))
        cfg = P.Config.padrao()
        cfg.can_id_tx[0] = 0x400
        conf.gravar_config(cfg)                                   # sem conversão: grava em v1
        self.assertEqual(struct.unpack("<H", bytes(conf.placa.flash[4:6]))[0], 1)
        cfg.conversao[0] = P.CONV_NTC_MTE4053
        with self.assertRaises(ErroConexao):                      # com conversão: recusa
            conf.gravar_config(cfg)

    def test_placa_recusa_config_invalida(self):
        ruim = bytearray(P.Config.padrao().para_bytes())
        ruim[-1] ^= 0xFF                                     # CRC errado
        self.placa.escrever(P.LIVE_RAM_ENDERECO + P.OFF_LIVE_CFG_PENDENTE, bytes(ruim))
        res = self.conf._enviar_comando(P.CMD_SALVAR_CONFIG)
        self.assertEqual(res, 2)
        self.assertEqual(self.placa.reinicios, 0)
        self.assertEqual(bytes(self.placa.flash[:4]), b"\xFF" * 4)   # flash intocada

    def test_flash_corrompida_volta_ao_padrao(self):
        lixo = bytearray(P.Config.padrao().para_bytes())
        lixo[20] = 9
        placa = PlacaSimulada(flash_inicial=bytes(lixo))
        vivo = Configurador(placa).ler_ao_vivo()
        self.assertEqual(vivo.config_origem, 2)
        self.assertEqual(vivo.cfg_ativa, P.Config.padrao())

    def test_firmware_antigo(self):
        self.placa.ram[:4] = b"\x00\x00\x00\x00"
        with self.assertRaises(P.ErroProtocolo):
            # magic é reescrito a cada passo pelo simulador; lemos direto o buffer
            P.AoVivo.de_bytes(bytes(self.placa.ram[:P.TAMANHO_LIVE]))


class TestProTune(unittest.TestCase):
    """Formato .cmc/.INI deduzido dos arquivos que funcionam no carro (ver protune.py)."""

    CMC_ECU = "\r\n".join([
        "[CANCFG]", "PNAME=Teste", "FORMAT=11", "COMVEL=500", "TIMEOUT=500", "",
        "[SEQ0]", "SEQ_ID=0", "SEQ_MASK=0000000000000000", "RESET=0000000000000000", "",
        "[CANC0]", "CANID=1120", "CSIZE=0", "CID=0", "CMASK=255", "OFFSET=0", "TIPO=3",
        "VMASK=65535", "MULT=1", "DIV=1", "ADDER=0", "VDEF=0", "PID=12", "",
        "[CANC1]", "CANID=1126", "CSIZE=0", "CID=0", "CMASK=255", "OFFSET=0", "TIPO=3",
        "VMASK=65535", "MULT=141", "DIV=1000", "ADDER=0", "VDEF=0", "PID=197", ""])

    def test_cmc_ida_e_volta_identico(self):
        a = PT.ArquivoCMC.ler(self.CMC_ECU)
        self.assertEqual(len(a.canais), 2)
        self.assertEqual(a.texto(), self.CMC_ECU)

    def test_escalas(self):
        # contagem -> V com 3 casas (mV): 55/39 é exato para o divisor 24,9k/33,2k e VREF 3,3 V
        self.assertEqual(PT.escala(PT.TENSAO, 52), (55, 39))
        self.assertAlmostEqual(55 / 39, 3300 * 58.1 / (4095 * 33.2), places=12)
        self.assertEqual(PT.escala(PT.TEMPERATURA, 74), (1, 1))      # °C×10 -> 1 casa
        self.assertEqual(PT.escala(PT.TEMPERATURA, 5), (1, 10))      # Engine Temp, 0 casas
        self.assertEqual(PT.escala(PT.FREQUENCIA, 60), (1, 1))
        self.assertEqual(PT.escala(PT.TERMOPAR, 74), (5, 2))         # 0,25 °C -> 0,1 °C
        self.assertIsNone(PT.escala(PT.TEMPERATURA, 52))             # °C num PID de volts: não
        self.assertIsNone(PT.escala(PT.TENSAO, 197))                 # saída de canal configurável

    def test_gerar_sobre_ecu(self):
        cfg = P.Config.padrao()
        cfg.conversao[2] = P.CONV_NTC_MTE4053
        cfg.conversao[4] = P.CONV_FREQUENCIA
        base = PT.ArquivoCMC.ler(self.CMC_ECU)
        dest = PT.sugerir_destinos(cfg, base.pids_usados())
        self.assertEqual(dest[2], 74)
        self.assertEqual(dest[4], 60)
        self.assertNotIn(12, dest.values())
        arq, avisos = PT.gerar_cmc(cfg, dest, base)
        # o canal antigo no ID 0x466 (1126) é substituído; o da ECU fica
        self.assertEqual([c.pid for c in arq.canais if c.canid == 1120], [12])
        self.assertTrue(any("substituídos" in a for a in avisos))
        exp = [c for c in arq.canais if c.canid in (0x466, 0x467, 0x468)]
        self.assertEqual(len(exp), 11)                       # 10 entradas + termopar
        ntc = next(c for c in exp if c.pid == 74)
        self.assertEqual((ntc.canid, ntc.offset, ntc.tipo), (0x466, 4, PT.TIPO_S16))
        termo = next(c for c in exp if c.canid == 0x468 and c.offset == 4)
        self.assertEqual((termo.tipo, termo.mult, termo.div), (PT.TIPO_S16, 5, 2))
        self.assertFalse(any(PT.pid_configuravel(c.pid) for c in exp))
        self.assertEqual(PT.ArquivoCMC.ler(arq.texto()).texto(), arq.texto())

    def test_ini_so_troca_pidcfg(self):
        partes = ["[FILEINFO]", "VERSION=605", ""]
        for k in range(10):
            partes += PT._linhas_pidcfg(k, None) + [""]
        partes += ["[CONFIG]", "BEEP=1", ""]
        ini = "\r\n".join(partes)
        self.assertEqual(PT.escrever_canais_configuraveis(ini, {}), ini)
        c = PT.canal_linear("Pressão óleo", "P.Oleo", "bar", 2, 52, 0.5, 0, 4.5, 10)
        self.assertEqual((c.refs, c.alvos), ([500, 4500], [0, 1000]))
        self.assertEqual(c.erros(), [])
        novo = PT.escrever_canais_configuraveis(ini, {3: c})
        lidos = PT.ler_canais_configuraveis(novo)
        self.assertEqual(lidos[3], c)
        self.assertFalse(lidos[2].habilitado)
        # tudo fora do [PIDCFG3] continua igual
        def tira(s):
            return re.sub(r"\[PIDCFG3\].*?(?=\r\n\[)", "", s, flags=re.S)
        self.assertEqual(tira(novo), tira(ini))

    def test_alocacao_nao_sobrescreve(self):
        ocupado = PT.canal_identidade("Outro", "O", PT.TENSAO, 119)
        anterior = PT.canal_identidade("Velho", "V", PT.TEMPERATURA, 74)
        novo = PT.canal_identidade("Agua", "Agua", PT.TEMPERATURA, 74)
        slots, erros = PT.alocar_canais_configuraveis([ocupado, None, anterior] + [None] * 7, [novo])
        self.assertEqual((slots, erros), ({2: novo}, []))      # reaproveita o do mesmo PID
        slots, erros = PT.alocar_canais_configuraveis([ocupado] * 10, [novo])
        self.assertEqual(slots, {})
        self.assertEqual(len(erros), 1)


class TestJanela(unittest.TestCase):
    """Usa a janela de verdade (sem monitor) contra a placa simulada."""

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication, QMessageBox
        from configurador.tema import aplicar_tema
        cls.app = QApplication.instance() or QApplication([])
        aplicar_tema(cls.app)
        QMessageBox.information = staticmethod(lambda *a, **k: None)
        QMessageBox.critical = staticmethod(lambda *a, **k: (_ for _ in ()).throw(
            AssertionError(f"diálogo de erro inesperado: {a[1:]}")))

    def test_pagina_protune(self):
        import tempfile
        from PySide6.QtCore import QSettings
        from PySide6.QtWidgets import QFileDialog
        from configurador import interface as I
        j = I.JanelaPrincipal(simulador=True)
        pg = j.pagina_protune
        with tempfile.TemporaryDirectory() as d:
            pg._config = QSettings(str(Path(d) / "t.ini"), QSettings.IniFormat)  # não suja o registro
            pg.destinos, pg.nomes = {}, {}
            pg.atualizar()
            self.assertEqual(pg.grade.rowCount(), 11)               # 10 entradas + termopar
            # nome na entrada 1 -> canal configurável
            pg.grade.cellWidget(0, 5).setText("Pressão óleo")
            pg.grade.cellWidget(0, 6).setText("P.Oleo")
            ini = Path(d) / "DASH.INI"
            partes = ["[FILEINFO]", "VERSION=605", ""]
            for k in range(10):
                partes += PT._linhas_pidcfg(k, None) + [""]
            ini.write_bytes("\r\n".join(partes + ["[CONFIG]", "BEEP=1", ""]).encode("utf-8"))
            cmc = Path(d) / "saida.cmc"
            orig_open, orig_save = QFileDialog.getOpenFileName, QFileDialog.getSaveFileName
            QFileDialog.getOpenFileName = staticmethod(lambda *a, **k: (str(ini), ""))
            QFileDialog.getSaveFileName = staticmethod(lambda *a, **k: (str(cmc), ""))
            pg._confirmar_ini = lambda *a: True
            try:
                pg.salvar_cmc()
                pg.gravar_ini()
            finally:
                QFileDialog.getOpenFileName, QFileDialog.getSaveFileName = orig_open, orig_save
            arq = PT.ArquivoCMC.ler(cmc.read_text(encoding="utf-8"))
            self.assertEqual(len(arq.canais), 11)
            canais = PT.ler_canais_configuraveis(ini.read_text(encoding="utf-8"))
            self.assertEqual(canais[0].nome, "Pressão óleo")
            self.assertEqual(canais[0].pid_origem, pg.destinos[0])
            self.assertTrue((Path(d) / "DASH.INI.bak").exists())
        j.close()

    def test_backup_de_tabelas_no_json(self):
        """Salvar leva as tabelas; depois de "regravar o firmware" (placa zerada), abrir + Gravar
        na placa restaura configuração e tabelas."""
        import json
        import tempfile
        from PySide6.QtWidgets import QFileDialog
        from configurador import interface as I
        from configurador.tabelas import TabelaPersonalizada
        from configurador.tabelas_ntc import CURVA_MTE4053
        j = I.JanelaPrincipal(simulador=True)
        j._confirmar = lambda *a: True
        j.conectar()
        tab = TabelaPersonalizada("Oleo backup", CURVA_MTE4053)
        j.gravar_tabela(2, tab)
        cfg = j.cfg_da_placa.copia()
        cfg.conversao[0] = P.CONV_TABELA_BASE + 2
        j._preencher(cfg)
        j.gravar_na_placa()
        with tempfile.TemporaryDirectory() as d:
            arq = Path(d) / "backup.json"
            orig_open, orig_save = QFileDialog.getOpenFileName, QFileDialog.getSaveFileName
            QFileDialog.getSaveFileName = staticmethod(lambda *a, **k: (str(arq), ""))
            QFileDialog.getOpenFileName = staticmethod(lambda *a, **k: (str(arq), ""))
            try:
                j.salvar_arquivo()
                dados = json.loads(arq.read_text(encoding="utf-8"))
                self.assertEqual([t["slot"] for t in dados["tabelas"]], [3])
                self.assertEqual(I.tabelas_de_json(dados)[2], j.tabelas_placa[2])
                # "Regravou o firmware": placa nova, flash zerada
                j.desconectar()
                j.modo_simulador = True
                j.conectar()
                j.conf.placa = PlacaSimulada()                       # sem config nem tabelas
                j._carregar_tabelas()
                self.assertIsNone(j.tabelas_placa.get(2))
                j.abrir_arquivo()
                self.assertEqual(set(j.tabelas_pendentes()), {2})
                self.assertIn("falta gravar", j.pagina_tabelas.btns_slot[2].text())
                j.gravar_na_placa()
            finally:
                QFileDialog.getOpenFileName, QFileDialog.getSaveFileName = orig_open, orig_save
        self.assertEqual(j.tabelas_placa[2], tab)
        self.assertEqual(j.tabelas_pendentes(), {})
        self.assertEqual(j.cfg_da_placa.conversao[0], P.CONV_TABELA_BASE + 2)
        # Arquivo antigo (sem "tabelas") continua abrindo
        self.assertEqual(I.tabelas_de_json(P.Config.padrao().para_dict()), {})
        j.desconectar()
        j.close()

    def test_fluxo_completo(self):
        import time
        from configurador.interface import JanelaPrincipal
        j = JanelaPrincipal(simulador=True)
        j._confirmar = lambda *a: True
        j.conectar()
        self.assertIsNotNone(j.conf)
        self.assertIsNotNone(j.leitor)

        # Leituras chegando: painel, histórico e gráficos são atualizados.
        for _ in range(8):
            j._ao_receber(j.conf.ler_ao_vivo())
            time.sleep(0.1)
        self.assertNotEqual(j.pagina_painel.cards[0].lbl_valor.text(), "—")
        self.assertGreaterEqual(len(j.hist.t), 8)
        self.assertEqual(len(j.pagina_graficos.graf.series), 10)
        self.assertIn("OK", j.pagina_painel.diag["adc"].text())

        # Esconder uma série no gráfico
        j.pagina_graficos.chips[3].setChecked(False)
        self.assertFalse(j.pagina_graficos.graf.series[3].visivel)

        # Usuário muda o ID do quadro 1, desliga o quadro 3 e troca um filtro.
        j.pagina_can.ed_id[0].setText("123")
        j.pagina_can.chk_ativo[2].setChecked(False)
        self.assertFalse(j.pagina_can.slots[2][0].isEnabled())
        j.pagina_entradas.combos[0].setCurrentIndex(
            j.pagina_entradas.combos[0].findData(P.FILTRO_SLEW_RATE))
        j.pagina_entradas.convs[1].setCurrentIndex(
            j.pagina_entradas.convs[1].findData(P.CONV_NTC_MTE4053))
        self.assertIn("não gravadas", j.lbl_verificacao.text())
        self.assertIn("Input 9", j.lbl_verificacao.text())   # aviso: Inputs 9/10 não enviados

        # Clique de mouse no pino 7 do desenho seleciona o Input 10.
        from PySide6.QtTest import QTest
        from PySide6.QtCore import Qt as _Qt
        j.paginas.setCurrentIndex(2)
        j.resize(1360, 900)
        con = j.pagina_entradas.conector
        con.resize(700, 520)
        con.grab()                                   # desenha e registra as áreas clicáveis
        alvo = next(r for r, e in con._alvos if e == 9)
        QTest.mouseClick(con, _Qt.LeftButton, pos=alvo.center().toPoint())
        self.assertEqual(j.pagina_entradas.selecionada, 9)
        self.assertEqual(j.pagina_entradas.pilha.currentIndex(), 9)
        self.assertIn("PINO 7", j.pagina_entradas.chip_pino.text())

        # Pulsos no Input 5 e Kalman no Input 6.
        j.pagina_entradas.convs[4].setCurrentIndex(j.pagina_entradas.convs[4].findData(P.CONV_FREQUENCIA))
        self.assertFalse(j.pagina_entradas.combos[4].isEnabled())     # filtro não se aplica a pulso
        j.pagina_entradas.combos[5].setCurrentIndex(j.pagina_entradas.combos[5].findData(P.FILTRO_KALMAN))
        self.assertEqual(j.pagina_entradas.lbl_params[5].text(), "Dinâmica do sinal")
        self.assertTrue(j.pagina_entradas.spins[5].isEnabled())

        j.gravar_na_placa()
        cfg = j.cfg_da_placa
        self.assertEqual(cfg.conversao[4], P.CONV_FREQUENCIA)
        self.assertEqual(cfg.filtro[5], P.FILTRO_KALMAN)
        j._ao_receber(j.conf.ler_ao_vivo())
        self.assertEqual(j.pagina_painel.cards[4].lbl_unidade.text(), "Hz")
        self.assertFalse(j.pagina_graficos.card_f.isHidden())          # gráfico de frequências aparece
        self.assertIn("1200 Hz/canal", j.pagina_painel.diag["amostragem"].text())
        self.assertIn("12 amostras/10 ms", j.pagina_painel.diag["amostragem"].text())
        self.assertIn("pico", j.pagina_painel.diag["cpu"].text())
        # Intervalo do CAN: não desce de 10 ms; 10 ms vira "0 = padrão" na config.
        self.assertEqual(j.pagina_can.spin_periodo.minimum(), 10)
        self.assertEqual(j.config_do_formulario()[0].periodo_envio_ms, 0)
        self.assertEqual(cfg.can_id_tx, [0x123, 0x467, P.CAN_ID_DESABILITADO])
        self.assertEqual(cfg.filtro[0], P.FILTRO_SLEW_RATE)
        self.assertEqual(cfg.conversao[1], P.CONV_NTC_MTE4053)
        # Card do Input 2 passa a mostrar °C; gráfico de temperaturas ganha a série dele.
        j._ao_receber(j.conf.ler_ao_vivo())
        self.assertEqual(j.pagina_painel.cards[1].lbl_unidade.text(), "°C")
        self.assertIn("Input 2", [s.nome for s in j.pagina_graficos.graf_t.series])
        self.assertIn("igual à configuração da placa", j.lbl_verificacao.text())

        # Tabelas: cria no editor, grava, usa numa entrada, prévia da CAN e apagar bloqueado.
        pt = j.pagina_tabelas
        pt.selecionar(1)
        pt.ed_nome.setText("Oleo teste")
        pt._exemplo()
        self.assertTrue(pt.bt_gravar.isEnabled())
        self.assertNotEqual(pt.grade.item(0, 2).text(), "")            # coluna ADC calculada
        j.gravar_tabela(1, pt.tabela_do_editor())
        self.assertIsNotNone(j.tabelas_placa[1])
        codigo = P.CONV_TABELA_BASE + 1
        self.assertGreaterEqual(j.pagina_entradas.convs[2].findData(codigo), 0)
        j.pagina_entradas.convs[2].setCurrentIndex(j.pagina_entradas.convs[2].findData(codigo))
        j.pagina_entradas.spin_taxa.setValue(2400)
        self.assertIn("24 amostras", j.pagina_entradas.lbl_taxa.text())
        j.gravar_na_placa()
        self.assertEqual(j.cfg_da_placa.conversao[2], codigo)
        self.assertEqual(j.cfg_da_placa.taxa_amostragem_hz, 2400)
        j._ao_receber(j.conf.ler_ao_vivo(), None, j.conf.ler_espelho())
        texto = j.pagina_can.previa_valores[0][2].text()                 # Input 3 vai em bytes 4-5 do 0x466
        self.assertTrue(texto.startswith("In 3:") and any(x in texto for x in ("°C", "ABERTO", "CURTO")), texto)
        self.assertEqual(j.pagina_can.previa_id[0].text(), "0x123")   # ID trocado antes neste mesmo teste
        erros = []
        orig = j._erro
        j._erro = lambda titulo, texto: erros.append(titulo)
        j.apagar_tabela(1)                                            # em uso: recusa
        j._erro = orig
        self.assertEqual(erros, ["Tabela em uso"])
        self.assertIsNotNone(j.conf.ler_tabelas()[1])

        # Tabela fixa do firmware: aparece, é só leitura, mostra quem usa e copia para slot vazio.
        from configurador.interface import CURVA_EXEMPLO_MTE4053, SLOT_FIXA_MTE4053
        pt.selecionar(SLOT_FIXA_MTE4053)
        self.assertEqual(pt.grade.rowCount(), len(CURVA_EXEMPLO_MTE4053))
        self.assertTrue(pt.ed_nome.isReadOnly())
        self.assertTrue(pt.bt_gravar.isHidden() and pt.bt_apagar.isHidden())
        self.assertIn("em uso: In 2", pt.btn_fixa.text())                  # Input 2 usa MTE-4053 (acima)
        pt._copiar_fixa()
        self.assertNotEqual(pt.slot, SLOT_FIXA_MTE4053)
        self.assertIsNone(j.tabelas_placa.get(pt.slot))
        self.assertFalse(pt.ed_nome.isReadOnly())
        self.assertEqual(pt.grade.rowCount(), len(CURVA_EXEMPLO_MTE4053))

        # ID inválido: campo marcado em vermelho e botão de gravar bloqueado.
        j.pagina_can.ed_id[0].setText("XYZ")
        self.assertFalse(j.btn_gravar.isEnabled())
        self.assertTrue(j.pagina_can.ed_id[0].property("invalido"))
        j.desconectar()
        self.assertIsNone(j.leitor)
        j.close()


if __name__ == "__main__":
    unittest.main()
