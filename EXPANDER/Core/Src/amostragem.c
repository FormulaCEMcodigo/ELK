/**
  ******************************************************************************
  * @file    amostragem.c
  * @brief   Mede a taxa de amostragem e o limite do ADC (ver amostragem.h).
  ******************************************************************************
  */

#include "amostragem.h"

static float s_taxa_hz = 1200.0f;       /* valores seguros caso Medir() não seja chamada */
static float s_taxa_max_hz = 4760.0f;
static uint16_t s_amostras_bloco = 12u;

/* Ciclos de amostragem de cada código SMPx (manual de referência RM0008, ADC_SMPR). */
static const float CICLOS_AMOSTRAGEM[8] = { 1.5f, 7.5f, 13.5f, 28.5f, 41.5f, 55.5f, 71.5f, 239.5f };

/* Canal configurado numa posição (rank 1..16) da sequência regular do ADC. */
static uint32_t CanalNoRank(const ADC_TypeDef *adc, uint32_t rank)
{
    /* SQR3 guarda os ranks 1-6, SQR2 os ranks 7-12, SQR1 os ranks 13-16 (5 bits cada). */
    if (rank <= 6)  return (adc->SQR3 >> (5u * (rank - 1u)))  & 0x1Fu;
    if (rank <= 12) return (adc->SQR2 >> (5u * (rank - 7u)))  & 0x1Fu;
    return                 (adc->SQR1 >> (5u * (rank - 13u))) & 0x1Fu;
}

void Amostragem_Medir(const TIM_TypeDef *timer, const ADC_TypeDef *adc)
{
    /* --- 1) Clock do TIM3 ------------------------------------------------
     * O TIM3 fica no barramento APB1. Regra do STM32F1: se o prescaler do APB1 for
     * 1, o timer recebe PCLK1; se for maior que 1, recebe PCLK1 x 2. (Hoje: APB1 =
     * 36 MHz com divisor 2, então o timer roda a 72 MHz.) */
    uint32_t pclk1 = HAL_RCC_GetPCLK1Freq();
    uint32_t clk_timer = ((RCC->CFGR & RCC_CFGR_PPRE1) == RCC_CFGR_PPRE1_DIV1) ? pclk1 : 2u * pclk1;

    /* --- 2) Taxa de disparo = estouros do timer por segundo --------------
     * Lido dos registradores (PSC/ARR) e não de constantes: vale o que o .ioc
     * configurou de fato. */
    s_taxa_hz = (float)clk_timer / (((float)timer->PSC + 1.0f) * ((float)timer->ARR + 1.0f));

    /* --- 3) Limite do ADC -------------------------------------------------
     * Soma, para cada canal da sequência, o tempo de amostragem configurado mais os
     * 12,5 ciclos fixos de conversão. */
    uint32_t n_conversoes = ((adc->SQR1 >> 20) & 0x0Fu) + 1u;   /* campo L = número de ranks - 1 */
    float ciclos_total = 0.0f;
    for (uint32_t rank = 1; rank <= n_conversoes; rank++) {
        uint32_t canal = CanalNoRank(adc, rank);
        uint32_t codigo = (canal < 10u) ? (adc->SMPR2 >> (3u * canal)) & 0x7u
                                        : (adc->SMPR1 >> (3u * (canal - 10u))) & 0x7u;
        ciclos_total += CICLOS_AMOSTRAGEM[codigo] + 12.5f;
    }
    uint32_t clk_adc = HAL_RCCEx_GetPeriphCLKFreq(RCC_PERIPHCLK_ADC);
    if (ciclos_total > 0.0f) {
        s_taxa_max_hz = (float)clk_adc / ciclos_total;
    }

    /* --- 4) Amostras por bloco --------------------------------------------
     * Quantas amostras cabem em ~10 ms (o intervalo mínimo do CAN). A taxa usada é a
     * MENOR entre a do timer e a do ADC: se o timer for rápido demais, o ADC perde
     * disparos e entrega no ritmo dele. */
    float taxa_efetiva = (s_taxa_hz < s_taxa_max_hz) ? s_taxa_hz : s_taxa_max_hz;
    uint32_t n = (uint32_t)(taxa_efetiva * BLOCO_ALVO_S + 0.5f);
    if (n < AMOSTRAS_MIN_BLOCO) n = AMOSTRAS_MIN_BLOCO;
    if (n > AMOSTRAS_MAX_BLOCO) n = AMOSTRAS_MAX_BLOCO;
    s_amostras_bloco = (uint16_t)n;
}

void Amostragem_DefinirTaxa(TIM_TypeDef *timer, const ADC_TypeDef *adc, uint16_t taxa_hz)
{
    /* Primeiro mede como está (descobre o clock do timer e o limite do ADC). */
    Amostragem_Medir(timer, adc);
    if (taxa_hz == 0u) return;

    float alvo = (float)taxa_hz;
    if (alvo > 0.9f * s_taxa_max_hz) alvo = 0.9f * s_taxa_max_hz;

    /* Prescaler para o timer contar a 1 MHz (72 MHz / 72): com isso o período em
     * contagens é 1.000.000 / taxa, sempre dentro dos 16 bits do ARR para 100..6000 Hz,
     * e a resolução é de 1 us. */
    uint32_t pclk1 = HAL_RCC_GetPCLK1Freq();
    uint32_t clk_timer = ((RCC->CFGR & RCC_CFGR_PPRE1) == RCC_CFGR_PPRE1_DIV1) ? pclk1 : 2u * pclk1;
    uint32_t psc = clk_timer / 1000000u;
    if (psc == 0u) psc = 1u;
    uint32_t arr = (uint32_t)((float)(clk_timer / psc) / alvo + 0.5f);
    if (arr < 2u) arr = 2u;
    if (arr > 65536u) arr = 65536u;

    timer->PSC = psc - 1u;
    timer->ARR = arr - 1u;
    timer->EGR = TIM_EGR_UG;      /* carrega PSC/ARR agora (senão só no próximo estouro) */

    /* Mede de novo: N, dt e tudo mais passam a refletir a taxa nova. */
    Amostragem_Medir(timer, adc);
}

float Amostragem_TaxaHz(void)       { return s_taxa_hz; }

/* ==========================================================================
 * CARGA DE PROCESSAMENTO (DWT)
 * ========================================================================== */
static uint32_t s_ciclos_por_bloco = 720000u;  /* tempo disponível: 10 ms a 72 MHz */
static uint32_t s_inicio;
static uint32_t s_media_x16;                    /* média em permil x 16 (inteiro, sem float na interrupção) */
static uint16_t s_pico, s_pico_janela, s_blocos_janela;

void Carga_Iniciar(void)
{
    /* O DWT faz parte do bloco de debug do Cortex-M3. TRCENA liga esse bloco (funciona
     * com ou sem o ST-Link conectado) e CYCCNTENA põe o contador de ciclos para andar. */
    CoreDebug->DEMCR |= CoreDebug_DEMCR_TRCENA_Msk;
    DWT->CYCCNT = 0;
    DWT->CTRL |= DWT_CTRL_CYCCNTENA_Msk;

    /* Ciclos disponíveis por bloco = duração do bloco x clock da CPU. */
    float ciclos = Amostragem_DtBloco() * (float)SystemCoreClock;
    s_ciclos_por_bloco = (ciclos > 1.0f) ? (uint32_t)ciclos : 1u;
}

void Carga_MarcarInicio(void)
{
    s_inicio = DWT->CYCCNT;
}

void Carga_MarcarFim(void)
{
    uint32_t ciclos = DWT->CYCCNT - s_inicio;      /* sem sinal: correto mesmo na virada do contador */
    /* 64 bits só por segurança contra estouro na multiplicação. */
    uint32_t permil = (uint32_t)(((uint64_t)ciclos * 1000u) / s_ciclos_por_bloco);
    if (permil > 65535u) permil = 65535u;

    /* Média móvel exponencial com peso 1/16 (~20 blocos), toda em inteiros. A diferença
     * é calculada COM sinal: quando a carga cai ela é negativa (em unsigned daria a volta). */
    int32_t diferenca = (int32_t)(permil * 16u) - (int32_t)s_media_x16;
    s_media_x16 = (uint32_t)((int32_t)s_media_x16 + diferenca / 16);

    /* Pico: o maior valor de cada janela de 100 blocos (~1 s). */
    if (permil > s_pico_janela) s_pico_janela = (uint16_t)permil;
    if (++s_blocos_janela >= 100u) {
        s_pico = s_pico_janela;
        s_pico_janela = 0;
        s_blocos_janela = 0;
    }
}

uint16_t Carga_MediaPermil(void) { return (uint16_t)(s_media_x16 / 16u); }
uint16_t Carga_PicoPermil(void)  { return (s_pico > s_pico_janela) ? s_pico : s_pico_janela; }
float Amostragem_TaxaMaximaHz(void) { return s_taxa_max_hz; }
float Amostragem_DtBloco(void)      { return (float)s_amostras_bloco / s_taxa_hz; }
uint16_t Amostragem_AmostrasPorBloco(void) { return s_amostras_bloco; }
