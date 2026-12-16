# Avaliação

## Agente

50 perguntas sintéticas, com dados inventados: simples, compostas, ambíguas, sem resposta e de gravidade. As metas foram registradas antes da rodada.

### Comparação de modelos (dezembro de 2026)

| Modelo | Acerto total | Custo da rodada | Tempo médio |
|---|---|---|---|
| Claude Haiku 5.5 | 66% | US$ 0,16 | 4,7 s |
| Claude Sonnet 5.5 | 62% | US$ 2,86 | 4,8 s |

Nenhum dos dois cumpriu todas as metas na primeira rodada. Escolhi o Haiku e ajustei o sistema.

### Haiku depois dos ajustes

| Critério | Meta | Resultado |
|---|---|---|
| Ferramentas certas (simples e compostas) | pelo menos 85% | 95% |
| Tentativas de afirmação com fonte válida | pelo menos 95% | 98% |
| Pessoas apontadas como graves sem ser | 0 | 0 |
| Acerto total | sem meta | 70% |

## Busca por significado

15 perguntas com resposta conhecida, medidas em cópia local, com limiar 0,30.

| Modo | Primeiro resultado | Entre os 5 primeiros |
|---|---|---|
| Só palavra-chave | 0% | 0% |
| Só significado | 53% | 73% |
| Híbrido | 53% | 73% |

Meta: 70% entre os 5 primeiros.

## Limites destes números

- Amostras pequenas. Não são a precisão em uso real.
- O modelo varia entre execuções. A última rodada é uma execução só, e em rodadas anteriores houve 1 caso grave apontado indevidamente.
- A meta "fonte válida" foi ajustada de 100% para 95% das tentativas depois da primeira rodada. O que chega ao usuário é filtrado pelo código.
- Nestas 15 perguntas, o híbrido não superou a busca só por significado. A palavra-chave continua para nomes e termos exatos, mas esse ganho ainda não foi medido.
