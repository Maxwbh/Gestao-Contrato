# Arquitetura e integrações

Referência técnica do Gestão de Contratos. O [README](../../README.md) traz a visão
resumida; aqui ficam os detalhes. Conferido no código em dezembro de 2026
(`gestao_contrato/settings.py`, `*/urls.py`, `*/services/`, `gestao_contrato/celery.py`).

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../assets/readme/arquitetura-solucao-escuro.svg">
  <img src="../assets/readme/arquitetura-solucao-claro.svg" alt="Arquitetura: usuários acessam a aplicação Django (core, contratos, financeiro, notificacoes, portal_comprador, accounts), que usa PostgreSQL, Celery com Redis (opcional) e cron externo, e integra o motor pyCobrança, a Cobrança-API, IBGE/Banco Central, SMTP/Twilio/WhatsApp e IA." width="100%">
</picture>

## Módulos (apps Django)

| App | Responsabilidade |
|-----|------------------|
| `core` | Contabilidades, imobiliárias, imóveis, compradores, contas bancárias, usuários e acessos, parâmetros do sistema, tarefas HTTP (`/api/tasks/`) |
| `contratos` | Contratos, tabela de juros por ciclo, prestações intermediárias, índices de reajuste, rescisão, cessão, minutas, importação por IA |
| `financeiro` | Parcelas, pagamentos, reajustes, boletos, CNAB, cobrança registrada, conciliação, relatórios, API de BI, webhooks |
| `notificacoes` | E-mail, SMS e WhatsApp, templates, régua de cobrança, chatbot |
| `portal_comprador` | Autoatendimento do comprador (PWA, Web Push) |
| `accounts` | Login, troca e recuperação de senha |

Isolamento: cada usuário interno só alcança as imobiliárias a que tem acesso
(`core/mixins.py` e `core.middleware.IsolamentoAcessoMiddleware`); o comprador
só alcança o portal.

## Dados

| Banco | Situação |
|-------|----------|
| **PostgreSQL** (psycopg 3) | Banco de produção (Render + Supabase). `docker-compose.yml` sobe a versão 15. Schema dedicado via `search_path`. |
| SQLite | Usado quando `DATABASE_URL` não é definido: desenvolvimento rápido e o CI. |
| MySQL, Oracle | Há opções de conexão em `settings.py`, mas os drivers estão comentados em `requirements.txt` e não há testes nesses bancos. **Não suportados oficialmente.** |

## Execução agendada

Duas formas, que coexistem:

| Mecanismo | O que roda | Exige |
|-----------|-----------|-------|
| **HTTP + cron externo** (`/api/tasks/…`, header `X-Task-Token`) | Status de parcelas, reajustes, notificações de vencimento e inadimplência, bloqueio de crédito (`run-all`), relatórios semanal e mensal, índices, bounces, limpeza de sessões | Só a aplicação web — é o modo do plano gratuito do Render. Ver [CRONJOB.md](../deployment/CRONJOB.md). |
| **Celery beat + worker** (Redis) | Polling de boletos Sicoob (de hora em hora), conciliação Pix (diária), fila CIP (a cada 30 min), agendamento e retentativa do Pix Automático, reajustes e notificações | Worker e beat em execução — plano com *background worker*. |

Sem Celery, a cobrança registrada concilia **só por webhook**: o polling Sicoob, a
conciliação Pix, a fila CIP e o Pix Automático não rodam.

## Integrações

| Integração | Uso | Como conecta | Configuração |
|-----------|-----|--------------|--------------|
| **Motor offline de boleto e CNAB** (provedor *pyCobrança* no sistema) | Boleto e carnê em PDF, remessa e retorno CNAB | REST; implementação atual: boleto_cnab_api 1.5.0 (ver abaixo) | `BRCOBRANCA_URL` (nome histórico) |
| **Cobrança-API** | Cobrança registrada C6, Sicoob e Inter: boleto, BoletoPix, Pix, Pix Automático, carnê, link de pagamento | REST com credenciais cifradas por conta; eventos por webhook HMAC (`/financeiro/webhooks/boleto-api/`) | `BOLETO_API_URL`, `EVENT_WEBHOOK_SECRET`, `CREDENTIALS_ENCRYPTION_KEY` |
| **Pix (webhook)** | Recebimento de Pix | Webhook com token (`/financeiro/webhook/pix/`) | `PIX_WEBHOOK_TOKEN` |
| **IBGE (SIDRA) e Banco Central (SGS)** | Índices IPCA, IGP-M, INCC, SELIC e outros | HTTP, sob demanda e por tarefa | — |
| **SMTP** | E-mail | SMTP | `EMAIL_*` |
| **Twilio** | SMS e WhatsApp | API + webhook (`/notificacoes/webhook/twilio/`) | `TWILIO_*` |
| **WhatsApp (Evolution API / Meta)** | Mensagens e chatbot | API + webhooks com apikey/assinatura | Configuração no sistema |
| **IA (Claude, Gemini)** | Importação de contratos em PDF/imagem; chatbot | API, chaves só no ambiente | `ANTHROPIC_API_KEY`, `GEMINI_API_KEY` |
| **Ferramentas de BI** | Posição de contratos (Power BI, Looker, Metabase) | `GET /financeiro/api/relatorios/posicao/` com Bearer | `BI_API_TOKEN` |

Referência completa de variáveis: [ENV_PARAMETROS.md](../deployment/ENV_PARAMETROS.md).

## Motor de cobrança offline

| Item | Situação verificada em 01/12/2026 |
|------|-----------------------------------|
| Nome no sistema | Provedor `pycobranca` da conta bancária (o valor legado `brcobranca` é aceito) |
| Como a aplicação conversa | REST em `BRCOBRANCA_URL`: `/api/boleto`, `/api/boleto/multi`, `/api/remessa`, `/api/retorno`, `/api/bancos`, `/api/health` |
| Implementação construída por este repositório | `Dockerfile.brcobranca` (Ruby 3.3) clona [boleto_cnab_api](https://github.com/Maxwbh/boleto_cnab_api) e [brcobranca](https://github.com/Maxwbh/brcobranca); usado só pelo `docker-compose.yml` (desenvolvimento local). O `render.yaml` não cria mais o serviço `brcobranca-api`: no Render o motor é o Cobrança_API, publicado pelo próprio repositório e apontado em `BRCOBRANCA_URL`/`BOLETO_API_URL` (ver [RENDER.md](../deployment/RENDER.md#-motor-de-boletos-cobrança_api-no-render-free)) |
| Implementação publicada | `GET /api/info` responde `"Boleto CNAB API"`, versão 1.5.0 |
| Bancos e layouts | Tabela em `financeiro/services/bancos.py`, conferida contra `GET /api/bancos` |

O nome *pyCobrança* identifica o provedor offline na aplicação. Este repositório
não traz uma implementação em Python desse motor. Qualquer serviço que siga o
mesmo contrato REST pode ser apontado em `BRCOBRANCA_URL`, mas só o
boleto_cnab_api foi testado aqui.

Limitações observadas no motor: só o C6 recusa carteira fora da lista declarada;
o Sicredi é recusado na geração (defeito do motor); alguns bancos geram remessa
num layout e só leem o retorno em outro (BB e Unicred: retorno 400; Sicoob: 240).

## Cobrança bancária

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../assets/readme/fluxo-cobranca-escuro.svg">
  <img src="../assets/readme/fluxo-cobranca-claro.svg" alt="Fluxo de cobrança: trilho offline (boleto, remessa CNAB, banco, retorno, baixa) e trilho registrado (registro na Cobrança-API, banco, eventos por webhook, polling e fila CIP, máquina de estados, baixa), convergindo no painel de conciliação." width="100%">
</picture>

O provedor é escolhido **por conta bancária**. Contas no motor offline entram na
remessa CNAB; contas com provedor on-line não entram em remessa e conciliam por
evento. Histórias de usuário: [HU-23 a HU-26](../analise/historias-usuario/INDICE.md)
e [BAPI](../api/BOLETO_API_HUS.md).

## Estrutura de pastas

```
Gestao-Contrato/
├── gestao_contrato/   settings, urls, celery, wsgi
├── core/              cadastros, contas bancárias, acessos, tarefas HTTP
├── contratos/         contratos, índices, intermediárias, importação por IA
├── financeiro/        parcelas, cobrança, CNAB, conciliação, relatórios, webhooks
│   └── services/      boleto_service, cnab_service, bancos, boleto_api_*, relatorio…
├── notificacoes/      mensagens, templates, régua, chatbot
├── portal_comprador/  portal do comprador (PWA)
├── accounts/          autenticação
├── templates/ static/ interface (Materialize CSS, AG Grid, Chart.js, Leaflet)
├── docs/              manuais, HUs, arquitetura, deploy, marca
└── tests/             unit / integration / functional
```

Modelo de dados: [ESTRUTURA_DADOS.md](ESTRUTURA_DADOS.md).
