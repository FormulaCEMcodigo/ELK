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
/* USER CODE END Includes */

/* Private typedef -----------------------------------------------------------*/
/* USER CODE BEGIN PTD */

/* USER CODE END PTD */

/* Private define ------------------------------------------------------------*/
/* USER CODE BEGIN PD */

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
/* Controle simples para permitir desabilitar o MAX6675 sem alterar o restante do firmware.
 * 1 = tentar ler o termopar; 0 = não consultar o SPI e transmitir temperatura_bruta como zero.
 * Como a variável não é const, o firmware poderia alterá-la em tempo de execução. */
uint8_t usar_termopar = 1; // 1 == verdadeiro (usa termopar); 0 == falso

/*
 * Buffer bruto preenchido pelo DMA. O tipo uint16_t comporta uma conversão ADC de até 16 bits,
 * embora a resolução real dependa do microcontrolador/configuração (em STM32F1 costuma ser 12 bits).
 * 240 posições = 24 sequências de 10 canais. A primeira metade (índices 0..119) e a segunda
 * (120..239) contêm, cada uma, 12 amostras de cada um dos 10 canais.
 * A operação contínua por callbacks pressupõe DMA em modo circular; confirme isso na inicialização
 * do DMA, que normalmente fica em outro arquivo gerado pelo STM32CubeMX.
 */
uint16_t adc_buffer[240];

/* Índice inicial da segunda metade do buffer. O nome HALF representa 240 / 2 = 120 elementos. */
uint16_t HALF = 120; // Metade do buffer circular do DMA

/* Cabeçalho reutilizado nas transmissões CAN; StdId e DLC são atualizados para cada quadro. */
CAN_TxHeaderTypeDef TxHeader;
/* Estrutura usada para configurar o filtro de mensagens CAN recebidas. */
CAN_FilterTypeDef canfilterconfig;

/* Matriz temporária: 10 linhas (uma por sensor) x 12 colunas (as 12 amostras do bloco atual).
 * A função LerADC reorganiza aqui os dados intercalados que chegaram do ADC/DMA. */
uint16_t MatrizSensores[10][12];
/* Um valor filtrado por sensor. São estas 10 contagens que serão empacotadas e enviadas pelo CAN. */
uint16_t sensores_prontos[10];
/*
 * Flag compartilhada entre o callback do DMA (interrupção) e o loop principal.
 * volatile avisa ao compilador que o valor pode mudar fora do fluxo normal do while(1).
 * Esta flag funciona como aviso de “há dados novos”, não como fila: eventos repetidos podem se fundir.
 */
volatile uint8_t flag_dados_prontos = 0;

/* Maior variação permitida pelo limitador Slew Rate, em contagens do ADC por bloco processado (não por segundo). */
#define MAX_SLEW_STEP 20

/* enum cria nomes legíveis para selecionar o algoritmo de filtragem de cada entrada. */
typedef enum {
    FILTRO_MEDIA_SIMPLES,
    FILTRO_MEDIA_TRUNCADA,
    FILTRO_SLEW_RATE
} TipoFiltro;

/* O índice do vetor é o índice do sensor: [0] corresponde ao Input 1, [9] ao Input 10. */
// Configuração individual do filtro para cada um dos 10 sensores
/* Alterar o tipo de filtro aqui muda o algoritmo aplicado à entrada correspondente. */
TipoFiltro config_filtros[10] = {
    FILTRO_MEDIA_SIMPLES,   // Input 1 (NTC)
    FILTRO_MEDIA_SIMPLES,   // Input 2 (NTC)
    FILTRO_MEDIA_TRUNCADA,  // Input 3 (NTC)
    FILTRO_MEDIA_TRUNCADA,  // Input 4 (NTC)
	FILTRO_SLEW_RATE,       // Input 5 (Analógico)
    FILTRO_SLEW_RATE,       // Input 6 (Analógico)
    FILTRO_SLEW_RATE,       // Input 7 (Analógico)
    FILTRO_MEDIA_SIMPLES,   // Input 8 (Analógico)
    FILTRO_MEDIA_SIMPLES,   // Input 9 (Analógico)
    FILTRO_MEDIA_SIMPLES    // Input 10 (Analógico)
};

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
/* Copia para a matriz as 12 amostras de cada canal. start é 0 ou HALF, conforme a metade pronta do DMA. */
void LerADC(uint16_t start);
/* Escolhe o filtro de cada sensor e sinaliza ao loop principal que há um novo conjunto calculado. */
void FiltrarSensores();
/* Média aritmética das 12 amostras; reduz ruído aleatório, mas não converte a unidade do sensor. */
uint16_t MediaSimples(uint8_t sensor);
/* Ordena as 12 amostras, descarta as duas menores e as duas maiores e calcula a média das oito restantes. */
uint16_t MediaTruncada(uint8_t sensor);
/* Limita o quanto a leitura filtrada pode variar em relação ao valor anterior. */
uint16_t SlewRateLimiter(uint8_t sensor);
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
  /* Primeiro calibra o ADC; depois inicia a transferência e, por último, o timer que dispara as conversões. */
  // Calibra o ADC e inicia a leitura contínua via DMA
  /* A calibração procura compensar erros internos do ADC antes de iniciar as leituras. */
  HAL_ADCEx_Calibration_Start(&hadc1);
  /*
   * Inicia ADC + DMA: cada resultado é escrito em adc_buffer automaticamente.
   * O cast (uint32_t*) é exigido pela assinatura desta função HAL; o buffer foi declarado uint16_t.
   * O último argumento é a quantidade de elementos (240), não a quantidade de bytes.
   */
  HAL_ADC_Start_DMA(&hadc1, (uint32_t*)adc_buffer, 240);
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
  /* Identificador CAN padrão 0x2FA deslocado para o formato de registrador do filtro STM32. */
  canfilterconfig.FilterIdHigh = 0x2FA << 5;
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
  /* USER CODE END 2 */

  /* O while(1) mantém o firmware funcionando indefinidamente. O loop lê o termopar e verifica a flag dos sensores. */
  /* Loop Principal */
  while (1)
  {
  /* Valores padrão/reinicializados a cada iteração. StdId será trocado para 0x466, 0x467 e 0x468 ao enviar. */
	  TxHeader.StdId = 0x466;
  /* DLC = Data Length Code: neste protocolo, cada quadro CAN carrega 8 bytes de dados. */
	  TxHeader.DLC = 8;

  /* Buffer de recepção SPI: dois bytes do MAX6675 formam uma palavra de 16 bits. */
	  uint8_t spi_buffer[2];
  /* Palavra de 16 bits formada a partir dos dois bytes recebidos. */
	  uint16_t dados_brutos;
  /* Temperatura/código de erro que será transmitido em dois bytes; o valor não é necessariamente °C inteiros. */
	  int16_t temperatura_bruta;

	  // ==========================================
	  // LEITURA DO TERMOPAR DO TIPO K VIA MAX6675 (SPI)
	  // ==========================================
  /* A leitura do termopar é opcional. O pino CS (Chip Select) seleciona o MAX6675 no barramento SPI. */
	  if(usar_termopar == 1){
  /* CS em nível baixo: o conversor passa a responder à transação SPI. */
		  HAL_GPIO_WritePin(MAX6675_CS_GPIO_Port, MAX6675_CS_Pin, GPIO_PIN_RESET);
  /* Lê dois bytes com timeout de 10 ms. O retorno HAL_BUSY/HAL_TIMEOUT/HAL_ERROR não é tratado aqui. */
		  HAL_SPI_Receive(&hspi1, spi_buffer, 2, 10);
  /* CS em nível alto encerra a transação e deseleciona o dispositivo. */
		  HAL_GPIO_WritePin(MAX6675_CS_GPIO_Port, MAX6675_CS_Pin, GPIO_PIN_SET);

  /* Combina os dois bytes: o primeiro vai para os bits altos e o segundo para os bits baixos. */
		  dados_brutos = (spi_buffer[0] << 8) | spi_buffer[1];
  /* O bit D2 do MAX6675 sinaliza circuito aberto/erro no termopar quando está em 1. */
		  if (dados_brutos & 0x04)
		  {
      /* Sentinela escolhida pelo firmware para representar falha. Atenção: 666 também pode ser uma leitura válida em escala bruta. */
		      temperatura_bruta = 666; // Código de erro de leitura do termopar
		  }
		  else
		  {
      /* Descarta os três bits menos significativos/protocolares. No MAX6675, cada unidade resultante representa 0,25 °C. */
		      temperatura_bruta = (dados_brutos >> 3);
      /* portanto, temperatura_bruta deve ser escalada no receptor se for desejada em °C (valor * 0,25). */
		  }
    /* Se desabilitado, transmite zero. O receptor precisa saber que zero significa “desativado” neste caso, não 0 °C confirmado. */
	  } else {
		  temperatura_bruta = 0;
	  }

	  // ==========================================
	  // TRANSMISSÃO DOS DADOS VIA CAN
	  // ==========================================
  /* O processamento ocorre no callback de DMA; o loop principal só transmite quando recebe este aviso. */
	  if (flag_dados_prontos == 1){
      /* Limpa a flag antes de preparar os quadros para permitir que um callback futuro volte a marcá-la. */
	      flag_dados_prontos = 0;

      /* Payload de 8 bytes: CAN clássico permite até 8 bytes por quadro. Cada sensor ocupa 2 bytes. */
	      uint8_t TxData[8];
      /* Recebe o número da mailbox de transmissão usada pelo controlador CAN. */
	      uint32_t TxMailbox;

      /* PROTOCOLO DE DADOS: um uint16_t por sensor, enviado em formato big-endian (byte alto primeiro). */
	      // MENSAGEM 1: Sensores 0 a 3 (ID 0x466)
      /* Identificador do primeiro quadro: transporta as entradas 1 a 4 (índices 0 a 3). */
	      TxHeader.StdId = 0x466;
      /* Desloca 8 bits para obter o byte alto; & 0xFF garante manter apenas os 8 bits inferiores do resultado. */
	      TxData[0] = (sensores_prontos[0] >> 8) & 0xFF;
      /* & 0xFF seleciona o byte baixo do valor de 16 bits. Juntos, TxData[0] e TxData[1] reconstroem sensor 0. */
	      TxData[1] = sensores_prontos[0] & 0xFF;
	      TxData[2] = (sensores_prontos[1] >> 8) & 0xFF;
	      TxData[3] = sensores_prontos[1] & 0xFF;
	      TxData[4] = (sensores_prontos[2] >> 8) & 0xFF;
	      TxData[5] = sensores_prontos[2] & 0xFF;
	      TxData[6] = (sensores_prontos[3] >> 8) & 0xFF;
	      TxData[7] = sensores_prontos[3] & 0xFF;

      /* Só solicita a transmissão se houver ao menos uma mailbox livre. Se não houver, este quadro é descartado. */
	      if (HAL_CAN_GetTxMailboxesFreeLevel(&hcan) > 0) {
          /* Enfileira o quadro CAN. O retorno da função também deveria ser conferido em código robusto. */
	          HAL_CAN_AddTxMessage(&hcan, &TxHeader, TxData, &TxMailbox);
	      }

      /* Segundo quadro: entradas 5 a 8 (índices 4 a 7); mesma codificação de dois bytes por sensor. */
	      // MENSAGEM 2: Sensores 4 a 7 (ID 0x467)
      /* O identificador faz parte do protocolo: o datalogger deve associar 0x467 às entradas 5–8. */
	      TxHeader.StdId = 0x467;
	      TxData[0] = (sensores_prontos[4] >> 8) & 0xFF;
	      TxData[1] = sensores_prontos[4] & 0xFF;
	      TxData[2] = (sensores_prontos[5] >> 8) & 0xFF;
	      TxData[3] = sensores_prontos[5] & 0xFF;
	      TxData[4] = (sensores_prontos[6] >> 8) & 0xFF;
	      TxData[5] = sensores_prontos[6] & 0xFF;
	      TxData[6] = (sensores_prontos[7] >> 8) & 0xFF;
	      TxData[7] = sensores_prontos[7] & 0xFF;

      /* A verificação é repetida porque a mailbox ocupada pela mensagem anterior pode não estar livre ainda. */
	      if (HAL_CAN_GetTxMailboxesFreeLevel(&hcan) > 0) {
	          HAL_CAN_AddTxMessage(&hcan, &TxHeader, TxData, &TxMailbox);
	      }

      /* Terceiro quadro: entradas 9 e 10, termopar em seguida e dois bytes reservados zerados. */
	      // MENSAGEM 3: Sensores 8, 9 e Termopar (ID 0x468)
      /* O receptor deve interpretar 0x468 seguindo exatamente este layout de bytes. */
	      TxHeader.StdId = 0x468;
	      TxData[0] = (sensores_prontos[8] >> 8) & 0xFF;
	      TxData[1] = sensores_prontos[8] & 0xFF;
	      TxData[2] = (sensores_prontos[9] >> 8) & 0xFF;
	      TxData[3] = sensores_prontos[9] & 0xFF;
      /* Byte alto de temperatura_bruta. Como o tipo é int16_t, a conversão para bytes preserva sua representação binária. */
	      TxData[4] = (temperatura_bruta >> 8) & 0xFF;
      /* Byte baixo de temperatura_bruta. O valor recebido é a escala bruta explicada acima, não graus Celsius diretamente. */
	      TxData[5] = temperatura_bruta & 0xFF;
      /* Bytes reservados: atualmente enviados como zero, talvez disponíveis para futuras informações/flags. */
	      TxData[6] = 0x00;
	      TxData[7] = 0x00;

      /* Se nenhuma mailbox estiver livre, a tentativa de enviar o terceiro quadro também é pulada. */
	      if (HAL_CAN_GetTxMailboxesFreeLevel(&hcan) > 0) {
	          HAL_CAN_AddTxMessage(&hcan, &TxHeader, TxData, &TxMailbox);
	      }
	  }
  }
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
  /* Tempo de aquisição por canal. Valores altos ajudam sinais com impedância maior, mas aumentam o tempo da sequência. */
  sConfig.SamplingTime = ADC_SAMPLETIME_239CYCLES_5;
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
  /* Percorre os dez sensores/canais: sensor varia de 0 até 9. */
	for(int sensor = 0; sensor < 10; sensor++){
  /* Para cada canal, recupera suas doze amostras distribuídas ao longo do buffer. */
		for(int amostra = 0; amostra < 12; amostra++){
  /*
   * O ADC escreve os canais intercalados: [canal0, canal1, ... canal9, canal0, ...].
   * 10 * amostra avança para a sequência seguinte; + sensor seleciona a posição do canal nela.
   * Exemplo: sensor=3, amostra=2 -> start + 20 + 3.
   */
			MatrizSensores[sensor][amostra] = adc_buffer[start + 10 * amostra + sensor];
		}
	}
  /* Com a matriz preenchida, calcula um valor filtrado por entrada. */
	FiltrarSensores();
}

/* Aplica o filtro selecionado individualmente a cada sensor. Não converte contagens ADC para unidades físicas. */
void FiltrarSensores(void){
    /* Índices de 0 a 9 correspondem aos dez canais configurados no ADC. */
    for(int sensor = 0; sensor < 10; sensor++){
        /* switch escolhe um entre os algoritmos configurados no vetor config_filtros. */
        switch(config_filtros[sensor]){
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

            /* Proteção: se o vetor receber um valor de enum inesperado, usa média simples. */
            default:
                sensores_prontos[sensor] = MediaSimples(sensor);
                break;
        }
    }
    /* Publica os resultados ao loop principal. A flag não guarda quantos blocos estão pendentes. */
    flag_dados_prontos = 1;
}

/* Retorna a média aritmética das 12 amostras do sensor indicado. */
uint16_t MediaSimples(uint8_t sensor){
    /* uint32_t evita overflow ao somar doze leituras ADC, antes de dividir. */
    uint32_t soma = 0;
    /* Soma todas as amostras do bloco atual. i é o índice da amostra (0..11). */
    for(int i = 0; i < 12; i++){
        soma += MatrizSensores[sensor][i];
    }
    /* Divisão inteira descarta a parte fracionária; o resultado volta a ser uma contagem ADC. */
    return soma / 12;
}

/* Média truncada: ordena 12 amostras, ignora extremos e calcula a média das oito centrais. */
uint16_t MediaTruncada(uint8_t sensor) {
    /* Cópia local para ordenar sem destruir a matriz original de amostras. */
    uint16_t copia[12];
    uint16_t temp;

    /* Copia as 12 amostras do sensor para o vetor temporário. */
    for(int i = 0; i < 12; i++) {
        copia[i] = MatrizSensores[sensor][i];
    }

    /* Bubble sort (ordenação por bolha): percorre repetidamente os vizinhos e troca quando estão fora de ordem. */
    for(int i = 0; i < 11; i++) {
    /* Após cada passagem, um dos maiores valores restantes fica na posição final. */
        for(int j = 0; j < 11 - i; j++) {
            /* Se o elemento atual é maior que o seguinte, os dois estão na ordem errada. */
            if(copia[j] > copia[j + 1]) {
                /* Variável temporária necessária para trocar dois valores sem perder nenhum deles. */
                temp = copia[j];
                copia[j] = copia[j + 1];
                copia[j + 1] = temp;
            }
        }
    }

    /* Depois de ordenar, os índices 0 e 1 são os dois menores; 10 e 11 são os dois maiores. */
    uint32_t soma = 0;
    /* Soma os elementos 2,3,...,9: exatamente oito valores centrais (limites de C: o 10 não é incluído). */
    for(int i = 2; i < 10; i++) {
        soma += copia[i];
    }

    /* Soma de oito valores dividida por 8. Deslocar à direita um bit divide por 2; >> 3 divide por 8. */
    return (uint16_t)(soma >> 3);
}

/* Média + limitador de variação (slew rate). Útil quando mudanças bruscas são fisicamente improváveis ou indesejadas. */
uint16_t SlewRateLimiter(uint8_t sensor) {
    /* Acumula as doze amostras, como em MediaSimples. */
    uint32_t soma = 0;
    for(int i = 0; i < 12; i++){
        soma += MatrizSensores[sensor][i];
    }
    /* A média das 12 amostras é o valor novo desejado antes de limitar a variação. */
    uint16_t nova_leitura = soma / 12;

    /* Usa a última saída filtrada como referência, não a última amostra bruta. */
    uint16_t valor_anterior = sensores_prontos[sensor];

    /* Valor zero é usado como indicador de “ainda sem valor anterior”. Se zero for uma leitura real,
     * esta condição também será verdadeira e o limitador será ignorado nesse bloco. */
    if(valor_anterior == 0) return nova_leitura;

    /* Diferença assinada entre a nova média e o valor anterior. int32_t evita underflow de uint16_t ao subtrair. */
    int32_t delta = (int32_t)nova_leitura - (int32_t)valor_anterior;

    /* Se o sinal subiu mais do que o limite, avança somente MAX_SLEW_STEP contagens. */
    if (delta > MAX_SLEW_STEP) {
    /* Retorna o valor anterior acrescido do passo máximo permitido. */
        return valor_anterior + MAX_SLEW_STEP;
    }
    /* Se o sinal caiu mais do que o limite, também restringe a queda ao mesmo tamanho de passo. */
    else if (delta < -MAX_SLEW_STEP) {
    /* Como o ramo só entra quando delta < -MAX_SLEW_STEP, a subtração não deveria ficar negativa para leituras válidas. */
        return valor_anterior - MAX_SLEW_STEP;
    }

    /* Se a diferença está dentro do limite, aceita a média calculada sem modificação. */
    return nova_leitura;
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
 * - O trabalho de filtragem é executado nos callbacks do DMA, geralmente dentro de interrupção. Avalie o tempo de execução
 *   para garantir que a CPU termine antes de o DMA voltar a sobrescrever a metade do buffer que está sendo processada.
 * - flag_dados_prontos é uma flag, não uma fila nem um mecanismo de exclusão mútua; um novo bloco pode atualizar os dados
 *   enquanto o loop principal monta os quadros. Para consistência estrita, considere buffer duplo/índice de versão ou cópia atômica.
 * - MAX_SLEW_STEP limita a mudança por bloco de 12 amostras; sua taxa por segundo depende da frequência efetiva do TIM3.
 * - A frequência exata de amostragem depende do clock real do timer e dos divisores. Use a fórmula comentada em MX_TIM3_Init.
 */
