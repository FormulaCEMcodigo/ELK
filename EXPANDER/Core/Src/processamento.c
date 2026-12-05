/**
  ******************************************************************************
  * @file    processamento.c
  * @brief   Kalman adaptativo, slew rate e pulsos (explicação em processamento.h).
  ******************************************************************************
  */

#include "processamento.h"
#include <string.h>

#define NUM_CANAIS  10u

/* --------------------------------------------------------------------------
 * Estados por canal
 * -------------------------------------------------------------------------- */
typedef struct {
    float   x;          /* estimativa atual (contagens)          */
    float   P;          /* variância da estimativa (contagens^2) */
    uint8_t iniciado;
} EstadoKalman;

typedef struct {
    float   y;          /* saída atual (contagens, com fração) */
    uint8_t iniciado;
} EstadoSlew;

typedef struct {
    uint8_t  iniciado;
    uint8_t  nivel;             /* 0 = baixo, 1 = alto                                  */
    uint32_t amostra;           /* contador de amostras deste canal (relógio dos pulsos) */
    uint32_t inicio_janela;     /* amostra em que a janela de medição começou           */
    uint32_t primeira_borda;    /* amostra da primeira borda da janela                  */
    uint32_t ultima_borda;      /* amostra da última borda vista                        */
    uint32_t bordas_janela;     /* quantas bordas desde primeira_borda                  */
    volatile uint16_t freq_dHz; /* última frequência calculada (décimos de Hz)          */
} EstadoPulsos;

static EstadoKalman s_kalman[NUM_CANAIS];
static EstadoSlew   s_slew[NUM_CANAIS];
static EstadoPulsos s_pulsos[NUM_CANAIS];

void Proc_Reiniciar(void)
{
    memset(s_kalman, 0, sizeof(s_kalman));
    memset(s_slew,   0, sizeof(s_slew));
    memset((void *)s_pulsos, 0, sizeof(s_pulsos));
}

/* Converte float em contagem 0..4095 com arredondamento. */
static uint16_t ParaContagem(float v)
{
    if (v <= 0.0f)    return 0;
    if (v >= 4095.0f) return 4095;
    return (uint16_t)(v + 0.5f);
}

/* ==========================================================================
 * MÉDIAS
 * ========================================================================== */
uint16_t Proc_MediaSimples(const uint16_t *a, uint8_t n)
{
    uint32_t soma = 0;                 /* 64 x 4095 cabe folgado em 32 bits */
    for (uint8_t i = 0; i < n; i++) soma += a[i];
    return (uint16_t)(soma / n);       /* divisão inteira: igual às versões anteriores */
}

uint16_t Proc_MediaTruncada(const uint16_t *a, uint8_t n)
{
    /* Cópia local ordenada por inserção (insertion sort). Para N grande ela faz bem
     * menos trocas que o bubble sort usado até a v2.2, e o resultado é o mesmo. */
    uint16_t copia[PROC_MAX_AMOSTRAS];
    if (n > PROC_MAX_AMOSTRAS) n = PROC_MAX_AMOSTRAS;
    for (uint8_t i = 0; i < n; i++) {
        uint16_t v = a[i];
        int j = (int)i - 1;
        while (j >= 0 && copia[j] > v) {
            copia[j + 1] = copia[j];
            j--;
        }
        copia[j + 1] = v;
    }

    /* Descarta n/6 de cada ponta: N = 12 -> 2 e 2 (o comportamento original). */
    uint8_t k = n / 6u;
    uint32_t soma = 0;
    for (uint8_t i = k; i < n - k; i++) soma += copia[i];
    return (uint16_t)(soma / (uint32_t)(n - 2u * k));
}

/* ==========================================================================
 * KALMAN ADAPTATIVO
 * ========================================================================== */
uint16_t Proc_Kalman(uint8_t canal, const uint16_t *a, uint8_t n, uint16_t dinamica, float dt)
{
    EstadoKalman *k = &s_kalman[canal];

    /* Medida do bloco: média das n amostras. */
    float soma = 0.0f;
    for (uint8_t i = 0; i < n; i++) soma += (float)a[i];
    float media = soma / (float)n;

    /* R: ruído da média, estimado pela diferença entre amostras vizinhas (robusto a
     * rampas lentas do próprio sinal). O piso de 1/12 é o ruído de quantização do
     * ADC (1 contagem uniforme -> variância 1/12): sem ele, um sinal perfeitamente
     * parado daria R = 0 e o filtro "congelaria" na leitura. */
    float soma_dif2 = 0.0f;
    for (uint8_t i = 1; i < n; i++) {
        float d = (float)a[i] - (float)a[i - 1];
        soma_dif2 += d * d;
    }
    float var_ruido = soma_dif2 / (2.0f * (float)(n - 1));
    float R = var_ruido / (float)n;
    if (R < (1.0f / 12.0f)) R = 1.0f / 12.0f;

    if (!k->iniciado) {
        /* Primeiro bloco: começa na própria medida, com a incerteza dela. */
        k->x = media;
        k->P = R;
        k->iniciado = 1;
        return ParaContagem(k->x);
    }

    /* Predição: o valor real pode ter andado; a incerteza cresce com o tempo. */
    float q = (float)dinamica;
    k->P += q * q * dt;

    /* Correção: mistura previsão e medida na proporção das incertezas. */
    float K = k->P / (k->P + R);
    k->x += K * (media - k->x);
    k->P *= (1.0f - K);

    return ParaContagem(k->x);
}

/* ==========================================================================
 * SLEW RATE
 * ========================================================================== */
uint16_t Proc_Slew(uint8_t canal, float media, uint16_t passo_10ms, float dt)
{
    EstadoSlew *s = &s_slew[canal];

    /* Correção em relação às versões anteriores: antes, o valor 0 era usado como
     * "ainda sem valor anterior", o que desligava o limitador sempre que a leitura
     * real fosse 0. Agora há uma flag própria. */
    if (!s->iniciado) {
        s->y = media;
        s->iniciado = 1;
        return ParaContagem(s->y);
    }

    /* Passo permitido neste bloco, proporcional à duração dele: a 1200 Hz um bloco
     * dura exatamente 10 ms, então passo_bloco = passo_10ms (comportamento antigo). */
    float limite = (float)passo_10ms * (dt / 0.010f);
    float delta = media - s->y;
    if (delta >  limite) delta =  limite;
    if (delta < -limite) delta = -limite;
    s->y += delta;
    return ParaContagem(s->y);
}

/* ==========================================================================
 * PULSOS / FREQUÊNCIA
 * ========================================================================== */
void Proc_PulsosBloco(uint8_t canal, const uint16_t *a, uint8_t n, float taxa_hz)
{
    EstadoPulsos *p = &s_pulsos[canal];

    for (uint8_t i = 0; i < n; i++) {
        p->amostra++;
        uint16_t v = a[i];

        if (!p->iniciado) {
            /* Primeira amostra: só descobre em que nível o sinal está (não conta). */
            p->nivel = (v >= PULSO_LIMIAR_SUBIDA) ? 1u : 0u;
            p->inicio_janela = p->amostra;
            p->iniciado = 1;
            continue;
        }

        if (p->nivel == 0u && v >= PULSO_LIMIAR_SUBIDA) {
            /* Borda de subida = um pulso. */
            p->nivel = 1u;
            if (p->bordas_janela == 0u) p->primeira_borda = p->amostra;
            p->ultima_borda = p->amostra;
            p->bordas_janela++;
        } else if (p->nivel == 1u && v <= PULSO_LIMIAR_DESCIDA) {
            p->nivel = 0u;
        }
    }

    /* Fim do bloco: hora de recalcular a frequência? */
    uint32_t janela = (uint32_t)(PULSO_JANELA_S * taxa_hz);
    uint32_t sem_sinal = (uint32_t)(PULSO_SEM_SINAL_S * taxa_hz);

    if (p->bordas_janela >= 2u && (p->amostra - p->inicio_janela) >= janela) {
        /* Frequência pelo TEMPO entre a primeira e a última borda da janela:
         *   f = (bordas - 1) / ((ultima - primeira) / taxa)
         * Bem mais preciso do que contar pulsos inteiros numa janela curta. */
        float periodos = (float)(p->bordas_janela - 1u);
        float segundos = (float)(p->ultima_borda - p->primeira_borda) / taxa_hz;
        float f_dHz = (periodos / segundos) * 10.0f + 0.5f;
        p->freq_dHz = (f_dHz > 65535.0f) ? 65535u : (uint16_t)f_dHz;

        /* A próxima janela começa na última borda (sem perder o período entre janelas). */
        p->inicio_janela = p->amostra;
        p->primeira_borda = p->ultima_borda;
        p->bordas_janela = 1u;
    } else if ((p->amostra - p->ultima_borda) >= sem_sinal) {
        /* Muito tempo sem pulso: sinal parado (roda parada, fio solto...). */
        p->freq_dHz = 0u;
        p->bordas_janela = 0u;
        p->inicio_janela = p->amostra;
    }
}

uint16_t Proc_FrequenciaDecimosHz(uint8_t canal)
{
    return s_pulsos[canal].freq_dHz;
}
