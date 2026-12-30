"""
Barreira visual da permissão de escrita (decisão de 30/12/2026).

Quem só tem leitura numa imobiliária vê os botões de editar e excluir em cinza,
desativados e com a explicação na dica; o botão não some (sumir parece erro ou
falta). A barreira de execução continua no servidor (middleware
`IsolamentoAcessoMiddleware`, views de imóvel e comprador): a tela só antecipa o
que o servidor recusaria, com a MESMA regra:

- objeto com imobiliária (contrato, imóvel, conta) ou com contrato (parcela,
  reajuste, intermediária, minuta, faixa de juros): `AcessoUsuario` ativo da
  imobiliária com `pode_editar` / `pode_excluir` (= usuario_pode_editar/excluir);
- imobiliária: o próprio acesso;
- comprador (pode estar em mais de uma imobiliária): `compradores_alteraveis`.

Uso:
    {% load permissoes_tags %}
    <a href="…" class="btn …" {% somente_leitura contrato 'editar' %}>…</a>
    <div{% area_somente_leitura object 'editar' %}>{% crispy form %}</div>  {# botões de envio da área #}
    pode_editar: {% permite contrato 'editar' %},   {# true/false para o JS #}
"""
import logging

from django import template
from django.utils.html import format_html

logger = logging.getLogger(__name__)
register = template.Library()

ACOES = ('editar', 'excluir')
MENSAGEM = {
    'editar': 'Somente leitura: seu acesso a esta imobiliária não permite editar.',
    'excluir': 'Somente leitura: seu acesso a esta imobiliária não permite excluir.',
}


def _ids_com_permissao(request, acao):
    """Ids das imobiliárias com a permissão (None = todas). Um cálculo por requisição."""
    cache = getattr(request, '_ms_permissoes_escrita', None)
    if cache is None:
        cache = {}
        request._ms_permissoes_escrita = cache
    if acao not in cache:
        from core.models import AcessoUsuario, usuario_tem_permissao_total
        user = request.user
        if not getattr(user, 'is_authenticated', False):
            cache[acao] = set()
        elif usuario_tem_permissao_total(user):
            cache[acao] = None
        else:
            flag = 'pode_excluir' if acao == 'excluir' else 'pode_editar'
            cache[acao] = set(AcessoUsuario.objects.filter(
                usuario=user, ativo=True, **{flag: True},
            ).values_list('imobiliaria_id', flat=True))
    return cache[acao]


def _compradores_com_permissao(request, acao):
    """Ids dos compradores que o usuário pode `acao` (mesma regra da view). Um cálculo por requisição."""
    chave = f'comprador_{acao}'
    cache = getattr(request, '_ms_permissoes_escrita', None)
    if cache is None:
        cache = {}
        request._ms_permissoes_escrita = cache
    if chave not in cache:
        from core.models import Comprador, compradores_alteraveis
        cache[chave] = set(
            compradores_alteraveis(request.user, Comprador.objects.all(), acao=acao)
            .values_list('pk', flat=True)
        )
    return cache[chave]


def _imobiliaria_id(obj):
    from core.models import Imobiliaria
    if isinstance(obj, Imobiliaria):
        return obj.pk
    if getattr(obj, 'imobiliaria_id', None) is not None:
        return obj.imobiliaria_id
    contrato = getattr(obj, 'contrato', None)
    if contrato is not None and getattr(contrato, 'imobiliaria_id', None) is not None:
        return contrato.imobiliaria_id
    # Remessa e retorno CNAB: pela conta bancária (como o middleware)
    conta = getattr(obj, 'conta_bancaria', None)
    if conta is not None and getattr(conta, 'imobiliaria_id', None) is not None:
        return conta.imobiliaria_id
    return None


def pode(request, obj, acao='editar'):
    """True se o usuário da requisição pode `acao` ('editar' ou 'excluir') sobre `obj`."""
    if acao not in ACOES:
        raise ValueError(f'acao inválida: {acao!r}')
    if request is None or obj is None:
        return False
    from core.models import Comprador
    if isinstance(obj, Comprador):
        return obj.pk in _compradores_com_permissao(request, acao)
    ids = _ids_com_permissao(request, acao)
    if ids is None:
        return True
    imob_id = _imobiliaria_id(obj)
    if imob_id is None:
        # Sem imobiliária resolvível a tela não bloqueia; o servidor decide.
        logger.debug('permissoes_tags: sem imobiliária para %r', obj)
        return True
    return imob_id in ids


@register.simple_tag(takes_context=True)
def permite(context, obj, acao='editar'):
    """'true' / 'false' (para montar os dados das grades em JS)."""
    return 'true' if pode(context.get('request'), obj, acao) else 'false'


@register.simple_tag(takes_context=True)
def somente_leitura(context, obj, acao='editar'):
    """Atributos do botão desativado quando não há permissão; vazio quando há."""
    if pode(context.get('request'), obj, acao):
        return ''
    return format_html(
        ' aria-disabled="true" data-somente-leitura="{}"', MENSAGEM[acao]
    )


@register.simple_tag(takes_context=True)
def area_somente_leitura(context, obj, acao='editar'):
    """Marca uma área (ex.: formulário do crispy) cujos botões de envio o
    ms-permissao.js deixa desativados. Sem objeto (cadastro novo), não marca."""
    if obj is None or getattr(obj, 'pk', None) is None or pode(context.get('request'), obj, acao):
        return ''
    return format_html(' data-ms-area-somente-leitura="{}"', acao)
