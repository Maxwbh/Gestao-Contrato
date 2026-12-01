# Histórico de versões

Formato baseado em [Keep a Changelog](https://keepachangelog.com/pt-BR/1.1.0/).
A versão `MAJOR.MINOR` vem do arquivo [`VERSION`](VERSION); o `PATCH` é calculado
pelos commits que alteram código-fonte (ver [CONTRIBUTING](CONTRIBUTING.md)).

## [3.2.1] — 2026-12-01

Link de pagamento, revisão das HUs, identidade visual M&S do Brasil, licença MIT
e tabela de bancos sincronizada com o motor (PRs #313 a #318).

### Adicionado
- **Link de pagamento** (checkout da Cobrança-API V2.2): cartão em parcelas e Pix
  no mesmo link, com juros por conta da imobiliária ou do pagador, limite de
  parcelas e valor mínimo por parcela configuráveis por conta bancária.
- **Meios de pagamento por conta bancária** (Boleto, Pix, Cartão), conforme o
  par banco × provedor; provedor Banco Inter na cobrança registrada.
- **Identidade visual M&S do Brasil** (kit de marca v0.7) na interface, no
  portal do comprador, no modo escuro e na documentação.

### Corrigido
- Isolamento de acesso: comprador do portal restrito ao portal; usuário interno
  restrito às imobiliárias a que tem acesso, inclusive em relatórios.
- Pagamentos (duplicidade, data futura, quitação automática), reajuste
  (desconto em dobro, ordem dos ciclos), 2ª via e remessa CNAB (nosso número),
  percentual 0% em rescisão/cessão e campos do portal que não apareciam.
- Contraste WCAG AA nas telas revisadas; breadcrumb; mapa de imóveis.
- Tabela de bancos sincronizada com o motor offline: layouts de remessa e de
  retorno e carteiras aceitos por banco, validados no cadastro da conta.
- Migrações das novas opções de método de cobrança e de provedor, com teste que
  falha quando um modelo muda sem migração.

### Alterado
- Licença do código: **[MIT](LICENSE)**. O nome e a marca M&S do Brasil não entram
  na licença ([guia de marca](docs/brand/README.md)).

Detalhes: [docs/analise/REVISAO_HUS_E2E.md](docs/analise/REVISAO_HUS_E2E.md).

## [3.2] — 2026-07-29

Cobrança registrada multi-método, modernização da plataforma e do pipeline de CI.

- **Cobrança registrada multi-método (BAPI-01..41)** — épico Boleto-API concluído:
  credenciais bancárias **cifradas** (Fernet) por provedor, onboarding stateless
  (`bapi_` Bearer), emissão de **Boleto, BoletoPix, Pix avulso (2ª via/quitação),
  Pix Automático (débito recorrente)** e **carnê registrado** via gateway; máquina
  de estados da cobrança, webhook HMAC idempotente, polling Sicoob, fila CIP e
  retentativa de Pix Automático agendados no Celery beat.
- **Painel de Conciliação Boleto-API** — % conciliado, distribuição por status,
  recebido por origem (webhook / polling Sicoob / conciliação Pix / baixa manual) e
  recorrências, com escopo multi-tenant; **conciliação financeira** cruzando os
  recebíveis do banco (`GET /conciliacao`) com as parcelas liquidadas.
- **Fail-closed nos webhooks** — em produção, webhooks de baixa
  (`EVENT_WEBHOOK_SECRET`, `PIX_WEBHOOK_TOKEN`) e API de BI respondem 503 quando a
  chave não está configurada; chaves de IA são lidas só do ambiente.
- **Python 3.12 + Django 6.0** — atualização do runtime (de Python 3.11 / Django 4.2
  LTS) e do driver de banco **psycopg 3** (de psycopg2).
- **Dependências de segurança** — gunicorn 23, Pillow 11, requests 2.34; celery 5.6,
  redis 8, django-celery-beat 2.9, crispy-forms 2.6, drf-spectacular 0.30, reportlab 5.
- **CI por módulo alterado** — o pipeline roda só os testes unitários dos módulos
  afetados, em paralelo; mudança apenas em documentação/infra não executa testes.
- **Versão automática** — `MAJOR.MINOR.PATCH` (com commit e data) gravado em
  build-time (`.build_info`), exibido corretamente em produção mesmo sem `git`.

## [3.1] — 2026-07-04

- **Cobrança registrada via Boleto-API** — integração com gateway **C6 Bank /
  Sicoob** (OAuth + mTLS), conciliação por evento push (webhook) em vez de CNAB.
  Provedor por conta (`ContaBancaria.provider`) mantém o fluxo CNAB como padrão.
- **Hub "Cobrança do Mês" (HU-25)** — assistente guiado: gerar boletos → gerar
  remessa → receber retorno, com filtros compartilhados.
- **Conciliação & Saúde da Cobrança (HU-26)** — % conciliado (por valor), recebido
  por origem (CNAB/Pix/OFX/manual), aging clicável e reinclusão de rejeitados.
- **Índices econômicos** — número-índice e acumulados visíveis, cálculo exato de
  variação, backfill de valores imprecisos e importação BCB resiliente a timeout.
- **Usabilidade dos fluxos de cobrança** — feedback consistente, avisos de boletos
  que conciliam por webhook, navegação encadeada e travas contra duplo envio.

Versões anteriores: ver o histórico do repositório e o [ROADMAP](ROADMAP.md).
