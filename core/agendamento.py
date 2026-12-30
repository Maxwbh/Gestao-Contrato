"""
Agendamento dos jobs no cron-job.org.

O plano gratuito do Render não roda Celery Beat nem cron: as tarefas são
acionadas por HTTP por um agendador externo, o cron-job.org. Este módulo é a
fonte única da lista de jobs (``JOBS``) e faz três coisas pela API do
cron-job.org:

* **validar** — compara os jobs da conta com a lista: falta, horário, URL,
  método, cabeçalho do token, habilitado;
* **aplicar** — cria o que falta e corrige o que diverge (inclusive habilita);
  o job antigo do BRCobrança (J-02) é desativado;
* **testar** — chama cada endpoint com o cabeçalho ``X-Task-Verificar: 1``,
  que confere URL, método e token sem executar a tarefa, e traz a última
  execução registrada no cron-job.org.

Parâmetros usados (tela de Configurações): ``CRONJOB_API_KEY`` (chave da API do
cron-job.org), ``TASK_TOKEN`` (token das tarefas) e ``SITE_URL`` (endereço do
sistema). Nada disso é lido do ambiente.
"""
from __future__ import annotations

import json
import logging
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field

from core.parametros import get_param

logger = logging.getLogger(__name__)

API_BASE = 'https://api.cron-job.org'
FUSO = 'America/Sao_Paulo'
PREFIXO_TITULO = 'gestao'          # títulos: "gestao J-03 tarefas-diarias"
CABECALHO_VERIFICAR = 'X-Task-Verificar'

# cron-job.org: requestMethod 0 = GET, 1 = POST
METODOS = {'GET': 0, 'POST': 1}
DIAS = {0: 'Dom', 1: 'Seg', 2: 'Ter', 3: 'Qua', 4: 'Qui', 5: 'Sex', 6: 'Sáb'}


def _agenda(horas=(-1,), minutos=(-1,), dias_mes=(-1,), dias_semana=(-1,)):
    return {
        'timezone': FUSO,
        'hours': list(horas),
        'minutes': list(minutos),
        'mdays': list(dias_mes),
        'months': [-1],
        'wdays': list(dias_semana),
    }


@dataclass(frozen=True)
class Job:
    codigo: str
    nome: str
    caminho: str
    metodo: str
    agenda: dict
    descricao: str
    token: bool = True
    # Parâmetros que precisam estar preenchidos para o job ficar habilitado.
    exige: tuple = field(default=())

    @property
    def titulo(self):
        return f'{PREFIXO_TITULO} {self.codigo} {self.nome}'


# Fonte única dos jobs. J-02 (keep-alive do BRCobrança) saiu: o motor de
# boletos não usa keep-alive.
JOBS = (
    Job('J-01', 'keep-alive', '/health/', 'GET',
        _agenda(horas=range(8, 19), minutos=(0, 14, 28, 42, 56), dias_semana=(1, 2, 3, 4, 5)),
        'Mantém o sistema acordado no horário comercial (plano gratuito dorme após 15 min)',
        token=False),
    Job('J-03', 'tarefas-diarias', '/api/tasks/run-all/', 'POST',
        _agenda(horas=(8,), minutos=(0,)),
        'Parcelas vencidas, reajustes, fila, avisos de vencimento e inadimplência, bloqueio de crédito'),
    Job('J-04', 'relatorio-semanal', '/api/tasks/relatorio-semanal/', 'POST',
        _agenda(horas=(8,), minutos=(30,), dias_semana=(1,)),
        'Relatório semanal para cada imobiliária'),
    Job('J-05', 'relatorio-mensal', '/api/tasks/relatorio-mensal/', 'POST',
        _agenda(horas=(7,), minutos=(30,), dias_mes=(1,)),
        'Relatório mensal consolidado para as contabilidades'),
    Job('J-06', 'bounces', '/api/tasks/processar-bounces/', 'POST',
        _agenda(minutos=(0, 30)),
        'Lê a caixa de bounces e marca e-mails devolvidos',
        exige=('BOUNCE_IMAP_HOST', 'BOUNCE_IMAP_USER', 'BOUNCE_IMAP_PASSWORD')),
    Job('J-07', 'limpar-sessoes', '/api/tasks/limpar-sessoes/', 'POST',
        _agenda(horas=(3,), minutos=(0,), dias_semana=(0,)),
        'Apaga sessões expiradas do Django'),
    Job('J-08', 'indices', '/api/tasks/atualizar-indices/', 'POST',
        _agenda(horas=(7,), minutos=(0,), dias_semana=(1,)),
        'Baixa os índices econômicos (IBGE e BCB)'),
    Job('J-09', 'notificacoes', '/api/tasks/processar-notificacoes/', 'POST',
        _agenda(horas=(2, 8, 14, 20), minutos=(0,)),
        'Fila de notificações e avisos (sem duplicar os já enviados no dia)'),
    Job('J-10', 'encerrar-atendimentos', '/api/tasks/encerrar-atendimentos-whatsapp/', 'POST',
        _agenda(horas=range(7, 23), minutos=(10,)),
        'Encerra atendimentos de WhatsApp parados além do prazo'),
    Job('J-11', 'limpar-sessoes-whatsapp', '/api/tasks/limpar-sessoes-whatsapp/', 'POST',
        _agenda(horas=(3,), minutos=(30,)),
        'Apaga sessões de conversa do robô já expiradas'),
)
CODIGOS_REMOVIDOS = ('J-02',)


class ErroAgendamento(Exception):
    """Falha de configuração ou de comunicação com o cron-job.org."""


def _intervalo(minutos):
    passos = {b - a for a, b in zip(minutos, minutos[1:])}
    return passos.pop() if len(passos) == 1 else None


def descrever_agenda(a: dict) -> str:
    """Texto curto do horário, ex.: "Seg/Ter/Qua/Qui/Sex, 08h–18h, a cada 14 min"."""
    horas, minutos = a.get('hours', [-1]), a.get('minutes', [-1])
    dias_semana, dias_mes = a.get('wdays', [-1]), a.get('mdays', [-1])
    if dias_mes != [-1]:
        quando = 'dia ' + ', '.join(str(d) for d in dias_mes)
    elif dias_semana != [-1]:
        quando = '/'.join(DIAS.get(d, str(d)) for d in dias_semana)
    else:
        quando = 'todo dia'
    passo = _intervalo(minutos) if len(minutos) > 1 else None
    if horas == [-1]:
        hora = f'a cada {passo} min' if passo else (
            'todo minuto' if minutos == [-1] else 'toda hora, min ' + ', '.join(f'{m:02d}' for m in minutos))
    elif len(horas) == 1 and len(minutos) == 1:
        hora = f'{horas[0]:02d}:{minutos[0]:02d}'
    elif horas == list(range(horas[0], horas[-1] + 1)):
        faixa = f'{horas[0]:02d}h–{horas[-1]:02d}h'
        hora = f'{faixa}, a cada {passo} min' if passo else f'{faixa}, min {minutos[0]:02d}'
    else:
        hora = ', '.join(f'{h:02d}:{minutos[0]:02d}' for h in horas)
    return f'{quando}, {hora}'


STATUS_CRONJOB = {
    0: 'ainda não executou', 1: 'sucesso', 2: 'falha de DNS', 3: 'falha de conexão',
    4: 'erro HTTP', 5: 'tempo esgotado', 6: 'resposta grande demais', 7: 'URL inválida',
    8: 'erro interno do cron-job.org', 9: 'falha desconhecida',
}


# ─── Configuração ───────────────────────────────────────────────────────────

def _config():
    api_key = get_param('CRONJOB_API_KEY', '') or ''
    token = get_param('TASK_TOKEN', '') or ''
    site = (get_param('SITE_URL', '') or '').rstrip('/')
    faltando = [n for n, v in (('CRONJOB_API_KEY', api_key), ('TASK_TOKEN', token), ('SITE_URL', site)) if not v]
    if faltando:
        raise ErroAgendamento('Preencha em Configurações → Parâmetros: ' + ', '.join(faltando) + '.')
    if not site.startswith('https://'):
        raise ErroAgendamento('SITE_URL precisa ser o endereço público com https:// (o cron-job.org chama por ele).')
    return api_key, token, site


def _habilitado(job: Job) -> bool:
    return all(get_param(p) for p in job.exige)


def _payload(job: Job, token: str, site: str) -> dict:
    corpo = {
        'url': site + job.caminho,
        'title': job.titulo,
        'enabled': _habilitado(job),
        'saveResponses': True,
        'requestMethod': METODOS[job.metodo],
        'requestTimeout': 30,
        'schedule': job.agenda,
        'extendedData': {'headers': {'X-Task-Token': token} if job.token else {}, 'body': ''},
    }
    return corpo


# ─── Cliente da API ─────────────────────────────────────────────────────────

def _api(metodo: str, caminho: str, api_key: str, corpo=None):
    dados = json.dumps(corpo).encode() if corpo is not None else None
    req = urllib.request.Request(
        API_BASE + caminho, data=dados, method=metodo,
        headers={'Authorization': f'Bearer {api_key}', 'Content-Type': 'application/json',
                 'Accept': 'application/json'},
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            texto = resp.read()
            return json.loads(texto) if texto else {}
    except urllib.error.HTTPError as e:
        if e.code == 401:
            raise ErroAgendamento('O cron-job.org recusou a chave (CRONJOB_API_KEY).') from e
        if e.code == 429:
            raise ErroAgendamento('O cron-job.org limitou as chamadas; tente de novo em um minuto.') from e
        raise ErroAgendamento(f'cron-job.org respondeu {e.code} em {metodo} {caminho}.') from e
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise ErroAgendamento(f'Sem resposta do cron-job.org: {e}') from e


def _codigo_do_titulo(titulo: str) -> str | None:
    partes = (titulo or '').split()
    if len(partes) >= 2 and partes[0] == PREFIXO_TITULO and partes[1].startswith('J-'):
        return partes[1]
    # jobs antigos, criados à mão ou pelo script anterior
    t = (titulo or '').lower()
    if 'brcobranca' in t:
        return 'J-02'
    if t == 'keep-alive-gestao':
        return 'J-01'
    return None


def _jobs_da_conta(api_key):
    lista = _api('GET', '/jobs', api_key).get('jobs', [])
    por_codigo = {}
    for j in lista:
        cod = _codigo_do_titulo(j.get('title'))
        if cod and cod not in por_codigo:
            por_codigo[cod] = j
    return por_codigo


def _detalhe(api_key, job_id):
    time.sleep(0.25)  # a API limita a 5 consultas de detalhe por segundo
    return _api('GET', f'/jobs/{job_id}', api_key).get('jobDetails', {})


# ─── Validar / aplicar / testar ─────────────────────────────────────────────

def _ultima(atual: dict) -> dict:
    """Última execução registrada no cron-job.org (data local e resultado)."""
    from datetime import datetime, timezone as tz
    from zoneinfo import ZoneInfo
    quando = atual.get('lastExecution') or 0
    texto = (datetime.fromtimestamp(quando, tz.utc).astimezone(ZoneInfo(FUSO)).strftime('%d/%m/%Y %H:%M')
             if quando else '')
    status = atual.get('lastStatus') or 0
    return {'ultima_execucao': texto, 'ultimo_status': STATUS_CRONJOB.get(status, str(status)),
            'ultimo_ok': status == 1}


def _diferencas(job: Job, atual: dict, token: str, site: str) -> list[str]:
    esperado = _payload(job, token, site)
    dif = []
    if atual.get('url') != esperado['url']:
        dif.append('endereço')
    if atual.get('requestMethod') != esperado['requestMethod']:
        dif.append('método')
    sch = atual.get('schedule') or {}
    for k in ('timezone', 'hours', 'minutes', 'mdays', 'wdays'):
        if (sorted(sch.get(k, [])) if k != 'timezone' else sch.get(k)) != \
                (sorted(esperado['schedule'][k]) if k != 'timezone' else esperado['schedule'][k]):
            dif.append('horário')
            break
    if bool(atual.get('enabled')) != esperado['enabled']:
        dif.append('habilitado' if esperado['enabled'] else 'deveria estar desligado')
    if job.token:
        cab = ((atual.get('extendedData') or {}).get('headers') or {})
        if cab.get('X-Task-Token') != token:
            dif.append('token')
    return dif


def validar() -> list[dict]:
    """Situação de cada job da lista comparado com a conta do cron-job.org."""
    api_key, token, site = _config()
    conta = _jobs_da_conta(api_key)
    linhas = []
    for job in JOBS:
        atual = conta.get(job.codigo)
        linha = {'codigo': job.codigo, 'nome': job.nome, 'descricao': job.descricao,
                 'agenda': descrever_agenda(job.agenda), 'metodo': job.metodo,
                 'caminho': job.caminho, 'deve_habilitar': _habilitado(job),
                 'exige': list(job.exige), 'job_id': None, 'situacao': 'falta', 'diferencas': []}
        if atual:
            detalhe = _detalhe(api_key, atual['jobId'])
            dif = _diferencas(job, detalhe or atual, token, site)
            linha.update(job_id=atual['jobId'], diferencas=dif, situacao='ok' if not dif else 'diverge',
                         habilitado=bool(atual.get('enabled')),
                         **_ultima(atual))
        linhas.append(linha)
    for cod in CODIGOS_REMOVIDOS:
        antigo = conta.get(cod)
        if antigo:
            linhas.append({'codigo': cod, 'nome': antigo.get('title', ''), 'descricao': 'Removido da lista',
                           'agenda': descrever_agenda(antigo.get('schedule') or {}), 'job_id': antigo['jobId'],
                           'situacao': 'ok' if not antigo.get('enabled') else 'diverge',
                           'diferencas': [] if not antigo.get('enabled') else ['deveria estar desligado'],
                           'habilitado': bool(antigo.get('enabled')), 'removido': True})
    return linhas


def aplicar(simular=False) -> list[dict]:
    """Cria o que falta e corrige o que diverge. Devolve o que foi (ou seria) feito."""
    api_key, token, site = _config()
    feito = []
    for linha in validar():
        if linha['situacao'] == 'ok':
            continue
        if linha.get('removido'):
            acao = {'codigo': linha['codigo'], 'acao': 'desligar'}
            if not simular:
                _api('PATCH', f"/jobs/{linha['job_id']}", api_key, {'job': {'enabled': False}})
            feito.append(acao)
            continue
        job = next(j for j in JOBS if j.codigo == linha['codigo'])
        corpo = {'job': _payload(job, token, site)}
        if linha['situacao'] == 'falta':
            if not simular:
                resp = _api('PUT', '/jobs', api_key, corpo)
                linha['job_id'] = resp.get('jobId')
            feito.append({'codigo': job.codigo, 'acao': 'criar', 'job_id': linha['job_id']})
        else:
            if not simular:
                _api('PATCH', f"/jobs/{linha['job_id']}", api_key, corpo)
            feito.append({'codigo': job.codigo, 'acao': 'corrigir', 'job_id': linha['job_id'],
                          'diferencas': linha['diferencas']})
    return feito


def _chamar_endpoint(job: Job, token: str, site: str) -> tuple[bool, str]:
    cab = {CABECALHO_VERIFICAR: '1', 'Accept': 'application/json'}
    if job.token:
        cab['X-Task-Token'] = token
    req = urllib.request.Request(site + job.caminho, method=job.metodo, headers=cab,
                                 data=b'' if job.metodo == 'POST' else None)
    try:
        # O plano gratuito pode estar dormindo: a primeira chamada demora.
        with urllib.request.urlopen(req, timeout=90) as resp:
            if job.token:
                corpo = json.loads(resp.read() or b'{}')
                if not corpo.get('verificacao'):
                    return False, 'O endpoint respondeu sem confirmar a verificação (versão antiga no ar?).'
            return True, f'HTTP {resp.status}'
    except urllib.error.HTTPError as e:
        motivos = {401: 'token não enviado', 403: 'token recusado (TASK_TOKEN diferente?)',
                   404: 'endereço não existe', 405: 'método não aceito',
                   503: 'TASK_TOKEN vazio no sistema'}
        return False, f'HTTP {e.code}: {motivos.get(e.code, "erro no sistema")}'
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        return False, f'Sem resposta: {e}'


def testar(codigos=None) -> list[dict]:
    """Verifica cada endpoint (sem executar a tarefa) e traz a última execução."""
    _, token, site = _config()
    try:
        api_key = get_param('CRONJOB_API_KEY', '')
        conta = _jobs_da_conta(api_key)
    except ErroAgendamento as e:
        conta, erro_conta = {}, str(e)
    else:
        erro_conta = ''
    linhas = []
    for job in JOBS:
        if codigos and job.codigo not in codigos:
            continue
        ok, detalhe = _chamar_endpoint(job, token, site)
        linha = {'codigo': job.codigo, 'nome': job.nome, 'ok': ok, 'detalhe': detalhe}
        atual = conta.get(job.codigo)
        if atual:
            linha.update(_ultima(atual))
            linha['habilitado'] = bool(atual.get('enabled'))
        elif erro_conta:
            linha['aviso'] = erro_conta
        linhas.append(linha)
    return linhas
