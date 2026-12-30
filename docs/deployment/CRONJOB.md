# Configuração de Tarefas Agendadas — cron-job.org

**Sistema:** Gestão de Contratos — M&S do Brasil LTDA  
**Desenvolvedor:** Maxwell da Silva Oliveira  
**Última atualização:** 2026-12-30

> O Render Free Tier não oferece Background Workers (Celery). Todas as tarefas
> agendadas são executadas via HTTP POST por cron externo.
> Serviço recomendado: **[cron-job.org](https://cron-job.org)** (gratuito, sem limite de jobs).

---

## Índice

1. [Pré-requisitos](#1-pré-requisitos)
2. [Parâmetros](#2-parâmetros)
3. [Lista de jobs](#3-lista-de-jobs)
4. [Validar, aplicar e testar](#4-validar-aplicar-e-testar)
5. [Configuração manual (sem a tela)](#5-configuração-manual-sem-a-tela)
6. *(incorporado às seções 3 a 5)*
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
| TASK_TOKEN, CRONJOB_API_KEY, SITE_URL | Parâmetros do sistema (ver seção 2) |
| BOUNCE_IMAP_PASSWORD | Definido manualmente no Render (para bounce monitoring) |

**URL base do app:**
```
https://gestao-contrato-web-mt6j.onrender.com
```

---

## 2. Parâmetros

Tudo é configurado pelo sistema (Configurações → Agendamento), não no ambiente:

| Parâmetro | Para quê |
|-----------|----------|
| `TASK_TOKEN` | Token das tarefas. O cron-job.org envia no cabeçalho `X-Task-Token` |
| `CRONJOB_API_KEY` | Chave da API do cron-job.org (cron-job.org → Settings → API). Senha / Token, cifrada |
| `SITE_URL` | Endereço público do sistema, com `https://`. É a base das URLs dos jobs |

> ⚠️ Nunca grave a chave do cron-job.org nem o `TASK_TOKEN` em arquivos do
> repositório. Uma chave que já esteve num arquivo deve ser revogada no
> cron-job.org e trocada por uma nova.

---

## 3. Lista de Jobs

Fonte única: `core/agendamento.py` (`JOBS`). Horários em Brasília
(`America/Sao_Paulo`). Os títulos no cron-job.org seguem `gestao J-XX nome`.

| Job | O que faz | Endpoint | Horário | Autenticação |
|-----|-----------|----------|---------|--------------|
| J-01 | Mantém o sistema acordado no horário comercial (plano gratuito dorme após 15 min). | `GET /health/` | Seg/Ter/Qua/Qui/Sex, 08h–18h, a cada 14 min | — |
| J-03 | Parcelas vencidas, reajustes, fila, avisos de vencimento e inadimplência, bloqueio de crédito. | `POST /api/tasks/run-all/` | todo dia, 08:00 | `X-Task-Token` |
| J-04 | Relatório semanal para cada imobiliária. | `POST /api/tasks/relatorio-semanal/` | Seg, 08:30 | `X-Task-Token` |
| J-05 | Relatório mensal consolidado para as contabilidades. | `POST /api/tasks/relatorio-mensal/` | dia 1, 07:30 | `X-Task-Token` |
| J-06 | Lê a caixa de bounces e marca e-mails devolvidos. Liga só com `BOUNCE_IMAP_HOST`, `BOUNCE_IMAP_USER`, `BOUNCE_IMAP_PASSWORD`. | `POST /api/tasks/processar-bounces/` | todo dia, a cada 30 min | `X-Task-Token` |
| J-07 | Apaga sessões expiradas do Django. | `POST /api/tasks/limpar-sessoes/` | Dom, 03:00 | `X-Task-Token` |
| J-08 | Baixa os índices econômicos (IBGE e BCB). | `POST /api/tasks/atualizar-indices/` | Seg, 07:00 | `X-Task-Token` |
| J-09 | Fila de notificações e avisos (sem duplicar os já enviados no dia). | `POST /api/tasks/processar-notificacoes/` | todo dia, 02:00, 08:00, 14:00, 20:00 | `X-Task-Token` |
| J-10 | Encerra atendimentos de WhatsApp parados além do prazo. | `POST /api/tasks/encerrar-atendimentos-whatsapp/` | todo dia, 07h–22h, min 10 | `X-Task-Token` |
| J-11 | Apaga sessões de conversa do robô já expiradas. | `POST /api/tasks/limpar-sessoes-whatsapp/` | todo dia, 03:30 | `X-Task-Token` |

**J-02 (keep-alive do BRCobrança) saiu**: o motor de boletos não usa keep-alive
(warm-up do portal e espera do cold start). Se existir na conta, o "Aplicar"
desliga.

Fora do agendamento: os endpoints que o J-03 já executa (`atualizar-parcelas`,
`processar-reajustes`, `enviar-notificacoes`, `enviar-inadimplentes`,
`processar-fila`, `atualizar-bloqueio-credito`) e o `testar-notificacoes`
(diagnóstico, sob demanda).

> Os jobs fora do horário comercial (J-07, J-09 às 02:00, J-11) encontram o
> sistema dormindo no plano gratuito. O cron-job.org espera até 30 s; a
> primeira chamada pode estourar o tempo e a tarefa roda na execução seguinte.

---

## 4. Validar, Aplicar e Testar

Na tela **Configurações → Agendamento** (só superusuário):

| Botão | O que faz |
|-------|-----------|
| **Validar** | Lê a conta do cron-job.org e compara cada job com a lista: falta, endereço, método, horário, token, ligado/desligado. Não altera nada |
| **Aplicar** | Cria o que falta e corrige o que diverge, inclusive ligar. O J-06 fica desligado enquanto o IMAP de bounces não estiver preenchido. Desliga o J-02 antigo |
| **Testar** | Chama cada endpoint com `X-Task-Verificar: 1`: o sistema confere endereço, método e token **sem executar a tarefa**. Mostra a última execução registrada no cron-job.org |

O mesmo pelo terminal:

```bash
python manage.py agendar_jobs                      # validar
python manage.py agendar_jobs --aplicar --simular  # mostra o que faria
python manage.py agendar_jobs --aplicar
python manage.py agendar_jobs --testar             # todos
python manage.py agendar_jobs --testar J-03 J-06   # só esses
```

A API do cron-job.org tem limite diário de chamadas: o "Validar" usa uma
chamada por job, mais uma.

---

## 5. Configuração Manual (sem a tela)

Para cada job da lista, no cron-job.org → **Create cronjob**:

1. **Title:** `gestao J-XX nome` (ex.: `gestao J-03 tarefas-diarias`) — o
   "Validar" reconhece o job pelo título.
2. **URL:** `SITE_URL` + endpoint da tabela.
3. **Schedule:** o horário da tabela, com **Timezone** `America/Sao_Paulo`.
4. **Advanced → Request method:** o da tabela.
5. **Advanced → Headers:** `X-Task-Token: <TASK_TOKEN>` nos jobs que pedem.
6. **Advanced → Timeout:** 30 s.

Depois, rode o **Validar** para conferir.

---

## 7. Referência de Todos os Endpoints

### Endpoints de Tarefas

Todos requerem header `X-Task-Token` e método `POST`. Com `X-Task-Verificar: 1`, só conferem o token (não executam).

| Endpoint | Descrição | Frequência sugerida |
|----------|-----------|---------------------|
| `/api/tasks/run-all/` | Executa todas as tarefas em sequência | J-03 |
| `/api/tasks/atualizar-parcelas/` | Atualiza status de parcelas vencidas | — (incluso no run-all) |
| `/api/tasks/processar-reajustes/` | Processa reajustes IPCA/IGP-M/SELIC pendentes | — (incluso no run-all) |
| `/api/tasks/enviar-notificacoes/` | Envia notificações de vencimento | — (incluso no run-all) |
| `/api/tasks/enviar-inadimplentes/` | Envia notificações de inadimplência | — (incluso no run-all) |
| `/api/tasks/processar-fila/` | Processa fila PENDENTE de notificações | — (incluso no run-all) |
| `/api/tasks/processar-notificacoes/` | Notificações dedicado (fila + venc. + inad.) | J-09 |
| `/api/tasks/atualizar-indices/` | Baixa índices IBGE + BCB (7 tipos) | J-08 |
| `/api/tasks/relatorio-semanal/` | Relatório semanal por imobiliária | J-04 |
| `/api/tasks/relatorio-mensal/` | Relatório mensal consolidado | J-05 |
| `/api/tasks/processar-bounces/` | Bounce monitoring IMAP | J-06 |
| `/api/tasks/limpar-sessoes/` | Limpa sessões Django expiradas | J-07 |
| `/api/tasks/encerrar-atendimentos-whatsapp/` | Encerra atendimentos parados | J-10 |
| `/api/tasks/limpar-sessoes-whatsapp/` | Apaga sessões do robô expiradas | J-11 |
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
| `401` / `403` | Token ausente ou diferente | Conferir `TASK_TOKEN` em Configurações e rodar **Aplicar** (atualiza o cabeçalho dos jobs) |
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
hibernação. Se o keep-alive estiver configurado corretamente (J-01),
isso não deveria acontecer no horário de uso.

**Verificar:**
1. O J-01 (keep-alive) está ligado? Rode **Validar** em Configurações → Agendamento.
2. Acessar manualmente: `https://gestao-contrato-web-mt6j.onrender.com/health/`

### HTTP 401 — Token inválido

```bash
# Verificar se o token está correto
curl -v -X POST \
  https://gestao-contrato-web-mt6j.onrender.com/api/tasks/status/ \
  -H "X-Task-Token: SEU_TOKEN"
```

Se retornar 401/403, confira o `TASK_TOKEN` em Configurações e rode **Aplicar**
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

### J-03 (run-all) retorna 207 parcialmente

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

- [ ] Conta no cron-job.org e chave da API gerada (Settings → API)
- [ ] `CRONJOB_API_KEY`, `TASK_TOKEN` e `SITE_URL` preenchidos em Configurações
- [ ] Configurações → Agendamento → **Validar**, **Aplicar** e **Testar**
- [ ] Alertas de falha por e-mail ligados em cada job do cron-job.org
- [ ] Bounces: caixa criada, IMAP habilitado, `BOUNCE_IMAP_*` preenchidos e **Aplicar** de novo (liga o J-06)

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
