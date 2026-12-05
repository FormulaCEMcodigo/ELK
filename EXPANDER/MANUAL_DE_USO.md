# Manual de uso — Módulo Expansor de Sensores

App **2.4.3** · Firmware **2.3.1** · atualizado em 2026-12-05

Cópia local do manual. Documentação técnica (endereços, formatos, protocolo): [`docs/CONFIGURACAO_VIA_STLINK.md`](docs/CONFIGURACAO_VIA_STLINK.md), [`docs/PROTUNE.md`](docs/PROTUNE.md) e [`app/LEIA-ME.md`](app/LEIA-ME.md).

## Visão geral

O Módulo Expansor de Sensores (STM32F103C8) lê 10 entradas analógicas e um termopar tipo K e envia tudo pela rede CAN. O **Configurador** (app de Windows) ajusta a placa pelo ST-Link, sem abrir a STM32CubeIDE.

| O que dá para fazer pelo app | Onde |
| --- | --- |
| Ver as leituras ao vivo e o diagnóstico da placa | Painel ao vivo |
| Acompanhar os sinais em gráficos (até 5 min) | Gráficos |
| Escolher conversão e filtro de cada entrada | Entradas |
| Velocidade, IDs, intervalo e mapa das mensagens CAN | Barramento CAN |
| Criar, conferir e apagar tabelas de NTC | Tabelas |
| Gerar o protocolo CAN e os nomes da dash ProTune | ProTune |
| Backup e cópia da configuração entre placas | Salvar / Abrir configuração |

O app nunca grava o firmware. O firmware continua sendo gravado pela CubeIDE.

## O que você precisa

1. Um **ST-Link** (V2, V2-1 ou V3).
2. O **driver do ST-Link** no Windows (pacote STSW-LINK009 da ST). Quem já usa a CubeIDE ou o CubeProgrammer já tem.
3. O arquivo **ConfiguradorSensorModule.exe**, em `EXPANDER\app\dist` no repositório. Não precisa instalar nada. Se ele não abrir, veja [Se o executável não abrir](#se-o-executável-não-abrir).
4. A placa com o **firmware 2.3.1** (versões mais antigas funcionam com menos recursos).

**Ligação do ST-Link na placa:**

| ST-Link | Placa |
| --- | --- |
| SWDIO | SWDIO (PA13) |
| SWCLK | SWCLK (PA14) |
| GND | GND |
| 3.3V | 3V3, só se a placa não estiver alimentada por outra fonte |

Se a placa já está ligada no carro ou na bancada, não ligue o 3.3V do ST-Link: só SWDIO, SWCLK e GND.

**Recursos por versão de firmware:**

| Firmware | O que passa a funcionar |
| --- | --- |
| 2.3.1 | Curva do MTE-4053 corrigida (valores do fabricante) |
| 2.3 | Tabelas personalizadas, prévia da CAN, taxa de amostragem pelo app |
| 2.2 | Filtro de Kalman, leitura de pulsos em Hz |
| 2.1 | Conversão NTC (MTE-4053) |
| 2.0 | Configuração pelo app |

## Se o executável não abrir

Tente nesta ordem.

**1. Aviso do Windows ("O Windows protegeu o computador").** O `.exe` não tem assinatura digital, então o SmartScreen bloqueia na primeira vez. Clique em **Mais informações › Executar assim mesmo**.

**2. Antivírus apagou ou bloqueou o arquivo.** Alguns antivírus desconfiam de programas feitos com PyInstaller. Restaure o arquivo da quarentena ou libere a pasta `app\dist`.

**3. Rodar direto pelo código (sem o `.exe`).** Precisa do **Python 3.13** ([python.org](https://www.python.org/downloads/)); na instalação, marque **"Add python.exe to PATH"**. Depois, num PowerShell dentro da pasta `EXPANDER\app`:

Só na primeira vez (cria o ambiente e baixa as bibliotecas, ~5 min):

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
```

Para abrir o app (sempre que for usar):

```powershell
.venv\Scripts\python -m configurador
```

Para testar sem placa (simulador):

```powershell
.venv\Scripts\python -m configurador --simulador
```

Para gerar um `.exe` novo nesse computador (sai em `app\dist`):

```powershell
powershell -ExecutionPolicy Bypass -File gerar_exe.ps1
```

**Erros comuns nesses comandos:**

| Erro | O que fazer |
| --- | --- |
| `python` não é reconhecido | Python não está no PATH: reinstale marcando "Add python.exe to PATH", ou use `py` no lugar de `python` |
| `No module named configurador` | O PowerShell não está na pasta `EXPANDER\app`. Entre nela com `cd` |
| Falha no `pip install` | Confira a internet e a versão do Python (`python --version` deve mostrar 3.13) |
| `gerar_exe.ps1` bloqueado por política de execução | Use o comando exatamente como acima, com `-ExecutionPolicy Bypass` |
| App abre mas não acha o ST-Link | Instale o driver STSW-LINK009 (seção [O que você precisa](#o-que-você-precisa)) |

## Gravar o firmware pela CubeIDE

Antes de gravar um firmware novo, salve a configuração da placa num `.json` (seção [Backup](#backup-e-atualização-de-firmware)).

1. Na CubeIDE, clique com o botão direito no projeto **Sensor Module** e escolha **Refresh** (F5). Sem isso, arquivos novos não aparecem.
2. **Project › Clean…** e depois **Project › Build Project**. O build deve terminar com 0 erros.
3. Ligue o ST-Link e grave com **Run** (ou Debug).
4. Abra o Configurador, conecte e confira a versão no Diagnóstico: deve mostrar **2.3.1**.
5. Se a placa voltou para a configuração de fábrica, abra o `.json` e clique em **Gravar na placa**.

Se o código crescer a ponto de invadir a área das tabelas ou da configuração, o build falha com uma mensagem clara ("codigo invadindo a area das tabelas"). Hoje o programa usa cerca de 27 KB dos 55 KB disponíveis.

## Conectar o app à placa

Conectar não reinicia nem para a placa: ela continua lendo e enviando CAN normalmente.

1. Abra o `ConfiguradorSensorModule.exe`.
2. Clique em **Procurar ST-Link** e depois em **Conectar**.
3. Confira no **Painel ao vivo** se os sensores estão respondendo.
4. Faça as mudanças. Um ● ao lado de "Entradas" ou "Barramento CAN" indica alteração ainda não gravada.
5. Clique em **Gravar na placa**. A placa grava, reinicia sozinha (menos de 1 s) e o app confere se ela está usando a configuração nova.
6. Clique em **Desconectar** e retire o ST-Link.

**Como ler a tela:**

| Aparência | Significado |
| --- | --- |
| Título em ciano | Nome da seção |
| Texto cinza | Explicação ou rótulo, não editável |
| Números brancos | Valor lido da placa agora |
| Campo azulado com borda ciano | Editável |
| Borda vermelha | Valor inválido: o app não deixa gravar |
| Barra de baixo em amarelo | Aviso: grava, mas confira |
| Cor de cada Input | A mesma no painel, nos gráficos e no mapa CAN |

## Páginas do app

### Painel ao vivo
Mostra as 10 entradas e o termopar com mini-gráficos. Entradas com conversão mostram o valor já convertido (°C, Hz). O quadro **Diagnóstico** mostra:

- versão do firmware e origem da configuração (gravada ou de fábrica);
- taxa de amostragem real, amostras por bloco de 10 ms e limite do ADC;
- carga da CPU (fica vermelha acima de 70%);
- quadros CAN enviados e perdidos.

### Gráficos
Sinais em tempo real, até 5 minutos de histórico. Dá para esconder e mostrar cada entrada, escolher a janela de tempo, ver em volts, pausar e usar o cursor para ler os valores.

### Entradas
Clique no pino do desenho do conector DT13-12PA (vista frontal) ou use ‹ › para trocar de entrada. No painel da direita:

| Campo | Opções |
| --- | --- |
| Conversão | Nenhuma (contagem do ADC 0–4095) · NTC MTE-4053 (°C × 10) · Frequência (Hz × 10) · Tabela personalizada 1–8 (°C × 10) |
| Filtro | Média simples · Média truncada (descarta os extremos) · Slew rate (limita a variação a cada 10 ms) · Kalman adaptativo |
| Parâmetro do filtro | Slew: passo máximo a cada 10 ms. Kalman: dinâmica (maior acompanha mais rápido, menor fica mais liso) |

O painel também mostra em qual mensagem e bytes do CAN a entrada vai. O filtro não se aplica a entradas de frequência.

Aqui também ficam o **termopar** (ligar ou desligar) e a **taxa de amostragem** (0 = a do `.ioc`, ou 100 a 6000 Hz).

### Barramento CAN
- **Velocidade:** precisa ser igual à da ECU ou da dash, senão nenhum dado chega.
- **IDs** das 3 mensagens e **intervalo de envio** (mínimo 10 ms; 0 = 10 ms).
- **Mapa:** qual entrada vai em cada posição de 2 bytes de cada mensagem.
- **Prévia ao vivo:** os bytes exatos que a placa entregou ao controlador CAN, coloridos por entrada e já decodificados.

Mapa padrão (big-endian, 2 bytes por posição):

| ID | Bytes 0–1 | Bytes 2–3 | Bytes 4–5 | Bytes 6–7 |
| --- | --- | --- | --- | --- |
| 0x466 | Input 1 | Input 2 | Input 3 | Input 4 |
| 0x467 | Input 5 | Input 6 | Input 7 | Input 8 |
| 0x468 | Input 9 | Input 10 | Termopar | vazio |

**Restaurar placa ao padrão** volta tudo para os valores de fábrica: IDs 0x466/0x467/0x468, 500 kbit/s e os filtros originais.

## Tabelas de NTC

A placa tem a tabela fixa do **MTE-4053** no próprio firmware e mais **8 espaços** para tabelas personalizadas, com até 64 pontos cada. A página **Tabelas** mostra o que está gravado na placa e diz quais entradas usam cada tabela (ex.: "em uso: In 2, 3").

**Tabela fixa (MTE-4053):** aparece como "No firmware (fixa)". Só dá para ver, não editar, porque faz parte do código. Para usar uma versão modificada, clique em **Copiar para um slot vazio** e edite a cópia.

Curva usada no firmware 2.3.1 (valores do fabricante; 110 e 120 °C extrapolados):

| °C | 0 | 10 | 20 | 30 | 40 | 50 | 60 | 70 | 80 | 90 | 100 | 110 | 120 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Ω | 9000 | 5870 | 3715 | 2430 | 1620 | 1100 | 770 | 540 | 380 | 280 | 205 | 153,6 | 116,7 |

**Criar uma tabela:**

1. Em **Tabelas**, escolha um espaço vazio.
2. Dê um nome (até 23 caracteres) e digite os pontos: temperatura em °C e resistência em Ω, tirados do datasheet do sensor.
3. Confira o gráfico e clique em **Gravar tabela na placa**. A placa grava sem reiniciar.
4. Em **Entradas**, escolha a tabela como conversão da entrada e clique em **Gravar na placa**.

O app faz a conta do circuito (pull-up de 1 kΩ para 5 V, divisor 24,9 k / 33,2 k, ADC de 3,3 V) e grava os pontos já em contagens do ADC. A placa só interpola.

**Apagar:** o app não deixa apagar uma tabela que alguma entrada esteja usando. Troque a conversão da entrada antes.

**Precisão:** a conta supõe +5 V e 3,3 V exatos. Um desvio de 2% nessa relação dá cerca de 1 °C de erro perto de 100 °C e 2 °C perto de 25 °C.

## Dash ProTune

A página **ProTune** gera o protocolo CAN da dash (`.cmc`) com os canais do expansor já na escala certa: volts, °C e Hz aparecem direto na dash. Também grava nomes livres para os canais no projeto da dash (`.INI`).

1. **Abrir .cmc da ECU…** e escolha o arquivo **só da ECU** (ex.: `MasterOnlyProtocol.cmc`). Sem ECU, use **Sem ECU (só o expansor)**.
2. Na tabela, confira o **PID** de cada entrada. O app sugere PIDs livres e marca os que a ECU já usa.
3. Se quiser, digite o **nome na dash** e o **nome curto**.
4. **Salvar protocolo CAN (.cmc)…** O nome sugerido é `<arquivo da ECU>+Expansor.cmc`.
5. Se usou nomes, **Gravar nomes no projeto da dash (.INI)…** O app cria um `.bak` antes e só mexe nos canais configuráveis.
6. No Dash Editor, carregue os dois arquivos, confira e envie para a dash.

**Escalas usadas:**

| Entrada | Valor no CAN | Na dash |
| --- | --- | --- |
| Sem conversão | Contagem do ADC | Tensão no conector (contagem × 55/39 = mV) |
| NTC / tabela | °C × 10 | °C com 1 casa |
| Frequência | Hz × 10 | Hz com 1 casa |
| Termopar | °C × 4 | °C com 1 casa |

**Ainda não confirmado na dash real:** a ligação entre canal configurável e o PID de saída (canal k → PID 195 + k) e a unidade dos pontos REF. Teste um canal antes de confiar nos nomes. Os detalhes estão em [`docs/PROTUNE.md`](docs/PROTUNE.md).

## Backup e atualização de firmware

O `.json` de **Salvar configuração…** guarda a configuração **e** as tabelas personalizadas da placa. Com ele, uma atualização de firmware não perde nada.

**Para atualizar o firmware:**

1. Conecte o app e clique em **Salvar configuração…**. O aviso diz quantas tabelas foram junto.
2. Desconecte e grave o firmware pela CubeIDE.
3. Conecte o app de novo. Se a configuração e as tabelas continuam na placa, acabou. Se a gravação apagou tudo, a placa está com a configuração de fábrica.
4. **Abrir configuração…** e escolha o `.json`. Em **Tabelas**, as que faltam aparecem como **"do arquivo, falta gravar"**.
5. **Gravar na placa.** A confirmação lista as tabelas. O app grava as tabelas primeiro, confere cada uma e depois grava a configuração.

**Detalhes:**

- O app só grava as tabelas que estão diferentes na placa.
- Espaços que não estão no arquivo ficam como estão: o arquivo nunca apaga tabela.
- Arquivos `.json` antigos, sem tabelas, continuam abrindo.
- O mesmo arquivo serve para configurar várias placas iguais.

**Quando o `.json` não basta:** se um firmware novo mudar o layout da configuração (posição ou tamanho dos campos) ou os endereços das áreas, o app também precisa ser atualizado. Nesse caso a placa não usa dados errados: volta para a configuração de fábrica e o app avisa.

## Mapa da memória e códigos de erro

A flash de 64 KB é dividida em três áreas. O firmware só ocupa a primeira, e o app só mexe nas outras duas.

| Área | Endereço | Tamanho | Quem grava |
| --- | --- | --- | --- |
| Programa | 0x08000000 | 55 KB | CubeIDE |
| Tabelas personalizadas | 0x0800DC00 | 8 × 1 KB | App (página Tabelas) |
| Configuração | 0x0800FC00 | 1 KB | App (Gravar na placa) |

Na RAM, o app usa duas áreas para conversar com a placa: troca de tabelas e prévia CAN (0x20004700, 2 KB) e área ao vivo (0x20004F00, 256 bytes). Quem grava a flash é sempre o firmware, depois de validar o que o app mandou.

**Valores especiais no CAN:**

| Valor enviado | Significado |
| --- | --- |
| 32767 (0x7FFF) | NTC desconectado (R > 50 kΩ) ou tabela personalizada vazia |
| -32768 (0x8000) | NTC em curto com o GND (R < 20 Ω) |
| 1200 | NTC mais quente que o último ponto da tabela (no MTE-4053, 120 °C): fica no valor da ponta |
| 0 | MTE-4053 abaixo de 0 °C (fica na ponta), ou frequência sem pulso há 2 s |
| 666 | Erro do termopar (aparece como 166,5 °C na dash) |

## Problemas comuns

| Sintoma ou mensagem | O que fazer |
| --- | --- |
| "Nenhum ST-Link encontrado" | Confira o cabo USB e instale o driver STSW-LINK009 |
| "O ST-Link foi encontrado, mas não conseguiu falar com a placa" | Placa sem alimentação, ou SWDIO/SWCLK/GND soltos ou trocados |
| "Não encontrei o firmware v2.0 na placa" | A placa está com firmware antigo: grave o atual pela CubeIDE |
| "O chip conectado não parece ser o STM32F103C8" | O ST-Link está ligado em outra placa |
| Arquivos novos não aparecem na CubeIDE | Botão direito no projeto › Refresh, depois Clean e Build |
| Diagnóstico mostra "Perdendo quadros" | Nenhum outro módulo no barramento, falta o resistor de 120 Ω, ou velocidade errada |
| Nada chega na ECU ou na dash | Velocidade do CAN diferente: tem que ser igual nos dois lados |
| Entrada NTC mostra 3276,7 | Sensor desconectado ou fio rompido |
| Termopar mostra 166,5 °C | Termopar desconectado ou erro no MAX6675 |
| Depois de gravar firmware, a placa voltou ao padrão | Abra o `.json` de backup e clique em Gravar na placa |
| Carga da CPU em vermelho | Taxa de amostragem alta demais: baixe a taxa em Entradas |
| "Tabela em uso" ao apagar | Troque a conversão das entradas que usam a tabela e grave antes |
