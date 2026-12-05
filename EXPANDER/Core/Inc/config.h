/**
  ******************************************************************************
  * @file    config.h
  * @brief   Configuração do Módulo Expansor gravada na flash + área "ao vivo"
  *          na RAM, as duas acessíveis pelo ST-Link (SWD).
  ******************************************************************************
  *
  * POR QUE ESTE ARQUIVO EXISTE
  * ---------------------------
  * Até a versão 1.x, tudo o que define o comportamento da placa (IDs CAN, filtro
  * de cada entrada, uso do termopar...) estava fixo no main.c. Mudar qualquer
  * coisa exigia abrir o STM32CubeIDE, editar, compilar e gravar.
  *
  * A partir da versão 2.0 esses parâmetros ficam numa estrutura (ConfigModulo)
  * guardada na ÚLTIMA PÁGINA DA FLASH (1 KB em 0x0800FC00). O firmware lê essa
  * página no boot. Um app no PC, conectado pelo ST-Link, consegue ler e gravar
  * essa estrutura sem recompilar nada.
  *
  * Além disso existe uma "área ao vivo" (AreaAoVivo) nos últimos 256 bytes da
  * RAM (0x20004F00). O firmware atualiza ali as leituras dos sensores e alguns
  * contadores. O app lê essa área pelo SWD COM A PLACA RODANDO (o Cortex-M3
  * permite leitura de memória pelo debugger sem parar o processador). A mesma
  * área tem uma "caixa de comandos" que o app usa para pedir ao firmware que
  * grave uma configuração nova.
  *
  * MAPA DE MEMÓRIA (STM32F103C8, 64 KB flash / 20 KB RAM)
  * -----------------------------------------------------
  *   0x08000000 .. 0x0800DBFF  Programa (55 KB)          -> região FLASH   no .ld
  *   0x0800DC00 .. 0x0800FBFF  Tabelas NTC (8 x 1 KB)    -> região TABELAS no .ld
  *   0x0800FC00 .. 0x0800FFFF  Configuração (1 página)   -> região CONFIG  no .ld
  *   0x20000000 .. 0x200046FF  RAM normal + pilha        -> região RAM     no .ld
  *   0x20004700 .. 0x20004EFF  Troca de tabelas (2 KB)   -> região TROCA   no .ld
  *   0x20004F00 .. 0x20004FFF  Área ao vivo (256 bytes)  -> região LIVE    no .ld
  *
  * IMPORTANTE: os endereços e o layout das estruturas abaixo são um CONTRATO
  * com o app do PC. Se algum campo mudar de posição ou tamanho, incremente
  * CONFIG_VERSAO / LIVE_VERSAO, senão o app vai interpretar os bytes errado.
  * Os _Static_assert no fim do arquivo travam a compilação se alguém mexer no
  * layout sem perceber.
  *
  * Todos os campos multibyte estão em LITTLE-ENDIAN (formato nativo do ARM).
  * Atenção: isso é diferente dos dados enviados no CAN, que são big-endian.
  ******************************************************************************
  */

#ifndef CONFIG_H
#define CONFIG_H

#include <stdint.h>
#include <stddef.h>

/* ==========================================================================
 * VERSÃO DO FIRMWARE
 * Formato 0x00MMmmpp (major, minor, patch). O app mostra isso na tela.
 * ========================================================================== */
#define FW_VERSAO               0x00020301u   /* 2.3.1: curva do MTE-4053 corrigida (valores do fabricante) */
/* 2.3.0: tabelas personalizadas, prévia CAN, taxa pelo app */

/* ==========================================================================
 * CONSTANTES GERAIS DA PLACA
 * ========================================================================== */
#define NUM_ENTRADAS            10u   /* Inputs 1..10 (o tipo de cada um depende do módulo) */
#define NUM_QUADROS_CAN         3u    /* Quadros CAN transmitidos por ciclo          */
#define SLOTS_POR_QUADRO        4u    /* 8 bytes / 2 bytes por valor = 4 valores     */

/* ==========================================================================
 * ENDEREÇOS FIXOS (precisam bater com STM32F103C8TX_FLASH.ld)
 * ========================================================================== */
#define CONFIG_FLASH_ENDERECO   0x0800FC00u   /* início da última página de 1 KB    */
#define CONFIG_FLASH_PAGINA     1024u         /* tamanho de página no F103 medium   */
#define LIVE_RAM_ENDERECO       0x20004F00u   /* início dos últimos 256 B de RAM    */
#define LIVE_RAM_TAMANHO        256u

/* ==========================================================================
 * IDENTIFICADORES DE VALIDADE
 * "Número mágico" = valor fixo e improvável. Se a página da flash não começar
 * com ele, ela está apagada (0xFFFFFFFF) ou contém lixo: usamos o padrão.
 * ========================================================================== */
#define CONFIG_MAGIC            0x47464353u   /* bytes na memória: 'S','C','F','G' */
#define CONFIG_VERSAO           2u            /* versão do LAYOUT da ConfigModulo  */
/* v1 (firmware 2.0): sem o campo conversao[]. Uma página v1 gravada na flash continua
 * válida: Config_Carregar() a converte para v2 com conversao[] = 0 (sem conversão). */
#define CONFIG_VERSAO_ANTIGA    1u
#define LIVE_MAGIC              0x45564C53u   /* bytes na memória: 'S','L','V','E' */
#define LIVE_VERSAO             2u            /* versão do LAYOUT da AreaAoVivo    */
/* v1 (fw 2.0/2.1): 244 bytes. v2 (fw 2.2): + taxa de amostragem (offset 50), limite
 * do ADC, amostras por bloco e carga da CPU (offsets 244..251); 252 bytes. Os campos
 * antigos não mudaram de lugar. */

/* ==========================================================================
 * TIPOS DE FILTRO
 * Os valores numéricos são gravados na flash, então NÃO podem ser reordenados.
 * Novos filtros devem ser acrescentados no final da lista.
 * ========================================================================== */
typedef enum {
    FILTRO_MEDIA_SIMPLES  = 0,  /* média das 12 amostras                                   */
    FILTRO_MEDIA_TRUNCADA = 1,  /* descarta 2 menores e 2 maiores, média das 8 centrais    */
    FILTRO_SLEW_RATE      = 2,  /* média + limite de variação (param_filtro = passo a cada 10 ms) */
    FILTRO_KALMAN         = 3,  /* Kalman adaptativo (param_filtro = dinâmica). Ver processamento.h */
    FILTRO_QTD                  /* não é um filtro: só marca quantos existem (validação)   */
} TipoFiltro;

/* ==========================================================================
 * CONVERSÃO APLICADA A CADA ENTRADA (depois do filtro)
 * Também gravada na flash: NÃO reordenar, só acrescentar no final.
 *
 *  CONV_NENHUMA      envia a contagem do ADC filtrada (0..4095), como sempre foi.
 *  CONV_NTC_MTE4053  trata a entrada como NTC com pull-up de 1 kΩ e envia a
 *                    temperatura em °C x 10 (int16 com sinal). Ver ntc.h.
 *  CONV_FREQUENCIA   detecta pulsos (ex.: wheel speed) e envia a frequência em
 *                    décimos de Hz (uint16; 1234 = 123,4 Hz). v2.2
 *                    O filtro não se aplica (a detecção usa as amostras brutas).
 *  Ver processamento.h para os limiares e os limites de frequência.
 * ========================================================================== */
typedef enum {
    CONV_NENHUMA     = 0,
    CONV_NTC_MTE4053 = 1,
    CONV_FREQUENCIA  = 2,
    CONV_QTD               /* não é uma conversão: marca quantas existem (validação) */
} TipoConversao;

/* [v2.3] Tabelas personalizadas (criadas pelo app, guardadas na flash; ver tabelas.h).
 * Os códigos 16..23 de conversao[] significam "usar a tabela do slot 0..7". Ficam
 * separados dos códigos fixos acima para que novas conversões fixas possam continuar
 * sendo acrescentadas (3, 4, ...) sem colidir com as tabelas. */
#define CONV_TABELA_BASE        16u
#define NUM_TABELAS             8u
#define CONV_EH_TABELA(c)       ((c) >= CONV_TABELA_BASE && (c) < CONV_TABELA_BASE + NUM_TABELAS)

/* ==========================================================================
 * FONTES QUE PODEM SER COLOCADAS NOS SLOTS DOS QUADROS CAN
 * Cada quadro CAN tem 4 slots de 2 bytes. Cada slot recebe o código de uma
 * fonte de dados. É isso que permite ao usuário escolher "qual entrada vai em
 * qual posição de qual ID".
 * ========================================================================== */
#define FONTE_ENTRADA_1         0u    /* 0..9 = Input 1..10 (valor filtrado e convertido)  */
#define FONTE_ENTRADA_10        9u
#define FONTE_TERMOPAR          10u   /* valor bruto do MAX6675 (x0,25 °C) ou 666 = erro    */
#define FONTE_VAZIO             0xFFu /* slot não usado: transmite 0x0000                    */

/* ID CAN especial que DESLIGA um quadro (ele deixa de ser transmitido). */
#define CAN_ID_DESABILITADO     0xFFFFu
/* Maior ID padrão (11 bits). */
#define CAN_ID_STD_MAX          0x7FFu

/* ==========================================================================
 * ESTRUTURA DE CONFIGURAÇÃO (gravada na flash em CONFIG_FLASH_ENDERECO)
 *
 * Tamanho total fixo: 96 bytes. (v2: conversao[] ocupou 10 dos 24 bytes reservados;
 * nenhum campo anterior mudou de posição.) Os "reservado" existem por dois motivos:
 *  1) manter cada campo alinhado ao seu tamanho natural (evita padding
 *     invisível colocado pelo compilador);
 *  2) deixar espaço para campos futuros sem mudar a posição do CRC.
 *
 * O CRC32 é o padrão IEEE 802.3 (o mesmo do zlib.crc32 do Python e do
 * binascii.crc32), calculado sobre os bytes 0..91, ou seja, tudo menos o
 * próprio campo crc32.
 * ========================================================================== */
typedef struct {
    /* --- Cabeçalho ------------------------------------------- offset --- */
    uint32_t magic;                              /*  0  CONFIG_MAGIC                  */
    uint16_t versao;                             /*  4  CONFIG_VERSAO                 */
    uint16_t tamanho;                            /*  6  sizeof(ConfigModulo) = 96     */

    /* --- CAN ------------------------------------------------------------ */
    uint16_t can_id_tx[NUM_QUADROS_CAN];         /*  8  ID de cada quadro (0..0x7FF)
                                                        ou CAN_ID_DESABILITADO        */
    uint16_t can_id_rx;                          /* 14  ID aceito pelo filtro de RX   */
    uint16_t can_bitrate_kbps;                   /* 16  125, 250, 500 ou 1000         */
    uint16_t periodo_envio_ms;                   /* 18  0 = padrão (10 ms = 100/s);
                                                        senão 10..10000 ms. Abaixo de
                                                        10 ms é recusado: a rede aceita
                                                        no máximo 100 mensagens/s     */

    /* --- Termopar ------------------------------------------------------- */
    uint8_t  usar_termopar;                      /* 20  1 = lê o MAX6675; 0 = não lê  */
    uint8_t  reservado0[3];                      /* 21  manter em 0                   */

    /* --- Filtros por entrada -------------------------------------------- */
    uint8_t  filtro[NUM_ENTRADAS];               /* 24  TipoFiltro de cada Input      */
    uint8_t  reservado1[2];                      /* 34  manter em 0                   */
    uint16_t param_filtro[NUM_ENTRADAS];         /* 36  parâmetro do filtro (1..4095):
                                                        SLEW:   passo máx. em contagens
                                                                a cada 10 ms
                                                        KALMAN: dinâmica do sinal
                                                        (antes da v2.2: "slew_passo";
                                                        mesmo lugar, mesmo valor)      */

    /* --- Mapa dos quadros CAN ------------------------------------------- */
    uint8_t  mapa[NUM_QUADROS_CAN][SLOTS_POR_QUADRO]; /* 56  código FONTE_* por slot  */

    /* --- Conversão por entrada (v2) ------------------------------------- */
    uint8_t  conversao[NUM_ENTRADAS];            /* 68  TipoConversao de cada Input   */

    /* --- Amostragem (v2.3) ---------------------------------------------- */
    uint16_t taxa_amostragem_hz;                 /* 78  0 = usar o TIM3 do .ioc; senão
                                                        100..6000 amostras/s por canal
                                                        (o firmware reprograma o TIM3
                                                        no boot; ver amostragem.h)     */

    /* --- Espaço livre para versões futuras ------------------------------ */
    uint8_t  reservado2[12];                     /* 80  manter em 0                   */

    /* --- Integridade ---------------------------------------------------- */
    uint32_t crc32;                              /* 92  CRC32 dos bytes 0..91         */
} ConfigModulo;                                  /* total: 96 bytes                   */

/* ==========================================================================
 * DE ONDE VEIO A CONFIGURAÇÃO EM USO (campo AreaAoVivo.config_origem)
 * ========================================================================== */
typedef enum {
    ORIGEM_PADRAO_FLASH_VAZIA = 0,  /* página apagada: nunca foi configurada          */
    ORIGEM_FLASH              = 1,  /* configuração da flash válida e em uso          */
    ORIGEM_PADRAO_FLASH_RUIM  = 2,  /* havia algo na flash, mas falhou na validação   */
} OrigemConfig;

/* ==========================================================================
 * STATUS DO TERMOPAR (campo AreaAoVivo.termopar_status)
 * ========================================================================== */
typedef enum {
    TERMOPAR_OK           = 0,  /* leitura válida                                   */
    TERMOPAR_ABERTO       = 1,  /* MAX6675 indicou termopar desconectado (bit D2)   */
    TERMOPAR_DESABILITADO = 2,  /* usar_termopar = 0                                 */
    TERMOPAR_ERRO_SPI     = 3,  /* HAL_SPI_Receive não retornou HAL_OK               */
} StatusTermopar;

/* ==========================================================================
 * CAIXA DE COMANDOS (AreaAoVivo.comando / AreaAoVivo.resultado)
 *
 * Fluxo para o app gravar uma configuração nova SEM parar o processador:
 *   1. App escreve a ConfigModulo completa (com CRC correto) em cfg_pendente.
 *   2. App escreve CMD_SALVAR_CONFIG em "comando" (SEMPRE por último).
 *   3. Firmware, no loop principal, valida cfg_pendente.
 *        - inválida: resultado = RES_ERRO_VALIDACAO, comando volta a 0.
 *        - válida:   grava na flash, confere, resultado = RES_OK e reinicia.
 *   4. Após o reset, o app lê cfg_ativa / config_origem para confirmar.
 * ========================================================================== */
typedef enum {
    CMD_NENHUM          = 0,
    CMD_SALVAR_CONFIG   = 1,  /* valida cfg_pendente, grava na flash e reinicia    */
    CMD_RESTAURAR_PADRAO = 2, /* apaga a página de config e reinicia (volta ao padrão) */
    CMD_REINICIAR       = 3,  /* só reinicia a placa                               */
    CMD_GRAVAR_TABELA   = 4,  /* v2.3: grava a tabela deixada na área de troca     */
    CMD_APAGAR_TABELA   = 5,  /* v2.3: apaga o slot indicado na área de troca      */
} ComandoApp;

typedef enum {
    RES_OCIOSO          = 0,  /* nenhum comando processado desde o boot            */
    RES_OK              = 1,
    RES_ERRO_VALIDACAO  = 2,  /* CRC, magic, versão ou algum campo fora da faixa   */
    RES_ERRO_FLASH      = 3,  /* falha ao apagar/gravar/verificar a flash          */
    RES_CMD_DESCONHECIDO = 4,
} ResultadoComando;

/* ==========================================================================
 * ÁREA AO VIVO (RAM em LIVE_RAM_ENDERECO, 256 bytes reservados)
 *
 * Escrita pelo firmware o tempo todo; lida pelo app pelo SWD.
 * O app só pode ESCREVER em: comando e cfg_pendente.
 * "volatile" porque o debugger pode alterar comando/cfg_pendente por fora,
 * sem o compilador saber.
 * ========================================================================== */
typedef struct {
    /* --- Cabeçalho ------------------------------------------- offset --- */
    uint32_t magic;                              /*   0  LIVE_MAGIC                    */
    uint16_t versao;                             /*   4  LIVE_VERSAO                   */
    uint16_t tamanho;                            /*   6  sizeof(AreaAoVivo) = 252      */
    uint32_t versao_firmware;                    /*   8  FW_VERSAO                     */

    /* --- Leituras ------------------------------------------------------- */
    uint32_t contador_blocos;                    /*  12  +1 a cada bloco filtrado.
                                                         Se não muda, o ADC parou.    */
    uint16_t sensores[NUM_ENTRADAS];             /*  16  ADC filtrado (0..4095), em
                                                         contagens mesmo com conversão NTC
                                                         (o app converte para exibir).
                                                         EXCEÇÃO: entradas de pulso
                                                         (CONV_FREQUENCIA) trazem a
                                                         frequência em décimos de Hz   */
    int16_t  termopar_bruto;                     /*  36  igual ao enviado no CAN       */
    uint8_t  termopar_status;                    /*  38  StatusTermopar                */
    uint8_t  config_origem;                      /*  39  OrigemConfig                  */

    /* --- Diagnóstico do CAN --------------------------------------------- */
    uint32_t can_quadros_enviados;               /*  40  quadros entregues à mailbox   */
    uint32_t can_quadros_descartados;            /*  44  sem mailbox livre / erro HAL  */

    /* --- Caixa de comandos ---------------------------------------------- */
    uint8_t  comando;                            /*  48  ComandoApp (app escreve)      */
    uint8_t  resultado;                          /*  49  ResultadoComando (fw escreve) */
    uint16_t taxa_amostragem_hz;                 /*  50  amostras/s de cada canal,
                                                         medida no boot (v2; era 0)    */

    /* --- Configurações ---------------------------------------------------- */
    ConfigModulo cfg_ativa;                      /*  52  cópia da config EM USO        */
    ConfigModulo cfg_pendente;                   /* 148  app escreve aqui antes do
                                                         CMD_SALVAR_CONFIG             */

    /* --- Amostragem (v2) ------------------------------------------------ */
    uint16_t taxa_maxima_hz;                     /* 244  limite do ADC com a sequência
                                                         e tempos do .ioc               */
    uint16_t amostras_por_bloco;                 /* 246  N: amostras de cada canal em
                                                         cada bloco de ~10 ms           */
    uint16_t carga_media_permil;                 /* 248  tempo de processamento de um
                                                         bloco / duração do bloco, em
                                                         milésimos (150 = 15 %): média  */
    uint16_t carga_pico_permil;                  /* 250  idem, pico do último ~1 s     */
} AreaAoVivo;                                    /* total: 252 bytes (cabe em 256)    */

/* ==========================================================================
 * TRAVAS DE COMPILAÇÃO DO LAYOUT
 * Se alguém mudar a estrutura e esquecer de atualizar o app/documentação,
 * o build falha aqui em vez de gerar uma placa que "fala outra língua".
 * ========================================================================== */
_Static_assert(sizeof(ConfigModulo) == 96,                 "ConfigModulo deve ter 96 bytes");
_Static_assert(offsetof(ConfigModulo, can_id_tx)    == 8,  "layout ConfigModulo mudou");
_Static_assert(offsetof(ConfigModulo, usar_termopar) == 20, "layout ConfigModulo mudou");
_Static_assert(offsetof(ConfigModulo, filtro)       == 24, "layout ConfigModulo mudou");
_Static_assert(offsetof(ConfigModulo, param_filtro) == 36, "layout ConfigModulo mudou");
_Static_assert(offsetof(ConfigModulo, mapa)         == 56, "layout ConfigModulo mudou");
_Static_assert(offsetof(ConfigModulo, conversao)    == 68, "layout ConfigModulo mudou");
_Static_assert(offsetof(ConfigModulo, taxa_amostragem_hz) == 78, "layout ConfigModulo mudou");
_Static_assert(offsetof(ConfigModulo, crc32)        == 92, "layout ConfigModulo mudou");
_Static_assert(sizeof(ConfigModulo) <= CONFIG_FLASH_PAGINA, "config maior que a página");

_Static_assert(offsetof(AreaAoVivo, sensores)       == 16,  "layout AreaAoVivo mudou");
_Static_assert(offsetof(AreaAoVivo, comando)        == 48,  "layout AreaAoVivo mudou");
_Static_assert(offsetof(AreaAoVivo, cfg_ativa)      == 52,  "layout AreaAoVivo mudou");
_Static_assert(offsetof(AreaAoVivo, cfg_pendente)   == 148, "layout AreaAoVivo mudou");
_Static_assert(offsetof(AreaAoVivo, taxa_amostragem_hz) == 50, "layout AreaAoVivo mudou");
_Static_assert(offsetof(AreaAoVivo, taxa_maxima_hz) == 244, "layout AreaAoVivo mudou");
_Static_assert(offsetof(AreaAoVivo, carga_media_permil) == 248, "layout AreaAoVivo mudou");
_Static_assert(sizeof(AreaAoVivo)                   == 252, "AreaAoVivo deve ter 252 bytes");
_Static_assert(sizeof(AreaAoVivo) <= LIVE_RAM_TAMANHO,      "área ao vivo maior que 256 B");

/* ==========================================================================
 * VARIÁVEIS GLOBAIS (definidas em config.c)
 * ========================================================================== */

/* Configuração em uso pelo firmware. Preenchida uma única vez por
 * Config_Carregar() no boot e depois só lida. */
extern ConfigModulo g_cfg;

/* Área ao vivo, posicionada pelo linker em LIVE_RAM_ENDERECO. */
extern volatile AreaAoVivo g_live;

/* ==========================================================================
 * FUNÇÕES
 * ========================================================================== */

/* Preenche *cfg com os valores de fábrica (iguais ao firmware 1.x) e calcula o CRC. */
void     Config_Padrao(ConfigModulo *cfg);

/* Lê a página da flash; se for válida usa ela, senão usa o padrão.
 * Também inicializa a área ao vivo. Chamar UMA vez, antes de configurar o CAN. */
void     Config_Carregar(void);

/* Confere magic, versão, tamanho, CRC e a faixa de todos os campos.
 * Retorna 1 se a configuração pode ser usada, 0 caso contrário. */
uint8_t  Config_Validar(const ConfigModulo *cfg);

/* Calcula o CRC32 (IEEE) dos primeiros 92 bytes e grava em cfg->crc32. */
void     Config_AtualizarCRC(ConfigModulo *cfg);

/* CRC32 padrão IEEE 802.3 (polinômio refletido 0xEDB88320), igual ao zlib.crc32. */
uint32_t Config_CRC32(const uint8_t *dados, uint32_t tamanho);

/* Apaga a página de configuração e grava *cfg. Confere lendo de volta.
 * Retorna RES_OK ou RES_ERRO_FLASH. */
ResultadoComando Config_GravarFlash(const ConfigModulo *cfg);

/* Apaga a página de configuração (a placa volta ao padrão no próximo boot). */
ResultadoComando Config_ApagarFlash(void);

/* [v2.3] Apaga uma página de 1 KB da flash / apaga e grava `tamanho` bytes (múltiplo
 * de 4, até 1 KB) numa página, conferindo depois. Usadas pela config e pelas tabelas. */
ResultadoComando Flash_ApagarPagina(uint32_t endereco);
ResultadoComando Flash_GravarPagina(uint32_t endereco, const void *dados, uint32_t tamanho);

/* Verifica se o app deixou um comando na área ao vivo e o executa.
 * Chamar periodicamente no loop principal (NUNCA dentro de interrupção). */
void     Config_ProcessarComandos(void);

#endif /* CONFIG_H */
