"""
Jobs do cron-job.org: validar, aplicar (criar, corrigir, habilitar) e testar.

    python manage.py agendar_jobs                 # validar (só lê)
    python manage.py agendar_jobs --aplicar --simular
    python manage.py agendar_jobs --aplicar
    python manage.py agendar_jobs --testar [J-03 J-06]

Lê CRONJOB_API_KEY, TASK_TOKEN e SITE_URL dos parâmetros do sistema (tela de
Configurações). A mesma operação está no painel Configurações → Agendamento.
"""
from django.core.management.base import BaseCommand, CommandError

from core import agendamento


class Command(BaseCommand):
    help = 'Valida, aplica e testa os jobs do cron-job.org (lista em core/agendamento.py).'

    def add_arguments(self, parser):
        grupo = parser.add_mutually_exclusive_group()
        grupo.add_argument('--aplicar', action='store_true', help='Cria o que falta e corrige o que diverge.')
        grupo.add_argument('--testar', nargs='*', metavar='J-XX',
                           help='Verifica os endpoints sem executar as tarefas.')
        parser.add_argument('--simular', action='store_true', help='Com --aplicar: só mostra o que faria.')

    def handle(self, *args, **opts):
        try:
            if opts['aplicar']:
                self._aplicar(opts['simular'])
            elif opts['testar'] is not None:
                self._testar(opts['testar'])
            else:
                self._validar()
        except agendamento.ErroAgendamento as e:
            raise CommandError(str(e)) from e

    def _validar(self):
        linhas = agendamento.validar()
        for l in linhas:
            marca = {'ok': self.style.SUCCESS('ok'), 'falta': self.style.ERROR('falta'),
                     'diverge': self.style.WARNING('diverge')}[l['situacao']]
            extra = ''
            if l['diferencas']:
                extra = ' — ' + ', '.join(l['diferencas'])
            if not l.get('removido') and not l['deve_habilitar']:
                extra += f" (desligado até preencher {', '.join(l['exige'])})"
            self.stdout.write(f"{l['codigo']:5} {marca:8} {l['nome']:26} {l['agenda']}{extra}")
        pendentes = sum(1 for l in linhas if l['situacao'] != 'ok')
        self.stdout.write('')
        self.stdout.write(f'{pendentes} job(s) a acertar. Use --aplicar.' if pendentes else 'Tudo conforme a lista.')

    def _aplicar(self, simular):
        feito = agendamento.aplicar(simular=simular)
        if not feito:
            self.stdout.write('Nada a fazer: tudo conforme a lista.')
            return
        prefixo = '[simulação] ' if simular else ''
        for f in feito:
            detalhe = f" ({', '.join(f['diferencas'])})" if f.get('diferencas') else ''
            self.stdout.write(f"{prefixo}{f['codigo']}: {f['acao']}{detalhe}")
        if not simular:
            self.stdout.write(self.style.SUCCESS('Aplicado. Rode --testar para conferir.'))

    def _testar(self, codigos):
        falhas = 0
        for l in agendamento.testar(codigos or None):
            ok = l['ok']
            falhas += not ok
            marca = self.style.SUCCESS('ok') if ok else self.style.ERROR('falhou')
            ultima = f" | última: {l['ultima_execucao']} ({l['ultimo_status']})" if l.get('ultima_execucao') else ''
            self.stdout.write(f"{l['codigo']:5} {marca:8} {l['nome']:26} {l['detalhe']}{ultima}")
        if falhas:
            raise CommandError(f'{falhas} endpoint(s) falharam na verificação.')
