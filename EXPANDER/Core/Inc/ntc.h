/**
  ******************************************************************************
  * @file    ntc.h
  * @brief   Conversão de contagem do ADC em temperatura para sensores NTC.
  ******************************************************************************
  *
  * COMO A PLACA "MEDE" A RESISTÊNCIA DO NTC
  * ---------------------------------------
  * Nas entradas NTC há um pull-up de 1 kΩ para +5 V. O sensor liga o pino ao GND.
  * Depois disso vem o mesmo divisor das entradas analógicas (24,9 kΩ / 33,2 kΩ),
  * que reduz 0–5 V para 0–2,86 V antes do pino do STM32 (ADC de 3,3 V):
  *
  *   +5V ──[1 kΩ]──┬── SENSOR (NTC até o GND)
  *                 └──[24,9 kΩ]──┬── pino ADC
  *                               └──[33,2 kΩ]── GND
  *
  * Quanto mais quente, menor a resistência do NTC, menor a tensão, menor a contagem.
  *
  * POR QUE UMA TABELA DE CONTAGENS (E NÃO DE RESISTÊNCIAS)
  * ------------------------------------------------------
  * Converter contagem -> resistência -> temperatura exige divisões e logaritmo em
  * ponto flutuante, 1000 vezes por segundo (10 entradas x 100 blocos). O STM32F103
  * não tem FPU, então isso seria lento. Em vez disso, o script
  * tools/gerar_tabela_ntc.py faz essa conta UMA vez, no PC: para cada ponto da curva
  * do sensor (temperatura, resistência), calcula qual contagem do ADC a placa vai
  * ler. O firmware só precisa achar entre quais dois pontos a contagem lida está e
  * interpolar em linha reta, com números inteiros.
  *
  * FORMATO DA TEMPERATURA
  * ----------------------
  * int16 em décimos de grau: 873 = 87,3 °C; -125 = -12,5 °C. Vai no CAN como os
  * outros valores (2 bytes, big-endian), mas COM SINAL (complemento de dois).
  * Dois valores reservados indicam falha:
  *   NTC_ABERTO (32767)  -> sensor desconectado / fio rompido (contagem muito alta)
  *   NTC_CURTO  (-32768) -> sensor em curto com o GND (contagem muito baixa)
  * Fora da tabela, mas sem caracterizar falha, o valor é limitado ao primeiro ou
  * último ponto da tabela.
  ******************************************************************************
  */

#ifndef NTC_H
#define NTC_H

#include <stdint.h>

#define NTC_ABERTO   ((int16_t)32767)
#define NTC_CURTO    ((int16_t)(-32768))

/* Um ponto da tabela: "quando o ADC lê `contagem`, a temperatura é `temp_dC`". */
typedef struct {
    uint16_t contagem;   /* contagem do ADC esperada (0..4095)  */
    int16_t  temp_dC;    /* temperatura em décimos de °C         */
} PontoNTC;

/* Tabela completa de um sensor. Os pontos ficam em ordem CRESCENTE de contagem
 * (ou seja, da temperatura mais alta para a mais baixa). */
typedef struct {
    const PontoNTC *pontos;
    uint8_t         n;              /* quantidade de pontos                        */
    uint16_t        limite_curto;   /* contagem <= isto: sensor em curto           */
    uint16_t        limite_aberto;  /* contagem >= isto: sensor desconectado       */
} TabelaNTC;

/* Converte uma contagem do ADC em temperatura (°C x 10) usando a tabela dada. */
int16_t  NTC_Converter(const TabelaNTC *tabela, uint16_t contagem);

/* Aplica a conversão configurada para uma entrada (TipoConversao em config.h) e
 * devolve os 16 bits que vão para o CAN:
 *   CONV_NENHUMA     -> a própria contagem (0..4095)
 *   CONV_NTC_MTE4053 -> temperatura °C x 10 (int16, reinterpretado como uint16) */
uint16_t Conversao_Aplicar(uint8_t tipo, uint16_t contagem);

#endif /* NTC_H */
