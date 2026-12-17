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


class CarneIndisponivel(RuntimeError):
    """
    D19 — o carnê não pôde ser montado, sem nenhum efeito bancário a mais.

    `parcelas` identifica as parcelas com problema (contrato e número) e
    `contingencia_zip` indica que os PDFs individuais podem ser baixados em ZIP.
    """

    def __init__(self, mensagem, parcelas=None, contingencia_zip=True):
        super().__init__(mensagem)
        self.parcelas = list(parcelas or [])
        self.contingencia_zip = contingencia_zip


class ConsolidacaoIndisponivel(CarneIndisponivel):
    """Biblioteca de PDF (pypdf) ausente: não dá para juntar vários PDFs em um."""


class PdfInvalidoParcela(CarneIndisponivel):
    """PDF vazio, corrompido ou indisponível de uma ou mais parcelas."""


MSG_CONSOLIDACAO_INDISPONIVEL = (
    'A consolidação dos boletos em um único carnê está indisponível neste servidor. '
    'Nenhuma nova cobrança foi registrada. Baixe os PDFs individuais dos boletos em ZIP.'
)


def _pypdf_disponivel() -> bool:
    try:
        import pypdf  # noqa: F401
    except ImportError:
        return False
    return True


def _identificar(parcelas, contrato=None):
    """[{'contrato': numero, 'numero_parcela': n}] e o rótulo legível."""
    itens = []
    for p in parcelas:
        c = contrato or p.contrato
        itens.append({'contrato': str(c.numero_contrato), 'numero_parcela': p.numero_parcela})
    if len(itens) == 1:
        rotulo = f'parcela {itens[0]["numero_parcela"]} do contrato {itens[0]["contrato"]}'
    else:
        nums = ', '.join(str(i['numero_parcela']) for i in itens)
        contratos = sorted({i['contrato'] for i in itens})
        rotulo = f'parcelas {nums} do contrato {", ".join(contratos)}'
    return itens, rotulo


def _pdf_valido(pdf) -> bool:
    """True se `pdf` é um PDF legível com ao menos uma página."""
    if not pdf:
        return False
    pdf = bytes(pdf)
    if not _pypdf_disponivel():
        # Sem a biblioteca só dá para conferir a assinatura do arquivo.
        return b'%PDF' in pdf[:1024]
    import io
    from pypdf import PdfReader
    try:
        return len(PdfReader(io.BytesIO(pdf)).pages) > 0
    except Exception:  # noqa: BLE001 — qualquer erro de leitura = PDF inválido
        return False


def _validar_pdf(pdf, parcelas, contrato, emitidas_agora=False):
    if _pdf_valido(pdf):
        return bytes(pdf)
    itens, rotulo = _identificar(parcelas, contrato)
    if emitidas_agora:
        detalhe = ('O carnê não foi montado. Os boletos já emitidos serão reaproveitados '
                   'na próxima tentativa, sem nova cobrança.')
    else:
        detalhe = 'O carnê não foi montado e nenhuma nova cobrança foi registrada.'
    if len(itens) == 1:
        inicio, fim = f'O PDF do boleto da {rotulo} está', 'dessa parcela'
    else:
        inicio, fim = f'O PDF dos boletos das {rotulo} está', 'dessas parcelas'
    raise PdfInvalidoParcela(
        f'{inicio} vazio ou corrompido. {detalhe} '
        f'Baixe os PDFs individuais em ZIP ou a segunda via {fim}.',
        parcelas=itens,
    )


def _conta_principal(contrato):
    imob = getattr(contrato, 'imobiliaria', None)
    return imob.contas_bancarias.filter(ativo=True, principal=True).first() if imob else None


class _PlanoCarne:
    """
    Carnê de um contrato em duas etapas, para que uma falha de PDF nunca deixe
    cobrança nova registrada (D19):

    1. `preparar()` — sem efeito bancário: filtra as parcelas, confere conta e
       bloqueios, e monta e valida o PDF de todos os títulos JÁ emitidos.
    2. `concluir()` — emite (uma única vez) as parcelas ainda sem boleto e
       devolve a lista de PDFs na ordem das parcelas.
    """

    def __init__(self, parcelas, contrato):
        self.contrato = contrato
        self.parcelas = list(parcelas)
        self.segmentos = []    # [(chave, conta, [parcelas])]
        self.pdfs = {}         # índice do segmento -> PDF validado
        self.sem_boleto = []

    def _conta(self, parcela):
        return parcela.conta_bancaria or self.conta_principal

    def preparar(self):
        contrato = self.contrato
        if not self.parcelas:
            raise ValueError('Nenhuma parcela informada para gerar o carnê')
        self.parcelas = [p for p in self.parcelas if _parcela_entra_no_carne(p)]
        if not self.parcelas:
            raise ValueError(
                'Nenhuma parcela em aberto para o carnê: parcelas pagas ou com boleto '
                'cancelado não entram no carnê.'
            )

        self.conta_principal = _conta_principal(contrato)
        if any(not self._conta(p) for p in self.parcelas):
            raise RuntimeError(
                f'Sem conta bancária ativa para o contrato {contrato.pk}. '
                'Configure uma conta bancária principal para a imobiliária.'
            )

        self.sem_boleto = [p for p in self.parcelas if not _tem_boleto_ativo(p)]
        bloqueadas = []
        if self.sem_boleto and hasattr(contrato, 'pode_gerar_boleto'):
            for p in self.sem_boleto:
                pode, motivo = contrato.pode_gerar_boleto(p.numero_parcela)
                if not pode:
                    bloqueadas.append(f'parcela {p.numero_parcela}: {motivo}')
        if bloqueadas:
            raise RuntimeError(
                'Não é possível emitir o boleto de parcelas do carnê — ' + '; '.join(bloqueadas)
            )

        # Trechos contíguos de mesma origem, na ordem das parcelas. Títulos já
        # emitidos e a emitir ficam em trechos separados: os primeiros são
        # montados e validados aqui, antes de qualquer emissão.
        novos = {p.pk for p in self.sem_boleto}
        for p in self.parcelas:
            conta = self._conta(p)
            api = _e_conta_api(conta)
            if p.pk in novos:
                chave = ('carne_api', conta.pk) if api else ('novo_offline', conta.pk)
            else:
                chave = ('pdf_registrado', p.pk) if api else ('offline', conta.pk)
            if self.segmentos and self.segmentos[-1][0] == chave:
                self.segmentos[-1][2].append(p)
            else:
                self.segmentos.append((chave, conta, [p]))

        from financeiro.services.boleto_service import BoletoService
        self.service = BoletoService()
        for i, (chave, conta, lista) in enumerate(self.segmentos):
            if chave[0] == 'pdf_registrado':
                try:
                    pdf = _pdf_boleto_registrado(lista[0], conta)
                except RuntimeError as exc:
                    itens, _ = _identificar(lista, contrato)
                    raise PdfInvalidoParcela(
                        f'{exc} Nenhuma nova cobrança foi registrada.', parcelas=itens,
                    ) from exc
                self.pdfs[i] = _validar_pdf(pdf, lista, contrato)
            elif chave[0] == 'offline':
                pdf = _reimprimir_offline(self.service, lista, conta, contrato)
                self.pdfs[i] = _validar_pdf(pdf, lista, contrato)
        return self

    @property
    def total_pdfs(self) -> int:
        """Quantos PDFs o carnê terá (o POST /carne de uma conta gera um só)."""
        vistos = set()
        total = 0
        for chave, _, _ in self.segmentos:
            if chave[0] == 'carne_api':
                if chave in vistos:
                    continue
                vistos.add(chave)
            total += 1
        return total

    def concluir(self) -> list:
        contrato = self.contrato
        # ── Emite (uma única vez) apenas as parcelas ainda sem boleto ────────
        pdf_carne_api = {}  # conta.pk -> PDF do carnê registrado
        novos_api = {}      # conta.pk -> (conta, [parcelas])
        falhas = []
        for p in self.sem_boleto:
            conta = self._conta(p)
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
            pdf_carne_api[conta_pk] = (_gerar_carne_via_boleto_api(lista, contrato, conta), lista)

        if falhas:
            raise RuntimeError(
                'Não foi possível emitir o boleto de parcelas do carnê — ' + '; '.join(falhas)
            )

        # ── PDFs dos títulos recém-emitidos, na ordem das parcelas ───────────
        pdfs = []
        carnes_api_incluidos = set()
        for i, (chave, conta, lista) in enumerate(self.segmentos):
            if i in self.pdfs:
                pdfs.append(self.pdfs[i])
            elif chave[0] == 'carne_api':
                if chave not in carnes_api_incluidos:
                    carnes_api_incluidos.add(chave)
                    pdf, emitidas = pdf_carne_api[conta.pk]
                    pdfs.append(_validar_pdf(pdf, emitidas, contrato, emitidas_agora=True))
            else:  # novo_offline
                pdf = _reimprimir_offline(self.service, lista, conta, contrato)
                pdfs.append(_validar_pdf(pdf, lista, contrato, emitidas_agora=True))
        return pdfs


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

    D19: um único PDF é entregue como está; vários são consolidados com pypdf.
    Antes de emitir qualquer parcela, confere se a consolidação é possível e
    monta/valida os PDFs dos títulos existentes — falha aí levanta
    CarneIndisponivel sem nenhuma cobrança nova.

    Levanta ValueError se não houver parcela elegível, CarneIndisponivel
    (subclasse de RuntimeError) se a montagem falhar sem efeito bancário e
    RuntimeError se a API estiver indisponível ou a emissão for bloqueada/falhar.
    """
    plano = _PlanoCarne(parcelas, contrato)
    plano.preparar()
    if plano.total_pdfs > 1 and not _pypdf_disponivel():
        raise ConsolidacaoIndisponivel(MSG_CONSOLIDACAO_INDISPONIVEL)
    pdfs = plano.concluir()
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
        raise ConsolidacaoIndisponivel(MSG_CONSOLIDACAO_INDISPONIVEL) from exc

    writer = PdfWriter()
    for pdf in pdfs:
        for page in PdfReader(io.BytesIO(bytes(pdf))).pages:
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
    from financeiro.services.boleto_publico import aplicar_prazo_link
    for parcela, cob in zip(parcelas_list, r.get('cobrancas') or []):
        havia_boleto = parcela.tem_boleto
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
            # D33: prazo do link público por parcela; reemissão troca o token.
            aplicar_prazo_link(parcela, substituicao=havia_boleto, gerado_em=agora)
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

    D19: prepara e valida o carnê de TODOS os contratos (PDFs já emitidos e
    disponibilidade do pypdf) antes de emitir a parcela sem boleto de qualquer
    um deles; depois concatena tudo num único PDF.
    """
    planos = []
    for item in contratos_parcelas:
        parcelas_list = list(item['parcelas'])
        if not parcelas_list:
            continue
        planos.append(_PlanoCarne(parcelas_list, item['contrato']).preparar())
    if not planos:
        raise ValueError('Nenhuma parcela informada para gerar o carnê')

    if sum(p.total_pdfs for p in planos) > 1 and not _pypdf_disponivel():
        raise ConsolidacaoIndisponivel(MSG_CONSOLIDACAO_INDISPONIVEL)

    pdfs = []
    for plano in planos:
        pdfs.extend(plano.concluir())
    if len(pdfs) == 1:
        return pdfs[0]
    return _concatenar_pdfs(pdfs)


# ── Contingência: PDFs individuais em ZIP (D19; bug 44) ──────────────────────

def pdf_individual_parcela(parcela, conta=None, service=None) -> bytes:
    """
    PDF só do boleto desta parcela, sem emitir nem registrar nada.

    - Conta registrada (C6/Sicoob): o PDF do título registrado.
    - Conta offline: o arquivo do boleto individual; se só houver a cópia em
      banco, ela só é usada quando veio da emissão individual (o arquivo tem
      nome). A cópia gravada pela geração em lote é o PDF do LOTE inteiro
      (`gerar_boletos_lote`), então o título é reimpresso sozinho pela
      BRCobrança com o nosso número gravado.

    Levanta RuntimeError se o PDF não puder ser obtido.
    """
    conta = conta or parcela.conta_bancaria or _conta_principal(parcela.contrato)
    if conta is None:
        raise RuntimeError('sem conta bancária ativa')
    if _e_conta_api(conta):
        return _pdf_boleto_registrado(parcela, conta)

    if parcela.boleto_pdf:
        try:
            with parcela.boleto_pdf.open('rb') as f:
                conteudo = f.read()
            if conteudo:
                return conteudo
        except Exception:  # noqa: BLE001 — arquivo ausente no storage
            logger.warning('[ZIP] PDF da parcela pk=%s ausente no storage', parcela.pk)
        if parcela.boleto_pdf_db:
            return bytes(parcela.boleto_pdf_db)

    if not parcela.get_nosso_numero_sequencial(conta):
        raise RuntimeError('ainda sem boleto emitido')
    if service is None:
        from financeiro.services.boleto_service import BoletoService
        service = BoletoService()
    r = service.gerar_carne([parcela], conta)
    if r.get('sucesso') and r.get('pdf_content'):
        return r['pdf_content']
    raise RuntimeError(f'não foi possível reimprimir o boleto ({r.get("erro", "erro desconhecido")})')


def montar_zip_boletos(parcelas, pendencias=None):
    """
    ZIP com um PDF por parcela (o boleto dela, não o carnê/lote inteiro).

    Não emite nem registra cobrança. Parcela cujo PDF não pôde ser obtido ou é
    inválido fica de fora e é listada em LEIA-ME_pendencias.txt dentro do ZIP.

    Retorna (bytes do zip, parcelas incluídas, pendências). Levanta
    CarneIndisponivel (sem contingência) se nenhuma parcela puder ser incluída.
    """
    import io
    import zipfile
    from financeiro.services.boleto_service import BoletoService

    pendencias = list(pendencias or [])
    service = BoletoService()
    arquivos = []
    incluidas = []
    for p in parcelas:
        _, rotulo = _identificar([p])
        try:
            pdf = pdf_individual_parcela(p, service=service)
        except Exception as exc:  # noqa: BLE001 — vira pendência no ZIP
            logger.warning('[ZIP] parcela pk=%s sem PDF: %s', p.pk, exc)
            pendencias.append(f'{rotulo}: {exc}')
            continue
        if not _pdf_valido(pdf):
            pendencias.append(f'{rotulo}: PDF vazio ou corrompido')
            continue
        nome = f'boleto_{p.contrato.numero_contrato}_parcela_{p.numero_parcela:03d}.pdf'
        arquivos.append((nome, bytes(pdf)))
        incluidas.append(p)

    if not arquivos:
        raise CarneIndisponivel(
            'Nenhum boleto disponível para download. ' + '; '.join(pendencias),
            contingencia_zip=False,
        )

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as zf:
        for nome, conteudo in arquivos:
            zf.writestr(nome, conteudo)
        if pendencias:
            zf.writestr(
                'LEIA-ME_pendencias.txt',
                'Boletos não incluídos neste arquivo:\n'
                + '\n'.join(f'- {x}' for x in pendencias) + '\n',
            )
    return buf.getvalue(), incluidas, pendencias


def montar_zip_carne(parcelas, contrato=None):
    """
    Contingência do carnê (D19): PDFs individuais das parcelas que entrariam
    no carnê e já têm boleto. Parcela sem boleto NÃO é emitida aqui.
    """
    elegiveis = []
    pendencias = []
    for p in parcelas:
        if not _parcela_entra_no_carne(p):
            continue
        if not _tem_boleto_ativo(p):
            _, rotulo = _identificar([p], contrato)
            pendencias.append(f'{rotulo}: ainda sem boleto emitido')
            continue
        elegiveis.append(p)
    return montar_zip_boletos(elegiveis, pendencias)
