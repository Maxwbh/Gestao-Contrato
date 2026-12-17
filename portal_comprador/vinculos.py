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
from django.db.models import Q, Sum
from django.utils import timezone

from core.models import Comprador

from .models import AcessoComprador, VinculoCadastroPortal

CODIGO_VALIDADE = timedelta(minutes=10)
CODIGO_MAX_TENTATIVAS = 5
ENVIO_INTERVALO_MINIMO = timedelta(seconds=60)
ENVIO_MAX_POR_VINCULO = 5
# Os limites de envio e de tentativas valem por par (conta do portal, cadastro)
# nesta janela, somando todos os vínculos do par — revogar um pedido pendente e
# pedir de novo não zera os contadores.
JANELA_LIMITES = timedelta(hours=24)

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

    codigo = f'{secrets.randbelow(10 ** 6):06d}'
    contatos = contatos_mascarados(comprador)
    with transaction.atomic():
        # Serializa os pedidos da conta: dois pedidos simultâneos não passam
        # juntos pelas verificações de intervalo e de limite.
        AcessoComprador.objects.select_for_update().filter(pk=acesso.pk).first()
        vinculo = _vinculo_aberto(acesso, comprador, _V.STATUS_AGUARDANDO_CODIGO, usuario)
        vinculo = _V.objects.select_for_update().get(pk=vinculo.pk)
        if vinculo.status != _V.STATUS_AGUARDANDO_CODIGO:
            raise ErroVinculo('Este cadastro já está aguardando a validação da imobiliária.')
        agora = timezone.now()
        if vinculo.ultimo_envio_em and agora - vinculo.ultimo_envio_em < ENVIO_INTERVALO_MINIMO:
            raise ErroVinculo('Aguarde um minuto antes de pedir outro código.')
        if vinculo.ultimo_envio_em and vinculo.ultimo_envio_em < agora - JANELA_LIMITES:
            # Janela vencida: os contadores deste vínculo deixam de contar.
            vinculo.envios_codigo = 0
            vinculo.tentativas = 0
        envios, falhas = _uso_do_par(acesso.pk, comprador.pk, agora, excluir=vinculo.pk)
        envios += vinculo.envios_codigo
        falhas += vinculo.tentativas
        if envios >= ENVIO_MAX_POR_VINCULO:
            raise ErroVinculo(
                'Limite de códigos atingido. Peça a validação à imobiliária.')
        if falhas >= CODIGO_MAX_TENTATIVAS:
            raise ErroVinculo(
                'Tentativas esgotadas. Peça a validação à imobiliária.')

        vinculo.canal_codigo = canal
        vinculo.destino_mascarado = contatos['email' if canal == _V.CANAL_EMAIL else 'whatsapp']
        vinculo.codigo_hash = make_password(codigo)
        vinculo.codigo_expira_em = agora + CODIGO_VALIDADE
        # As tentativas erradas não são zeradas pelo novo código: o limite
        # vale para o par na janela, não para cada código.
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


def _uso_do_par(acesso_id, comprador_id, agora, excluir=None):
    """
    (códigos enviados, tentativas erradas) do par conta/cadastro na janela,
    somando todos os vínculos do par (inclusive revogados). As tentativas só
    existem até 10 min depois do envio, então o último envio data a linha.
    """
    qs = _V.objects.filter(
        acesso_id=acesso_id, comprador_id=comprador_id,
        ultimo_envio_em__gte=agora - JANELA_LIMITES,
    )
    if excluir is not None:
        qs = qs.exclude(pk=excluir)
    tot = qs.aggregate(envios=Sum('envios_codigo'), falhas=Sum('tentativas'))
    return tot['envios'] or 0, tot['falhas'] or 0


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
        # Tentativas erradas do par (conta, cadastro) na janela, somando os
        # vínculos anteriores: revogar e pedir de novo não devolve tentativas.
        _, falhas_outros = _uso_do_par(vinculo.acesso_id, vinculo.comprador_id,
                                       timezone.now(), excluir=vinculo.pk)
        if vinculo.tentativas + falhas_outros >= CODIGO_MAX_TENTATIVAS:
            vinculo.codigo_hash = ''
            vinculo.save(update_fields=['codigo_hash'])
            return 'Tentativas esgotadas. Peça a validação à imobiliária.'
        codigo = re.sub(r'\D', '', codigo or '')
        if not codigo or not check_password(codigo, vinculo.codigo_hash):
            vinculo.tentativas += 1
            campos = ['tentativas']
            restantes = CODIGO_MAX_TENTATIVAS - vinculo.tentativas - falhas_outros
            if restantes <= 0:
                vinculo.codigo_hash = ''
                campos.append('codigo_hash')
            vinculo.save(update_fields=campos)
            if restantes <= 0:
                return 'Código incorreto. Tentativas esgotadas: peça a validação à imobiliária.'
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
    """
    Encerra o vínculo (pendente ou verificado), mantendo o histórico. Usada
    direto pelo comprador no portal; a gestão passa por
    ``revogar_pela_gestao`` (permissão, motivo obrigatório e auditoria).
    """
    if vinculo.status not in _V.STATUS_ATIVOS:
        raise ErroVinculo('Este vínculo já está encerrado.')
    vinculo.status = _V.STATUS_REVOGADO
    vinculo.revogado_em = timezone.now()
    vinculo.revogado_por = usuario
    vinculo.motivo = _motivo_limpo(motivo)
    vinculo.codigo_hash = ''
    vinculo.codigo_expira_em = None
    vinculo.save()
    return vinculo


# =============================================================================
# Lado da imobiliária (tratamento de divergências)
#
# D34 (rev. 2):
# - Quem valida é o administrador (perfil ADMIN, acesso ativo) de uma
#   imobiliária responsável pelo cadastro vinculado — a que tem o vínculo
#   cadastral (D17) ou contrato com ele. Staff, por si só, não conta.
# - O administrador global (superusuário) pode intervir em qualquer vínculo,
#   sempre com justificativa; a intervenção fica marcada no registro e vai
#   para o log de auditoria.
# - Responsável, data/hora e motivo ficam no próprio vínculo, separados para
#   a decisão (aprovação/recusa) e para a revogação.
# =============================================================================

PAPEL_LOCAL = 'LOCAL'
PAPEL_GLOBAL = 'GLOBAL'
MOTIVO_MAX = 500


def eh_administrador_global(user):
    """Administrador global para a D34: só o superusuário (staff não basta)."""
    return bool(getattr(user, 'is_authenticated', False) and user.is_active
                and user.is_superuser)


def imobiliarias_administradas(user):
    """
    IDs das imobiliárias que o usuário administra localmente: perfil
    administrador e acesso ativo à imobiliária (ativa). Não usa o "acesso a
    todas" de staff/superusuário.
    """
    from core.models import AcessoUsuario, PerfilUsuario
    if not getattr(user, 'is_authenticated', False) or not user.is_active:
        return []
    perfil = getattr(user, 'perfil', None)
    if not (perfil and perfil.papel == PerfilUsuario.PAPEL_ADMIN):
        return []
    return list(
        AcessoUsuario.objects.filter(usuario=user, ativo=True, imobiliaria__ativo=True)
        .values_list('imobiliaria_id', flat=True).distinct()
    )


def _cadastros_das_imobiliarias(imob_ids):
    """Cadastros pelos quais as imobiliárias respondem (vínculo D17 ou contrato)."""
    return Comprador.objects.filter(
        Q(vinculos_imobiliaria__imobiliaria_id__in=imob_ids)
        | Q(contratos__imobiliaria_id__in=imob_ids)
    ).values('pk')


def vinculos_do_admin_local(user):
    """Vínculos cujo cadastro vinculado é de uma imobiliária que o usuário administra."""
    imob_ids = imobiliarias_administradas(user)
    if not imob_ids:
        return _V.objects.none()
    return _V.objects.filter(comprador_id__in=_cadastros_das_imobiliarias(imob_ids))


def pode_decidir_vinculos(user):
    """Acessa a tela de vínculos: administrador local de alguma imobiliária ou global."""
    return eh_administrador_global(user) or bool(imobiliarias_administradas(user))


def vinculos_da_imobiliaria(user):
    """
    Vínculos que o usuário pode tratar: os do seu escopo de administrador
    local e, para o administrador global, todos (como intervenção). O
    cadastro de origem da conta (de outra imobiliária) não entra no escopo.
    """
    if eh_administrador_global(user):
        qs = _V.objects.all()
    else:
        qs = vinculos_do_admin_local(user)
    return qs.select_related('comprador')


def papel_na_decisao(user, vinculo):
    """LOCAL (administrador da imobiliária do cadastro), GLOBAL (intervenção) ou None."""
    if vinculos_do_admin_local(user).filter(pk=vinculo.pk).exists():
        return PAPEL_LOCAL
    if eh_administrador_global(user):
        return PAPEL_GLOBAL
    return None


def _motivo_limpo(motivo):
    return (motivo or '').strip()[:MOTIVO_MAX]


def _auditar(usuario, acao, vinculo, papel, motivo, request=None):
    from core.models import registrar_auditoria
    global_ = papel == PAPEL_GLOBAL
    descricao = {
        'VINCULO_PORTAL_APROVADO': 'Vínculo de cadastro no portal aprovado',
        'VINCULO_PORTAL_RECUSADO': 'Vínculo de cadastro no portal recusado',
        'VINCULO_PORTAL_REVOGADO': 'Vínculo de cadastro no portal revogado',
    }[acao]
    if global_:
        descricao += ' (intervenção do administrador global)'
    registrar_auditoria(
        request or usuario, acao, entidade='VinculoCadastroPortal', entidade_pk=vinculo.pk,
        descricao=f'{descricao}. Motivo: {motivo}' if motivo else descricao,
        dados={
            'vinculo_id': vinculo.pk,
            'comprador_id': vinculo.comprador_id,
            'intervencao_global': global_,
            'motivo': motivo,
            'imobiliarias_administradas': [] if global_ else imobiliarias_administradas(usuario),
        },
    )


def decidir(vinculo, usuario, confirmar, motivo='', request=None):
    """
    Aprova ou recusa um vínculo pendente de validação.

    - Administrador local: motivo obrigatório só na recusa.
    - Administrador global: justificativa sempre obrigatória; a decisão fica
      marcada como intervenção.
    """
    papel = papel_na_decisao(usuario, vinculo)
    if papel is None:
        raise ErroVinculo('Você não pode decidir este pedido.')
    motivo = _motivo_limpo(motivo)
    if papel == PAPEL_GLOBAL and not motivo:
        raise ErroVinculo('Informe a justificativa da intervenção do administrador global.')
    if not confirmar and not motivo:
        raise ErroVinculo('Informe o motivo da recusa.')
    with transaction.atomic():
        vinculo = _V.objects.select_for_update().get(pk=vinculo.pk)
        if vinculo.status != _V.STATUS_AGUARDANDO_IMOBILIARIA:
            raise ErroVinculo('Este pedido não está pendente de validação.')
        agora = timezone.now()
        vinculo.decidido_por = usuario
        vinculo.decidido_em = agora
        vinculo.motivo_decisao = motivo
        vinculo.decisao_intervencao_global = papel == PAPEL_GLOBAL
        if confirmar:
            q_doc = q_mesmo_documento(vinculo.acesso.comprador)
            if q_doc is None or not Comprador.objects.filter(q_doc, pk=vinculo.comprador_id).exists():
                raise ErroVinculo('O documento do cadastro não confere com o da conta.')
            vinculo.status = _V.STATUS_VERIFICADO
            vinculo.metodo = _V.METODO_IMOBILIARIA
            vinculo.verificado_em = agora
        else:
            vinculo.status = _V.STATUS_RECUSADO
        vinculo.save()
    _auditar(usuario, 'VINCULO_PORTAL_APROVADO' if confirmar else 'VINCULO_PORTAL_RECUSADO',
             vinculo, papel, motivo, request)
    return vinculo


def revogar_pela_gestao(vinculo, usuario, motivo, request=None):
    """
    Revogação pela gestão (vínculo pendente ou verificado), sempre com motivo.
    Pelo administrador global, fica marcada como intervenção.
    """
    papel = papel_na_decisao(usuario, vinculo)
    if papel is None:
        raise ErroVinculo('Você não pode revogar este vínculo.')
    motivo = _motivo_limpo(motivo)
    if not motivo:
        raise ErroVinculo(
            'Informe a justificativa da intervenção do administrador global.'
            if papel == PAPEL_GLOBAL else 'Informe o motivo da revogação.')
    with transaction.atomic():
        vinculo = _V.objects.select_for_update().get(pk=vinculo.pk)
        vinculo.revogacao_intervencao_global = papel == PAPEL_GLOBAL
        revogar(vinculo, usuario, motivo)
    _auditar(usuario, 'VINCULO_PORTAL_REVOGADO', vinculo, papel, motivo, request)
    return vinculo


# =============================================================================
# Indicadores da lista de compradores
# =============================================================================

def indicadores_compradores(user):
    """
    Indicadores da lista de compradores, no escopo do usuário (D17):

    - ``cadastrados``: compradores ativos visíveis;
    - ``com_acesso_portal``: desses, os que aparecem no portal — conta própria
      ativa ou vínculo verificado com uma conta ativa;
    - ``vinculos_pendentes``: pedidos aguardando aprovação que o usuário pode
      decidir (``None`` para quem não acessa a tela de vínculos).
    """
    from core.models import compradores_visiveis
    base = compradores_visiveis(user, Comprador.objects.filter(ativo=True))
    com_acesso = base.filter(
        Q(acesso_portal__ativo=True)
        | Q(vinculos_portal__status=_V.STATUS_VERIFICADO, vinculos_portal__acesso__ativo=True)
    ).values('pk').distinct().count()
    pendentes = None
    if pode_decidir_vinculos(user):
        pendentes = vinculos_da_imobiliaria(user).filter(
            status=_V.STATUS_AGUARDANDO_IMOBILIARIA).count()
    return {
        'cadastrados': base.count(),
        'com_acesso_portal': com_acesso,
        'vinculos_pendentes': pendentes,
    }


__all__ = [
    'AcessoComprador', 'ErroVinculo', 'cadastros_da_conta', 'candidatos',
    'contatos_mascarados', 'solicitar_codigo', 'confirmar_codigo',
    'pedir_validacao_imobiliaria', 'revogar', 'vinculos_da_imobiliaria', 'decidir',
    'pode_decidir_vinculos', 'revogar_pela_gestao', 'papel_na_decisao',
    'eh_administrador_global', 'imobiliarias_administradas', 'indicadores_compradores',
]
