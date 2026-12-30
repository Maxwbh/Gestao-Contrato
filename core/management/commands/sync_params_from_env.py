"""
Sincroniza parâmetros do .env com a tabela ParametroSistema.

Comportamento padrão:
  - Atualiza apenas registros cujo valor no .env é não-vazio e diferente do default.
  - NUNCA sobrescreve registros com modificado_manualmente=True (alterados pelo admin).
  - Use --force para forçar a sobrescrita mesmo de valores alterados manualmente.

Opções:
  --dry-run   Mostra o que seria alterado sem gravar.
  --force     Sobrescreve todos os registros, incluindo os alterados manualmente.
"""
from django.core.management.base import BaseCommand
from django.db import transaction

SIM_NAO = [['1', 'Sim'], ['0', 'Não']]

# (chave, grupo, tipo, default, descricao[, opcoes])
# Nome, grupo, domínio (tipo e opções) e descrição são do sistema: o comando os
# mantém iguais a esta lista. Pela tela o usuário só altera o valor.
PARAMETROS = [
    # ── E-mail SMTP ──────────────────────────────────────────────────────────
    ('EMAIL_BACKEND',    'email', 'lista',  'django.core.mail.backends.console.EmailBackend',
     'Forma de envio dos e-mails. No Render Free o SMTP é bloqueado: use a API do Brevo '
     '(exige BREVO_API_KEY)',
     [['django.core.mail.backends.smtp.EmailBackend', 'SMTP'],
      ['notificacoes.email_brevo.BrevoEmailBackend', 'API do Brevo'],
      ['django.core.mail.backends.console.EmailBackend', 'Console (não envia; só desenvolvimento)']]),
    ('EMAIL_HOST',       'email', 'str',    'localhost',
     'Servidor SMTP. Ex.: smtp.zoho.com, smtp.gmail.com'),
    ('EMAIL_PORT',       'email', 'int',    '587',
     'Porta SMTP. 587 para TLS, 465 para SSL'),
    ('EMAIL_USE_TLS',    'email', 'bool',   'True',
     'Ativar STARTTLS (porta 587). Mutuamente exclusivo com EMAIL_USE_SSL'),
    ('EMAIL_USE_SSL',    'email', 'bool',   'False',
     'Ativar SSL nativo (porta 465). Mutuamente exclusivo com EMAIL_USE_TLS'),
    ('EMAIL_HOST_USER',  'email', 'str',    '',
     'Usuário SMTP (geralmente o endereço de e-mail remetente)'),
    ('EMAIL_HOST_PASSWORD', 'email', 'secret', '',
     'Senha SMTP ou senha de aplicativo'),
    ('DEFAULT_FROM_EMAIL', 'email', 'str',  'noreply@gestaocontrato.com.br',
     'Endereço remetente padrão para todos os e-mails do sistema'),
    ('EMAIL_TIMEOUT',    'email', 'int',    '10',
     'Timeout de conexão TCP com o servidor SMTP (segundos)'),

    # ── Twilio ───────────────────────────────────────────────────────────────
    ('TWILIO_ACCOUNT_SID',        'twilio', 'str',    '',
     'Account SID da conta Twilio'),
    ('TWILIO_AUTH_TOKEN',         'twilio', 'secret', '',
     'Auth Token da conta Twilio'),
    ('TWILIO_PHONE_NUMBER',       'twilio', 'str',    '',
     'Número Twilio para SMS (E.164, ex.: +15551234567)'),
    ('TWILIO_WHATSAPP_NUMBER',    'twilio', 'str',    '',
     'Número Twilio para WhatsApp (ex.: whatsapp:+15551234567)'),
    ('TWILIO_STATUS_CALLBACK_URL', 'twilio', 'str',    '',
     'URL de webhook para callbacks de status Twilio'),

    # ── Bounce / IMAP ────────────────────────────────────────────────────────
    ('BOUNCE_EMAIL_ADDRESS', 'imap', 'str',    '',
     'Endereço de e-mail que recebe os bounces'),
    ('BOUNCE_IMAP_HOST',     'imap', 'str',    'imap.zoho.com',
     'Servidor IMAP para leitura de bounces'),
    ('BOUNCE_IMAP_PORT',     'imap', 'int',    '993',
     'Porta IMAP (993 = SSL)'),
    ('BOUNCE_IMAP_USER',     'imap', 'str',    '',
     'Usuário IMAP'),
    ('BOUNCE_IMAP_PASSWORD', 'imap', 'secret', '',
     'Senha IMAP'),
    ('BOUNCE_IMAP_FOLDER',   'imap', 'str',    'INBOX',
     'Pasta IMAP monitorada'),

    # ── Modo de Teste ────────────────────────────────────────────────────────
    # TEST_MODE, TEST_RECIPIENT_EMAIL e TEST_RECIPIENT_PHONE NÃO são
    # sincronizados: vêm só do ambiente (settings) e o banco não os sobrescreve
    # (core.parametros.CHAVES_SOMENTE_AMBIENTE). Decisão D01.

    # ── Notificações ─────────────────────────────────────────────────────────
    ('NOTIFICACAO_DIAS_ANTECEDENCIA',  'notificacao', 'int', '5',
     'Dias de antecedência para notificar vencimento próximo'),
    ('NOTIFICACAO_DIAS_INADIMPLENCIA', 'notificacao', 'int', '3',
     'Dias após vencimento para alertar inadimplência'),
    ('NOTIFICACAO_EMAIL_AO_GERAR_BOLETO', 'notificacao', 'lista', '0',
     'Envia e-mail ao comprador automaticamente ao gerar boleto', SIM_NAO),

    # ── Tarefas Agendadas ────────────────────────────────────────────────────
    ('TASK_TOKEN', 'tarefa', 'secret', '',
     'Token das tarefas agendadas: o cron-job.org envia no cabeçalho X-Task-Token'),
    ('CRONJOB_API_KEY', 'tarefa', 'secret', '',
     'Chave da API do cron-job.org (Settings → API). Usada para validar, criar e testar os jobs'),

    # ── BRCobrança ───────────────────────────────────────────────────────────
    ('BRCOBRANCA_URL',           'pycobranca', 'str', 'http://localhost:9292',
     'URL base do motor offline pyCobrança (gateway cobranca-api)'),
    ('BRCOBRANCA_TIMEOUT',       'pycobranca', 'int', '30',
     'Timeout para chamadas à API BRCobrança (segundos)'),
    ('BRCOBRANCA_MAX_TENTATIVAS', 'pycobranca', 'int', '3',
     'Número máximo de tentativas em caso de falha'),
    ('BRCOBRANCA_DELAY_INICIAL', 'pycobranca', 'int', '2',
     'Delay inicial de retry em segundos (dobra a cada tentativa)'),

    # ── Portal do Comprador ──────────────────────────────────────────────────
    ('PORTAL_EMAIL_VERIFICACAO', 'portal', 'bool', 'True',
     'Sem efeito: a confirmação do e-mail no cadastro do portal é sempre obrigatória'),
    ('PORTAL_NOME', 'portal', 'str', 'Portal do Comprador',
     'Nome exibido no portal do comprador'),
    ('PORTAL_URL_BASE', 'portal', 'str', '',
     'URL pública do portal do comprador (ex.: https://portal.suaempresa.com.br)'),
    ('PORTAL_TOKEN_DIAS', 'portal', 'int', '30',
     'Validade em dias do token de acesso do comprador ao portal'),
    ('PORTAL_AUTO_CADASTRO', 'portal', 'lista', '0',
     'Permite auto-cadastro no portal', SIM_NAO),
    ('PORTAL_MSG_BOAS_VINDAS', 'portal', 'texto', '',
     'Mensagem de boas-vindas exibida ao comprador no portal'),

    # ── Aplicação ────────────────────────────────────────────────────────────
    ('SITE_URL', 'aplicacao', 'str', 'http://localhost:8000',
     'URL pública do site sem barra final. Usada em links de e-mails'),

    # ── APIs BCB ─────────────────────────────────────────────────────────────
    ('BCBAPI_URL',    'bcb', 'str', 'https://api.bcb.gov.br/dados/serie/bcdata.sgs.{}/dados',
     'URL template da API de séries temporais do Banco Central'),
    ('IPCA_SERIE_ID', 'bcb', 'str', '433',
     'Código da série IPCA no BCB'),
    ('IGPM_SERIE_ID', 'bcb', 'str', '189',
     'Código da série IGP-M no BCB'),
    ('SELIC_SERIE_ID', 'bcb', 'str', '432',
     'Código da série SELIC no BCB'),

    # ── Segurança — Boleto Público ───────────────────────────────────────────
    ('BOLETO_TOKEN_DIAS_VALIDADE', 'seguranca', 'int', '90',
     'Validade em dias do link público de boleto (/b/<uuid>/). 0 = sem expiração.'),
    ('BOLETO_RATE_LIMIT_POR_HORA', 'seguranca', 'int', '20',
     'Máximo de acessos por IP por hora na URL pública de boleto.'),

    # ── Chatbot IA (Seção 30) ────────────────────────────────────────────────
    # ANTHROPIC_API_KEY NÃO é sincronizada: ParametroSistema guarda o valor em
    # texto claro no banco (visível no Admin). A chave vive só como variável de
    # ambiente (settings); linhas legadas no banco seguem funcionando como
    # fallback de leitura, mas não são criadas/atualizadas por este comando.
    ('CHATBOT_IA_ATIVO', 'chatbot_ia', 'lista', 'false',
     'H-10: ativa ou desativa a IA no chatbot sem deploy',
     [['true', 'Ativa'], ['false', 'Desativada']]),
    ('CHATBOT_MODELO', 'chatbot_ia', 'str', 'claude-haiku-4-5-20251001',
     'H-09: modelo Claude a usar. Padrão: claude-haiku-4-5-20251001 (rápido e barato)'),
    ('CHATBOT_MAX_TOKENS_POR_RESPOSTA', 'chatbot_ia', 'int', '300',
     'H-09: limite de tokens na resposta humanizada (~200-300 palavras)'),
    ('CHATBOT_SYSTEM_PROMPT', 'chatbot_ia', 'texto', '',
     'H-08: prompt de sistema para humanizador. Deixe vazio para usar o padrão embutido.'),
    ('CHATBOT_SYSTEM_PROMPT_CLASSIFIER', 'chatbot_ia', 'texto', '',
     'H-08: prompt para classificador de intent. Deixe vazio para usar o padrão embutido.'),

    # ── IA — modelos configuráveis (importação de PDF) ───────────────────────
    ('IA_TIERS_CLAUDE', 'chatbot_ia', 'str',
     'claude-haiku-4-5-20251001,claude-sonnet-5,claude-opus-4-8',
     'Cascade de modelos Claude da importação de PDF (CSV, ordem barato→caro). '
     'Um WorkflowIA ativo no Admin tem precedência sobre este parâmetro.'),
    ('IA_GEMINI_MODELO', 'chatbot_ia', 'str', 'gemini-2.0-flash',
     'Modelo Google Gemini do Tier 0 gratuito da importação de PDF.'),
]


def _load_env_config():
    try:
        from decouple import config as env_config
        return env_config
    except ImportError:
        import os
        return lambda key, default='': os.environ.get(key, default)


class Command(BaseCommand):
    help = 'Sincroniza parâmetros do arquivo .env com a tabela ParametroSistema no banco.'

    def add_arguments(self, parser):
        parser.add_argument(
            '--dry-run',
            action='store_true',
            help='Exibe o que seria alterado sem gravar no banco.',
        )
        parser.add_argument(
            '--force',
            action='store_true',
            help='Sobrescreve todos os registros com o valor do .env, '
                 'inclusive os alterados manualmente pelo admin.',
        )

    def handle(self, *args, **options):
        from core.models import ParametroSistema
        from core.parametros import invalidar_cache

        dry_run = options['dry_run']
        force = options['force']
        env_config = _load_env_config()

        atualizados = []
        ignorados = []
        criados = []

        with transaction.atomic():
            for item in PARAMETROS:
                chave, grupo, tipo, default, descricao = item[:5]
                opcoes = item[5] if len(item) > 5 else []
                valor_env = str(env_config(chave, default=default))
                tem_valor_env = valor_env.strip() and valor_env != default

                obj, created = ParametroSistema.objects.get_or_create(
                    chave=chave,
                    defaults={
                        'valor': valor_env,
                        'tipo': tipo,
                        'grupo': grupo,
                        'descricao': descricao,
                        'opcoes': opcoes,
                    },
                )

                if created:
                    criados.append((chave, valor_env if tipo != 'secret' else '••••••••'))
                    continue

                # Metadados são do sistema: sempre iguais à lista acima.
                definicao = {'tipo': tipo, 'grupo': grupo, 'descricao': descricao, 'opcoes': opcoes}
                mudou = [c for c, v in definicao.items() if getattr(obj, c) != v]
                if mudou and not dry_run:
                    for campo in mudou:
                        setattr(obj, campo, definicao[campo])
                    obj.save()

                # Valores alterados manualmente pelo admin têm prioridade
                if obj.modificado_manualmente and not force:
                    ignorados.append((chave, 'alterado manualmente — use --force para sobrescrever'))
                    continue

                deve_atualizar = force or tem_valor_env
                atual = obj.get_valor_tipado() if tipo == 'secret' else obj.valor
                if deve_atualizar and atual != valor_env:
                    valor_exibir = valor_env if tipo != 'secret' else '••••••••'
                    valor_anterior = obj.valor if tipo != 'secret' else '••••••••'
                    atualizados.append((chave, valor_anterior, valor_exibir))
                    if not dry_run:
                        obj.valor = valor_env
                        obj.modificado_manualmente = False
                        obj.save(update_fields=['valor', 'modificado_manualmente'])
                else:
                    ignorados.append((chave, ''))

            if dry_run:
                transaction.set_rollback(True)

        if criados:
            self.stdout.write(self.style.SUCCESS(f'\nCriados ({len(criados)}):'))
            for chave, val in criados:
                self.stdout.write(f'  + {chave} = {val}')

        if atualizados:
            label = '[DRY-RUN] Seriam atualizados' if dry_run else 'Atualizados'
            self.stdout.write(self.style.WARNING(f'\n{label} ({len(atualizados)}):'))
            for chave, antes, depois in atualizados:
                self.stdout.write(f'  ~ {chave}: "{antes}" → "{depois}"')

        protegidos = [(c, m) for c, m in ignorados if m]
        sem_mudanca = [(c, m) for c, m in ignorados if not m]

        if protegidos:
            self.stdout.write(self.style.ERROR(f'\nProtegidos — alterados manualmente ({len(protegidos)}):'))
            for chave, motivo in protegidos:
                self.stdout.write(f'  ! {chave}: {motivo}')

        if sem_mudanca:
            self.stdout.write(self.style.HTTP_INFO(
                f'\nSem alteração (valor igual ou .env com default): {len(sem_mudanca)}'
            ))

        if not dry_run and atualizados:
            invalidar_cache()
            self.stdout.write(self.style.SUCCESS('\nCache de parâmetros invalidado.'))

        total = len(criados) + len(atualizados)
        sufixo = ' (dry-run — nenhuma alteração gravada)' if dry_run else ''
        self.stdout.write(self.style.SUCCESS(
            f'\nConcluído: {total} parâmetro(s) processado(s){sufixo}.'
        ))
