"""Script de entrada usado pelo PyInstaller para gerar o .exe (ele precisa de um arquivo,
não aceita "python -m pacote"). Para rodar pelo Python, use: python -m configurador"""

import sys

from configurador.__main__ import main

if __name__ == "__main__":
    sys.exit(main())
