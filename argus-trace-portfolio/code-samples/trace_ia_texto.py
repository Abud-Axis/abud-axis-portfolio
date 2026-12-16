"""Proteção do texto livre que a IA do Trace recebe (tarefa 16, fatia 4e).

Observações escritas por policiais citam nomes, CPF e telefone. Antes de um trecho ir para a IA, o
nome da pessoa (completo, apelido e cada parte) vira o código dela ("P1") e CPF e telefone somem.
A proteção roda no texto INTEIRO, antes do recorte do trecho, para nada ficar pela metade na janela.

Esconde também o nome da mãe das pessoas achadas e o RG escrito com rótulo ("RG 123...").

Limites conhecidos (por isso o fluxo de texto livre é auditado na tarefa 21):
- só dá para trocar nomes de pessoas que o servidor conhece naquele momento; nome de terceiro, que
  não é uma das pessoas achadas, passa como está;
- endereço escrito no texto (rua, número) NÃO é detectado e passa como está;
- RG sem rótulo (só os dígitos) não é reconhecido.
"""

import re
from collections.abc import Iterable, Mapping

from app.core.mascara_pii import mascarar_pii
from app.services.trace_texto_trecho import texto_plano

#: Partes de nome menores que isto não são trocadas (trocar "de" ou "Jo" estragaria o texto).
TAMANHO_MINIMO_PARTE = 3

#: Troca neutra: usada quando o nome não pode virar o código de UMA pessoa só.
NOME_ESCONDIDO = "[NOME]"

#: Máscara do RG escrito com rótulo (o RG não tem coluna própria; só aparece em texto livre).
RG_MASCARADO = "RG ***"

#: RG com rótulo: "RG 1234567", "R.G.: 12.345.678-9", "identidade nº 1234567".
_RG = re.compile(
    r"\b(?:r\.?\s?g\.?|identidade)\s*(?:n[ºo°.]*\s*|n[uú]mero\s*)?[:.]?\s*\d[\d.\-xX]{3,}",
    re.IGNORECASE,
)

#: Marcas que cercam todo trecho de texto livre entregue à IA (injeção indireta, ADR 004).
ABRE_DADO = "<dado_nao_confiavel>"
FECHA_DADO = "</dado_nao_confiavel>"

#: Ligações de nome que nunca são trocadas sozinhas.
_LIGACOES = frozenset({"da", "de", "do", "das", "dos", "e"})


def nomes_da_pessoa(
    nome: str, apelido: str | None, codigo: str, nome_mae: str | None = None
) -> dict[str, str]:
    """Lista tudo o que, no texto, deve virar o código da pessoa.

    Args:
        nome: Nome completo da pessoa.
        apelido: Apelido ("vulgo"), se houver.
        codigo: Código da pessoa nesta conversa (por exemplo ``"P1"``).
        nome_mae: Nome da mãe, se cadastrado. Vira ``[NOME]`` (a mãe não é a pessoa, então não
            ganha o código dela), exceto partes que a própria pessoa também tem.

    Returns:
        Dicionário ``texto plano -> código``: nome completo, apelido e cada parte do nome com 3 ou
        mais letras (sem acento nem caixa), mais o nome da mãe como ``[NOME]``. Vazio se não há
        nome utilizável.
    """
    plano_nome = " ".join(texto_plano(nome).split())
    candidatos = [plano_nome, *plano_nome.split()]
    if apelido:
        candidatos.append(" ".join(texto_plano(apelido).split()))
    da_mae: list[str] = []
    if nome_mae:
        plano_mae = " ".join(texto_plano(nome_mae).split())
        da_mae = [plano_mae, *plano_mae.split()]

    def utilizavel(texto: str) -> bool:
        return len(texto) >= TAMANHO_MINIMO_PARTE and texto not in _LIGACOES

    nomes = {c: NOME_ESCONDIDO for c in da_mae if utilizavel(c)}
    nomes.update({c: codigo for c in candidatos if utilizavel(c)})
    return nomes


def juntar_nomes(listas: Iterable[Mapping[str, str]]) -> dict[str, str]:
    """Junta os nomes de várias pessoas sem trocar o código de uma pela de outra.

    Duas pessoas podem ter a mesma parte de nome ("Souza"). Em vez de a última vencer, o texto
    dessa parte vira ``[NOME]``, que não aponta para ninguém.

    Args:
        listas: Resultados de ``nomes_da_pessoa``, um por pessoa.

    Returns:
        Um só dicionário ``texto plano -> código``; parte repetida com códigos diferentes vira
        ``NOME_ESCONDIDO``.
    """
    juntos: dict[str, str] = {}
    for nomes in listas:
        for texto, codigo in nomes.items():
            juntos[texto] = codigo if juntos.get(texto, codigo) == codigo else NOME_ESCONDIDO
    return juntos


def proteger_texto(texto: str, nomes: Mapping[str, str]) -> str:
    """Esconde CPF, telefone e RG (com rótulo) e troca os nomes conhecidos pelos códigos.

    A busca do nome ignora acento e caixa e exige palavra inteira ("ana" não troca o meio de
    "banana"). Entre dois nomes que casam no mesmo ponto vence o mais longo.

    Args:
        texto: Texto livre completo (observação).
        nomes: Resultado de ``nomes_da_pessoa`` (de uma ou mais pessoas), juntos num só dicionário.

    Returns:
        O texto com CPF, telefone e RG mascarados e os nomes trocados por códigos.
    """
    texto = _RG.sub(RG_MASCARADO, mascarar_pii(texto))
    if not nomes:
        return texto
    plano = texto_plano(texto)
    alternativas = "|".join(re.escape(n) for n in sorted(nomes, key=len, reverse=True))
    padrao = re.compile(rf"(?<!\w)(?:{alternativas})(?!\w)")
    pedacos: list[str] = []
    fim_anterior = 0
    for achado in padrao.finditer(plano):
        pedacos.append(texto[fim_anterior : achado.start()])
        pedacos.append(nomes[achado.group()])
        fim_anterior = achado.end()
    pedacos.append(texto[fim_anterior:])
    return "".join(pedacos)


def delimitar_dado(trecho: str) -> str:
    """Cerca um trecho de texto livre com as marcas de "dado não confiável".

    O texto vem de terceiros (policiais, PDFs) e pode tentar dar ordens à IA, inclusive escrevendo
    a própria marca de fechamento para "sair" da moldura. Por isso todo ``<`` e ``>`` do miolo vira
    ``‹`` e ``›`` antes de cercar: nada dentro do texto consegue imitar uma tag. O texto continua
    legível, e a IA sabe exatamente onde o dado começa e termina.

    Args:
        trecho: Trecho já protegido (nomes trocados, CPF e telefone escondidos) e já recortado.

    Returns:
        O trecho entre ``ABRE_DADO`` e ``FECHA_DADO``; vazio se não havia texto.
    """
    if not trecho:
        return ""
    miolo = trecho.replace("<", "\u2039").replace(">", "\u203a")
    return f"{ABRE_DADO}{miolo}{FECHA_DADO}"
