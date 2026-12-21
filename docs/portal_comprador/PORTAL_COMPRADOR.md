# Portal do Comprador — Documentação Detalhada

**Última atualização:** 21/12/2026
**Para quem:** equipe da imobiliária, suporte e desenvolvimento.
**Para o comprador:** [Guia do Usuário](GUIA_USUARIO.md) · [Perguntas frequentes](FAQ.md)

As telas citadas aqui estão em [`docs/screenshots/portal/`](../screenshots/portal/), com dados fictícios. As decisões de negócio (Dnn) são as registradas no índice de decisões do projeto.

---

## 1. Visão geral

O Portal do Comprador é a área do cliente final. Ela é separada da operação da imobiliária: o comprador só navega em `/portal/` e nos links públicos de boleto (`/b/<token>/`), e a equipe nunca usa as telas do portal.

| Tema | Como funciona |
|---|---|
| **Quem acessa** | O comprador com cadastro (`core.Comprador`) em uma ou mais imobiliárias. A conta (`AcessoComprador`) fica presa ao cadastro e entra com CPF/CNPJ e senha. |
| **O que vê** | Os contratos do cadastro da conta e dos cadastros vinculados e confirmados (D34), de todas as imobiliárias desses cadastros. |
| **Pagamento** | Pix, linha digitável e PDF do boleto. 2ª via com o valor de hoje para a parcela vencida (D32). O boleto registrado no banco continua valendo (D40). A parcela sem boleto pode ter o boleto gerado pelo próprio comprador (D38). Há também o link público de pagamento (D33). |
| **Bloqueios** | Nenhum meio de pagamento é entregue para parcela paga, contrato encerrado ou boleto cancelado, baixado ou protestado (regra única em `financeiro/services/boleto_publico.py::motivo_sem_pagamento`, usada também pelo atendimento por WhatsApp; D41 no link público). |
| **Interface** | Responsiva, com barra inferior no celular. Pode ser instalada como PWA. O service worker guarda só arquivos estáticos. |

---

## 2. Estrutura

```
portal_comprador/
├── models.py         AcessoComprador, LogAcessoComprador, ComprovantePagamentoUpload,
│                     PushSubscriptionPortal, VinculoCadastroPortal
├── views.py          telas e APIs do comprador
├── views_vinculos.py cadastros vinculados (comprador) e gestão dos pedidos (imobiliária)
├── vinculos.py       regras do D34: escopo da conta, código, pedidos, auditoria
├── seguranca.py      links de e-mail (SITE_URL), limites, tokens de confirmação e redefinição
├── sessao.py         destino pós-login (next), expiração por inatividade
├── middleware.py     InatividadeCompradorMiddleware (inatividade + Cache-Control no-store)
├── forms.py          cadastro, login, dados pessoais, senha, comprovante
├── tasks.py          push "vence amanhã" (inativo sem chaves VAPID)
├── urls.py           /portal/...
└── urls_gestao.py    /gestao/vinculos-portal/ (pedidos de vínculo, lado da imobiliária)

templates/portal_comprador/   portal_base.html + uma página por tela + parciais (_pagamento_*.html,
                              _composicao_valor.html, _contato_imobiliaria.html, _rotulo_parcela.html)
static/js/portal-sw.js        service worker (só /static/)
static/portal/offline.html    página sem conexão
```

**Regras e cálculos reaproveitados de `financeiro/services/`:**
- `valor_atualizado.py`: valor de hoje com multa e juros (D32);
- `boleto_publico.py`: situação, bloqueios e link público (D33);
- `boleto_registrado.py`: título registrado (D40);
- `boleto_api_client.py` e `aquecimento_cobranca_api.py`: Cobrança_API.

### 2.1 Modelos

| Modelo | O que guarda |
|---|---|
| `AcessoComprador` | A conta: o cadastro (`comprador`), o usuário Django (`comprador_<documento>`), `ativo`, `email_verificado`, o token de confirmação e o último acesso. `ativo=False` ou `email_verificado=False` deixam a conta sem acesso a nada do portal. |
| `LogAcessoComprador` | Acessos: IP real, user-agent, página e data. |
| `ComprovantePagamentoUpload` | Comprovante enviado: arquivo, valor, data, forma de pagamento, observações e a situação da validação pela imobiliária. |
| `VinculoCadastroPortal` | Vínculo de outro cadastro à conta (D34): situação, hash do código, tentativas, envios, documento verificado e as imobiliárias que aprovaram. |
| `PushSubscriptionPortal` | Assinaturas de Web Push. |

---

## 3. Conta e acesso

### 3.1 Criar conta (`/portal/cadastro/`)

**O que o comprador informa:** CPF ou CNPJ (com dígitos verificadores válidos), o e-mail do cadastro na imobiliária e uma senha (`AUTH_PASSWORD_VALIDATORS`, mínimo de 8).

**O que o sistema faz:**
1. Procura o cadastro com esse documento cujo e-mail confere. Com CPF repetido em várias imobiliárias, vale o cadastro cujo e-mail confere.
2. Cria o usuário e a conta **não confirmada**.
3. Envia o link de confirmação ao e-mail do cadastro. O link é assinado, de uso único, vale por 24 h e pede a senha ao ser aberto.

**Resposta:** sempre a mesma ("Se os dados conferirem…"), para não revelar quem é cliente.

**Limites:** 10 por hora por IP e 5 por hora por documento.

### 3.2 Entrar (`/portal/login/`)

- CPF ou CNPJ e senha.
- **Conta não confirmada** não entra, e a tela oferece **reenviar o link** (`/portal/reenviar-verificacao/`, só POST, 3 por hora por documento).
- **Conta desativada** (`ativo=False`) não entra.
- **Limites:**
  - 5 falhas por minuto por IP real;
  - 10 falhas em 15 min para o mesmo documento bloqueiam o documento por 15 min, com a mesma mensagem exista ou não a conta.
- **Destino:** volta ao `next` quando ele é uma tela do portal deste site. Caminhos com `.` ou `..`, mesmo codificados, são recusados.
- **Login da equipe:** `/accounts/login/` recusa a conta que é só do portal e manda entrar pelo portal. Ele tem limites próprios: 10 falhas em 5 min por IP e 10 em 15 min por usuário.

### 3.3 Sessão e saída

| Tema | Regra |
|---|---|
| **Inatividade** | `PORTAL_SESSAO_INATIVIDADE_MIN` (padrão 30). A janela desliza com o uso. |
| **Sair** (`/portal/logout/`) | Só POST com CSRF. A resposta envia `Clear-Site-Data: "cache", "storage"`. |
| **Cache** | As respostas do portal a quem está logado saem com `Cache-Control: private, no-store`. |
| **Telas da equipe** | O comprador não alcança `/accounts/logout/` nem `/accounts/alterar-senha/`: ele faz isso pelo portal. |

### 3.4 Senha

- **Esqueci a senha** (`/portal/esqueci-senha/`):
  - o link vai ao e-mail do cadastro, com o gerador de token do Django, sem a senha no link;
  - vale 1 h e é de uso único;
  - resposta neutra;
  - limites de 10 por hora por IP e 3 por hora por documento;
  - a troca encerra as outras sessões e limpa o bloqueio do documento.
- **Alterar senha** (`/portal/alterar-senha/`): pede a senha atual. 5 erros em 15 min bloqueiam a conferência por 15 min. Aplica a regra de senha do projeto.
- **Esqueci a senha da equipe** (`/accounts/password_reset/`): não atende contas do portal.

### 3.5 Meus Dados (`/portal/meus-dados/`)

| Tema | Regra |
|---|---|
| **O comprador altera** | Endereço, telefone, celular, e-mail e as preferências de aviso (e-mail, SMS, WhatsApp). |
| **Só a imobiliária altera** | Nome, documento e tipo de pessoa. |
| **Troca de e-mail** | Exige a senha atual, com o mesmo limite de erros. O link de confirmação vai ao novo endereço, e o antigo recebe um aviso. Até a confirmação, o e-mail gravado não muda. A troca grava `Comprador.email` e `User.email` juntos. |
| **Várias imobiliárias** | A tela avisa qual cadastro está sendo editado (o principal da conta). |

---

## 4. Telas e regras

### 4.1 Início (`/portal/`) — [captura](../screenshots/portal/04-painel-desktop.png)

- **Alerta de atraso:** quantidade de parcelas e total **para pagar hoje**, a soma do valor atualizado (D32).
- **Bloco principal:** a parcela em atraso mais antiga ou, sem atraso, a próxima, com as ações de pagamento.
- **Contadores:** Contratos, Pagas, A vencer e Vencidas.
- **Listas:**
  - Em atraso: até 10, as mais antigas primeiro;
  - Próximas Parcelas: 5;
  - Últimos Pagamentos.
- **Intermediárias (D37):** ao carregar o portal, as intermediárias do contrato viram parcelas (`_materializar_intermediarias`). Elas aparecem e somam nos totais, com o rótulo "Intermediária N".
- **Aquecimento:** abrir o painel dispara, no máximo uma vez a cada 240 s, uma chamada de aquecimento ao serviço de boletos (Render Free).

### 4.2 Meus Contratos e detalhe — [lista](../screenshots/portal/05-meus-contratos-desktop.png), [detalhe](../screenshots/portal/06-detalhe-contrato-desktop.png)

| Tela | O que mostra |
|---|---|
| **Lista** | Todos os contratos do escopo da conta, com filtro por imobiliária. Mostra o aviso quando há outro cadastro com o mesmo documento ainda não vinculado. |
| **Detalhe** | Pagamento (% concluído; pagas, pendentes, vencidas) e Resumo Financeiro (Valor Total, Entrada, Já Pago com a entrada, Saldo Devedor). Lista as parcelas na ordem de vencimento; a vencida mostra o valor atualizado e o original. |
| **Linha do tempo** (`/portal/contratos/<id>/timeline/`) | Pagamentos, reajustes aplicados e notificações entregues. O extrato em PDF fica em `/timeline/pdf/`. |

### 4.3 Meus Boletos (`/portal/boletos/`) — [captura](../screenshots/portal/07-meus-boletos-desktop.png)

**Filtros:**
- `status`: `em_aberto` (padrão; vencidas e a vencer, as mais antigas primeiro), `vencidos`, `a_pagar` (A vencer), `pagos`, `todos`;
- contrato;
- 20 por página.

Cada cartão mostra a situação e uma única ação principal:

| Situação da parcela | O que o cartão oferece |
|---|---|
| A vencer, com boleto | **Ver formas de pagamento**: Pix copia e cola, linha digitável, **Baixar boleto (PDF)** e **Copiar link de pagamento**. |
| Vencida, boleto não registrado | **Pagar com 2ª via** → **Gerar 2ª via atualizada (PDF)**, com o valor de hoje (D32). |
| Boleto registrado no banco (D40) | Pagamento pelo próprio título, mesmo depois do vencimento. O valor de hoje é informativo. A "2ª via" entrega o PDF do título registrado, guardado na parcela ou consultado no Cobrança_API, sem 2ª via local. |
| Em aberto sem boleto, vencida ou que vence em até 30 dias (D38) | **Gerar boleto atualizado (PDF)**. |
| Em aberto sem boleto, mais de 30 dias à frente | "Aguardando emissão": o boleto pode ser gerado a partir de 30 dias antes. |
| Paga, contrato encerrado, cancelado, baixado ou protestado | A mensagem do motivo, sem nenhum meio de pagamento. |
| Vencida ou vence em até 30 dias, em aberto | Também **Já paguei: enviar comprovante**. |

**Ver composição do valor:** valor da parcela, multa, juros, total para hoje e a data do cálculo. É o mesmo cálculo do painel, do detalhe, das APIs e do WhatsApp.

### 4.4 2ª via e gerar boleto

**2ª via** (`POST /portal/boletos/<id>/segunda-via/`):
- só POST com CSRF;
- uma geração por parcela de cada vez (trava no cache de 150 s);
- a tela mostra "Gerando a 2ª via…" e "Isso pode levar até um minuto; não feche a página";
- com a trava ocupada: "A 2ª via desta parcela já está sendo gerada…";
- com falha do serviço: "Não foi possível gerar a 2ª via agora…".

**Gerar boleto** (`POST /portal/boletos/<id>/gerar-boleto/`, D38):
- é a mesma emissão da imobiliária (`Parcela.gerar_boleto`, conta efetiva da parcela), sem e-mail ao comprador;
- grava a auditoria `BOLETO_GERADO` e o log de acesso `gerar_boleto_<id>`;
- usa a mesma trava e os mesmos tempos da 2ª via;
- na parcela vencida, entrega o PDF com o valor de hoje;
- recusa:
  - a parcela paga ou que já tem boleto (409);
  - o contrato cancelado;
  - o boleto cancelado, baixado ou protestado;
  - a parcela fora da janela de 30 dias;
  - o reajuste pendente (HU-06);
  - a imobiliária sem conta bancária.

  Nos dois últimos casos, mostra os contatos da imobiliária e o WhatsApp de atendimento (D35).

**Tempos (Render Free, gunicorn 120 s):**
- **offline (pyCobrança):** até 100 s na emissão, mais até 10 s no PDF com o valor de hoje;
- **registrado (Cobrança_API):** teto de 100 s somando as chamadas;
- detalhes em [RENDER.md](../deployment/RENDER.md).

### 4.5 Link público (`/b/<token>/`) — [captura](../screenshots/portal/20-link-publico-desktop.png)

**O que é:** uma página sem login, com só o necessário para pagar:
- beneficiário, valor, vencimento, situação, pagador e parcela;
- Pix, linha digitável, código de barras e PDF;
- os contatos da imobiliária.

**Como é gerada:** pelo botão **Copiar link de pagamento** (`/portal/api/boletos/<id>/link/`).

**Validade (D33):**
- até o fim do dia `max(geração + N, vencimento + N)`, com N em `BOLETO_TOKEN_DIAS_VALIDADE` (padrão 90);
- o link é invalidado na hora quando a parcela é paga, o boleto é cancelado, baixado ou substituído, ou o contrato é cancelado.

**Boleto registrado (D40):** a página segue o título registrado.

**Protestado (D41):** a página não entrega pagamento, e o download dá 404.

### 4.6 Comprovante (`/portal/boletos/<id>/comprovante/`) — [captura](../screenshots/portal/13-enviar-comprovante-desktop.png)

- **Quando aparece:** parcela em aberto, vencida ou que vence em até 30 dias, de contrato não cancelado.
- **Arquivo:** PDF, JPG, PNG ou WebP, com até 10 MB. A assinatura binária do arquivo é conferida, não só a extensão.
- **Limite:** 10 envios por hora.
- **Validação:** feita pela imobiliária. A parcela só fica paga depois dela.
- **Valor sugerido:** o de hoje.

### 4.7 Histórico (`/portal/historico/`)

Os pagamentos de todos os contratos do escopo, os 200 mais recentes.

### 4.8 Cadastros vinculados — D34 (`/portal/cadastros/`) — [captura](../screenshots/portal/18-meus-cadastros-desktop.png)

O mesmo CPF/CNPJ em outra imobiliária **não libera nada sozinho**. O comprador confirma o outro cadastro de uma destas formas:

- **Código:** enviado ao e-mail ou ao WhatsApp desse cadastro.
  - 6 dígitos, gerado com `secrets` e guardado só como hash;
  - vale 10 min e aceita 5 tentativas;
  - no máximo 5 envios por vínculo, com intervalo mínimo de 60 s;
  - limites de 24 h por conta e cadastro.
- **Pedido à imobiliária:** um administrador da imobiliária do cadastro aprova ou recusa em `/gestao/vinculos-portal/`. A aprovação libera só os contratos daquela imobiliária (`imobiliarias_aprovadas`). O superusuário decide como intervenção global, com justificativa (D30).

**Outras ações e situações:**
- **Suspensão:** o vínculo é suspenso quando o documento do cadastro muda depois da confirmação.
- **Pelo comprador:** ele pode cancelar o pedido ou desvincular.
- **Auditoria:** os eventos ficam no `LogAuditoria`, na mesma transação da mudança.

### 4.9 Simulador de antecipação

**Desativado (D39).** Com `PORTAL_SIMULADOR_ATIVO = False`, `/portal/contratos/<id>/simulador/` responde 404 para todos, e nenhuma tela tem link para ele.

---

## 5. Segurança

| Mecanismo | Implementação |
|---|---|
| **Separação comprador × equipe** | O `IsolamentoAcessoMiddleware` restringe a conta só do portal a `/portal/`, `/b/`, `/static/`, `/media/` e `/notificacoes/track/`. O login da equipe recusa essa conta. |
| **Conta confirmada** | `get_comprador_from_request` e `escopo_da_conta` exigem `ativo` e `email_verificado`. |
| **Isolamento de dados** | Toda rota e API por id filtra pelo escopo da conta, recalculado a cada pedido. O id de outro comprador dá 404. |
| **IP real** | `core/utils/rede.py::ip_do_cliente`, que lê o `CLIENT_IP_HEADER` (no Render, `HTTP_CF_CONNECTING_IP`) ou o `X-Forwarded-For` lido pela direita. |
| **Limites** | `core/utils/limites.py` (`cache.add` + `incr`, atômicos no Redis). Sem cache, os limites deixam passar e registram no log. |
| **Links de e-mail** | Montados sempre com o `SITE_URL`, nunca com o Host do pedido. Só o superusuário altera os parâmetros do sistema, e a exportação mascara segredos. |
| **CSRF** | Em todos os formulários e ações (2ª via, gerar boleto, sair, vínculos). |
| **Navegador** | `no-store` nas respostas logadas. O service worker guarda só `/static/`. `Clear-Site-Data` ao sair. |
| **PDFs** | O PDF original é bloqueado para boleto pago ou cancelado, com `Cache-Control: no-store`. |
| **Uploads** | Extensão, assinatura e tamanho conferidos, com limite por hora. |
| **Auditoria** | `LogAcessoComprador` para os acessos e `LogAuditoria` para a emissão de boleto e os vínculos. |

---

## 6. Configuração

| Configuração | Padrão | Efeito |
|---|---|---|
| `SITE_URL` | — | Base dos links enviados por e-mail. **Obrigatório em produção.** |
| `PORTAL_SESSAO_INATIVIDADE_MIN` | 30 | Minutos sem uso até encerrar a sessão do portal. |
| `PORTAL_EMAIL_VERIFICACAO` | True | A conta nova precisa ser confirmada pelo e-mail. |
| `PORTAL_SIMULADOR_ATIVO` | False | Simulador de antecipação (D39). |
| `BOLETO_TOKEN_DIAS_VALIDADE` (parâmetro) | 90 | Dias de validade do link público (D33). |
| `CLIENT_IP_HEADER` | `HTTP_CF_CONNECTING_IP` no Render | Cabeçalho do IP real posto pela borda. |
| `BRCOBRANCA_URL`, `BOLETO_API_URL`, `BOLETO_API_HEALTH_PATH` | — | Motor offline (pyCobrança) e Cobrança_API (registrado). |
| `COBRANCA_API_AQUECIMENTO*` | ligado, 240 s, 10 s | Aquecimento do serviço de boletos no Render Free. |
| `VAPID_PUBLIC_KEY`, `VAPID_PRIVATE_KEY` | vazias | Web Push. Vazias, o push fica inativo. |

**No admin do Django:**
- `/admin/portal_comprador/acessocomprador/`: ativar ou desativar contas;
- `/admin/portal_comprador/logacessocomprador/`: logs de acesso;
- a gestão de vínculos fica em `/gestao/vinculos-portal/`.

---

## 7. URLs

```
/portal/                                     início (painel)
/portal/cadastro/                            criar conta
/portal/login/  /portal/logout/              entrar / sair (POST)
/portal/esqueci-senha/                       pedir link de redefinição
/portal/redefinir-senha/<uid>/<token>/       redefinir a senha
/portal/verificar-email/<token>/             confirmar a conta
/portal/reenviar-verificacao/                reenviar a confirmação (POST)
/portal/confirmar-email/<token>/             confirmar a troca de e-mail
/portal/contratos/                           meus contratos
/portal/contratos/<id>/                      detalhe do contrato
/portal/contratos/<id>/timeline/             linha do tempo
/portal/contratos/<id>/timeline/pdf/         extrato em PDF
/portal/contratos/<id>/simulador/            simulador (D39: 404)
/portal/cadastros/                           cadastros vinculados (D34)
/portal/cadastros/solicitar/                 pedir vínculo (POST)
/portal/cadastros/<id>/confirmar/            confirmar o código (POST)
/portal/cadastros/<id>/revogar/              cancelar / desvincular (POST)
/portal/boletos/                             meus boletos
/portal/boletos/<id>/download/               PDF original (attachment)
/portal/boletos/<id>/visualizar/             PDF original (inline)
/portal/boletos/<id>/segunda-via/            2ª via com o valor de hoje (POST)
/portal/boletos/<id>/gerar-boleto/           gerar boleto da parcela sem boleto (POST, D38)
/portal/boletos/<id>/comprovante/            enviar comprovante
/portal/historico/                           histórico de pagamentos
/portal/meus-dados/                          meus dados
/portal/alterar-senha/                       alterar senha
/portal/manifest.json  /portal/sw.js         PWA
/portal/api/...                              APIs JSON (seção 8)
/b/<token>/                                  link público de pagamento (D33)
/gestao/vinculos-portal/                     pedidos de vínculo (imobiliária)
```

---

## 8. APIs JSON

**Regras gerais:**
- Todas exigem login de comprador e devolvem `{"sucesso": true|false, ...}`.
- Parâmetro inválido dá 400, nunca 500.
- Id fora do escopo da conta dá 404.
- Os valores seguem o D32: `valor_original` é o da parcela, e `valor_atualizado` é o de hoje para a vencida em aberto.

| API | O que faz |
|---|---|
| `GET /portal/api/contratos/<id>/parcelas/` | Parcelas do contrato. |
| `GET /portal/api/resumo-financeiro/` | Totais do escopo: total, pagas, pendentes, vencidas e valores. |
| `GET /portal/api/vencimentos/` | Parcelas com filtros: `status` (`pendente`, `vencido`, `a_vencer`, `pago`), `data_inicio`, `data_fim`, `contrato`, `page` e `per_page` (1–100, padrão 50). Inclui `pode_pagar`. |
| `GET /portal/api/boletos/` | Boletos gerados (exclui `NAO_GERADO`), com filtros `status_boleto`, `contrato`, `page` e `per_page`. |
| `POST /portal/api/boletos/<id>/segunda-via/` | Dados da 2ª via. Para o boleto registrado (D40), devolve `registrado: true`, a linha digitável, o Pix e a observação. Recusa parcela paga ou bloqueada. Tem limite de pedidos. |
| `POST /portal/api/boletos/<id>/link/` | Gera ou renova o link público da parcela (D33). |
| `GET /portal/api/boletos/<id>/linha-digitavel/` | Linha digitável e código de barras, sem gerar nova via. Recusa parcela bloqueada. |
| `POST /portal/api/push/subscribe/`, `/unsubscribe/` | Assinaturas de push. |

Exemplo (`/portal/api/contratos/<id>/parcelas/`):

```json
{
  "sucesso": true,
  "parcelas": [
    {"id": 42, "numero_parcela": 3, "tipo_parcela": "NORMAL",
     "data_vencimento": "2026-03-05", "valor": 1664.47,
     "valor_original": 1664.47, "valor_atualizado": 1712.10,
     "valor_multa": 33.29, "valor_juros": 14.34,
     "pago": false, "data_pagamento": null, "valor_pago": null,
     "dias_atraso": 12, "tem_boleto": true}
  ],
  "total": 120
}
```

---

## 9. Testes

Os testes ficam em `tests/unit/portal_comprador/`, em `tests/unit/financeiro/` (D32, D33, D40, D41) e em `tests/test_smoke.py`.

| Arquivo | O que testa |
|---|---|
| `test_auth.py`, `test_esqueci_senha.py`, `test_seguranca_conta.py`, `test_seguranca_rev2.py` | Cadastro, confirmação, login, limites, senha, troca de e-mail, login da equipe, APIs de parâmetros. |
| `test_views.py`, `test_api.py`, `test_hu21_ux_portal.py`, `test_pagamento_valores.py`, `test_segunda_via.py` | Telas, APIs, isolamento entre compradores, valores, 2ª via. |
| `test_decisoes_portal.py`, `test_cobranca_api_render_free.py` | D37–D40, Cobrança_API, Render Free (cache fora do ar, aquecimento). |
| `test_d34_*.py`, `test_vinculos_revisao.py` | Vínculos D34. |
| `test_telas_acessibilidade.py`, `test_hu_pwa.py`, `test_35_timeline.py` | Telas, acessibilidade, PWA, linha do tempo. |

---

## 10. Limitações conhecidas

Achados da revisão de 21/12/2026 ainda não corrigidos:

- **Tela de comprovante:** usa marcação de outro framework e fica sem o estilo do portal.
- **Barra inferior do celular:** aparece também no computador.
- **Espera da 2ª via:** a tela não mostra progresso além do rótulo do botão.
- **Comprovantes no Render Free:** ficam no disco local, que se perde a cada deploy. Falta um armazenamento persistente.
- **Push:** inativo.
