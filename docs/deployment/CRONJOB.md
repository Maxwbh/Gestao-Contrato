# Configuração de Tarefas Agendadas — cron-job.org

**Sistema:** Gestão de Contratos — M&S do Brasil LTDA  
**Desenvolvedor:** Maxwell da Silva Oliveira  
**Última atualização:** 2026-04-18

> O Render Free Tier não oferece Background Workers (Celery). Todas as tarefas
> agendadas são executadas via HTTP POST por cron externo.
> Serviço recomendado: **[cron-job.org](https://cron-job.org)** (gratuito, sem limite de jobs).

---

## Índice

1. [Pré-requisitos](#1-pré-requisitos)
2. [Como obter o TASK_TOKEN](#2-como-obter-o-task_token)
3. [Jobs obrigatórios](#3-jobs-obrigatórios)
4. [Jobs complementares](#4-jobs-complementares)
5. [Jobs de rastreamento de mensagens](#5-jobs-de-rastreamento-de-mensagens)
6. [Configuração passo a passo no cron-job.org](#6-configuração-passo-a-passo-no-cron-joborg)
7. [Referência de todos os endpoints](#7-referência-de-todos-os-endpoints)
8. [Monitoramento e alertas](#8-monitoramento-e-alertas)
9. [Variáveis de ambiente relacionadas](#9-variáveis-de-ambiente-relacionadas)
10. [Troubleshooting](#10-troubleshooting)

---

## 1. Pré-requisitos

| Item | Descrição |
|------|-----------|
| Conta cron-job.org | Gratuita — [cron-job.org/en/signup](https://cron-job.org/en/signup) |
| App no Render | Deploy realizado com sucesso |
| TASK_TOKEN | Copiado do painel do Render após o deploy |
| BOUNCE_IMAP_PASSWORD | Definido manualmente no Render (para bounce monitoring) |

**URL base do app:**
```
https://gestao-contrato-web-mt6j.onrender.com
```

---

## 2. Como obter o TASK_TOKEN

1. Acesse o [Dashboard do Render](https://dashboard.render.com)
2. Selecione o serviço **gestao-contrato-web**
3. Vá em **Environment → Environment Variables**
4. Copie o valor de **`TASK_TOKEN`** (gerado automaticamente no deploy)

> ⚠️ Nunca exponha o `TASK_TOKEN` publicamente. Trate como senha.

Para verificar se o token está funcionando:
```bash
curl -s -X POST \
  https://gestao-contrato-web-mt6j.onrender.com/api/tasks/status/ \
  -H "X-Task-Token: SEU_TOKEN_AQUI"
```

---

## 3. Jobs Obrigatórios

> ⚙️ **Configuração automática:** o script `configurar_cronjob.py` (raiz do
> repositório) aplica a estratégia de keep-alive abaixo via API do cron-job.org:
> ```bash
> CRONJOB_API_KEY=<chave> python configurar_cronjob.py          # aplica
> CRONJOB_API_KEY=<chave> python configurar_cronjob.py --dry-run # só exibe
> ```
> Chave em: cron-job.org → Settings → API → Generate API Key.

### Job 1 — Keep-Alive (prevenir hibernação)

O Render Free Tier hiberna serviços após **15 minutos** sem requisições, mas o
limite de **750h/mês é compartilhado** entre todos os serviços gratuitos da
conta — keep-alive 24/7 em 3 serviços esgota o limite em ~10 dias e o Render
**suspende tudo**. Por isso o keep-alive é restrito a horário comercial e
**apenas** ao serviço principal.

| Campo | Valor |
|-------|-------|
| **Nome** | `keep-alive-gestao` |
| **URL** | `https://gestao-contrato-web-mt6j.onrender.com/health/` |
| **Método** | `GET` |
| **Intervalo** | A cada **14 minutos** |
| **Dias/Horário** | **Seg–Sex, 08:00–18:00** (America/Sao_Paulo) |
| **Autenticação** | Nenhuma |
| **Timeout** | 30 segundos |

Consumo estimado: ~220h/mês — folga de ~530h dentro do limite de 750h.

**Resposta esperada (HTTP 200):**
```json
{
  "status": "healthy",
  "timestamp": "2026-04-10T08:00:00Z",
  "checks": {
    "database": {"status": "healthy", "latency_ms": 2.5},
    "cache":    {"status": "healthy", "latency_ms": 1.3}
  }
}
```

---

### Job 2 — ~~Keep-Alive BRCobrança~~ (não usar)

> ⚠️ **Removido da estratégia.** O motor de boletos — hoje o **Cobrança_API**
> no Render Free, que substituiu o antigo `brcobranca-api` em Ruby — deve
> **dormir** quando não há boletos sendo gerados. O `render.yaml` não cria
> mais o `brcobranca-api`. Não há keep-alive: o portal
> do comprador acorda o motor em segundo plano quando o comprador abre o painel
> ou "Meus boletos" com algo a pagar (o robô do WhatsApp e o link público de
> boleto registrado também) (no máximo um `GET` por host a cada 4 min),
> e a geração aguarda o cold start sozinha (telas internas: até
> `BRCOBRANCA_COLD_START_WAIT`; portal: até 60 s). A primeira geração depois
> do sono leva ~50–60 s; as seguintes são imediatas. Ver
> [RENDER.md](RENDER.md#-motor-de-boletos-cobrança_api-no-render-free).
> Se existir um job pingando o motor de boletos, **desative-o** (o
> `configurar_cronjob.py` faz isso automaticamente para o host antigo).

---

### Job 3 — Tarefas Diárias (Orquestrador Principal)

Executa **todas** as tarefas em sequência: atualiza status de parcelas,
processa reajustes, envia notificações de vencimento e inadimplência.

| Campo | Valor |
|-------|-------|
| **Nome** | `gestao-run-all-tasks` |
| **URL** | `https://gestao-contrato-web-mt6j.onrender.com/api/tasks/run-all/` |
| **Método** | `POST` |
| **Horário** | Todo dia às **08:00** (fuso America/Sao_Paulo) |
| **Header** | `X-Task-Token: <SEU_TOKEN>` |
| **Timeout** | 120 segundos |

**Resposta esperada (HTTP 200 ou 207):**
```json
{
  "status": "success",
  "executed_at": "2026-04-10T11:00:00Z",
  "tasks": [
    {"task": "atualizar_status_parcelas", "success": true, "duration_seconds": 1.2},
    {"task": "processar_reajustes",       "success": true, "duration_seconds": 0.8},
    {"task": "processar_fila_notificacoes","success": true,"duration_seconds": 3.1},
    {"task": "enviar_notificacoes",        "success": true, "duration_seconds": 2.4},
    {"task": "enviar_inadimplentes",       "success": true, "duration_seconds": 1.9}
  ]
}
```

> **Nota:** HTTP 207 (Multi-Status) indica sucesso parcial — alguma tarefa falhou,
> mas as demais foram executadas. Verificar o log de cada `task`.

---

## 4. Jobs Complementares

### Job 4 — Relatório Semanal (Imobiliárias)

Envia e-mail de resumo semanal para cada imobiliária: recebimentos da semana,
inadimplência atual e parcelas vencendo em 7 dias.

| Campo | Valor |
|-------|-------|
| **Nome** | `gestao-relatorio-semanal` |
| **URL** | `https://gestao-contrato-web-mt6j.onrender.com/api/tasks/relatorio-semanal/` |
| **Método** | `POST` |
| **Horário** | Toda **segunda-feira às 07:00** |
| **Header** | `X-Task-Token: <SEU_TOKEN>` |
| **Timeout** | 60 segundos |

---

### Job 5 — Relatório Mensal (Consolidado)

Envia e-mail consolidado para cada contabilidade com totais por imobiliária.
Executa automaticamente no 1º dia útil do mês.

| Campo | Valor |
|-------|-------|
| **Nome** | `gestao-relatorio-mensal` |
| **URL** | `https://gestao-contrato-web-mt6j.onrender.com/api/tasks/relatorio-mensal/` |
| **Método** | `POST` |
| **Horário** | Todo **dia 1 do mês às 06:00** |
| **Header** | `X-Task-Token: <SEU_TOKEN>` |
| **Timeout** | 60 segundos |

---

### Job 6 — Notificações Dedicado (fila + vencimentos + inadimplência)

Processa TODAS as notificações (fila pendente, vencimentos D-5..D0, inadimplência D+3..D+15).
Use quando quiser notificações mais frequentes que o ciclo diário principal.

| Campo | Valor |
|-------|-------|
| **Nome** | `gestao-notificacoes` |
| **URL** | `https://gestao-contrato-web-mt6j.onrender.com/api/tasks/processar-notificacoes/` |
| **Método** | `POST` |
| **Horário** | A cada **6 horas** (06:00, 12:00, 18:00, 00:00) |
| **Header** | `X-Task-Token: <SEU_TOKEN>` |
| **Timeout** | 90 segundos |

> **Opcional** — se o Job 3 (run-all) estiver funcionando corretamente e
> a frequência diária for suficiente, este job não é necessário.

---

### Job 7 — Atualizar Índices Econômicos (IBGE + BCB)

Baixa os últimos 13 meses de IPCA, INPC, IGP-M, INCC, IGP-DI, SELIC e TR
das APIs públicas do IBGE e Banco Central. Mantém a base de índices atualizada
para que reajustes possam ser calculados automaticamente na grid de pendentes.

| Campo | Valor |
|-------|-------|
| **Nome** | `gestao-atualizar-indices` |
| **URL** | `https://gestao-contrato-web-mt6j.onrender.com/api/tasks/atualizar-indices/` |
| **Método** | `POST` |
| **Horário** | Toda **segunda-feira às 07:00** |
| **Header** | `X-Task-Token: <SEU_TOKEN>` |
| **Timeout** | 120 segundos |

> Sucesso parcial é tolerado: se 5 de 7 índices forem importados e 2 falharem
> (API indisponível), o status será `success` — apenas falha total retorna erro.

---

## 5. Jobs de Rastreamento de Mensagens

### Job 8 — Processamento de Bounces IMAP

Lê a caixa de e-mail `bounces@msbrasil.inf.br` via IMAP, detecta NDR/DSN
(e-mails não entregues) e atualiza `status_entrega = 'bounced'` no banco.

> **Pré-requisito:** Criar a caixa `bounces@msbrasil.inf.br` no Zoho Mail
> e definir `BOUNCE_IMAP_PASSWORD` no Render antes de ativar este job.

| Campo | Valor |
|-------|-------|
| **Nome** | `gestao-processar-bounces` |
| **URL** | `https://gestao-contrato-web-mt6j.onrender.com/api/tasks/processar-bounces/` |
| **Método** | `POST` |
| **Horário** | A cada **30 minutos** |
| **Header** | `X-Task-Token: <SEU_TOKEN>` |
| **Timeout** | 60 segundos |

---

### Job 9 — Limpar Sessões Django Expiradas

Remove sessões expiradas do banco de dados (equivalente a `manage.py clearsessions`).

| Campo | Valor |
|-------|-------|
| **Nome** | `gestao-limpar-sessoes` |
| **URL** | `https://gestao-contrato-web-mt6j.onrender.com/api/tasks/limpar-sessoes/` |
| **Método** | `POST` |
| **Horário** | Todo **domingo às 03:00** |
| **Header** | `X-Task-Token: <SEU_TOKEN>` |
| **Timeout** | 30 segundos |

---

## 6. Configuração Passo a Passo no cron-job.org

### 6.0 Configuração Automática via API (recomendado)

O script `docs/deployment/setup_cronjobs.sh` cria **todos os 9 jobs** automaticamente
via a API REST do cron-job.org. Basta ter o API key (Settings → API) e o `TASK_TOKEN`
do Render.

```bash
# Pré-requisito: TASK_TOKEN copiado do painel Render → Environment Variables
export CRONJOB_API_KEY="<sua-chave>"  # nunca grave a chave real neste arquivo
export TASK_TOKEN="<cole aqui o token do Render>"
bash docs/deployment/setup_cronjobs.sh
```

O script:
- Cria J-01..J-09 com schedules, timeouts e headers corretos
- J-08 (bounces) é criado como **desativado** — ativar após configurar o Zoho
- Exibe o `jobId` de cada job criado para referência

### 6.1 Criar conta e acessar o dashboard

1. Acesse [cron-job.org/en/signup](https://cron-job.org/en/signup)
2. Confirme o e-mail
3. Faça login e acesse **"Cron jobs"** no menu principal

### 6.2 Criar um novo job (exemplo: Keep-Alive)

1. Clique em **"Create cronjob"**
2. Preencha:

```
Title:     keep-alive-gestao
URL:       https://gestao-contrato-web-mt6j.onrender.com/health/
Schedule:  Every 10 minutes (selecione Minutes → Every: 10)
```

3. Em **"Advanced"** → **"Headers"** (para jobs com autenticação):
   - Clique em **"Add header"**
   - Key: `X-Task-Token`
   - Value: `<cole seu token aqui>`

4. Clique em **"Create"**

### 6.3 Configurar o fuso horário

No cron-job.org, o horário padrão é UTC. Para usar horário de Brasília (UTC-3):

- Nas configurações do job: **"Timezone"** → selecione `America/Sao_Paulo`
- Ou ajuste manualmente: Job 3 às 08:00 BRT = **11:00 UTC**

### 6.4 Tabela de horários (horário de Brasília / UTC)

| Job | BRT (Brasília) | UTC |
|-----|----------------|-----|
| Keep-Alive app | Cada 10 min | Cada 10 min |
| Keep-Alive BRCobrança | Cada 10 min | Cada 10 min |
| Run-all diário | 08:00 | 11:00 |
| Notificações dedicado | Cada 6 horas | Cada 6 horas |
| Atualizar índices | Segunda 07:00 | Segunda 10:00 |
| Relatório semanal | Segunda 07:30 | Segunda 10:30 |
| Relatório mensal | Dia 1 às 06:00 | Dia 1 às 09:00 |
| Processar bounces | Cada 30 min | Cada 30 min |
| Limpar sessões | Domingo 03:00 | Domingo 06:00 |

---

## 7. Referência de Todos os Endpoints

### Endpoints de Tarefas

Todos requerem header `X-Task-Token` e método `POST`.

| Endpoint | Descrição | Frequência sugerida |
|----------|-----------|---------------------|
| `/api/tasks/run-all/` | Executa todas as tarefas em sequência | Diário 08:00 |
| `/api/tasks/atualizar-parcelas/` | Atualiza status de parcelas vencidas | — (incluso no run-all) |
| `/api/tasks/processar-reajustes/` | Processa reajustes IPCA/IGP-M/SELIC pendentes | — (incluso no run-all) |
| `/api/tasks/enviar-notificacoes/` | Envia notificações de vencimento | — (incluso no run-all) |
| `/api/tasks/enviar-inadimplentes/` | Envia notificações de inadimplência | — (incluso no run-all) |
| `/api/tasks/processar-fila/` | Processa fila PENDENTE de notificações | — (incluso no run-all) |
| `/api/tasks/processar-notificacoes/` | Notificações dedicado (fila + venc. + inad.) | A cada 6h (opcional) |
| `/api/tasks/atualizar-indices/` | Baixa índices IBGE + BCB (7 tipos) | Toda segunda 07:00 |
| `/api/tasks/relatorio-semanal/` | Relatório semanal por imobiliária | Segunda 07:30 |
| `/api/tasks/relatorio-mensal/` | Relatório mensal consolidado | Dia 1 às 06:00 |
| `/api/tasks/processar-bounces/` | Bounce monitoring IMAP | A cada 30 min |
| `/api/tasks/limpar-sessoes/` | Limpa sessões Django expiradas | Domingo 03:00 |
| `/api/tasks/testar-notificacoes/` | Diagnóstico de notificações (dev) | Sob demanda |

### Endpoint de Saúde

| Endpoint | Método | Auth | Descrição |
|----------|--------|------|-----------|
| `/health/` | GET | Nenhuma | Health check + keep-alive |

### Endpoints de Webhook (recebem dados externos)

| Endpoint | Método | Auth | Descrição |
|----------|--------|------|-----------|
| `/notificacoes/webhook/twilio/` | POST | Assinatura Twilio | Confirmação de entrega SMS/WhatsApp (Twilio) |
| `/notificacoes/webhook/bsp/` | GET/POST | hub.verify_token / X-Hub-Signature-256 | Verificação hub + status/mensagens recebidas (BSP Brasileiro) |
| `/notificacoes/track/<uuid>/click/` | GET | Nenhuma | Rastreamento de clique em e-mail |

### Endpoint de Status (diagnóstico)

```bash
# Listar todas as tarefas disponíveis (sem autenticação)
curl https://gestao-contrato-web-mt6j.onrender.com/api/tasks/status/
```

---

## 8. Monitoramento e Alertas

### 8.1 Alertas no cron-job.org

Em cada job, acesse **"Notifications"** e configure:

- ✅ **Alert on failure** — e-mail quando o job retornar erro (non-2xx)
- ✅ **Alert on timeout** — e-mail quando o job demorar mais que o timeout configurado
- Destinatário: `receber@msbrasil.inf.br` (ou `maxwbh@gmail.com`)

### 8.2 Verificar execuções

No cron-job.org, cada job exibe:

- **Last execution** — timestamp da última execução
- **Last status** — HTTP status da resposta
- **History** — log das últimas 25 execuções
- **Response body** — JSON retornado pelo servidor

### 8.3 Interpretar respostas

| HTTP Status | Significado | Ação |
|-------------|-------------|------|
| `200 OK` | Todas as tarefas concluíram com sucesso | Nenhuma |
| `207 Multi-Status` | Sucesso parcial — alguma tarefa falhou | Verificar JSON `tasks[].errors` |
| `401 Unauthorized` | Token inválido ou expirado | Verificar `TASK_TOKEN` no Render |
| `429 Too Many Requests` | Rate limit atingido (30 req/min) | Aumentar intervalo entre jobs |
| `503 Service Unavailable` | App hibernado ou em deploy | Aguardar e verificar keep-alive |

### 8.4 Painel interno

Acesse o painel de mensagens do sistema:
```
https://gestao-contrato-web-mt6j.onrender.com/notificacoes/painel/
```

Mostra histórico completo de envios com status de entrega (Twilio) e
rastreamento de cliques (e-mail).

---

## 9. Variáveis de Ambiente Relacionadas

Configurar no painel **Render → Environment Variables**:

### Já configuradas (render.yaml)

| Variável | Valor | Descrição |
|----------|-------|-----------|
| `TASK_TOKEN` | *(gerado automaticamente)* | Token de autenticação das tasks |
| `SITE_URL` | `https://gestao-contrato-web-mt6j.onrender.com` | URL base para links de e-mail |
| `BRCOBRANCA_URL` | *(definir no painel — `sync: false`)* URL do Cobrança_API | Motor offline (pyCobrança) do Cobrança_API |
| `BOLETO_API_URL` | *(definir no painel — `sync: false`)* URL do Cobrança_API | Cobrança registrada no banco (C6/Sicoob/Inter) |
| `BOLETO_API_HEALTH_PATH` | *(definir no painel — `sync: false`; vazio = URL base)* | GET do warm-up do modo registrado |
| `BOUNCE_EMAIL_ADDRESS` | `bounces@msbrasil.inf.br` | Return-Path dos e-mails enviados |
| `BOUNCE_IMAP_HOST` | `imap.zoho.com` | Servidor IMAP para bounce monitoring |
| `BOUNCE_IMAP_PORT` | `993` | Porta IMAP SSL |
| `BOUNCE_IMAP_USER` | `bounces@msbrasil.inf.br` | Usuário IMAP |
| `BOUNCE_IMAP_FOLDER` | `INBOX` | Pasta monitorada |
| `TWILIO_STATUS_CALLBACK_URL` | `https://...onrender.com/notificacoes/webhook/twilio/` | Callback Twilio para status SMS/WhatsApp |

### Definir manualmente no Render (secrets)

| Variável | Onde obter | Descrição |
|----------|-----------|-----------|
| `EMAIL_HOST_PASSWORD` | Painel Zoho Mail | Senha SMTP Zoho |
| `BOUNCE_IMAP_PASSWORD` | Painel Zoho Mail | Senha IMAP da caixa de bounces |
| `TWILIO_ACCOUNT_SID` | Console Twilio | Account SID |
| `TWILIO_AUTH_TOKEN` | Console Twilio | Auth Token |

---

## 10. Troubleshooting

### Serviço não responde (timeout)

O Render Free Tier pode demorar até **30 segundos** para "acordar" após
hibernação. Se o keep-alive estiver configurado corretamente (Job 1 e 2),
isso não deveria acontecer no horário de uso.

**Verificar:**
1. Job 1 (keep-alive) está ativo e executando a cada 10 min?
2. Acessar manualmente: `https://gestao-contrato-web-mt6j.onrender.com/health/`

### HTTP 401 — Token inválido

```bash
# Verificar se o token está correto
curl -v -X POST \
  https://gestao-contrato-web-mt6j.onrender.com/api/tasks/status/ \
  -H "X-Task-Token: SEU_TOKEN"
```

Se retornar 401, copie o `TASK_TOKEN` novamente do painel do Render
(pode ter sido re-gerado num redeploy).

### HTTP 429 — Rate limit

Os endpoints de tarefa aceitam **30 requisições por minuto** por IP.
O cron-job.org usa IPs fixos — se múltiplos jobs executarem ao mesmo tempo,
pode atingir o limite.

**Solução:** Distribuir os horários dos jobs (ex: run-all às 08:00, relatorio-semanal às 07:50).

### Notificações não são enviadas

1. Verificar `TEST_MODE=True` — em modo de teste, e-mails vão para `TEST_RECIPIENT_EMAIL`
2. Verificar se há notificações `PENDENTE` no painel: `/notificacoes/painel/`
3. Executar manualmente: `POST /api/tasks/processar-fila/`
4. Verificar logs do Render: **Dashboard → gestao-contrato-web → Logs**

### Bounces não são detectados

1. Confirmar que `BOUNCE_IMAP_PASSWORD` está definido no Render
2. Confirmar que a caixa `bounces@msbrasil.inf.br` existe no Zoho
3. Testar manualmente via Render Shell (se disponível):
   ```bash
   python manage.py processar_bounces --dry-run
   ```
4. Verificar se o Zoho está enviando NDRs para `bounces@` (Return-Path configurado)

### Job 3 (run-all) retorna 207 parcialmente

Inspecionar a resposta JSON para identificar qual tarefa falhou:

```json
{
  "status": "partial_failure",
  "tasks": [
    {"task": "enviar_notificacoes", "success": false, "errors": ["Twilio: Account not configured"]}
  ]
}
```

Ação: verificar as credenciais Twilio no Render (`TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`).

---

## Resumo — Checklist de Configuração

### Imediato (obrigatório)

- [ ] Criar conta em cron-job.org
- [ ] Copiar `TASK_TOKEN` do painel do Render
- [ ] **Job 1:** Keep-alive app (a cada 10 min, GET `/health/`)
- [ ] **Job 2:** Keep-alive BRCobrança (a cada 10 min, GET `/api/health`)
- [ ] **Job 3:** Run-all diário (08:00 BRT, POST `/api/tasks/run-all/`)

### Complementar (recomendado)

- [ ] **Job 4:** Relatório semanal (segunda 07:30, POST `/api/tasks/relatorio-semanal/`)
- [ ] **Job 5:** Relatório mensal (dia 1 às 06:00, POST `/api/tasks/relatorio-mensal/`)
- [ ] **Job 6:** Notificações dedicado (6h, POST `/api/tasks/processar-notificacoes/`) — opcional
- [ ] **Job 7:** Atualizar índices (segunda 07:00, POST `/api/tasks/atualizar-indices/`)
- [ ] **Job 9:** Limpar sessões (domingo 03:00, POST `/api/tasks/limpar-sessoes/`)
- [ ] Configurar alertas de falha por e-mail no cron-job.org

### Rastreamento de Mensagens (após criar caixa de bounces)

- [ ] Criar caixa `bounces@msbrasil.inf.br` no Zoho Mail
- [ ] Habilitar IMAP na caixa (Zoho → Settings → Mail Accounts → IMAP Access)
- [ ] Definir `BOUNCE_IMAP_PASSWORD` no Render
- [ ] **Job 8:** Processar bounces (a cada 30 min, POST `/api/tasks/processar-bounces/`)

### Twilio Delivery Callbacks (SMS/WhatsApp)

- [ ] Confirmar que `TWILIO_STATUS_CALLBACK_URL` está definido no Render
- [ ] No Console Twilio → Messaging → Settings → definir Status Callback URL
- [ ] Verificar recebimento de callbacks no painel: `/notificacoes/painel/`

### Configuração DNS Zoho (domínio msbrasil.inf.br)

| Tipo | Host | Prioridade | Valor |
|------|------|------------|-------|
| MX | @ | 10 | mx.zoho.com |
| MX | @ | 20 | mx2.zoho.com |
| MX | @ | 50 | mx3.zoho.com |
| TXT | @ | — | `v=spf1 include:zohomail.com ~all` |

**Servidores de recebimento (IMAP/POP):**

| Protocolo | Servidor | Porta | SSL |
|-----------|----------|-------|-----|
| IMAP | imap.zoho.com | 993 | Sim |
| POP | pop.zoho.com | 995 | Sim |
| SMTP | smtp.zoho.com | 465 (SSL) ou 587 (TLS) | Sim |
