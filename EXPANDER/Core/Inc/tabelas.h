/**
  ******************************************************************************
  * @file    tabelas.h
  * @brief   Tabelas de conversão personalizadas (criadas pelo app, guardadas na
  *          flash) e área de troca app <-> firmware (v2.3).
  ******************************************************************************
  *
  * PARA QUE SERVE
  * --------------
  * A tabela do MTE-4053 é fixa no código (tabela_ntc_mte4053.h). Para usar outro
  * sensor sem recompilar, o app deixa o usuário criar tabelas próprias: ele digita
  * os pontos (temperatura, resistência), o app calcula a contagem do ADC que a
  * placa lê em cada ponto (mesma conta de tools/gerar_tabela_ntc.py) e manda a
  * tabela pronta. O firmware só valida, grava e usa, com a MESMA interpolação da
  * tabela fixa (NTC_Converter em ntc.c).
  *
  * ONDE FICAM
  * ----------
  *   Flash 0x0800DC00 .. 0x0800FBFF: 8 páginas de 1 KB, UMA tabela por página
  *   (slot 0 = 0x0800DC00, slot 1 = 0x0800E000, ...). Uma por página porque a
  *   flash só apaga página inteira: gravar/apagar uma tabela nunca afeta outra.
  *   Página apagada (0xFF...) = slot vazio.
  *
  * COMO O APP GRAVA (sem parar a placa)
  * ------------------------------------
  *   1. App escreve slot + TabelaFlash completa (com CRC) na área de troca (RAM,
  *      0x20004700 + 64).
  *   2. App escreve CMD_GRAVAR_TABELA (ou CMD_APAGAR_TABELA) em AreaAoVivo.comando.
  *   3. Firmware copia para a RAM normal, valida tudo, grava a página, confere e
  *      recarrega a lista de tabelas. Resultado em AreaAoVivo.resultado.
  * Para LER as tabelas o app não precisa de comando: a flash é mapeada em memória
  * e o ST-Link lê direto de 0x0800DC00.
  *
  * USO NAS ENTRADAS
  * ----------------
  * conversao[i] = CONV_TABELA_BASE + slot (16..23). Se o slot estiver vazio ou
  * inválido, a entrada envia NTC_ABERTO (32767), como um sensor desconectado.
  * A config NÃO é recusada por apontar para um slot vazio: senão, apagar uma
  * tabela invalidaria a config inteira no próximo boot. O app impede apagar uma
  * tabela que alguma entrada usa.
  ******************************************************************************
  */

#ifndef TABELAS_H
#define TABELAS_H

#include <stdint.h>
#include <stddef.h>
#include "config.h"
#include "ntc.h"

/* ==========================================================================
 * ENDEREÇOS FIXOS (precisam bater com STM32F103C8TX_FLASH.ld e com o app)
 * ========================================================================== */
#define TABELAS_FLASH_ENDERECO   0x0800DC00u
#define TABELA_TAMANHO           1024u          /* uma página por tabela */
#define TROCA_RAM_ENDERECO       0x20004700u
#define TROCA_RAM_TAMANHO        2048u

#define TABELA_MAGIC             0x42415453u    /* bytes na memória: 'S','T','A','B' */
#define TABELA_VERSAO            1u
#define TABELA_MAX_PONTOS        64u
#define TABELA_NOME_MAX          24u            /* inclui o 0 final */

/* ==========================================================================
 * TABELA NA FLASH (1024 bytes, little-endian)
 * ========================================================================== */
typedef struct {
    uint32_t magic;                              /*    0  TABELA_MAGIC                  */
    uint16_t versao;                             /*    4  TABELA_VERSAO                 */
    uint16_t tamanho;                            /*    6  1024                          */
    uint8_t  n_pontos;                           /*    8  2..64                         */
    uint8_t  reservado0[3];                      /*    9  0                             */
    char     nome[TABELA_NOME_MAX];              /*   12  texto ASCII, terminado em 0   */
    uint16_t limite_curto;                       /*   36  contagem <= -> NTC_CURTO      */
    uint16_t limite_aberto;                      /*   38  contagem >= -> NTC_ABERTO     */
    PontoNTC pontos[TABELA_MAX_PONTOS];          /*   40  (contagem, °C x 10), contagem
                                                          ESTRITAMENTE crescente; só os
                                                          n_pontos primeiros valem      */
    uint32_t resistencia_dohm[TABELA_MAX_PONTOS];/*  296  resistência original de cada
                                                          ponto, em décimos de ohm. O
                                                          firmware não usa: serve para
                                                          o app reabrir e editar        */
    uint8_t  reservado1[468];                    /*  552  0 (espaço para o futuro)       */
    uint32_t crc32;                              /* 1020  CRC32 IEEE dos bytes 0..1019 */
} TabelaFlash;

_Static_assert(sizeof(TabelaFlash) == TABELA_TAMANHO, "TabelaFlash deve ocupar 1 página");
_Static_assert(offsetof(TabelaFlash, pontos) == 40, "layout TabelaFlash mudou");
_Static_assert(offsetof(TabelaFlash, resistencia_dohm) == 296, "layout TabelaFlash mudou");
_Static_assert(offsetof(TabelaFlash, crc32) == 1020, "layout TabelaFlash mudou");

/* ==========================================================================
 * ÁREA DE TROCA (RAM 0x20004700, 2 KB)
 * ========================================================================== */
#define ESPELHO_MAGIC            0x4E414353u    /* 'S','C','A','N' */

typedef struct {
    /* --- Espelho dos quadros CAN (firmware escreve; app lê) ------- offset --- */
    uint32_t espelho_magic;                      /*    0  ESPELHO_MAGIC                 */
    uint32_t envios;                             /*    4  +1 a cada rodada de envio     */
    uint16_t can_id[NUM_QUADROS_CAN];            /*    8  ID de cada quadro              */
    uint8_t  ativo[NUM_QUADROS_CAN];             /*   14  1 = quadro habilitado          */
    uint8_t  aceito[NUM_QUADROS_CAN];            /*   17  1 = controlador CAN aceitou   */
    uint8_t  reservado0[2];                      /*   20                                */
    uint8_t  dados[NUM_QUADROS_CAN][8];          /*   22  os 8 bytes de cada quadro, na
                                                          ordem em que vão no barramento */
    uint8_t  reservado1[18];                     /*   46                                */

    /* --- Pedido de gravação/apagamento (app escreve) --------------------- */
    uint8_t  slot;                               /*   64  0..7                          */
    uint8_t  reservado2[3];                      /*   65                                */
    TabelaFlash tabela;                          /*   68  tabela a gravar               */
} AreaTroca;                                     /* 1092 bytes (cabe nos 2 KB)          */

_Static_assert(offsetof(AreaTroca, dados) == 22, "layout AreaTroca mudou");
_Static_assert(offsetof(AreaTroca, slot) == 64, "layout AreaTroca mudou");
_Static_assert(offsetof(AreaTroca, tabela) == 68, "layout AreaTroca mudou");
_Static_assert(sizeof(AreaTroca) <= TROCA_RAM_TAMANHO, "área de troca maior que 2 KB");

extern volatile AreaTroca g_troca;

/* ==========================================================================
 * FUNÇÕES
 * ========================================================================== */

/* Confere magic, versão, tamanho, CRC, n_pontos, ordem das contagens, limites e nome. */
uint8_t  Tabela_Validar(const TabelaFlash *t);

/* Lê as 8 páginas e monta a lista de tabelas válidas. Chamar no boot (e o firmware
 * chama de novo sozinho depois de gravar/apagar). Também inicializa o espelho CAN. */
void     Tabelas_Carregar(void);

/* Tabela pronta para NTC_Converter, ou NULL se o slot estiver vazio/inválido. */
const TabelaNTC *Tabelas_Obter(uint8_t slot);

/* Comandos do app (chamados por Config_ProcessarComandos, no loop principal). */
ResultadoComando Tabelas_GravarDaTroca(void);
ResultadoComando Tabelas_ApagarDaTroca(void);

/* Registra no espelho o quadro q que acabou de ser montado (EnviarQuadrosCAN). */
void     Espelho_RegistrarQuadro(uint8_t q, uint16_t id, uint8_t ativo, uint8_t aceito, const uint8_t dados[8]);
void     Espelho_FimDaRodada(void);

#endif /* TABELAS_H */
