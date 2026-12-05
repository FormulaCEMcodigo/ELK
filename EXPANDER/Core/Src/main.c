/* USER CODE BEGIN Header */
/**
  ******************************************************************************
  * @file           : main.c
  * @brief          : Código principal do Módulo Expansor de Sensores
  *                   Este firmware lê 10 sensores (4 NTCs e 6 analógicos)
  *                   usando conversão analógica-digital (ADC) com DMA, aplica
  *                   filtros digitais (Média, Média Truncada e Slew Rate), lê um
  *                   termopar opcional via SPI e transmite tudo via barramento CAN.
  ******************************************************************************
  */
/* USER CODE END Header */
/*
 * GUIA DE LEITURA DO FIRMWARE
 * ---------------------------
 * 1. O TIM3 gera um evento periódico que inicia uma sequência de conversões do ADC.
 * 2. O ADC percorre 10 canais analógicos na ordem configurada abaixo.
 * 3. O DMA transfere os resultados para adc_buffer sem exigir que a CPU copie cada conversão.
 * 4. Quando metade ou todo o buffer é preenchido, o HAL chama uma função de callback.
 * 5. LerADC separa 12 amostras de cada sensor e FiltrarSensores calcula um valor por entrada.
 * 6. O loop principal lê opcionalmente o MAX6675 pelo SPI e envia os valores filtrados via CAN.
 *
 * Vocabulário útil para pesquisar: STM32 HAL, ADC scan mode, DMA circular, interrupção/callback,
 * timer trigger/TRGO, média móvel por bloco, bubble sort, SPI, CAN standard frame e endianness.
 * Os valores analógicos enviados por este arquivo continuam sendo contagens do ADC; não há aqui
 * conversão de NTC para graus Celsius nem conversão geral de contagem ADC para volts.
 */

/* Includes ------------------------------------------------------------------*/
/* main.h normalmente reúne os cabeçalhos HAL, definições da placa e nomes dos pinos gerados no CubeMX. */
#include "main.h"

/* Private includes ----------------------------------------------------------*/
/* USER CODE BEGIN Includes */
/* Inclui o tipo bool da linguagem C. Neste arquivo, porém, a seleção do termopar usa uint8_t (0/1). */
#include <stdbool.h>
/* [v2.0] Configuração gravada na flash (g_cfg) e área ao vivo lida pelo app via ST-Link (g_live).
 * Tudo o que antes era fixo neste arquivo (IDs CAN, filtros, termopar...) agora vem de g_cfg. */
#include "config.h"
/* [v2.1] Conversão contagem do ADC -> temperatura para entradas NTC (tabela por sensor). */
#include "ntc.h"
/* [v2.2] Taxa de amostragem medida no boot (lida do TIM3) e algoritmos que dependem
 * do tempo: Kalman adaptativo, slew rate e contagem de pulsos/frequência. */
#include "amostragem.h"
#include "processamento.h"
/* [v2.3] Tabelas personalizadas na flash + área de troca (prévia da CAN). */
#include "tabelas.h"
/* USER CODE END Includes */

/* Private typedef -----------------------------------------------------------*/
/* USER CODE BEGIN PTD */

/* USER CODE END PTD */

/* Private define ------------------------------------------------------------*/
/* USER CODE BEGIN PD */
/* [v2.0] Intervalo entre leituras do MAX6675.
 * Pelo datasheet, baixar o CS INTERROMPE a conversão em andamento, e uma conversão
 * leva até 220 ms. No firmware 1.x o termopar era lido a cada volta do while(1)
 * (milhares de vezes por segundo), então a conversão nunca terminava e o valor lido
 * podia ficar "congelado". Lendo a cada 250 ms o conversor tem tempo de concluir. */
#define TERMOPAR_INTERVALO_MS   250u

/* [v2.0] Valor enviado no CAN quando o termopar está aberto (mantido igual à v1.x
 * para não quebrar quem já decodifica esse valor). */
#define TERMOPAR_CODIGO_ERRO    666

/* [v2.2] Intervalo de envio CAN quando g_cfg.periodo_envio_ms = 0 ("padrão").
 * Até a v2.1, "0" significava "a cada bloco do ADC", o que dava 10 ms com o timer
 * original mas mudaria junto com a taxa de amostragem. Agora o envio é por TEMPO:
 * mudar o TIM3 no .ioc não altera a frequência das mensagens CAN. */
#define CAN_PERIODO_PADRAO_MS   10u

/* [v2.2] As médias guardam até PROC_MAX_AMOSTRAS amostras numa cópia local: precisa caber
 * o maior bloco que o DMA pode entregar. */
_Static_assert(PROC_MAX_AMOSTRAS >= AMOSTRAS_MAX_BLOCO, "aumente PROC_MAX_AMOSTRAS em processamento.h");
/* USER CODE END PD */

/* Private macro -------------------------------------------------------------*/
/* USER CODE BEGIN PM */

/* USER CODE END PM */

/* Private variables ---------------------------------------------------------*/
/* Handle: estrutura usada pela biblioteca HAL para identificar e configurar o periférico. */
ADC_HandleTypeDef hadc1;
/* Handle do canal DMA associado ao ADC; sua configuração detalhada pode estar em outro arquivo gerado. */
DMA_HandleTypeDef hdma_adc1;

/* Estrutura de controle do periférico CAN1 (Controller Area Network). */
CAN_HandleTypeDef hcan;

/* Estrutura de controle do SPI1, usado para ler o conversor do termopar MAX6675. */
SPI_HandleTypeDef hspi1;

/* Estrutura de controle do TIM3, usado como relógio periódico para iniciar as conversões do ADC. */
TIM_HandleTypeDef htim3;

/* USER CODE BEGIN PV */
/* [v2.0] A antiga variável usar_termopar foi substituída por g_cfg.usar_termopar
 * (config.h), que é lida da flash e pode ser alterada pelo app. */

/*
 * Buffer bruto preenchido pelo DMA. O tipo uint16_t comporta uma conversão ADC de até 16 bits,
 * embora a resolução real dependa do microcontrolador/configuração (em STM32F1 costuma ser 12 bits).
 * 240 posições = 24 sequências de 10 canais. A primeira metade (índices 0..119) e a segunda
 * (120..239) contêm, cada uma, 12 amostras de cada um dos 10 canais.
 * A operação contínua por callbacks pressupõe DMA em modo circular; confirme isso na inicialização
 * do DMA, que normalmente fica em outro arquivo gerado pelo STM32CubeMX.
 */
/* [v2.2] O buffer é declarado para o MAIOR bloco possível (AMOSTRAS_MAX_BLOCO amostras por
 * canal em cada metade). O DMA usa só a parte necessária para a taxa medida no boot:
 * 2 x N x 10 posições (N = 12 no timer original -> as mesmas 240 posições de antes). */
uint16_t adc_buffer[2u * AMOSTRAS_MAX_BLOCO * NUM_CANAIS_ADC];

/* Índice inicial da segunda metade do buffer = N x 10 (120 no timer original).
 * [v2.2] Calculado no boot a partir da taxa do TIM3 (antes era fixo em 120). */
uint16_t HALF = 120;
/* [v2.2] N: amostras de cada canal em cada bloco (~10 ms). Ver amostragem.h. */
uint16_t amostras_bloco = 12;

/* Cabeçalho reutilizado nas transmissões CAN; StdId e DLC são atualizados para cada quadro. */
CAN_TxHeaderTypeDef TxHeader;
/* Estrutura usada para configurar o filtro de mensagens CAN recebidas. */
CAN_FilterTypeDef canfilterconfig;

/* Matriz temporária: 10 linhas (uma por sensor) x 12 colunas (as 12 amostras do bloco atual).
 * A função LerADC reorganiza aqui os dados intercalados que chegaram do ADC/DMA. */
uint16_t MatrizSensores[10][AMOSTRAS_MAX_BLOCO];   /* [v2.2] usa as N primeiras colunas */
/* Um valor filtrado por sensor. São estas 10 contagens que serão empacotadas e enviadas pelo CAN. */
uint16_t sensores_prontos[10];
/*
 * Flag compartilhada entre o callback do DMA (interrupção) e o loop principal.
 * volatile avisa ao compilador que o valor pode mudar fora do fluxo normal do while(1).
 * Esta flag funciona como aviso de “há dados novos”, não como fila: eventos repetidos podem se fundir.
 */
volatile uint8_t flag_dados_prontos = 0;

/* [v2.0] REMOVIDOS DAQUI (agora vêm da configuração na flash, ver config.h / config.c):
 *   - #define MAX_SLEW_STEP 20      -> g_cfg.param_filtro[sensor] (um valor por entrada)
 *   - enum TipoFiltro              -> movido para config.h, com valores numéricos fixos
 *   - TipoFiltro config_filtros[10] -> g_cfg.filtro[sensor]
 * Os valores de fábrica continuam os mesmos; estão em Config_Padrao() (config.c). */

/* [v2.0] Última leitura do termopar. Fica fora do while(1) porque agora o MAX6675
 * só é lido a cada TERMOPAR_INTERVALO_MS; entre leituras, reenvia o último valor. */
int16_t temperatura_bruta = 0;
/* Instante (em ms desde o boot, HAL_GetTick) da última leitura do termopar. */
uint32_t tick_ultimo_termopar = 0;
/* Instante do último envio CAN (o envio é por tempo; ver CAN_PERIODO_PADRAO_MS). */
uint32_t tick_ultimo_envio = 0;

/* USER CODE END PV */

/* Protótipos: informam ao compilador os nomes, parâmetros e retornos das funções definidas mais abaixo. */
/* Private function prototypes -----------------------------------------------*/
void SystemClock_Config(void);
static void MX_GPIO_Init(void);
static void MX_DMA_Init(void);
static void MX_ADC1_Init(void);
static void MX_SPI1_Init(void);
static void MX_CAN_Init(void);
static void MX_TIM3_Init(void);

/* USER CODE BEGIN PFP */
/* Copia para a matriz as N amostras de cada canal (N = amostras_bloco). start é 0 ou HALF, conforme a metade pronta do DMA. */
void LerADC(uint16_t start);
/* Escolhe o filtro de cada sensor e sinaliza ao loop principal que há um novo conjunto calculado. */
void FiltrarSensores();
/* Média aritmética das 12 amostras; reduz ruído aleatório, mas não converte a unidade do sensor. */
uint16_t MediaSimples(uint8_t sensor);
/* Ordena as 12 amostras, descarta as duas menores e as duas maiores e calcula a média das oito restantes. */
uint16_t MediaTruncada(uint8_t sensor);
/* Limita o quanto a leitura filtrada pode variar em relação ao valor anterior. */
uint16_t SlewRateLimiter(uint8_t sensor);
/* [v2.0] Reconfigura a velocidade do CAN conforme g_cfg.can_bitrate_kbps. */
void AplicarBitrateCAN(void);
/* [v2.0] Lê o MAX6675 (se habilitado) e atualiza temperatura_bruta e g_live. */
void LerTermopar(void);
/* [v2.0] Devolve o valor de 16 bits de uma fonte do mapa (FONTE_* em config.h). */
uint16_t ValorDaFonte(uint8_t fonte);
/* [v2.0] Monta e transmite os quadros CAN seguindo g_cfg.can_id_tx e g_cfg.mapa. */
void EnviarQuadrosCAN(void);
/* USER CODE END PFP */

/* Ponto de entrada do programa embarcado: após reset, o microcontrolador começa por main(). */
int main(void)
{
  /* Inicialização do microcontrolador */
  /* Inicializa a camada HAL, que oferece funções padronizadas para usar os periféricos STM32. */
  HAL_Init();
  /* Configura a fonte e os divisores de clock; vários periféricos dependem desta configuração. */
  SystemClock_Config();

  /* Inicializa os GPIOs, DMA, ADC, SPI, CAN e timer com os parâmetros abaixo. */
  /* Inicializa os periféricos gerados pelo CubeMX */
  /* Os GPIOs precisam estar prontos antes de controlar o pino CS do MAX6675. */
  MX_GPIO_Init();
  /* Habilita o controlador DMA e a interrupção associada ao canal do ADC. */
  MX_DMA_Init();
  /* Configura a sequência de 10 canais do conversor analógico-digital. */
  MX_ADC1_Init();
  /* Configura o SPI como mestre receptor para ler os dois bytes do MAX6675. */
  MX_SPI1_Init();
  /* Configura a camada de comunicação CAN e a temporização do barramento. */
  MX_CAN_Init();
  /* Define a base de tempo que dispara as conversões do ADC. */
  MX_TIM3_Init();

  /* USER CODE BEGIN 2 */
  /*
   * [v2.0] CARREGA A CONFIGURAÇÃO ANTES DE QUALQUER OUTRA COISA.
   * Lê a página de configuração da flash (0x0800FC00); se estiver vazia ou inválida,
   * usa os valores de fábrica (iguais ao firmware 1.x). Também prepara a área ao
   * vivo na RAM (0x20004F00). Precisa vir antes do HAL_ADC_Start_DMA, porque os
   * callbacks do ADC usam g_cfg (filtros) e g_live (leituras).
   */
  Config_Carregar();

  /*
   * [v2.2] MEDE A TAXA DE AMOSTRAGEM REAL.
   * Lê os registradores do TIM3 (Prescaler/Period definidos no .ioc), o clock do APB1
   * e a configuração do ADC. Daqui em diante, tudo que depende de tempo (Kalman, slew,
   * frequência de pulsos) usa esses valores: mudar o timer no .ioc não exige mexer em
   * mais nada. A taxa e o limite do ADC também são publicados para o app mostrar.
   */
  /* [v2.3] Tabelas personalizadas gravadas pelo app (lê e valida as 8 páginas). */
  Tabelas_Carregar();

  /* [v2.3] Se o app definiu uma taxa de amostragem, reprograma o TIM3 (sobrepõe o .ioc);
   * com taxa 0 só mede o que o .ioc configurou. Em ambos os casos o resto se ajusta. */
  Amostragem_DefinirTaxa(htim3.Instance, hadc1.Instance, g_cfg.taxa_amostragem_hz);
  Proc_Reiniciar();
  g_live.taxa_amostragem_hz = (uint16_t)(Amostragem_TaxaHz() + 0.5f);
  g_live.taxa_maxima_hz     = (uint16_t)(Amostragem_TaxaMaximaHz() + 0.5f);

  /* [v2.2] Tamanho do bloco e do buffer do DMA a partir da taxa medida. */
  amostras_bloco = Amostragem_AmostrasPorBloco();
  HALF = (uint16_t)(amostras_bloco * NUM_CANAIS_ADC);
  g_live.amostras_por_bloco = amostras_bloco;

  /* [v2.2] Cronômetro de processamento (contador de ciclos do Cortex-M3): o app mostra que
   * fração do tempo de cada bloco a CPU gastou processando. Ver amostragem.h. */
  Carga_Iniciar();

  /* Primeiro calibra o ADC; depois inicia a transferência e, por último, o timer que dispara as conversões. */
  // Calibra o ADC e inicia a leitura contínua via DMA
  /* A calibração procura compensar erros internos do ADC antes de iniciar as leituras. */
  HAL_ADCEx_Calibration_Start(&hadc1);
  /*
   * Inicia ADC + DMA: cada resultado é escrito em adc_buffer automaticamente.
   * O cast (uint32_t*) é exigido pela assinatura desta função HAL; o buffer foi declarado uint16_t.
   * O último argumento é a quantidade de elementos (240), não a quantidade de bytes.
   */
  /* [v2.2] Tamanho = 2 metades de N x 10 conversões (240 no timer original). O HAL chama
   * o callback de "meia transferência" na metade disso, então os dois callbacks continuam
   * marcando o fim de cada bloco sem nenhuma outra mudança. */
  HAL_ADC_Start_DMA(&hadc1, (uint32_t*)adc_buffer, 2u * HALF);
  /* Ao gerar um evento TRGO, o TIM3 solicita ao ADC uma sequência de conversões dos 10 canais. */
  HAL_TIM_Base_Start(&htim3); // Inicia o Timer que dispara as conversões do ADC

  /* Filtro de RECEPÇÃO CAN. Ele não interfere nos quadros que este firmware transmite. */
  // Configuração do filtro de recebimento do CAN
  canfilterconfig.FilterActivation = CAN_FILTER_ENABLE;
  canfilterconfig.FilterBank = 0;
  canfilterconfig.FilterFIFOAssignment = CAN_RX_FIFO0;
  /* IDLIST = lista de identificadores, em vez de comparação por máscara. A codificação depende do bxCAN/HAL. */
  canfilterconfig.FilterMode = CAN_FILTERMODE_IDLIST;
  canfilterconfig.FilterScale = CAN_FILTERSCALE_16BIT;
  /* [v2.0] Ajusta a velocidade do barramento antes de ligar o CAN. O MX_CAN_Init (gerado pelo
   * CubeMX) sempre configura 500 kbit/s; aqui trocamos para o valor salvo na configuração. */
  AplicarBitrateCAN();

  /* Identificador CAN padrão deslocado para o formato de registrador do filtro STM32.
   * [v2.0] Antes era fixo em 0x2FA; agora vem de g_cfg.can_id_rx (padrão 0x2FA). */
  canfilterconfig.FilterIdHigh = (uint32_t)g_cfg.can_id_rx << 5;
  canfilterconfig.FilterIdLow = 0x0000;
  canfilterconfig.FilterMaskIdHigh = 0x0000;
  canfilterconfig.FilterMaskIdLow = 0x0000;

  /* Aplica a configuração do filtro. O retorno HAL não é verificado neste código. */
  HAL_CAN_ConfigFilter(&hcan, &canfilterconfig);
  /* Coloca o periférico CAN em funcionamento. A transmissão é feita mais abaixo com HAL_CAN_AddTxMessage. */
  HAL_CAN_Start(&hcan);

  /* ExtId é usado em quadros estendidos; aqui IDE seleciona CAN_ID_STD, então StdId é o campo utilizado. */
  TxHeader.ExtId = 0x0000;
  /* CAN_ID_STD significa identificador padrão de 11 bits, e não o identificador estendido de 29 bits. */
  TxHeader.IDE = CAN_ID_STD;
  /* RTR = DATA indica quadro com dados; um quadro remoto não carregaria este payload de dados. */
  TxHeader.RTR = CAN_RTR_DATA;
  /* Não inclui o timestamp global do hardware no quadro CAN. */
  TxHeader.TransmitGlobalTime = DISABLE;
  /*
   * [v2.0] LOOP PRINCIPAL
   * Os marcadores USER CODE BEGIN WHILE / USER CODE BEGIN 3 foram restaurados: sem eles,
   * regenerar o código no CubeMX apagaria todo o conteúdo do while(1).
   *
   * A lógica que antes estava toda aqui dentro foi dividida em funções (definidas no
   * bloco USER CODE 4, no fim do arquivo):
   *   - Config_ProcessarComandos(): atende pedidos do app (gravar config, restaurar, reset)
   *   - LerTermopar():              lê o MAX6675 a cada TERMOPAR_INTERVALO_MS
   *   - EnviarQuadrosCAN():         monta os quadros conforme g_cfg.mapa e transmite
   */
  /* USER CODE END 2 */

  /* Infinite loop */
  /* USER CODE BEGIN WHILE */
  while (1)
  {
    /* USER CODE END WHILE */

    /* USER CODE BEGIN 3 */

    /* 1) O app do PC pode ter deixado um comando na área ao vivo (via ST-Link).
     *    Se não houver nada, a função retorna na hora. Se houver um "salvar", ela
     *    grava a flash e REINICIA a placa, então pode não retornar. */
    Config_ProcessarComandos();

    /* 2) Termopar: só lê de tempos em tempos (ver TERMOPAR_INTERVALO_MS).
     *    A subtração entre ticks funciona mesmo quando HAL_GetTick() dá a volta
     *    em 2^32 ms (~49 dias), por causa da aritmética sem sinal. */
    if ((HAL_GetTick() - tick_ultimo_termopar) >= TERMOPAR_INTERVALO_MS) {
      tick_ultimo_termopar = HAL_GetTick();
      LerTermopar();
    }

    /* 3) Transmissão CAN, POR TEMPO (v2.2).
     *    periodo_envio_ms = 0 -> padrão, a cada CAN_PERIODO_PADRAO_MS (10 ms = 100/s,
     *                            igual às versões anteriores com o timer original).
     *    periodo_envio_ms = N -> a cada N ms (ex.: 50 = 20 mensagens/s).
     *    Antes o envio acompanhava os blocos do ADC; agora a taxa de amostragem pode
     *    mudar sem alterar o ritmo do barramento. flag_dados_prontos só garante que
     *    já existe pelo menos um bloco processado desde o boot. */
    uint32_t periodo = (g_cfg.periodo_envio_ms != 0) ? g_cfg.periodo_envio_ms : CAN_PERIODO_PADRAO_MS;
    if (flag_dados_prontos == 1 && (HAL_GetTick() - tick_ultimo_envio) >= periodo) {
      tick_ultimo_envio = HAL_GetTick();
      EnviarQuadrosCAN();
    }
  }
  /* USER CODE END 3 */
}

/* A partir daqui ficam funções de configuração geradas tipicamente pelo STM32CubeMX. */
/**
  * @brief System Clock Configuration
  */
/* Define clocks do processador e periféricos. Os valores precisam corresponder ao cristal/clock real da placa. */
void SystemClock_Config(void)
{
  /* Estruturas de configuração inicializadas com zero: campos não atribuídos ficam desabilitados/zerados. */
  RCC_OscInitTypeDef RCC_OscInitStruct = {0};
  RCC_ClkInitTypeDef RCC_ClkInitStruct = {0};
  RCC_PeriphCLKInitTypeDef PeriphClkInit = {0};

  /* HSE = oscilador externo da placa. A frequência concreta depende do cristal montado. */
  RCC_OscInitStruct.OscillatorType = RCC_OSCILLATORTYPE_HSE;
  RCC_OscInitStruct.HSEState = RCC_HSE_ON;
  RCC_OscInitStruct.HSEPredivValue = RCC_HSE_PREDIV_DIV1;
  RCC_OscInitStruct.HSIState = RCC_HSI_ON;
  /* PLL multiplica a frequência de entrada para gerar um clock maior para o sistema. */
  RCC_OscInitStruct.PLL.PLLState = RCC_PLL_ON;
  RCC_OscInitStruct.PLL.PLLSource = RCC_PLLSOURCE_HSE;
  /* Multiplicador x9. Por exemplo, com HSE de 8 MHz, a saída seria 72 MHz (confirme o cristal da placa). */
  RCC_OscInitStruct.PLL.PLLMUL = RCC_PLL_MUL9;
  /* HAL_OK indica sucesso; diante de falha a execução para em Error_Handler(). */
  if (HAL_RCC_OscConfig(&RCC_OscInitStruct) != HAL_OK)
  {
    Error_Handler();
  }

  RCC_ClkInitStruct.ClockType = RCC_CLOCKTYPE_HCLK|RCC_CLOCKTYPE_SYSCLK
                              |RCC_CLOCKTYPE_PCLK1|RCC_CLOCKTYPE_PCLK2;
  /* SYSCLK passa a vir da saída da PLL. */
  RCC_ClkInitStruct.SYSCLKSource = RCC_SYSCLKSOURCE_PLLCLK;
  /* AHB sem divisão: HCLK acompanha SYSCLK. */
  RCC_ClkInitStruct.AHBCLKDivider = RCC_SYSCLK_DIV1;
  /* APB1 dividido por 2. O CAN e o TIM3 normalmente dependem do clock deste domínio. */
  RCC_ClkInitStruct.APB1CLKDivider = RCC_HCLK_DIV2;
  /* APB2 sem divisão; o clock do ADC é configurado explicitamente logo abaixo. */
  RCC_ClkInitStruct.APB2CLKDivider = RCC_HCLK_DIV1;

  if (HAL_RCC_ClockConfig(&RCC_ClkInitStruct, FLASH_LATENCY_2) != HAL_OK)
  {
    Error_Handler();
  }
  /* Define a origem do clock do ADC. */
  PeriphClkInit.PeriphClockSelection = RCC_PERIPHCLK_ADC;
  /* Divide PCLK2 por 6 para obter o clock do ADC dentro da faixa permitida pelo microcontrolador. */
  PeriphClkInit.AdcClockSelection = RCC_ADCPCLK2_DIV6;
  if (HAL_RCCEx_PeriphCLKConfig(&PeriphClkInit) != HAL_OK)
  {
    Error_Handler();
  }
}

/**
  * @brief ADC1 Initialization Function
  */
/* Configura o ADC1: modo scan visita os canais na ordem Rank 1, Rank 2, ... Rank 10. */
static void MX_ADC1_Init(void)
{
  ADC_ChannelConfTypeDef sConfig = {0};

  /* Seleciona a instância física ADC1. */
  hadc1.Instance = ADC1;
  /* Scan habilitado: uma sequência inclui todos os canais configurados. */
  hadc1.Init.ScanConvMode = ADC_SCAN_ENABLE;
  /* Conversão contínua desabilitada: cada sequência depende do trigger externo do timer. */
  hadc1.Init.ContinuousConvMode = DISABLE;
  /* Modo descontínuo desabilitado: não divide uma sequência de 10 conversões em grupos menores. */
  hadc1.Init.DiscontinuousConvMode = DISABLE;
  /* TIM3 TRGO dispara a sequência ADC; isso dá uma cadência previsível sem depender da velocidade do while(1). */
  hadc1.Init.ExternalTrigConv = ADC_EXTERNALTRIGCONV_T3_TRGO;
  /* Resultado alinhado à direita no registrador: o valor numérico fica nos bits menos significativos. */
  hadc1.Init.DataAlign = ADC_DATAALIGN_RIGHT;
  /* Cada trigger percorre 10 canais. O Rank define a ordem em que os resultados entram no buffer DMA. */
  hadc1.Init.NbrOfConversion = 10;
  if (HAL_ADC_Init(&hadc1) != HAL_OK)
  {
    Error_Handler();
  }

  /* Canal físico ADC_CHANNEL_0 entra como primeira conversão da sequência. Mapeamento para pino depende do MCU/placa. */
  sConfig.Channel = ADC_CHANNEL_0;
  /* Rank 1 significa primeira posição em cada sequência de dez conversões. */
  sConfig.Rank = ADC_REGULAR_RANK_1;
  /* Tempo de aquisição por canal. Valores altos ajudam sinais com impedância maior, mas aumentam o tempo da sequência.
   * [v2.2] 71,5 ciclos (era 239,5), configurado também no .ioc. Pela fórmula do datasheet do F103
   * (R_AIN < Ts / (f_ADC * C_ADC * ln(2^14)) - R_ADC), 71,5 ciclos a 12 MHz aceitam até ~76 kΩ de
   * fonte; as entradas da placa têm ~14,5 kΩ (divisor 24,9k/33,2k), e o capacitor de 22 nF no pino
   * ainda ajuda. Com isso a varredura dos 10 canais cai de 210 us para 70 us e o limite de
   * amostragem sobe de ~4,7 kHz para ~14,3 kHz por canal: qualquer timer até 5 kHz tem folga. */
  sConfig.SamplingTime = ADC_SAMPLETIME_71CYCLES_5;
  if (HAL_ADC_ConfigChannel(&hadc1, &sConfig) != HAL_OK)
  {
    Error_Handler();
  }

  /* O código reusa sConfig e muda o canal e o Rank; os demais parâmetros continuam como configurados acima. */
  sConfig.Channel = ADC_CHANNEL_1;
  sConfig.Rank = ADC_REGULAR_RANK_2;
  if (HAL_ADC_ConfigChannel(&hadc1, &sConfig) != HAL_OK)
  {
    Error_Handler();
  }

  /* ADC_CHANNEL_2 é a terceira posição da sequência (Rank 3). */
  sConfig.Channel = ADC_CHANNEL_2;
  sConfig.Rank = ADC_REGULAR_RANK_3;
  if (HAL_ADC_ConfigChannel(&hadc1, &sConfig) != HAL_OK)
  {
    Error_Handler();
  }

  /* ADC_CHANNEL_3: quarta posição da sequência. */
  sConfig.Channel = ADC_CHANNEL_3;
  sConfig.Rank = ADC_REGULAR_RANK_4;
  if (HAL_ADC_ConfigChannel(&hadc1, &sConfig) != HAL_OK)
  {
    Error_Handler();
  }

  /* ADC_CHANNEL_4: quinta posição da sequência. */
  sConfig.Channel = ADC_CHANNEL_4;
  sConfig.Rank = ADC_REGULAR_RANK_5;
  if (HAL_ADC_ConfigChannel(&hadc1, &sConfig) != HAL_OK)
  {
    Error_Handler();
  }

  /* ADC_CHANNEL_5: sexta posição da sequência. */
  sConfig.Channel = ADC_CHANNEL_5;
  sConfig.Rank = ADC_REGULAR_RANK_6;
  if (HAL_ADC_ConfigChannel(&hadc1, &sConfig) != HAL_OK)
  {
    Error_Handler();
  }

  /* ADC_CHANNEL_6: sétima posição da sequência. */
  sConfig.Channel = ADC_CHANNEL_6;
  sConfig.Rank = ADC_REGULAR_RANK_7;
  if (HAL_ADC_ConfigChannel(&hadc1, &sConfig) != HAL_OK)
  {
    Error_Handler();
  }

  /* ADC_CHANNEL_7: oitava posição da sequência. */
  sConfig.Channel = ADC_CHANNEL_7;
  sConfig.Rank = ADC_REGULAR_RANK_8;
  if (HAL_ADC_ConfigChannel(&hadc1, &sConfig) != HAL_OK)
  {
    Error_Handler();
  }

  /* ADC_CHANNEL_8: nona posição da sequência. */
  sConfig.Channel = ADC_CHANNEL_8;
  sConfig.Rank = ADC_REGULAR_RANK_9;
  if (HAL_ADC_ConfigChannel(&hadc1, &sConfig) != HAL_OK)
  {
    Error_Handler();
  }

  /* ADC_CHANNEL_9: décima posição da sequência. */
  sConfig.Channel = ADC_CHANNEL_9;
  sConfig.Rank = ADC_REGULAR_RANK_10;
  if (HAL_ADC_ConfigChannel(&hadc1, &sConfig) != HAL_OK)
  {
    Error_Handler();
  }
}

/**
  * @brief CAN Initialization Function
  */
/* Configuração do controlador CAN. A taxa de bits final depende do clock CAN e dos segmentos de tempo. */
static void MX_CAN_Init(void)
{
  /* CAN1 é a instância selecionada. A ligação física ainda exige transceptor CAN e terminação adequada. */
  hcan.Instance = CAN1;
  /* Prescaler do clock CAN. Não determina sozinho a velocidade em bit/s; deve ser combinado com BS1/BS2/SJW e clock. */
  hcan.Init.Prescaler = 9;
  /* Modo normal: utiliza o barramento CAN físico, em vez de um modo de teste/silent. */
  hcan.Init.Mode = CAN_MODE_NORMAL;
  /* SJW (Synchronization Jump Width): limite do ajuste de sincronismo entre nós do barramento. */
  hcan.Init.SyncJumpWidth = CAN_SJW_1TQ;
  /* BS1: segmento de tempo antes do ponto de amostragem. */
  hcan.Init.TimeSeg1 = CAN_BS1_5TQ;
  /* BS2: segmento de tempo depois do ponto de amostragem. */
  hcan.Init.TimeSeg2 = CAN_BS2_2TQ;
  hcan.Init.TimeTriggeredMode = DISABLE;
  hcan.Init.AutoBusOff = DISABLE;
  hcan.Init.AutoWakeUp = DISABLE;
  /* Retransmissão automática desabilitada: falhas de transmissão não são repetidas automaticamente pelo periférico. */
  hcan.Init.AutoRetransmission = DISABLE;
  hcan.Init.ReceiveFifoLocked = DISABLE;
  hcan.Init.TransmitFifoPriority = DISABLE;
  /* Se a configuração falhar, o firmware não tenta continuar usando um CAN mal configurado. */
  if (HAL_CAN_Init(&hcan) != HAL_OK)
  {
    Error_Handler();
  }
}

/**
  * @brief SPI1 Initialization Function
  */
/* Configura o SPI1, usado somente para receber os 16 bits de cada leitura do MAX6675. */
static void MX_SPI1_Init(void)
{
  hspi1.Instance = SPI1;
  /* O microcontrolador é mestre: gera o clock SPI durante a comunicação. */
  hspi1.Init.Mode = SPI_MODE_MASTER;
  /* Recepção em duas linhas, sem enviar payload útil; o mestre ainda gera pulsos de clock para receber os bits. */
  hspi1.Init.Direction = SPI_DIRECTION_2LINES_RXONLY;
  /* Transfere 8 bits por unidade; por isso a chamada recebe dois elementos uint8_t. */
  hspi1.Init.DataSize = SPI_DATASIZE_8BIT;
  /* CPOL = 0: clock fica baixo quando o barramento está ocioso. */
  hspi1.Init.CLKPolarity = SPI_POLARITY_LOW;
  /* CPHA = primeira borda: combina com SPI modo 0 quando CPOL também é baixo. */
  hspi1.Init.CLKPhase = SPI_PHASE_1EDGE;
  /* NSS controlado por software porque CS é manipulado explicitamente como GPIO. */
  hspi1.Init.NSS = SPI_NSS_SOFT;
  /* Divide o clock SPI por 64; a velocidade precisa respeitar o limite do MAX6675. */
  hspi1.Init.BaudRatePrescaler = SPI_BAUDRATEPRESCALER_64;
  /* MSB first: transmite/recebe o bit mais significativo de cada byte primeiro. */
  hspi1.Init.FirstBit = SPI_FIRSTBIT_MSB;
  hspi1.Init.TIMode = SPI_TIMODE_DISABLE;
  hspi1.Init.CRCCalculation = SPI_CRCCALCULATION_DISABLE;
  hspi1.Init.CRCPolynomial = 10;
  if (HAL_SPI_Init(&hspi1) != HAL_OK)
  {
    Error_Handler();
  }
}

/**
  * @brief TIM3 Initialization Function
  */
/* Configura o timer que define a frequência dos triggers do ADC. */
static void MX_TIM3_Init(void)
{
  TIM_ClockConfigTypeDef sClockSourceConfig = {0};
  TIM_MasterConfigTypeDef sMasterConfig = {0};

  /* TIM3 é o temporizador usado como fonte de trigger. */
  htim3.Instance = TIM3;
  /* Prescaler divide o clock do timer por (71 + 1) = 72. */
  htim3.Init.Prescaler = 71;
  /* Contagem crescente: o contador vai de zero até o valor de Period. */
  htim3.Init.CounterMode = TIM_COUNTERMODE_UP;
  /* Um evento de atualização ocorre após (832 + 1) contagens. Frequência = clock_timer / ((71+1)*(832+1)). */
  htim3.Init.Period = 832;
  htim3.Init.ClockDivision = TIM_CLOCKDIVISION_DIV1;
  htim3.Init.AutoReloadPreload = TIM_AUTORELOAD_PRELOAD_DISABLE;
  if (HAL_TIM_Base_Init(&htim3) != HAL_OK)
  {
    Error_Handler();
  }
  sClockSourceConfig.ClockSource = TIM_CLOCKSOURCE_INTERNAL;
  if (HAL_TIM_ConfigClockSource(&htim3, &sClockSourceConfig) != HAL_OK)
  {
    Error_Handler();
  }
  /* Cada evento de atualização gera TRGO, usado como trigger externo para o ADC. */
  sMasterConfig.MasterOutputTrigger = TIM_TRGO_UPDATE;
  sMasterConfig.MasterSlaveMode = TIM_MASTERSLAVEMODE_DISABLE;
  if (HAL_TIMEx_MasterConfigSynchronization(&htim3, &sMasterConfig) != HAL_OK)
  {
    Error_Handler();
  }
}

/**
  * @brief Enable DMA controller clock
  */
/* Habilita o relógio do controlador DMA e configura a interrupção de seu canal. */
static void MX_DMA_Init(void)
{
  /* Periféricos STM32 precisam ter o clock habilitado antes de serem usados. */
  __HAL_RCC_DMA1_CLK_ENABLE();

  /* Define a prioridade da interrupção DMA; prioridade zero costuma ser alta no NVIC. */
  HAL_NVIC_SetPriority(DMA1_Channel1_IRQn, 0, 0);
  /* Permite que o processador receba a interrupção do canal DMA. O handler também precisa estar implementado no projeto. */
  HAL_NVIC_EnableIRQ(DMA1_Channel1_IRQn);
}

/**
  * @brief GPIO Initialization Function
  */
/* Configura os pinos usados diretamente por este arquivo. A maior parte dos pinos ADC/SPI/CAN pode ser definida no MSP gerado. */
static void MX_GPIO_Init(void)
{
  GPIO_InitTypeDef GPIO_InitStruct = {0};

  /* Habilita os clocks das portas GPIO usadas pela placa. */
  __HAL_RCC_GPIOD_CLK_ENABLE();
  __HAL_RCC_GPIOA_CLK_ENABLE();
  __HAL_RCC_GPIOB_CLK_ENABLE();

  /* CS começa alto: o MAX6675 fica deselecionado antes da primeira leitura. */
  HAL_GPIO_WritePin(MAX6675_CS_GPIO_Port, MAX6675_CS_Pin, GPIO_PIN_SET);

  /* Seleciona o pino declarado como CS do MAX6675 em main.h. */
  GPIO_InitStruct.Pin = MAX6675_CS_Pin;
  /* Saída push-pull: o microcontrolador controla ativamente nível alto e baixo. */
  GPIO_InitStruct.Mode = GPIO_MODE_OUTPUT_PP;
  /* Sem resistor de pull-up/pull-down interno. O circuito externo deve manter o sinal em estado adequado quando necessário. */
  GPIO_InitStruct.Pull = GPIO_NOPULL;
  /* Velocidade de comutação baixa, suficiente para um CS que não precisa alternar em alta frequência. */
  GPIO_InitStruct.Speed = GPIO_SPEED_FREQ_LOW;
  HAL_GPIO_Init(MAX6675_CS_GPIO_Port, &GPIO_InitStruct);
}

/* USER CODE BEGIN 4 */
/* Callback chamado pela HAL quando o DMA preenche a primeira metade do buffer. Normalmente executa em contexto de interrupção. */
void HAL_ADC_ConvHalfCpltCallback(ADC_HandleTypeDef* hadc){
  /* Confere se a notificação veio do ADC1, evitando processar callbacks de outro ADC se houver mais no projeto. */
	if (hadc->Instance == ADC1){
  /* start = 0: processa índices 0..119, já preenchidos pelo DMA. */
		LerADC(0);
	}
}

/* Callback chamado quando o DMA termina de preencher o buffer inteiro (a segunda metade acabou de ser escrita). */
void HAL_ADC_ConvCpltCallback(ADC_HandleTypeDef* hadc) {
    if (hadc->Instance == ADC1) {
    /* start = 120: processa índices 120..239. A próxima metade já pode estar sendo preenchida. */
    	LerADC(HALF);
    }
}

/* Reorganiza os dados recebidos do DMA antes de aplicar filtros. start identifica o começo da metade válida. */
void LerADC(uint16_t start){
  /* [v2.2] Começa a cronometrar o processamento deste bloco. */
	Carga_MarcarInicio();

  /* Percorre os dez sensores/canais: sensor varia de 0 até 9. */
	for(int sensor = 0; sensor < 10; sensor++){
  /* Para cada canal, recupera suas doze amostras distribuídas ao longo do buffer. */
		for(int amostra = 0; amostra < amostras_bloco; amostra++){
  /*
   * O ADC escreve os canais intercalados: [canal0, canal1, ... canal9, canal0, ...].
   * 10 * amostra avança para a sequência seguinte; + sensor seleciona a posição do canal nela.
   * Exemplo: sensor=3, amostra=2 -> start + 20 + 3.
   */
			MatrizSensores[sensor][amostra] = adc_buffer[start + NUM_CANAIS_ADC * amostra + sensor];
		}
	}

  /* [v2.2] Entradas configuradas como pulso (wheel speed etc.): procura bordas nas
   * amostras BRUTAS, antes de qualquer filtro (filtrar apagaria os pulsos). */
	for(int sensor = 0; sensor < 10; sensor++){
		uint8_t conv = g_cfg.conversao[sensor];
		if (conv == CONV_FREQUENCIA) {
			Proc_PulsosBloco((uint8_t)sensor, MatrizSensores[sensor], (uint8_t)amostras_bloco, Amostragem_TaxaHz());
		}
	}

  /* Com a matriz preenchida, calcula um valor filtrado por entrada. */
	FiltrarSensores();

  /* [v2.2] Fim do cronômetro: publica a carga para o app (média e pico do último segundo). */
	Carga_MarcarFim();
	g_live.carga_media_permil = Carga_MediaPermil();
	g_live.carga_pico_permil  = Carga_PicoPermil();
}

/* Aplica o filtro selecionado individualmente a cada sensor. Não converte contagens ADC para unidades físicas. */
void FiltrarSensores(void){
    /* Índices de 0 a 9 correspondem aos dez canais configurados no ADC. */
    for(int sensor = 0; sensor < 10; sensor++){
        /* switch escolhe um entre os algoritmos configurados.
         * [v2.0] Antes lia o vetor fixo config_filtros[]; agora lê g_cfg.filtro[], vindo da flash. */
        switch(g_cfg.filtro[sensor]){
            /* Média simples: todas as 12 amostras têm o mesmo peso. */
            case FILTRO_MEDIA_SIMPLES:
                sensores_prontos[sensor] = MediaSimples(sensor);
                break;

            /* Média truncada: procura reduzir a influência de picos muito altos ou baixos. */
            case FILTRO_MEDIA_TRUNCADA:
                sensores_prontos[sensor] = MediaTruncada(sensor);
                break;

            /* Slew rate: média das amostras seguida de limite à variação entre blocos. */
            case FILTRO_SLEW_RATE:
                sensores_prontos[sensor] = SlewRateLimiter(sensor);
                break;

            /* [v2.2] Kalman adaptativo: estima o ruído do próprio bloco e decide sozinho
             * o quanto confiar em cada leitura nova. Ver processamento.h. */
            case FILTRO_KALMAN:
                sensores_prontos[sensor] = Proc_Kalman((uint8_t)sensor, MatrizSensores[sensor],
                                                       (uint8_t)amostras_bloco, g_cfg.param_filtro[sensor],
                                                       Amostragem_DtBloco());
                break;

            /* Proteção: se o vetor receber um valor de enum inesperado, usa média simples. */
            default:
                sensores_prontos[sensor] = MediaSimples(sensor);
                break;
        }
    }
    /* [v2.0] Copia os valores para a área ao vivo, onde o app do PC os lê pelo ST-Link
     * para mostrar as leituras em tempo real. contador_blocos serve como "batimento
     * cardíaco": se o app vê esse número parado, o ADC/DMA parou de funcionar. */
    for(int sensor = 0; sensor < 10; sensor++){
        uint8_t conv = g_cfg.conversao[sensor];
        /* [v2.2] Entradas de pulso publicam a frequência (décimos de Hz): a contagem do
         * ADC de uma onda quadrada não diz nada útil para quem está olhando o app. */
        g_live.sensores[sensor] = (conv == CONV_FREQUENCIA)
                                  ? Proc_FrequenciaDecimosHz((uint8_t)sensor)
                                  : sensores_prontos[sensor];
    }
    g_live.contador_blocos++;

    /* Publica os resultados ao loop principal. A flag não guarda quantos blocos estão pendentes. */
    flag_dados_prontos = 1;
}

/* Média aritmética das N amostras do bloco.
 * [v2.2] N acompanha a taxa do TIM3 (12 no timer original). O cálculo foi para
 * processamento.c, onde é testado no PC; o resultado com N = 12 é o mesmo de sempre. */
uint16_t MediaSimples(uint8_t sensor){
    return Proc_MediaSimples(MatrizSensores[sensor], (uint8_t)amostras_bloco);
}

/* Média truncada: ordena as N amostras, descarta N/6 de cada ponta (2 e 2 com N = 12) e
 * calcula a média das restantes. [v2.2] Ver Proc_MediaTruncada em processamento.c. */
uint16_t MediaTruncada(uint8_t sensor) {
    return Proc_MediaTruncada(MatrizSensores[sensor], (uint8_t)amostras_bloco);
}

/* Média + limitador de variação (slew rate). Útil quando mudanças bruscas são fisicamente improváveis ou indesejadas.
 * [v2.2] O limite agora é "contagens a cada 10 ms" (g_cfg.param_filtro), ajustado à duração
 * real do bloco: na taxa original (1200 Hz -> bloco de 10 ms) é idêntico ao comportamento
 * anterior; se o TIM3 mudar, a velocidade máxima de variação por SEGUNDO continua a mesma.
 * Também corrige o caso antigo em que uma leitura 0 desligava o limitador. */
uint16_t SlewRateLimiter(uint8_t sensor) {
    /* Média das 12 amostras, em ponto flutuante para não perder a fração. */
    uint32_t soma = 0;
    for(uint32_t i = 0; i < amostras_bloco; i++){
        soma += MatrizSensores[sensor][i];
    }
    float media = (float)soma / (float)amostras_bloco;
    return Proc_Slew(sensor, media, g_cfg.param_filtro[sensor], Amostragem_DtBloco());
}

/* ==========================================================================
 * [v2.0] FUNÇÕES NOVAS
 * ========================================================================== */

/*
 * Ajusta a velocidade (bitrate) do CAN conforme g_cfg.can_bitrate_kbps.
 *
 * Como o CAN calcula a velocidade:
 *   bitrate = clock_CAN / (Prescaler * (1 + BS1 + BS2))
 * O clock do CAN é o APB1 = 72 MHz / 2 = 36 MHz (ver SystemClock_Config).
 * O "1" é o segmento de sincronismo, que sempre vale 1 quantum de tempo (tq).
 * O ponto de amostragem fica em (1 + BS1) / (1 + BS1 + BS2); entre 75% e 87,5%
 * é o recomendado pela maioria das normas automotivas.
 *
 *   kbit/s | Prescaler | BS1 | BS2 | tq/bit | amostragem
 *   -------+-----------+-----+-----+--------+-----------
 *    1000  |     4     |  6  |  2  |   9    |   77,8 %
 *     500  |     9     |  5  |  2  |   8    |   75,0 %   <- mesmo valor do CubeMX/v1.x
 *     250  |     9     | 12  |  3  |  16    |   81,3 %
 *     125  |    18     | 12  |  3  |  16    |   81,3 %
 *
 * Chamada ANTES de HAL_CAN_Start: com o periférico parado, basta mudar os campos
 * de hcan.Init e chamar HAL_CAN_Init de novo (ele entra no modo de inicialização,
 * reescreve o registrador de temporização e volta ao estado READY).
 * Se o valor for de 500 kbit/s, nada muda em relação ao que o MX_CAN_Init configurou.
 */
void AplicarBitrateCAN(void)
{
    switch (g_cfg.can_bitrate_kbps) {
        case 1000: hcan.Init.Prescaler = 4;  hcan.Init.TimeSeg1 = CAN_BS1_6TQ;  hcan.Init.TimeSeg2 = CAN_BS2_2TQ; break;
        case 250:  hcan.Init.Prescaler = 9;  hcan.Init.TimeSeg1 = CAN_BS1_12TQ; hcan.Init.TimeSeg2 = CAN_BS2_3TQ; break;
        case 125:  hcan.Init.Prescaler = 18; hcan.Init.TimeSeg1 = CAN_BS1_12TQ; hcan.Init.TimeSeg2 = CAN_BS2_3TQ; break;
        case 500:
        default:   /* Config_Validar só deixa passar 125/250/500/1000; default é só por segurança. */
                   hcan.Init.Prescaler = 9;  hcan.Init.TimeSeg1 = CAN_BS1_5TQ;  hcan.Init.TimeSeg2 = CAN_BS2_2TQ; break;
    }
    if (HAL_CAN_Init(&hcan) != HAL_OK)
    {
        Error_Handler();
    }
}

/*
 * Lê o termopar tipo K pelo MAX6675 (SPI) e atualiza temperatura_bruta e g_live.
 * Mesma lógica da v1.x, com três diferenças:
 *   - é chamada só a cada TERMOPAR_INTERVALO_MS (ver explicação no #define);
 *   - o retorno de HAL_SPI_Receive agora é verificado;
 *   - o resultado também é publicado na área ao vivo, com um código de status,
 *     para o app saber se o termopar está aberto, desabilitado ou com erro.
 */
void LerTermopar(void)
{
    /* Termopar desabilitado na configuração: transmite zero, como antes. */
    if (g_cfg.usar_termopar == 0) {
        temperatura_bruta = 0;
        g_live.termopar_bruto  = temperatura_bruta;
        g_live.termopar_status = TERMOPAR_DESABILITADO;
        return;
    }

    /* Buffer de recepção SPI: dois bytes do MAX6675 formam uma palavra de 16 bits. */
    uint8_t spi_buffer[2] = {0, 0};

    /* CS em nível baixo: o conversor para a conversão e passa a responder à transação SPI. */
    HAL_GPIO_WritePin(MAX6675_CS_GPIO_Port, MAX6675_CS_Pin, GPIO_PIN_RESET);
    /* Lê dois bytes com timeout de 10 ms. */
    HAL_StatusTypeDef st = HAL_SPI_Receive(&hspi1, spi_buffer, 2, 10);
    /* CS em nível alto encerra a transação e inicia uma NOVA conversão (~220 ms). */
    HAL_GPIO_WritePin(MAX6675_CS_GPIO_Port, MAX6675_CS_Pin, GPIO_PIN_SET);

    if (st != HAL_OK) {
        /* Falha de comunicação: sinaliza com o mesmo código de erro do termopar aberto
         * no CAN (compatibilidade), mas com status distinto na área ao vivo. */
        temperatura_bruta = TERMOPAR_CODIGO_ERRO;
        g_live.termopar_status = TERMOPAR_ERRO_SPI;
    } else {
        /* Combina os dois bytes: o primeiro vai para os bits altos e o segundo para os bits baixos. */
        uint16_t dados_brutos = (uint16_t)((spi_buffer[0] << 8) | spi_buffer[1]);

        /* O bit D2 do MAX6675 sinaliza circuito aberto (termopar desconectado). */
        if (dados_brutos & 0x04) {
            temperatura_bruta = TERMOPAR_CODIGO_ERRO;
            g_live.termopar_status = TERMOPAR_ABERTO;
        } else {
            /* Descarta os três bits de status. Cada unidade resultante vale 0,25 °C. */
            temperatura_bruta = (int16_t)(dados_brutos >> 3);
            g_live.termopar_status = TERMOPAR_OK;
        }
    }
    g_live.termopar_bruto = temperatura_bruta;
}

/*
 * Traduz um código de fonte do mapa (FONTE_* em config.h) no valor de 16 bits
 * que vai para o quadro CAN.
 *   0..9  -> Input 1..10: valor filtrado, passado pela conversão configurada
 *            (g_cfg.conversao[]): contagem do ADC OU temperatura °C x 10
 *   10    -> temperatura_bruta        (termopar, x0,25 °C, ou 666 = erro)
 *   0xFF  -> 0                        (slot vazio)
 *
 * [v2.1] A conversão é feita AQUI, na hora de montar o quadro, e não em
 * FiltrarSensores(): sensores_prontos[] precisa continuar em contagens do ADC,
 * porque o SlewRateLimiter usa o valor anterior como referência e a área ao vivo
 * publica as contagens (o app converte do mesmo jeito para exibir).
 */
uint16_t ValorDaFonte(uint8_t fonte)
{
    if (fonte <= FONTE_ENTRADA_10) {
        /* [v2.2] Entradas de pulso não usam o valor filtrado do ADC. */
        if (g_cfg.conversao[fonte] == CONV_FREQUENCIA) return Proc_FrequenciaDecimosHz(fonte);
        return Conversao_Aplicar(g_cfg.conversao[fonte], sensores_prontos[fonte]);
    }
    if (fonte == FONTE_TERMOPAR)   return (uint16_t)temperatura_bruta; /* mantém o padrão de bits do int16 */
    return 0;                                                          /* FONTE_VAZIO */
}

/*
 * Monta e transmite os quadros CAN.
 *
 * Na v1.x havia três blocos de código quase idênticos, um para cada ID (0x466,
 * 0x467, 0x468), com as posições dos sensores escritas à mão. Agora um único laço
 * percorre os quadros configurados:
 *   - g_cfg.can_id_tx[q] diz o ID do quadro q (ou CAN_ID_DESABILITADO para pular);
 *   - g_cfg.mapa[q][s] diz qual valor vai no slot s (bytes 2s e 2s+1) do quadro q.
 * Com a configuração de fábrica, os bytes enviados são idênticos aos da v1.x.
 *
 * Formato de cada valor no quadro: 16 bits big-endian (byte alto primeiro),
 * exatamente como antes.
 */
void EnviarQuadrosCAN(void)
{
    uint8_t  TxData[8];
    uint32_t TxMailbox;

    /* DLC = Data Length Code: cada quadro carrega sempre 8 bytes de dados. */
    TxHeader.DLC = 8;

    for (uint8_t q = 0; q < NUM_QUADROS_CAN; q++) {
        /* Quadro desligado pelo usuário: não transmite nada com este ID. */
        if (g_cfg.can_id_tx[q] == CAN_ID_DESABILITADO) continue;

        TxHeader.StdId = g_cfg.can_id_tx[q];

        /* Preenche os 4 slots de 2 bytes conforme o mapa. */
        for (uint8_t s = 0; s < SLOTS_POR_QUADRO; s++) {
            uint16_t valor = ValorDaFonte(g_cfg.mapa[q][s]);
            /* Desloca 8 bits para obter o byte alto; & 0xFF fica só com o byte baixo. */
            TxData[2 * s]     = (uint8_t)((valor >> 8) & 0xFF);
            TxData[2 * s + 1] = (uint8_t)(valor & 0xFF);
        }

        /* Só transmite se houver mailbox livre (o bxCAN tem 3). Se não houver, o quadro é
         * descartado, como na v1.x, mas agora isso é contado em g_live para diagnóstico:
         * um contador de descartes subindo indica barramento sem terminação, sem outro nó
         * para dar ACK ou velocidade (bitrate) diferente da do resto da rede. */
        uint8_t aceito = 0;
        if (HAL_CAN_GetTxMailboxesFreeLevel(&hcan) > 0 &&
            HAL_CAN_AddTxMessage(&hcan, &TxHeader, TxData, &TxMailbox) == HAL_OK) {
            g_live.can_quadros_enviados++;
            aceito = 1;
        } else {
            g_live.can_quadros_descartados++;
        }

        /* [v2.3] Cópia dos bytes exatos deste quadro para a prévia da CAN no app. */
        Espelho_RegistrarQuadro(q, (uint16_t)TxHeader.StdId, 1u, aceito, TxData);
    }

    /* [v2.3] Quadros desligados também ficam marcados no espelho (ativo = 0). */
    for (uint8_t q = 0; q < NUM_QUADROS_CAN; q++) {
        if (g_cfg.can_id_tx[q] == CAN_ID_DESABILITADO) {
            static const uint8_t zeros[8] = {0};
            Espelho_RegistrarQuadro(q, CAN_ID_DESABILITADO, 0u, 0u, zeros);
        }
    }
    Espelho_FimDaRodada();
}
/* USER CODE END 4 */

/**
  * @brief  This function is executed in case of error occurrence.
  */
/* Tratamento de erro fatal: neste exemplo, o firmware para aqui em vez de tentar se recuperar. */
void Error_Handler(void)
{
  /* Desabilita interrupções para impedir callbacks enquanto o sistema está parado por erro crítico. */
  __disable_irq();
  /* Loop infinito intencional: indica que ocorreu uma falha de inicialização/configuração. */
  while (1)
  {
  }
}
/*
 * PONTOS IMPORTANTES PARA QUEM FOR ESTUDAR OU MANTER ESTE FIRMWARE
 * ----------------------------------------------------------------
 * - “Oversampling x12” aqui significa agrupar 12 conversões por canal e calcular uma média (ou média truncada).
 *   Isso suaviza ruído, mas por si só não aumenta a resolução nominal do ADC nem cria bits adicionais de resultado.
 * - As entradas NTC e analógicas são transmitidas como contagens do ADC. A conversão para °C, volts, pressão etc.
 *   deve ocorrer em outro ponto do sistema, caso seja necessária.
 * - Para o MAX6675, dados_brutos >> 3 fica em passos de 0,25 °C. Multiplique por 0,25 no receptor para obter °C.
 *   O sentinela 666 usado para erro pode coincidir com uma leitura válida nessa escala; considere um status separado.
 * - A configuração de filtro CAN de recepção está presente, mas este arquivo não contém rotina que leia quadros CAN recebidos.
 * - Os retornos de HAL_SPI_Receive, HAL_CAN_ConfigFilter e HAL_CAN_AddTxMessage não são todos verificados.
 *   Em aplicações críticas, trate timeout/erro e registre perda de quadros em vez de descartá-los silenciosamente.
 *   [v2.0] HAL_SPI_Receive e HAL_CAN_AddTxMessage agora são verificados; descartes são contados em
 *   g_live.can_quadros_descartados e erros do termopar aparecem em g_live.termopar_status.
 * - O trabalho de filtragem é executado nos callbacks do DMA, geralmente dentro de interrupção. Avalie o tempo de execução
 *   para garantir que a CPU termine antes de o DMA voltar a sobrescrever a metade do buffer que está sendo processada.
 * - flag_dados_prontos é uma flag, não uma fila nem um mecanismo de exclusão mútua; um novo bloco pode atualizar os dados
 *   enquanto o loop principal monta os quadros. Para consistência estrita, considere buffer duplo/índice de versão ou cópia atômica.
 * - g_cfg.param_filtro[] (antigo MAX_SLEW_STEP) limita a mudança a cada 10 ms (v2.2: independente do TIM3); com TIM3 a ~1,2 kHz há
 *   ~100 blocos por segundo, então um passo de 20 permite no máximo ~2000 contagens por segundo.
 * - [v2.0] Configuração e área ao vivo: ver Core/Inc/config.h e docs/CONFIGURACAO_VIA_STLINK.md.
 * - A frequência exata de amostragem depende do clock real do timer e dos divisores. Use a fórmula comentada em MX_TIM3_Init.
 */
