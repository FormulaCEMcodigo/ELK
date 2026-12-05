/**
  ******************************************************************************
  * @file    config.c
  * @brief   Carrega, valida e grava a configuração do Módulo Expansor.
  *          Também mantém a "área ao vivo" lida pelo app do PC via ST-Link.
  *
  *          Veja config.h para o mapa de memória e o layout dos dados, e
  *          docs/CONFIGURACAO_VIA_STLINK.md para a documentação completa.
  ******************************************************************************
  */

#include "main.h"     /* traz a HAL (HAL_FLASH_*, NVIC_SystemReset, HAL_Delay...) */
#include "config.h"
#include "tabelas.h"
#include <string.h>

/* ==========================================================================
 * VARIÁVEIS GLOBAIS
 * ========================================================================== */

/* Configuração em uso. Fica na RAM normal (.bss) e é preenchida no boot. */
ConfigModulo g_cfg;

/*
 * Área ao vivo. O atributo section(".live_data") manda o linker colocar esta
 * variável na seção .live_data, que o STM32F103C8TX_FLASH.ld posiciona na
 * região LIVE (0x20004F00). Assim o endereço é SEMPRE o mesmo, independente
 * de quantas variáveis o resto do firmware tiver; o app não precisa do .elf
 * para encontrar os dados.
 *
 * A seção é NOLOAD: o código de startup não zera nem inicializa esta área,
 * por isso Config_Carregar() faz isso manualmente.
 */
volatile AreaAoVivo g_live __attribute__((section(".live_data")));

/* Ponteiro para a página de configuração na flash. A flash do STM32 é mapeada
 * em memória, então ler a config é só ler de um endereço, como uma variável. */
#define CFG_FLASH ((const ConfigModulo *)CONFIG_FLASH_ENDERECO)

/* Quantidade de bytes cobertos pelo CRC: tudo antes do campo crc32. */
#define CFG_BYTES_CRC  ((uint32_t)offsetof(ConfigModulo, crc32))

/* ==========================================================================
 * FUNÇÕES AUXILIARES (privadas a este arquivo)
 * ========================================================================== */

/*
 * Cópias de/para memória volatile.
 * memcpy() não aceita ponteiros volatile (o compilador poderia otimizar os
 * acessos). Como cfg_ativa/cfg_pendente estão numa struct volatile, copiamos
 * byte a byte com ponteiros volatile para garantir que cada acesso aconteça.
 */
static void CopiarParaVolatile(volatile void *destino, const void *origem, uint32_t n)
{
    volatile uint8_t *d = (volatile uint8_t *)destino;
    const uint8_t *o = (const uint8_t *)origem;
    while (n--) { *d++ = *o++; }
}

static void CopiarDeVolatile(void *destino, const volatile void *origem, uint32_t n)
{
    uint8_t *d = (uint8_t *)destino;
    const volatile uint8_t *o = (const volatile uint8_t *)origem;
    while (n--) { *d++ = *o++; }
}

/* Retorna 1 se o ID é um ID padrão válido (0..0x7FF), senão 0. */
static uint8_t IdStdValido(uint16_t id)
{
    return (id <= CAN_ID_STD_MAX) ? 1u : 0u;
}

/* ==========================================================================
 * CRC32
 * ========================================================================== */

/*
 * CRC32 "IEEE 802.3", o mais comum que existe:
 *   - polinômio 0x04C11DB7, processado na forma refletida (0xEDB88320);
 *   - valor inicial 0xFFFFFFFF e XOR final 0xFFFFFFFF.
 * É exatamente o que zlib.crc32() / binascii.crc32() do Python calculam,
 * então o app consegue gerar o CRC com uma linha de código.
 *
 * Implementação bit a bit (sem tabela): mais lenta, mas só roda no boot e ao
 * gravar, sobre 92 bytes, e economiza 1 KB de flash que uma tabela gastaria.
 *
 * Obs.: o periférico CRC do STM32F1 usa outra convenção (sem reflexão, palavra
 * de 32 bits), por isso NÃO é usado aqui.
 */
uint32_t Config_CRC32(const uint8_t *dados, uint32_t tamanho)
{
    uint32_t crc = 0xFFFFFFFFu;
    for (uint32_t i = 0; i < tamanho; i++) {
        crc ^= dados[i];
        for (uint8_t bit = 0; bit < 8; bit++) {
            /* Se o bit menos significativo é 1, desloca e aplica o polinômio;
             * senão, só desloca. (0u - (crc & 1u)) vira 0xFFFFFFFF ou 0. */
            crc = (crc >> 1) ^ (0xEDB88320u & (0u - (crc & 1u)));
        }
    }
    return crc ^ 0xFFFFFFFFu;
}

void Config_AtualizarCRC(ConfigModulo *cfg)
{
    cfg->crc32 = Config_CRC32((const uint8_t *)cfg, CFG_BYTES_CRC);
}

/* ==========================================================================
 * VALORES DE FÁBRICA
 * Reproduzem EXATAMENTE o comportamento do firmware 1.x, para que uma placa
 * atualizada e ainda não configurada continue funcionando igual no carro.
 * ========================================================================== */
void Config_Padrao(ConfigModulo *cfg)
{
    /* Zera tudo primeiro: garante que todos os campos "reservado" fiquem em 0. */
    memset(cfg, 0, sizeof(*cfg));

    cfg->magic   = CONFIG_MAGIC;
    cfg->versao  = CONFIG_VERSAO;
    cfg->tamanho = (uint16_t)sizeof(ConfigModulo);

    /* CAN: mesmos IDs, filtro de RX e velocidade da versão anterior. */
    cfg->can_id_tx[0]      = 0x466;  /* Inputs 1..4                      */
    cfg->can_id_tx[1]      = 0x467;  /* Inputs 5..8                      */
    cfg->can_id_tx[2]      = 0x468;  /* Inputs 9, 10 e termopar          */
    cfg->can_id_rx         = 0x2FA;
    cfg->can_bitrate_kbps  = 500;    /* Prescaler 9, BS1 5, BS2 2 @ 36 MHz */
    cfg->periodo_envio_ms  = 0;      /* 0 = a cada bloco (~100 Hz), como antes */

    cfg->usar_termopar     = 1;

    /* Filtros por entrada (mesma tabela config_filtros[] do firmware 1.x). */
    const uint8_t filtros_padrao[NUM_ENTRADAS] = {
        FILTRO_MEDIA_SIMPLES,   /* Input 1  (NTC)       */
        FILTRO_MEDIA_SIMPLES,   /* Input 2  (NTC)       */
        FILTRO_MEDIA_TRUNCADA,  /* Input 3  (NTC)       */
        FILTRO_MEDIA_TRUNCADA,  /* Input 4  (NTC)       */
        FILTRO_SLEW_RATE,       /* Input 5  (Analógico) */
        FILTRO_SLEW_RATE,       /* Input 6  (Analógico) */
        FILTRO_SLEW_RATE,       /* Input 7  (Analógico) */
        FILTRO_MEDIA_SIMPLES,   /* Input 8  (Analógico) */
        FILTRO_MEDIA_SIMPLES,   /* Input 9  (Analógico) */
        FILTRO_MEDIA_SIMPLES,   /* Input 10 (Analógico) */
    };
    for (uint8_t i = 0; i < NUM_ENTRADAS; i++) {
        cfg->filtro[i]     = filtros_padrao[i];
        cfg->param_filtro[i] = 20;  /* antigo #define MAX_SLEW_STEP 20 (slew: 20 contagens a cada 10 ms) */
    }

    /* Mapa de quadros: mesmo layout de bytes do firmware 1.x. */
    const uint8_t mapa_padrao[NUM_QUADROS_CAN][SLOTS_POR_QUADRO] = {
        { 0, 1, 2, 3 },                          /* 0x466: Inputs 1, 2, 3, 4        */
        { 4, 5, 6, 7 },                          /* 0x467: Inputs 5, 6, 7, 8        */
        { 8, 9, FONTE_TERMOPAR, FONTE_VAZIO },   /* 0x468: Inputs 9, 10, termopar, 0 */
    };
    memcpy(cfg->mapa, mapa_padrao, sizeof(mapa_padrao));

    /* conversao[] fica toda em CONV_NENHUMA (0) pelo memset acima: de fábrica, todas
     * as entradas enviam a contagem do ADC, como no firmware 1.x/2.0. */

    Config_AtualizarCRC(cfg);
}

/* ==========================================================================
 * VALIDAÇÃO
 * Tudo que vem da flash ou do app é tratado como "não confiável": cada campo
 * é conferido antes de ser usado. Um valor fora da faixa poderia, por exemplo,
 * fazer o firmware acessar um índice inexistente de vetor.
 * ========================================================================== */
uint8_t Config_Validar(const ConfigModulo *cfg)
{
    /* 1) Cabeçalho: é mesmo uma config, e do layout que este firmware entende? */
    if (cfg->magic   != CONFIG_MAGIC)                    return 0;
    if (cfg->versao  != CONFIG_VERSAO)                   return 0;
    if (cfg->tamanho != (uint16_t)sizeof(ConfigModulo))  return 0;

    /* 2) Integridade: os bytes não foram corrompidos/gravados pela metade? */
    if (Config_CRC32((const uint8_t *)cfg, CFG_BYTES_CRC) != cfg->crc32) return 0;

    /* 3) Faixa de cada campo. */
    for (uint8_t q = 0; q < NUM_QUADROS_CAN; q++) {
        uint16_t id = cfg->can_id_tx[q];
        if (!IdStdValido(id) && id != CAN_ID_DESABILITADO) return 0;
    }
    if (!IdStdValido(cfg->can_id_rx)) return 0;

    switch (cfg->can_bitrate_kbps) {
        case 125: case 250: case 500: case 1000: break;
        default: return 0;
    }

    /* 0 = padrão (10 ms). Fora isso, de 10 ms (100 mensagens/s, o máximo que a rede
     * aceita) a 10 s. */
    if (cfg->periodo_envio_ms != 0u &&
        (cfg->periodo_envio_ms < 10u || cfg->periodo_envio_ms > 10000u)) return 0;
    if (cfg->usar_termopar > 1u)        return 0;
    /* [v2.3] 0 = taxa do .ioc; senão 100..6000 Hz (6000 = 60 amostras por bloco de 10 ms,
     * dentro do buffer de 64). Acima do limite do ADC o firmware ainda reduz no boot. */
    if (cfg->taxa_amostragem_hz != 0u &&
        (cfg->taxa_amostragem_hz < 100u || cfg->taxa_amostragem_hz > 6000u)) return 0;

    for (uint8_t i = 0; i < NUM_ENTRADAS; i++) {
        if (cfg->filtro[i] >= FILTRO_QTD)                       return 0;
        if (cfg->param_filtro[i] == 0 || cfg->param_filtro[i] > 4095u) return 0;
        if (cfg->conversao[i] >= CONV_QTD && !CONV_EH_TABELA(cfg->conversao[i])) return 0;
    }

    for (uint8_t q = 0; q < NUM_QUADROS_CAN; q++) {
        for (uint8_t s = 0; s < SLOTS_POR_QUADRO; s++) {
            uint8_t f = cfg->mapa[q][s];
            if (f > FONTE_TERMOPAR && f != FONTE_VAZIO) return 0;
        }
    }

    return 1;
}

/* ==========================================================================
 * MIGRAÇÃO v1 -> v2
 * Uma placa configurada com o firmware 2.0 tem na flash uma ConfigModulo v1. O
 * layout v2 é o mesmo, só que usa 10 bytes que na v1 eram reservados (sempre 0)
 * para conversao[]. Então basta conferir a v1 com o CRC dela, marcar como v2 e
 * recalcular o CRC: conversao[] = 0 = "sem conversão", que é o comportamento
 * que a placa já tinha. A flash NÃO é regravada aqui; isso só acontece quando o
 * usuário gravar uma configuração nova pelo app.
 * Retorna 1 se conseguiu migrar (e preenche *destino), 0 caso contrário.
 * ========================================================================== */
static uint8_t MigrarDeV1(const ConfigModulo *antiga, ConfigModulo *destino)
{
    if (antiga->magic   != CONFIG_MAGIC)                   return 0;
    if (antiga->versao  != CONFIG_VERSAO_ANTIGA)           return 0;
    if (antiga->tamanho != (uint16_t)sizeof(ConfigModulo)) return 0;
    if (Config_CRC32((const uint8_t *)antiga, CFG_BYTES_CRC) != antiga->crc32) return 0;

    memcpy(destino, antiga, sizeof(*destino));
    memset(destino->conversao, CONV_NENHUMA, sizeof(destino->conversao));
    destino->versao = CONFIG_VERSAO;
    Config_AtualizarCRC(destino);
    return Config_Validar(destino);
}

/* ==========================================================================
 * CARREGAMENTO NO BOOT
 * ========================================================================== */
void Config_Carregar(void)
{
    uint8_t origem;

    if (Config_Validar(CFG_FLASH)) {
        /* Caso normal de uma placa já configurada. */
        memcpy(&g_cfg, CFG_FLASH, sizeof(g_cfg));
        origem = ORIGEM_FLASH;
    } else if (MigrarDeV1(CFG_FLASH, &g_cfg)) {
        /* Configuração gravada pelo firmware 2.0: continua valendo. */
        origem = ORIGEM_FLASH;
    } else {
        /* Página apagada (placa nova / após "restaurar padrão") ou inválida. */
        Config_Padrao(&g_cfg);
        origem = (CFG_FLASH->magic == 0xFFFFFFFFu) ? ORIGEM_PADRAO_FLASH_VAZIA
                                                   : ORIGEM_PADRAO_FLASH_RUIM;
    }

    /*
     * Inicializa a área ao vivo. Como a seção é NOLOAD, depois de um reset ela
     * contém o que havia antes (ou lixo no power-on). Zeramos tudo e depois
     * escrevemos o cabeçalho. O magic é escrito POR ÚLTIMO: se o app ler
     * LIVE_MAGIC, sabe que o resto do cabeçalho já está pronto.
     */
    volatile uint8_t *p = (volatile uint8_t *)&g_live;
    for (uint32_t i = 0; i < sizeof(AreaAoVivo); i++) { p[i] = 0; }

    g_live.versao          = LIVE_VERSAO;
    g_live.tamanho         = (uint16_t)sizeof(AreaAoVivo);
    g_live.versao_firmware = FW_VERSAO;
    g_live.config_origem   = origem;
    g_live.comando         = CMD_NENHUM;
    g_live.resultado       = RES_OCIOSO;
    CopiarParaVolatile(&g_live.cfg_ativa, &g_cfg, sizeof(ConfigModulo));
    g_live.magic           = LIVE_MAGIC;
}

/* ==========================================================================
 * GRAVAÇÃO NA FLASH
 *
 * Regras da flash do STM32F1 que explicam o código abaixo:
 *  - Antes de gravar é preciso APAGAR. Apagar coloca todos os bits em 1
 *    (0xFF...) e só é possível por página inteira (1 KB neste chip).
 *  - Gravar só transforma bits 1 em 0, em unidades de 16 bits (a HAL aceita
 *    "WORD" e faz duas escritas de 16 bits por baixo dos panos).
 *  - A flash fica travada (LOCK) após o reset; é preciso destravar com
 *    HAL_FLASH_Unlock() e travar de novo no final.
 *  - Enquanto a flash é apagada/gravada, a CPU para ao buscar instruções nela
 *    (alguns ms). Interrupções são apenas atrasadas, nada se perde de grave,
 *    e de qualquer forma a placa reinicia logo depois.
 *  - A flash aguenta ~10.000 ciclos de apagamento por página: gravar a config
 *    de vez em quando não é problema, mas NUNCA chame isto em loop.
 * ========================================================================== */
/* [v2.3] Rotinas genéricas de página (usadas pela config e pelas tabelas, tabelas.c). */
ResultadoComando Flash_ApagarPagina(uint32_t endereco)
{
    FLASH_EraseInitTypeDef apagar = {0};
    uint32_t pagina_com_erro = 0;
    HAL_StatusTypeDef st;

    apagar.TypeErase   = FLASH_TYPEERASE_PAGES;
    apagar.PageAddress = endereco;
    apagar.NbPages     = 1;

    HAL_FLASH_Unlock();
    st = HAL_FLASHEx_Erase(&apagar, &pagina_com_erro);
    HAL_FLASH_Lock();

    return (st == HAL_OK) ? RES_OK : RES_ERRO_FLASH;
}

ResultadoComando Flash_GravarPagina(uint32_t endereco, const void *dados, uint32_t tamanho)
{
    if (tamanho == 0u || tamanho > CONFIG_FLASH_PAGINA || (tamanho % 4u) != 0u) return RES_ERRO_FLASH;
    if (Flash_ApagarPagina(endereco) != RES_OK) return RES_ERRO_FLASH;

    /* Grava de 4 em 4 bytes (a HAL faz duas escritas de 16 bits por baixo). */
    const uint32_t *palavras = (const uint32_t *)dados;
    HAL_StatusTypeDef st = HAL_OK;

    HAL_FLASH_Unlock();
    for (uint32_t i = 0; i < tamanho / 4u && st == HAL_OK; i++) {
        st = HAL_FLASH_Program(FLASH_TYPEPROGRAM_WORD, endereco + 4u * i, palavras[i]);
    }
    HAL_FLASH_Lock();

    if (st != HAL_OK) return RES_ERRO_FLASH;

    /* Verificação: lê de volta e compara byte a byte com o que pedimos. */
    if (memcmp((const void *)endereco, dados, tamanho) != 0) return RES_ERRO_FLASH;
    return RES_OK;
}

ResultadoComando Config_ApagarFlash(void)
{
    return Flash_ApagarPagina(CONFIG_FLASH_ENDERECO);
}

ResultadoComando Config_GravarFlash(const ConfigModulo *cfg)
{
    /* Nunca grava algo inválido: garantiria uma config "ruim" no próximo boot. */
    if (!Config_Validar(cfg)) return RES_ERRO_VALIDACAO;
    return Flash_GravarPagina(CONFIG_FLASH_ENDERECO, cfg, sizeof(ConfigModulo));
}

/* ==========================================================================
 * CAIXA DE COMANDOS DO APP
 * Chamada a cada volta do loop principal. Custa só uma leitura de byte quando
 * não há comando pendente.
 * ========================================================================== */
void Config_ProcessarComandos(void)
{
    uint8_t cmd = g_live.comando;
    if (cmd == CMD_NENHUM) return;

    uint8_t reiniciar = 0;

    switch (cmd) {
        case CMD_SALVAR_CONFIG: {
            /* Copia para a RAM normal antes de validar: assim o app não consegue
             * alterar os bytes "no meio" da validação/gravação. */
            ConfigModulo nova;
            CopiarDeVolatile(&nova, &g_live.cfg_pendente, sizeof(nova));

            if (!Config_Validar(&nova)) {
                g_live.resultado = RES_ERRO_VALIDACAO;
            } else {
                g_live.resultado = Config_GravarFlash(&nova);
                reiniciar = (g_live.resultado == RES_OK);
            }
            break;
        }

        case CMD_RESTAURAR_PADRAO:
            g_live.resultado = Config_ApagarFlash();
            reiniciar = (g_live.resultado == RES_OK);
            break;

        case CMD_REINICIAR:
            g_live.resultado = RES_OK;
            reiniciar = 1;
            break;

        /* [v2.3] Tabelas personalizadas: o app deixa a tabela (e o número do slot) na
         * área de troca. Não precisa reiniciar: a lista de tabelas é recarregada na
         * hora e a próxima mensagem CAN já usa a tabela nova. */
        case CMD_GRAVAR_TABELA:
            g_live.resultado = Tabelas_GravarDaTroca();
            break;

        case CMD_APAGAR_TABELA:
            g_live.resultado = Tabelas_ApagarDaTroca();
            break;

        default:
            g_live.resultado = RES_CMD_DESCONHECIDO;
            break;
    }

    /* Libera a caixa de comandos: sinaliza ao app que o pedido foi tratado. */
    g_live.comando = CMD_NENHUM;

    if (reiniciar) {
        /*
         * Reinicia para aplicar a configuração nova "do zero" (CAN, filtros,
         * tudo inicializado como num boot normal). É mais simples e seguro do
         * que tentar reconfigurar os periféricos com tudo rodando.
         * O pequeno atraso dá tempo de o app ler "resultado = RES_OK" antes.
         */
        HAL_Delay(50);
        NVIC_SystemReset();
    }
}
