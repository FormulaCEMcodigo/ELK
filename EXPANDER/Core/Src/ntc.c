/**
  ******************************************************************************
  * @file    ntc.c
  * @brief   Conversão contagem do ADC -> temperatura (ver explicação em ntc.h).
  ******************************************************************************
  */

#include "ntc.h"
#include "config.h"
#include "tabelas.h"     /* v2.3: tabelas personalizadas gravadas pelo app */
#include "tabela_ntc_mte4053.h"   /* GERADO por tools/gerar_tabela_ntc.py: não editar à mão */

/* Tabela do sensor MTE-4053 (os pontos vêm do arquivo gerado acima). */
static const TabelaNTC TABELA_MTE4053 = {
    .pontos        = NTC_MTE4053_PONTOS,
    .n             = (uint8_t)(sizeof(NTC_MTE4053_PONTOS) / sizeof(NTC_MTE4053_PONTOS[0])),
    .limite_curto  = NTC_MTE4053_LIMITE_CURTO,
    .limite_aberto = NTC_MTE4053_LIMITE_ABERTO,
};

int16_t NTC_Converter(const TabelaNTC *t, uint16_t c)
{
    /* 1) Falhas elétricas: fio solto ou curto com o GND. */
    if (c >= t->limite_aberto) return NTC_ABERTO;
    if (c <= t->limite_curto)  return NTC_CURTO;

    /* 2) Fora da faixa da tabela (mas não é falha): limita ao ponto da ponta. */
    const PontoNTC *p = t->pontos;
    if (c <= p[0].contagem)        return p[0].temp_dC;          /* mais quente que a tabela */
    if (c >= p[t->n - 1].contagem) return p[t->n - 1].temp_dC;   /* mais frio que a tabela   */

    /* 3) Acha o trecho [i, i+1] que contém c. Busca linear: a tabela é pequena
     *    (algumas dezenas de pontos) e isto roda só 1000 vezes por segundo. */
    uint8_t i = 0;
    while (c >= p[i + 1].contagem) {
        i++;
    }

    /* 4) Interpolação linear com inteiros:
     *      T = T_i + (c - c_i) * (T_i+1 - T_i) / (c_i+1 - c_i)
     *    int32_t evita estouro na multiplicação. A divisão em C trunca em direção
     *    ao zero; o app (protocolo.py) reproduz exatamente essa regra para mostrar
     *    o mesmo número que a placa envia. */
    int32_t dc = (int32_t)p[i + 1].contagem - (int32_t)p[i].contagem;
    int32_t dt = (int32_t)p[i + 1].temp_dC  - (int32_t)p[i].temp_dC;
    int32_t deslocamento = (int32_t)c - (int32_t)p[i].contagem;
    return (int16_t)(p[i].temp_dC + (deslocamento * dt) / dc);
}

uint16_t Conversao_Aplicar(uint8_t tipo, uint16_t contagem)
{
    switch (tipo) {
        case CONV_NTC_MTE4053:
            /* O cast para uint16_t mantém os bits do int16 (complemento de dois):
             * -125 vira 0xFF83, e o receptor lê de volta como int16. */
            return (uint16_t)NTC_Converter(&TABELA_MTE4053, contagem);

        case CONV_NENHUMA:
            return contagem;

        default:
            /* [v2.3] 16..23 = tabela personalizada do slot 0..7. Slot vazio/inválido
             * envia NTC_ABERTO, como um sensor desconectado. */
            if (CONV_EH_TABELA(tipo)) {
                const TabelaNTC *t = Tabelas_Obter((uint8_t)(tipo - CONV_TABELA_BASE));
                return (uint16_t)(t ? NTC_Converter(t, contagem) : NTC_ABERTO);
            }
            return contagem;
    }
}
