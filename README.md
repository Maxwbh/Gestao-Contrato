<p align="center">
  <img src="docs/assets/readme/hero-gestao-contratos.svg" alt="Gestão de Contratos, da M&S do Brasil: plataforma de gestão financeira e contratual imobiliária. Do contrato à baixa, num só lugar." width="100%">
</p>

<h1 align="center">Gestão de Contratos</h1>

<p align="center">
  <strong>Gestão de vendas parceladas de imóveis e lotes</strong><br>
  Contratos, reajustes, cobrança bancária e portal do comprador · M&S do Brasil
</p>

<p align="center">
  <a href="https://github.com/Maxwbh/Gestao-Contrato/actions/workflows/ci.yml"><img src="https://github.com/Maxwbh/Gestao-Contrato/actions/workflows/ci.yml/badge.svg?branch=master" alt="CI da branch master" title="Estado do CI na branch master"></a>
  <img src="https://img.shields.io/badge/vers%C3%A3o-3.2-1D4ED8" alt="Versão 3.2">
  <img src="https://img.shields.io/badge/Python%203.12%20%C2%B7%20Django%206.0-0D1B4B?logo=django&logoColor=white" alt="Python 3.12 e Django 6.0">
  <a href="LICENSE"><img src="https://img.shields.io/badge/licen%C3%A7a-MIT-5F6C88" alt="Licença MIT"></a>
</p>

<p align="center">
  <a href="mailto:contato@msbrasil.inf.br?subject=Gest%C3%A3o%20de%20Contratos%20-%20Apresenta%C3%A7%C3%A3o"><strong>Solicitar apresentação</strong></a> ·
  <a href="#como-cada-equipe-usa-o-sistema">Por perfil</a> ·
  <a href="#funcionalidades">Funcionalidades</a> ·
  <a href="#telas">Telas</a> ·
  <a href="#arquitetura-e-integrações">Arquitetura</a> ·
  <a href="#instalação-rápida">Instalação</a> ·
  <a href="#documentação">Documentação</a> ·
  <a href="#licença-e-contato">Licença</a>
</p>

---

## Sobre o produto

**Quais parcelas já podem ser cobradas? Quais aguardam reajuste? O que o banco já confirmou?**

O Gestão de Contratos ajuda a equipe financeira a responder a essas perguntas sem cruzar planilhas de contratos, boletos e recebimentos. Cada parcela fica vinculada ao contrato do imóvel, com o histórico de reajustes e pagamentos disponível para consulta.

[![Cobrança do Mês com seleção de imobiliária e competência, indicadores e etapas de geração, remessa, retorno e conciliação](docs/screenshots/hub-cobranca.png)](docs/screenshots/hub-cobranca.png)

*Cobrança do Mês · Tela da versão 3.2 com dados fictícios. Selecione a imagem para ampliar.*

## Como cada equipe usa o sistema

| Quem usa | O que consegue fazer |
|---|---|
| **[Loteadora ou imobiliária](docs/manual_imobiliaria.md)** | Localizar o imóvel no mapa, simular o parcelamento em Price ou SAC e conferir a entrada e os reforços antes de salvar o contrato. |
| **[Escritório contábil](docs/manual_contador.md)** | Administrar várias imobiliárias, selecionar a carteira do mês e conferir o que foi recebido e o que ficou pendente por banco. |
| **[Gestor](docs/screenshots/painel-conciliacao.png)** | Acompanhar valores em aberto, consultar faixas de atraso e identificar cobranças rejeitadas que exigem ação da equipe. |
| **[Comprador](docs/manual_comprador.md)** | Consultar parcelas mensais e intermediárias pelo celular, obter a segunda via e enviar um comprovante pelo portal. |

## Diferenciais

### Do reajuste ao recebimento

Imagine um lote vendido em 120 parcelas, com reforços anuais e correção pelo IPCA. Quando chega o mês do reajuste, a equipe precisa saber qual valor cobrar e se o banco recebeu o pagamento.

1. **Confira o contrato.** Consulte o cronograma, os reforços e o histórico dos ciclos anteriores. O sistema importa índices como IPCA, IGP-M e INCC de fontes oficiais.
2. **Resolva os reajustes pendentes.** O bloqueio de emissão sinaliza as parcelas que precisam de atualização antes da cobrança.
3. **Escolha o fluxo da conta bancária.** Para contas com CNAB, gere a remessa e importe o retorno do banco. Nas contas integradas por API, acompanhe o registro e as confirmações on-line.
4. **Confira os recebimentos.** Consulte as baixas por origem no painel de conciliação e abra as rejeições para investigar o motivo.

### Autoatendimento pelo celular

Quando o comprador pede uma segunda via, ele pode consultar o valor atualizado no [portal do comprador](docs/screenshots/portal-comprador.png) ou solicitar o boleto pelo WhatsApp. Para um boleto já registrado, o sistema recupera o título bancário. Boletos cancelados, baixados ou protestados ficam fora das opções de pagamento.

### Integração bancária por conta

A cobrança registrada tem integração com **C6, Sicoob e Banco Inter**. A disponibilidade de boleto, Pix, BoletoPix, Pix Automático e link de pagamento varia conforme o banco, o provedor e os serviços configurados. Consulte os [requisitos de integração](#arquitetura-e-integrações).

**Quer avaliar o sistema para sua carteira?** [Solicite uma apresentação à M&S do Brasil](mailto:contato@msbrasil.inf.br?subject=Gest%C3%A3o%20de%20Contratos%20-%20Apresenta%C3%A7%C3%A3o). Para orientar a conversa, informe os bancos utilizados, o volume aproximado de contratos e a rotina que deseja conhecer.

## Funcionalidades

Explore os módulos da versão 3.2 ou confira as [novidades por versão](CHANGELOG.md).

<details open>
<summary><strong>1. Cadastros e ambiente multi-imobiliária</strong></summary>

- Contabilidades, imobiliárias, imóveis (com mapa de lotes) e compradores PF/PJ; CNPJ alfanumérico 2026.
- Contas bancárias por imobiliária com provedor de cobrança.
- Meios de pagamento por conta bancária (boleto, Pix, cartão), conforme banco e provedor.
- Usuários internos cadastrados só por administradores, com acessos por imobiliária. Ver o [Manual de Usuários](docs/manual_usuarios.md).
</details>

<details>
<summary><strong>2. Contratos imobiliários</strong></summary>

- Assistente de criação em 4 etapas, com projeção das parcelas antes de salvar.
- Prestações intermediárias, juros escalantes por ciclo, minutas versionadas.
- Rescisão (fruição, multas e mora) e cessão de direitos calculadas a partir do contrato.
</details>

<details>
<summary><strong>3. Parcelamento, amortização e reajustes</strong></summary>

- Parcelas Price ou SAC, dia de vencimento e quantidade configuráveis.
- Correção por IPCA, IGP-M, INCC, IGP-DI, INPC, TR, SELIC ou valor fixo; spread, piso e teto por contrato.
- Reajuste por ciclo (padrão de 12 meses), individual ou em lote, com histórico.
</details>

<details>
<summary><strong>4. Cobrança bancária e recebíveis</strong></summary>

- Boleto e carnê em PDF, 2ª via com encargos e link público para o comprador.
- Remessa e retorno CNAB 240/400 por banco, conforme o que o motor de cobrança suporta.
- Cobrança registrada on-line (C6, Sicoob e Banco Inter): boleto, BoletoPix, Pix, Pix Automático e carnê.
- Link de pagamento com cartão em parcelas e Pix.
</details>

<details>
<summary><strong>5. Conciliação financeira</strong></summary>

- Baixa por retorno CNAB, webhook da cobrança registrada, extrato OFX ou registro manual.
- Painel de conciliação: % conciliado, recebido por origem, faixas de atraso e reinclusão de rejeitados.
- Antecipação e quitação com desconto, renegociação de parcelas e quitação automática do contrato.
</details>

<details>
<summary><strong>6. Portal do comprador</strong></summary>

- Acesso por CPF/CNPJ e senha, com confirmação do e-mail, bloqueio após tentativas erradas e sessão que expira por inatividade.
- Contratos, parcelas mensais e intermediárias, boletos, histórico e linha do tempo, com o valor atualizado do dia (principal, multa e juros).
- 2ª via, geração do boleto da parcela ainda sem boleto (vencida ou a vencer em até 30 dias), envio de comprovante e atualização de dados.
- Vínculo de outros cadastros do mesmo comprador (por exemplo, em outra imobiliária) por código de verificação ou validação da imobiliária.
- Instalável no celular (PWA); notificações push quando configuradas (chaves VAPID e worker Celery).
</details>

<details>
<summary><strong>7. Comunicação e notificações</strong></summary>

- E-mail, SMS e WhatsApp com templates e régua de vencimento e de inadimplência.
- Chatbot de WhatsApp para 2ª via e resumo financeiro.
</details>

<details>
<summary><strong>8. Relatórios e inteligência gerencial</strong></summary>

- Dashboards financeiro e da contabilidade, fluxo de caixa e inadimplência.
- Relatórios de prestações a pagar e pagas, posição de contratos e previsão de reajustes (CSV, Excel, PDF).
- API de BI com token para Power BI, Looker ou Metabase.
</details>

<details>
<summary><strong>9. Importação de contratos assistida por IA</strong></summary>

- Upload de PDF ou imagens, extração dos campos com nível de confiança, revisão humana obrigatória antes de criar o contrato.
</details>

<details>
<summary><strong>10. Segurança e auditoria</strong></summary>

- Ver [Segurança e segregação de dados](#segurança-e-segregação-de-dados).
</details>

Histórias de usuário e critérios de aceite: [índice das HUs](docs/analise/historias-usuario/INDICE.md).

## Telas

Capturas da aplicação rodando, com dados fictícios de demonstração. Mostram a
versão 3.2, já com a identidade visual nova.

<table>
  <tr>
    <td valign="top" width="50%"><strong>Dashboard financeiro</strong><br><img src="docs/screenshots/dashboard.png" alt="Dashboard financeiro com contratos ativos, saldo, atraso e recebimentos por período"></td>
    <td valign="top" width="50%"><strong>Contratos</strong><br><img src="docs/screenshots/contratos.png" alt="Lista de contratos com comprador, imóvel, valor e progresso de pagamento"></td>
  </tr>
  <tr>
    <td valign="top" width="50%"><strong>Novo contrato: revisão com parcela calculada</strong><br><img src="docs/screenshots/wizard-contrato.png" alt="Etapa 4 do wizard de contrato com valor total, entrada, financiado, 120 parcelas e parcela Price calculada"></td>
    <td valign="top" width="50%"><strong>Conciliação e saúde da cobrança</strong><br><img src="docs/screenshots/painel-conciliacao.png" alt="Painel de conciliação com percentual conciliado, recebido, pendente, vencido e recebido por origem"></td>
  </tr>
  <tr>
    <td valign="top" width="50%"><strong>Contrato e parcelas</strong><br><img src="docs/screenshots/contrato-detalhe.png" alt="Detalhe do contrato com valores, progresso do pagamento e linha do tempo dos ciclos de reajuste"></td>
    <td valign="top" width="50%"><strong>Cadastro de usuários e acessos</strong><br><img src="docs/screenshots/cadastro-usuario.png" alt="Cadastro de funcionário com perfil e acessos por imobiliária" width="360"></td>
  </tr>
  <tr>
    <td valign="top" width="50%"><strong>Retorno bancário (CNAB)</strong><br><img src="docs/screenshots/retorno-cnab.png" alt="Painel de retorno CNAB com arquivos processados, boletos liquidados e valor pago por banco"></td>
    <td valign="top" width="50%"><strong>Portal do comprador (celular)</strong><br><img src="docs/screenshots/portal-comprador.png" alt="Portal do comprador no celular com parcelas pagas, pendentes e em atraso" width="220"></td>
  </tr>
</table>

## Ciclo de vida do contrato

<picture>
  <source media="(max-width: 600px) and (prefers-color-scheme: dark)" srcset="docs/assets/readme/ciclo-contrato-compacto-escuro.svg">
  <source media="(max-width: 600px)" srcset="docs/assets/readme/ciclo-contrato-compacto-claro.svg">
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/readme/ciclo-contrato-escuro.svg">
  <img src="docs/assets/readme/ciclo-contrato-claro.svg" alt="Ciclo de vida do contrato: cadastro, planejamento das parcelas, reajuste, cobrança, conciliação e acompanhamento; reajuste, cobrança e conciliação se repetem a cada ciclo; renegociação, antecipação, 2ª via, rescisão e cessão a qualquer momento." width="100%">
</picture>

<sub>Ampliar: [tema claro](docs/assets/readme/ciclo-contrato-claro.svg) · [tema escuro](docs/assets/readme/ciclo-contrato-escuro.svg)</sub>

## Arquitetura e integrações

<picture>
  <source media="(max-width: 600px) and (prefers-color-scheme: dark)" srcset="docs/assets/readme/arquitetura-solucao-compacto-escuro.svg">
  <source media="(max-width: 600px)" srcset="docs/assets/readme/arquitetura-solucao-compacto-claro.svg">
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/readme/arquitetura-solucao-escuro.svg">
  <img src="docs/assets/readme/arquitetura-solucao-claro.svg" alt="Arquitetura: usuários acessam a aplicação Django (core, contratos, financeiro, notificacoes, portal_comprador, accounts), que usa PostgreSQL, Celery com Redis (opcional) e cron externo, e integra o motor offline de boleto e CNAB, a Cobrança-API, IBGE e Banco Central, SMTP, Twilio, WhatsApp e IA." width="100%">
</picture>

<sub>Ampliar: [tema claro](docs/assets/readme/arquitetura-solucao-claro.svg) · [tema escuro](docs/assets/readme/arquitetura-solucao-escuro.svg)</sub>

### Fluxo de cobrança

<picture>
  <source media="(max-width: 600px) and (prefers-color-scheme: dark)" srcset="docs/assets/readme/fluxo-cobranca-compacto-escuro.svg">
  <source media="(max-width: 600px)" srcset="docs/assets/readme/fluxo-cobranca-compacto-claro.svg">
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/readme/fluxo-cobranca-escuro.svg">
  <img src="docs/assets/readme/fluxo-cobranca-claro.svg" alt="Fluxo de cobrança: trilho offline (boleto, remessa CNAB, banco, retorno, baixa) e trilho registrado (registro na Cobrança-API, banco, eventos por webhook, polling e fila CIP, máquina de estados, baixa), convergindo no painel de conciliação." width="100%">
</picture>

<sub>Ampliar: [tema claro](docs/assets/readme/fluxo-cobranca-claro.svg) · [tema escuro](docs/assets/readme/fluxo-cobranca-escuro.svg)</sub>

O provedor de cobrança é escolhido **por conta bancária**. Integrações,
variáveis de ambiente e execução agendada estão em
[docs/architecture](docs/architecture/README.md).

> **Rotinas que exigem Celery.** Polling de boletos Sicoob, conciliação Pix, fila
> CIP e Pix Automático rodam no Celery beat. Sem worker e beat (por exemplo, no
> plano gratuito do Render), a cobrança registrada concilia só por webhook. As
> demais rotinas rodam por HTTP com um cron externo
> ([CRONJOB.md](docs/deployment/CRONJOB.md)).
>
> **No plano gratuito do Render** o sistema usa o Redis gratuito como cache
> compartilhado e acorda a Cobrança-API quando o comprador abre o portal ou a
> página do boleto, para a 2ª via não esbarrar no tempo de partida do serviço
> ([RENDER.md](docs/deployment/RENDER.md)).

## Segurança e segregação de dados

- **Isolamento por imobiliária**: cada usuário interno só alcança as imobiliárias a que tem acesso, e o comprador só alcança o portal. O isolamento vale também em relatórios e exportações; a página de detalhe de loteamento ainda não filtra por imobiliária (ver [limitações](#limitações-conhecidas)).
- **Credenciais bancárias cifradas** (Fernet) por conta; nunca devolvidas à interface.
- **Webhooks autenticados** (HMAC-SHA256, token ou apikey), com comparação em tempo constante e recusa quando a chave não está configurada em produção.
- **Pagamentos e baixas em transação**, com deduplicação de eventos da cobrança registrada e de transações OFX (pelo identificador da transação).
- **Portal do comprador protegido**: confirmação do e-mail no cadastro, troca de e-mail só com a senha atual e aviso ao e-mail antigo, bloqueio por CPF após tentativas erradas e limites por IP.
- **Uploads validados** pelo conteúdo do arquivo; usuário criado com senha inicial troca a senha no primeiro acesso.
- Chaves de IA lidas só do ambiente, fora do banco.

Como reportar uma vulnerabilidade: [SECURITY.md](SECURITY.md).

## Tecnologias

| Camada | Tecnologia |
|--------|-----------|
| Aplicação | Python 3.12, Django 6.0, Django REST Framework, Gunicorn |
| Dados | PostgreSQL (psycopg 3); SQLite em desenvolvimento e no CI |
| Assíncrono | Celery 5.6 + Redis (opcional) ou cron externo via HTTP |
| Interface | Materialize CSS, AG Grid, Chart.js, Leaflet, PWA |
| Documentos | ReportLab (PDF), openpyxl (Excel) |
| Cobrança | Motor offline de boleto e CNAB, Cobrança-API |

MySQL e Oracle têm opções de conexão em `settings.py`, mas não são testados nem
suportados oficialmente.

**Motor de cobrança offline.** A conta com provedor *pyCobrança* gera boleto,
carnê, remessa e retorno CNAB num serviço REST próprio, publicado em container
junto com o sistema. Endpoints, build e bancos suportados estão em
[docs/architecture](docs/architecture/README.md#motor-de-cobrança-offline).

## Instalação rápida

Requisitos: Python 3.12, PostgreSQL e, para boletos e CNAB, o motor de cobrança
(Docker).

```bash
git clone https://github.com/Maxwbh/Gestao-Contrato.git
cd Gestao-Contrato
python -m venv venv && source venv/bin/activate   # Windows: venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env                               # ajuste DATABASE_URL, SECRET_KEY…

python manage.py migrate
python manage.py criar_templates_relatorio
python manage.py shell -c "from notificacoes.boleto_notificacao import criar_templates_padrao; criar_templates_padrao()"
python manage.py createsuperuser
python manage.py runserver                         # http://localhost:8000

docker-compose up -d                               # opcional: PostgreSQL, Redis e motor de boleto/CNAB
```

> [!WARNING]
> `python manage.py gerar_dados_teste --limpar` **apaga os dados existentes** e cria
> uma massa de demonstração. Use só em ambiente descartável de desenvolvimento ou
> demonstração, nunca em produção.

Guias completos: [instalação e desenvolvimento](docs/development/SETUP.md) ·
[deploy (Render, Docker, VPS)](docs/deployment/DEPLOY.md) ·
[variáveis de ambiente](docs/deployment/ENV_PARAMETROS.md) ·
[tarefas agendadas](docs/deployment/CRONJOB.md).

## Documentação

| Documento | Para quê |
|-----------|----------|
| [Central de documentação](docs/README.md) | Índice de tudo o que está em `docs/` |
| [Manual do Contador](docs/manual_contador.md) · [da Imobiliária](docs/manual_imobiliaria.md) · [do Comprador](docs/manual_comprador.md) · [de Usuários](docs/manual_usuarios.md) | Uso do sistema por perfil |
| [Histórias de usuário](docs/analise/historias-usuario/INDICE.md) | Requisitos, regras de negócio e rastreabilidade |
| [Arquitetura e integrações](docs/architecture/README.md) | Módulos, dados, integrações e execução agendada |
| [API de cobrança registrada](docs/api/BOLETO_API_HUS.md) | Histórias BAPI da Cobrança-API |
| [SISTEMA.md](SISTEMA.md) · [ROADMAP.md](ROADMAP.md) | O que está implementado · o que está planejado |
| [CHANGELOG.md](CHANGELOG.md) | Histórico de versões |
| [CONTRIBUTING.md](CONTRIBUTING.md) · [SECURITY.md](SECURITY.md) | Fluxo de trabalho · segurança |

## Qualidade, testes e versionamento

- **CI** ([ci.yml](.github/workflows/ci.yml)): a cada PR roda os testes unitários dos módulos alterados, em paralelo e em SQLite, e bloqueia commits e descrições com referências a ferramentas de IA; comentários e revisões de PR também são verificados, com aviso. Mudanças só de documentação não executam testes. O selo do topo mostra o CI da branch `master`, não o de outras branches.
- **Testes**: suíte pytest em `tests/`. Execução completa em PostgreSQL 16, em 19/12/2026, no commit `5a33a4c` (`hml`):

  | Aprovados | Falhas | Ignorados | Erros |
  |---:|---:|---:|---:|
  | 3.814 | 0 | 1 | 0 |

  O teste ignorado exige a API do motor configurada.
- **Cobertura**: **64,0%** na última medição (12/12/2026). A meta de 80% (`fail_under` em `.coveragerc`) não é atingida e não é exigida no CI.
- **Versão**: `MAJOR.MINOR` em [`VERSION`](VERSION); o `PATCH` conta os commits de código-fonte. Novidades por versão no [CHANGELOG](CHANGELOG.md).

```bash
pytest tests/unit/                     # rápido, o mesmo escopo do CI
pytest --cov=. --cov-report=html       # suíte completa com cobertura
```

Detalhes da suíte: [tests/README.md](tests/README.md).

### Limitações conhecidas

Pendências confirmadas no código em 01/12/2026 e registradas em
[REVISAO_HUS_E2E.md](docs/analise/REVISAO_HUS_E2E.md#pendências-não-alteradas--precisam-de-decisão-ou-são-mudanças-maiores):

- **Conciliação OFX**: sem referência ao contrato, pode baixar parcela só pelo valor (tolerância de R$ 0,10).
- **Retorno CNAB**: o nosso número é procurado também por sufixo, o que pode casar títulos diferentes.
- **Nosso número**: o sequencial da conta não é protegido contra geração simultânea.
- **Renegociação**: não grava auditoria nem reemite o boleto já emitido.
- **Índices**: sem o número-índice, o acumulado é calculado com os meses disponíveis, mesmo que falte algum.
- **Hub de cobrança**: a remessa não passa a "processada" depois do retorno.
- **Loteamento**: a página de detalhe não filtra por imobiliária.

## Licença e contato

O código está sob a [licença MIT](LICENSE). O nome e a marca M&S do Brasil não
entram na licença: veja a [minuta dos termos de uso da marca](docs/brand/TERMOS-DE-USO.md).

Componentes de terceiros mantêm as próprias licenças: Materialize, AG Grid
Community, Chart.js, flatpickr e JsBarcode (MIT), Leaflet (BSD-2-Clause),
Font Awesome Free (ícones CC BY 4.0, fontes SIL OFL 1.1, código MIT),
Material Icons (Apache 2.0) e Inter (SIL OFL 1.1), além das dependências Python
listadas em `requirements.txt`.

**M&S do Brasil LTDA** · [msbrasil.inf.br](https://msbrasil.inf.br) · contato@msbrasil.inf.br<br>
Responsável técnico: **Maxwell da Silva Oliveira** · maxwbh@gmail.com

---

<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/brand/svg/ms-assinatura-horizontal-fundo-escuro.svg">
  <img src="docs/brand/svg/ms-assinatura-horizontal-fundo-claro.svg" alt="M&S do Brasil" height="40">
</picture>

<sub>Um projeto **M&S do Brasil** · [msbrasil.inf.br](https://msbrasil.inf.br)</sub>

</div>
