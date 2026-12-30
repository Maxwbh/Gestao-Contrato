"""
Agendamento no cron-job.org (core/agendamento.py): validar, aplicar e testar.

A API do cron-job.org é simulada; nenhum teste usa rede. Só dados fictícios.
"""
import json
from unittest.mock import patch

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.urls import reverse

from core import agendamento
from core.models import ParametroSistema
from core.parametros import invalidar_cache

SITE = 'https://gestao.exemplo.com.br'
TOKEN = 'token-ficticio-tarefas'


def _param(chave, valor, tipo='str'):
    p, _ = ParametroSistema.objects.get_or_create(chave=chave, defaults={'tipo': tipo, 'grupo': 'tarefa'})
    p.tipo, p.valor = tipo, valor
    p.save()


@pytest.fixture
def configurado(db, settings):
    _param('CRONJOB_API_KEY', 'chave-ficticia', 'secret')
    _param('TASK_TOKEN', TOKEN, 'secret')
    _param('SITE_URL', SITE)
    invalidar_cache()
    yield
    invalidar_cache()


class ContaFalsa:
    """Imita a API do cron-job.org guardando os jobs em memória."""

    def __init__(self, jobs=None):
        self.jobs = {}
        self.chamadas = []
        for j in jobs or []:
            self.jobs[j['jobId']] = j
        self.proximo = 1000

    def __call__(self, metodo, caminho, api_key, corpo=None):
        self.chamadas.append((metodo, caminho))
        if metodo == 'GET' and caminho == '/jobs':
            return {'jobs': [{k: v for k, v in j.items() if k != 'extendedData'} for j in self.jobs.values()]}
        if metodo == 'GET' and caminho.startswith('/jobs/'):
            return {'jobDetails': self.jobs[int(caminho.split('/')[2])]}
        if metodo == 'PUT' and caminho == '/jobs':
            self.proximo += 1
            self.jobs[self.proximo] = dict(corpo['job'], jobId=self.proximo)
            return {'jobId': self.proximo}
        if metodo == 'PATCH':
            jid = int(caminho.split('/')[2])
            self.jobs[jid].update(corpo['job'])
            return {}
        raise AssertionError((metodo, caminho))


def _job_correto(job, jid):
    corpo = agendamento._payload(job, TOKEN, SITE)
    return dict(corpo, jobId=jid)


@pytest.fixture(autouse=True)
def sem_espera():
    with patch.object(agendamento.time, 'sleep'):
        yield


class TestLista:
    def test_codigos_unicos_e_sem_j02(self):
        codigos = [j.codigo for j in agendamento.JOBS]
        assert len(codigos) == len(set(codigos))
        assert 'J-02' not in codigos

    def test_cada_caminho_existe_no_sistema(self):
        from django.urls import resolve
        for job in agendamento.JOBS:
            resolve(job.caminho)

    def test_descricao_do_horario(self):
        j01 = next(j for j in agendamento.JOBS if j.codigo == 'J-01')
        assert agendamento.descrever_agenda(j01.agenda) == 'Seg/Ter/Qua/Qui/Sex, 08h–18h, a cada 14 min'


@pytest.mark.django_db
class TestConfiguracao:
    def test_sem_parametros_avisa_o_que_falta(self):
        invalidar_cache()
        with pytest.raises(agendamento.ErroAgendamento, match='CRONJOB_API_KEY'):
            agendamento.validar()

    def test_site_sem_https_recusado(self, configurado):
        _param('SITE_URL', 'http://localhost:8000')
        invalidar_cache()
        with pytest.raises(agendamento.ErroAgendamento, match='https'):
            agendamento.validar()


@pytest.mark.django_db
class TestValidarEAplicar:
    def test_conta_vazia_tudo_falta_e_aplicar_cria(self, configurado):
        conta = ContaFalsa()
        with patch.object(agendamento, '_api', conta):
            assert {l['situacao'] for l in agendamento.validar()} == {'falta'}
            feito = agendamento.aplicar()
            assert {f['acao'] for f in feito} == {'criar'}
            assert len(conta.jobs) == len(agendamento.JOBS)
            assert {l['situacao'] for l in agendamento.validar()} == {'ok'}

    def test_cria_com_token_e_bounces_desligado_sem_imap(self, configurado):
        conta = ContaFalsa()
        with patch.object(agendamento, '_api', conta):
            agendamento.aplicar()
        por_titulo = {j['title']: j for j in conta.jobs.values()}
        diario = por_titulo['gestao J-03 tarefas-diarias']
        assert diario['url'] == SITE + '/api/tasks/run-all/'
        assert diario['requestMethod'] == 1
        assert diario['extendedData']['headers'] == {'X-Task-Token': TOKEN}
        assert diario['schedule']['timezone'] == 'America/Sao_Paulo'
        assert diario['enabled'] is True
        assert por_titulo['gestao J-06 bounces']['enabled'] is False
        assert por_titulo['gestao J-01 keep-alive']['extendedData']['headers'] == {}

    def test_diverge_por_token_e_horario_e_aplicar_corrige(self, configurado):
        j03 = next(j for j in agendamento.JOBS if j.codigo == 'J-03')
        errado = _job_correto(j03, 7)
        errado['extendedData'] = {'headers': {'X-Task-Token': 'token-velho'}, 'body': ''}
        errado['schedule'] = dict(errado['schedule'], hours=[11])
        errado['enabled'] = False
        conta = ContaFalsa([errado])
        with patch.object(agendamento, '_api', conta):
            linha = next(l for l in agendamento.validar() if l['codigo'] == 'J-03')
            assert linha['situacao'] == 'diverge'
            assert set(linha['diferencas']) == {'horário', 'habilitado', 'token'}
            feito = agendamento.aplicar()
        assert {'codigo': 'J-03', 'acao': 'corrigir', 'job_id': 7,
                'diferencas': linha['diferencas']} in feito
        assert conta.jobs[7]['extendedData']['headers']['X-Task-Token'] == TOKEN
        assert conta.jobs[7]['enabled'] is True

    def test_simular_nao_altera(self, configurado):
        conta = ContaFalsa()
        with patch.object(agendamento, '_api', conta):
            feito = agendamento.aplicar(simular=True)
        assert feito and not conta.jobs
        assert not [c for c in conta.chamadas if c[0] in ('PUT', 'PATCH')]

    def test_job_antigo_do_brcobranca_e_desligado(self, configurado):
        antigo = {'jobId': 3, 'title': 'keep-alive-brcobranca', 'enabled': True,
                  'url': 'https://brcobranca.exemplo.com.br/', 'schedule': {}}
        conta = ContaFalsa([antigo])
        with patch.object(agendamento, '_api', conta):
            assert any(l['codigo'] == 'J-02' and l['situacao'] == 'diverge' for l in agendamento.validar())
            feito = agendamento.aplicar()
        assert {'codigo': 'J-02', 'acao': 'desligar'} in feito
        assert conta.jobs[3]['enabled'] is False

    def test_keep_alive_do_script_antigo_e_reconhecido(self, configurado):
        j01 = next(j for j in agendamento.JOBS if j.codigo == 'J-01')
        antigo = dict(_job_correto(j01, 5), title='keep-alive-gestao')
        conta = ContaFalsa([antigo])
        with patch.object(agendamento, '_api', conta):
            linha = next(l for l in agendamento.validar() if l['codigo'] == 'J-01')
        assert linha['job_id'] == 5

    def test_ultima_execucao_em_horario_local(self, configurado):
        j03 = next(j for j in agendamento.JOBS if j.codigo == 'J-03')
        job = dict(_job_correto(j03, 9), lastExecution=1767088800, lastStatus=1)  # 30/12/2025 10:00 UTC
        with patch.object(agendamento, '_api', ContaFalsa([job])):
            linha = next(l for l in agendamento.validar() if l['codigo'] == 'J-03')
        assert (linha['ultima_execucao'], linha['ultimo_status'], linha['ultimo_ok']) == \
            ('30/12/2025 07:00', 'sucesso', True)


@pytest.mark.django_db
class TestVerificacaoDoEndpoint:
    """O cabeçalho X-Task-Verificar confere token e endereço sem executar."""

    def test_verificar_nao_executa(self, client, configurado):
        with patch('core.tasks.atualizar_status_parcelas_sync') as tarefa:
            resp = client.post('/api/tasks/run-all/', HTTP_X_TASK_TOKEN=TOKEN, HTTP_X_TASK_VERIFICAR='1')
        assert resp.status_code == 200
        assert resp.json()['verificacao'] is True
        tarefa.assert_not_called()

    def test_verificar_com_token_errado_recusa(self, client, configurado):
        resp = client.post('/api/tasks/run-all/', HTTP_X_TASK_TOKEN='errado', HTTP_X_TASK_VERIFICAR='1')
        assert resp.status_code == 403

    def test_testar_traduz_a_resposta(self, configurado):
        class Resp:
            status = 200
            def __init__(self, corpo): self.corpo = corpo
            def read(self): return self.corpo
            def __enter__(self): return self
            def __exit__(self, *a): return False

        def abrir(req, timeout):
            assert req.headers['X-task-verificar'] == '1'
            if 'run-all' in req.full_url:
                return Resp(json.dumps({'verificacao': True}).encode())
            if req.full_url.endswith('/health/'):
                return Resp(b'ok')
            import urllib.error
            raise urllib.error.HTTPError(req.full_url, 403, 'x', {}, None)

        with patch.object(agendamento, '_api', ContaFalsa()), \
                patch.object(agendamento.urllib.request, 'urlopen', abrir):
            linhas = {l['codigo']: l for l in agendamento.testar()}
        assert linhas['J-03']['ok'] and linhas['J-01']['ok']
        assert not linhas['J-04']['ok']
        assert 'token recusado' in linhas['J-04']['detalhe']


@pytest.mark.django_db
class TestTelaEComando:
    def test_painel_lista_os_jobs(self, client, django_user_model, configurado):
        su = django_user_model.objects.create_superuser('su-ficticio', 'su@exemplo.com.br', 'x')
        client.force_login(su)
        html = client.get(reverse('core:configuracoes_sistema')).content.decode()
        assert 'panel-agendamento' in html
        for job in agendamento.JOBS:
            assert f'data-job="{job.codigo}"' in html
        assert 'chave-ficticia' not in html and TOKEN not in html

    def test_api_so_superusuario(self, client, django_user_model, configurado):
        staff = django_user_model.objects.create_user('staff-ficticio', password='x', is_staff=True)
        client.force_login(staff)
        assert client.get(reverse('core:api_agendamento_validar')).status_code == 403
        assert client.post(reverse('core:api_agendamento_aplicar')).status_code == 403

    def test_api_validar(self, client, django_user_model, configurado):
        su = django_user_model.objects.create_superuser('su-ficticio', 'su@exemplo.com.br', 'x')
        client.force_login(su)
        with patch.object(agendamento, '_api', ContaFalsa()):
            data = client.get(reverse('core:api_agendamento_validar')).json()
        assert data['sucesso'] and len(data['itens']) == len(agendamento.JOBS)

    def test_api_erro_de_configuracao_400(self, client, django_user_model, db):
        invalidar_cache()
        su = django_user_model.objects.create_superuser('su-ficticio', 'su@exemplo.com.br', 'x')
        client.force_login(su)
        resp = client.get(reverse('core:api_agendamento_validar'))
        assert resp.status_code == 400 and 'CRONJOB_API_KEY' in resp.json()['erro']

    def test_comando_validar_e_aplicar(self, configurado, capsys):
        conta = ContaFalsa()
        with patch.object(agendamento, '_api', conta):
            call_command('agendar_jobs')
            assert 'a acertar' in capsys.readouterr().out
            call_command('agendar_jobs', '--aplicar')
            call_command('agendar_jobs')
        assert 'Tudo conforme a lista.' in capsys.readouterr().out

    def test_comando_sem_parametros_falha(self, db):
        invalidar_cache()
        with pytest.raises(CommandError, match='CRONJOB_API_KEY'):
            call_command('agendar_jobs')
