"""
Serviço de geração de Carnê em PDF via BRCobrança API (POST /api/boleto/multi).
Toda a geração é delegada à API. Não existe fallback local.
"""
import logging

logger = logging.getLogger(__name__)


def _e_conta_api(conta) -> bool:
    """True se a conta emite pelo gateway Boleto-API (C6/Sicoob registrado)."""
    from core.models import ProviderBoleto, PROVIDER_OFFLINE_LEGADO
    prov = getattr(conta, 'provider', '') or ProviderBoleto.PYCOBRANCA
    return prov not in (ProviderBoleto.PYCOBRANCA, PROVIDER_OFFLINE_LEGADO)


def _parcela_entra_no_carne(parcela) -> bool:
    """Parcela paga ou com boleto pago/cancelado/baixado não entra no carnê."""
    from financeiro.models import StatusBoleto, StatusCobranca
    if parcela.pago:
        return False
    if parcela.status_boleto in (StatusBoleto.PAGO, StatusBoleto.CANCELADO, StatusBoleto.BAIXADO):
        return False
    if parcela.status_cobranca in (StatusCobranca.LIQUIDADA, StatusCobranca.BAIXADA,
                                   StatusCobranca.ESTORNADA):
        return False
    return True


def _tem_boleto_ativo(parcela) -> bool:
    """
    Parcela já tem título emitido: nosso número gravado ou cobrança registrada
    no gateway (cobranca_id). Não depende do status_boleto: carnês registrados
    antes desta correção gravavam o nosso número sem mudar o status, e emitir
    de novo criaria um segundo título para a mesma parcela.
    """
    return bool(parcela.nosso_numero or parcela.cobranca_id)


def gerar_carne_pdf(parcelas, contrato) -> bytes:
    """
    Gera o carnê PDF das parcelas em aberto do contrato.

    HU-07/08: o carnê é a REIMPRESSÃO dos títulos já emitidos — nunca consome
    nosso número novo nem registra de novo no banco uma parcela que já tem
    boleto ativo. Só as parcelas ainda sem boleto são emitidas aqui (uma única
    vez; nos downloads seguintes passam a ser reimpressas). Parcelas pagas ou
    com boleto pago/cancelado ficam de fora.

    - Conta offline (pyCobrança/BRCobrança): a parcela sem boleto é emitida
      pelo caminho normal (Parcela.gerar_boleto) e todos os títulos são
      reimpressos via POST /api/boleto/multi com o nosso número gravado.
    - Conta registrada (C6/Sicoob, Boleto-API): as parcelas sem boleto são
      registradas via POST /carne (BAPI-37); as que já têm usam o PDF do título
      registrado (gravado na parcela ou consultado no gateway).

    Levanta ValueError se não houver parcela elegível e RuntimeError se a API
    estiver indisponível ou a emissão for bloqueada/falhar.
    """
    from financeiro.services.boleto_service import BoletoService

    parcelas_list = list(parcelas)
    if not parcelas_list:
        raise ValueError('Nenhuma parcela informada para gerar o carnê')

    parcelas_list = [p for p in parcelas_list if _parcela_entra_no_carne(p)]
    if not parcelas_list:
        raise ValueError(
            'Nenhuma parcela em aberto para o carnê: parcelas pagas ou com boleto '
            'cancelado não entram no carnê.'
        )

    imob = getattr(contrato, 'imobiliaria', None)
    conta_principal = (imob.contas_bancarias.filter(ativo=True, principal=True).first()
                       if imob else None)

    def _conta_da_parcela(parcela):
        return parcela.conta_bancaria or conta_principal

    if any(not _conta_da_parcela(p) for p in parcelas_list):
        raise RuntimeError(
            f'Sem conta bancária ativa para o contrato {contrato.pk}. '
            'Configure uma conta bancária principal para a imobiliária.'
        )

    # ── 1. Emite (uma única vez) apenas as parcelas ainda sem boleto ─────────
    sem_boleto = [p for p in parcelas_list if not _tem_boleto_ativo(p)]
    bloqueadas = []
    if sem_boleto and hasattr(contrato, 'pode_gerar_boleto'):
        for p in sem_boleto:
            pode, motivo = contrato.pode_gerar_boleto(p.numero_parcela)
            if not pode:
                bloqueadas.append(f'parcela {p.numero_parcela}: {motivo}')
    if bloqueadas:
        raise RuntimeError(
            'Não é possível emitir o boleto de parcelas do carnê — ' + '; '.join(bloqueadas)
        )

    pdf_carne_api = {}  # parcela.pk -> (chave do segmento, PDF do carnê registrado)
    novos_api = {}      # conta.pk -> (conta, [parcelas])
    falhas = []
    for p in sem_boleto:
        conta = _conta_da_parcela(p)
        if _e_conta_api(conta):
            novos_api.setdefault(conta.pk, (conta, []))[1].append(p)
            continue
        try:
            r = p.gerar_boleto(conta_bancaria=conta, enviar_email=False)
        except Exception as exc:  # noqa: BLE001 — reportado ao usuário abaixo
            logger.exception('[Carnê] erro ao emitir boleto da parcela pk=%s', p.pk)
            r = {'sucesso': False, 'erro': str(exc)}
        if not r or not r.get('sucesso'):
            falhas.append(f'parcela {p.numero_parcela}: {(r or {}).get("erro", "erro desconhecido")}')

    for conta_pk, (conta, lista) in novos_api.items():
        pdf = _gerar_carne_via_boleto_api(lista, contrato, conta)
        for p in lista:
            pdf_carne_api[p.pk] = (('carne_api', conta_pk), pdf)

    if falhas:
        raise RuntimeError(
            'Não foi possível emitir o boleto de parcelas do carnê — ' + '; '.join(falhas)
        )

    # ── 2. Monta o PDF reimprimindo os títulos, na ordem das parcelas ────────
    segmentos = []  # [(chave, conta, [parcelas])] — trechos contíguos de mesma origem
    for p in parcelas_list:
        conta = _conta_da_parcela(p)
        if p.pk in pdf_carne_api:
            chave = pdf_carne_api[p.pk][0]
        elif _e_conta_api(conta):
            chave = ('pdf_registrado', p.pk)
        else:
            chave = ('offline', conta.pk)
        if segmentos and segmentos[-1][0] == chave:
            segmentos[-1][2].append(p)
        else:
            segmentos.append((chave, conta, [p]))

    pdfs = []
    carnes_api_incluidos = set()
    service = BoletoService()
    for chave, conta, lista in segmentos:
        if chave[0] == 'carne_api':
            if chave not in carnes_api_incluidos:
                carnes_api_incluidos.add(chave)
                pdfs.append(pdf_carne_api[lista[0].pk][1])
        elif chave[0] == 'pdf_registrado':
            pdfs.append(_pdf_boleto_registrado(lista[0], conta))
        else:
            pdfs.append(_reimprimir_offline(service, lista, conta, contrato))

    pdfs = [pdf for pdf in pdfs if pdf]
    if len(pdfs) == 1:
        return pdfs[0]
    return _concatenar_pdfs(pdfs)


def _reimprimir_offline(service, parcelas, conta, contrato) -> bytes:
    """Reimprime via BRCobrança os títulos já emitidos (mesmo nosso número)."""
    resultado = service.gerar_carne(parcelas, conta)
    if resultado.get('sucesso'):
        return resultado['pdf_content']

    erro = resultado.get('erro', 'erro desconhecido')
    logger.error(
        "[Carnê] BRCobrança falhou para contrato %s — %s\n"
        "  → Verifique se a API BRCobrança está rodando.",
        contrato.pk, erro,
    )
    raise RuntimeError(
        f'Não foi possível gerar o carnê via API BRCobrança: {erro}. '
        'Verifique os logs do servidor.'
    )


def _pdf_boleto_registrado(parcela, conta) -> bytes:
    """
    PDF do título já registrado no gateway (C6/Sicoob), sem registrar de novo:
    o gravado na parcela ou, na falta dele, o devolvido pela consulta da cobrança.
    """
    if parcela.boleto_pdf_db:
        return bytes(parcela.boleto_pdf_db)
    if parcela.boleto_pdf:
        try:
            with parcela.boleto_pdf.open('rb') as f:
                conteudo = f.read()
            if conteudo:
                return conteudo
        except Exception:  # noqa: BLE001 — arquivo ausente no storage: tenta o gateway
            logger.warning('[Carnê] PDF da parcela pk=%s ausente no storage', parcela.pk)
    if parcela.cobranca_id:
        from financeiro.services.boleto_api_client import BoletoApiClient
        r = BoletoApiClient().consultar_cobranca(
            parcela.cobranca_id, getattr(conta, 'tenant_id', '') or '',
            parcela.provider or conta.provider,
            bapi_token=(getattr(conta, 'bapi_token', '') or None),
        )
        if r.get('sucesso') and r.get('pdf_content'):
            return r['pdf_content']
    raise RuntimeError(
        f'O PDF do boleto registrado da parcela {parcela.numero_parcela} não está disponível. '
        'O carnê não registra nova cobrança para parcela que já tem boleto; '
        'baixe o boleto pelo detalhe da parcela.'
    )


def _concatenar_pdfs(pdfs) -> bytes:
    """Junta os PDFs na ordem dada (exige pypdf)."""
    import io
    try:
        from pypdf import PdfWriter, PdfReader
    except ImportError as exc:
        raise RuntimeError(
            'Não foi possível juntar os boletos já emitidos num único carnê neste servidor. '
            'Baixe o boleto de cada parcela pelo detalhe da parcela.'
        ) from exc

    writer = PdfWriter()
    for pdf in pdfs:
        for page in PdfReader(io.BytesIO(pdf)).pages:
            writer.add_page(page)
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


def _gerar_carne_via_boleto_api(parcelas_list, contrato, conta) -> bytes:
    """
    BAPI-37 — carnê registrado via gateway (POST /carne): registra as N
    cobranças no banco e devolve o PDF; persiste cobranca_id/linha digitável/
    status REGISTRADA em cada parcela (mesma ordem do envio).

    Cada chamada registra cobranças NOVAS no banco: só deve receber parcelas
    sem boleto ativo (ver gerar_carne_pdf).
    """
    from django.utils import timezone
    from financeiro.models import StatusBoleto, StatusCobranca
    from financeiro.services.boleto_api_client import BoletoApiClient

    comprador = contrato.comprador
    documento = (getattr(comprador, 'cnpj', '') or getattr(comprador, 'cpf', '') or '')
    documento = documento.replace('.', '').replace('/', '').replace('-', '')

    payload_parcelas = [{
        'valor': float(p.valor_boleto or p.valor_atual or 0),
        'vencimento': p.data_vencimento.isoformat() if p.data_vencimento else '',
        'seu_numero': str(p.numero_documento
                          or f'{contrato.numero_contrato}/{p.numero_parcela}'),
        'pagador': {'nome': comprador.nome[:60], 'documento': documento},
    } for p in parcelas_list]

    r = BoletoApiClient().gerar_carne(
        conta.tenant_id, conta.provider,
        getattr(conta, 'account_config', None) or {}, conta.banco,
        payload_parcelas, bapi_token=(conta.bapi_token or None))
    if not r.get('sucesso'):
        erro = r.get('erro', 'erro desconhecido')
        logger.error('[Carnê] Boleto-API falhou para contrato %s — %s', contrato.pk, erro)
        raise RuntimeError(f'Não foi possível gerar o carnê via Boleto-API: {erro}')

    # Persiste o rastreio da cobrança registrada em cada parcela (ordem do envio).
    # status_boleto REGISTRADO marca a parcela como "com boleto": o próximo
    # download reimprime em vez de registrar outra cobrança.
    agora = timezone.now()
    for parcela, cob in zip(parcelas_list, r.get('cobrancas') or []):
        parcela.conta_bancaria = conta
        parcela.cobranca_id = cob.get('cobranca_id', '') or parcela.cobranca_id
        parcela.linha_digitavel = cob.get('linha_digitavel', '') or parcela.linha_digitavel
        parcela.codigo_barras = cob.get('codigo_barras', '') or parcela.codigo_barras
        parcela.nosso_numero = cob.get('nosso_numero', '') or parcela.nosso_numero
        parcela.nosso_numero_formatado = (cob.get('nosso_numero_formatado', '')
                                          or parcela.nosso_numero_formatado)
        if parcela.cobranca_id or parcela.nosso_numero:
            parcela.status_boleto = StatusBoleto.REGISTRADO
            parcela.valor_boleto = cob.get('valor') or parcela.valor_boleto or parcela.valor_atual
            parcela.data_geracao_boleto = agora
            if not parcela.numero_documento:
                parcela.numero_documento = parcela.gerar_numero_documento()
        parcela.registrar_emissao(provider=conta.provider, metodo='carne',
                                  status=StatusCobranca.REGISTRADA,
                                  ext_ref=cob.get('ext_ref', '') or None)
        parcela.save()

    return r.get('carne_pdf_content') or b''


def gerar_carne_multiplos_contratos(contratos_parcelas: list) -> bytes:
    """
    Gera carnê PDF consolidado para múltiplos contratos.
    Cada contrato é processado via BRCobrança; os PDFs são concatenados com pypdf.
    """
    from pypdf import PdfWriter, PdfReader
    import io

    writer = PdfWriter()
    for item in contratos_parcelas:
        contrato = item['contrato']
        parcelas_list = list(item['parcelas'])
        if not parcelas_list:
            continue
        pdf_bytes = gerar_carne_pdf(parcelas_list, contrato)
        reader = PdfReader(io.BytesIO(pdf_bytes))
        for page in reader.pages:
            writer.add_page(page)

    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()
