/* ARQUIVO GERADO por tools/gerar_tabela_ntc.py: NÃO EDITE À MÃO.
 * Para mudar a curva ou os valores do circuito, edite o script e rode de novo.
 *
 * Sensor: MTE-4053 / MHPS-4053 (NTC de temperatura de água/óleo)
 * Circuito: pull-up 1000 Ω para 5.00 V, divisor 24900/33200 Ω,
 *           ADC de 12 bits com referência 3.30 V.
 * Cada linha: { contagem do ADC esperada, temperatura em °C x 10 }
 */
#ifndef TABELA_NTC_MTE4053_H
#define TABELA_NTC_MTE4053_H

#include "ntc.h"

#define NTC_MTE4053_LIMITE_CURTO   69u    /* R < 20 Ω  */
#define NTC_MTE4053_LIMITE_ABERTO  3418u  /* R > 50000 Ω */

static const PontoNTC NTC_MTE4053_PONTOS[] = {
    {  370,  1200 },   /*  120.0 °C  ~   116.7 Ω */
    {  471,  1100 },   /*  110.0 °C  ~   153.6 Ω */
    {  601,  1000 },   /*  100.0 °C  ~   205.0 Ω */
    {  773,   900 },   /*   90.0 °C  ~   280.0 Ω */
    {  972,   800 },   /*   80.0 °C  ~   380.0 Ω */
    { 1236,   700 },   /*   70.0 °C  ~   540.0 Ω */
    { 1531,   600 },   /*   60.0 °C  ~   770.0 Ω */
    { 1841,   500 },   /*   50.0 °C  ~  1100.0 Ω */
    { 2169,   400 },   /*   40.0 °C  ~  1620.0 Ω */
    { 2482,   300 },   /*   30.0 °C  ~  2430.0 Ω */
    { 2756,   200 },   /*   20.0 °C  ~  3715.0 Ω */
    { 2985,   100 },   /*   10.0 °C  ~  5870.0 Ω */
    { 3142,     0 },   /*    0.0 °C  ~  9000.0 Ω */
};

#endif /* TABELA_NTC_MTE4053_H */
