"""
HU-03 — situação do boleto de uma parcela, em linguagem do operador.

Separa o que o sistema sabe sobre o título:
- "Boleto gerado": o PDF existe, mas o banco ainda não recebeu o título
  (conta com arquivo para enviar ao banco, ainda fora de um arquivo enviado);
- "Aguardando confirmação do banco": o título foi enviado (arquivo marcado como
  enviado, ou pedido de registro por API respondido com "em processamento")
  e o banco ainda não respondeu;
- "Registrado": o banco confirmou o registro;
- "Recusado": o banco recusou o registro, com o motivo e a correção.

Só lê o que está gravado. A consulta ao banco (`consultar_no_banco`) apenas lê
a cobrança no gateway (GET) e não grava nem emite nada.
"""
from financeiro.models import (
    ItemRemessa, StatusArquivoRemessa, StatusBoleto, StatusCobranca,
)

MSG_AGUARDANDO_API = (
    'O banco recebeu o pedido de registro e ainda não confirmou. '
    'O sistema tenta de novo automaticamente. Consulte a situação antes de '
    'tentar novamente: não gere outro boleto para esta parcela.'
)

ACAO_RECUSA = (
    'Corrija o dado indicado no motivo (cadastro do comprador, dados da conta '
    'bancária ou valor e vencimento da parcela) e inclua o boleto em um novo '
    'arquivo para enviar ao banco. O boleto já voltou para a lista dos que '
    'podem ser enviados; não é preciso gerar outro.'
)


def _situacao(codigo, rotulo, cor, icone, mensagem, acao='', **extra):
    dados = {
        'codigo': codigo,
        'rotulo': rotulo,
        'cor': cor,
        'icone': icone,
        'mensagem': mensagem,
        'acao': acao,
        'motivo': '',
        # Ação "Gerar boleto" só quando não existe título nem pedido em andamento.
        'pode_gerar': False,
        # Ação "Consultar situação": pedido em andamento ou título no gateway.
        'pode_consultar': False,
    }
    dados.update(extra)
    return dados


def _ultimo_item_remessa(parcela):
    return (
        ItemRemessa.objects.filter(parcela=parcela)
        .select_related('arquivo_remessa')
        .order_by('-arquivo_remessa__data_geracao', '-pk')
        .first()
    )


def situacao_boleto(parcela):
    """Situação do boleto da parcela (dict com código, rótulo, mensagem e ações)."""
    em_gateway = parcela._e_boleto_api() and bool(parcela.cobranca_id)

    if parcela.pago:
        return _situacao(
            'PAGO', 'Pago', 'success', 'fa-circle-check',
            'A parcela está paga.',
        )

    if parcela.status_cobranca == StatusCobranca.AGUARDANDO_CIP:
        return _situacao(
            'AGUARDANDO_BANCO', 'Aguardando confirmação do banco', 'warning',
            'fa-hourglass-half', MSG_AGUARDANDO_API,
            pode_consultar=True,
        )

    status = parcela.status_boleto
    if status == StatusBoleto.NAO_GERADO or not parcela.nosso_numero:
        return _situacao(
            'NAO_GERADO', 'Sem boleto', 'secondary', 'fa-minus',
            'Ainda não há boleto para esta parcela.',
            pode_gerar=True,
        )

    if status == StatusBoleto.CANCELADO:
        return _situacao(
            'CANCELADO', 'Cancelado', 'secondary', 'fa-ban',
            'Este boleto foi cancelado e não deve ser pago.',
            'Gere um novo boleto para cobrar esta parcela.',
            motivo=parcela.motivo_rejeicao or '',
        )

    if status in (StatusBoleto.BAIXADO, StatusBoleto.PROTESTADO, StatusBoleto.VENCIDO,
                  StatusBoleto.PAGO):
        return _situacao(
            status, parcela.get_status_boleto_display(), 'secondary', 'fa-circle-info',
            f'Situação informada: {parcela.get_status_boleto_display().lower()}.',
            motivo=parcela.motivo_rejeicao or '',
            pode_consultar=em_gateway,
        )

    if status == StatusBoleto.REGISTRADO:
        quando = parcela.data_registro_boleto or (
            parcela.data_geracao_boleto if parcela._e_boleto_api() else None
        )
        return _situacao(
            'REGISTRADO', 'Registrado', 'success', 'fa-building-columns',
            'O banco confirmou o registro do boleto.',
            quando=quando,
            pode_consultar=em_gateway,
        )

    # GERADO: o que aconteceu com o último arquivo para enviar ao banco que o incluiu
    item = _ultimo_item_remessa(parcela)
    if item is not None:
        arquivo = item.arquivo_remessa
        if item.status == ItemRemessa.Status.REJEITADO:
            return _situacao(
                'RECUSADO', 'Recusado', 'danger', 'fa-circle-xmark',
                f'O banco recusou o registro enviado no arquivo {arquivo.nome_arquivo}.',
                ACAO_RECUSA,
                motivo=item.motivo_rejeicao or parcela.motivo_rejeicao or '',
            )
        if arquivo.status in (StatusArquivoRemessa.ENVIADO, StatusArquivoRemessa.PROCESSADO):
            return _situacao(
                'AGUARDANDO_BANCO', 'Aguardando confirmação do banco', 'warning',
                'fa-hourglass-half',
                f'O boleto foi enviado ao banco no arquivo {arquivo.nome_arquivo} e o '
                'banco ainda não confirmou o registro. A confirmação chega na resposta '
                'do banco; não gere outro boleto.',
                quando=arquivo.data_envio,
                pode_consultar=True,
            )
        return _situacao(
            'GERADO', 'Boleto gerado', 'info', 'fa-file-invoice',
            f'O boleto foi gerado e está no arquivo {arquivo.nome_arquivo}, que ainda '
            'não foi marcado como enviado ao banco. Até o envio, o banco não conhece '
            'este título.',
            quando=parcela.data_geracao_boleto,
        )

    return _situacao(
        'GERADO', 'Boleto gerado', 'info', 'fa-file-invoice',
        'O boleto foi gerado pelo sistema. O banco só passa a conhecer o título '
        'depois que ele for incluído em um arquivo enviado ao banco.',
        quando=parcela.data_geracao_boleto,
    )


def consultar_no_banco(parcela):
    """
    Lê a cobrança no gateway (C6/Sicoob) sem gravar nem emitir nada.
    Retorna {'consultado': bool, 'status_banco': str, 'mensagem': str}.
    """
    if not (parcela._e_boleto_api() and parcela.cobranca_id):
        return {
            'consultado': False,
            'status_banco': '',
            'mensagem': (
                'O banco ainda não informou um identificador para este título; a '
                'situação acima é a mais recente registrada no sistema.'
            ),
        }
    from financeiro.services.boleto_api_client import BoletoApiClient
    conta = parcela.conta_bancaria
    r = BoletoApiClient().consultar_cobranca(
        parcela.cobranca_id, getattr(conta, 'tenant_id', '') or '', parcela.provider,
        bapi_token=(getattr(conta, 'bapi_token', '') or None),
    )
    if not r.get('sucesso'):
        return {
            'consultado': False,
            'status_banco': '',
            'mensagem': 'Não foi possível consultar o banco agora. Tente de novo mais tarde.',
        }
    status_banco = str(r.get('status') or '')
    return {
        'consultado': True,
        'status_banco': status_banco,
        'mensagem': f'Situação informada pelo banco: {status_banco or "não informada"}.',
    }
