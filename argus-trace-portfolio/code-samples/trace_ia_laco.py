"""Laço da IA do Trace (tarefa 17): conversa com o modelo e executa as ferramentas pedidas.

A IA nunca executa nada: ela pede uma ferramenta, o código valida e executa, devolve o resultado
e a IA decide o próximo passo, em até ``MAX_RODADAS`` rodadas. NUNCA importa FastAPI.
"""

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

from pydantic import ValidationError

from app.config import settings
from app.core.mascara_pii import mascarar_pii
from app.services.trace_ia_catalogo import (
    Catalogo,
    ContextoFerramenta,
    ErroFerramentaError,
    ResultadoFerramenta,
)
from app.services.trace_ia_citacao import (
    DEFINICAO_RESPOSTA,
    NOME_ENTREGA,
    Afirmacao,
    ParametrosResposta,
    conferir_afirmacoes,
    donos_das_fontes,
    fontes_do_resultado,
)
from app.services.trace_ia_ferramentas import NOME_RESOLVER_PESSOA
from app.services.trace_ia_llm import (
    ChamadaFerramenta,
    LLMClient,
    LLMTempoEsgotadoError,
    RespostaLLM,
    custo_usd,
)

#: Máximo de idas ao modelo numa pergunta (cada ida é uma rodada).
logger = logging.getLogger("argus")

MAX_RODADAS = 8

#: Quantas ferramentas o laço executa numa mesma rodada; as demais voltam à IA como erro, para ela
#: pedir de novo só o que precisa (limita carga no banco e custo de entrada nas rodadas seguintes).
MAX_FERRAMENTAS_POR_RODADA = 6


class Auditor(Protocol):
    """Quem grava no audit log (o ``AuditService`` cumpre esta interface)."""

    async def log(
        self,
        usuario_id: int | None,
        acao: str,
        recurso: str,
        recurso_id: int | None = None,
        detalhes: dict | None = None,
        ip_address: str | None = None,
        user_agent: str | None = None,
    ) -> None:
        """Registra uma ação de auditoria.

        Args:
            usuario_id: Quem fez a ação.
            acao: Tipo de ação.
            recurso: Tipo de recurso.
            recurso_id: Identificador do recurso.
            detalhes: Detalhes da ação.
            ip_address: IP da requisição.
            user_agent: User-Agent da requisição.
        """
        ...


@dataclass(frozen=True)
class Auditoria:
    """Com quem e de onde o laço registra as ações no audit log.

    Attributes:
        servico: Quem grava (``AuditService``).
        usuario_id: Usuário que fez a pergunta.
        ip_address: IP da requisição.
        user_agent: User-Agent da requisição.
    """

    servico: Auditor
    usuario_id: int | None
    ip_address: str | None = None
    user_agent: str | None = None


def _mascarar(valor: Any) -> Any:
    """Mascara CPF e telefone de todo texto dentro de um valor (texto, lista ou dicionário).

    Args:
        valor: Argumento de ferramenta, como a IA o mandou.

    Returns:
        O mesmo valor, com os textos mascarados e limitados a 200 caracteres.
    """
    if isinstance(valor, str):
        return mascarar_pii(valor)[:200]
    if isinstance(valor, list):
        return [_mascarar(item) for item in valor]
    if isinstance(valor, dict):
        return {str(chave)[:60]: _mascarar(item) for chave, item in valor.items()}
    return valor


@dataclass
class Achado:
    """O que uma ferramenta devolveu durante a pergunta.

    Attributes:
        ferramenta: Nome da ferramenta executada.
        resultado: Tabela que ela devolveu.
    """

    ferramenta: str
    resultado: ResultadoFerramenta


@dataclass
class ResultadoLaco:
    """O que o laço devolveu ao terminar.

    Texto livre do modelo nunca entra aqui: só afirmações com fonte conferida.

    Attributes:
        motivo: ``resposta`` (há afirmações válidas), ``nao_encontrado`` (nenhuma sobrou, ou a
            IA não entregou resposta estruturada), ``parcial`` (rodadas ou tempo acabaram) ou
            ``pergunta_acompanhamento`` (o nome casou com mais de uma pessoa: o usuário escolhe) ou
            ``sem_resposta`` (a IA explicou que as ferramentas não respondem a pergunta).
        afirmacoes: Afirmações cujas fontes todas foram devolvidas por ferramentas.
        descartadas: Quantas afirmações da IA foram descartadas por fonte inválida ou ausente.
        rodadas: Quantas idas ao modelo foram feitas.
        achados: Resultados das ferramentas executadas (base do ``parcial``).
        candidatas: Em ``pergunta_acompanhamento``, os ``id`` das pessoas que o nome pode ser.
        explicacao: Em ``sem_resposta``, o que a IA não consegue responder e por quê.
        tokens_entrada: Tokens lidos pelo modelo em todas as rodadas.
        tokens_saida: Tokens escritos pelo modelo em todas as rodadas.
        custo_usd: Gasto em dólares da pergunta, pelos preços da configuração.
        motivo_parcial: Em ``parcial``, o freio que parou o laço: ``tempo`` (prazo da pergunta),
            ``rodadas`` (limite de idas ao modelo) ou ``gasto`` (teto de tokens).
    """

    motivo: Literal[
        "resposta", "nao_encontrado", "parcial", "pergunta_acompanhamento", "sem_resposta"
    ]
    afirmacoes: list[Afirmacao]
    descartadas: int
    rodadas: int
    achados: list[Achado]
    candidatas: list[int] = field(default_factory=list)
    explicacao: str | None = None
    tokens_entrada: int = 0
    tokens_saida: int = 0
    custo_usd: float = 0.0
    motivo_parcial: Literal["tempo", "rodadas", "gasto"] | None = None


@dataclass
class _Estado:
    """Progresso do laço, guardado fora da corrida para sobreviver a um estouro de tempo.

    Attributes:
        rodadas: Idas ao modelo concluídas.
        achados: Resultados das ferramentas executadas até agora.
        fontes: Fontes citáveis devolvidas pelas ferramentas até agora.
        tokens_entrada: Tokens lidos pelo modelo até agora.
        tokens_saida: Tokens escritos pelo modelo até agora.
        custo_usd: Gasto em dólares até agora.
    """

    rodadas: int = 0
    achados: list[Achado] = field(default_factory=list)
    fontes: set[str] = field(default_factory=set)
    tokens_entrada: int = 0
    tokens_saida: int = 0
    custo_usd: float = 0.0

    def somar(self, resposta: RespostaLLM) -> float:
        """Soma os tokens e o custo de uma ida ao modelo.

        Args:
            resposta: Resposta recém-recebida do modelo.

        Returns:
            O custo em dólares só desta ida ao modelo.
        """
        self.tokens_entrada += resposta.tokens_entrada
        self.tokens_saida += resposta.tokens_saida
        custo = custo_usd(resposta)
        self.custo_usd += custo
        return custo

    def estourou_o_teto(self) -> bool:
        """Diz se a pergunta já passou do teto de tokens.

        Returns:
            True se os tokens somados ultrapassam ``TRACE_IA_MAX_TOKENS_PERGUNTA``.
        """
        return (self.tokens_entrada + self.tokens_saida) > settings.TRACE_IA_MAX_TOKENS_PERGUNTA

    def parcial(self, motivo: Literal["tempo", "rodadas", "gasto"]) -> ResultadoLaco:
        """Monta o resultado ``parcial`` com o que já foi achado.

        Args:
            motivo: Freio que parou o laço.

        Returns:
            Resultado sem afirmações, com os achados das ferramentas.
        """
        return ResultadoLaco("parcial", [], 0, self.rodadas, self.achados, motivo_parcial=motivo)


class LacoIA:
    """Orquestra a conversa entre o modelo e as ferramentas do catálogo.

    Attributes:
        llm: Cliente do modelo (real ou falso).
        catalogo: Ferramentas que a IA pode pedir.
        sistema: Regras (prompt de sistema) enviadas ao modelo.
    """

    def __init__(
        self,
        llm: LLMClient,
        catalogo: Catalogo,
        sistema: str,
        auditoria: Auditoria | None = None,
    ):
        """Guarda as peças do laço.

        Args:
            llm: Cliente do modelo.
            catalogo: Ferramentas disponíveis.
            sistema: Regras enviadas ao modelo em toda rodada.
            auditoria: Onde registrar as ferramentas acionadas e as perguntas sem resposta;
                sem ela, nada é registrado.
        """
        self.auditoria = auditoria
        self.llm = llm
        self.catalogo = catalogo
        self.sistema = sistema

    async def executar(
        self,
        pergunta: str,
        contexto: ContextoFerramenta,
        ao_gastar: Callable[[float], Awaitable[None]] | None = None,
    ) -> ResultadoLaco:
        """Roda o laço até a IA terminar ou as rodadas acabarem.

        Args:
            pergunta: Frase do usuário.
            contexto: Conversa em andamento (usada pelas ferramentas).
            ao_gastar: Chamada com o custo (US$) de cada ida ao modelo, logo depois dela. Assim o
                gasto é contado mesmo se uma rodada seguinte falhar. Se ela própria falhar, o
                erro vai para o log (só o tipo) e a pergunta segue.

        Returns:
            O resultado do laço: ``resposta`` (afirmações com fonte conferida),
            ``nao_encontrado`` (nenhuma afirmação válida) ou ``parcial`` (rodadas ou tempo
            ``TRACE_IA_LACO_SEGUNDOS`` acabaram; traz só o que as ferramentas acharam).
        """
        estado = _Estado()
        prazo = asyncio.timeout(settings.TRACE_IA_LACO_SEGUNDOS)
        try:
            async with prazo:
                resultado = await self._rodar(pergunta, contexto, estado, prazo, ao_gastar)
        except TimeoutError:
            if not prazo.expired():
                raise
            resultado = estado.parcial("tempo")
        except LLMTempoEsgotadoError:
            resultado = estado.parcial("tempo")
        resultado.tokens_entrada = estado.tokens_entrada
        resultado.tokens_saida = estado.tokens_saida
        resultado.custo_usd = estado.custo_usd
        return resultado

    async def _rodar(
        self,
        pergunta: str,
        contexto: ContextoFerramenta,
        estado: "_Estado",
        prazo: asyncio.Timeout,
        ao_gastar: Callable[[float], Awaitable[None]] | None = None,
    ) -> ResultadoLaco:
        """Faz as rodadas, anotando o progresso em ``estado`` (para o caso de o prazo estourar).

        Args:
            pergunta: Frase do usuário.
            contexto: Conversa em andamento.
            estado: Texto e rodadas até agora (lido por ``executar`` se o tempo acabar).
            prazo: Cronômetro da pergunta inteira; diz quanto tempo ainda sobra.
            ao_gastar: Quem é avisado do custo de cada rodada (ver ``executar``).

        Returns:
            ``fim`` se a IA terminou, ``parcial`` se as rodadas acabaram.
        """
        # O que o usuário digitou também é protegido: CPF e telefone nunca vão à IA.
        mensagens: list[dict[str, Any]] = [{"role": "user", "content": mascarar_pii(pergunta)}]
        ferramentas = [*self.catalogo.definicoes(), DEFINICAO_RESPOSTA]
        while estado.rodadas < MAX_RODADAS and not estado.estourou_o_teto():
            restante = (prazo.when() or 0.0) - asyncio.get_running_loop().time()
            resposta = await self.llm.responder(
                self.sistema, mensagens, ferramentas, tempo_limite=max(restante, 0)
            )
            estado.rodadas += 1
            custo = estado.somar(resposta)
            if ao_gastar is not None:
                try:
                    await ao_gastar(custo)
                except Exception as erro:
                    logger.error("trace_ia: falha ao registrar o gasto (%s)", type(erro).__name__)
            if resposta.motivo_parada != "ferramenta":
                # Texto solto não tem fonte conferida: nunca vira resposta.
                return ResultadoLaco("nao_encontrado", [], 0, estado.rodadas, estado.achados)
            mensagens.append({"role": "assistant", "content": resposta.conteudo_bruto})
            blocos: list[dict] = []
            executadas_na_rodada = 0
            for chamada in resposta.chamadas:
                if chamada.nome == NOME_ENTREGA:
                    entrega = self._conferir_entrega(chamada, estado)
                    if isinstance(entrega, ResultadoLaco):
                        if entrega.motivo == "sem_resposta":
                            await self._auditar_sem_resposta(pergunta, entrega)
                        return entrega
                    blocos.append(entrega)
                    continue
                if executadas_na_rodada >= MAX_FERRAMENTAS_POR_RODADA:
                    blocos.append(
                        {
                            "type": "tool_result",
                            "tool_use_id": chamada.id,
                            "content": (
                                f"Limite de {MAX_FERRAMENTAS_POR_RODADA} ferramentas por rodada: "
                                "esta não foi executada. Peça de novo só o que ainda precisa."
                            ),
                            "is_error": True,
                        }
                    )
                    continue
                executadas_na_rodada += 1
                antes = len(estado.achados)
                blocos.append(await self._executar(chamada, contexto, estado))
                if chamada.nome == NOME_RESOLVER_PESSOA and len(estado.achados) > antes:
                    ambigua = await self._perguntar_se_ambigua(estado, contexto)
                    if ambigua is not None:
                        return ambigua
            mensagens.append({"role": "user", "content": blocos})
        return estado.parcial("gasto" if estado.estourou_o_teto() else "rodadas")

    async def _auditar_ferramenta(
        self, chamada: ChamadaFerramenta, resultado: ResultadoFerramenta | None
    ) -> None:
        """Registra no audit log uma ferramenta acionada pela IA (mesmo a que falhou).

        Args:
            chamada: Pedido da IA (nome e argumentos, que podem ter PII digitada pelo usuário).
            resultado: Tabela devolvida, ou None se a chamada foi recusada (erro).
        """
        if self.auditoria is None:
            return
        await self.auditoria.servico.log(
            usuario_id=self.auditoria.usuario_id,
            acao="TRACE_FERRAMENTA",
            recurso="trace_ia",
            detalhes={
                "ferramenta": chamada.nome[:100],
                "argumentos": _mascarar(chamada.argumentos),
                "linhas": None if resultado is None else len(resultado.linhas),
                "erro": resultado is None,
            },
            ip_address=self.auditoria.ip_address,
            user_agent=self.auditoria.user_agent,
        )

    async def _auditar_sem_resposta(self, pergunta: str, resultado: ResultadoLaco) -> None:
        """Registra a pergunta que as ferramentas não conseguem responder.

        O dono usa isto para ver o que os usuários perguntam e o catálogo ainda não cobre.

        Args:
            pergunta: Frase do usuário (CPF e telefone são mascarados antes de gravar).
            resultado: Resultado ``sem_resposta`` com a explicação da IA.
        """
        if self.auditoria is None:
            return
        await self.auditoria.servico.log(
            usuario_id=self.auditoria.usuario_id,
            acao="TRACE_SEM_RESPOSTA",
            recurso="trace_ia",
            detalhes={
                "frase": mascarar_pii(pergunta.strip()),
                "explicacao": mascarar_pii(resultado.explicacao or ""),
            },
            ip_address=self.auditoria.ip_address,
            user_agent=self.auditoria.user_agent,
        )

    @staticmethod
    async def _perguntar_se_ambigua(
        estado: "_Estado", contexto: ContextoFerramenta
    ) -> ResultadoLaco | None:
        """Se a última busca por nome achou mais de uma pessoa, monta a pergunta ao usuário.

        Quem escolhe é o usuário, nunca a IA: o laço para aqui, sem nova ida ao modelo.

        Args:
            estado: Progresso do laço; o último achado é o resultado de ``resolver_pessoa``.
            contexto: Conversa em andamento (traduz código "P1" em ``id`` de pessoa).

        Returns:
            ``pergunta_acompanhamento`` com os ``id`` das candidatas, ou None se havia no
            máximo uma pessoa (a IA segue normalmente).
        """
        resultado = estado.achados[-1].resultado
        if len(resultado.linhas) < 2:
            return None
        ids = [await contexto.pseudonimos.pessoa_id(linha[0]) for linha in resultado.linhas]
        candidatas = [i for i in ids if i is not None]
        return ResultadoLaco(
            "pergunta_acompanhamento", [], 0, estado.rodadas, estado.achados, candidatas
        )

    @staticmethod
    def _conferir_entrega(
        chamada: ChamadaFerramenta, estado: "_Estado"
    ) -> ResultadoLaco | dict[str, Any]:
        """Valida a resposta final da IA e confere as fontes das afirmações.

        Args:
            chamada: Chamada de ``entregar_resposta`` feita pela IA.
            estado: Progresso do laço (fontes vistas até aqui).

        Returns:
            O resultado final do laço, ou um bloco ``tool_result`` de erro se a entrega veio
            fora do esquema (a IA lê o erro e tenta de novo).
        """
        try:
            resposta = ParametrosResposta.model_validate(chamada.argumentos)
        except ValidationError as erro:
            problemas = "; ".join(
                f"{'.'.join(str(parte) for parte in e['loc'])}: {e['msg']}" for e in erro.errors()
            )
            return {
                "type": "tool_result",
                "tool_use_id": chamada.id,
                "content": f"Resposta fora do formato: {problemas}.",
                "is_error": True,
            }
        if resposta.nao_consigo is not None:
            return ResultadoLaco(
                "sem_resposta",
                [],
                0,
                estado.rodadas,
                estado.achados,
                explicacao=resposta.nao_consigo,
            )
        donos: dict[str, set[str]] = {}
        for achado in estado.achados:
            for fonte, pessoas in donos_das_fontes(achado.resultado).items():
                donos.setdefault(fonte, set()).update(pessoas)
        validas, descartadas = conferir_afirmacoes(resposta, estado.fontes, donos)
        motivo: Literal["resposta", "nao_encontrado"] = "resposta" if validas else "nao_encontrado"
        return ResultadoLaco(motivo, validas, descartadas, estado.rodadas, estado.achados)

    async def _executar(
        self, chamada: ChamadaFerramenta, contexto: ContextoFerramenta, estado: _Estado
    ) -> dict:
        """Executa uma ferramenta pedida e monta o bloco ``tool_result`` que volta ao modelo.

        Args:
            chamada: Pedido da IA (id, nome e argumentos ainda não confiáveis).
            contexto: Conversa em andamento.
            estado: Progresso do laço; recebe o achado e as fontes da ferramenta.

        Returns:
            Bloco ``tool_result`` com o resultado em JSON; se a ferramenta não existe ou os
            argumentos são inválidos, o bloco leva o erro (``is_error``) para a IA corrigir.
        """
        try:
            resultado = await self.catalogo.executar(chamada.nome, chamada.argumentos, contexto)
        except ErroFerramentaError as erro:
            await self._auditar_ferramenta(chamada, None)
            return {
                "type": "tool_result",
                "tool_use_id": chamada.id,
                "content": str(erro),
                "is_error": True,
            }
        await self._auditar_ferramenta(chamada, resultado)
        estado.achados.append(Achado(chamada.nome, resultado))
        estado.fontes |= fontes_do_resultado(resultado)
        return {
            "type": "tool_result",
            "tool_use_id": chamada.id,
            "content": json.dumps(resultado.model_dump(), ensure_ascii=False, default=str),
        }
