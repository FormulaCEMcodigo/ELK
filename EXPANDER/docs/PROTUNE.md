# ProTune Dash: arquivos gerados pelo Configurador

A ProTune não publica o formato dos arquivos do Dash Editor. O que está aqui foi
deduzido em 03/12/2026 a partir de:

- arquivos que funcionam no carro: `MasterOnlyProtocol.cmc`, `Master&ExpanderProtocol.cmc`,
  `MASTERON.INI` e `MASTER&E.INI`;
- textos e tabelas embutidos no `ProTuneEditor.exe` 4.0.0: lista de PIDs, nomes dos
  campos e itens dos menus. Nada do programa foi executado nem alterado.

O código que lê e escreve esses arquivos está em `app/configurador/protune.py`, e a tela
fica em **Configurar › ProTune** no app.

## Protocolo CAN (`.cmc`)

É um texto no formato INI, em UTF-8 e com quebra de linha CRLF. Um `[CANCn]` corresponde a
um valor dentro de um quadro CAN:

| Campo | Significado |
|---|---|
| `CANID` | ID do quadro, em decimal (0x466 = 1126) |
| `OFFSET` | primeiro byte do valor (0..7) |
| `TIPO` | 1 = u8, 2 = s8, 3 = u16, 4 = s16, 5 = s32, 6 = u32; **+128 = little-endian (Intel)**. Sem o +128 é big-endian (Motorola), que é o que o expansor envia |
| `VMASK` | máscara do valor (255, 65535 ou um bit, para flags) |
| `MULT`, `DIV`, `ADDER` | valor no PID = valor_CAN × MULT ÷ DIV + ADDER |
| `PID` | canal da dash que recebe o valor |
| `CSIZE`/`CID`/`CMASK` | "compound ID" (multiplexação). Não usamos: 0/0/255 |

Cada PID tem **unidade e casas decimais fixas** na dash. O número que chega ao PID é
inteiro, e a dash coloca a vírgula sozinha. Por exemplo, o PID 52 ("Ext. Analog Input 1",
V, 3 casas) mostra 2888 como 2,888 V. Os canais da ECU confirmam essa regra: o RPM é
×1, o MAP é ×10 (kPa com 1 casa) e o TPS é ×200/51, ou seja byte/255 × 100 % com 1 casa.

### Escalas usadas pelo app

| O expansor envia | Tipo | PID sugerido | MULT/DIV para PID com 3 casas (V) ou 1 casa (°C, Hz) |
|---|---|---|---|
| Contagem do ADC (sem conversão) | u16 | 52..59 Ext. Analog Input 1..8 | **55/39**: dá mV no pino do conector |
| Temperatura NTC (°C × 10) | s16 | 74..79 Ext. Tc Temp. 1..6 | 1/1 |
| Frequência (Hz × 10) | u16 | 60..63 Ext. Digital Freq. 1..4 | 1/1 |
| Termopar (°C × 4) | s16 | 74..79 | 5/2 |

O fator 55/39 é exato:

    mV = contagem/4095 × 3300 × (24,9k + 33,2k)/33,2k = contagem × 191730/135954 = contagem × 55/39

O arquivo antigo usava 141/100, que dá 0,02 % de erro.

Se o PID de destino tiver outra quantidade de casas, o app recalcula a escala. Ele também
não oferece PIDs cuja unidade não combina com o valor (por exemplo, °C num PID em volts).

**Códigos de falha:** o NTC aberto é enviado como 32767 e aparece como 3276,7 °C; em curto é
−32768 (−3276,8 °C). O termopar com erro envia 666, que aparece como 166,5 °C. Em alarmes,
use limites que peguem esses valores.

## Canais configuráveis (`.INI`, `[PIDCFG0]`..`[PIDCFG9]`)

É o **único** jeito de dar nome livre a um valor. Cada seção tem:

`NAME`, `SNAME` (nome curto), `UNIT`, `DECPOINT` (casas), `PID` (**origem**),
`REF_0..10` → `ALVO_0..10` (tabela com até 11 pontos; os pontos zerados no fim não
contam) e `ENABLE`.

- **PIDCFG k gera o PID 195 + k.** Os PIDs 195..204 não aparecem na lista do editor, e no
  `MASTERON.INI` os três canais ligados (0..2) aparecem no mapa de log como 195, 196 e 197.
  Por isso o `.cmc` **nunca** deve mandar dado CAN para 195..204, ou dois escritores brigam
  pelo mesmo PID.
- `REF` está na unidade crua do PID de origem, ou seja o inteiro antes da vírgula. `ALVO` é a
  saída × 10^DECPOINT. Exemplo do `MASTER&E.INI`: "Pressão de Combustível" lê o PID 119 com
  REF 50..450 (0,50..4,50 V) e gera ALVO 0..1000 (0,00..10,00 bar).

Para só dar nome, o app grava uma reta y = x com dois pontos. A faixa é larga: −50..300 °C,
0..6 V ou 0..5000 Hz. A saída é o mesmo valor do PID de origem, com o nome escolhido.

### O que estava errado no `MASTER&E.INI` atual

- "NTC 2", "NTC 3", "NTC 4" e "TERMOPAR K" leem os PIDs 83, 84, 85 e 23, mas nenhum quadro
  do `Master&ExpanderProtocol.cmc` escreve nesses PIDs. Além disso, as tabelas deles estão
  zeradas. Por isso esses nomes não mostram nada.
- O `.cmc` manda dados da ECU (195, 196, 202) e do expansor (197..201) **para dentro** das
  saídas dos canais configuráveis. O termopar, por exemplo, vai para o 201, que é a saída
  do PIDCFG6 "Sterring".

Para resolver, use o `MasterOnlyProtocol.cmc` como base. Nele a ECU usa 82..91 (User
Channels) e não usa 195..204. Depois deixe o app acrescentar o expansor nos PIDs livres e
criar os nomes.

## Fluxo no app

1. **Configurar › ProTune › Abrir .cmc da ECU…** e escolha o `MasterOnlyProtocol.cmc`. Os
   canais que já estavam nos IDs do expansor (0x466..0x468) são substituídos.
2. Confira o PID de cada entrada. O app sugere PIDs livres e marca os que a ECU já usa.
3. Se quiser, digite um "Nome na dash".
4. Clique em **Salvar protocolo CAN (.cmc)…**. O nome sugerido é `<base>+Expansor.cmc`, e o
   original não é tocado.
5. Clique em **Gravar nomes no projeto da dash (.INI)…**. O app só usa canais configuráveis
   desligados, ou um que já lia o mesmo PID (de uma exportação anterior). Ele mostra o que
   vai mudar, pede confirmação e cria um `.bak`.
6. No Dash Editor: abra o projeto, carregue o `.cmc` na tela de CAN, confira os Canais
   Configuráveis e, nas telas, use o PID 195 + k para mostrar o canal com nome. Depois
   envie para a dash.

## Ainda não confirmado na dash

- O mapeamento PIDCFG k → PID 195 + k vem do mapa de log, não de um teste na tela.
- A unidade de `REF` foi deduzida de 2 dos 3 canais do `MASTER&E.INI`. O terceiro,
  "Temperatura do Combustível" lendo o PID 108, só faz sentido se REF estiver em mV.

Um teste rápido confirma as duas coisas: grave um nome num canal de tensão e veja na dash
se o canal configurável mostra a mesma tensão que o PID de origem.
