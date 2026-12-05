/**
  ******************************************************************************
  * @file    tabelas.c
  * @brief   Tabelas personalizadas na flash + área de troca (ver tabelas.h).
  ******************************************************************************
  */

#include "main.h"
#include "tabelas.h"
#include <string.h>

/* Área de troca em endereço fixo (região TROCA do .ld, NOLOAD). */
volatile AreaTroca g_troca __attribute__((section(".troca")));

/* Tabelas válidas encontradas na flash, prontas para NTC_Converter. Os pontos
 * continuam na flash (o ponteiro aponta para lá): nada é copiado para a RAM. */
static TabelaNTC s_tabelas[NUM_TABELAS];
static uint8_t   s_valida[NUM_TABELAS];

/* Buffer para copiar o pedido do app antes de validar/gravar. Fica na RAM estática
 * (e não na pilha) porque tem 1 KB e a pilha inteira tem 1 KB. */
static TabelaFlash s_buffer;

#define TABELA_FLASH(slot) ((const TabelaFlash *)(TABELAS_FLASH_ENDERECO + (uint32_t)(slot) * TABELA_TAMANHO))
#define TABELA_BYTES_CRC   ((uint32_t)offsetof(TabelaFlash, crc32))

/* ==========================================================================
 * VALIDAÇÃO
 * Tudo que vem do app ou da flash é conferido antes de ser usado: uma tabela
 * errada não pode fazer a interpolação ler fora do vetor nem dividir por zero.
 * ========================================================================== */
uint8_t Tabela_Validar(const TabelaFlash *t)
{
    if (t->magic   != TABELA_MAGIC)              return 0;
    if (t->versao  != TABELA_VERSAO)             return 0;
    if (t->tamanho != (uint16_t)TABELA_TAMANHO)  return 0;
    if (Config_CRC32((const uint8_t *)t, TABELA_BYTES_CRC) != t->crc32) return 0;

    if (t->n_pontos < 2u || t->n_pontos > TABELA_MAX_PONTOS) return 0;

    /* Contagens estritamente crescentes: garante divisor (c[i+1] - c[i]) > 0 na
     * interpolação e que a busca do trecho termina. */
    for (uint8_t i = 0; i + 1u < t->n_pontos; i++) {
        if (t->pontos[i + 1u].contagem <= t->pontos[i].contagem) return 0;
    }
    if (t->pontos[t->n_pontos - 1u].contagem > 4095u) return 0;

    /* Limites de falha fora da faixa da tabela. */
    if (t->limite_curto  >= t->pontos[0].contagem)               return 0;
    if (t->limite_aberto <= t->pontos[t->n_pontos - 1u].contagem) return 0;

    /* Nome precisa terminar dentro do campo. */
    if (memchr(t->nome, 0, TABELA_NOME_MAX) == NULL) return 0;
    return 1;
}

/* ==========================================================================
 * CARGA
 * ========================================================================== */
void Tabelas_Carregar(void)
{
    /* A área de troca é NOLOAD (o startup não zera): no PRIMEIRO carregamento após o
     * boot, zera o espelho da CAN para o app não ler lixo. */
    static uint8_t primeira_vez = 1;
    if (primeira_vez) {
        volatile uint8_t *p = (volatile uint8_t *)&g_troca;
        for (uint32_t i = 0; i < offsetof(AreaTroca, slot); i++) p[i] = 0;
        primeira_vez = 0;
    }

    for (uint8_t s = 0; s < NUM_TABELAS; s++) {
        const TabelaFlash *t = TABELA_FLASH(s);
        s_valida[s] = Tabela_Validar(t);
        if (s_valida[s]) {
            s_tabelas[s].pontos        = t->pontos;
            s_tabelas[s].n             = t->n_pontos;
            s_tabelas[s].limite_curto  = t->limite_curto;
            s_tabelas[s].limite_aberto = t->limite_aberto;
        }
    }
    g_troca.espelho_magic = ESPELHO_MAGIC;
}

const TabelaNTC *Tabelas_Obter(uint8_t slot)
{
    if (slot >= NUM_TABELAS || !s_valida[slot]) return NULL;
    return &s_tabelas[slot];
}

/* ==========================================================================
 * COMANDOS DO APP
 * ========================================================================== */
ResultadoComando Tabelas_GravarDaTroca(void)
{
    uint8_t slot = g_troca.slot;
    if (slot >= NUM_TABELAS) return RES_ERRO_VALIDACAO;

    /* Copia byte a byte (origem volatile) para a RAM normal ANTES de validar: o app
     * não consegue mudar os bytes entre a validação e a gravação. */
    volatile const uint8_t *origem = (volatile const uint8_t *)&g_troca.tabela;
    uint8_t *destino = (uint8_t *)&s_buffer;
    for (uint32_t i = 0; i < sizeof(TabelaFlash); i++) destino[i] = origem[i];

    if (!Tabela_Validar(&s_buffer)) return RES_ERRO_VALIDACAO;

    /* Durante a gravação a tabela antiga deste slot some da flash: marca como
     * inválida antes, para a conversão nunca ler uma página pela metade. */
    s_valida[slot] = 0;
    ResultadoComando r = Flash_GravarPagina(TABELAS_FLASH_ENDERECO + (uint32_t)slot * TABELA_TAMANHO,
                                            &s_buffer, sizeof(TabelaFlash));
    Tabelas_Carregar();
    return r;
}

ResultadoComando Tabelas_ApagarDaTroca(void)
{
    uint8_t slot = g_troca.slot;
    if (slot >= NUM_TABELAS) return RES_ERRO_VALIDACAO;
    s_valida[slot] = 0;
    ResultadoComando r = Flash_ApagarPagina(TABELAS_FLASH_ENDERECO + (uint32_t)slot * TABELA_TAMANHO);
    Tabelas_Carregar();
    return r;
}

/* ==========================================================================
 * ESPELHO DA CAN
 * Cópia dos bytes exatos de cada quadro, feita no momento do envio. O app lê
 * para mostrar a prévia: é o que foi entregue ao controlador CAN, não uma
 * estimativa calculada no PC.
 * ========================================================================== */
void Espelho_RegistrarQuadro(uint8_t q, uint16_t id, uint8_t ativo, uint8_t aceito, const uint8_t dados[8])
{
    if (q >= NUM_QUADROS_CAN) return;
    g_troca.can_id[q] = id;
    g_troca.ativo[q]  = ativo;
    g_troca.aceito[q] = aceito;
    for (uint8_t i = 0; i < 8u; i++) g_troca.dados[q][i] = dados[i];
}

void Espelho_FimDaRodada(void)
{
    g_troca.envios++;
}
