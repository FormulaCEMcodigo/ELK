"""
Ponto de entrada do Configurador.

    python -m configurador               -> usa o ST-Link (placa real)
    python -m configurador --simulador   -> usa uma placa simulada (sem hardware)
    python -m configurador --autoteste   -> confere a instalação e sai (código 0 = ok)
"""

import argparse
import sys


def autoteste() -> int:
    """Confere se o pacote está completo (útil no .exe, que não tem console).

    Retorna 0 se tudo estiver ok. Não precisa de placa: usa o simulador e só
    verifica se o pyOCD e o driver USB (libusb) carregam.
    """
    try:
        from . import protocolo as P
        from .conexao import Configurador, listar_stlinks
        from .simulador import PlacaSimulada

        listar_stlinks()                                   # pyOCD + libusb carregam?
        conf = Configurador(PlacaSimulada())
        cfg = P.Config.padrao()
        cfg.can_id_tx[0] = 0x123
        assert conf.gravar_config(cfg).cfg_ativa == cfg    # protocolo ponta a ponta

        from PySide6.QtWidgets import QApplication         # Qt + tema + janela carregam?
        from .interface import JanelaPrincipal
        from .tema import aplicar_tema
        app = QApplication.instance() or QApplication([])
        aplicar_tema(app)
        JanelaPrincipal(simulador=True).close()
        del app
        return 0
    except Exception:   # pragma: no cover - só para diagnóstico
        # O .exe é gerado sem console (--windowed), então print não aparece em lugar
        # nenhum. O motivo da falha vai para um arquivo na pasta temporária.
        import tempfile
        import traceback
        from pathlib import Path
        log = Path(tempfile.gettempdir()) / "configurador_autoteste.txt"
        log.write_text(traceback.format_exc(), encoding="utf-8")
        if sys.stderr:
            print(f"AUTOTESTE FALHOU, detalhes em {log}", file=sys.stderr)
        return 1


def main() -> int:
    parser = argparse.ArgumentParser(description="Configurador do Módulo Expansor de Sensores")
    parser.add_argument("--simulador", action="store_true",
                        help="usa uma placa simulada, para testar o app sem hardware")
    parser.add_argument("--autoteste", action="store_true",
                        help="confere se a instalação está completa e sai (0 = ok)")
    args = parser.parse_args()

    if args.autoteste:
        return autoteste()

    from PySide6.QtWidgets import QApplication
    from .interface import JanelaPrincipal
    from .tema import aplicar_tema

    app = QApplication(sys.argv)
    app.setApplicationName("Configurador Sensor Module")
    aplicar_tema(app)               # tema escuro + estilos (tema.py)
    janela = JanelaPrincipal(simulador=args.simulador)
    janela.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
