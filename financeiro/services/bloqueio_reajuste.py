"""
HU-06 — orientação para boleto bloqueado por reajuste pendente.

Monta, para um contrato bloqueado, o que a tela precisa mostrar além do
motivo: o ciclo pendente e desde quando, se o usuário pode liberá-lo (aplicar
o reajuste), quem pode quando ele não pode, e o que continua disponível.

Quem pode liberar segue a regra de permissão existente para alterar registros
da imobiliária: `core.models.usuario_pode_editar` (superusuário/staff, ou
`AcessoUsuario.pode_editar=True` na imobiliária do contrato). Os papéis estão
descritos em `core/permissions.py`; o "Operador de Relatórios" (somente
leitura) não aplica reajuste.
"""
from django.urls import reverse

# RN-03 da HU-06: o bloqueio impede só a emissão do boleto.
ACOES_DISPONIVEIS = (
    'registrar o pagamento manualmente',
    'conciliar o pagamento pelo extrato bancário (OFX)',
    'consultar o contrato e as demais parcelas',
)

LIMITE_RESPONSAVEIS = 3


def pode_liberar_reajuste(user, imobiliaria):
    """True se o usuário pode aplicar o reajuste (liberar o bloqueio)."""
    from core.models import usuario_pode_editar
    return usuario_pode_editar(user, imobiliaria)


def responsaveis_liberacao(imobiliaria, limite=LIMITE_RESPONSAVEIS):
    """(nomes, restantes): usuários ativos com permissão de edição na
    imobiliária — quem o operador sem permissão deve procurar."""
    from core.models import AcessoUsuario
    acessos = (AcessoUsuario.objects
               .filter(imobiliaria=imobiliaria, ativo=True, pode_editar=True,
                       usuario__is_active=True)
               .select_related('usuario')
               .order_by('usuario__first_name', 'usuario__username'))
    nomes = []
    vistos = set()
    for acesso in acessos:
        u = acesso.usuario
        if u.pk in vistos:
            continue
        vistos.add(u.pk)
        nomes.append(u.get_full_name() or u.username)
    return nomes[:limite], max(0, len(nomes) - limite)


class _CachePermissao:
    """Evita repetir as consultas de permissão por imobiliária numa lista."""

    def __init__(self, user):
        self.user = user
        self._pode = {}
        self._resp = {}

    def pode(self, imobiliaria):
        if imobiliaria.pk not in self._pode:
            self._pode[imobiliaria.pk] = pode_liberar_reajuste(self.user, imobiliaria)
        return self._pode[imobiliaria.pk]

    def responsaveis(self, imobiliaria):
        if imobiliaria.pk not in self._resp:
            self._resp[imobiliaria.pk] = responsaveis_liberacao(imobiliaria)
        return self._resp[imobiliaria.pk]


def nova_cache(user):
    return _CachePermissao(user)


def orientacao_bloqueio(user, contrato, ciclo, desde, cache=None):
    """Dicionário para o partial `financeiro/_orientacao_bloqueio_reajuste.html`."""
    cache = cache or _CachePermissao(user)
    imobiliaria = contrato.imobiliaria
    pode = cache.pode(imobiliaria)
    responsaveis, restantes = ([], 0) if pode else cache.responsaveis(imobiliaria)
    return {
        'contrato': contrato,
        'ciclo': ciclo,
        'desde': desde,
        'pode_liberar': pode,
        'resolver_url': reverse('financeiro:aplicar_reajuste', args=[contrato.pk]),
        'imobiliaria': imobiliaria,
        'responsaveis': responsaveis,
        'responsaveis_restantes': restantes,
        'acoes_disponiveis': ACOES_DISPONIVEIS,
    }


def orientacao_parcela(user, parcela, ciclos_aplicados=None, cache=None):
    """Orientação para a parcela, ou None se ela não está bloqueada."""
    if parcela.pago:
        return None
    contrato = parcela.contrato
    bloqueio = contrato.ciclo_reajuste_bloqueante(parcela.numero_parcela, ciclos_aplicados)
    if not bloqueio:
        return None
    ciclo, desde = bloqueio
    return orientacao_bloqueio(user, contrato, ciclo, desde, cache=cache)


def orientacao_contrato(user, contrato, cache=None):
    """Orientação pelo primeiro ciclo bloqueado do contrato (geração em lote),
    ou None se não há ciclo vencido sem reajuste."""
    from dateutil.relativedelta import relativedelta
    ciclo = contrato.get_primeiro_ciclo_bloqueado()
    if not ciclo:
        return None
    prazo = contrato.prazo_reajuste_meses or 12
    desde = contrato.data_contrato + relativedelta(months=(ciclo - 1) * prazo)
    return orientacao_bloqueio(user, contrato, ciclo, desde, cache=cache)


def ciclos_aplicados_por_contrato(contrato_ids):
    """{contrato_id: {ciclos aplicados}} numa consulta só."""
    from financeiro.models import Reajuste
    mapa = {cid: set() for cid in contrato_ids}
    for cid, ciclo in (Reajuste.objects
                       .filter(contrato_id__in=list(contrato_ids), aplicado=True)
                       .values_list('contrato_id', 'ciclo')):
        mapa.setdefault(cid, set()).add(ciclo)
    return mapa
