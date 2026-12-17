"""
HU-24 — Geração Mensal de Boletos (Fluxo da Contadora).

Camada de wizard dirigida por escopo sobre a geração de boletos:
  - resolve as parcelas-alvo por escopo (todos / imobiliaria / contratos / parcela / intermediaria)
  - respeita o bloqueio por reajuste em cascata (HU-06)
  - gera via Parcela.gerar_boleto() (caminho de produção)
  - consolida a notificação por canal quando quantidade > 1 (RN-14)

Desenvolvedor: Maxwell da Silva Oliveira
"""
import logging
from decimal import Decimal

logger = logging.getLogger(__name__)

ESCOPOS_VALIDOS = {'todos', 'imobiliaria', 'contratos', 'parcela', 'intermediaria'}


class CompetenciaInvalida(ValueError):
    """Mês/ano de competência informados de forma inválida (D06)."""


ANO_MINIMO, ANO_MAXIMO = 1900, 2199


def resolver_competencia(mes, ano, hoje=None):
    """
    D06 / RN-08: regra única de competência (mês/ano) da cobrança.

      - mês e ano ausentes → competência atual;
      - mês e ano informados → a competência selecionada;
      - mês ou ano inválido (ou só um dos dois) → CompetenciaInvalida.

    Nunca devolve "sem filtro": quem chama decide como mostrar o erro
    (400 na API, mensagem na tela). Retorna (mes, ano) como inteiros.
    """
    from django.utils import timezone

    def _vazio(v):
        return v is None or (isinstance(v, str) and not v.strip())

    if _vazio(mes) and _vazio(ano):
        hoje = hoje or timezone.localdate()
        return hoje.month, hoje.year
    if _vazio(mes) or _vazio(ano):
        raise CompetenciaInvalida('Informe o mês e o ano da competência.')
    try:
        mes_i, ano_i = int(str(mes).strip()), int(str(ano).strip())
    except (TypeError, ValueError):
        raise CompetenciaInvalida(
            f'Competência inválida: mês "{mes}" e ano "{ano}" devem ser números.'
        )
    if not 1 <= mes_i <= 12:
        raise CompetenciaInvalida(f'Mês inválido: {mes}. Informe um mês de 1 a 12.')
    if not ANO_MINIMO <= ano_i <= ANO_MAXIMO:
        raise CompetenciaInvalida(
            f'Ano inválido: {ano}. Informe um ano entre {ANO_MINIMO} e {ANO_MAXIMO}.'
        )
    return mes_i, ano_i


def limites_competencia(mes, ano):
    """Primeiro e último dia do mês da competência (mes/ano já validados)."""
    import calendar
    from datetime import date
    return date(ano, mes, 1), date(ano, mes, calendar.monthrange(ano, mes)[1])


def fim_do_mes(d):
    """Último dia do mês de `d`."""
    return limites_competencia(d.month, d.year)[1]


def janela_competencia(mes, ano, quantidade=1, hoje=None):
    """
    HU-24 RN-08 / D06: janela de vencimento da competência (mês/ano).

    Retorna (inicio, fim, fim_mes):
      - quantidade == 1 → só o mês da competência (inicio..fim_mes);
      - quantidade > 1 → a competência é o ponto de partida (inicio..sem limite)
        e a geração avança cronologicamente até `quantidade` por contrato.
    Mês/ano ausentes → competência atual. Inválidos → CompetenciaInvalida
    (nunca "sem filtro").
    """
    mes, ano = resolver_competencia(mes, ano, hoje=hoje)
    inicio, fim_mes = limites_competencia(mes, ano)
    try:
        qtd = int(quantidade or 1)
    except (TypeError, ValueError):
        qtd = 1
    fim = fim_mes if qtd <= 1 else None
    return inicio, fim, fim_mes


class GeracaoBoletosService:
    """Resolução por escopo + dados do painel da HU-24."""

    # ------------------------------------------------------------------ #
    # Elegibilidade por contrato
    # ------------------------------------------------------------------ #
    def _qs_parcelas_base(self, contrato):
        """Parcelas normais não pagas e sem boleto, em ordem cronológica.

        Usa o cache de prefetch (`to_attr='_parcelas_pendentes'`) quando
        disponível — evita uma consulta por contrato no painel/conferência.
        """
        pend = getattr(contrato, '_parcelas_pendentes', None)
        if pend is not None:
            return pend
        from financeiro.models import StatusBoleto, TipoParcela
        return (
            contrato.parcelas
            .filter(pago=False, status_boleto=StatusBoleto.NAO_GERADO)
            .exclude(tipo_parcela=TipoParcela.INTERMEDIARIA)
            .order_by('numero_parcela')
        )

    def proximas_elegiveis(self, contrato, quantidade, ciclos_aplicados=None,
                           inicio=None, fim=None):
        """
        Próximas `quantidade` parcelas elegíveis do contrato.
        Respeita a cascata da HU-06: para no primeiro bloqueio (as seguintes
        também estariam bloqueadas). Retorna (elegiveis, bloqueados).

        `ciclos_aplicados` (opcional) é repassado a `pode_gerar_boleto` para
        evitar consulta a Reajuste por parcela quando o chamador já pré-carregou
        os ciclos reajustados do contrato.

        `inicio`/`fim` (opcionais) restringem o vencimento à competência
        (RN-08 — ver `janela_competencia`).
        """
        elegiveis, bloqueados = [], []
        for p in self._qs_parcelas_base(contrato):
            if len(elegiveis) >= quantidade:
                break
            if inicio and p.data_vencimento < inicio:
                continue
            if fim and p.data_vencimento > fim:
                continue
            pode, motivo = contrato.pode_gerar_boleto(
                p.numero_parcela, ciclos_aplicados=ciclos_aplicados
            )
            if not pode:
                bloqueados.append((p, motivo))
                break  # cascata HU-06
            elegiveis.append(p)
        return elegiveis, bloqueados

    def intermediarias_elegiveis(self, contrato, inicio=None, fim=None):
        """Intermediárias não pagas sem boleto gerado.

        `inicio`/`fim` (opcionais) restringem pelo vencimento EFETIVO da
        intermediária (D07 — `data_vencimento_efetiva`).

        Usa o cache de prefetch (`to_attr='_intermediarias_pend'`) quando
        disponível — evita consulta + N+1 em `parcela_vinculada` por contrato.
        """
        from financeiro.models import StatusBoleto
        from contratos.models import PrestacaoIntermediaria
        pref = getattr(contrato, '_intermediarias_pend', None)
        if pref is not None:
            itens = pref
        else:
            itens = PrestacaoIntermediaria.objects.filter(
                contrato=contrato, paga=False
            ).select_related('parcela_vinculada')
        res = []
        for it in itens:
            pv = it.parcela_vinculada
            if pv and pv.status_boleto != StatusBoleto.NAO_GERADO:
                continue
            if inicio or fim:
                venc = it.data_vencimento_efetiva
                if (inicio and venc < inicio) or (fim and venc > fim):
                    continue
            res.append(it)
        res.sort(key=lambda it: it.data_vencimento_efetiva)
        return res

    @staticmethod
    def fim_intervalo_intermediarias(elegiveis, fim_mes):
        """
        D07: as intermediárias são adicionais à quantidade de normais e
        acompanham o intervalo de vencimentos coberto: da competência até o
        fim do mês da última normal selecionada (nunca antes do fim do mês
        da competência). Com quantidade 1, é só o mês da competência.
        """
        fim = fim_mes
        if elegiveis:
            fim = max(fim, fim_do_mes(max(p.data_vencimento for p in elegiveis)))
        return fim

    def selecionar_alvos(self, contrato, quantidade, inicio, fim, fim_mes,
                         incluir_intermediarias=True, ciclos_aplicados=None):
        """
        D08: regra ÚNICA de seleção por competência, usada pela prévia
        (conferência), pela geração, pelo "gerar e preparar remessa" e pelos
        contadores/indicadores. Retorna (elegiveis, bloqueados, intermediarias).
        """
        elegiveis, bloqueados = self.proximas_elegiveis(
            contrato, quantidade, ciclos_aplicados=ciclos_aplicados,
            inicio=inicio, fim=fim,
        )
        inter = []
        if incluir_intermediarias:
            inter = self.intermediarias_elegiveis(
                contrato, inicio=inicio,
                fim=self.fim_intervalo_intermediarias(elegiveis, fim_mes),
            )
        return elegiveis, bloqueados, inter

    # ------------------------------------------------------------------ #
    # Painel / conferência
    # ------------------------------------------------------------------ #
    def obter_conferencia(self, imobiliarias, imobiliaria_id=None,
                          quantidade=1, incluir_intermediarias=True,
                          mes=None, ano=None):
        """
        Monta a conferência agrupada por imobiliária → contrato e os KPIs.
        `mes`/`ano` aplicam o filtro de competência (RN-08/D06): ausentes,
        vale a competência atual; inválidos levantam CompetenciaInvalida.
        Retorna dict: {grupos, kpis}.
        """
        inicio, fim, fim_mes = janela_competencia(mes, ano, quantidade)
        from django.db.models import Count, Q, Prefetch
        from contratos.models import Contrato, StatusContrato, PrestacaoIntermediaria
        from financeiro.models import StatusBoleto, TipoParcela, Parcela, Reajuste

        # Pré-carrega tudo o que o laço precisa em poucas consultas (em vez de
        # ~3 consultas por contrato + N+1): parcelas pendentes, intermediárias
        # não pagas e a contagem de já gerados, todos por contrato.
        parcelas_pend_qs = (
            Parcela.objects
            .filter(pago=False, status_boleto=StatusBoleto.NAO_GERADO)
            .exclude(tipo_parcela=TipoParcela.INTERMEDIARIA)
            .order_by('numero_parcela')
        )
        inter_pend_qs = (
            PrestacaoIntermediaria.objects.filter(paga=False)
            .select_related('parcela_vinculada')
        )
        contratos = (
            Contrato.objects.filter(status=StatusContrato.ATIVO, imobiliaria__in=imobiliarias)
            .select_related('imobiliaria', 'comprador')
            .annotate(_ja_gerados=Count(
                'parcelas',
                filter=Q(parcelas__status_boleto__in=[StatusBoleto.GERADO, StatusBoleto.REGISTRADO]),
            ))
            .prefetch_related(
                Prefetch('parcelas', queryset=parcelas_pend_qs, to_attr='_parcelas_pendentes'),
                Prefetch('intermediarias', queryset=inter_pend_qs, to_attr='_intermediarias_pend'),
            )
            .order_by('imobiliaria__nome', 'numero_contrato')
        )
        if imobiliaria_id:
            contratos = contratos.filter(imobiliaria_id=imobiliaria_id)

        contratos = list(contratos)

        # Ciclos já reajustados (aplicado=True) de todos os contratos em 1 consulta
        # — evita uma consulta a Reajuste por parcela em pode_gerar_boleto().
        ciclos_por_contrato: dict = {}
        for cid, ciclo in Reajuste.objects.filter(
            contrato_id__in=[c.pk for c in contratos], aplicado=True
        ).values_list('contrato_id', 'ciclo'):
            ciclos_por_contrato.setdefault(cid, set()).add(ciclo)

        grupos = {}
        kpi_a_gerar = kpi_bloqueados = kpi_intermediarias = 0
        kpi_valor = Decimal('0.00')
        contratos_com_pendencia = set()

        for contrato in contratos:
            ciclos_aplic = ciclos_por_contrato.get(contrato.pk, set())
            elegiveis, bloqueados, inter = self.selecionar_alvos(
                contrato, quantidade, inicio, fim, fim_mes,
                incluir_intermediarias=incluir_intermediarias,
                ciclos_aplicados=ciclos_aplic,
            )
            ja_gerados = contrato._ja_gerados
            if not elegiveis and not bloqueados and not inter:
                continue

            valor = sum((p.valor_atual for p in elegiveis), Decimal('0.00'))
            valor += sum((it.valor_atual for it in inter), Decimal('0.00'))

            kpi_a_gerar += len(elegiveis)
            kpi_bloqueados += len(bloqueados)
            kpi_intermediarias += len(inter)
            kpi_valor += valor
            if elegiveis or inter:
                contratos_com_pendencia.add(contrato.pk)

            # Status derivado para o badge da linha (espelha o template)
            if bloqueados and not elegiveis:
                status = 'BLOQUEADO'
            elif ja_gerados and elegiveis:
                status = 'PARCIAL'      # parte já gerada, parte pendente
            elif ja_gerados:
                status = 'GERADO'
            else:
                status = 'NAO_GERADO'

            imob = contrato.imobiliaria
            g = grupos.setdefault(imob.pk, {'imobiliaria': imob, 'contratos': []})
            g['contratos'].append({
                'contrato': contrato,
                'comprador': getattr(contrato.comprador, 'nome', ''),
                'elegiveis': len(elegiveis),
                'bloqueados': len(bloqueados),
                'intermediarias': len(inter),
                'ja_gerados': ja_gerados,
                'status': status,
                'valor': valor,
            })

        # total de contratos ativos por imobiliária (pill do cabeçalho do grupo)
        # — uma única consulta agregada em vez de uma por grupo.
        if grupos:
            ativos_por_imob = dict(
                Contrato.objects.filter(
                    status=StatusContrato.ATIVO, imobiliaria_id__in=list(grupos.keys())
                )
                .values('imobiliaria_id')
                .annotate(n=Count('id'))
                .values_list('imobiliaria_id', 'n')
            )
            for imob_pk, g in grupos.items():
                g['total_ativos'] = ativos_por_imob.get(imob_pk, 0)

        return {
            'grupos': sorted(grupos.values(), key=lambda x: x['imobiliaria'].nome),
            'kpis': {
                'a_gerar': kpi_a_gerar,
                'valor_total': kpi_valor,
                'contratos': len(contratos_com_pendencia),
                'bloqueados': kpi_bloqueados,
                'intermediarias': kpi_intermediarias,
            },
        }

    # ------------------------------------------------------------------ #
    # Resolução por escopo → contratos-alvo
    # ------------------------------------------------------------------ #
    def resolver_contratos(self, escopo, imobiliarias, imobiliaria_id=None, contrato_ids=None):
        """Retorna queryset de contratos-alvo validados por acesso (RN-10)."""
        from contratos.models import Contrato, StatusContrato

        qs = Contrato.objects.filter(
            status=StatusContrato.ATIVO, imobiliaria__in=imobiliarias
        ).select_related('imobiliaria', 'comprador')

        if escopo == 'imobiliaria':
            if not imobiliaria_id:
                raise ValueError('imobiliaria_id é obrigatório no escopo "imobiliaria".')
            qs = qs.filter(imobiliaria_id=imobiliaria_id)
        elif escopo == 'contratos':
            if not contrato_ids:
                raise ValueError('contrato_ids é obrigatório no escopo "contratos".')
            qs = qs.filter(pk__in=contrato_ids)
        return qs

    # ------------------------------------------------------------------ #
    # HU-24 — prévia do lote e revalidação na confirmação
    # ------------------------------------------------------------------ #
    @staticmethod
    def conta_do_item(contrato, parcela=None, intermediaria=None, cache=None):
        """
        RN-11 / bug 27 da conferência: conta efetiva de um item do lote, pela
        regra única `Parcela.conta_efetiva` (conta da parcela → conta do
        contrato). Intermediária ainda sem parcela usa a conta do contrato.
        Sem fallback para "qualquer conta ativa": None vai para a exclusão
        "sem conta". `cache` (dict opcional) guarda a conta do contrato.
        """
        if intermediaria is not None:
            parcela = intermediaria.parcela_vinculada
        if parcela is not None and parcela.conta_bancaria_id:
            return parcela.conta_efetiva()
        if cache is None:
            return contrato.get_conta_bancaria()
        if contrato.pk not in cache:
            cache[contrato.pk] = contrato.get_conta_bancaria()
        return cache[contrato.pk]

    @staticmethod
    def descrever_conta(conta):
        from financeiro.services.cnab_service import PROVIDERS_BOLETO_API
        return {
            'imobiliaria': conta.imobiliaria.nome,
            'conta_id': conta.pk,
            'conta': f'{conta.banco_nome} · ag. {conta.agencia} · c/c {conta.conta}',
            'descricao': conta.descricao,
            'tipo': 'api' if conta.provider in PROVIDERS_BOLETO_API else 'arquivo',
        }

    def montar_lote(self, escopo, imobiliarias, imobiliaria_id=None, contrato_ids=None,
                    quantidade=1, incluir_intermediarias=True, mes=None, ano=None,
                    conta=None):
        """
        HU-24: lote de geração dos escopos amplos (todos/imobiliaria/contratos).

        Usa a mesma seleção da D08 (`selecionar_alvos`) para a prévia e para a
        geração; nada é gravado. Cada item usa a sua conta efetiva (RN-11:
        conta da parcela → conta do contrato) e o lote é agrupado por conta.
        Com `conta` (escolhida na tela), só entram os itens cuja conta efetiva
        é essa. Retorna:
          alvos        [(contrato, conta, parcelas, intermediárias)] — um por
                       contrato e conta, em ordem de conta (o que a geração percorre)
          bloqueados   [(contrato, parcela, motivo)]
          itens        chaves 'p<id>'/'i<id>' dos boletos que serão gerados
          contas_itens {chave: id da conta} — a revalidação compara a conta
          valor_total  soma dos itens
          exclusoes    grupos do que fica de fora na competência
          contas       por conta: boletos e valor (com o tipo API/arquivo)
        Levanta CompetenciaInvalida (competência) e ValueError (escopo).
        """
        from financeiro.models import Parcela, StatusBoleto, TipoParcela

        inicio, fim, fim_mes = janela_competencia(mes, ano, quantidade)
        mes_c, ano_c = resolver_competencia(mes, ano)
        contratos = list(self.resolver_contratos(
            escopo, imobiliarias, imobiliaria_id=imobiliaria_id, contrato_ids=contrato_ids,
        ).select_related('conta_bancaria_padrao__imobiliaria')
         .order_by('imobiliaria__nome', 'numero_contrato'))

        cache_contrato = {}
        bloqueados = []
        sem_conta = outra_conta = conta_inativa = 0
        # conta.pk → {'conta': ContaBancaria, 'por_contrato': {contrato.pk: [contrato, parcelas, inter]}}
        grupos = {}
        for contrato in contratos:
            eleg, bloq, inter = self.selecionar_alvos(
                contrato, quantidade, inicio, fim, fim_mes,
                incluir_intermediarias=incluir_intermediarias,
            )
            bloqueados.extend((contrato, p, motivo) for p, motivo in bloq)
            itens_contrato = (
                [(p, 0, self.conta_do_item(contrato, parcela=p, cache=cache_contrato))
                 for p in eleg]
                + [(it, 1, self.conta_do_item(contrato, intermediaria=it, cache=cache_contrato))
                   for it in inter]
            )
            for item, eh_inter, c in itens_contrato:
                if c is None:
                    sem_conta += 1     # a geração não tem conta para emitir
                    continue
                if not c.ativo:
                    conta_inativa += 1  # D25: conta desativada não emite boleto
                    continue
                if conta is not None and c.pk != conta.pk:
                    outra_conta += 1   # conta efetiva diferente da escolhida
                    continue
                g = grupos.setdefault(c.pk, {'conta': c, 'por_contrato': {}})
                linha = g['por_contrato'].setdefault(contrato.pk, [contrato, [], []])
                linha[1 + eh_inter].append(item)

        alvos, itens, contas = [], [], []
        contas_itens = {}
        valor_total = Decimal('0.00')
        normais = intermediarias = 0
        for g in sorted(grupos.values(),
                        key=lambda g: (g['conta'].imobiliaria.nome, not g['conta'].principal,
                                       g['conta'].pk)):
            c = g['conta']
            resumo = dict(self.descrever_conta(c), boletos=0, valor=Decimal('0.00'))
            for contrato, eleg, inter in g['por_contrato'].values():
                alvos.append((contrato, c, eleg, inter))
                chaves = [f'p{p.pk}' for p in eleg] + [f'i{it.pk}' for it in inter]
                valor = sum((x.valor_atual for x in eleg + inter), Decimal('0.00'))
                itens.extend(chaves)
                contas_itens.update(dict.fromkeys(chaves, c.pk))
                normais += len(eleg)
                intermediarias += len(inter)
                resumo['boletos'] += len(chaves)
                resumo['valor'] += valor
                valor_total += valor
            contas.append(resumo)

        # Exclusões por grupo: parcelas normais com vencimento no mês da
        # competência, nos contratos ativos do escopo.
        ini_mes, fim_mes_c = limites_competencia(mes_c, ano_c)
        qs_mes = Parcela.objects.filter(
            contrato__in=[c.pk for c in contratos],
            data_vencimento__range=(ini_mes, fim_mes_c),
        ).exclude(tipo_parcela=TipoParcela.INTERMEDIARIA)
        exclusoes = {
            'parcelas_no_mes': qs_mes.count(),
            'ja_geradas': qs_mes.filter(pago=False).exclude(
                status_boleto=StatusBoleto.NAO_GERADO).count(),
            'pagas': qs_mes.filter(pago=True).count(),
            'bloqueadas': len(bloqueados),
            'sem_conta': sem_conta,
            'conta_inativa': conta_inativa,
        }
        if conta is not None:
            exclusoes['outra_conta'] = outra_conta
        return {
            'mes': mes_c, 'ano': ano_c,
            'alvos': alvos,
            'bloqueados': bloqueados,
            'itens': itens,
            'contas_itens': contas_itens,
            'total_boletos': len(itens),
            'normais': normais,
            'intermediarias': intermediarias,
            'valor_total': valor_total,
            'exclusoes': exclusoes,
            'contas': contas,
            'conta_filtro': self.descrever_conta(conta) if conta is not None else None,
        }

    @staticmethod
    def lote_para_json(lote):
        """Prévia serializável (o que a tela mostra e devolve na confirmação)."""
        return {
            'competencia': f"{lote['mes']:02d}/{lote['ano']}",
            'total_boletos': lote['total_boletos'],
            'normais': lote['normais'],
            'intermediarias': lote['intermediarias'],
            'valor_total': str(lote['valor_total']),
            'itens': lote['itens'],
            'contas_itens': lote['contas_itens'],
            'exclusoes': lote['exclusoes'],
            'contas': [dict(c, valor=str(c['valor'])) for c in lote['contas']],
            'conta_filtro': lote.get('conta_filtro'),
        }

    @staticmethod
    def comparar_lote(previa, lote):
        """
        HU-24: compara a prévia confirmada pelo operador com o lote recalculado
        agora. Retorna None se nada mudou; senão, a diferença (o que saiu, o
        que entrou, o que mudou de conta, valor antes e agora e o motivo de
        cada saída). A conta de cada item (`contas_itens`) entra na comparação.
        """
        from financeiro.models import Parcela, StatusBoleto
        from contratos.models import PrestacaoIntermediaria

        previa = previa or {}
        antes = set(previa.get('itens') or [])
        agora = set(lote['itens'])
        try:
            valor_antes = Decimal(str(previa.get('valor_total')))
        except Exception:
            valor_antes = None
        sairam, entraram = antes - agora, agora - antes
        contas_antes = previa.get('contas_itens')
        mudaram_conta = set()
        if isinstance(contas_antes, dict):
            contas_agora = lote['contas_itens']
            mudaram_conta = {
                k for k in antes & agora
                if str(contas_antes.get(k)) != str(contas_agora.get(k))
            }
        if (not sairam and not entraram and not mudaram_conta
                and valor_antes == lote['valor_total']):
            return None

        def _ids(chaves, prefixo):
            res = []
            for k in chaves:
                if k.startswith(prefixo) and k[1:].isdigit():
                    res.append(int(k[1:]))
            return res

        bloqueadas = {p.pk for _c, p, _m in lote['bloqueados']}
        detalhes = []

        def _conta_inativa(contrato, **item):
            c = GeracaoBoletosService.conta_do_item(contrato, **item)
            return c is not None and not c.ativo
        for p in (Parcela.objects.filter(pk__in=_ids(sairam, 'p'))
                  .select_related('contrato').order_by('contrato__numero_contrato', 'numero_parcela')):
            if p.pago:
                motivo = 'foi paga'
            elif p.status_boleto != StatusBoleto.NAO_GERADO:
                motivo = 'já tem boleto'
            elif p.pk in bloqueadas:
                motivo = 'ficou bloqueada por reajuste'
            elif _conta_inativa(p.contrato, parcela=p):
                motivo = 'a conta bancária foi desativada'
            else:
                motivo = 'saiu do lote'
            detalhes.append(
                f'Contrato {p.contrato.numero_contrato}, parcela {p.numero_parcela}: {motivo}.')
        for it in (PrestacaoIntermediaria.objects.filter(pk__in=_ids(sairam, 'i'))
                   .select_related('contrato', 'parcela_vinculada')):
            if it.paga:
                motivo = 'foi paga'
            elif it.parcela_vinculada and it.parcela_vinculada.status_boleto != StatusBoleto.NAO_GERADO:
                motivo = 'já tem boleto'
            elif _conta_inativa(it.contrato, intermediaria=it):
                motivo = 'a conta bancária foi desativada'
            else:
                motivo = 'saiu do lote'
            detalhes.append(
                f'Contrato {it.contrato.numero_contrato}, intermediária {it.numero_sequencial}: {motivo}.')
        if entraram:
            detalhes.append(f'{len(entraram)} boleto(s) passaram a ser elegíveis depois da prévia.')
        if mudaram_conta:
            detalhes.append(f'{len(mudaram_conta)} boleto(s) mudaram de conta bancária depois da prévia.')
        if not sairam and not entraram and not mudaram_conta:
            detalhes.append('O valor das parcelas mudou depois da prévia.')
        return {
            'sairam': len(sairam),
            'entraram': len(entraram),
            'mudaram_conta': len(mudaram_conta),
            'total_antes': len(antes),
            'total_agora': len(agora),
            'valor_antes': str(valor_antes) if valor_antes is not None else None,
            'valor_agora': str(lote['valor_total']),
            'detalhes': detalhes[:30],
        }

    # ------------------------------------------------------------------ #
    # RN-14 — Notificação consolidada por canal
    # ------------------------------------------------------------------ #
    def _pdf_consolidado(self, parcelas):
        """Concatena os PDFs (boleto_pdf_db) das parcelas em 1 PDF via pypdf."""
        try:
            import io
            from pypdf import PdfWriter, PdfReader
            writer = PdfWriter()
            for p in parcelas:
                data = getattr(p, 'boleto_pdf_db', None)
                if not data:
                    continue
                reader = PdfReader(io.BytesIO(bytes(data)))
                for pg in reader.pages:
                    writer.add_page(pg)
            if not writer.pages:
                return None
            buf = io.BytesIO()
            writer.write(buf)
            return buf.getvalue()
        except Exception:
            logger.exception('_pdf_consolidado: falha ao concatenar PDFs')
            return None

    def _enviar_consolidado(self, contrato, parcelas, pdf_bytes, canal):
        """
        Envia 1 mensagem com o PDF consolidado anexado (e-mail ou WhatsApp).
        Best-effort — retorna True se enfileirou/enviou, False caso contrário.
        """
        comprador = contrato.comprador
        nome_arquivo = f"boletos_{contrato.numero_contrato}_{len(parcelas)}.pdf"
        try:
            if canal == 'email':
                if not getattr(comprador, 'email', '') or not getattr(comprador, 'notificar_email', True):
                    return False
                from django.core.mail import EmailMessage
                msg = EmailMessage(
                    subject=f'Seus boletos — Contrato {contrato.numero_contrato}',
                    body=(f'Olá {comprador.nome},\n\nSeguem em anexo {len(parcelas)} '
                          f'boleto(s) do contrato {contrato.numero_contrato}.'),
                    to=[comprador.email],
                )
                if pdf_bytes:
                    msg.attach(nome_arquivo, pdf_bytes, 'application/pdf')
                msg.send(fail_silently=True)
                return True
            if canal == 'whatsapp':
                if not getattr(comprador, 'telefone', '') or not getattr(comprador, 'notificar_whatsapp', True):
                    return False
                # Reaproveita o serviço de WhatsApp quando disponível; best-effort.
                from notificacoes.boleto_notificacao import BoletoNotificacaoService
                svc = BoletoNotificacaoService()
                enviar = getattr(svc, 'enviar_whatsapp_documento', None)
                if callable(enviar):
                    enviar(contrato, pdf_bytes, nome_arquivo)
                    return True
                logger.info('WhatsApp consolidado pendente de provedor (contrato=%s)', contrato.numero_contrato)
                return False
        except Exception:
            logger.exception('_enviar_consolidado: falha no canal %s', canal)
        return False

    def notificar_lote(self, contrato, parcelas):
        """
        RN-14: consolida a notificação por canal.
          • 1 boleto  → notificação individual padrão (todos os canais, via fila).
          • >1 boleto → e-mail e WhatsApp em 1 envio com PDF consolidado; SMS um a um.
        Best-effort: nunca propaga exceção (não bloqueia a geração).
        """
        resumo = {'individual': False, 'sms': 0, 'email_consolidado': False, 'whatsapp_consolidado': False}
        parcelas = list(parcelas)
        if not parcelas:
            return resumo

        from notificacoes.boleto_notificacao import BoletoNotificacaoService
        svc = BoletoNotificacaoService()

        if len(parcelas) == 1:
            try:
                svc.agendar_notificacao_boleto_criado(parcelas[0])
                resumo['individual'] = True
            except Exception:
                logger.exception('notificar_lote: falha no agendamento individual')
            return resumo

        # >1 boleto no mesmo contrato
        from notificacoes.models import TipoTemplate
        for p in parcelas:
            try:
                svc.enviar_sms_boleto(p, TipoTemplate.BOLETO_CRIADO)
                resumo['sms'] += 1
            except Exception:
                logger.exception('notificar_lote: falha SMS parcela pk=%s', p.pk)

        pdf = self._pdf_consolidado(parcelas)
        resumo['email_consolidado'] = self._enviar_consolidado(contrato, parcelas, pdf, 'email')
        resumo['whatsapp_consolidado'] = self._enviar_consolidado(contrato, parcelas, pdf, 'whatsapp')
        return resumo
