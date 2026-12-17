"""D33 — relatório pré-implantação dos links públicos de boleto (/b/<token>/).

Conta, por imobiliária, quantos links hoje ativos deixam de valer com a regra
da D33. Só lê: não troca token, não grava prazo, não altera nenhum dado.

"Hoje ativo" é o link que a regra anterior ainda abria: parcela com boleto já
emitido (nosso número ou data de geração preenchidos; o token é sempre
preenchido) e prazo gravado vazio ou ainda não vencido em `--em`.

Cada link ativo entra em uma única coluna, nesta ordem de prioridade:
  contrato_cancelado — contrato da parcela cancelado;
  paga               — parcela paga (pago, boleto pago ou cobrança liquidada);
  cancelada          — boleto cancelado/baixado ou cobrança baixada/estornada;
  prazo_vencido      — passou de max(geração + N, vencimento + N), N =
                       BOLETO_TOKEN_DIAS_VALIDADE (90);
  continuam_validos  — nenhum dos casos acima.
`deixam_de_valer` é a soma das quatro primeiras colunas.

Uso:
    python manage.py relatorio_links_publicos
    python manage.py relatorio_links_publicos --imobiliaria 3 --imobiliaria 7
    python manage.py relatorio_links_publicos --em 2027-01-05   # data prevista da implantação
    python manage.py relatorio_links_publicos --csv > links_d33.csv

O CSV tem uma linha por imobiliária e uma linha final "TOTAL".
"""
import csv
from datetime import datetime, time

from django.core.management.base import BaseCommand, CommandError
from django.db.models import Q
from django.utils import timezone

from financeiro.models import Parcela
from financeiro.services.boleto_publico import (
    boleto_esta_cancelado,
    contrato_encerrado,
    expiracao_efetiva_link,
    parcela_esta_paga,
)

COLUNAS = ('contrato_cancelado', 'paga', 'cancelada', 'prazo_vencido')


def classificar_link(parcela, agora):
    """Coluna do relatório para um link hoje ativo (ver o docstring do módulo)."""
    if contrato_encerrado(parcela):
        return 'contrato_cancelado'
    if parcela_esta_paga(parcela):
        return 'paga'
    if boleto_esta_cancelado(parcela):
        return 'cancelada'
    expira = expiracao_efetiva_link(parcela)
    if expira and agora > expira:
        return 'prazo_vencido'
    return 'continuam_validos'


def links_ativos(agora):
    """Parcelas cujo link a regra anterior ainda abria em `agora`."""
    return (Parcela.objects
            .filter(Q(data_geracao_boleto__isnull=False) | ~Q(nosso_numero=''))
            .filter(Q(token_expira_em__isnull=True) | Q(token_expira_em__gte=agora)))


class Command(BaseCommand):
    help = ('D33: conta, por imobiliária, os links públicos de boleto hoje ativos que '
            'deixam de valer com a nova regra. Não altera dados.')

    def add_arguments(self, parser):
        parser.add_argument(
            '--imobiliaria', type=int, action='append', dest='imobiliarias',
            help='ID da imobiliária (pode repetir). Sem a opção, todas.')
        parser.add_argument(
            '--em', dest='em', default=None,
            help='Data de referência AAAA-MM-DD (fim do dia). Padrão: agora.')
        parser.add_argument('--csv', action='store_true', help='Saída em CSV.')

    def handle(self, *args, **opts):
        agora = timezone.now()
        if opts.get('em'):
            try:
                d = datetime.strptime(opts['em'], '%Y-%m-%d').date()
            except ValueError:
                raise CommandError('--em deve estar no formato AAAA-MM-DD.')
            agora = timezone.make_aware(datetime.combine(d, time(23, 59, 59)))

        qs = links_ativos(agora).select_related('contrato', 'contrato__imobiliaria').only(
            'pk', 'pago', 'status_boleto', 'status_cobranca', 'data_vencimento',
            'data_geracao_boleto', 'token_expira_em', 'nosso_numero',
            'contrato__status', 'contrato__imobiliaria_id', 'contrato__imobiliaria__nome',
        )
        if opts.get('imobiliarias'):
            qs = qs.filter(contrato__imobiliaria_id__in=opts['imobiliarias'])

        por_imob = {}
        for p in qs.iterator(chunk_size=2000):
            imob = p.contrato.imobiliaria
            linha = por_imob.setdefault(imob.pk, {
                'imobiliaria_id': imob.pk, 'imobiliaria': imob.nome, 'ativos': 0,
                **{c: 0 for c in COLUNAS}, 'continuam_validos': 0,
            })
            linha['ativos'] += 1
            linha[classificar_link(p, agora)] += 1

        linhas = sorted(por_imob.values(), key=lambda x: (x['imobiliaria'], x['imobiliaria_id']))
        for linha in linhas:
            linha['deixam_de_valer'] = sum(linha[c] for c in COLUNAS)
        total = {'imobiliaria_id': '', 'imobiliaria': 'TOTAL'}
        for campo in ('ativos', *COLUNAS, 'deixam_de_valer', 'continuam_validos'):
            total[campo] = sum(linha[campo] for linha in linhas)

        campos = ['imobiliaria_id', 'imobiliaria', 'ativos', *COLUNAS,
                  'deixam_de_valer', 'continuam_validos']
        if opts.get('csv'):
            w = csv.DictWriter(self.stdout, fieldnames=campos, lineterminator='\n')
            w.writeheader()
            for linha in linhas:
                w.writerow(linha)
            w.writerow(total)
            return

        self.stdout.write(self.style.MIGRATE_HEADING(
            f'Links públicos de boleto — referência {timezone.localtime(agora):%d/%m/%Y %H:%M}'))
        for linha in linhas:
            self.stdout.write(
                f"{linha['imobiliaria']} (#{linha['imobiliaria_id']}): "
                f"{linha['ativos']} ativo(s); deixam de valer {linha['deixam_de_valer']} "
                f"(contrato cancelado {linha['contrato_cancelado']}, paga {linha['paga']}, "
                f"cancelada {linha['cancelada']}, prazo vencido {linha['prazo_vencido']}); "
                f"continuam válidos {linha['continuam_validos']}")
        estilo = self.style.WARNING if total['deixam_de_valer'] else self.style.SUCCESS
        self.stdout.write(estilo(
            f"\nTOTAL: {total['ativos']} ativo(s); deixam de valer {total['deixam_de_valer']} "
            f"(contrato cancelado {total['contrato_cancelado']}, paga {total['paga']}, "
            f"cancelada {total['cancelada']}, prazo vencido {total['prazo_vencido']}); "
            f"continuam válidos {total['continuam_validos']}."))
