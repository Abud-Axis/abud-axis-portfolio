"""Citação de fontes da IA do Trace (tarefa 17): a resposta final e a conferência das fontes.

A IA entrega a resposta como uma lista de afirmações, cada uma com as fontes que a sustentam. O
código confere que cada fonte citada apareceu de verdade no resultado de alguma ferramenta e
descarta o que não tem fonte válida: a IA não consegue inventar um registro. NUNCA importa FastAPI.
"""

import re
from collections.abc import Iterable
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.services.trace_ia_catalogo import ResultadoFerramenta
from app.services.trace_ia_llm import DefinicaoFerramenta
from app.services.trace_ia_pseudonimo import PADRAO_CODIGO

#: Nome da "ferramenta" pela qual a IA entrega a resposta final (não executa nada: é o formato).
NOME_ENTREGA = "entregar_resposta"

#: Uma fonte inteira no formato ``tipo:número`` (ex.: ``ocorrencia:9``, ``pessoa_observacao:5``).
_FONTE_COMPLETA = re.compile(r"^[a-z_]+:\d+$")

#: Colunas cujo valor já é uma fonte no formato ``tipo:número``.
_COLUNAS_DE_FONTE = {"fonte"}

#: Colunas cujo valor é o número de uma abordagem (a fonte citável é ``abordagem:número``).
_COLUNAS_DE_ABORDAGEM = {"abordagem"}

#: Colunas cujo valor é a placa de um veículo (a fonte citável é ``placa:PLACA``).
_COLUNAS_DE_PLACA = {"placa"}

#: Colunas que trazem códigos de pessoa ("P1"), sozinhos ou em lista separada por vírgula.
_COLUNAS_DE_CODIGO = {"pessoa", "pessoas", "vizinho", "de", "para"}

#: Parte do prompt de sistema que ensina a IA a entregar a resposta e a citar fontes. Os formatos
#: citados aqui são exatamente os que ``fontes_do_resultado`` produz (há teste que confere).
REGRAS_DE_CITACAO = (
    f"Você NUNCA escreve a resposta como texto solto: termine SEMPRE chamando {NOME_ENTREGA}. "
    "Cada afirmação leva em 'fontes' os identificadores copiados EXATAMENTE dos resultados das "
    "ferramentas: o código da pessoa (ex.: P1), 'abordagem:N', 'ocorrencia:N', "
    "'pessoa_observacao:N', 'pessoa:N' (valores da coluna 'fonte', ou da coluna 'abordagem' como "
    "'abordagem:N'), 'placa:PLACA' (coluna 'placa') e 'contagem:N' (coluna 'fonte' de uma "
    "consulta de contagem). Não invente identificadores nem cite "
    "fonte que nenhuma ferramenta devolveu nesta pergunta: a afirmação será descartada. Se as "
    f"ferramentas não trouxerem nada que sustente a resposta, chame {NOME_ENTREGA} com a lista "
    "de afirmações vazia. Se a pergunta NÃO PUDER ser respondida com as ferramentas (o sistema "
    "não guarda esse dado, ou a combinação pedida não é suportada), chame "
    f"{NOME_ENTREGA} com afirmações vazias e 'nao_consigo' dizendo em uma frase o que você "
    "não consegue responder e por quê, sem citar pessoas e sem inventar."
)


def _e_codigo(fonte: str) -> bool:
    """Diz se a fonte é um código de pessoa inteiro (``P1``).

    Args:
        fonte: Fonte citável.

    Returns:
        True se for um código de pessoa.
    """
    return PADRAO_CODIGO.fullmatch(fonte) is not None


def _fontes_da_linha(celulas: dict[str, object], codigos: Iterable[str]) -> list[str]:
    """Lista as fontes citáveis de uma linha: os códigos de pessoa e as colunas de fonte.

    Args:
        celulas: Coluna → valor da linha.
        codigos: Códigos de pessoa (``P1``...) já lidos das colunas de código da linha.

    Returns:
        Fontes citáveis da linha, na ordem em que aparecem.
    """
    fontes = list(codigos)
    for coluna, valor in celulas.items():
        if coluna in _COLUNAS_DE_FONTE:
            if isinstance(valor, str) and _FONTE_COMPLETA.match(valor):
                fontes.append(valor)
        elif coluna in _COLUNAS_DE_ABORDAGEM:
            if isinstance(valor, int):
                fontes.append(f"abordagem:{valor}")
        elif coluna in _COLUNAS_DE_PLACA:
            if isinstance(valor, str) and valor:
                fontes.append(f"placa:{valor}")
    return fontes


def origens_das_fontes(resultado: ResultadoFerramenta) -> dict[str, str | None]:
    """Lista as fontes citáveis de um resultado e, de cada uma, a pessoa da mesma linha.

    A pessoa de origem (o primeiro código da linha) é o que permite montar o link da fonte
    depois (ex.: observação de ``P1`` abre as observações de P1). Só colunas conhecidas contam:
    colunas de texto livre (``trecho``) nunca são lidas, então um texto do banco que imite uma
    fonte ("ocorrencia:99") não forja citação nem origem.

    Args:
        resultado: Tabela devolvida por uma ferramenta.

    Returns:
        Fonte citável (``P1``, ``abordagem:7``, ``ocorrencia:9``, ``placa:ABC1D23``...) → código
        da pessoa de origem (o próprio código, para ``P1``), ou None se a linha não tem pessoa.
        Quando a mesma fonte aparece em várias linhas, vale a primeira linha com pessoa.
    """
    origens: dict[str, str | None] = {}
    for linha in resultado.linhas:
        celulas = {
            coluna: linha[indice] if indice < len(linha) else None
            for indice, coluna in enumerate(resultado.colunas)
        }
        codigos: list[str] = []
        for coluna, valor in celulas.items():
            if coluna in _COLUNAS_DE_CODIGO and isinstance(valor, str):
                codigos.extend(m.group(0) for m in PADRAO_CODIGO.finditer(valor))
        primeiro = codigos[0] if codigos else None
        for fonte in _fontes_da_linha(celulas, codigos):
            origem = fonte if fonte in codigos else primeiro
            if origens.get(fonte) is None:
                origens[fonte] = origem
    return origens


def fontes_do_resultado(resultado: ResultadoFerramenta) -> set[str]:
    """Lista as fontes que a IA pode citar a partir do resultado de uma ferramenta.

    Args:
        resultado: Tabela devolvida por uma ferramenta.

    Returns:
        Conjunto de fontes citáveis (as chaves de ``origens_das_fontes``).
    """
    return set(origens_das_fontes(resultado))


def donos_das_fontes(resultado: ResultadoFerramenta) -> dict[str, set[str]]:
    """Diz, de cada fonte citável, de quais pessoas ela fala (todos os códigos das suas linhas).

    Serve para conferir que a fonte sustenta a frase: uma observação da ``P2`` não prova nada
    sobre ``P1``. Uma fonte de linha sem pessoa (ex.: ``ocorrencia:9`` sozinha) fica com conjunto
    vazio e não é conferida. Como em ``origens_das_fontes``, só colunas conhecidas contam.

    Args:
        resultado: Tabela devolvida por uma ferramenta.

    Returns:
        Fonte citável → códigos de pessoa (``P1``...) de todas as linhas em que ela aparece.
    """
    donos: dict[str, set[str]] = {}
    for linha in resultado.linhas:
        celulas = {
            coluna: linha[indice] if indice < len(linha) else None
            for indice, coluna in enumerate(resultado.colunas)
        }
        codigos: set[str] = set()
        for coluna, valor in celulas.items():
            if coluna in _COLUNAS_DE_CODIGO and isinstance(valor, str):
                codigos.update(m.group(0) for m in PADRAO_CODIGO.finditer(valor))
        for fonte in _fontes_da_linha(celulas, codigos):
            donos.setdefault(fonte, set()).update({fonte} if _e_codigo(fonte) else codigos)
    return donos


#: Máximo de afirmações que a IA entrega numa resposta.
MAX_AFIRMACOES = 20


class Afirmacao(BaseModel):
    """Uma frase da resposta com as fontes que a sustentam.

    Attributes:
        texto: A afirmação, em português (códigos "P1" no lugar de nomes).
        fontes: Fontes citadas, exatamente como apareceram nos resultados das ferramentas
            (``P1``, ``abordagem:7``, ``ocorrencia:9``, ``pessoa_observacao:5``, ``placa:ABC1D23``).
    """

    model_config = ConfigDict(extra="forbid")

    texto: Annotated[str, Field(min_length=1, max_length=600)]
    fontes: list[Annotated[str, Field(min_length=1, max_length=60)]] = Field(max_length=10)


class ParametrosResposta(BaseModel):
    """Resposta final estruturada da IA (os argumentos de ``entregar_resposta``).

    Attributes:
        afirmacoes: Afirmações com fontes; lista vazia quer dizer "não encontrei no sistema".
        nao_consigo: Quando a pergunta não pode ser respondida com as ferramentas (o sistema não
            guarda o dado, ou a combinação pedida não é suportada): o que a IA não consegue
            responder e por quê, em uma frase, sem citar pessoas. Exclui ``afirmacoes``.
    """

    model_config = ConfigDict(extra="forbid")

    afirmacoes: list[Afirmacao] = Field(max_length=MAX_AFIRMACOES)
    nao_consigo: Annotated[str, Field(min_length=1, max_length=300)] | None = None

    @model_validator(mode="after")
    def _afirmar_ou_explicar(self) -> "ParametrosResposta":
        """Recusa "não consigo" junto de afirmações e explicação que cite pessoa.

        Returns:
            Os próprios parâmetros, quando a combinação é válida.

        Raises:
            ValueError: Se vieram afirmações e ``nao_consigo`` juntos, ou se a explicação
                contém um código de pessoa ("P1"): ela não tem fonte conferida.
        """
        if self.nao_consigo is not None:
            if self.afirmacoes:
                raise ValueError("use afirmacoes OU nao_consigo, nunca os dois")
            if PADRAO_CODIGO.search(self.nao_consigo):
                raise ValueError("nao_consigo não pode citar pessoas (códigos P1, P2...)")
        return self


#: Como a IA enxerga a entrega da resposta final (esquema gerado do modelo Pydantic).
DEFINICAO_RESPOSTA = DefinicaoFerramenta(
    nome=NOME_ENTREGA,
    descricao=(
        "Entrega a resposta final ao usuário. Cada afirmação traz as fontes que a sustentam, "
        "copiadas exatamente dos resultados das ferramentas. Lista vazia = não encontrei. Se a "
        "pergunta não puder ser respondida com as ferramentas, use nao_consigo (sem afirmações)."
    ),
    esquema=ParametrosResposta.model_json_schema(),
    estrita=True,
)


def _sustenta_a_frase(afirmacao: Afirmacao, donos: dict[str, set[str]]) -> bool:
    """Confere, nos dois sentidos, que as fontes e as pessoas citadas na frase se casam.

    1. Cada fonte com dono fala de alguma pessoa citada (observação de P2 não prova nada sobre P1).
    2. Cada pessoa citada aparece em ao menos uma fonte (a abordagem de P1 e P2 não prova nada
       sobre P7, e sem isso o nome real de P7 voltaria ao texto sem sustentação).

    Se a frase não cita ninguém (ex.: "houve 3 abordagens"), não há o que cruzar. Fonte sem dono
    (linha sem pessoa) não é conferida pela regra 1 e não cobre ninguém na regra 2.

    Args:
        afirmacao: Afirmação já com fontes existentes.
        donos: Fonte → códigos de pessoa de que ela fala (``donos_das_fontes``).

    Returns:
        False se alguma fonte fala só de pessoas que a frase não cita, ou se alguma pessoa
        citada não aparece em nenhuma fonte.
    """
    citados = {m.group(0) for m in PADRAO_CODIGO.finditer(afirmacao.texto)}
    if not citados:
        return True
    cobertos: set[str] = set().union(*(donos.get(fonte, set()) for fonte in afirmacao.fontes))
    fontes_falam_da_frase = all(
        not donos.get(fonte) or donos[fonte] & citados for fonte in afirmacao.fontes
    )
    return fontes_falam_da_frase and citados <= cobertos


def conferir_afirmacoes(
    resposta: ParametrosResposta,
    fontes_vistas: set[str],
    donos: dict[str, set[str]] | None = None,
) -> tuple[list[Afirmacao], int]:
    """Separa as afirmações que têm fonte válida das que a IA inventou ou deixou sem fonte.

    Uma afirmação só passa se tem ao menos uma fonte e TODAS as fontes citadas foram devolvidas
    por alguma ferramenta nesta pergunta; uma fonte inventada junto de uma verdadeira descarta
    a afirmação inteira. Com ``donos``, a fonte também precisa falar de alguma pessoa citada na
    frase (uma fonte verdadeira de P2 não sustenta uma frase só sobre P1), e cada pessoa citada
    precisa aparecer em alguma fonte.

    Args:
        resposta: Resposta estruturada entregue pela IA.
        fontes_vistas: Fontes que as ferramentas devolveram nesta pergunta.
        donos: Fonte → pessoas de que ela fala (opcional; sem ele só confere a existência).

    Returns:
        As afirmações válidas (na ordem original) e quantas foram descartadas.
    """
    validas = [
        a
        for a in resposta.afirmacoes
        if a.fontes
        and set(a.fontes) <= fontes_vistas
        and (donos is None or _sustenta_a_frase(a, donos))
    ]
    return validas, len(resposta.afirmacoes) - len(validas)
