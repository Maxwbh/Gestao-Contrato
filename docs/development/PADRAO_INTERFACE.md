# Padrão de interface — ícones, dicas, avisos, confirmação e processamento

Regras que toda tela do sistema e do portal do comprador segue. As rodadas de
adoção estão no [ROADMAP](../../ROADMAP.md), seção 37.

Base comum a todos os itens:

- **Movimento:** durações e curvas só pelos tokens de `static/css/movimento.css`
  (`--mov-curta`, `--mov-media`, `--mov-longa`, `--mov-curva*`). Com movimento
  reduzido, o estado final aparece sem animação; indicadores de carregamento
  continuam girando (`.mov-carregando`).
- **Cores:** só pelos tokens da marca (`static/css/ms-tokens.css`):
  `--ms-sucesso`, `--ms-alerta`, `--ms-erro`, `--ms-informacao`, `--ms-acao`.
- **Nada só por cor ou só por ícone:** situação sempre com texto ao lado.
- **Nada essencial só no hover:** no celular não existe hover.

---

## 1. Botões de processamento

Todo botão que dispara uma operação no servidor (salvar, gerar, enviar,
importar, aplicar, cancelar em lote) segue o mesmo ciclo:

| Estado | O que a pessoa vê | Regras |
|---|---|---|
| Pronto | Ícone da ação + verbo ("Gerar boletos") | Texto diz a ação, nunca "OK" ou "Enviar" genérico |
| Processando | Spinner pequeno + texto no gerúndio ("Gerando boletos…") | Desabilitado; mantém a largura; `aria-busy="true"`; segundo clique não faz nada |
| Demorando (> 5 s) | Linha extra: "Isso pode levar até 1 minuto. Não feche a página." | Só nas operações longas (lote, importação, remessa) |
| Concluído | "✓ Pronto" por ~1,5 s, depois volta a Pronto (ou a página segue) | O resultado detalhado vai num aviso (seção 3) |
| Erro | Tremor curto + volta a Pronto | A mensagem do erro vai num aviso; o botão fica liberado para tentar de novo |

Implementação: `static/js/ms-processamento.js` e `static/css/componentes.css`,
carregados em `base.html`, `portal_comprador/portal_base.html` e nas páginas
avulsas que os usam (`core/setup.html`, `financeiro/visualizar_boleto.html`).

| Uso | Como |
|---|---|
| Formulário POST comum | Nada a fazer: todo envio sem `preventDefault` trava o botão (segundo envio é ignorado). O botão continua habilitado para o valor dele ir no POST |
| Texto do gerúndio | `data-processando="Salvando…"` no botão de envio |
| Operação longa | `data-processando-longo` no botão (aviso depois de 5 s) |
| Formulário que baixa arquivo ou abre outra aba | `data-download` no `<form>` (o botão volta depois de 4 s) |
| Formulário que não deve travar | `data-processando="false"` no `<form>` |
| Operação por `fetch` | `if (!MsProcessamento.iniciar(btn, {texto: 'Gerando…', longo: true})) return;` e, no fim, `MsProcessamento.concluir(btn, sucesso)` |
| Trocar o texto no meio | `MsProcessamento.atualizar(btn, 'Gerando 3 boleto(s)…')` |
| Voltar sem "Pronto" | `MsProcessamento.restaurar(btn)` — obrigatório quando o modal ou a tela redesenha o botão sem passar pelo `concluir` |
| Tudo de uma vez | `MsProcessamento.executar(btn, () => fetch(...), {texto})` (resultado `false` conta como erro) |

- `iniciar` devolve `false` se o botão já está processando: é a trava do clique repetido.
- Ao voltar pelo histórico do navegador, os botões presos são liberados.
- Spinner padrão: `spinner-border spinner-border-sm` (não `fa-spinner fa-spin`).
- Proibido: desabilitar à mão (`btn.disabled = true` + `innerHTML` com spinner).
  O teste `tests/unit/test_processamento.py` falha se o padrão voltar.
- Não é processamento: desabilitar um botão por falta de condição (ex.: nenhuma
  parcela selecionada) continua com `disabled` direto.

## 2. Confirmação

Pedida antes de ação destrutiva, irreversível ou que atinge muitos registros.
Nunca `confirm()` do navegador.

| Item | Regra |
|---|---|
| Título | A ação com o objeto: "Excluir contrato CTR-0001?" |
| Mensagem | O que acontece e se dá para desfazer: "As parcelas em aberto também serão canceladas. Não dá para desfazer." |
| Botão de confirmar | O verbo da ação ("Excluir contrato", "Cancelar 12 boletos"); vermelho (`--ms-erro`) se destrutivo |
| Botão de cancelar | "Voltar" ou "Cancelar"; recebe o foco inicial em ação destrutiva |
| Teclado | Esc cancela; Enter só confirma quando o foco está no botão de confirmar |
| Ação em massa irreversível | Mostra a quantidade e o total ("12 boletos, R$ 8.400,00") e o botão leva a quantidade ("Cancelar 12 boletos"); não se exige digitar para confirmar (decisão de 30/12/2026) |

Implementação: `static/js/ms-confirmar.js` (diálogo `<dialog>` nativo) e o estilo em
`static/css/componentes.css`, carregados em `base.html`, `portal_comprador/portal_base.html`
`core/setup.html` e `financeiro/visualizar_boleto.html` (tela avulsa também carrega
`css/ms-tokens.css`, senão o diálogo fica sem fundo).

| Uso | Como |
|---|---|
| Formulário | `data-confirmar="mensagem"` + `data-confirmar-titulo`, `data-confirmar-botao` e, se destrutivo, `data-confirmar-destrutivo` no `<form>` ou no botão de envio (o do botão vale primeiro). No sim, o formulário é reenviado pelo mesmo botão |
| Link | Os mesmos atributos no `<a>`; com `data-confirmar-metodo="post"` vira um POST com o token CSRF |
| Código | `if (!(await MsConfirmar.perguntar({titulo, mensagem, confirmar, destrutivo, resumo}))) return;` — `resumo` é uma lista de pares (`[['Boletos', '12'], ['Total', 'R$ 8.400,00']]`) |
| Campo de texto | `campo: {rotulo: 'Motivo (opcional)'}` em `perguntar`; depois do sim, o texto digitado fica em `opcoes.campo.valor` (ex.: motivo do cancelamento do boleto) |
| Exclusão em lista | `MsConfirmar.excluir({nome, url, tipo: 'imóvel'})` → "Excluir imóvel "…"?" e botão "Excluir imóvel" (o nome antigo `confirmarExclusao(nome, url)` continua valendo) |

- Esc e clique fora cancelam. Só um diálogo por vez: abrir outro cancela o anterior.
- Função que pergunta fica `async`; leia `event` antes do `await` (depois ele não existe mais).
- Proibido: `confirm()`, `onclick="return confirm(...)"`, modal de confirmação próprio por
  tela e confirmação genérica ("Tem certeza?"). O teste `tests/unit/test_confirmar.py` falha se voltarem.
- Tela ou modal que já é a confirmação (ex.: `*_confirm_delete.html`) não pergunta de novo.

## 3. Avisos (alertas e toasts)

Cada tipo de mensagem tem um lugar só. Nunca `alert()` do navegador.

| Tipo | Onde aparece | Duração | Exemplo |
|---|---|---|---|
| Sucesso | Toast no canto | 4–8 s, proporcional ao texto; pausa com o mouse em cima | "12 boletos gerados." |
| Informação | Toast no canto | Idem | "Nenhuma parcela no período." |
| Erro já tratado pelo sistema (mensagem do servidor, validação, permissão) | Modal de erro, só com "OK" | Até a pessoa fechar | "Seu acesso é somente leitura: …" |
| Erro não tratado (falha de conexão, exceção, HTTP inesperado) | Modal de erro com "Copiar" (copia a mensagem, a tela e o horário, para o suporte) | Até a pessoa fechar | "Erro de conexão: Failed to fetch" |
| Erro de campo | Abaixo do campo, campo marcado | Até corrigir | "CPF inválido." |
| Impedimento permanente | Faixa fixa na tela (alerta Bootstrap) | Enquanto valer | "Sem conta bancária ativa: não dá para gerar boletos." |

Componente: `static/js/ms-avisos.js` (carregado em `base.html`, no portal e nas páginas avulsas).

| Situação | Chamada |
|---|---|
| Sucesso, informação, atenção | `MsAvisos.toast(msg, 'sucesso' \| 'info' \| 'alerta')` |
| Antes de `location.reload()` ou de redirecionar | `MsAvisos.aposRecarregar(msg, tipo)`: o aviso aparece na página seguinte |
| Erro já tratado (`data.erro` do servidor) | `MsAvisos.erro(msg)` |
| Erro não tratado (`catch` de `fetch`) | `MsAvisos.erro(msg, {tecnico: true})` |
| Erro de campo | `MsAvisos.erroCampo(campoOuId, msg)`: marca o campo, liga a mensagem por `aria-describedby`, põe o foco e limpa ao digitar |

- `MsAvisos.erro` usa o modal de erro do `base.html` (`showErrorModal`; com `tecnico`, mostra
  "Copiar", decisão de 30/12/2026). Onde não há o modal (portal, páginas avulsas), vira um
  toast de erro que fica até a pessoa fechar.
- `window.showToast(msg, tipo, duracao)` continua valendo (aceita também os nomes `success`,
  `warning`, `danger`, `error`); o tipo erro vai para o modal. Não criar outro toast.
- O texto entra como texto, nunca como HTML: tags que venham do servidor aparecem escritas.
- No máximo 3 empilhados (o mais antigo sai). Pausa com o mouse ou o foco em cima. Botão
  fechar com `aria-label`. Erro de toast não some sozinho.
- Leitores de tela: região `aria-live="polite"`; o aviso de erro tem `role="alert"`.
- Mensagens do Django (`messages`): `templates/includes/_mensagens.html` entrega a lista ao
  componente, que aplica a mesma tabela (erro no modal, sem "Copiar": é erro tratado). Sem
  JavaScript, a lista aparece como texto comum.
- Impedimento permanente continua como alerta Bootstrap fixo no próprio template.
- Teste: `tests/unit/test_avisos.py` falha com `alert(` em templates ou JS e com outro toast.

## 4. Dicas (tooltips)

| Regra | Detalhe |
|---|---|
| Quando usar | Explicar um ícone ou um termo; nunca para informação essencial |
| Como aparece | Mouse e foco do teclado; atraso de ~300 ms; Esc fecha |
| Botão só com ícone | Obrigatório nome acessível (`aria-label`); a dica repete esse nome |
| Texto | Curto (até ~80 caracteres), sem ponto final quando for rótulo |
| Explicação longa | Usar a ajuda contextual (`components/ajuda.html`), não a dica |

Componente: `static/js/ms-dicas.js` (carregado em `base.html`, no portal e nas páginas
avulsas). Não precisa iniciar nada: basta o `title`, inclusive em elementos criados por JS.

- A dica sai do `title`; em botão ou link só com ícone, do `aria-label`. O componente passa
  o `title` para `data-ms-dica` (o navegador não mostra a dele por cima) e, se o elemento não
  tiver outro nome, usa o texto como `aria-label`. Trocar o `title` pelo JS continua valendo.
- Botão ou link só com ícone: `aria-label` escrito no template (e `aria-hidden="true"` no
  ícone). O `tests/unit/test_dicas.py` falha sem ele; conteúdo montado em tempo de execução
  fica de fora do teste, então confira esses à mão.
- Botão que alterna estado (mostrar/ocultar senha) troca o `aria-label` e o `aria-pressed`.
- No toque a dica não aparece: nada essencial pode depender dela.
- `bootstrap.Tooltip` do shim não faz nada (a dica já vem do `title`).
- O texto de ajuda dos campos (`help_text`) fica visível abaixo do campo.
- Proibido: dica do Materialize (`tooltipped`, `M.Tooltip`) e dica como único lugar de uma
  informação.

## 5. Ícones

Font Awesome 6.4 (versão em `static/vendor/fontawesome`). O padrão usa os
nomes que já predominam no código; a coluna "Não usar" lista sinônimos e
ícones concorrentes para a mesma ação. Eles foram trocados na rodada R5
(30/12/2026) e `tests/unit/test_icones.py` impede a volta dos sinônimos
diretos. Os da forma "nesse sentido" dependem do contexto e são conferidos na
revisão.

Regras gerais:

- Ícone decorativo (ao lado de texto, ou dentro de botão com `aria-label`):
  `aria-hidden="true"`. Ícone que sozinho diz algo (status numa célula):
  `role="img"` e `aria-label`. O teste falha em `<i>` do Font Awesome sem um dos dois;
  em string de JS, usar as mesmas aspas do `class`.
- Carregando: `spinner-border spinner-border-sm` (nunca `fa-spinner`/`fa-spin`).
- O menu lateral (`base.html`, duas cópias) e a busca (`core/navegacao.py`) usam o
  ícone da tabela 5.3; ícone de marca leva o prefixo (`'fab fa-whatsapp'`).
- Botão só com ícone: `aria-label` com a ação ("Editar contrato CTR-0001").
- Um ícone, um significado: a mesma ação usa o mesmo ícone em todas as telas,
  e um ícone não representa duas coisas diferentes.
- Material Icons fica restrito ao portal do comprador (identidade do app).
- Uso hoje = ocorrências em templates e JS (levantamento de 30/12/2026).

### 5.1 Ações sobre registros

| Ação | Ícone padrão | Não usar | Uso hoje | Observação |
|---|---|---|---|---|
| Novo / cadastrar | `fa-plus` | `fa-plus-circle` (4) | 42 | Sempre com texto: "Novo contrato" |
| Editar | `fa-edit` | `fa-pen` (4), `fa-user-edit` (2) | 41 | |
| Excluir / desativar | `fa-trash` | `fa-trash-alt` (2) | 40 | Botão vermelho; sempre com confirmação |
| Ver detalhes | `fa-eye` | — | 33 | Ocultar: `fa-eye-slash` |
| Salvar | `fa-save` | — | 28 | |
| Cancelar registro (contrato, boleto) | `fa-ban` | `fa-times` nesse sentido | 10 | Diferente de "fechar" |
| Fechar / descartar | `fa-times` | `fa-xmark`, `fa-circle-xmark` | 51 | Em modal, usar o `btn-close` |
| Buscar | `fa-search` | `fa-magnifying-glass` (1) | 32 | |
| Filtrar | `fa-filter` | — | 15 | Limpar filtros: `fa-eraser` |
| Copiar (texto, linha digitável) | `fa-copy` | — | 18 | |
| Duplicar registro | `fa-clone` | `fa-copy` nesse sentido | 0 | Novo no padrão |
| Atualizar / recalcular | `fa-sync-alt` | `fa-sync` (3), `fa-rotate` (2) | 16 | Recarregar dados na tela |
| Tentar de novo / reenviar | `fa-redo` | `fa-rotate-right` (2), `fa-bolt` nesse sentido | 16 | |
| Desfazer / estornar | `fa-undo` | — | 1 | |
| Histórico / auditoria | `fa-history` | `fa-clock-rotate-left` (1) | 17 | |
| Selecionar todos | `fa-check-double` | — | 4 | |
| Imprimir | `fa-print` | — | 8 | |
| Abrir em nova aba | `fa-external-link-alt` | — | 6 | |
| Mais ações | `fa-ellipsis-h` | — | 1 | |
| Arrastar para ordenar | `fa-grip-vertical` | — | 3 | |
| Expandir / recolher | `fa-chevron-down` / `fa-chevron-right` | — | 12 | Gira 90° com `--mov-media` |
| Voltar | `fa-arrow-left` | — | 57 | Avançar: `fa-arrow-right` |
| Testar conexão | `fa-vial` | `fa-flask` (6) | 7 | |
| Configurar | `fa-cog` | `fa-cogs` (5) | 14 | Ajustes finos/parâmetros: `fa-sliders-h` |

### 5.2 Arquivos

| Ação | Ícone padrão | Não usar | Uso hoje | Observação |
|---|---|---|---|---|
| Baixar | `fa-download` | — | 19 | |
| Enviar arquivo ao sistema | `fa-upload` | `fa-cloud-arrow-up` (5), `fa-cloud-upload-alt` (1) | 10 | Campo de arquivo genérico |
| Importar dados (PDF, planilha) | `fa-file-import` | `fa-upload` nesse sentido | 15 | |
| Exportar / gerar arquivo | `fa-file-export` | — | 7 | |
| PDF | `fa-file-pdf` | — | 14 | |
| Planilha CSV / Excel | `fa-file-csv` / `fa-file-excel` | — | 24 | |
| ZIP | `fa-file-archive` | — | 4 | |
| Documento genérico / modelo | `fa-file-alt` | `fa-file-lines` (1) | 20 | |

### 5.3 Entidades e áreas do sistema

| Entidade / área | Ícone padrão | Não usar | Uso hoje | Observação |
|---|---|---|---|---|
| Início | `fa-home` | `fa-house` (1) | 17 | Só para Início (hoje também em Imóveis) |
| Contrato | `fa-file-contract` | `fa-list` no menu | 27 | Menu "Contratos" usa `fa-list` hoje |
| Parcela | `fa-file-invoice-dollar` | `fa-list` no menu | 18 | Menu "Parcelas" usa `fa-list` hoje |
| Boleto | `fa-barcode` | `fa-file-invoice-dollar` | 55 | Painel de boletos usa `fa-file-invoice-dollar` hoje |
| Prestação intermediária | `fa-hand-holding-usd` | — | 4 | |
| Pagamento / registrar pagamento | `fa-dollar-sign` | `fa-money-bill-wave` (2), `fa-coins` (2) | 21 | |
| Recibo / comprovante | `fa-receipt` | — | 9 | |
| Pix | `fa-qrcode` | `fa-bolt` nesse sentido | 5 | |
| Reajuste | `fa-percentage` | `fa-percent` (1), `fa-exclamation-triangle` no menu | 5 | Menu "Reajustes pendentes" usa o ícone de alerta hoje |
| Índices econômicos | `fa-chart-line` | `fa-chart-bar` no menu | 24 | Menu "Índices" usa `fa-chart-bar` hoje |
| Dashboard / gráficos | `fa-chart-pie` | `fa-chart-line` no menu | 8 | |
| Relatórios | `fa-file-invoice` | — | 5 | |
| Remessa CNAB | `fa-file-export` | `fa-upload`, `fa-paper-plane` nesse sentido | 7 | |
| Retorno CNAB | `fa-file-import` | `fa-upload`, `fa-cloud-arrow-up` nesse sentido | 15 | |
| Conciliação / OFX | `fa-balance-scale` | `fa-scale-unbalanced` (1) | 7 | |
| Banco / conta bancária | `fa-university` | `fa-building-columns` (3) | 18 | |
| Régua de cobrança | `fa-stream` | `fa-sliders-h` no menu | 4 | |
| Imobiliária | `fa-building` | — | 30 | |
| Contabilidade | `fa-briefcase` | `fa-calculator` no menu | 0 | `fa-calculator` fica para cálculo/simulação |
| Simular / calcular | `fa-calculator` | — | 26 | |
| Imóvel / lote | `fa-map-marked-alt` | `fa-home` no menu | 2 | |
| Mapa / loteamento | `fa-map` | — | 6 | Ponto no mapa: `fa-map-marker-alt` (não `fa-map-pin`) |
| Comprador | `fa-user-tie` | `fa-user` nesse sentido | 4 | |
| Usuários do sistema | `fa-users` | — | 10 | Adicionar: `fa-user-plus` |
| Permissões / acessos | `fa-user-shield` | `fa-key` no menu | 8 | `fa-key` fica para senha e chaves |
| Senha / chave de API | `fa-key` | — | 14 | |
| Meu perfil | `fa-user-circle` | `fa-user` no menu | 4 | |
| Bloqueado / liberado | `fa-lock` / `fa-unlock` | `fa-unlock-alt` (1), `fa-lock-open` (1) | 19 / 1 | |
| Cessão | `fa-handshake` | — | 5 | |
| Assistente de IA | `fa-robot` | `fa-magic` (4), `fa-wand-magic-sparkles` (1) | 5 | |
| Saúde da integração | `fa-heart-pulse` | `fa-heartbeat` (2) | 5 | |
| Data / período | `fa-calendar-alt` | `fa-calendar` (7) | 16 | Vencidas: `fa-calendar-xmark` |

### 5.4 Comunicação

| Canal / ação | Ícone padrão | Não usar | Uso hoje |
|---|---|---|---|
| E-mail | `fa-envelope` | — | 28 |
| SMS | `fa-sms` | — | 14 |
| WhatsApp | `fab fa-whatsapp` | `fa-comment-dots` no menu | 28 |
| Enviar mensagem / notificação | `fa-paper-plane` | — | 13 |
| Notificações | `fa-bell` | — | 14 |
| Atendimento | `fa-headset` | — | 3 |
| Telefone | `fa-phone` | — | 9 |

### 5.5 Situação e retorno (sempre com texto ao lado)

| Situação | Ícone padrão | Cor (token) | Não usar | Uso hoje |
|---|---|---|---|---|
| Sucesso / pago / concluído | `fa-check-circle` | `--ms-sucesso` | `fa-circle-check` (3) | 66 |
| Marcar / confirmar (dentro de botão) | `fa-check` | — | — | 72 |
| Erro / falhou / recusado | `fa-times-circle` | `--ms-erro` | `fa-circle-xmark` (1) | 23 |
| Atenção / vencido / em atraso | `fa-exclamation-triangle` | `--ms-alerta` | `fa-triangle-exclamation` (10) | 83 |
| Pendente de ação | `fa-exclamation-circle` | `--ms-alerta` | — | 27 |
| Informação | `fa-info-circle` | `--ms-informacao` | `fa-circle-info` (7) | 64 |
| Aguardando / agendado | `fa-clock` | `--ms-apoio` | `fa-hourglass-half` (5), `fa-stopwatch` (4) | 27 |
| Processando | `spinner-border spinner-border-sm` | `--ms-acao` | `fa-spinner fa-spin` (48) | 63 |
| Cancelado | `fa-ban` | `--ms-apoio` | — | 10 |
| Ajuda | `fa-question-circle` | — | — | 2 |
| Dica | `fa-lightbulb` | — | — | 3 |

Ícones fora destas tabelas podem ser usados quando representam algo que
nenhuma linha cobre; ao repetir um deles em uma segunda tela, ele entra aqui.

## 6. Somente leitura (permissão de escrita)

Quem só tem leitura numa imobiliária **vê** os botões de toda ação de gravação
(editar, excluir, gerar e cancelar boleto, registrar pagamento, enviar boleto,
gerar carnê, renegociar, remessa e retorno CNAB, OFX…), em cinza e desativados.
O botão não some, porque sumir parece erro ou falta. Ficam ativas as ações que o
servidor libera para leitura: consultar, simular (antecipação, cessão,
rescisão), reimprimir carnê, baixar arquivos e aplicar reajuste (HU-06).
São duas barreiras, com a mesma regra (`AcessoUsuario.pode_editar` /
`pode_excluir`; superusuário sempre pode, D30):

1. **Tela.** A tag `{% somente_leitura obj 'editar' %}` (ou `'excluir'`), em
   `core/templatetags/permissoes_tags.py`, põe `aria-disabled="true"` e
   `data-somente-leitura="<motivo>"` no botão. Nas grades montadas em JS, os
   dados da linha levam `pode_editar: {% permite obj 'editar' %}` e o desenho
   usa `${MsPermissao.attrs(d.pode_editar)}` (`'excluir'` como 2º argumento).
   O `ms-permissao.js` bloqueia o clique, o Enter/Espaço e o envio, e mostra o
   motivo num aviso; a dica (R4) mostra o mesmo motivo. O cinza vem do CSS
   `[data-somente-leitura]` em `componentes.css`.
   Outras formas, conforme o caso:
   - formulário cujo botão vem do crispy: `<form …{% area_somente_leitura object 'editar' %}>`
     desativa os botões de envio da área (cadastro novo não é marcado);
   - ações em massa: `MsPermissao.aplicar(botoes, linhas.every(l => l.pode_editar))`
     liga e desliga o cinza conforme as linhas marcadas;
   - painel sem um registro (gerar boletos, remessa, retorno, OFX):
     `{% include "includes/_sem_edicao.html" %}` no botão de confirmar, cinza quando
     o usuário não edita em nenhuma imobiliária;
   - **permissão mista** nesses painéis (edita numa imobiliária e só lê em outra):
     - **por item:** os grupos, contas e contratos da imobiliária só de leitura
       ficam em cinza, com o selo "Somente leitura" (`_imob_ids_so_leitura`
       na view, tag `somente_leitura` no botão);
     - **o que fica de fora:** `{% include "includes/_fora_da_edicao.html" %}`
       mostra quantidade, valor e imobiliárias (`_resumo_fora`);
     - **lote geral:** o botão conta só os itens graváveis e fica em cinza quando
       todos os itens listados são só de leitura;
     - **OFX:** imobiliária só de leitura deixa simular e bloqueia importar e
       conciliar.
2. **Servidor.** A ação continua recusada (403 ou volta para a tela) pelo
   `IsolamentoAcessoMiddleware` e pelas views de imóvel e comprador, mesmo que
   alguém contorne a tela.

Vale para ação sobre um registro existente. "Novo cadastro" sem nenhuma
imobiliária editável continua escondido (`pode_cadastrar`). Aceite:
`tests/unit/test_somente_leitura.py`, que confere as duas barreiras de cada ação.
