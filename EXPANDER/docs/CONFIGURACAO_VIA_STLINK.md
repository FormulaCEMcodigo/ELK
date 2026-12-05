# Módulo Expansor de Sensores: configuração via ST-Link (firmware v2.3)

Este documento descreve as mudanças feitas no firmware para permitir que a placa seja configurada por um app no PC, conectado pelo ST-Link nos pinos de debug (SWD), **sem recompilar o firmware**.

Ele serve para duas pessoas:
- quem mantém o firmware (o que mudou, onde e por quê);
- quem vai escrever o app (endereços, formato dos dados e protocolo de comandos).

---

## 1. Visão geral

| Antes (v1.x) | Agora (v2.0) |
|---|---|
| IDs CAN `0x466/0x467/0x468` fixos no `main.c` | `g_cfg.can_id_tx[3]`, cada quadro pode ser desligado |
| Filtro de RX `0x2FA` fixo | `g_cfg.can_id_rx` |
| CAN sempre a 500 kbit/s | `g_cfg.can_bitrate_kbps`: 125 / 250 / 500 / 1000 |
| Envio a cada bloco ADC (~100 Hz) | `g_cfg.periodo_envio_ms`, por tempo (0 = 10 ms, igual à v1.x) |
| `usar_termopar = 1` fixo | `g_cfg.usar_termopar` |
| `config_filtros[10]` fixo | `g_cfg.filtro[10]` |
| `MAX_SLEW_STEP 20` igual para todos | `g_cfg.param_filtro[10]`, um por entrada (slew: passo a cada 10 ms; Kalman: dinâmica) |
| Taxa de amostragem fixa no código | medida no boot a partir do TIM3: basta mudar o timer no `.ioc` (v2.2) |
| Só média, média truncada e slew | + **filtro de Kalman adaptativo** (v2.2) |
| Nenhuma leitura de pulsos | conversão **Frequência** (wheel speed etc., v2.2) |
| Sempre 12 amostras por bloco | N = taxa × 10 ms: mais taxa no TIM3 = mais amostras em cada intervalo (v2.2) |
| Posição de cada sensor nos quadros escrita à mão | `g_cfg.mapa[3][4]`: qualquer entrada em qualquer slot |
| Entradas NTC enviavam só a contagem do ADC | `g_cfg.conversao[10]` (v2.1): por entrada, "nenhuma" ou "NTC MTE-4053", que já envia °C × 10 |
| Nenhum diagnóstico | Área "ao vivo" na RAM com leituras, status e contadores |

**Com a configuração de fábrica, a placa transmite exatamente os mesmos bytes, com os mesmos IDs, na mesma taxa da v1.x.** Uma placa atualizada para a v2.0 e nunca configurada continua funcionando no carro sem mudar nada no datalogger.

### Como funciona

```
                    ST-Link (SWD: SWDIO, SWCLK, GND, 3V3)
  ┌──────────┐     ───────────────────────────────────────      ┌──────────────────────────┐
  │  App PC  │  ── lê/escreve RAM 0x20004F00 (área ao vivo) ──▶ │ STM32F103C8 (rodando)    │
  │ (pyOCD)  │  ── lê/grava flash 0x0800FC00 (configuração) ──▶ │                          │
  └──────────┘                                                  └──────────────────────────┘
```

1. No boot, o firmware lê a **página de configuração** da flash. Se ela for válida (magic + versão + CRC + faixas), usa os valores dela. Senão, usa os valores de fábrica.
2. Enquanto roda, o firmware atualiza a **área ao vivo** na RAM: leituras dos 10 sensores, termopar, contadores do CAN e uma cópia da config em uso.
3. O app lê a área ao vivo pelo SWD **sem parar o processador** (o Cortex-M3 permite isso) e mostra tudo em tempo real.
4. Para mudar a configuração, o app escreve a config nova na área ao vivo e deixa um **comando**. O firmware valida, grava na flash e reinicia.

---

## 2. Mapa de memória

STM32F103C8: 64 KB de flash e 20 KB de RAM.

| Endereço | Tamanho | Região no `.ld` | Conteúdo |
|---|---|---|---|
| `0x08000000` – `0x0800DBFF` | 55 KB | `FLASH` | Programa (~27 KB usados) |
| `0x0800DC00` – `0x0800FBFF` | 8 KB (8 páginas) | `TABELAS` | 8 tabelas personalizadas, uma por página (v2.3) |
| `0x0800FC00` – `0x0800FFFF` | 1 KB (1 página) | `CONFIG` | `ConfigModulo` (96 bytes usados) |
| `0x20000000` – `0x200046FF` | 17,75 KB | `RAM` | Variáveis, heap e pilha (topo da pilha em `0x20004700`) |
| `0x20004700` – `0x20004EFF` | 2 KB | `TROCA` | Área de troca: espelho da CAN + tabela a gravar (v2.3) |
| `0x20004F00` – `0x20004FFF` | 256 B | `LIVE` | `AreaAoVivo` (252 bytes usados) |

Esses endereços são um **contrato** com o app. Eles aparecem em três lugares que precisam concordar:
- `STM32F103C8TX_FLASH.ld` (regiões `CONFIG` e `LIVE`);
- `Core/Inc/config.h` (`CONFIG_FLASH_ENDERECO`, `LIVE_RAM_ENDERECO`);
- o app.

O `.ld` tem `ASSERT`s e o `config.h` tem `_Static_assert`s: se alguém mudar um lado e esquecer o outro, **o build falha** em vez de gerar uma placa incompatível.

---

## 3. Estrutura `ConfigModulo` (flash, `0x0800FC00`, 96 bytes)

Todos os campos multibyte estão em **little-endian**. Atenção: isso é diferente dos dados no CAN, que são big-endian.

| Offset | Tipo | Campo | Faixa válida | Padrão |
|---:|---|---|---|---|
| 0 | `uint32` | `magic` | `0x47464353` ("SCFG" na memória) | — |
| 4 | `uint16` | `versao` | `2` (firmware 2.1). O `1` do firmware 2.0 continua sendo lido, ver seção 3.1 | — |
| 6 | `uint16` | `tamanho` | `96` | — |
| 8 | `uint16[3]` | `can_id_tx` | `0x000`–`0x7FF` ou `0xFFFF` (desliga o quadro) | `0x466, 0x467, 0x468` |
| 14 | `uint16` | `can_id_rx` | `0x000`–`0x7FF` | `0x2FA` |
| 16 | `uint16` | `can_bitrate_kbps` | `125`, `250`, `500`, `1000` | `500` |
| 18 | `uint16` | `periodo_envio_ms` | `0` (padrão = 10 ms) ou `10`–`10000`. **Abaixo de 10 ms é recusado:** a rede aceita no máximo 100 mensagens/s | `0` |
| 20 | `uint8` | `usar_termopar` | `0` ou `1` | `1` |
| 21 | `uint8[3]` | reservado | manter `0` | `0` |
| 24 | `uint8[10]` | `filtro` | `0` média simples, `1` média truncada, `2` slew rate, `3` Kalman (fw 2.2) | `0,0,1,1,2,2,2,0,0,0` |
| 34 | `uint8[2]` | reservado | manter `0` | `0` |
| 36 | `uint16[10]` | `param_filtro` | `1`–`4095`. Slew: passo em contagens a cada 10 ms. Kalman: dinâmica do sinal. (Era `slew_passo` até a v2.1: mesmo lugar e valor) | `20` em todos |
| 56 | `uint8[3][4]` | `mapa` | `0`–`9` Input 1–10, `10` termopar, `0xFF` vazio | ver abaixo |
| 68 | `uint8[10]` | `conversao` | `0` nenhuma (envia ADC), `1` NTC MTE-4053 (°C × 10), `2` frequência de pulsos (Hz × 10, fw 2.2), `16`–`23` tabela personalizada do slot 1–8 (°C × 10, fw 2.3) | `0` em todos |
| 78 | `uint16` | `taxa_amostragem_hz` | `0` = usar o TIM3 do `.ioc`; senão `100`–`6000` Hz por canal (fw 2.3) | `0` |
| 80 | `uint8[12]` | reservado | manter `0` | `0` |
| 92 | `uint32` | `crc32` | CRC32 IEEE dos bytes 0–91 | `0x7F43A0D6` (config de fábrica v2) |

**CRC:** CRC-32 padrão IEEE 802.3, o mesmo de `zlib.crc32()` do Python, calculado sobre os 92 primeiros bytes.

**Formato `struct` do Python** (usado em `tools/gerar_config.py`):
```python
FORMATO_SEM_CRC = "<IHH3HHHHB3x10B2x10H12B10B14x"   # 92 bytes, depois anexar "<I" com o CRC
```

### 3.1 Compatibilidade com o firmware 2.0 (configuração v1)

A v2 só ocupou 10 bytes que na v1 eram reservados (sempre 0). Por isso:
- **Firmware 2.1 com uma config v1 na flash:** `Config_Carregar()` confere a v1 pelo CRC dela e a usa como v2, com `conversao[] = 0`. A placa continua igual; a flash só é regravada quando o usuário gravar algo novo pelo app.
- **App com uma placa no firmware 2.0:** o app grava no formato v1. Se alguma entrada estiver com conversão, ele recusa e pede pra atualizar o firmware.

### 3.2 Conversão NTC (MTE-4053)

Circuito das entradas NTC: pull-up de 1 kΩ para +5 V, NTC até o GND e o mesmo divisor 24,9 k/33,2 k das entradas analógicas antes do pino do ADC (3,3 V). Detalhes em `Core/Inc/ntc.h`.

- **Tabela:** gerada por `tools/gerar_tabela_ntc.py` a partir da curva R×T do sensor e dos valores do circuito. O script calcula, para cada ponto da curva, a contagem do ADC esperada, e escreve `Core/Inc/tabela_ntc_mte4053.h` (firmware) e `app/configurador/tabelas_ntc.py` (app). **Não edite esses dois arquivos à mão**: mude o script e rode de novo.
- **No firmware:** só interpolação linear com inteiros entre os pontos (`NTC_Converter()` em `ntc.c`). A conversão acontece depois do filtro, na hora de montar o quadro CAN. `sensores_prontos[]` e a área ao vivo continuam em contagens.
- **No CAN:** `int16` com sinal, em °C × 10 (873 = 87,3 °C), big-endian.

| Situação | Contagem do ADC | Valor enviado |
|---|---|---|
| Sensor em curto com o GND (R < 20 Ω) | ≤ 69 | `-32768` (`0x8000`) |
| Mais quente que a tabela (> 120 °C) | 70–370 | `1200` (limitado a 120,0 °C) |
| Dentro da tabela (0–120 °C) | 370–3142 | interpolado |
| Mais frio que a tabela (< 0 °C) | 3142–3417 | `0` (limitado a 0,0 °C) |
| Sensor desconectado (R > 50 kΩ) | ≥ 3418 | `32767` (`0x7FFF`) |

Curva usada (firmware 2.3.1, valores do fabricante; ponto médio onde há faixa): 0 °C 9000 Ω · 10 °C 5870 · 20 °C 3715 · 30 °C 2430 · 40 °C 1620 · 50 °C 1100 · 60 °C 770 · 70 °C 540 · 80 °C 380 · 90 °C 280 · 100 °C 205 · 110 °C 153,6\* · 120 °C 116,7\* Ω.

\* 110 e 120 °C são extrapolados pela equação beta (B = 4130 K, média medida entre 70 e 100 °C), para a leitura continuar subindo num superaquecimento.

> **Correção na 2.3.1:** a curva usada até a 2.3.0 (5700 Ω a 0 °C, 2000 Ω a 25 °C, 185 Ω a 100 °C) estava deslocada ~10 °C: a placa mostrava ~10 °C a menos entre 20 e 60 °C e ~4 °C a menos perto de 100 °C.

> **Precisão:** os resistores são conhecidos, mas as duas **tensões** são supostas exatas: os +5 V do pull-up (regulador L78M05, ±4% típico) e os 3,3 V da referência do ADC (VDDA, AMS1117-3.3, ±1,5% típico). A contagem lida é proporcional a 5 V ÷ 3,3 V, então qualquer desvio nessa razão vira erro de temperatura, **maior no frio que no quente**:
>
> | Real | +5 V = 4,90 V (−2%) | +5 V = 5,10 V (+2%) | 3,3 V = 3,25 V (−1,5%) |
> |---|---|---|---|
> | 25 °C | +1,9 °C | −1,5 °C | −1,2 °C |
> | 50 °C | +1,2 °C | −1,0 °C | −0,7 °C |
> | 80 °C | +1,0 °C | −0,8 °C | −0,6 °C |
> | 100 °C | +1,0 °C | −0,7 °C | −0,6 °C |
>
> Para corrigir, meça os +5 V e os 3,3 V reais da placa e ajuste `VCC` e `VREF` em `tools/gerar_tabela_ntc.py`. Fora de 0–120 °C o valor fica travado nas pontas; para ampliar a faixa, acrescente pontos na curva.

### Mapa de quadros (padrão)

Cada quadro tem 8 bytes = 4 slots de 2 bytes (big-endian). `mapa[q][s]` diz o que vai no slot `s` do quadro `q`.

| Quadro | ID | Slot 0 (bytes 0–1) | Slot 1 (2–3) | Slot 2 (4–5) | Slot 3 (6–7) |
|---|---|---|---|---|---|
| 0 | `0x466` | Input 1 | Input 2 | Input 3 | Input 4 |
| 1 | `0x467` | Input 5 | Input 6 | Input 7 | Input 8 |
| 2 | `0x468` | Input 9 | Input 10 | Termopar | vazio (`0x0000`) |

Exemplo de uso: para mandar só os Inputs 1 e 5 num único ID `0x500`, configure `can_id_tx = [0x500, 0xFFFF, 0xFFFF]` e `mapa[0] = [0, 4, 0xFF, 0xFF]`.

### Validação

O firmware só usa (ou grava) uma config se **todos** os itens abaixo passarem:
magic, versão, tamanho, CRC e a faixa de cada campo da tabela. Uma config inválida na flash nunca derruba a placa: ela volta para os valores de fábrica e informa isso em `config_origem`.

---

## 4. Estrutura `AreaAoVivo` (RAM, `0x20004F00`, 252 bytes)

Versão 2 (firmware 2.2). A versão 1 (firmware 2.0/2.1) tem 244 bytes, o offset 50 reservado e não tem o campo do offset 244; o app lê as duas.

O app **só escreve** em `comando` e `cfg_pendente`. Todo o resto é escrito pelo firmware.

| Offset | Tipo | Campo | Descrição |
|---:|---|---|---|
| 0 | `uint32` | `magic` | `0x45564C53` ("SLVE"). Escrito por último no boot: se estiver certo, o resto do cabeçalho já está pronto |
| 4 | `uint16` | `versao` | `1` |
| 6 | `uint16` | `tamanho` | `252` (v1: `244`) |
| 8 | `uint32` | `versao_firmware` | `0x00MMmmpp`, por exemplo `0x00020100` = 2.1.0 |
| 12 | `uint32` | `contador_blocos` | +1 a cada bloco filtrado (~100/s, já que cada bloco dura ~10 ms). Se não mudar, o ADC parou |
| 16 | `uint16[10]` | `sensores` | Valores filtrados dos Inputs 1–10 (0–4095), **sempre em contagens**, mesmo com conversão. O app converte com a mesma tabela para exibir |
| 36 | `int16` | `termopar_bruto` | Mesmo valor enviado no CAN (×0,25 °C; 666 = erro) |
| 38 | `uint8` | `termopar_status` | `0` OK, `1` aberto, `2` desabilitado, `3` erro SPI |
| 39 | `uint8` | `config_origem` | `0` padrão (flash vazia), `1` flash, `2` padrão (flash inválida) |
| 40 | `uint32` | `can_quadros_enviados` | Quadros entregues ao controlador CAN |
| 44 | `uint32` | `can_quadros_descartados` | Quadros perdidos (sem mailbox livre ou erro) |
| 48 | `uint8` | `comando` | Escrito pelo app, ver seção 5 |
| 49 | `uint8` | `resultado` | Escrito pelo firmware, ver seção 5 |
| 50 | `uint16` | `taxa_amostragem_hz` | Amostras/s de cada canal, medidas no boot (v2; na v1 era reservado = 0) |
| 52 | `ConfigModulo` | `cfg_ativa` | Cópia da configuração **em uso** |
| 148 | `ConfigModulo` | `cfg_pendente` | O app escreve aqui antes de mandar salvar |

> **Diagnóstico rápido:** `can_quadros_descartados` subindo sem parar quase sempre significa que não há outro nó no barramento para dar ACK, que falta o resistor de terminação de 120 Ω, ou que o bitrate está diferente do resto da rede.

---

| 244 | `uint16` | `taxa_maxima_hz` | Limite do ADC com a sequência e os tempos de amostragem do `.ioc` (v2) |
| 246 | `uint16` | `amostras_por_bloco` | N: amostras de cada canal em cada bloco de ~10 ms (v2) |
| 248 | `uint16` | `carga_media_permil` | Tempo de processamento de um bloco ÷ duração do bloco, em milésimos (150 = 15 %): média móvel (v2) |
| 250 | `uint16` | `carga_pico_permil` | Idem, maior valor do último ~1 s (v2) |

> Nas entradas configuradas como **pulso** (`conversao` 2 ou 3), `sensores[i]` traz a **frequência em décimos de Hz**, e não a contagem do ADC.

## 5. Protocolo de comandos (app → firmware)

| `comando` | Nome | O que o firmware faz |
|---:|---|---|
| 0 | `CMD_NENHUM` | nada |
| 1 | `CMD_SALVAR_CONFIG` | Valida `cfg_pendente`; se estiver ok, grava na flash, confere e **reinicia** |
| 2 | `CMD_RESTAURAR_PADRAO` | Apaga a página de config e **reinicia** (volta aos valores de fábrica) |
| 3 | `CMD_REINICIAR` | Só reinicia |
| 4 | `CMD_GRAVAR_TABELA` | (fw 2.3) Valida a tabela da área de troca e grava no slot indicado, **sem reiniciar** |
| 5 | `CMD_APAGAR_TABELA` | (fw 2.3) Apaga o slot indicado na área de troca, **sem reiniciar** |

| `resultado` | Significado |
|---:|---|
| 0 | Ocioso (nenhum comando desde o boot) |
| 1 | OK |
| 2 | Erro de validação (CRC, magic, versão ou campo fora da faixa) |
| 3 | Erro ao apagar/gravar/verificar a flash |
| 4 | Comando desconhecido |

### Sequência para gravar uma configuração

1. Ler `magic`/`versao` da área ao vivo e confirmar que o firmware é compatível.
2. Ler `cfg_ativa`, mostrar ao usuário e deixar ele editar.
3. Montar a `ConfigModulo` nova **com o CRC calculado**.
4. Escrever os 96 bytes em `0x20004F00 + 148`.
5. Escrever `1` em `0x20004F00 + 48` (`comando`). **Sempre por último.**
6. Ler `comando` até ele voltar a `0`, ou esperar ~100 ms. Se `resultado = 2`, mostrar erro de validação.
7. A placa reinicia sozinha. Esperar ~300 ms, ler `cfg_ativa` e conferir se `config_origem = 1` e se a config bate com a enviada.

O firmware copia `cfg_pendente` para a RAM normal antes de validar. Então, mesmo que o app escreva algo no meio do processo, o que é gravado na flash é exatamente o que foi validado.

### Alternativa: gravar a flash direto

O app (ou o STM32CubeProgrammer) também pode gravar os 96 bytes direto em `0x0800FC00` e depois dar reset. Isso funciona mesmo que o firmware esteja travado ou nem esteja gravado, mas exige o algoritmo de flash do debugger. O pyOCD e o CubeProgrammer já têm esse algoritmo.

---

## 6. Testar sem o app (só com o STM32CubeProgrammer)

> O app de configuração já existe: veja [`app/LEIA-ME.md`](../app/LEIA-ME.md). Esta seção serve para diagnosticar a placa sem ele.

1. Compile e grave o firmware v2.0 pelo CubeIDE, como sempre.
2. Rode o gerador (edite os valores no topo do arquivo, se quiser):
   ```powershell
   python tools\gerar_config.py minha_config.bin
   ```
3. No **STM32CubeProgrammer**: conecte, abra *Erasing & Programming*, escolha o `.bin`, coloque *Start address* = `0x0800FC00` e clique em *Start Programming*. Depois dê reset na placa.
4. Para ver a área ao vivo: na aba *Memory & File editing*, endereço `0x20004F00`, tamanho `0xF4`. Use o modo de conexão *Hot plug* para não resetar a placa. Os Inputs ficam a partir do byte 16.
5. Para voltar ao padrão: apague a página em `0x0800FC00` (*Erase selected sectors*, último setor) ou escreva `2` no byte `0x20004F30` (o campo `comando`).

> Regravar o firmware pelo CubeIDE **não apaga a configuração**: ele apaga só as páginas que o código ocupa. Já um *Full chip erase* no CubeProgrammer apaga tudo, inclusive a config, e a placa volta ao padrão.

---

## 7. Lista de mudanças no código

### Arquivos novos
- **`Core/Inc/config.h`**: estruturas `ConfigModulo` e `AreaAoVivo`, constantes, códigos de comando e travas de layout (`_Static_assert`).
- **`Core/Src/config.c`**: valores de fábrica (`Config_Padrao`), validação, CRC32, leitura no boot (`Config_Carregar`), gravação e apagamento da flash e caixa de comandos (`Config_ProcessarComandos`).
- **`tools/gerar_config.py`**: gera o `.bin` de configuração e serve de referência para o app.
- **`docs/CONFIGURACAO_VIA_STLINK.md`**: este documento.
- **`_backup_original_2026-11-30/`** (só local, fora do git): cópia do `main.c` e do `.ld` originais. No repositório ELK, as versões originais estão no histórico do git (commit `1182aa3`).

### `STM32F103C8TX_FLASH.ld`
- `FLASH` passou de 64K para 63K; nova região `CONFIG` (1K em `0x0800FC00`).
- `RAM` passou de 20K para 20K − 256; nova região `LIVE` (256 B em `0x20004F00`).
- Nova seção `.live_data (NOLOAD)` na região `LIVE`.
- `ASSERT`s conferindo os endereços.

### `Core/Src/main.c` (todas as mudanças dentro de blocos `USER CODE`, marcadas com `[v2.0]`)
- `#include "config.h"`.
- Removidos `usar_termopar`, `MAX_SLEW_STEP`, `enum TipoFiltro` (que foi para o `config.h`) e `config_filtros[]`.
- `Config_Carregar()` é chamada no início do `USER CODE 2`, antes de ligar o ADC/DMA.
- `AplicarBitrateCAN()`: ajusta Prescaler/BS1/BS2 conforme a config antes do `HAL_CAN_Start`.
- O filtro de RX usa `g_cfg.can_id_rx`.
- O loop principal foi reescrito e dividido em `Config_ProcessarComandos()`, `LerTermopar()` e `EnviarQuadrosCAN()`.
- **Os marcadores `USER CODE BEGIN WHILE` / `USER CODE BEGIN 3` foram restaurados.** Na v1.x o conteúdo do `while(1)` estava fora deles, e regenerar o código pelo CubeMX apagaria o loop inteiro.
- `FiltrarSensores()` usa `g_cfg.filtro[]` e publica as leituras em `g_live`.
- `SlewRateLimiter()` usa `g_cfg.param_filtro[sensor]` (até a v2.1 o campo se chamava `slew_passo`).
- `EnviarQuadrosCAN()`: um único laço monta os quadros a partir de `can_id_tx` e `mapa`, no lugar dos três blocos copiados. Também conta quadros enviados e descartados.

### Correção de comportamento: leitura do termopar
Na v1.x o MAX6675 era lido a **cada volta do `while(1)`**. Pelo datasheet, baixar o CS interrompe a conversão em andamento, e cada conversão leva até 220 ms. Lendo milhares de vezes por segundo, a conversão nunca terminava, e o valor lido podia ficar congelado ou desatualizado. Agora a leitura acontece a cada **250 ms** (`TERMOPAR_INTERVALO_MS`) e o último valor é reenviado entre leituras. O retorno de `HAL_SPI_Receive` também passou a ser verificado.

O formato no CAN não mudou: ×0,25 °C, 666 = erro, 0 = desabilitado.

---

### Firmware 2.1: conversão NTC por entrada
- **Arquivos novos:** `Core/Inc/ntc.h`, `Core/Src/ntc.c` (conversão), `Core/Inc/tabela_ntc_mte4053.h` (gerado) e `tools/gerar_tabela_ntc.py` (gerador).
- **`config.h`:** campo `conversao[10]` no offset 68, `enum TipoConversao`, `CONFIG_VERSAO = 2` e `FW_VERSAO = 2.1.0`.
- **`config.c`:** valida `conversao[]` e migra config v1 (`MigrarDeV1`).
- **`main.c`:** `ValorDaFonte()` passa cada Input por `Conversao_Aplicar()` antes de ir para o quadro CAN.
- **App:** a coluna "Conversão" fica na tela Entradas. Os cards mostram °C nas entradas NTC, e o gráfico "Temperaturas" junta o termopar e os NTCs. O rótulo fixo "NTC/Analógico" saiu, porque há módulos em que todas as entradas são analógicas.

### App 2.1: tela Entradas pelo conector
A tela Entradas mostra a face frontal do conector DT13-12PA (vista do encaixe, conferida no desenho TE "DT13-12PX-B016", folha 1: numeração em U, 1→6 subindo à esquerda, 7→12 descendo à direita, chave "A" embaixo). O pinout vem do relatório de desenvolvimento e fica em `app/configurador/conector.py` (`PINOS`):

| Pino | 1–4 | 5 | 6 | 7 | 8 | 9 | 10 | 11 | 12 |
|---|---|---|---|---|---|---|---|---|---|
| Ligação | Input 1–4 (NTC) | Input 5 | Input 6 | Input 10 | Input 9 | Input 8 | Input 7 | VCC (+5 V) | GND |

Se uma versão do módulo mudar o pinout do conector, basta ajustar `PINOS`.

### Firmware 2.2: Kalman, pulsos e taxa de amostragem livre

**Arquivos novos:** `Core/Inc/amostragem.h` + `Core/Src/amostragem.c` e `Core/Inc/processamento.h` + `Core/Src/processamento.c`.

#### Mudar a taxa de amostragem = mais amostras por intervalo (só no `.ioc`)
O CAN pode mandar no máximo 100 mensagens/s (limite de outro dispositivo da rede). Por isso, aumentar a taxa do timer **não** acelera o envio: aumenta **quantas amostras entram em cada intervalo de 10 ms** (oversampling).

1. No CubeMX, em **TIM3 → Parameter Settings**, ajuste o **Prescaler** e/ou o **Counter Period**. Taxa por canal = 72 MHz ÷ ((Prescaler + 1) × (Period + 1)).
2. Gere o código e compile. **Não precisa mexer em mais nada:** o buffer do DMA, o tamanho dos blocos e as médias se ajustam sozinhos.

| Counter Period (Prescaler 71) | Taxa por canal | Amostras por bloco (N) | Buffer do DMA usado |
|---|---|---|---|
| 832 (original) | ~1200 Hz | 12 | 240 |
| 415 | ~2400 Hz | 24 | 480 |
| 207 | ~4800 Hz | 48 | 960 |
| 166 | ~6000 Hz | 60 | 1200 |

**Como funciona:** no boot, `Amostragem_Medir()` lê os registradores do TIM3, do RCC e do ADC e calcula:
- a taxa real;
- o limite do ADC;
- **N = taxa × 10 ms**, entre 4 e 64.

O buffer `adc_buffer` é declarado pro maior caso (64 × 10 × 2 = 1280 posições, 2,5 KB). O DMA é iniciado com 2 × N × 10, e os callbacks de meia e de transferência completa continuam marcando o fim de cada bloco. `LerADC`, as médias, o Kalman e a detecção de pulsos usam N.

| O quê | Antes (até v2.1) | Agora (v2.2) |
|---|---|---|
| Tamanho do bloco | sempre 12 amostras | N = taxa × 10 ms (bloco sempre ~10 ms) |
| Buffer do DMA | 240 fixo | dimensionado pro máximo, usado conforme N |
| Média truncada | descarta 2 + 2 de 12 | descarta N/6 de cada ponta (2 + 2 com N = 12) |
| Envio CAN | a cada bloco do ADC | por tempo, `periodo_envio_ms`: 0 = 10 ms, mínimo 10 ms |
| Slew rate | passo por bloco | passo a cada 10 ms |
| Kalman / frequência | não existiam | usam `dt` e a taxa medidos |

**Com N = 12 (timer original) o resultado é idêntico ao das versões anteriores.** Testado no PC com 100 mil blocos aleatórios: as médias novas deram zero diferenças em relação ao algoritmo antigo.

**Sampling Time (tempo de amostragem) e limite do ADC:** pra medir cada canal, o ADC liga um capacitor interno (~8 pF) ao pino por um tempo, o *Sampling Time*, e depois converte (mais 12,5 ciclos fixos). O capacitor carrega através da resistência que está antes do pino (~14,5 kΩ nas entradas desta placa). Se o tempo for curto demais pra essa resistência, a leitura sai errada.

- **Antes:** 239,5 ciclos, o que aguentaria uma fonte de até ~250 kΩ (exagero pra 14,5 kΩ). A varredura dos 10 canais levava 210 µs, e o limite era **~4,7 kHz**.
- **v2.2:** **71,5 ciclos**, no `.ioc` e no código gerado. Pela fórmula do datasheet do F103 (R_AIN < Ts ÷ (f_ADC · C_ADC · ln 2¹⁴) − R_ADC), isso aguenta até ~76 kΩ: 5× de margem pras entradas da placa, que ainda têm 22 nF no pino. A varredura cai pra 70 µs e o limite sobe pra **~14,3 kHz**. **Qualquer timer até 5 kHz fica com quase 3× de folga.**
- O backup do `.ioc` anterior está em `_backup_original_2026-11-30/` (só local; no git, veja o histórico do `Sensor Module.ioc`).
- O app mostra a taxa e o limite no Diagnóstico, e avisa em vermelho se o timer passar dele.

**Carga da CPU:** cada bloco precisa ser processado antes de o DMA terminar a outra metade do buffer, ou seja, em menos de ~10 ms. O firmware cronometra esse processamento com o contador de ciclos do Cortex-M3 (DWT) e publica a média e o pico do último segundo. O Diagnóstico do app mostra isso e fica vermelho acima de 70 %. Ao subir a taxa (mais amostras por bloco, mais trabalho), confira esse número. A parte mais pesada é a média truncada, porque ordena as amostras.

**Testado no PC** com o mesmo `processamento.c`: um degrau no slew dá exatamente o mesmo resultado a 600, 1200 e 2400 Hz.

#### Filtro de Kalman adaptativo (`FILTRO_KALMAN = 3`)
- O modelo é um passeio aleatório: predição `P += Q`, com `Q = dinâmica² × dt`, e correção `K = P/(P+R)`.
- **R é medido a cada bloco**, pelas diferenças entre amostras vizinhas. Assim o filtro suaviza mais quando há ruído e responde rápido quando o sinal está limpo. Usar diferenças, e não a variância comum, evita confundir uma rampa lenta do sinal com ruído.
- **Parâmetro (`param_filtro`):** a dinâmica do sinal, em contagens/√s. Maior acompanha mudanças mais rápido; menor fica mais liso.
- **Teste com ruído σ = 40 contagens e dinâmica 20:** o desvio cai de 11,1 (média simples) pra 4,5 contagens, e um degrau de 1000 contagens chega a 90% em 0,13 s.

#### Frequência de pulsos (`CONV_FREQUENCIA = 2`)
- **Detecção:** é feita nas próprias amostras do ADC, com histerese: sobe em **2000** contagens (~2,8 V no sensor) e desce em **1200** (~1,7 V). Serve para sensor Hall ou saída digital de 5 V.
- **Envio:** Hz × 10 (uint16), medida pelo tempo entre bordas e recalculada a cada ~0,25 s. Sem pulso por 2 s, vai a 0.
- O filtro não se aplica às entradas de pulso.
- **Limites:** pela amostragem, dá pra medir com segurança até ~taxa ÷ 4 (**~300 Hz** a 1200 Hz e **~1200 Hz** a 4800 Hz). No **hardware original**, o RC da entrada (14,2 kΩ com 22 nF) corta em ~500 Hz. Pra frequências maiores, é preciso alterar esse RC.
- **Testado no PC com onda quadrada e ruído:** 800 e 1150 Hz medidos como 800,0 e 1149,9 Hz a 4800 Hz de amostragem (N = 48).
- **Testado no PC com onda quadrada e ruído:** 37,3 / 150 / 290 Hz medidos como 37,2 / 150,0 / 290,1 Hz a 1200 Hz de amostragem, e 600 Hz medidos como 599,8 Hz a 4000 Hz.

#### Área ao vivo v2
O offset 50 passou a trazer a taxa de amostragem medida, o offset 244 o limite do ADC e o 246 as amostras por bloco (tamanho 248). Nas entradas de pulso, `sensores[i]` traz a frequência em décimos de Hz.

#### Compatibilidade
A configuração continua na versão 2, com o mesmo layout: só ganhou valores novos em `filtro` e `conversao`. O app recusa gravar Kalman ou frequência numa placa com firmware anterior ao 2.2.

### Firmware 2.3: tabelas personalizadas, prévia da CAN e taxa pelo app

**Arquivos novos:** `Core/Inc/tabelas.h` + `Core/Src/tabelas.c` (firmware) e `app/configurador/tabelas.py` (app). O `.ld` antigo está em `_backup_original_2026-11-30/STM32F103C8TX_FLASH.ld.v22` (só local; no git, veja o histórico do `.ld`).

#### Tabelas personalizadas
- **Onde ficam:** 8 slots na flash, a partir de `0x0800DC00`, com **uma tabela por página de 1 KB**. A flash só apaga página inteira, então gravar ou apagar uma tabela nunca mexe nas outras. Uma página apagada (`0xFF…`) é um slot vazio.
- **Formato (`TabelaFlash`, 1024 bytes):**
  - magic `"STAB"`, versão 1 e tamanho;
  - `n_pontos` (2 a 64) e nome (até 23 caracteres ASCII);
  - limites de curto e aberto;
  - os pontos (contagem do ADC, °C × 10), em ordem estritamente crescente de contagem;
  - a resistência original de cada ponto, em décimos de Ω (só pro app reabrir e editar);
  - CRC32 dos bytes 0–1019.
- **Quem faz a conta:** o **app** calcula as contagens a partir dos pontos R×T, com a mesma conta de `tools/gerar_tabela_ntc.py` (pull-up de 1 kΩ pra 5 V, divisor 24,9k/33,2k, ADC de 3,3 V). O teste automático confere que, com a curva do MTE-4053, o resultado é idêntico à tabela fixa.
  - **Limite de curto:** a contagem de 1/5 da menor resistência.
  - **Limite de aberto:** o meio do caminho entre o ponto mais frio e o fio solto (~3485).
- **Firmware:** só valida (`Tabela_Validar`), grava e interpola com o mesmo `NTC_Converter` do MTE-4053. **Testado no PC:** um NTC de 10 kΩ com 24 pontos deu zero diferenças entre o C e o Python nas 4096 contagens. Tabelas corrompidas (CRC, contagens repetidas, nome sem fim, pontos demais) são recusadas.
- **Gravação pelo app:** o app escreve o slot (offset 64) e a tabela (offset 68) na área de troca (`0x20004700`) e manda `CMD_GRAVAR_TABELA`. O firmware copia, valida, grava a página, confere e recarrega a lista, sem reiniciar. Pra **ler** as tabelas, o app lê a flash direto pelo ST-Link.
- **Uso:** `conversao[i] = 16 + slot`. Slot vazio envia `32767` (como sensor aberto). A config **não** é recusada por apontar pra um slot vazio, senão apagar uma tabela invalidaria a config no boot. Em vez disso, o app **impede apagar** uma tabela em uso e avisa se a config aponta pra uma tabela vazia.

#### Prévia da CAN (espelho)
A cada envio, `EnviarQuadrosCAN()` copia pra área de troca (`0x20004700`, 64 bytes) o ID e os 8 bytes de cada quadro, se ele está ativo e **se o controlador CAN aceitou**, mais um contador de rodadas.

| Offset | Campo |
|---|---|
| 0 | magic `"SCAN"` |
| 4 | contador de envios |
| 8 | IDs (3 × uint16) |
| 14 | ativo (3 × uint8) |
| 17 | aceito (3 × uint8) |
| 22 | dados (3 × 8 bytes) |

O app mostra esses bytes coloridos por entrada e decodificados (°C, Hz, ADC, termopar). É o que foi entregue ao controlador, não uma estimativa.

#### Taxa de amostragem pelo app
O campo `taxa_amostragem_hz` (offset 78) vale `0` pra usar o `.ioc`, ou de 100 a 6000 Hz. No boot, `Amostragem_DefinirTaxa()` põe o TIM3 contando a 1 MHz (Prescaler = clock ÷ 1 MHz − 1) e calcula o Period pra taxa pedida. Se ela passar de 90 % do limite do ADC, usa 90 % do limite. Depois mede os registradores como sempre, e N, DMA, filtros e pulsos se ajustam.

## 8. Cuidados para quem for mexer no firmware

- **Mudou o layout de `ConfigModulo` ou `AreaAoVivo`?** Incremente `CONFIG_VERSAO` / `LIVE_VERSAO`, atualize os `_Static_assert`, este documento e o app. Uma placa com a versão antiga na flash vai voltar ao padrão (validação de versão), e isso é o esperado.
- **Novo campo?** Use o espaço de `reservado2` (14 bytes antes do CRC). Assim os offsets antigos continuam valendo.
- **Novo sensor NTC?** Acrescente a curva em `tools/gerar_tabela_ntc.py`, gere a tabela, crie um novo valor no **final** de `TipoConversao` (config.h), trate-o em `Conversao_Aplicar()` (ntc.c) e acrescente o nome em `NOMES_CONVERSAO` (app/configurador/protocolo.py).
- **Novo tipo de filtro?** Acrescente no **final** do `enum TipoFiltro`, antes de `FILTRO_QTD`. Nunca reordene: os números estão gravados na flash das placas.
- **Regenerou código pelo CubeMX?** Confira se o `.ld` não foi sobrescrito. O CubeIDE normalmente não sobrescreve o linker script, mas vale checar se `CONFIG` e `LIVE` continuam lá.
- **Proteção de leitura (RDP nível 1)** bloqueia o acesso pelo SWD. Se ela for ativada, este esquema de configuração deixa de funcionar.
- A flash suporta ~10.000 ciclos de apagamento por página. Gravar configs de vez em quando não é problema, mas nunca chame `Config_GravarFlash()` em loop.
