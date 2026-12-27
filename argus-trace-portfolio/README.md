<p align="center">
  <img src="../argus-portfolio/docs/assets/argus-logo.png" alt="Argus" width="480" />
</p>

# Argus Trace

**Agente de IA que responde perguntas em linguagem natural sobre uma base operacional e desenha a teia de vínculos entre pessoas.**

![Python](https://img.shields.io/badge/Python-3.14-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-async-009688?logo=fastapi&logoColor=white)
![Claude](https://img.shields.io/badge/LLM-Claude%20Haiku%20%7C%20tool%20calling-D97757)
![pgvector](https://img.shields.io/badge/PostgreSQL%2016-pgvector%20%7C%20pg__trgm-4169E1?logo=postgresql&logoColor=white)
![Status](https://img.shields.io/badge/status-em%20produ%C3%A7%C3%A3o-brightgreen)
![Licença](https://img.shields.io/badge/licen%C3%A7a-propriet%C3%A1ria-red)

O Argus Trace faz parte do [Argus AI](../argus-portfolio/), um sistema de apoio operacional para equipes de patrulhamento. Esta é uma pasta de portfólio: o código completo é privado. Aqui estão a arquitetura, as decisões, a avaliação e uma seleção do código de IA.

> **Software proprietário.** Publicado apenas para demonstração: a leitura é
> permitida; o uso, a cópia e a redistribuição não (ver [LICENSE](LICENSE)).

## O problema

A base guardava pessoas, abordagens, veículos, fotos, observações e boletins, mas não dava para **perguntar** nada a ela. Uma pergunta como esta exigia várias consultas manuais:

> "Existe conexão entre A e B? Teve droga no caminho? São do mesmo bairro? Usaram o mesmo veículo?"

## Arquitetura

```mermaid
flowchart TD
    M["Mensagem ou foto"] --> R["Roteador determinístico"]
    R -->|padrão claro| S["SQL + pg_trgm"]
    R -->|foto| F["InsightFace + pgvector 512d"]
    R -->|pergunta aberta| L["LLM com tool calling<br/>12 ferramentas só de leitura"]
    L --> T["SQL · grafo BFS · busca híbrida 384d"]
    T -->|"tabelas pequenas, pessoas como P1, P2"| L
    L --> V["Validação de citações no código"]
    S --> O["Resposta com fontes + grafo"]
    F --> O
    V --> O
```

O modelo **orquestra**. Ele escolhe quais buscas rodar e em que ordem. Ele não executa SQL, não grava nada e não é a fonte da verdade.

## Engenharia de IA neste projeto

| Tema | O que foi feito | Onde ver |
|---|---|---|
| **Agente / tool calling** | Laço próprio, até 8 rodadas e 30 s por pergunta, resposta parcial no estouro | [`trace_ia_laco.py`](code-samples/trace_ia_laco.py), [`trace_ia_catalogo.py`](code-samples/trace_ia_catalogo.py) |
| **Grounding** | Cada afirmação cita registros; fonte que nenhuma ferramenta devolveu é descartada | [`trace_ia_citacao.py`](code-samples/trace_ia_citacao.py) |
| **Privacidade** | Pessoas viram códigos por conversa antes de chegar ao modelo | [`trace_ia_pseudonimo.py`](code-samples/trace_ia_pseudonimo.py) |
| **Prompt injection** | Texto livre do banco vai delimitado como dado não confiável | [`trace_ia_texto.py`](code-samples/trace_ia_texto.py) |
| **LLMOps** | Teto mensal de US$ 10, cota de 30 perguntas por usuário por dia, queda sem erro quando a IA falha | [`trace_ia_guarda.py`](code-samples/trace_ia_guarda.py) |
| **Recuperação** | `pg_trgm` + embeddings locais multilíngues no pgvector | [decisões](docs/decisoes.md) |
| **Evals** | 50 perguntas sintéticas, metas registradas antes da rodada, comparação entre modelos | [avaliação](docs/avaliacao.md) |

## Três coisas que aprendi

1. **A medição achou um defeito de produto.** A busca de nomes trazia parecidos demais e o agente perguntava "qual deles?" sem precisar. Corrigido, a escolha certa de ferramentas em perguntas compostas foi de 40% para 100% no Haiku.
2. **O modelo maior não foi melhor.** Nesta tarefa, o Sonnet custou 18 vezes mais que o Haiku e não acertou mais.
3. **Ferramenta não deve oferecer filtro de campo vazio.** "Quantos carros?" respondia zero porque o agente filtrava por um campo que nenhuma tela preenchia.

## Documentos

- [Decisões de arquitetura e o que mudou no caminho](docs/decisoes.md)
- [Avaliação: método, números e limites](docs/avaliacao.md)
- [Código selecionado](code-samples/) (trechos de leitura, não é um projeto executável)

## Autor

[Alex Abud](https://www.linkedin.com/in/alexmabud/), requisitos, arquitetura, implementação e operação. O desenvolvimento usou um assistente de IA (Claude Code) dentro de um processo com especificação, testes primeiro, verificação e revisão.
