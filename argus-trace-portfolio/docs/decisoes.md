# Decisões de arquitetura

## Decisões

| Decisão | Por quê | Alternativa descartada |
|---|---|---|
| Roteamento em cascata: foto, depois regras e SQL, por último o LLM | Custo zero na busca simples e a busca continua se a IA cair | Mandar tudo ao modelo |
| Tool calling com filtros em lista fechada | Pergunta composta exige várias buscas, sem dar SQL livre | Text-to-SQL |
| Poucas ferramentas gerais e combináveis | Cobrem perguntas que ninguém previu | Uma ferramenta por pergunta |
| Laço de ferramentas no próprio servidor | Controle de tempo, rodadas, custo e auditoria | Agente gerenciado pelo provedor |
| Citação validada pelo código | Não depender do modelo para não inventar | Confiar no prompt |
| Grafo calculado no código; o LLM só destaca nós | O modelo não consegue inventar uma ligação | Pedir o grafo ao modelo |
| Pseudonimização e máscara de dados pessoais | Minimização (LGPD) | Enviar nomes reais |
| Embeddings locais, pgvector com índice HNSW | Texto não sai do servidor para ser indexado; um banco só | API de embeddings, banco vetorial externo |
| Reconhecimento facial no próprio servidor | Biometria é dado sensível | Modelo multimodal externo |
| Conversa efêmera no Redis | Não acumular histórico sensível | Tabela de histórico |
| LLM atrás de uma interface (`LLMClient`) | Trocar de modelo por configuração e testar sem chamar a API | SDK espalhado pelo código |

## O que mudou no caminho

| Antes | Depois | Por quê |
|---|---|---|
| Esperar a migração do frontend para Next.js | Construir no frontend atual | A migração não tinha acontecido e travava o projeto |
| Um módulo para navegar o grafo | Um chat como porta de busca, com o grafo dentro | O valor estava em perguntar, não só em navegar |
| Caminho no banco com CTE recursiva | BFS em Python com consultas em lote | Freios de tempo e de nós, com resposta parcial |
| Citar um nome no texto criava vínculo | Só a marcação explícita com `@` cria | Nome ou apelido comum gera vínculo falso |
| Contagem devolvia só o número | Abre o painel com os registros contados, sem gastar IA a mais | O uso real mostrou que o número sozinho não bastava |
| Filtro de veículo por tipo | Filtro removido | Nenhuma tela preenchia o campo e a contagem dava zero |
| Modo estrito em todas as ferramentas | Só na resposta final | Limite da API para parâmetros opcionais |
| Texto do banco enviado solto ao modelo | Delimitado como dado não confiável | Defesa contra prompt injection indireto |
