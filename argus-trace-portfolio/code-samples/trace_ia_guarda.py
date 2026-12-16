"""Guarda da IA do Trace: confere os limites antes e nunca deixa a IA derrubar a requisição.

``executar_com_limites`` pede licença ao controle de gasto (teto mensal e cota diária), roda o
laço da IA contando o custo de cada rodada e devolve o resultado, ou um ``Bloqueio`` dizendo por
que a IA não respondeu. A IA é um extra: se algo falha (limite, Redis fora, provedor fora, bug),
o chat mostra "IA indisponível" e a busca por SQL e a facial continuam. NUNCA importa FastAPI.
"""

import logging
from collections.abc import Awaitable
from dataclasses import dataclass
from typing import Literal, Protocol

from app.services.trace_ia_catalogo import ContextoFerramenta
from app.services.trace_ia_laco import LacoIA, ResultadoLaco
from app.services.trace_ia_limites import MotivoBloqueio

logger = logging.getLogger("argus")


@dataclass(frozen=True)
class Bloqueio:
    """Motivo pelo qual a IA não respondeu a pergunta.

    Attributes:
        motivo: ``teto_mensal`` (gasto do mês alcançou o teto), ``limite_diario`` (o usuário usou
            as perguntas do dia) ou ``indisponivel`` (Redis, provedor ou o próprio laço falhou).
    """

    motivo: Literal["teto_mensal", "limite_diario", "indisponivel"]


class ControleDeGasto(Protocol):
    """O que a guarda exige do controle de gasto (o ``LimitesIA`` real, ou um falso)."""

    def reservar_pergunta(self, usuario_id: int) -> Awaitable[MotivoBloqueio | None]:
        """Pede licença para uma pergunta de IA.

        Args:
            usuario_id: Usuário que está perguntando.

        Returns:
            Algo que se espera com ``await`` e dá None (pode perguntar) ou o motivo da barragem.
        """
        ...

    def registrar_gasto(self, custo_usd: float) -> Awaitable[None]:
        """Soma o custo de uma rodada ao gasto do mês.

        Args:
            custo_usd: Custo em dólares.

        Returns:
            Algo que se espera com ``await``.
        """
        ...


async def executar_com_limites(
    limites: ControleDeGasto,
    laco: LacoIA,
    pergunta: str,
    contexto: ContextoFerramenta,
    usuario_id: int,
) -> ResultadoLaco | Bloqueio:
    """Roda uma pergunta de IA dentro dos limites e sem deixar erro vazar.

    Falha FECHADA: se não der para conferir os limites (Redis fora), a IA não roda. O custo de
    cada rodada é registrado assim que acontece, então uma pergunta que falha no meio não some
    do contador.

    Args:
        limites: Controle de gasto (teto mensal, cota diária e contador).
        laco: Laço da IA já montado.
        pergunta: Frase do usuário.
        contexto: Conversa em andamento (usada pelas ferramentas).
        usuario_id: Usuário que está perguntando (para a cota diária).

    Returns:
        O resultado do laço, ou ``Bloqueio`` se a IA não respondeu.
    """
    try:
        motivo = await limites.reservar_pergunta(usuario_id)
        if motivo is not None:
            return Bloqueio(motivo)
        return await laco.executar(pergunta, contexto, ao_gastar=limites.registrar_gasto)
    except Exception as erro:
        # Só o tipo vai para o log: a mensagem do erro pode trazer dado pessoal ou segredo.
        logger.error("trace_ia: IA indisponível (%s)", type(erro).__name__)
        return Bloqueio("indisponivel")
