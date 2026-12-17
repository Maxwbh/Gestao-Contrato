"""
D34 (bug 35) — CPF/CNPJ repetido entre imobiliárias.

A conta do portal fica ligada ao cadastro com que foi criada. Outro cadastro
de comprador com o mesmo documento (mantido por outra imobiliária) só passa a
aparecer no portal depois de verificado:

1. código de confirmação enviado ao e-mail ou WhatsApp registrado **no
   cadastro da outra imobiliária** (validade curta, tentativas e envios
   limitados; o modo de teste D01 vale como em qualquer envio); ou
2. confirmação pela própria imobiliária daquele cadastro, quando os contatos
   faltam ou o comprador não tem acesso a eles.

A coincidência de documento, sozinha, nunca libera nada. Os cadastros
administrativos não são alterados nem unificados.
"""
import re
import secrets
from datetime import timedelta

from django.contrib.auth.hashers import check_password, make_password
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone

from core.models import Comprador

from .models import AcessoComprador, VinculoCadastroPortal

CODIGO_VALIDADE = timedelta(minutes=10)
CODIGO_MAX_TENTATIVAS = 5
ENVIO_INTERVALO_MINIMO = timedelta(seconds=60)
ENVIO_MAX_POR_VINCULO = 5

_V = VinculoCadastroPortal


# =============================================================================
# Documento
# =============================================================================

def _documento_normalizado(comprador):
    bruto = comprador.cpf if comprador.tipo_pessoa == 'PF' else comprador.cnpj
    return re.sub(r'[^0-9A-Za-z]', '', bruto or '').upper()


def q_mesmo_documento(comprador):
    """Q dos cadastros com o mesmo CPF/CNPJ do comprador (None sem documento)."""
    doc = _documento_normalizado(comprador)
    if len(doc) == 11 and comprador.tipo_pessoa == 'PF':
        fmt = f'{doc[:3]}.{doc[3:6]}.{doc[6:9]}-{doc[9:]}'
        return Q(tipo_pessoa='PF') & (Q(cpf=doc) | Q(cpf=fmt))
    if len(doc) == 14 and comprador.tipo_pessoa == 'PJ':
        fmt = f'{doc[:2]}.{doc[2:5]}.{doc[5:8]}/{doc[8:12]}-{doc[12:]}'
        return Q(tipo_pessoa='PJ') & (Q(cnpj__iexact=doc) | Q(cnpj__iexact=fmt))
    return None


def _acesso_ativo(acesso):
    return acesso is not None and acesso.ativo


# =============================================================================
# Escopo do portal
# =============================================================================

def cadastros_da_conta(acesso):
    """
    IDs dos cadastros cujos contratos a conta enxerga: o cadastro próprio e os
    vínculos VERIFICADOS cujo documento ainda coincide com o da conta. Vínculo
    pendente, recusado ou revogado não entra.
    """
    if not _acesso_ativo(acesso):
        return []
    ids = [acesso.comprador_id]
    q_doc = q_mesmo_documento(acesso.comprador)
    if q_doc is None:
        return ids
    verificados = (
        Comprador.objects.filter(q_doc)
        .filter(vinculos_portal__acesso=acesso,
                vinculos_portal__status=_V.STATUS_VERIFICADO)
        .exclude(pk=acesso.comprador_id)
        .values_list('pk', flat=True)
        .distinct()
    )
    ids.extend(verificados)
    return ids


def candidatos(acesso):
    """
    Outros cadastros com o mesmo documento que ainda podem ser vinculados:
    sem conta própria no portal e sem vínculo ativo (pendente ou verificado).
    """
    if not _acesso_ativo(acesso):
        return Comprador.objects.none()
    q_doc = q_mesmo_documento(acesso.comprador)
    if q_doc is None:
        return Comprador.objects.none()
    ativos = _V.objects.filter(status__in=_V.STATUS_ATIVOS).values('comprador_id')
    return (
        Comprador.objects.filter(q_doc)
        .exclude(pk=acesso.comprador_id)
        .exclude(pk__in=ativos)
        .filter(acesso_portal__isnull=True)
        .order_by('pk')
    )


def contatos_mascarados(comprador):
    """Contatos do cadastro, mascarados, para a escolha do canal do código."""
    from notificacoes.modo_teste import mascarar_email, mascarar_telefone
    telefone = (comprador.celular or comprador.telefone or '').strip()
    return {
        'email': mascarar_email(comprador.email) if (comprador.email or '').strip() else '',
        'whatsapp': mascarar_telefone(telefone) if telefone else '',
    }


# =============================================================================
# Fluxo do comprador
# =============================================================================

class ErroVinculo(Exception):
    """Pedido de vínculo recusado; a mensagem vai para a tela."""


def _candidato_valido(acesso, comprador_id):
    """
    Cadastro que a conta pode pedir para vincular: um candidato livre ou um
    pedido desta conta ainda aguardando o código. Outro caso → ErroVinculo.
    """
    q_doc = q_mesmo_documento(acesso.comprador) if _acesso_ativo(acesso) else None
    if q_doc is None:
        raise ErroVinculo('Cadastro não encontrado ou já vinculado.')
    pendentes_da_conta = _V.objects.filter(
        acesso=acesso, status=_V.STATUS_AGUARDANDO_CODIGO).values('comprador_id')
    comprador = (
        Comprador.objects.filter(q_doc, pk=comprador_id)
        .exclude(pk=acesso.comprador_id)
        .filter(Q(pk__in=candidatos(acesso).values('pk')) | Q(pk__in=pendentes_da_conta))
        .first()
    )
    if comprador is None:
        raise ErroVinculo('Cadastro não encontrado ou já vinculado.')
    return comprador


def _vinculo_aberto(acesso, comprador, status, usuario):
    """Vínculo ativo da conta para o cadastro; cria se não houver."""
    existente = _V.objects.filter(
        acesso=acesso, comprador=comprador, status__in=_V.STATUS_ATIVOS
    ).first()
    if existente:
        return existente
    try:
        with transaction.atomic():
            return _V.objects.create(
                acesso=acesso, comprador=comprador, status=status, solicitado_por=usuario,
            )
    except IntegrityError:
        raise ErroVinculo('Este cadastro já tem um vínculo em andamento.')


def solicitar_codigo(acesso, comprador_id, canal, usuario):
    """
    Envia um código ao contato registrado no cadastro da outra imobiliária.
    Retorna o vínculo (AGUARDANDO_CODIGO). Levanta ErroVinculo.
    """
    from notificacoes.modo_teste import EnvioBloqueadoModoTeste

    if canal not in (_V.CANAL_EMAIL, _V.CANAL_WHATSAPP):
        raise ErroVinculo('Canal inválido.')
    comprador = _candidato_valido(acesso, comprador_id)
    if canal == _V.CANAL_EMAIL:
        destino = (comprador.email or '').strip()
    else:
        destino = (comprador.celular or comprador.telefone or '').strip()
    if not destino:
        raise ErroVinculo(
            'Esse cadastro não tem o contato escolhido. Peça a validação à imobiliária.')

    vinculo = _vinculo_aberto(acesso, comprador, _V.STATUS_AGUARDANDO_CODIGO, usuario)
    if vinculo.status != _V.STATUS_AGUARDANDO_CODIGO:
        raise ErroVinculo('Este cadastro já está aguardando a validação da imobiliária.')
    agora = timezone.now()
    if vinculo.envios_codigo >= ENVIO_MAX_POR_VINCULO:
        raise ErroVinculo(
            'Limite de códigos atingido. Peça a validação à imobiliária.')
    if vinculo.ultimo_envio_em and agora - vinculo.ultimo_envio_em < ENVIO_INTERVALO_MINIMO:
        raise ErroVinculo('Aguarde um minuto antes de pedir outro código.')

    codigo = f'{secrets.randbelow(10 ** 6):06d}'
    contatos = contatos_mascarados(comprador)
    vinculo.canal_codigo = canal
    vinculo.destino_mascarado = contatos['email' if canal == _V.CANAL_EMAIL else 'whatsapp']
    vinculo.codigo_hash = make_password(codigo)
    vinculo.codigo_expira_em = agora + CODIGO_VALIDADE
    vinculo.tentativas = 0
    vinculo.envios_codigo += 1
    vinculo.ultimo_envio_em = agora
    vinculo.save()

    minutos = int(CODIGO_VALIDADE.total_seconds() // 60)
    texto = (
        f'Código para vincular um cadastro ao Portal do Comprador: {codigo}. '
        f'Válido por {minutos} minutos. Se você não fez esse pedido, ignore esta '
        f'mensagem e avise a imobiliária.'
    )
    try:
        if canal == _V.CANAL_EMAIL:
            from notificacoes.services import ServicoEmail
            ServicoEmail.enviar(destino, 'Código de confirmação — Portal do Comprador', texto)
        else:
            from notificacoes.services import ServicoWhatsApp
            ServicoWhatsApp.enviar(destino, texto)
    except EnvioBloqueadoModoTeste:
        _invalidar_codigo(vinculo)
        raise ErroVinculo('Envio bloqueado: o sistema está em modo de teste sem destinatário de teste.')
    except Exception:
        _invalidar_codigo(vinculo)
        raise ErroVinculo('Não foi possível enviar o código agora. Tente mais tarde.')
    return vinculo


def _invalidar_codigo(vinculo):
    vinculo.codigo_hash = ''
    vinculo.codigo_expira_em = None
    vinculo.save(update_fields=['codigo_hash', 'codigo_expira_em'])


def confirmar_codigo(vinculo, codigo):
    """Confere o código. Retorna True se verificou; levanta ErroVinculo."""
    erro = _conferir_codigo(vinculo, codigo)
    if erro:
        raise ErroVinculo(erro)
    return True


def _conferir_codigo(vinculo, codigo):
    """Grava o resultado da conferência e devolve a mensagem de erro (ou '')."""
    with transaction.atomic():
        vinculo = _V.objects.select_for_update().select_related('acesso__comprador').get(pk=vinculo.pk)
        if vinculo.status != _V.STATUS_AGUARDANDO_CODIGO or not vinculo.codigo_hash:
            return 'Não há código válido. Peça um novo código.'
        if not vinculo.codigo_expira_em or timezone.now() > vinculo.codigo_expira_em:
            vinculo.codigo_hash = ''
            vinculo.save(update_fields=['codigo_hash'])
            return 'O código expirou. Peça um novo código.'
        if vinculo.tentativas >= CODIGO_MAX_TENTATIVAS:
            return 'Tentativas esgotadas. Peça um novo código.'
        codigo = re.sub(r'\D', '', codigo or '')
        if not codigo or not check_password(codigo, vinculo.codigo_hash):
            vinculo.tentativas += 1
            campos = ['tentativas']
            if vinculo.tentativas >= CODIGO_MAX_TENTATIVAS:
                vinculo.codigo_hash = ''
                campos.append('codigo_hash')
            vinculo.save(update_fields=campos)
            restantes = CODIGO_MAX_TENTATIVAS - vinculo.tentativas
            if restantes <= 0:
                return 'Código incorreto. Tentativas esgotadas: peça um novo código.'
            return f'Código incorreto. Restam {restantes} tentativa(s).'
        # O documento precisa continuar igual no momento da confirmação.
        q_doc = q_mesmo_documento(vinculo.acesso.comprador)
        if q_doc is None or not Comprador.objects.filter(q_doc, pk=vinculo.comprador_id).exists():
            return 'Os dados do cadastro mudaram. Fale com a imobiliária.'
        vinculo.status = _V.STATUS_VERIFICADO
        vinculo.metodo = (_V.METODO_CODIGO_EMAIL if vinculo.canal_codigo == _V.CANAL_EMAIL
                          else _V.METODO_CODIGO_WHATSAPP)
        vinculo.verificado_em = timezone.now()
        vinculo.codigo_hash = ''
        vinculo.codigo_expira_em = None
        vinculo.save()
    return ''


def pedir_validacao_imobiliaria(acesso, comprador_id, usuario):
    """Contatos faltando ou divergentes: a imobiliária do cadastro decide."""
    comprador = _candidato_valido(acesso, comprador_id)
    vinculo = _vinculo_aberto(acesso, comprador, _V.STATUS_AGUARDANDO_IMOBILIARIA, usuario)
    if vinculo.status not in (_V.STATUS_AGUARDANDO_CODIGO, _V.STATUS_AGUARDANDO_IMOBILIARIA):
        raise ErroVinculo('Este pedido não pode mais ser alterado.')
    vinculo.status = _V.STATUS_AGUARDANDO_IMOBILIARIA
    vinculo.codigo_hash = ''
    vinculo.codigo_expira_em = None
    vinculo.save()
    return vinculo


def revogar(vinculo, usuario, motivo=''):
    """Encerra o vínculo (pendente ou verificado), mantendo o histórico."""
    if vinculo.status not in _V.STATUS_ATIVOS:
        raise ErroVinculo('Este vínculo já está encerrado.')
    vinculo.status = _V.STATUS_REVOGADO
    vinculo.revogado_em = timezone.now()
    vinculo.revogado_por = usuario
    vinculo.motivo = (motivo or '').strip()[:500]
    vinculo.codigo_hash = ''
    vinculo.codigo_expira_em = None
    vinculo.save()
    return vinculo


# =============================================================================
# Lado da imobiliária (tratamento de divergências)
# =============================================================================

def pode_decidir_vinculos(user):
    """Quem administra a imobiliária (perfil administrador) ou o superusuário (D30)."""
    from core.models import pode_gerenciar_usuarios
    return pode_gerenciar_usuarios(user)


def vinculos_da_imobiliaria(user):
    """
    Vínculos cujo cadastro vinculado está no escopo do usuário (D17). O
    cadastro de origem da conta (de outra imobiliária) não entra no escopo.
    """
    from core.models import compradores_visiveis
    if not pode_decidir_vinculos(user):
        return _V.objects.none()
    visiveis = compradores_visiveis(user).values('pk')
    return _V.objects.filter(comprador_id__in=visiveis).select_related('comprador')


def decidir(vinculo, usuario, confirmar, motivo=''):
    """Confirma ou recusa um vínculo pendente de validação."""
    with transaction.atomic():
        vinculo = _V.objects.select_for_update().get(pk=vinculo.pk)
        if vinculo.status != _V.STATUS_AGUARDANDO_IMOBILIARIA:
            raise ErroVinculo('Este pedido não está pendente de validação.')
        agora = timezone.now()
        vinculo.decidido_por = usuario
        vinculo.decidido_em = agora
        if confirmar:
            q_doc = q_mesmo_documento(vinculo.acesso.comprador)
            if q_doc is None or not Comprador.objects.filter(q_doc, pk=vinculo.comprador_id).exists():
                raise ErroVinculo('O documento do cadastro não confere com o da conta.')
            vinculo.status = _V.STATUS_VERIFICADO
            vinculo.metodo = _V.METODO_IMOBILIARIA
            vinculo.verificado_em = agora
        else:
            vinculo.status = _V.STATUS_RECUSADO
            vinculo.motivo = (motivo or '').strip()[:500]
        vinculo.save()
    return vinculo


__all__ = [
    'AcessoComprador', 'ErroVinculo', 'cadastros_da_conta', 'candidatos',
    'contatos_mascarados', 'solicitar_codigo', 'confirmar_codigo',
    'pedir_validacao_imobiliaria', 'revogar', 'vinculos_da_imobiliaria', 'decidir',
    'pode_decidir_vinculos',
]
