"""Pseudonimização das pessoas que a IA do Trace enxerga (tarefa 16).

A IA recebe códigos sequenciais por conversa ("P1", "P2"...) no lugar dos nomes; o código do
servidor troca de volta por nomes só na resposta final. O mapa código↔pessoa vive no Redis,
dentro da conversa, e guarda apenas ``id`` de pessoa. NUNCA importa FastAPI.
"""

import re
from collections.abc import Mapping

from app.services.trace_conversa_store import ConversaStore

#: Um código de pessoa inteiro ("P1", "P10"); o ``\b`` impede que "P1" case dentro de "P10".
PADRAO_CODIGO = re.compile(r"\bP(\d+)\b")


class ConversaExpiradaError(Exception):
    """A conversa expirou no Redis: não há mais mapa de códigos para consultar ou criar."""


class Pseudonimizador:
    """Atribui e resolve os códigos de pessoas de uma conversa do chat.

    Attributes:
        store: Armazenamento de conversas (Redis) que guarda o mapa.
        conversa_id: Conversa à qual os códigos pertencem (cada conversa tem os seus).
    """

    def __init__(self, store: ConversaStore, conversa_id: str):
        """Prende o pseudonimizador a uma conversa.

        Args:
            store: Armazenamento de conversas conectado ao Redis.
            conversa_id: Conversa cujo mapa de códigos será usado.
        """
        self.store = store
        self.conversa_id = conversa_id

    async def codigo(self, pessoa_id: int) -> str:
        """Devolve o código da pessoa nesta conversa ("P1" para a primeira, "P2"...).

        Args:
            pessoa_id: ``id`` da pessoa.

        Returns:
            O mesmo código a cada chamada para a mesma pessoa, dentro da conversa.

        Raises:
            ConversaExpiradaError: Se a conversa não existe mais no Redis.
        """
        codigo = await self.store.atribuir_codigo(self.conversa_id, pessoa_id)
        if codigo is None:
            raise ConversaExpiradaError(self.conversa_id)
        return codigo

    async def pessoa_id(self, codigo: str) -> int | None:
        """Descobre a pessoa de um código que a IA citou.

        Args:
            codigo: Código recebido da IA (por exemplo ``"P1"``).

        Returns:
            O ``id`` da pessoa, ou None se o código não existe nesta conversa (inclusive um
            código inventado pela IA ou vindo de outra conversa).
        """
        return await self.store.pessoa_do_codigo(self.conversa_id, codigo)

    async def restaurar(self, texto: str, nomes: Mapping[int, str]) -> str:
        """Troca os códigos do texto pelos nomes reais (só na resposta final ao usuário).

        Args:
            texto: Texto escrito pela IA, com códigos como ``"P1"``.
            nomes: Nome de cada pessoa, por ``id``. Quem monta isto é o código do servidor,
                depois de conferir a visibilidade do usuário.

        Returns:
            O texto com cada código trocado pelo nome. Código desconhecido na conversa, ou
            pessoa sem nome em ``nomes``, fica como está.
        """
        codigos = {m.group(0) for m in PADRAO_CODIGO.finditer(texto)}
        trocas: dict[str, str] = {}
        for codigo in codigos:
            pessoa_id = await self.pessoa_id(codigo)
            if pessoa_id is not None and pessoa_id in nomes:
                trocas[codigo] = nomes[pessoa_id]
        return PADRAO_CODIGO.sub(lambda m: trocas.get(m.group(0), m.group(0)), texto)
