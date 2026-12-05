/**
  ******************************************************************************
  * @file    processamento.h
  * @brief   Filtro de Kalman adaptativo, slew rate independente da taxa e
  *          contagem de pulsos / frequência (wheel speed etc.).
  ******************************************************************************
  *
  * Tudo aqui trabalha em SEGUNDOS (recebe dt / taxa de amostragem medidos em
  * amostragem.c). Assim o comportamento não muda se a amostragem for alterada
  * no .ioc. Cada função guarda um estado próprio POR CANAL (0..9).
  *
  * ----------------------------------------------------------------------------
  * FILTRO DE KALMAN (FILTRO_KALMAN)
  * ----------------------------------------------------------------------------
  * Modelo: o valor real do sensor "passeia" aleatoriamente (passeio aleatório) e
  * cada bloco traz uma medida ruidosa dele (a média das 12 amostras).
  *   Predição:    P = P + Q            Q = dinamica^2 * dt   (incerteza cresce com o tempo)
  *   Correção:    K = P / (P + R)      (quanto confiar na medida nova: 0..1)
  *                x = x + K * (medida - x)
  *                P = (1 - K) * P
  * ADAPTATIVO: R (ruído da medida) não é fixo. Em cada bloco ele é estimado a
  * partir das próprias 12 amostras, pela diferença entre amostras vizinhas:
  *     var_ruido = soma((a[i] - a[i-1])^2) / (2 * (n - 1))
  *     R = var_ruido / n      (ruído da MÉDIA de n amostras)
  * Usar diferenças vizinhas (e não a variância comum) faz uma rampa lenta do sinal
  * não ser confundida com ruído. Resultado prático: com sensor limpo o filtro
  * responde rápido; quando aparece ruído, ele suaviza mais, sozinho.
  *
  * O único ajuste do usuário é a DINÂMICA (param_filtro, 1..4095), em contagens
  * do ADC por raiz de segundo: o quanto o valor REAL pode mudar. Maior = segue
  * mudanças mais rápido (filtra menos); menor = mais liso (e mais atrasado).
  *
  * ----------------------------------------------------------------------------
  * SLEW RATE (FILTRO_SLEW_RATE)
  * ----------------------------------------------------------------------------
  * param_filtro = passo máximo em contagens A CADA 10 ms. Na taxa original
  * (1200 Hz, um bloco a cada 10 ms) isso é idêntico ao passo "por bloco" das
  * versões anteriores; em outra taxa, o passo por bloco é ajustado na proporção.
  * O estado é guardado em ponto flutuante para que frações de contagem por bloco
  * se acumulem corretamente.
  *
  * ----------------------------------------------------------------------------
  * MÉDIA SIMPLES / MÉDIA TRUNCADA
  * ----------------------------------------------------------------------------
  * Funcionam com qualquer N (amostras por bloco). A truncada descarta N/6 amostras
  * de cada ponta (N = 12 -> 2 menores e 2 maiores, exatamente como sempre foi).
  *
  * ----------------------------------------------------------------------------
  * PULSOS (CONV_FREQUENCIA)
  * ----------------------------------------------------------------------------
  * As entradas só chegam ao ADC (não há entrada de timer nesses pinos), então os
  * pulsos são detectados nas próprias amostras, com um comparador com histerese:
  *   sobe para "alto"  quando a amostra >= PULSO_LIMIAR_SUBIDA
  *   desce para "baixo" quando a amostra <= PULSO_LIMIAR_DESCIDA
  * Cada subida conta um pulso. A histerese evita contar ruído perto do limiar.
  *
  * LIMITES FÍSICOS (importante):
  *  - É preciso ter pelo menos ~2 amostras em cada nível, então a maior
  *    frequência confiável é cerca de taxa/4 (1200 Hz -> ~300 Hz de pulso).
  *  - No hardware ORIGINAL, o filtro RC da entrada (14,2 kΩ com 22 nF) corta em
  *    ~500 Hz. Se o RC for alterado, esse limite muda junto.
  *
  * Saída: frequência em décimos de Hz, medida pelo tempo entre bordas (resolução
  * bem melhor que contar pulsos numa janela). Atualizada a cada ~0,25 s; sem
  * pulsos por PULSO_SEM_SINAL_S, vai a 0.
  ******************************************************************************
  */

#ifndef PROCESSAMENTO_H
#define PROCESSAMENTO_H

#include <stdint.h>

/* Limiares do comparador de pulsos, em contagens do ADC. Com o divisor 24,9k/33,2k
 * (fator 0,571) e ADC de 3,3 V:
 *   2000 contagens = 1,61 V no pino = ~2,8 V no sensor
 *   1200 contagens = 0,97 V no pino = ~1,7 V no sensor
 * Servem para sensores Hall / saída digital de 5 V. */
#define PULSO_LIMIAR_SUBIDA    2000u
#define PULSO_LIMIAR_DESCIDA   1200u
#define PULSO_JANELA_S         0.25f   /* de quanto em quanto tempo a frequência é recalculada */
#define PULSO_SEM_SINAL_S      2.0f    /* sem pulso por este tempo -> frequência 0 (mín. 0,5 Hz) */

/* Maior bloco aceito pelas médias (precisa ser >= AMOSTRAS_MAX_BLOCO de amostragem.h). */
#define PROC_MAX_AMOSTRAS      64u

/* Zera todos os estados (chamar no boot). */
void     Proc_Reiniciar(void);

/* Média das n amostras (truncando a fração, como sempre foi). */
uint16_t Proc_MediaSimples(const uint16_t *amostras, uint8_t n);

/* Média descartando n/6 amostras de cada ponta. */
uint16_t Proc_MediaTruncada(const uint16_t *amostras, uint8_t n);

/* Filtro de Kalman adaptativo sobre um bloco de n amostras. Retorna a estimativa. */
uint16_t Proc_Kalman(uint8_t canal, const uint16_t *amostras, uint8_t n, uint16_t dinamica, float dt);

/* Slew rate: limita a variação da média a `passo_10ms` contagens a cada 10 ms. */
uint16_t Proc_Slew(uint8_t canal, float media, uint16_t passo_10ms, float dt);

/* Processa um bloco de amostras brutas procurando pulsos (chamar do callback do ADC). */
void     Proc_PulsosBloco(uint8_t canal, const uint16_t *amostras, uint8_t n, float taxa_hz);

/* Frequência atual em décimos de Hz (1234 = 123,4 Hz). */
uint16_t Proc_FrequenciaDecimosHz(uint8_t canal);

#endif /* PROCESSAMENTO_H */
