"""
D03 — Relatório das contas bancárias com revisão pendente.

Lista as contas que a migração 0050 passou a Off-line por banco e provedor
incoerentes (emissão bloqueada até a conferência), com os valores anteriores.
Não mostra credenciais, tokens nem segredos.

    python manage.py contas_em_revisao
    python manage.py contas_em_revisao --verificar   # só aponta, sem gravar:
                                                     # contas que a regra D03
                                                     # sinalizaria hoje
"""
from django.core.management.base import BaseCommand

from core.conta_revisao import classificar


class Command(BaseCommand):
    help = 'Relatório das contas bancárias com revisão pendente (D03).'

    def add_arguments(self, parser):
        parser.add_argument('--verificar', action='store_true',
                            help='Também aponta contas incoerentes ainda não sinalizadas (não grava).')

    def handle(self, *args, **opts):
        from core.models import ContaBancaria

        pendentes = (ContaBancaria.objects.filter(revisao_pendente=True)
                     .select_related('imobiliaria').order_by('imobiliaria_id', 'pk'))
        total = pendentes.count()
        self.stdout.write(f'Contas com revisão pendente: {total}')
        for c in pendentes:
            ant = c.revisao_dados_anteriores or {}
            self.stdout.write(
                f'  • conta id={c.pk} | imobiliária id={c.imobiliaria_id} | '
                f'banco {c.banco} | agora {c.modo_cobranca}/{c.provider} | '
                f'antes {ant.get("modo_cobranca", "?")}/{ant.get("provider", "?")} '
                f'(banco {ant.get("banco", "?")}) | ativa={"sim" if c.ativo else "não"}'
            )
            self.stdout.write(f'    {c.revisao_motivo}')

        if opts['verificar']:
            novas = []
            for c in ContaBancaria.objects.filter(revisao_pendente=False).only(
                    'pk', 'banco', 'provider', 'imobiliaria_id'):
                _modo, _prov, motivo = classificar(c.banco, c.provider)
                if motivo:
                    novas.append((c, motivo))
            self.stdout.write(f'Contas incoerentes ainda não sinalizadas: {len(novas)}')
            for c, motivo in novas:
                self.stdout.write(f'  • conta id={c.pk} | imobiliária id={c.imobiliaria_id} | '
                                  f'banco {c.banco} | provedor {c.provider or "(vazio)"}')
                self.stdout.write(f'    {motivo}')
