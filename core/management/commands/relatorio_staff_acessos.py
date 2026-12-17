"""D30 — conferência dos usuários staff antes da implantação.

A partir da D30, só o superusuário tem administração global. O usuário staff
(não superusuário) continua entrando no Django admin conforme as permissões
Django concedidas, mas no resto do sistema passa a ver só as imobiliárias e
contabilidades dos seus acessos (`AcessoUsuario`). Quem hoje é staff sem
acesso ativo perde a visão global e deixa de ver dados de qualquer
imobiliária.

Este comando só lê: lista cada staff não superusuário com o papel (HU-28), as
permissões Django, os grupos e os acessos ativos, marcando quem está sem
acesso nenhum.

Uso:
    python manage.py relatorio_staff_acessos
    python manage.py relatorio_staff_acessos --incluir-inativos
    python manage.py relatorio_staff_acessos --csv > staff.csv
"""
import csv

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.db.models import Prefetch

from core.models import AcessoUsuario


def _descrever_acesso(acesso):
    if acesso.imobiliaria_id:
        alvo = f'Imobiliária {acesso.imobiliaria.nome} (#{acesso.imobiliaria_id})'
    else:
        alvo = f'Contabilidade {acesso.contabilidade.nome} (#{acesso.contabilidade_id})'
    flags = [nome for nome, ligado in (
        ('editar', acesso.pode_editar), ('excluir', acesso.pode_excluir),
        ('atender WhatsApp', acesso.pode_atender_whatsapp)) if ligado]
    return f'{alvo} [{", ".join(flags) or "só leitura"}]'


class Command(BaseCommand):
    help = ('Lista os usuários staff não superusuários e os seus acessos, para '
            'conferência antes da implantação da D30.')

    def add_arguments(self, parser):
        parser.add_argument('--incluir-inativos', action='store_true',
                            help='Inclui contas desativadas.')
        parser.add_argument('--csv', action='store_true', help='Saída em CSV.')

    def handle(self, *args, **opts):
        User = get_user_model()
        acessos_ativos = (AcessoUsuario.objects.filter(ativo=True)
                          .select_related('imobiliaria', 'contabilidade')
                          .order_by('contabilidade__nome', 'imobiliaria__nome', 'pk'))
        qs = (User.objects.filter(is_staff=True, is_superuser=False)
              .select_related('perfil')
              .prefetch_related(Prefetch('acessos', queryset=acessos_ativos, to_attr='acessos_ativos'),
                                'groups', 'user_permissions')
              .order_by('username'))
        if not opts.get('incluir_inativos'):
            qs = qs.filter(is_active=True)

        linhas = []
        for u in qs:
            perfil = getattr(u, 'perfil', None)
            linhas.append({
                'usuario_id': u.pk,
                'usuario': u.get_username(),
                'nome': u.get_full_name(),
                'ativo': 'sim' if u.is_active else 'não',
                'papel': perfil.get_papel_display() if perfil else '-',
                'ultimo_login': u.last_login.strftime('%d/%m/%Y %H:%M') if u.last_login else 'nunca',
                'grupos': ', '.join(sorted(g.name for g in u.groups.all())),
                'permissoes_diretas': len(u.user_permissions.all()),
                'acessos': [_descrever_acesso(a) for a in u.acessos_ativos],
            })

        if opts.get('csv'):
            w = csv.writer(self.stdout)
            w.writerow(['usuario_id', 'usuario', 'nome', 'ativo', 'papel', 'ultimo_login',
                        'grupos', 'permissoes_diretas', 'qtd_acessos_ativos', 'acessos',
                        'perde_visao_global_sem_acesso'])
            for li in linhas:
                w.writerow([li['usuario_id'], li['usuario'], li['nome'], li['ativo'], li['papel'],
                            li['ultimo_login'], li['grupos'], li['permissoes_diretas'],
                            len(li['acessos']), ' | '.join(li['acessos']),
                            'sim' if not li['acessos'] else 'não'])
            return

        if not linhas:
            self.stdout.write('Nenhum usuário staff (não superusuário) encontrado.')
            return

        sem_acesso = 0
        for li in linhas:
            self.stdout.write(
                f"{li['usuario']} (#{li['usuario_id']}) — {li['nome'] or 'sem nome'} — "
                f"ativo: {li['ativo']} — papel: {li['papel']} — último acesso: {li['ultimo_login']}")
            self.stdout.write(f"    grupos: {li['grupos'] or 'nenhum'}; "
                              f"permissões diretas: {li['permissoes_diretas']}")
            if li['acessos']:
                for a in li['acessos']:
                    self.stdout.write(f'    acesso: {a}')
            else:
                sem_acesso += 1
                self.stdout.write(self.style.WARNING(
                    '    SEM ACESSO ATIVO — perde a visão global (não verá dados de nenhuma imobiliária)'))
        self.stdout.write('')
        self.stdout.write(f'Total: {len(linhas)} usuário(s) staff não superusuário(s); '
                          f'{sem_acesso} sem acesso ativo.')
