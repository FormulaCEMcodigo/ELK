/**
  ******************************************************************************
  * @file    amostragem.h
  * @brief   Taxa de amostragem REAL da placa, lida dos registradores no boot.
  ******************************************************************************
  *
  * POR QUE ISTO EXISTE
  * -------------------
  * A taxa de amostragem é definida no CubeMX (.ioc), no estouro do TIM3:
  *     taxa = clock_do_timer / ((Prescaler + 1) * (Period + 1))
  * Hoje: 72 MHz / (72 * 833) = ~1200 Hz por canal (cada estouro dispara uma
  * varredura dos 10 canais do ADC).
  *
  * QUANTAS AMOSTRAS POR BLOCO
  * --------------------------
  * O CAN pode mandar no máximo 100 mensagens/s (limite de outro dispositivo da
  * rede), então não adianta processar blocos mais curtos que 10 ms. O que uma taxa
  * maior traz é MAIS AMOSTRAS dentro de cada intervalo de 10 ms (mais oversampling):
  *     amostras por bloco N = taxa x 10 ms        (1200 Hz -> 12; 4800 Hz -> 48)
  * O buffer do DMA é declarado para o MAIOR caso (AMOSTRAS_MAX_BLOCO) e o DMA é
  * iniciado com o tamanho certo para a taxa medida (2 metades de N x 10 canais).
  * Médias, Kalman e detecção de pulsos recebem N. Nada disso precisa ser editado
  * quando o timer muda.
  *
  * Antes da v2.2, várias partes do firmware supunham essa taxa sem dizer:
  * o CAN era enviado "a cada bloco", o slew limitava "por bloco" etc. Se alguém
  * mudasse o timer, tudo mudava junto. Agora o firmware MEDE a taxa no boot (lendo
  * os registradores do TIM3 e do RCC) e todo o resto é calculado em segundos a
  * partir dela. Resultado: para mudar a amostragem basta mexer no .ioc
  * (Prescaler/Period do TIM3) e regenerar o código; nada mais precisa ser editado.
  *
  * LIMITE DO ADC
  * -------------
  * Cada varredura converte os 10 canais em sequência. Cada canal leva
  * (tempo de amostragem + 12,5) ciclos do clock do ADC. Com 239,5 ciclos e ADC a
  * 12 MHz: 10 x 252 / 12 MHz = 210 us -> no máximo ~4760 varreduras por segundo.
  * Se o timer disparar mais rápido que isso, o ADC simplesmente perde disparos.
  * Amostragem_TaxaMaximaHz() calcula esse limite a partir dos registradores reais
  * (sequência e tempos de amostragem configurados no .ioc); o app avisa se a taxa
  * configurada passar dele. Para ir além, reduza o "Sampling Time" no .ioc.
  ******************************************************************************
  */

#ifndef AMOSTRAGEM_H
#define AMOSTRAGEM_H

#include "main.h"

#define NUM_CANAIS_ADC       10u      /* canais na sequência do ADC (Inputs 1..10)          */
#define BLOCO_ALVO_S         0.010f   /* duração desejada de um bloco = intervalo mínimo CAN */
#define AMOSTRAS_MIN_BLOCO   4u       /* abaixo disso a média/truncada perdem o sentido     */
#define AMOSTRAS_MAX_BLOCO   64u      /* define o tamanho do buffer do DMA: 64 x 10 x 2 =
                                         1280 amostras = 2,5 KB de RAM. Cobre até 6,4 kHz,
                                         acima do limite do ADC com 239,5 ciclos (~4,76 kHz).
                                         Se a taxa passar de 6,4 kHz, o bloco fica com 64
                                         amostras e dura menos que 10 ms.                   */

/* [v2.3] Reprograma o TIM3 para `taxa_hz` amostras/s por canal (escolhida no app e
 * guardada na config) e depois mede, como Amostragem_Medir. Se a taxa pedida passar
 * de 90 % do limite do ADC, usa 90 % do limite. Chamar no boot, ANTES de ligar o
 * ADC/DMA e o timer. taxa_hz = 0 não muda nada (fica o valor do .ioc). */
void  Amostragem_DefinirTaxa(TIM_TypeDef *timer, const ADC_TypeDef *adc, uint16_t taxa_hz);

/* Lê TIM3, RCC e ADC e calcula as taxas. Chamar UMA vez no boot, depois de
 * MX_TIM3_Init() e MX_ADC1_Init() (os registradores já precisam estar configurados). */
void  Amostragem_Medir(const TIM_TypeDef *timer, const ADC_TypeDef *adc);

float Amostragem_TaxaHz(void);        /* varreduras por segundo = amostras/s de cada canal */
float Amostragem_TaxaMaximaHz(void);  /* limite do ADC com a sequência configurada         */
float Amostragem_DtBloco(void);       /* duração real de um bloco (N / taxa), em segundos  */
uint16_t Amostragem_AmostrasPorBloco(void);  /* N: amostras de cada canal por bloco (4..64)   */

/* --------------------------------------------------------------------------
 * CARGA DE PROCESSAMENTO
 * Cada bloco precisa ser processado (no callback do ADC) antes de o DMA terminar
 * de encher a outra metade do buffer, ou seja, em menos de um bloco (~10 ms).
 * Estas funções cronometram o processamento com o contador de ciclos do Cortex-M3
 * (DWT->CYCCNT, conta cada ciclo de clock: 72 milhões por segundo) e calculam que
 * fração do tempo do bloco foi usada, em milésimos (permil): 150 = 15,0 %.
 * O app mostra a média e o pico do último segundo; passar de ~70 % significa que
 * a taxa ou os filtros estão pesados demais para a CPU.
 * -------------------------------------------------------------------------- */
void     Carga_Iniciar(void);        /* liga o contador; chamar depois de Amostragem_Medir() */
void     Carga_MarcarInicio(void);   /* início do processamento de um bloco                  */
void     Carga_MarcarFim(void);      /* fim do processamento: atualiza média e pico          */
uint16_t Carga_MediaPermil(void);    /* média móvel (~20 blocos)                              */
uint16_t Carga_PicoPermil(void);     /* maior valor no último ~1 s                            */

#endif /* AMOSTRAGEM_H */
