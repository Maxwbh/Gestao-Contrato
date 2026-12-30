# Deploy no Render (Plano Gratuito)

Guia completo para deploy do Sistema de Gestão de Contratos no Render Free Tier.

**Desenvolvedor:** Maxwell da Silva Oliveira
**Email:** maxwbh@gmail.com
**Empresa:** M&S do Brasil LTDA

---

## 📋 Limitações do Plano Gratuito

O plano gratuito do Render tem as seguintes limitações:

- ✅ **Web Service**: Disponível (com sleep após inatividade)
- ✅ **PostgreSQL**: Disponível (até 1GB)
- ✅ **Redis**: Disponível (até 25MB)
- ❌ **Background Workers**: NÃO disponível (Celery)
- ❌ **Cron Jobs**: NÃO disponível

### Funcionalidades Afetadas

Sem Background Workers, as seguintes funcionalidades automáticas não funcionarão:
- ❌ Reajuste automático de parcelas (IPCA/IGPM/SELIC)
- ❌ Envio automático de notificações

### Soluções Alternativas

As tarefas podem ser executadas **manualmente** de 3 formas:

#### 1. Via Django Admin (Mais Fácil)
- Acesse `/admin/financeiro/reajuste/`
- Crie e aplique reajustes manualmente
- Acesse `/admin/notificacoes/notificacao/`
- Crie e envie notificações manualmente

#### 2. Via Render Shell
```bash
# Conecte ao shell do serviço no Render Dashboard
python manage.py processar_reajustes
python manage.py enviar_notificacoes
python manage.py processar_notificacoes_pendentes
```

#### 3. Via API REST (Futuro)
- Crie endpoints para executar as tarefas
- Use um serviço externo de cron (cron-job.org, UptimeRobot, etc.)

---

## 🚀 Passo a Passo do Deploy

### 1. Preparar Repositório

Certifique-se de que o código está no GitHub:
```bash
git push origin master
```

### 2. Criar Conta no Render

1. Acesse: https://render.com
2. Crie uma conta (pode usar GitHub)
3. Conecte seu repositório GitHub

### 3. Deploy via Blueprint

1. No Dashboard do Render, clique em **"New +"**
2. Selecione **"Blueprint"**
3. Conecte o repositório: `Maxwbh/Gestao-Contrato`
4. Selecione o branch: `master`
5. Nome do Blueprint: `Gestao-Contrato`
6. Clique em **"Apply"**

O Render criará automaticamente:
- ✅ PostgreSQL Database (`gestao-contrato-db`)
- ✅ Redis Instance (`gestao-contrato-redis`)
- ✅ Web Service (`gestao-contrato-web`)
- ✅ Evolution API de testes (`evolution-api-test`)

O Blueprint **não cria** o motor de boletos: o Cobrança_API é publicado no
Render a partir do próprio repositório (ver
[Motor de boletos](#-motor-de-boletos-cobrança_api-no-render-free)). O antigo
serviço Ruby `brcobranca-api` saiu do `render.yaml`; se ele ainda existir na
conta, apague-o à mão no painel (o Render não remove serviços tirados do
Blueprint). O `Dockerfile.brcobranca` continua no repositório só para o
desenvolvimento local (`docker-compose.yml`).

### 4. Configurar Variáveis de Ambiente

No painel do **Web Service** (`gestao-contrato-web`), configure as seguintes variáveis:

#### Variáveis Obrigatórias

```env
ALLOWED_HOSTS=seu-app.onrender.com
```

**⚠️ IMPORTANTE:** Substitua `seu-app` pelo nome real do seu serviço no Render.

#### Variáveis Opcionais (mas recomendadas)

##### E-mail no Render Free: Brevo (API HTTPS)

O plano gratuito do Render bloqueia as conexões de saída nas portas de SMTP
**25, 465 e 587** ([documentação do Render](https://render.com/docs/outbound-connections)).
Com SMTP (Zoho, Gmail), nenhum e-mail sai: confirmação de conta do portal,
"esqueci minha senha", código de vínculo e avisos de boleto. Por isso o
sistema envia pela **API HTTPS do Brevo** (porta 443), grátis até
300 e-mails por dia.

```env
EMAIL_BACKEND=notificacoes.email_brevo.BrevoEmailBackend
BREVO_API_KEY=xkeysib-...          # só no painel do Render (sync: false)
DEFAULT_FROM_EMAIL=cobranca@seudominio.com.br
```

**Passos no Brevo:**
1. Crie a conta grátis em https://www.brevo.com.
2. Na área de remetentes e domínios do Brevo, autentique o domínio do
   remetente (registros SPF, DKIM e DMARC no DNS).
3. Cadastre o remetente usado em `DEFAULT_FROM_EMAIL`.
4. Na área de chaves de API do Brevo, gere uma chave e grave em
   `BREVO_API_KEY` no painel do Render.
5. Depois do deploy, confira em **Admin → Parâmetros do Sistema** se
   `EMAIL_BACKEND` ficou `notificacoes.email_brevo.BrevoEmailBackend`. O
   `sync_params_from_env` não sobrescreve um valor alterado à mão no Admin.

`BREVO_API_KEY` vem só do ambiente: não é gravada no banco nem exibida no Admin.

**Limitações do Brevo:** a API não aceita os cabeçalhos `Message-ID` e
`Return-Path`, então os bounces aparecem no painel do Brevo
(logs de e-mail transacional), e não na caixa `BOUNCE_EMAIL_ADDRESS`. Com versão
HTML, o e-mail vai só em HTML.

##### E-mail por SMTP (plano pago do Render)

Em plano pago, as portas 465 e 587 ficam liberadas e o SMTP volta a funcionar:

```env
EMAIL_BACKEND=django.core.mail.backends.smtp.EmailBackend
EMAIL_HOST=smtp.zoho.com
EMAIL_PORT=465
EMAIL_USE_SSL=True
EMAIL_USE_TLS=False
EMAIL_HOST_USER=seu-email@seudominio.com.br
EMAIL_HOST_PASSWORD=sua-senha-de-app
DEFAULT_FROM_EMAIL=seu-email@seudominio.com.br
```

##### Twilio (SMS e WhatsApp)
```env
TWILIO_ACCOUNT_SID=ACxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx
TWILIO_AUTH_TOKEN=seu-token-aqui
TWILIO_PHONE_NUMBER=+5511999999999
TWILIO_WHATSAPP_NUMBER=whatsapp:+5511999999999
```

**Como obter credenciais Twilio:**
1. Crie uma conta: https://www.twilio.com/try-twilio
2. Obtenha Account SID e Auth Token no Console
3. Compre ou configure um número de telefone

**Alternativas mais baratas:**
- Zenvia: https://www.zenvia.com (SMS/WhatsApp)
- TotalVoice: https://www.totalvoice.com.br (SMS)
- SMS Dev: https://smsdev.com.br (SMS barato)

##### Notificações
```env
NOTIFICACAO_DIAS_ANTECEDENCIA=5
```

### 5. Aguardar Deploy

O deploy pode levar de 5 a 10 minutos. Você pode acompanhar os logs em tempo real.

### 6. Acessar o Sistema

Após o deploy bem-sucedido:

```
URL: https://seu-app.onrender.com
Admin: https://seu-app.onrender.com/admin/
```

**Credenciais padrão:**
- Usuário: `admin`
- Senha: `admin123`

**⚠️ IMPORTANTE:** Altere a senha imediatamente após o primeiro login!

---

## 🔧 Configuração Pós-Deploy

### 1. Alterar Senha do Admin

```bash
# Via Render Shell
python manage.py changepassword admin
```

### 2. Criar Usuários Adicionais

```bash
# Via Render Shell
python manage.py createsuperuser
```

### 3. Configurar Notificações

1. Acesse `/admin/notificacoes/templatenotificacao/`
2. Crie templates para:
   - E-mail de vencimento
   - SMS de vencimento
   - WhatsApp de vencimento

**Exemplo de template de e-mail:**
```
Assunto: Parcela {numero_parcela}/{total_parcelas} a vencer

Olá {comprador},

Lembramos que a parcela {numero_parcela}/{total_parcelas} do contrato {contrato} vence em {vencimento}.

Valor: {valor}
Imóvel: {imovel}

Atenciosamente,
Equipe de Gestão de Contratos
```

### 4. Testar Notificações

1. Cadastre um comprador de teste
2. Crie um contrato com vencimento próximo
3. Execute via Shell:
```bash
python manage.py enviar_notificacoes
python manage.py processar_notificacoes_pendentes
```

---

## 📅 Executar Tarefas Manualmente

Como o plano gratuito não suporta workers, você deve executar as tarefas periodicamente.

### Via Render Shell

1. No Dashboard do Render, acesse seu Web Service
2. Clique em **"Shell"** no menu lateral
3. Execute os comandos:

```bash
# Processar reajustes (executar mensalmente)
python manage.py processar_reajustes

# Criar notificações de vencimento (executar semanalmente)
python manage.py enviar_notificacoes

# Processar e enviar notificações pendentes (executar diariamente)
python manage.py processar_notificacoes_pendentes
```

### Agendar com Serviço Externo (Opcional)

Use um serviço de cron externo para chamar endpoints do seu sistema:

**Serviços gratuitos:**
- https://cron-job.org (recomendado)
- https://uptimerobot.com
- https://easycron.com

**Passos:**
1. Crie endpoints públicos para executar as tarefas
2. Configure o cron para chamar os endpoints periodicamente

---

## 🔒 Segurança

### Configurações Recomendadas

1. **Alterar senha do admin** imediatamente
2. **Desabilitar DEBUG** em produção (já configurado)
3. **Usar HTTPS** (automático no Render)
4. **Não compartilhar credenciais** de e-mail e Twilio

### Backup

O PostgreSQL no Render Free Tier **não tem backup automático**. Para produção, considere:

1. **Upgrade para plano pago** (backup incluído)
2. **Backup manual** via `pg_dump`
3. **Exportar dados** periodicamente via Django Admin

---

## ⏰ Hibernação e Keep-Alive (estratégia das 750h/mês)

O Free Tier hiberna serviços após **15 min** sem requisições e o limite de
**750h/mês é compartilhado** entre todos os serviços gratuitos da conta —
manter 3 serviços acordados 24/7 esgota o limite em ~10 dias (o Render
**suspende tudo** até o próximo ciclo).

Estratégia adotada (aplicada por Configurações → Agendamento ou `python manage.py agendar_jobs --aplicar`):

| Serviço | Keep-alive | Como acorda |
|---------|-----------|-------------|
| `gestao-contrato-web` | Seg–Sex 08h–18h, a cada 14 min (`GET /health/`) | Cron externo (cron-job.org) |
| Cobrança_API (motor de boletos) | **Nenhum** — dorme quando ocioso | **Warm-up do portal** (ver abaixo) e espera automática do cold start na geração (até `BRCOBRANCA_COLD_START_WAIT`, padrão 120 s nas telas internas; no portal, até 60 s). A 1ª geração depois do sono leva ~50–60 s; as seguintes são imediatas |
| `evolution-api-test` | Nenhum | Reconecta via sessão salva no Supabase |

Consumo estimado: ~225h/mês — folga de ~525h. Ver detalhes dos jobs em
[CRONJOB.md](CRONJOB.md).

---

## 🧾 Motor de boletos: Cobrança_API no Render Free

O motor de boletos é o **Cobrança_API** ([github.com/Maxwbh/cobranca-api](https://github.com/Maxwbh/cobranca-api)),
também no plano gratuito do Render. Ele substitui o antigo serviço Ruby
`brcobranca-api` (BRCobrança) e atende os dois modos de cobrança:

| Modo | Contas (`provider`) | Caminho no código | Variável |
|------|---------------------|-------------------|----------|
| **Offline** (motor pyCobrança: boleto e CNAB) | `pycobranca` (e o legado `brcobranca`) | `BoletoService` | `BRCOBRANCA_URL` = URL do Cobrança_API (rotas `/api/health`, `/api/boleto`, `/api/boleto/multi`, `/api/remessa`, `/api/retorno`) |
| **Registrado no banco** | `c6`, `sicoob`, `inter` | `Parcela._gerar_via_boleto_api` → `BoletoApiClient` | `BOLETO_API_URL` = URL do Cobrança_API (rotas `/cobranca`, `/credenciais`, `/carne`…) |

Quando o mesmo serviço atende os dois modos, as duas variáveis recebem a
mesma URL (por exemplo `https://cobranca-api-xxxx.onrender.com`). O nome
`BRCOBRANCA_URL` ficou por compatibilidade: hoje aponta para o motor offline
do Cobrança_API, não para o BRCobrança em Ruby.

Variáveis do serviço web (`gestao-contrato-web`) — no `render.yaml` as três são
`sync: false`, ou seja, definidas no painel do Render (Environment) com a URL
do Cobrança_API:

```env
BRCOBRANCA_URL=https://cobranca-api-xxxx.onrender.com
BOLETO_API_URL=https://cobranca-api-xxxx.onrender.com
# Caminho do GET usado para acordar o modo registrado; vazio = a URL base
BOLETO_API_HEALTH_PATH=
```

### Warm-up antes do clique

O serviço gratuito dorme depois de ~15 min sem tráfego e leva até ~1 min para
acordar. Para o comprador não esperar esse tempo no clique:

- ao abrir o **painel** ou **Meus boletos** do portal com algo a pagar (ou com
  o botão "Gerar boleto"), o Django dispara, em segundo plano, um `GET` para o
  motor das contas das parcelas da tela: offline → `BRCOBRANCA_URL/api/health`;
  registrado → `BOLETO_API_URL` + `BOLETO_API_HEALTH_PATH`;
- o robô do WhatsApp faz o mesmo ao listar as parcelas para a 2ª via;
- o link público do boleto (`/b/<token>/`) faz o mesmo quando o boleto é
  registrado no banco e o PDF ainda precisa ser consultado no Cobrança_API;
- thread daemon, timeout curto (`COBRANCA_API_AQUECIMENTO_TIMEOUT`, 10 s), sem
  nova tentativa; no máximo **um disparo por host a cada 4 min**
  (`COBRANCA_API_AQUECIMENTO_JANELA`, 240 s), contado no cache compartilhado
  (chave `warmup:<host>`). Nunca bloqueia nem derruba a página;
- desligar: `COBRANCA_API_AQUECIMENTO=False`.

O warm-up não é keep-alive: só acorda o motor quando há alguém prestes a
precisar dele, então não consome as 750 h/mês à toa.

### Tempos do portal (gunicorn `--timeout 120`)

| Caminho | Tempos | Pior caso |
|---------|--------|-----------|
| 2ª via offline (`BoletoService`) | 1ª chamada 20 s + espera do serviço acordar 60 s + 2ª chamada 20 s | **100 s** |
| "Gerar boleto" offline de parcela vencida | emissão (100 s) + PDF com o valor de hoje (1 chamada de até 10 s, limitada ao que resta de 110 s) | **110 s** |
| Registrado (`BoletoApiClient`) | 45 s por chamada, 2 tentativas, 2 s entre elas, **teto de 100 s** somando todas as chamadas da requisição (credencial, emissão, consulta do PDF) | **100 s** |

O cold start de ~50–60 s cabe nos dois caminhos (offline: 20 + 60 = 80 s de
cobertura; registrado: 100 s). As telas internas e as tarefas continuam com
os tempos do settings (`BRCOBRANCA_*`, `BOLETO_API_*`).

### 2ª via do boleto registrado (D40)

Para contas com cobrança registrada (C6, Sicoob, Inter) **não há 2ª via
local**: portal, tela da imobiliária, WhatsApp e link público do boleto
(`/b/<token>/`) entregam o PDF e a linha digitável do título registrado (o banco cobra a multa e os juros registrados
no pagamento) e mostram o valor atualizado (D32) só como informação. O PDF vem
do que foi gravado na emissão ou, na falta dele, da consulta `GET
/cobranca/{id}` (gravado em seguida na parcela). As contas offline continuam
com a 2ª via com o valor de hoje. Ver a [HU-08](../analise/historias-usuario/HU-08.md).

---

## 🗄️ Cache no Redis (Key Value do Render)

Com `REDIS_URL` (injetado no serviço web pelo `render.yaml`, a partir do Key
Value `gestao-contrato-redis`), o cache do Django passa a ser o Redis,
compartilhado pelos 2 workers do gunicorn. Isso vale para os limites de
tentativas do portal (login, cadastro, comprovantes), a trava "uma 2ª via por
parcela de cada vez" e o throttle do warm-up. Sem `REDIS_URL` (e nos testes),
o cache é a memória de cada processo (LocMem).

| Variável | Padrão | Uso |
|----------|--------|-----|
| `REDIS_URL` | — | Liga o cache no Redis |
| `CACHE_KEY_PREFIX` | `gc` | Prefixo das chaves (o Evolution usa `evolution` no mesmo Redis) |
| `CACHE_REDIS_CONNECT_TIMEOUT` | `1.0` | Segundos para conectar |
| `CACHE_REDIS_SOCKET_TIMEOUT` | `1.0` | Segundos para cada leitura/escrita |

**Queda do Redis não derruba o site.** O backend (`core.cache.RedisCacheTolerante`,
o `RedisCache` do Django com uma camada a mais) trata a falha como cache vazio,
sem novas tentativas: leituras devolvem vazio, escritas são ignoradas e
`add` deixa passar. Os limites de tentativas e a trava da 2ª via ficam
liberados (falha aberta) até o Redis voltar, com aviso no log (no máximo um por
minuto por processo). O login do portal continua funcionando.

---

## 💰 Upgrade para Plano Pago

Para ter todas as funcionalidades automáticas, considere upgrade:

### Render Plans

- **Starter ($7/mês)**:
  - Inclui 1 Background Worker
  - Permite Celery Worker + Beat
  - Sem sleep após inatividade

- **Standard ($25/mês)**:
  - Múltiplos workers
  - Backup automático do PostgreSQL
  - Suporte prioritário

### Após Upgrade

1. Acesse o repositório no GitHub
2. Edite `.github/workflows/render-paid.yaml` (criar)
3. Adicione os workers de volta ao `render.yaml`
4. Faça novo deploy

---

## 🐛 Troubleshooting

### Erro: "Application failed to start"

**Solução:**
1. Verifique os logs no Render Dashboard
2. Certifique-se de que `ALLOWED_HOSTS` está configurado corretamente
3. Verifique se o `build.sh` tem permissão de execução

### Erro: "Static files not found"

**Solução:**
```bash
# Via Render Shell
python manage.py collectstatic --no-input
```

### Erro: "Database connection failed"

**Solução:**
1. Verifique se `DATABASE_URL` está configurado
2. Certifique-se de que o PostgreSQL foi criado corretamente
3. Execute as migrations: `python manage.py migrate`

### Redis connection failed

**Solução:**
1. Verifique se `REDIS_URL` está configurado
2. O Redis é usado como cache compartilhado; fora do ar, o site segue
   funcionando sem cache (limites do portal liberados) e o log mostra
   "Cache Redis indisponível". Ver [Cache no Redis](#️-cache-no-redis-key-value-do-render)

---

## 📞 Suporte

**Desenvolvedor:** Maxwell da Silva Oliveira
**Email:** maxwbh@gmail.com
**LinkedIn:** [linkedin.com/in/maxwbh](https://www.linkedin.com/in/maxwbh/)
**GitHub:** [github.com/Maxwbh](https://github.com/Maxwbh/)

**Empresa:** M&S do Brasil LTDA
**Site:** [msbrasil.inf.br](https://msbrasil.inf.br)

---

## 📄 Links Úteis

- Documentação Render: https://render.com/docs
- Django Documentation: https://docs.djangoproject.com
- Twilio Documentation: https://www.twilio.com/docs
- API Banco Central: https://dadosabertos.bcb.gov.br

---

**Desenvolvido com ❤️ por Maxwell da Silva Oliveira**
