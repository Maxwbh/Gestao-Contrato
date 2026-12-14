"""
HU-16 / HU-23 — situação de cada registro da resposta do banco (retorno CNAB).

Fonte única para:
- a situação de um registro (pagamento recebido, recusado, aguardando escolha…),
  em Python (`situacao_item`) e em consulta (`q_situacao`), sempre equivalentes;
- a contagem por situação usada no painel, na lista de arquivos, na exportação
  e nos totais gravados no próprio arquivo (`contar_situacoes`, `anotar_contadores`);
- o motivo da recusa em linguagem clara e a ação indicada (`explicar_recusa`).
"""
import re
from decimal import Decimal

from django.db.models import Count, DecimalField, F, Q, Sum
from django.db.models.functions import Coalesce

from .cnab_service import OCORRENCIAS_CNAB

# Ordem de exibição dos filtros na tela de detalhe.
SITUACOES = {
    'PAGAMENTO_RECEBIDO': {'rotulo': 'Pagamento recebido', 'cor': 'success', 'icone': 'fa-circle-check'},
    'ENTRADA_CONFIRMADA': {'rotulo': 'Entrada confirmada', 'cor': 'info', 'icone': 'fa-file-circle-check'},
    'RECUSADO': {'rotulo': 'Recusado pelo banco', 'cor': 'danger', 'icone': 'fa-circle-xmark'},
    'AGUARDANDO_ESCOLHA': {'rotulo': 'Aguardando escolha do boleto', 'cor': 'warning', 'icone': 'fa-code-branch'},
    'NAO_ENCONTRADO': {'rotulo': 'Boleto não encontrado', 'cor': 'secondary', 'icone': 'fa-magnifying-glass'},
    'FALHA': {'rotulo': 'Falha ao aplicar', 'cor': 'danger', 'icone': 'fa-triangle-exclamation'},
    'JA_PROCESSADO': {'rotulo': 'Já processado', 'cor': 'light', 'icone': 'fa-clock-rotate-left'},
    'OUTROS': {'rotulo': 'Outras ocorrências', 'cor': 'secondary', 'icone': 'fa-circle-info'},
}

# Situações que pedem ação de alguém (entram em "pendências" e saem da taxa).
SITUACOES_PENDENTES = ('RECUSADO', 'AGUARDANDO_ESCOLHA', 'NAO_ENCONTRADO', 'FALHA')

# Mensagens gravadas em ItemRetorno.erro_processamento quando a ocorrência não é aplicada
# por já ter sido aplicada ou por ser anterior à situação atual do boleto.
MSG_OCORRENCIA_ANTERIOR = 'Ocorrência anterior à situação atual do boleto, não aplicada.'
MSG_OCORRENCIA_REPETIDA = 'Ocorrência já aplicada a este boleto por outro arquivo, não aplicada de novo.'


def _q(prefixo=''):
    """Fábrica de Q com prefixo de relação (ex.: 'itens__')."""
    def q(**kw):
        return Q(**{f'{prefixo}{k}': v for k, v in kw.items()})
    return q


def q_situacao(situacao: str, prefixo: str = '') -> Q:
    """Filtro equivalente a `situacao_item(item) == situacao`."""
    q = _q(prefixo)
    livre = q(aguardando_conciliacao=False)
    ja_processado = livre & q(processado=True) & ~q(erro_processamento='')
    aplicado = livre & q(processado=True, erro_processamento='')
    nao_aplicado = livre & q(processado=False)
    if situacao == 'AGUARDANDO_ESCOLHA':
        return q(aguardando_conciliacao=True)
    if situacao == 'JA_PROCESSADO':
        return ja_processado
    if situacao == 'RECUSADO':
        return livre & q(tipo_ocorrencia='REJEICAO') & ~(q(processado=True) & ~q(erro_processamento=''))
    if situacao == 'NAO_ENCONTRADO':
        return nao_aplicado & q(parcela__isnull=True) & ~q(tipo_ocorrencia='REJEICAO')
    if situacao == 'FALHA':
        return nao_aplicado & q(parcela__isnull=False) & ~q(tipo_ocorrencia='REJEICAO')
    if situacao == 'PAGAMENTO_RECEBIDO':
        return aplicado & q(tipo_ocorrencia='LIQUIDACAO')
    if situacao == 'ENTRADA_CONFIRMADA':
        return aplicado & q(tipo_ocorrencia='ENTRADA')
    if situacao == 'OUTROS':
        return aplicado & ~q(tipo_ocorrencia__in=['LIQUIDACAO', 'ENTRADA', 'REJEICAO'])
    raise ValueError(f'Situação desconhecida: {situacao}')


def q_para_repetir(prefixo: str = '') -> Q:
    """Registros que um novo processamento do arquivo tenta aplicar de novo."""
    q = _q(prefixo)
    return q(aguardando_conciliacao=False, processado=False)


# ---------------------------------------------------------------------------
# Decisão 6 (UX 2): liquidação com valor pago diferente do valor do título.
# A baixa segue a regra atual; o registro só é sinalizado para conferência.
# Não há tolerância para o retorno CNAB (a de R$ 0,10 do OFX é da conciliação
# do extrato): a comparação é exata ao centavo. O alerta é calculado dos
# campos que o item já guarda (valor_titulo e valor_pago), sem campo novo.
# ---------------------------------------------------------------------------
VALOR_DIVERGENTE = 'VALOR_DIVERGENTE'
ALERTA_VALOR_DIVERGENTE = {
    'rotulo': 'Valor divergente', 'cor': 'warning', 'icone': 'fa-scale-unbalanced',
    'mensagem': 'Valor pago diferente do valor do título',
}


def q_valor_divergente(prefixo: str = '') -> Q:
    """Filtro equivalente a `divergencia_valor(item) is not None`."""
    q = _q(prefixo)
    return (q(tipo_ocorrencia='LIQUIDACAO', valor_pago__isnull=False, valor_titulo__isnull=False)
            & ~q(valor_pago=F(f'{prefixo}valor_titulo')))


def divergencia_valor(item):
    """
    Valor do título, valor pago e diferença (pago − título) de uma liquidação
    paga com valor diferente do título, ou None.
    """
    if item.tipo_ocorrencia != 'LIQUIDACAO':
        return None
    if item.valor_pago is None or item.valor_titulo is None:
        return None
    titulo = Decimal(item.valor_titulo).quantize(Decimal('0.01'))
    pago = Decimal(item.valor_pago).quantize(Decimal('0.01'))
    if pago == titulo:
        return None
    return {
        'mensagem': ALERTA_VALOR_DIVERGENTE['mensagem'],
        'valor_titulo': titulo,
        'valor_pago': pago,
        'diferenca': pago - titulo,
        'diferenca_absoluta': abs(pago - titulo),
        'sentido': 'a mais' if pago > titulo else 'a menos',
    }


def situacao_item(item) -> str:
    """Situação de um ItemRetorno (mesma regra de `q_situacao`)."""
    if item.aguardando_conciliacao:
        return 'AGUARDANDO_ESCOLHA'
    if item.processado and item.erro_processamento:
        return 'JA_PROCESSADO'
    if item.tipo_ocorrencia == 'REJEICAO':
        return 'RECUSADO'
    if not item.processado:
        return 'NAO_ENCONTRADO' if item.parcela_id is None else 'FALHA'
    if item.tipo_ocorrencia == 'LIQUIDACAO':
        return 'PAGAMENTO_RECEBIDO'
    if item.tipo_ocorrencia == 'ENTRADA':
        return 'ENTRADA_CONFIRMADA'
    return 'OUTROS'


_VALOR_RECEBIDO = Coalesce('valor_pago', 'valor_titulo', Decimal('0.00'),
                           output_field=DecimalField(max_digits=14, decimal_places=2))


def contar_situacoes(itens_qs) -> dict:
    """
    Contagem única dos registros de retorno, usada no painel, na lista,
    na exportação e nos totais do arquivo.

    Devolve a contagem por situação e os agregados:
    - total: registros;
    - pendencias: recusados + aguardando escolha + não encontrados + falhas;
    - aplicados: registros cuja ocorrência foi aplicada ao boleto (recusa aplicada inclusive);
    - erros: registros não aplicados (inclui os que aguardam escolha);
    - para_repetir: os que um novo processamento tenta de novo;
    - valor_recebido: soma dos pagamentos recebidos;
    - VALOR_DIVERGENTE: liquidações com valor pago diferente do título (alerta,
      não é situação: o registro continua na sua situação);
    - percentual_sem_pendencia: registros sem pendência / total (0–100).
    """
    agregados = {k: Count('id', filter=q_situacao(k)) for k in SITUACOES}
    agregados['total'] = Count('id')
    agregados['para_repetir'] = Count('id', filter=q_para_repetir())
    agregados['aplicados'] = Count('id', filter=Q(processado=True, erro_processamento='',
                                                  aguardando_conciliacao=False))
    agregados['valor_recebido'] = Sum(_VALOR_RECEBIDO, filter=q_situacao('PAGAMENTO_RECEBIDO'))
    agregados[VALOR_DIVERGENTE] = Count('id', filter=q_valor_divergente())
    r = itens_qs.aggregate(**agregados)
    r['valor_recebido'] = r['valor_recebido'] or Decimal('0.00')
    r['pendencias'] = sum(r[k] for k in SITUACOES_PENDENTES)
    r['erros'] = r['total'] - r['aplicados'] - r['JA_PROCESSADO']
    r['percentual_sem_pendencia'] = (
        round((r['total'] - r['pendencias']) / r['total'] * 100) if r['total'] else 0
    )
    return r


def anotar_contadores(arquivos_qs):
    """
    Anota cada ArquivoRetorno com n_recusados, n_divergencias, n_pagamentos e
    n_valor_divergente (liquidações com valor pago diferente do título).
    """
    return arquivos_qs.annotate(
        n_recusados=Count('itens', filter=q_situacao('RECUSADO', 'itens__'), distinct=True),
        n_divergencias=Count('itens', filter=q_situacao('AGUARDANDO_ESCOLHA', 'itens__'), distinct=True),
        n_pagamentos=Count('itens', filter=q_situacao('PAGAMENTO_RECEBIDO', 'itens__'), distinct=True),
        n_valor_divergente=Count('itens', filter=q_valor_divergente('itens__'), distinct=True),
    )


# ---------------------------------------------------------------------------
# Motivo da recusa e ação indicada
# ---------------------------------------------------------------------------

# Motivos de rejeição: códigos FEBRABAN do CNAB 240 (decisão 8, referência do
# mapa). O BRCobrança entrega os códigos em `motivo_ocorrencia`, como lista, lidos
# no CNAB 240 do segmento T, posições 214 a 223 (campo FEBRABAN), e no CNAB 400 de
# posições próprias de cada banco, sem tradução. Detalhes e fontes em
# docs/integracao/brcobranca-retorno.md. Código fora daqui mostra a descrição do
# banco e "consulte o banco".
GERAR_DE_NOVO = 'e gere o arquivo para enviar ao banco de novo.'
MOTIVOS_REJEICAO = {
    '07': ('A agência, a conta ou o dígito da conta do beneficiário não conferem com o banco.',
           f'Corrija os dados da conta bancária no cadastro {GERAR_DE_NOVO}'),
    '08': ('O nosso número do boleto não é válido para o banco.',
           f'Confira a faixa de nosso número da conta bancária {GERAR_DE_NOVO}'),
    '09': ('O banco já tem um título com este nosso número.',
           'O banco já tem este título: consulte antes de reenviar.'),
    '10': ('A carteira informada não é válida para esta conta.',
           f'Corrija a carteira no cadastro da conta bancária {GERAR_DE_NOVO}'),
    '16': ('A data de vencimento é inválida.',
           f'Corrija o vencimento da parcela {GERAR_DE_NOVO}'),
    '17': ('O vencimento é anterior à data de emissão.',
           f'Corrija o vencimento da parcela {GERAR_DE_NOVO}'),
    '18': ('O vencimento está fora do prazo aceito pelo banco.',
           'Confira com o banco o prazo mínimo de registro, ajuste o vencimento e gere o arquivo de novo.'),
    '20': ('O valor do título é inválido.',
           f'Corrija o valor da parcela {GERAR_DE_NOVO}'),
    '21': ('A espécie do título é inválida.',
           f'Corrija a espécie do título na conta bancária {GERAR_DE_NOVO}'),
    '22': ('A espécie do título não é permitida nesta carteira.',
           f'Corrija a espécie do título na conta bancária {GERAR_DE_NOVO}'),
    '24': ('A data de emissão é inválida.',
           f'Gere o boleto de novo para atualizar a data de emissão {GERAR_DE_NOVO}'),
    '45': ('O nome do comprador não foi informado.',
           f'Preencha o nome do comprador {GERAR_DE_NOVO}'),
    '46': ('O CPF ou CNPJ do comprador é inválido.',
           f'Corrija o CPF do comprador {GERAR_DE_NOVO}'),
    '47': ('O endereço do comprador não foi informado.',
           f'Preencha o endereço do comprador {GERAR_DE_NOVO}'),
    '48': ('O CEP do comprador é inválido.',
           f'Corrija o CEP do comprador {GERAR_DE_NOVO}'),
    '49': ('O banco não atende o CEP do comprador.',
           'Confira o CEP do comprador; se estiver correto, consulte o banco.'),
    '52': ('A UF do comprador é inválida.',
           f'Corrija a UF do endereço do comprador {GERAR_DE_NOVO}'),
    '60': ('O banco não tem este título cadastrado.',
           'Confira se o arquivo de registro do boleto foi enviado ao banco antes desta instrução.'),
    '63': ('O banco já tem este título cadastrado.',
           'O banco já tem este título: consulte antes de reenviar.'),
}
ACAO_CONSULTE_BANCO = 'Consulte o banco.'


def normalizar_motivos(valor) -> str:
    """
    Normaliza o motivo da ocorrência vindo do retorno ("46", "4648", ["46", "48"],
    "46 48") para "46,48", sem os códigos zerados de preenchimento.
    """
    if valor in (None, ''):
        return ''
    if isinstance(valor, (list, tuple)):
        partes = [str(v).strip() for v in valor]
    else:
        texto = str(valor).strip()
        if re.fullmatch(r'\d+', texto) and len(texto) > 2 and len(texto) % 2 == 0:
            partes = [texto[i:i + 2] for i in range(0, len(texto), 2)]
        else:
            partes = re.split(r'[\s,;/|]+', texto)
    codigos = []
    for p in partes:
        p = p.strip()
        if not p or set(p) == {'0'}:
            continue
        if p.isdigit() and len(p) == 1:
            p = p.zfill(2)
        if p not in codigos:
            codigos.append(p)
    return ','.join(codigos)[:60]


def explicar_recusa(item) -> dict:
    """
    Motivo em linguagem clara e ação indicada para um registro recusado.
    Retorna {'motivos': [(mensagem, acao)], 'mapeado': bool, 'tecnico': str}.
    """
    codigos = [c for c in (getattr(item, 'motivo_ocorrencia', '') or '').split(',') if c]
    descricao_banco = (
        item.descricao_ocorrencia
        or OCORRENCIAS_CNAB.get(item.codigo_ocorrencia, ('', ''))[1]
        or 'Registro recusado pelo banco'
    )
    tecnico = f'Ocorrência {item.codigo_ocorrencia} — {descricao_banco}'
    if codigos:
        tecnico += f' · motivo(s) {", ".join(codigos)}'
    motivos = []
    nao_mapeados = []
    for c in codigos:
        if c in MOTIVOS_REJEICAO:
            if MOTIVOS_REJEICAO[c] not in motivos:
                motivos.append(MOTIVOS_REJEICAO[c])
        else:
            nao_mapeados.append(c)
    if nao_mapeados or not motivos:
        sufixo = f' (motivo {", ".join(nao_mapeados)})' if nao_mapeados else ''
        motivos.append((f'{descricao_banco}{sufixo}.', ACAO_CONSULTE_BANCO))
    return {'motivos': motivos, 'mapeado': not nao_mapeados and bool(codigos), 'tecnico': tecnico}


def orientar_item(item) -> dict:
    """Situação, rótulo e o que fazer com um registro, para a tela de detalhe."""
    situacao = situacao_item(item)
    info = SITUACOES[situacao]
    orientacao = {
        'situacao': situacao,
        'rotulo': info['rotulo'],
        'cor': info['cor'],
        'icone': info['icone'],
        'motivos': [],
        'tecnico': f'Ocorrência {item.codigo_ocorrencia}'
                   + (f' — {item.descricao_ocorrencia}' if item.descricao_ocorrencia else ''),
        'alerta_valor': divergencia_valor(item),
    }
    if situacao == 'RECUSADO':
        exp = explicar_recusa(item)
        orientacao['motivos'] = exp['motivos']
        orientacao['tecnico'] = exp['tecnico']
        if not item.processado:
            orientacao['motivos'].append((
                'Nenhum boleto desta conta tem este nosso número.',
                'Confira o nosso número com o banco.',
            ))
    elif situacao == 'AGUARDANDO_ESCOLHA':
        orientacao['motivos'] = [(
            item.erro_processamento,
            'Escolha o boleto correspondente na lista de conciliação acima.',
        )]
    elif situacao == 'NAO_ENCONTRADO':
        orientacao['motivos'] = [(
            'Nenhum boleto desta conta tem este nosso número.',
            'Confira o nosso número e a conta escolhida; depois de corrigir, '
            'repita o processamento dos registros pendentes.',
        )]
    elif situacao == 'FALHA':
        orientacao['motivos'] = [(
            item.erro_processamento or 'A ocorrência não pôde ser aplicada ao boleto.',
            'Repita o processamento dos registros pendentes; se a falha continuar, consulte o suporte.',
        )]
    elif situacao == 'JA_PROCESSADO':
        orientacao['motivos'] = [(item.erro_processamento, 'Nada a fazer.')]
    return orientacao
