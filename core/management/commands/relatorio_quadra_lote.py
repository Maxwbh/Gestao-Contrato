"""D36 — relatório dos imóveis com quadra e lote a revisar.

Lista, separados por imobiliária, os lotes e terrenos ativos cuja quadra ou lote
não foi preenchido (a migração não conseguiu extrair da identificação com
segurança, ex.: "Lotes 10 e 11 Quadra B", "Terreno próximo à praça"). A mesma
lista aparece na tela de imóveis com o filtro "Quadra e lote: A revisar".

Uso:
    python manage.py relatorio_quadra_lote
    python manage.py relatorio_quadra_lote --imobiliaria 3 --imobiliaria 7
    python manage.py relatorio_quadra_lote --csv > revisar.csv
"""
import csv

from django.core.management.base import BaseCommand

from core.models import Imovel


class Command(BaseCommand):
    help = 'Lista, por imobiliária, os lotes/terrenos sem quadra ou lote preenchidos (D36).'

    def add_arguments(self, parser):
        parser.add_argument(
            '--imobiliaria', type=int, action='append', dest='imobiliarias',
            help='ID da imobiliária (pode repetir). Sem a opção, lista todas.')
        parser.add_argument('--csv', action='store_true', help='Saída em CSV.')

    def handle(self, *args, **opts):
        qs = (Imovel.objects.filter(ativo=True)
              .filter(Imovel.q_quadra_lote_a_revisar())
              .select_related('imobiliaria')
              .order_by('imobiliaria__nome', 'imobiliaria_id', 'loteamento', 'identificacao', 'pk'))
        if opts.get('imobiliarias'):
            qs = qs.filter(imobiliaria_id__in=opts['imobiliarias'])

        if opts.get('csv'):
            w = csv.writer(self.stdout)
            w.writerow(['imobiliaria_id', 'imobiliaria', 'imovel_id', 'loteamento',
                        'identificacao', 'quadra', 'lote'])
            for im in qs:
                w.writerow([im.imobiliaria_id, im.imobiliaria.nome, im.pk, im.loteamento,
                            im.identificacao, im.quadra, im.lote])
            return

        total = 0
        atual = None
        for im in qs:
            if im.imobiliaria_id != atual:
                atual = im.imobiliaria_id
                self.stdout.write(self.style.MIGRATE_HEADING(
                    f'\n{im.imobiliaria.nome} (#{im.imobiliaria_id})'))
            total += 1
            faltando = ' e '.join(n for n, v in (('quadra', im.quadra), ('lote', im.lote)) if not v)
            self.stdout.write(
                f'  #{im.pk}  {im.loteamento or "(sem loteamento)"}  |  '
                f'"{im.identificacao}"  —  falta {faltando}')
        if total:
            self.stdout.write(self.style.WARNING(f'\n{total} imóvel(is) com quadra/lote a revisar.'))
        else:
            self.stdout.write(self.style.SUCCESS('Nenhum imóvel com quadra/lote a revisar.'))
