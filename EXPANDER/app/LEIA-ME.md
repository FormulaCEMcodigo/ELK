# Configurador do Módulo Expansor de Sensores

App para Windows que configura a placa pelo **ST-Link**, sem precisar abrir o STM32CubeIDE. A placa precisa estar com o **firmware v2.0** ou mais novo. A conversão NTC precisa do **v2.1**. O filtro de Kalman e a leitura de pulsos precisam do **v2.2**. Tabelas personalizadas, prévia da CAN e taxa de amostragem pelo app precisam do **v2.3**.

Com ele você consegue:
- ver as leituras dos 10 sensores e do termopar **ao vivo**, num painel com mini-gráficos;
- acompanhar os sinais em **gráficos em tempo real** (até 5 minutos de histórico, cursor com os valores);
- configurar as entradas **clicando nos pinos do desenho do conector DT13-12PA** (vista frontal, com o valor ao vivo de cada pino);
- escolher o filtro de cada entrada, incluindo o **Kalman adaptativo**;
- ler **pulsos** (wheel speed etc.) e enviar a **frequência em Hz**;
- criar **tabelas personalizadas** de sensores NTC (até 8, com até 64 pontos cada), que ficam gravadas na placa e viram opção de conversão;
- ver **ao vivo os bytes exatos** que a placa está mandando em cada mensagem CAN, já decodificados;
- definir a **taxa de amostragem** pelo app, sem mexer no `.ioc`;
- ver a **taxa de amostragem** real da placa, quantas amostras entram em cada intervalo de 10 ms e o limite do ADC, no Diagnóstico;
- definir uma entrada como **NTC (sensor MTE-4053)**: a placa passa a enviar a **temperatura** em °C × 10 no CAN, em vez da contagem do ADC;
- ligar ou desligar o termopar;
- mudar velocidade do CAN, IDs, intervalo de envio e **qual entrada vai em qual posição de cada mensagem**;
- salvar a configuração em arquivo e usar em outras placas.

![Painel ao vivo](capturas/1_painel.png)

| Gráficos | Entradas | CAN | Tabelas |
|---|---|---|---|
| ![](capturas/2_graficos.png) | ![](capturas/3_entradas.png) | ![](capturas/4_can.png)  ![](capturas/5_tabelas.png) |

---

## Parte 1: para quem vai USAR

### Como ler a tela
| Aparência | Significa |
|---|---|
| **TÍTULO EM CIANO** | nome da seção |
| texto cinza | explicação / rótulo (não é editável) |
| **números brancos** | valor lido da placa agora |
| campo com **fundo azulado e borda ciano** | você pode editar |
| cor de cada Input (ciano, violeta, lima…) | é a mesma no painel, nos gráficos e no mapa CAN |
| ● ao lado de "Entradas"/"Barramento CAN" | há alterações ainda não gravadas na placa |
| chip "NTC · MTE-4053" no card | a entrada está convertendo; o número grande é a temperatura em °C |

### O que você precisa
1. Um **ST-Link** (V2, V2-1 ou V3).
2. O **driver do ST-Link** instalado no Windows: pacote **STSW-LINK009** do site da ST. Se você já usa o STM32CubeIDE ou o CubeProgrammer, ele já está instalado.
3. O arquivo **`ConfiguradorSensorModule.exe`**. Não precisa instalar nada além disso.

### Ligação
Ligue o ST-Link nos pinos de debug da placa:

| ST-Link | Placa |
|---|---|
| SWDIO | SWDIO (PA13) |
| SWCLK | SWCLK (PA14) |
| GND | GND |
| 3.3V | 3V3 (só se a placa **não** estiver alimentada por outra fonte) |

> Se a placa já estiver ligada no carro/bancada, **não** ligue o 3.3V do ST-Link. Ligue só SWDIO, SWCLK e GND.

### Passo a passo
1. Abra o `ConfiguradorSensorModule.exe`.
2. Clique em **Procurar ST-Link** e depois em **Conectar**. A placa **não é reiniciada** ao conectar: ela continua funcionando normalmente.
3. No **Painel ao vivo**, confira se os sensores estão respondendo. Em **Gráficos** dá para esconder/mostrar cada entrada, escolher a janela de tempo, ver em volts e pausar.
4. Em **Entradas**, clique no pino do conector (ou use ‹ ›) e ajuste conversão e filtro no painel da direita; o painel também mostra onde aquela entrada vai no CAN. Depois ajuste o **Barramento CAN** se precisar. A barra de baixo avisa na hora se algo está errado (em vermelho) ou estranho (em amarelo); campos inválidos ficam com borda vermelha.
5. Clique em **Gravar na placa**. A placa grava, reinicia sozinha (menos de 1 segundo) e o app confere se ela está usando a configuração nova.
6. Clique em **Desconectar** e retire o ST-Link. A configuração fica gravada na placa.

### Dicas
- **Salvar configuração…** guarda num `.json` a configuração **e as tabelas personalizadas** da placa. Use como backup ou para configurar várias placas iguais: **Abrir configuração…** e depois **Gravar na placa** grava a configuração e as tabelas que faltarem (elas aparecem em Tabelas como "do arquivo, falta gravar").
- **Depois de regravar o firmware pela CubeIDE**, a gravação pode apagar a configuração e as tabelas. Salve o `.json` antes e, depois, abra e grave de novo.
- **Restaurar placa ao padrão** volta a placa aos valores de fábrica: IDs 0x466/0x467/0x468, 500 kbit/s, mesmos filtros do firmware original.
- A **velocidade do CAN** precisa ser a mesma da ECU ou datalogger. Se for diferente, nenhum dado chega.
- Se o *Diagnóstico* do painel mostrar **"Perdendo quadros"**, as causas mais comuns são: nenhum outro módulo ligado no barramento, falta do resistor de terminação de 120 Ω ou velocidade errada.

### Arquivo da dash ProTune
Em **Configurar › ProTune** o app gera o protocolo CAN da dash (`.cmc`) com os canais do expansor, já com a escala certa: volts, °C e Hz aparecem direto na dash. Também pode gravar nomes livres no projeto da dash (`.INI`).

![ProTune](capturas/6_protune.png)

1. **Abrir .cmc da ECU…** e escolha o arquivo **só da ECU** (ex.: `MasterOnlyProtocol.cmc`).
2. Confira o PID de cada entrada (o app sugere PIDs livres) e, se quiser, digite um nome.
3. **Salvar protocolo CAN (.cmc)…** e depois, se usou nomes, **Gravar nomes no projeto da dash (.INI)…**. Um `.bak` é criado.
4. No Dash Editor, carregue os dois arquivos, confira e envie para a dash.

Detalhes do formato e do que ainda falta confirmar estão em [`docs/PROTUNE.md`](../docs/PROTUNE.md).

### Problemas comuns
| Mensagem | O que fazer |
|---|---|
| "Nenhum ST-Link encontrado" | Confira o cabo USB e instale o driver STSW-LINK009 |
| "O ST-Link foi encontrado, mas não conseguiu falar com a placa" | Placa sem alimentação ou fios SWDIO/SWCLK/GND soltos ou trocados |
| "Não encontrei o firmware v2.0 na placa" | A placa está com o firmware antigo: grave o v2.0 pelo STM32CubeIDE |
| "O chip conectado não parece ser o STM32F103C8" | O ST-Link está ligado em outra placa |

---

## Parte 2: para quem vai MANTER o app

### Estrutura
```
app/
├── configurador/
│   ├── protocolo.py   formato binário: espelho do Core/Inc/config.h + conversão NTC (sem hardware)
│   ├── tabelas_ntc.py GERADO por tools/gerar_tabela_ntc.py (mesma tabela do firmware)
│   ├── conexao.py     PlacaSTLink (pyOCD) + Configurador (comandos de alto nível)
│   ├── simulador.py   placa de mentira que imita o firmware (testes/treino)
│   ├── tema.py        cores, fontes e folha de estilo (tudo que é visual)
│   ├── graficos.py    histórico das leituras + gráfico em tempo real (QPainter)
│   ├── conector.py    face frontal do DT13-12PA (pinout + desenho clicável)
│   ├── tabelas.py     tabelas personalizadas (conta do circuito, validação, formato) + espelho CAN
│   ├── protune.py     arquivos do ProTune Dash Editor: .cmc (protocolo CAN) e canais configuráveis do .INI
│   ├── interface.py   janela: lateral, 6 páginas, barra de ações, thread de leitura
│   └── __main__.py    ponto de entrada (--simulador, --autoteste)
├── testes/            testes automáticos (rodam sem placa)
├── capturas/          imagens das telas (usadas neste LEIA-ME)
├── iniciar.py         entrada usada pelo PyInstaller
├── gerar_exe.ps1      gera dist\ConfiguradorSensorModule.exe e confere
└── requirements.txt
```

O contrato com o firmware (endereços, layout, comandos) está em
[`docs/CONFIGURACAO_VIA_STLINK.md`](../docs/CONFIGURACAO_VIA_STLINK.md).
**Se o `config.h` mudar, o `protocolo.py` tem que mudar junto.**

### Como funciona a conexão
- O pyOCD conecta em modo **attach** com alvo genérico `cortex_m`: não para nem reseta o processador e não precisa de pacote CMSIS do STM32.
- O app **só lê e escreve na RAM** (área ao vivo, `0x20004F00`). Quem grava a flash é o próprio firmware, depois de validar. Por isso o app não precisa de algoritmo de flash.
- As leituras rodam numa **thread separada** (`LeitorAoVivo`, 10 por segundo) para a janela nunca travar. O `Configurador` tem uma trava: enquanto o usuário grava/restaura, a thread de leitura espera.
- Os gráficos são desenhados à mão com `QPainter` (sem biblioteca de gráficos): leve, sem dependência extra e com o mesmo visual do tema.
- Ao conectar, o app confere o `DBGMCU_IDCODE` (DEV_ID `0x410` = STM32F103 medium density) e a assinatura da área ao vivo.

### Ambiente de desenvolvimento
```powershell
cd app
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
```

Rodar o app:
```powershell
.venv\Scripts\python -m configurador
```

Rodar sem placa (simulador):
```powershell
.venv\Scripts\python -m configurador --simulador
```

Testes:
```powershell
.venv\Scripts\python -m unittest discover -s testes -t . -v
```

Gerar o `.exe` (o script já roda o autoteste do exe no final):
```powershell
powershell -ExecutionPolicy Bypass -File gerar_exe.ps1
```

### O que os testes cobrem
- O CRC da configuração de fábrica é o mesmo que o firmware calcula (`0x7F43A0D6` na v2 e `0x870C78FD` no formato v1).
- A tabela NTC do app é idêntica à do `.h` do firmware, e a conversão bate com o C nas 4096 contagens possíveis.
- Compatibilidade com o firmware 2.0: grava no formato v1 e recusa conversão.
- Ida e volta binário ↔ objeto ↔ JSON.
- As regras de validação são as mesmas do `Config_Validar()` do firmware.
- Gravar, restaurar, config recusada pela placa e flash corrompida, contra o simulador.
- Fluxo pela janela de verdade (sem monitor): conectar, receber leituras, painel/gráficos atualizando, esconder séries, editar, gravar, conferir, campo inválido marcado.

O que **não** dá para testar sem hardware é o caminho real pelo ST-Link (`PlacaSTLink`). Valide na bancada sempre que mexer em `conexao.py` ou atualizar o pyOCD.
