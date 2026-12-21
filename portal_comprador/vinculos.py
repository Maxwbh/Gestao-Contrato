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

Revisão do portal (item 13 e ajustes):
- a aprovação pelo administrador de uma imobiliária libera só os contratos
  das imobiliárias que ele administra (``imobiliarias_aprovadas``); o código
  e a intervenção do administrador global liberam o cadastro todo;
- o vínculo guarda o documento da verificação e deixa de valer se ele mudar;
- intervalo e limites de envio valem por conta e cadastro, somando todos os
  vínculos do par; pedido "aguardando código" parado expira;
- cada mudança de estado grava o LogAuditoria na mesma transação.
"""
import logging
import re
import secrets
from datetime import timedelta

from django.contrib.auth.hashers import check_password, make_password
from django.db import IntegrityError, transaction
from django.db.models import Max, Q, Sum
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
logger = logging.getLogger(__name__)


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
    # Conta ainda não confirmada pelo e-mail do cadastro não enxerga nada.
    return acesso is not None and acesso.ativo and acesso.email_verificado


# =============================================================================
# Auditoria (LogAuditoria, na mesma transação da mudança de estado)
# =============================================================================

def _imobiliarias_responsaveis(comprador_id):
    """IDs das imobiliárias que respondem pelo cadastro (vínculo D17 ou contrato)."""
    from core.models import Imobiliaria
    return sorted(set(
        Imobiliaria.objects.filter(
            Q(contratos__comprador_id=comprador_id)
            | Q(vinculos_comprador__comprador_id=comprador_id)
        ).values_list('pk', flat=True)
    ))


_DESCRICOES_AUDITORIA = {
    'VINCULO_PORTAL_SOLICITADO': 'Vínculo de cadastro no portal solicitado pelo comprador',
    'VINCULO_PORTAL_CODIGO_ENVIADO': 'Código de vínculo enviado ao contato do cadastro',
    'VINCULO_PORTAL_CODIGO_NAO_ENVIADO': 'Código de vínculo não enviado; código invalidado',
    'VINCULO_PORTAL_CONFIRMADO': 'Vínculo de cadastro confirmado pelo comprador com o código',
    'VINCULO_PORTAL_CANCELADO': 'Vínculo de cadastro encerrado pelo comprador no portal',
    'VINCULO_PORTAL_EXPIRADO': 'Pedido de vínculo expirado sem confirmação do código',
    'VINCULO_PORTAL_APROVADO': 'Vínculo de cadastro no portal aprovado',
    'VINCULO_PORTAL_RECUSADO': 'Vínculo de cadastro no portal recusado',
    'VINCULO_PORTAL_REVOGADO': 'Vínculo de cadastro no portal revogado',
}


def _registrar(quem, acao, vinculo, descricao='', **dados):
    """
    Grava o evento no LogAuditoria. Deve ser chamada dentro da transação da
    mudança de estado: se o registro falhar, a mudança é desfeita junto.
    ``dados`` traz a imobiliária responsável pelo cadastro vinculado.
    """
    from core.models import registrar_auditoria
    responsaveis = _imobiliarias_responsaveis(vinculo.comprador_id)
    registrar_auditoria(
        quem, acao, entidade='VinculoCadastroPortal', entidade_pk=vinculo.pk,
        descricao=descricao or _DESCRICOES_AUDITORIA[acao],
        dados={
            'vinculo_id': vinculo.pk,
            'acesso_id': vinculo.acesso_id,
            'comprador_id': vinculo.comprador_id,
            'situacao': vinculo.status,
            'imobiliaria_id': responsaveis[0] if len(responsaveis) == 1 else None,
            'imobiliarias_responsaveis': responsaveis,
            **dados,
        },
        estrito=True,
    )


# =============================================================================
# Escopo do portal
# =============================================================================

def _documento_confere(vinculo):
    """
    O documento do cadastro vinculado continua o mesmo da verificação. Vínculo
    anterior ao registro do documento (campo vazio) fica só com a comparação
    com o documento da conta, feita por quem chama.
    """
    if not vinculo.documento_verificado:
        return True
    return _documento_normalizado(vinculo.comprador) == vinculo.documento_verificado


def _vinculos_vigentes(acesso):
    """
    Vínculos VERIFICADOS da conta que ainda valem: o documento do cadastro
    vinculado coincide com o da conta e com o registrado na verificação.
    """
    q_doc = q_mesmo_documento(acesso.comprador)
    if q_doc is None:
        return []
    vinculos = (
        _V.objects.filter(acesso=acesso, status=_V.STATUS_VERIFICADO)
        .exclude(comprador_id=acesso.comprador_id)
        .filter(comprador__in=Comprador.objects.filter(q_doc))
        .select_related('comprador')
        .prefetch_related('imobiliarias_aprovadas')
    )
    return [v for v in vinculos if _documento_confere(v)]


def vinculo_vigente(vinculo):
    """True se o vínculo está VERIFICADO e ainda libera contratos (documento igual)."""
    if vinculo.status != _V.STATUS_VERIFICADO or not _acesso_ativo(vinculo.acesso):
        return False
    q_doc = q_mesmo_documento(vinculo.acesso.comprador)
    if q_doc is None or not Comprador.objects.filter(q_doc, pk=vinculo.comprador_id).exists():
        return False
    return _documento_confere(vinculo)


def imobiliarias_liberadas(vinculo):
    """
    None quando o vínculo libera o cadastro todo (código enviado ao contato do
    próprio cadastro, ou intervenção do administrador global); senão, o
    conjunto das imobiliárias cujos contratos a aprovação liberou (13c).
    """
    if vinculo.metodo == _V.METODO_IMOBILIARIA and not vinculo.decisao_intervencao_global:
        return {i.pk for i in vinculo.imobiliarias_aprovadas.all()}
    return None


def escopo_da_conta(acesso):
    """
    O que a conta enxerga: ``(cadastros_inteiros, {cadastro: {imobiliárias}})``.

    - o cadastro próprio da conta, inteiro;
    - cada vínculo VERIFICADO vigente: inteiro (código ou intervenção global)
      ou só os contratos das imobiliárias cujo administrador aprovou.

    Vínculo pendente, recusado, revogado ou com documento alterado não entra.
    """
    if not _acesso_ativo(acesso):
        return [], {}
    inteiros = [acesso.comprador_id]
    parciais = {}
    for v in _vinculos_vigentes(acesso):
        liberadas = imobiliarias_liberadas(v)
        if liberadas is None:
            if v.comprador_id not in inteiros:
                inteiros.append(v.comprador_id)
        elif liberadas:
            parciais.setdefault(v.comprador_id, set()).update(liberadas)
    for cid in inteiros:
        parciais.pop(cid, None)
    return inteiros, parciais


def q_do_escopo(escopo, prefixo=''):
    """
    Q dos contratos do escopo (``escopo_da_conta``). ``prefixo`` é o caminho
    até o contrato: '' (Contrato), 'contrato__' (Parcela),
    'parcela__contrato__' (comprovante, pagamento).
    """
    inteiros, parciais = escopo
    if not inteiros:
        return Q(pk__in=[])
    q = Q(**{f'{prefixo}comprador_id__in': list(inteiros)})
    for cid, imobs in parciais.items():
        q |= Q(**{f'{prefixo}comprador_id': cid, f'{prefixo}imobiliaria_id__in': sorted(imobs)})
    return q


def q_contratos_da_conta(acesso, prefixo=''):
    """Q dos contratos que a conta enxerga (ver ``q_do_escopo``)."""
    return q_do_escopo(escopo_da_conta(acesso), prefixo)


def cadastros_da_conta(acesso):
    """
    IDs dos cadastros com algum contrato visível para a conta: o cadastro
    próprio e os vínculos VERIFICADOS vigentes. Para filtrar contratos, use
    ``q_contratos_da_conta``: um cadastro aprovado pela imobiliária libera só
    os contratos das imobiliárias de quem aprovou.
    """
    inteiros, parciais = escopo_da_conta(acesso)
    return list(inteiros) + [c for c in parciais if c not in inteiros]


def expirar_pedidos_vencidos(**filtros):
    """
    Encerra os pedidos "aguardando código" parados: sem código válido e com o
    último envio (ou o pedido) há mais que a validade do código. Calculado na
    leitura e na próxima ação, sem rotina agendada. Os contadores ficam no
    registro e continuam valendo nos limites do par conta/cadastro.
    """
    agora = timezone.now()
    limite = agora - CODIGO_VALIDADE
    vencidos = _V.objects.filter(status=_V.STATUS_AGUARDANDO_CODIGO, **filtros).filter(
        Q(ultimo_envio_em__lt=limite)
        | Q(ultimo_envio_em__isnull=True, solicitado_em__lt=limite)
    ).filter(Q(codigo_expira_em__isnull=True) | Q(codigo_expira_em__lt=agora))
    encerrados = 0
    for pk in list(vencidos.values_list('pk', flat=True)):
        with transaction.atomic():
            # Atualização condicional: um código enviado nesse meio-tempo
            # mantém o pedido aberto.
            n = vencidos.filter(pk=pk).update(
                status=_V.STATUS_REVOGADO, revogado_em=agora, revogado_por=None,
                motivo=_V.MOTIVO_EXPIRADO, codigo_hash='', codigo_expira_em=None,
            )
            if n:
                _registrar(None, 'VINCULO_PORTAL_EXPIRADO', _V.objects.get(pk=pk))
                encerrados += n
    return encerrados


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
    mesmos = Comprador.objects.filter(q_doc)
    # Pedido parado não segura o cadastro para sempre.
    expirar_pedidos_vencidos(comprador__in=mesmos)
    ativos = _V.objects.filter(status__in=_V.STATUS_ATIVOS).values('comprador_id')
    return (
        mesmos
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


def normalizar_codigo(codigo):
    """Só os dígitos: colar "123 456" ou "123-456" vale como 123456."""
    return re.sub(r'\D', '', codigo or '')


# =============================================================================
# Fluxo do comprador
# =============================================================================

class ErroVinculo(Exception):
    """Pedido de vínculo recusado; a mensagem vai para a tela."""


MSG_ENVIO_INDISPONIVEL = (
    'Não foi possível enviar o código agora. Tente mais tarde ou peça a '
    'validação à imobiliária.'
)
MSG_SITUACAO_MUDOU = 'A situação deste pedido mudou. Confira a tela antes de continuar.'


def _candidato_valido(acesso, comprador_id):
    """
    Cadastro que a conta pode pedir para vincular: um candidato livre ou um
    pedido desta conta ainda aguardando o código. Outro caso → ErroVinculo.
    """
    q_doc = q_mesmo_documento(acesso.comprador) if _acesso_ativo(acesso) else None
    if q_doc is None:
        raise ErroVinculo('Cadastro não encontrado ou já vinculado.')
    livres = candidatos(acesso).values('pk')  # também expira pedidos parados
    pendentes_da_conta = _V.objects.filter(
        acesso=acesso, status=_V.STATUS_AGUARDANDO_CODIGO).values('comprador_id')
    comprador = (
        Comprador.objects.filter(q_doc, pk=comprador_id)
        .exclude(pk=acesso.comprador_id)
        .filter(Q(pk__in=livres) | Q(pk__in=pendentes_da_conta))
        .first()
    )
    if comprador is None:
        raise ErroVinculo('Cadastro não encontrado ou já vinculado.')
    return comprador


def _vinculo_aberto(acesso, comprador, status, usuario, quem=None):
    """
    Vínculo ativo da conta para o cadastro, travado para atualização; cria (e
    audita o pedido) se não houver. Chamar dentro de uma transação.
    """
    existente = _V.objects.select_for_update().filter(
        acesso=acesso, comprador=comprador, status__in=_V.STATUS_ATIVOS
    ).first()
    if existente:
        return existente
    try:
        with transaction.atomic():
            novo = _V.objects.create(
                acesso=acesso, comprador=comprador, status=status, solicitado_por=usuario,
            )
            _registrar(quem or usuario, 'VINCULO_PORTAL_SOLICITADO', novo)
    except IntegrityError:
        raise ErroVinculo('Este cadastro já tem um vínculo em andamento.')
    return _V.objects.select_for_update().get(pk=novo.pk)


def _email_sem_servidor():
    """
    True quando não há servidor de e-mail configurado: sem ConfiguracaoEmail
    ativa e o backend efetivo só escreve a mensagem no console/arquivo.
    """
    from django.conf import settings
    from notificacoes.models import ConfiguracaoEmail
    if ConfiguracaoEmail.objects.filter(ativo=True).exists():
        return False
    backend = getattr(settings, 'EMAIL_BACKEND', '') or ''
    if backend == 'notificacoes.email_backend.ModoTesteEmailBackend':
        backend = getattr(settings, 'EMAIL_BACKEND_REAL', '') or ''
    return backend.endswith(('console.EmailBackend', 'filebased.EmailBackend'))


def _codigo_pode_ir_para_o_console():
    """O código só pode aparecer no console/log em modo de teste (D01) ou DEBUG."""
    from django.conf import settings
    from notificacoes.modo_teste import modo_teste_ativo
    return bool(getattr(settings, 'DEBUG', False)) or modo_teste_ativo()


def _ultimo_envio_do_par(acesso_id, comprador_id):
    """Último código enviado ao cadastro por esta conta, em qualquer vínculo."""
    return _V.objects.filter(
        acesso_id=acesso_id, comprador_id=comprador_id,
    ).aggregate(ultimo=Max('ultimo_envio_em'))['ultimo']


def solicitar_codigo(acesso, comprador_id, canal, usuario, request=None):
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
    if (canal == _V.CANAL_EMAIL and _email_sem_servidor()
            and not _codigo_pode_ir_para_o_console()):
        # Sem servidor de e-mail, a mensagem (com o código) iria para o
        # console/log. Em produção isso nunca acontece: nada é gerado.
        logger.warning('Vínculo D34: e-mail sem servidor configurado; código não gerado.')
        raise ErroVinculo(MSG_ENVIO_INDISPONIVEL)

    quem = request or usuario
    codigo = f'{secrets.randbelow(10 ** 6):06d}'
    contatos = contatos_mascarados(comprador)
    with transaction.atomic():
        # Serializa os pedidos da conta: dois pedidos simultâneos não passam
        # juntos pelas verificações de intervalo e de limite.
        AcessoComprador.objects.select_for_update().filter(pk=acesso.pk).first()
        agora = timezone.now()
        # Intervalo entre envios por conta e cadastro, olhando todos os
        # vínculos do par: cancelar o pedido e pedir de novo não o contorna.
        ultimo = _ultimo_envio_do_par(acesso.pk, comprador.pk)
        if ultimo and agora - ultimo < ENVIO_INTERVALO_MINIMO:
            raise ErroVinculo('Aguarde um minuto antes de pedir outro código.')
        vinculo = _vinculo_aberto(acesso, comprador, _V.STATUS_AGUARDANDO_CODIGO, usuario, quem)
        if vinculo.status != _V.STATUS_AGUARDANDO_CODIGO:
            raise ErroVinculo('Este cadastro já está aguardando a validação da imobiliária.')
        # Janela vencida: os contadores deste vínculo deixam de contar. As
        # tentativas podem ocorrer até a validade do código depois do envio.
        if vinculo.ultimo_envio_em and vinculo.ultimo_envio_em < _inicio_janela_envios(agora):
            vinculo.envios_codigo = 0
        if vinculo.ultimo_envio_em and vinculo.ultimo_envio_em < _inicio_janela_tentativas(agora):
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
        vinculo.save(update_fields=[
            'canal_codigo', 'destino_mascarado', 'codigo_hash', 'codigo_expira_em',
            'envios_codigo', 'tentativas', 'ultimo_envio_em',
        ])
        _registrar(quem, 'VINCULO_PORTAL_CODIGO_ENVIADO', vinculo,
                   canal=canal, destino_mascarado=vinculo.destino_mascarado,
                   envios_na_janela=envios + 1)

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
        # Modo de teste sem destinatário de teste: o comprador vê a mensagem
        # neutra; o detalhe técnico fica no log (sem o código).
        _invalidar_codigo(vinculo, quem, 'modo de teste sem destinatário de teste')
        raise ErroVinculo(MSG_ENVIO_INDISPONIVEL)
    except Exception:
        _invalidar_codigo(vinculo, quem, 'falha no envio')
        raise ErroVinculo(MSG_ENVIO_INDISPONIVEL)
    return vinculo


def _inicio_janela_envios(agora):
    return agora - JANELA_LIMITES


def _inicio_janela_tentativas(agora):
    # Uma tentativa pode acontecer até a validade do código depois do último
    # envio, que é o que data a linha: a janela recua essa validade para não
    # esquecer tentativas feitas há menos de 24 h.
    return agora - JANELA_LIMITES - CODIGO_VALIDADE


def _uso_do_par(acesso_id, comprador_id, agora, excluir=None):
    """
    (códigos enviados, tentativas erradas) do par conta/cadastro na janela,
    somando todos os vínculos do par (inclusive revogados e expirados).
    """
    qs = _V.objects.filter(acesso_id=acesso_id, comprador_id=comprador_id)
    if excluir is not None:
        qs = qs.exclude(pk=excluir)
    envios = qs.filter(ultimo_envio_em__gte=_inicio_janela_envios(agora)).aggregate(
        t=Sum('envios_codigo'))['t']
    falhas = qs.filter(ultimo_envio_em__gte=_inicio_janela_tentativas(agora)).aggregate(
        t=Sum('tentativas'))['t']
    return envios or 0, falhas or 0


def _invalidar_codigo(vinculo, quem, motivo):
    logger.warning('Vínculo D34 #%s: código não enviado (%s).', vinculo.pk, motivo)
    with transaction.atomic():
        n = _V.objects.filter(pk=vinculo.pk, status=_V.STATUS_AGUARDANDO_CODIGO).update(
            codigo_hash='', codigo_expira_em=None)
        if n:
            _registrar(quem, 'VINCULO_PORTAL_CODIGO_NAO_ENVIADO', vinculo, motivo=motivo)
    vinculo.codigo_hash = ''
    vinculo.codigo_expira_em = None


def confirmar_codigo(vinculo, codigo, request=None):
    """Confere o código. Retorna True se verificou; levanta ErroVinculo."""
    erro = _conferir_codigo(vinculo, codigo, request)
    if erro:
        raise ErroVinculo(erro)
    return True


def _conferir_codigo(vinculo, codigo, request=None):
    """Grava o resultado da conferência e devolve a mensagem de erro (ou '')."""
    with transaction.atomic():
        vinculo = _V.objects.select_for_update().select_related('acesso__comprador').get(pk=vinculo.pk)
        quem = request or vinculo.acesso.usuario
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
        codigo = normalizar_codigo(codigo)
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
        vinculo.documento_verificado = _documento_normalizado(vinculo.comprador)
        vinculo.codigo_hash = ''
        vinculo.codigo_expira_em = None
        vinculo.save(update_fields=[
            'status', 'metodo', 'verificado_em', 'documento_verificado',
            'codigo_hash', 'codigo_expira_em',
        ])
        _registrar(quem, 'VINCULO_PORTAL_CONFIRMADO', vinculo, metodo=vinculo.metodo)
    return ''


def pedir_validacao_imobiliaria(acesso, comprador_id, usuario, request=None):
    """Contatos faltando ou divergentes: a imobiliária do cadastro decide."""
    comprador = _candidato_valido(acesso, comprador_id)
    quem = request or usuario
    with transaction.atomic():
        AcessoComprador.objects.select_for_update().filter(pk=acesso.pk).first()
        vinculo = _vinculo_aberto(
            acesso, comprador, _V.STATUS_AGUARDANDO_IMOBILIARIA, usuario, quem)
        if vinculo.status not in (_V.STATUS_AGUARDANDO_CODIGO, _V.STATUS_AGUARDANDO_IMOBILIARIA):
            raise ErroVinculo('Este pedido não pode mais ser alterado.')
        if vinculo.status == _V.STATUS_AGUARDANDO_CODIGO:
            vinculo.status = _V.STATUS_AGUARDANDO_IMOBILIARIA
            vinculo.codigo_hash = ''
            vinculo.codigo_expira_em = None
            vinculo.save(update_fields=['status', 'codigo_hash', 'codigo_expira_em'])
            _registrar(quem, 'VINCULO_PORTAL_SOLICITADO', vinculo,
                       descricao='Comprador pediu a validação do vínculo à imobiliária')
    return vinculo


def _aplicar_revogacao(vinculo, usuario, motivo):
    """Grava a revogação num vínculo já travado (select_for_update)."""
    vinculo.status = _V.STATUS_REVOGADO
    vinculo.revogado_em = timezone.now()
    vinculo.revogado_por = usuario
    vinculo.motivo = _motivo_limpo(motivo)
    vinculo.codigo_hash = ''
    vinculo.codigo_expira_em = None
    vinculo.save(update_fields=[
        'status', 'revogado_em', 'revogado_por', 'motivo', 'codigo_hash',
        'codigo_expira_em', 'revogacao_intervencao_global',
    ])


def revogar(vinculo, usuario, motivo='', status_esperado=None, request=None):
    """
    Encerramento pelo comprador no portal (pedido pendente ou vínculo
    verificado), mantendo o histórico. A gestão usa ``revogar_pela_gestao``.

    Relê o vínculo travado e grava só os campos da revogação: a decisão da
    imobiliária e os contadores gravados nesse meio-tempo não são
    sobrescritos. Com ``status_esperado`` (a situação que a tela mostrava),
    recusa se ela já mudou — por exemplo, a imobiliária aprovou o pedido.
    """
    with transaction.atomic():
        atual = _V.objects.select_for_update().get(pk=vinculo.pk)
        if atual.status not in _V.STATUS_ATIVOS:
            raise ErroVinculo('Este vínculo já está encerrado.')
        if status_esperado is not None and atual.status != status_esperado:
            raise ErroVinculo(MSG_SITUACAO_MUDOU)
        situacao_anterior = atual.status
        _aplicar_revogacao(atual, usuario, motivo)
        _registrar(request or usuario, 'VINCULO_PORTAL_CANCELADO', atual,
                   situacao_anterior=situacao_anterior, motivo=atual.motivo)
    return atual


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


def _auditar(usuario, acao, vinculo, papel, motivo, request=None, **extra):
    """Registro da decisão/revogação pela gestão (dentro da transação)."""
    global_ = papel == PAPEL_GLOBAL
    descricao = _DESCRICOES_AUDITORIA[acao]
    if global_:
        descricao += ' (intervenção do administrador global)'
    _registrar(
        request or usuario, acao, vinculo,
        descricao=f'{descricao}. Motivo: {motivo}' if motivo else descricao,
        intervencao_global=global_,
        motivo=motivo,
        imobiliarias_administradas=[] if global_ else imobiliarias_administradas(usuario),
        **extra,
    )


def _imobiliarias_da_decisao(usuario, vinculo):
    """
    Imobiliárias cujos contratos a aprovação local libera: as que o usuário
    administra e que respondem pelo cadastro vinculado (13c). Um cadastro
    presente em várias imobiliárias não tem os contratos das outras liberados
    pelo administrador de uma delas.
    """
    return sorted(
        set(imobiliarias_administradas(usuario))
        & set(_imobiliarias_responsaveis(vinculo.comprador_id))
    )


def decidir(vinculo, usuario, confirmar, motivo='', request=None):
    """
    Aprova ou recusa um vínculo pendente de validação.

    - Administrador local: motivo obrigatório só na recusa. A aprovação libera
      só os contratos das imobiliárias que ele administra (13c).
    - Administrador global: justificativa sempre obrigatória; a decisão fica
      marcada como intervenção e libera o cadastro todo (D30).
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
        vinculo = _V.objects.select_for_update().select_related(
            'acesso__comprador', 'comprador').get(pk=vinculo.pk)
        if vinculo.status != _V.STATUS_AGUARDANDO_IMOBILIARIA:
            raise ErroVinculo('Este pedido não está pendente de validação.')
        agora = timezone.now()
        vinculo.decidido_por = usuario
        vinculo.decidido_em = agora
        vinculo.motivo_decisao = motivo
        vinculo.decisao_intervencao_global = papel == PAPEL_GLOBAL
        campos = ['decidido_por', 'decidido_em', 'motivo_decisao',
                  'decisao_intervencao_global', 'status']
        liberadas = []
        if confirmar:
            q_doc = q_mesmo_documento(vinculo.acesso.comprador)
            if q_doc is None or not Comprador.objects.filter(q_doc, pk=vinculo.comprador_id).exists():
                raise ErroVinculo('O documento do cadastro não confere com o da conta.')
            if papel == PAPEL_LOCAL:
                liberadas = _imobiliarias_da_decisao(usuario, vinculo)
                if not liberadas:
                    raise ErroVinculo('Você não pode decidir este pedido.')
            vinculo.status = _V.STATUS_VERIFICADO
            vinculo.metodo = _V.METODO_IMOBILIARIA
            vinculo.verificado_em = agora
            vinculo.documento_verificado = _documento_normalizado(vinculo.comprador)
            campos += ['metodo', 'verificado_em', 'documento_verificado']
        else:
            vinculo.status = _V.STATUS_RECUSADO
        vinculo.save(update_fields=campos)
        if confirmar and papel == PAPEL_LOCAL:
            vinculo.imobiliarias_aprovadas.set(liberadas)
        _auditar(usuario, 'VINCULO_PORTAL_APROVADO' if confirmar else 'VINCULO_PORTAL_RECUSADO',
                 vinculo, papel, motivo, request,
                 imobiliarias_liberadas=(liberadas if papel == PAPEL_LOCAL else 'todas')
                 if confirmar else [])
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
        if vinculo.status not in _V.STATUS_ATIVOS:
            raise ErroVinculo('Este vínculo já está encerrado.')
        vinculo.revogacao_intervencao_global = papel == PAPEL_GLOBAL
        _aplicar_revogacao(vinculo, usuario, motivo)
        _auditar(usuario, 'VINCULO_PORTAL_REVOGADO', vinculo, papel, vinculo.motivo, request)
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
    'escopo_da_conta', 'q_contratos_da_conta', 'q_do_escopo', 'vinculo_vigente',
    'imobiliarias_liberadas', 'expirar_pedidos_vencidos', 'normalizar_codigo',
    'contatos_mascarados', 'solicitar_codigo', 'confirmar_codigo',
    'pedir_validacao_imobiliaria', 'revogar', 'vinculos_da_imobiliaria', 'decidir',
    'pode_decidir_vinculos', 'revogar_pela_gestao', 'papel_na_decisao',
    'eh_administrador_global', 'imobiliarias_administradas', 'indicadores_compradores',
]
