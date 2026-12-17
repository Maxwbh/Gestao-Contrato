"""
HU-20 — A régua de cobrança apresentada como agenda.

Cada item da régua (regra configurada ou padrão do sistema) vira uma linha da
agenda: quantos dias antes ou depois do vencimento, por qual canal e para
parcelas em qual situação. Para cada item a tela mostra:

- a estimativa de destinatários de hoje e a data do próximo envio, com a mesma
  seleção do processamento real (``core.tasks._parcelas_para_envio``, as
  preferências de canal do comprador e a deduplicação), sem enviar nada;
- a prévia da mensagem, montada pelas mesmas funções do envio, com dados de
  exemplo;
- o envio de teste para o próprio operador, que passa pelo modo de teste do
  ``.env`` (D01) como qualquer outro envio.

A régua continua a mesma: este módulo só lê. O escopo da estimativa segue a
imobiliária do contrato (D18: notificação de parcela pertence à imobiliária do
contrato) e o histórico usa ``Notificacao.objects.visiveis_para``.
"""
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace

# Quantos dias à frente procurar o próximo envio de cada item.
HORIZONTE_PROXIMO_ENVIO = 60
# Quantos nomes de compradores mostrar na estimativa.
LIMITE_NOMES = 5


@dataclass
class ItemRegua:
    chave: str
    gatilho: str
    dias: int
    canal: str
    prefixo: str
    nome: str
    ativo: bool
    padrao: bool
    regra: object = None
    # O aviso padrão de inadimplência sai uma única vez por parcela.
    uma_vez_por_parcela: bool = False

    @property
    def antes(self):
        from notificacoes.models import TipoGatilho
        return self.gatilho == TipoGatilho.ANTES_VENCIMENTO

    @property
    def deslocamento(self):
        """Dias em relação ao vencimento: negativo antes, positivo depois."""
        return -self.dias if self.antes else self.dias

    @property
    def quando(self):
        if self.dias == 0:
            return 'No dia do vencimento'
        unidade = 'dia' if self.dias == 1 else 'dias'
        if self.antes:
            return f'{self.dias} {unidade} antes do vencimento'
        return f'{self.dias} {unidade} depois do vencimento'

    @property
    def situacao(self):
        if self.antes:
            return 'Parcela a vencer, ainda não paga'
        return 'Parcela vencida e não paga'

    @property
    def canal_nome(self):
        from notificacoes.models import TipoNotificacao
        return TipoNotificacao(self.canal).label

    def data_vencimento_para(self, data_envio):
        """Vencimento das parcelas que recebem este item na data de envio."""
        if self.antes:
            return data_envio + timedelta(days=self.dias)
        return data_envio - timedelta(days=self.dias)

    def data_envio_para(self, data_vencimento):
        if self.antes:
            return data_vencimento - timedelta(days=self.dias)
        return data_vencimento + timedelta(days=self.dias)


# =============================================================================
# Itens da régua (mesma escolha de enviar_notificacoes_sync/enviar_inadimplentes_sync)
# =============================================================================

def itens_regua():
    """
    Regras configuradas (ativas e inativas) e, para cada lado da régua sem regra
    ativa, o padrão do sistema que o processamento usa no lugar.
    """
    from core.tasks import dias_padrao_regua
    from notificacoes.models import RegraNotificacao, TipoGatilho, TipoNotificacao

    regras = list(RegraNotificacao.objects.select_related('template'))
    itens = [
        ItemRegua(
            chave=f'regra-{r.pk}', gatilho=r.tipo_gatilho, dias=r.dias_offset,
            canal=r.tipo_notificacao, prefixo=f'[REGRA-{r.pk}]', nome=r.nome,
            ativo=r.ativo, padrao=False, regra=r,
        )
        for r in regras
    ]
    dias_antes, dias_depois = dias_padrao_regua()
    if not any(r.ativo and r.tipo_gatilho == TipoGatilho.ANTES_VENCIMENTO for r in regras):
        itens.append(ItemRegua(
            chave='padrao-antes', gatilho=TipoGatilho.ANTES_VENCIMENTO, dias=dias_antes,
            canal=TipoNotificacao.EMAIL, prefixo='[VENCIMENTO]',
            nome='Lembrete de vencimento (padrão do sistema)', ativo=True, padrao=True,
        ))
    if not any(r.ativo and r.tipo_gatilho == TipoGatilho.APOS_VENCIMENTO for r in regras):
        itens.append(ItemRegua(
            chave='padrao-apos', gatilho=TipoGatilho.APOS_VENCIMENTO, dias=dias_depois,
            canal=TipoNotificacao.EMAIL, prefixo='[INADIMPLENCIA]',
            nome='Aviso de atraso (padrão do sistema)', ativo=True, padrao=True,
            uma_vez_por_parcela=True,
        ))
    itens.sort(key=lambda i: (i.deslocamento, not i.ativo, i.canal, i.nome))
    return itens


def item_por_chave(chave):
    for item in itens_regua():
        if item.chave == chave:
            return item
    return None


# =============================================================================
# Estimativa de destinatários e próximo envio (sem enviar)
# =============================================================================

def _no_escopo(qs, user):
    from core.models import get_imobiliarias_usuario, usuario_tem_permissao_total
    if usuario_tem_permissao_total(user):
        return qs
    return qs.filter(contrato__imobiliaria__in=get_imobiliarias_usuario(user))


def _ja_notificadas(item, parcela_ids, user, hoje):
    """Parcelas que a deduplicação do processamento pularia (mesmo critério)."""
    from notificacoes.models import Notificacao, StatusNotificacao
    if not parcela_ids:
        return set()
    qs = Notificacao.objects.visiveis_para(user).filter(
        parcela_id__in=parcela_ids,
        assunto__startswith=item.prefixo,
        status__in=[StatusNotificacao.PENDENTE, StatusNotificacao.ENVIADA,
                    StatusNotificacao.BLOQUEADA],
    )
    if not item.uma_vez_por_parcela:
        qs = qs.filter(data_agendamento__date=hoje)
    return set(qs.values_list('parcela_id', flat=True))


def estimar(item, user, data_envio=None, hoje=None):
    """
    Quem receberia este item na data de envio, sem enviar.

    Retorna ``data_envio``, ``data_vencimento``, ``parcelas`` (selecionadas),
    ``destinatarios`` (receberiam), ``sem_canal`` (canal desligado no cadastro do
    comprador ou sem contato), ``ja_notificadas`` (puladas pela deduplicação) e
    até ``LIMITE_NOMES`` exemplos ``(comprador, contrato)``.
    """
    from core.tasks import _get_destinatario, _parcelas_para_envio

    hoje = hoje or date.today()
    data_envio = data_envio or hoje
    data_vencimento = item.data_vencimento_para(data_envio)
    parcelas = list(_no_escopo(_parcelas_para_envio(data_vencimento), user))

    com_canal = [
        p for p in parcelas if _get_destinatario(p.contrato.comprador, item.canal)
    ]
    # A deduplicação só alcança envios já feitos: no futuro, só a do padrão de
    # atraso (uma vez por parcela) pode pular alguém.
    ja = set()
    if data_envio == hoje or item.uma_vez_por_parcela:
        ja = _ja_notificadas(item, [p.pk for p in com_canal], user, hoje)
    recebem = [p for p in com_canal if p.pk not in ja]
    return {
        'data_envio': data_envio,
        'data_vencimento': data_vencimento,
        'parcelas': len(parcelas),
        'destinatarios': len(recebem),
        'sem_canal': len(parcelas) - len(com_canal),
        'ja_notificadas': len(com_canal) - len(recebem),
        'exemplos': [
            (p.contrato.comprador.nome, p.contrato.numero_contrato)
            for p in recebem[:LIMITE_NOMES]
        ],
    }


def proximo_envio(item, user, hoje=None, horizonte=HORIZONTE_PROXIMO_ENVIO):
    """
    Primeira data, a partir de hoje, em que este item enviaria ao menos uma
    mensagem (estimativa completa daquela data), ou ``None`` no horizonte.
    """
    from financeiro.models import Parcela, TipoParcela

    if not item.ativo:
        return None
    hoje = hoje or date.today()
    inicio = item.data_vencimento_para(hoje)
    fim = item.data_vencimento_para(hoje + timedelta(days=horizonte))
    vencimentos = (
        _no_escopo(Parcela.objects.filter(
            pago=False, tipo_parcela=TipoParcela.NORMAL,
            data_vencimento__gte=inicio, data_vencimento__lte=fim,
        ), user)
        .order_by('data_vencimento')
        .values_list('data_vencimento', flat=True)
        .distinct()
    )
    for venc in vencimentos[:15]:
        estimativa = estimar(item, user, data_envio=item.data_envio_para(venc), hoje=hoje)
        if estimativa['destinatarios']:
            return estimativa
    return None


def historico_hoje(item, user, hoje=None):
    """Envios de hoje deste item no escopo do usuário (D18), por situação."""
    from notificacoes.models import Notificacao, StatusNotificacao
    hoje = hoje or date.today()
    qs = Notificacao.objects.visiveis_para(user).filter(
        assunto__startswith=item.prefixo, data_agendamento__date=hoje,
    )
    contagem = {s: 0 for s in StatusNotificacao.values}
    for status in qs.values_list('status', flat=True):
        contagem[status] = contagem.get(status, 0) + 1
    return {
        'enviadas': contagem[StatusNotificacao.ENVIADA],
        'falhas': contagem[StatusNotificacao.ERRO],
        'bloqueadas': contagem[StatusNotificacao.BLOQUEADA],
        'pendentes': contagem[StatusNotificacao.PENDENTE],
    }


# =============================================================================
# Prévia e teste
# =============================================================================

def _parcela_exemplo(data_vencimento, nome_imobiliaria):
    contrato = SimpleNamespace(
        numero_contrato='0001/2026',
        numero_parcelas=120,
        comprador=SimpleNamespace(nome='Maria Exemplo'),
        imobiliaria=SimpleNamespace(nome=nome_imobiliaria or 'Imobiliária Exemplo'),
    )
    return SimpleNamespace(
        numero_parcela=12,
        valor_atual=Decimal('1025.00'),
        data_vencimento=data_vencimento,
        contrato=contrato,
    )


def previa(item, nome_imobiliaria='', hoje=None):
    """
    Assunto e texto que o item enviaria hoje, com dados de exemplo, montados
    pelas mesmas funções do processamento.
    """
    from core.tasks import (
        _mensagem_inadimplencia_padrao, _mensagem_regra, _mensagem_vencimento_padrao,
    )
    hoje = hoje or date.today()
    data_vencimento = item.data_vencimento_para(hoje)
    parcela = _parcela_exemplo(data_vencimento, nome_imobiliaria)
    if item.regra is not None:
        assunto, mensagem = _mensagem_regra(item.regra, parcela, data_vencimento)
    elif item.antes:
        assunto, mensagem = _mensagem_vencimento_padrao(parcela, item.dias)
    else:
        assunto, mensagem = _mensagem_inadimplencia_padrao(parcela, item.dias)
    return {'assunto': assunto, 'mensagem': mensagem}


class TesteIndisponivel(Exception):
    """O envio de teste não pode ser feito (motivo em linguagem do usuário)."""


def enviar_teste(item, user, nome_imobiliaria=''):
    """
    Envia a prévia do item ao próprio operador pelo canal do item.

    O envio passa pelos serviços normais, então o modo de teste do ``.env``
    (D01) redireciona ou bloqueia como em qualquer envio. Retorna o destino
    efetivo mascarado.
    """
    from core.tasks import _enviar_pelo_canal
    from notificacoes.models import TipoNotificacao
    from notificacoes.modo_teste import (
        EnvioBloqueadoModoTeste, destinatario_teste, mascarar_destinatario,
        modo_teste_ativo,
    )

    conteudo = previa(item, nome_imobiliaria)
    assunto = f"[TESTE] {conteudo['assunto']}"
    teste = modo_teste_ativo()
    if item.canal == TipoNotificacao.EMAIL:
        destinatario = (user.email or '').strip()
        if not destinatario:
            raise TesteIndisponivel(
                'Seu usuário não tem e-mail cadastrado. Cadastre um e-mail no seu '
                'perfil para receber o teste.'
            )
    else:
        # O usuário do sistema não tem telefone: por SMS e WhatsApp o teste só
        # vai para o telefone de teste do ambiente.
        if not teste:
            raise TesteIndisponivel(
                f'O teste por {item.canal_nome} só está disponível com o modo de teste '
                'ativo, porque seu usuário não tem telefone cadastrado.'
            )
        destinatario = ''

    try:
        _enviar_pelo_canal(item.canal, destinatario, assunto, conteudo['mensagem'])
    except EnvioBloqueadoModoTeste:
        raise TesteIndisponivel(
            f'Envio bloqueado: o modo de teste está ativo e não há destinatário de teste '
            f'para {item.canal_nome}. Peça ao administrador do sistema para configurá-lo.'
        )
    efetivo = destinatario_teste(item.canal) if teste else destinatario
    return {
        'modo_teste': teste,
        'destino': mascarar_destinatario(item.canal, efetivo),
    }
