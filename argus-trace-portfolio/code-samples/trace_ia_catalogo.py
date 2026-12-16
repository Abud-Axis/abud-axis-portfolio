"""Núcleo do catálogo de ferramentas de leitura da IA do Trace (tarefa 16).

A IA não executa nada: ela escolhe uma ferramenta e manda argumentos; quem executa é o código do
servidor, que antes valida tudo. O catálogo guarda as ferramentas (nome, descrição, parâmetros e
executor), entrega à IA o esquema JSON de cada uma e confere os argumentos recebidos. NUNCA
importa FastAPI.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Final, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.usuario import Usuario
from app.schemas.trace import CaminhoResponse, VizinhancaResponse
from app.services.trace_ia_llm import DefinicaoFerramenta
from app.services.trace_ia_pseudonimo import Pseudonimizador

#: Teto de linhas de qualquer resposta de ferramenta (a IA recebe tabelas pequenas).
LIMITE_LINHAS = 20


class ErroFerramentaError(Exception):
    """Erro que a IA pode ler e corrigir (ferramenta ou argumento inválido), nunca um 500."""


class ParametrosFerramenta(BaseModel):
    """Base dos parâmetros de uma ferramenta: recusa qualquer campo que não esteja declarado."""

    model_config = ConfigDict(extra="forbid")


#: Tipos de lista que o servidor sabe montar (e paginar) a partir de uma contagem da IA.
TIPO_LISTA_PESSOAS: Final = "ia_pessoas"
TIPO_LISTA_ABORDAGENS: Final = "ia_abordagens"
TIPO_LISTA_VEICULOS: Final = "ia_veiculos"


class ListaDaContagem(BaseModel):
    """O filtro de uma contagem, guardado para o SERVIDOR listar os mesmos registros.

    Nada disso vai à IA. Os filtros já estão resolvidos (ids de localidade e de pessoa, datas em
    texto), então a lista e o "ver mais" repetem exatamente o que foi contado, sem nova IA.

    Attributes:
        tipo: ``ia_pessoas`` (cartões de pessoa), ``ia_abordagens`` (cartões de abordagem) ou
            ``ia_veiculos`` (cartões de veículo).
        filtros: Filtros resolvidos, em tipos simples (cabem no Redis como JSON).
        total: Quantos registros a contagem encontrou.
    """

    tipo: Literal["ia_pessoas", "ia_abordagens", "ia_veiculos"]
    filtros: dict[str, Any]
    total: int


class ResultadoFerramenta(BaseModel):
    """Tabela pequena devolvida por uma ferramenta.

    Attributes:
        colunas: Nomes das colunas.
        linhas: Linhas da tabela (no máximo ``LIMITE_LINHAS``).
        total: Quantas linhas existiriam sem o corte.
        cortado: True quando havia mais linhas do que o teto e algumas ficaram de fora.
        avisos: Limites da resposta que a IA deve repassar (ex.: registros que não entram por
            falta de dado), para não afirmar mais do que os dados mostram.
        teia: Só no ``caminho`` e na ``vizinhanca``: o grafo real (pessoas com nome e vínculos)
            para o SERVIDOR montar a resposta ``grafo``. Fica fora de ``model_dump``
            (``exclude``): a IA nunca o recebe, pois leva nomes reais.
        tipos_filtrados: Só na ``vizinhanca``: os tipos de vínculo pedidos; None = todos.
        lista: Só nas consultas de abordagens, pessoas e veículos com resultado suficiente (1+ na
            contagem, 2+ na lista): o filtro para o SERVIDOR montar o painel com os mesmos
            registros. Fora de ``model_dump``.
    """

    colunas: list[str]
    linhas: list[list[Any]]
    total: int
    cortado: bool = False
    avisos: list[str] = []
    teia: CaminhoResponse | VizinhancaResponse | None = Field(default=None, exclude=True)
    tipos_filtrados: list[str] | None = Field(default=None, exclude=True)
    lista: ListaDaContagem | None = Field(default=None, exclude=True)

    @classmethod
    def de_linhas(cls, colunas: list[str], linhas: list[list[Any]]) -> "ResultadoFerramenta":
        """Monta a tabela a partir das linhas calculadas pelo executor.

        Args:
            colunas: Nomes das colunas.
            linhas: Todas as linhas calculadas.

        Returns:
            A tabela pronta para a IA.
        """
        return cls(colunas=colunas, linhas=linhas, total=len(linhas))


@dataclass
class ContextoFerramenta:
    """O que um executor precisa saber da conversa em andamento.

    Attributes:
        db: Sessão do banco (só leitura nas ferramentas).
        usuario: Quem está conversando (define o que pode ser visto).
        pseudonimos: Mapa de códigos ("P1") da conversa.
    """

    db: AsyncSession
    usuario: Usuario
    pseudonimos: Pseudonimizador


@dataclass(frozen=True)
class Ferramenta:
    """Uma ferramenta que a IA pode chamar.

    Attributes:
        nome: Nome que a IA usa para chamá-la.
        descricao: Para que serve (a IA lê isto para escolher).
        parametros: Modelo Pydantic dos argumentos; vira o esquema JSON e valida a chamada.
        executor: Função assíncrona que recebe os argumentos já validados e o contexto.
        limite_linhas: Teto de linhas da resposta desta ferramenta (padrão ``LIMITE_LINHAS``);
            só ferramentas que precisam de mais (ex.: trechos de texto) declaram outro valor.
    """

    nome: str
    descricao: str
    parametros: type[ParametrosFerramenta]
    executor: Callable[[Any, ContextoFerramenta], Awaitable[ResultadoFerramenta]]
    limite_linhas: int = LIMITE_LINHAS


class Catalogo:
    """Conjunto de ferramentas oferecidas à IA.

    Attributes:
        ferramentas: Ferramentas por nome.
    """

    def __init__(self, ferramentas: list[Ferramenta]):
        """Guarda as ferramentas pelo nome.

        Args:
            ferramentas: Ferramentas do catálogo.
        """
        self.ferramentas = {f.nome: f for f in ferramentas}

    async def executar(
        self, nome: str, argumentos: dict[str, Any], contexto: ContextoFerramenta
    ) -> ResultadoFerramenta:
        """Executa uma chamada de ferramenta pedida pela IA, depois de validá-la.

        Args:
            nome: Nome da ferramenta escolhida pela IA.
            argumentos: Argumentos que a IA mandou (ainda não confiáveis).
            contexto: Conversa em andamento.

        Returns:
            A tabela produzida pelo executor, com no máximo ``limite_linhas`` linhas; se havia
            mais, ``cortado`` vem True e ``total`` guarda quantas existiam.

        Raises:
            ErroFerramentaError: Ferramenta inexistente ou argumentos fora do esquema (campo
                desconhecido, valor fora da lista fechada ou tipo errado).
        """
        ferramenta = self.ferramentas.get(nome)
        if ferramenta is None:
            validas = ", ".join(sorted(self.ferramentas))
            raise ErroFerramentaError(f"Ferramenta “{nome}” não existe. As válidas são: {validas}.")
        try:
            parametros = ferramenta.parametros.model_validate(argumentos)
        except ValidationError as erro:
            problemas = "; ".join(
                f"{'.'.join(str(parte) for parte in e['loc'])}: {e['msg']}" for e in erro.errors()
            )
            raise ErroFerramentaError(f"Argumentos inválidos para “{nome}”: {problemas}.") from erro
        resultado = await ferramenta.executor(parametros, contexto)
        if len(resultado.linhas) <= ferramenta.limite_linhas:
            return resultado
        return resultado.model_copy(
            update={
                "linhas": resultado.linhas[: ferramenta.limite_linhas],
                "total": max(resultado.total, len(resultado.linhas)),
                "cortado": True,
            }
        )

    def definicoes(self) -> list[DefinicaoFerramenta]:
        """Descreve as ferramentas no formato neutro do ``LLMClient``.

        Returns:
            Uma ``DefinicaoFerramenta`` por ferramenta; o esquema recusa campo desconhecido
            (``additionalProperties: false``). O cliente da Anthropic adapta o esquema às regras
            de ferramenta estrita.
        """
        return [
            DefinicaoFerramenta(
                nome=f.nome,
                descricao=f.descricao,
                esquema=f.parametros.model_json_schema(),
            )
            for f in self.ferramentas.values()
        ]
