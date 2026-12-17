# Conferência da Revisão de UX com o código

**Base:** branch `hml`, commit `4dab07b` (já com os PRs #330–#337). Entrada: *Revisão de UX — Gestão de Contratos Imobiliários* (12/12/2026).

**Método:** leitura do código (templates, views, services, models) para cada item da proposta de UX, do aceite e do cenário funcional de cada HU. Onde havia dúvida, o comportamento foi confirmado com testes de sonda, que não foram versionados.

**Limites:** isto é uma conferência de código, não um teste de usabilidade. As notas da revisão de UX não foram reavaliadas.

## Resumo

- **Itens das propostas de UX:** 143 no total.
  - 24 já atendidos (17%);
  - 58 parciais (41%);
  - 61 ausentes (43%).
- **Aceite de UX executável hoje:**
  - **1** HU por inteiro (HU-05, no modo simples);
  - 13 em parte;
  - 14 não.
- **Esforço estimado** (P = só template ou texto; M = view e template; G = regra ou modelo novo):
  - 10 HUs pedem G;
  - 17 pedem M;
  - 1 pede P (HU-08).
- **Bugs funcionais encontrados:** 50, listados abaixo por gravidade. Alguns já estão sendo corrigidos junto com as decisões D01–D19 (coluna "Em andamento").

| HU | Atendido | Parcial | Ausente | Aceite hoje | Esforço | Em andamento |
|---|---:|---:|---:|---|---|---|
| HU-01 | 0 | 1 | 4 | Parcial | M | D17 |
| HU-02 | 1 | 2 | 3 | Não | M | — |
| HU-03 | 0 | 2 | 1 | Não | G | — |
| HU-04 | 0 | 1 | 4 | Não | G | D02/D03 → HU-29 (futura) |
| HU-05 | 1 | 3 | 0 | Sim | M | — |
| HU-06 | 1 | 3 | 0 | Parcial | M | — |
| HU-07 | 1 | 4 | 3 | Não | M | D19 |
| HU-08 | 2 | 0 | 3 | Não | P | — |
| HU-09 | 3 | 1 | 2 | Parcial | M | — |
| HU-10 | 0 | 2 | 2 | Parcial | G | D04/D05 |
| HU-11 | 2 | 1 | 2 | Não | G | — |
| HU-12 | 1 | 2 | 2 | Parcial | G | — |
| HU-13 | 2 | 2 | 0 | Parcial | M | — |
| HU-14 | 0 | 0 | 3 | Não | M | D15 |
| HU-15 | 1 | 1 | 2 | Parcial | M | D14 |
| HU-16 | 0 | 5 | 3 | Parcial | G | D16 |
| HU-17 | 2 | 3 | 3 | Parcial | G | — |
| HU-18 | 0 | 3 | 3 | Não | M | — |
| HU-19 | 0 | 2 | 3 | Não | G | — |
| HU-20 | 2 | 3 | 3 | Não | M | D01/D18 |
| HU-21 | 1 | 5 | 0 | Parcial | M | — |
| HU-22 | 2 | 2 | 3 | Parcial | M | — |
| HU-23 | 0 | 1 | 3 | Não | G | D16 |
| HU-24 | 0 | 2 | 2 | Parcial | M | D06/D07/D08 |
| HU-25 | 0 | 3 | 1 | Não | M | D08 |
| HU-26 | 1 | 2 | 2 | Parcial | M | D09 |
| HU-27 | 1 | 1 | 2 | Não | G | — |
| HU-28 | 0 | 1 | 2 | Não | M | D10–D13 |

## Bugs encontrados, por gravidade

**Em andamento (UX entrega 4):** o bug está no caminho da entrega 4 da Revisão de UX (Comunicação e autonomia), registrada nas HUs 13, 18, 19, 20, 21, 22 e 27. A entrega é uma proposta de experiência de uso, sem mudança de regra de negócio; o bug só passa a "Corrigido" com a correção entregue em `hml`. Os bugs 33, 34 e 35 seguem as decisões de 17/12/2026: o bug 33 segue a D33 (HU-13, prazo e invalidação dos links públicos), o bug 34 a D35 (HU-19, atendimento humano no WhatsApp) e o bug 35 a D34 (HU-21, CPF repetido entre imobiliárias, com vínculo verificado no portal). As linhas 34 e 35 da tabela passam a "Em andamento (D35)" e "Em andamento (D34)"; a linha 33 mantém "Pendente" até a integração com a entrega 3, que altera a linha vizinha (bug 32), e passa então a "Em andamento (D33)". O bug 21 entra na correção da régua: o envio usa os dias gravados na tela, com `settings` como padrão; a linha 21 da tabela passa a "Em andamento (UX entrega 4)" na integração com a entrega 2, que altera a linha 22. O bug 20 segue a decisão D27 (HU-20): a cobrança automática deixa de fora contrato cancelado, suspenso ou quitado.

**Bug 42 (HU-18) e item da HU-27 do bug 50:** Em andamento (UX entrega 4). As linhas da tabela mantêm a marcação atual até a integração com as entregas 2 e 3 da Revisão de UX, que alteram a linha 43 e a própria linha 50; na integração, a linha 42 passa a "Em andamento (UX entrega 4)", e a linha 50 passa a indicar o item da HU-27 como "Em andamento (UX entrega 4)".

A coluna **Correção** indica:
- **Em andamento (Dxx):** o bug está no caminho de uma decisão D01–D19 e entra no mesmo PR;
- **Em andamento (UX entrega 1):** o bug está no caminho da entrega 1 da Revisão de UX (Prevenção de erros), registrada nas HUs 02, 04, 05, 09, 10, 17 e 28;
- **Pendente:** nenhuma correção prevista ainda;
- **Parcialmente corrigido:** parte da correção já está em `hml`; o bug continua aberto até o restante ser entregue;
- **Corrigido:** correção já entregue em `hml`.
- **Em andamento (UX entrega 2):** o bug está no caminho da entrega 2 da Revisão de UX (Rotina da contadora), registrada nas HUs 16, 23, 24, 25 e 26. As decisões D20 a D26 dessa entrega usam a mesma marcação "Em andamento (Dxx)".

O detalhe e a evidência (`arquivo:linha`) de cada bug estão na seção da respectiva HU, mais abaixo.

**Em andamento (UX entrega 3):** o bug está no caminho da entrega 3 da Revisão de UX (Operação de contratos), registrada nas HUs 01, 03, 06, 07, 08, 11, 12, 14 e 15. A entrega é uma proposta de experiência de uso, sem mudança de regra de negócio; o bug só passa a "Corrigido" com a correção entregue em `hml`.

### 1. Dinheiro ou dados de outra imobiliária

| # | HU | Bug | Correção |
|---|---|---|---|
| 1 | 16, 23 | O retorno CNAB pode quitar ou rejeitar boleto de outra conta ou imobiliária pela busca global do nosso número (`endswith`) | Corrigido. A baixa ambígua (mais de um candidato na conta) não é feita e segue para conciliação manual (D16) |
| 2 | 18 | O painel geral, o painel financeiro e a lista de parcelas mostram e totalizam dados de todas as imobiliárias | Corrigido |
| 3 | 27 | A busca global (Ctrl+K) lista contratos, compradores (com CPF e e-mail) e imóveis de todas as imobiliárias. O painel "Conciliação Bancária" também | Corrigido |
| 4 | 22 | Usuário de uma imobiliária edita e desativa imóveis de outra e lê os polígonos dela | Corrigido |
| 5 | 01, 05 | O formulário "Novo Contrato" simples aceita imobiliária, imóvel e conta de qualquer imobiliária. `listar_reajustes` mostra todos | Corrigido |
| 6 | 20 | A régua global pode ser editada por qualquer usuário logado. O histórico de notificações não tem isolamento | Corrigido |
| 7 | 10 | Reimportar o OFX depois de resolver uma AMBIGUA dá baixa em dobro com o mesmo crédito | Corrigido (D04/D05) |
| 8 | 10 | A deduplicação por FITID colide entre imobiliárias e revela dado da outra | Corrigido (D04/D05) |
| 9 | 07, 08 | "Baixar Carnê PDF" gera títulos novos a cada download; em C6/Sicoob, registra cobrança duplicada no banco | Corrigido. A D19 confirma a regra: o carnê reutiliza os PDFs registrados e nunca gera nova cobrança |
| 10 | 13 | O link público serve o PDF de boleto CANCELADO ou PAGO | Corrigido |
| 11 | 16 | Retorno com dois registros do mesmo nosso número descarta o segundo, inclusive uma liquidação | Corrigido. A baixa ambígua (mais de um candidato na conta) não é feita e segue para conciliação manual (D16) |
| 12 | 14 | `recalcular_amortizacao` altera parcelas NORMAL já pagas ou reajustadas ao mexer em intermediária com `reduzem_pmt` | Parcialmente corrigido (pagas protegidas); reajustadas em aberto em andamento (D15) |

### 2. Estado errado ou regra contornada

| # | HU | Bug | Correção |
|---|---|---|---|
| 13 | 06, 03 | `force=true` contorna o bloqueio por reajuste para qualquer usuário | Pendente |
| 14 | 05 | Reajuste PRICE/SAC altera parcelas em aberto do ciclo anterior. Intermediárias são reajustadas mesmo com `intermediarias_reajustadas=False`. Boleto da Boleto-API é cancelado só localmente | Pendente |
| 15 | 04 | `cancelar_pagamento` deixa o boleto PAGO. O caminho AJAX não liquida `status_cobranca`. A data padrão futura bloqueia o pagamento antecipado | Pendente (relacionado à HU-29) |
| 16 | 03 | Erro 409/CIP não grava a conta, a fila de reprocessamento nunca age e o operador emite de novo | Em andamento (UX entrega 3) |
| 17 | 12 | A troca de titular é feita editando o comprador do contrato, sem histórico; pagamentos antigos passam a aparecer como do novo comprador | Pendente |
| 18 | 17 | Na renegociação só de valor, juros e multa voltam no pagamento e na tarefa diária; o boleto fica com valor e vencimento antigos | Pendente |
| 19 | 19 | O aviso interno de comprovante vai para o WhatsApp do próprio comprador, o comprovante some da fila e o arquivo não é gravado | Em andamento (UX entrega 4) |
| 20 | 20, 21 | Contrato cancelado continua sendo cobrado por e-mail e aparece como atrasado no portal, com 2ª via | Em andamento (D27) |
| 21 | 20 | Os dias de aviso e de inadimplência editados na tela não têm efeito, porque o envio lê `settings` | Pendente |
| 22 | 16 | Reprocessar retorno com ERRO não refaz os itens que falharam e marca PROCESSADO | Em andamento (UX entrega 2) |
| 23 | 23 | Reimportar um `.ret` antigo rejeita de novo um boleto já reincluído (sem deduplicação entre arquivos) | Em andamento (UX entrega 2) |
| 24 | 23, 25 | A remessa nunca chega a PROCESSADO; o passo 3 do hub fica pendente para sempre | Em andamento (UX entrega 2) |
| 25 | 24, 25 | O hub ignora a competência no passo 1 e no botão encadeado | Em andamento (D08) |
| 26 | 25 | "Remessa concluída" aparece com remessa ainda não enviada e ignora os filtros | Em andamento (D08) |
| 27 | 24 | A geração em massa usa sempre a conta principal, contra a RN-11 | Em andamento (D20) |
| 28 | 28 | Revogar acesso pela interface dá erro 500; criar ou editar acesso não gera auditoria | Em andamento (D11/D13) |
| 29 | 28 | Reenviar convite não invalida o link anterior | Em andamento (D10) |
| 30 | 14 | Editar intermediária burla o limite de 80% | Em andamento (UX entrega 3) |
| 31 | 15 | API oficial indisponível é informada como "já estão atualizados" | Em andamento (D14) |
| 32 | 12 | A data de referência da cessão é ignorada no saldo (CT-03) | Em andamento (UX entrega 3) |
| 33 | 13 | Só a geração individual renova o token público e aplica os 90 dias; nas outras origens o link fica permanente | Pendente |
| 34 | 19 | Pedir atendente não pausa o bot nem evita solicitação repetida | Em andamento (D35) |
| 35 | 21 | CPF repetido em dois cadastros faz o portal mostrar só os contratos de um deles | Em andamento (D34) |
| 36 | 09 | O recibo padrão de antecipação mistura operações diferentes | Pendente |
| 37 | 10 | A opção de simulação do OFX não simula (só lê o arquivo) | Em andamento (D04/D05) |
| 38 | 01 | Reenviar o passo 1 apaga as intermediárias. As manuais se perdem ao voltar. O duplo envio mostra o erro cru | Em andamento (UX entrega 3) |
| 39 | 02 | O caminho simples não ajusta os centavos (sobra R$ 0,01) nem preenche a amortização | Pendente |
| 40 | 14 | O pagamento de intermediária pela tela sempre grava DINHEIRO (o modal não pede a forma) | Pendente |
| 41 | 17 | A data de hoje é aceita no formulário de renegociação e recusada pelo servidor, que perde o que foi preenchido | Em andamento (UX entrega 1) |

### 3. Exibição e totais

| # | HU | Bug | Correção |
|---|---|---|---|
| 42 | 18 | Totais de "A pagar" e "Pagas" vazios (`totalizadores` × `totalizador`) | Pendente |
| 43 | 16, 18 | "Boletos Liquidados" e a taxa de sucesso contam rejeições. Painel, relatório e exportação divergem | Em andamento (UX entrega 2) |
| 44 | 07 | O modal do carnê esconde os erros, a resposta não diz por que cada parcela falhou e o ZIP repete o carnê inteiro | Em andamento (D19) |
| 45 | 26 | O contador da faixa de atraso é maior que as linhas mostradas | Em andamento (D09) |
| 46 | 09 | Os totais do simulador perdem os centavos; desconto acima de 100% é aceito sem aviso | Em andamento (UX entrega 1) |
| 47 | 05 | A grade de pendentes diverge da prévia no PRICE e com piso 0; aparece "+" em diferença negativa | Em andamento (UX entrega 1) |
| 48 | 01 | O simulador do passo 1 nunca calcula por causa da máscara de moeda | Em andamento (UX entrega 1) |
| 49 | 08 | O botão de 2ª via aparece sem boleto gerado, e o serviço recusa | Pendente |
| 50 | 15, 11, 27 | Menores: contagem "atualizados" inflada; rescisão de contrato não ativo; links de contrato na busca dão 404 | Em andamento (UX entrega 3) nos itens das HUs 15 e 11; o da HU-27 segue pendente |

**Bug 49 (HU-08):** Em andamento (UX entrega 3). A linha da tabela mantém "Pendente" até a integração com a entrega 1 da Revisão de UX, que altera as linhas vizinhas (46 a 48); na integração, a coluna passa a "Em andamento (UX entrega 3)".

### Ponto para decisão (HU-11/12)

O saldo devedor de rescisão e cessão exclui as intermediárias em aberto. Isso segue o texto das HU-11/12, mas diverge da lógica de capital das HU-02/14.

## Detalhe por HU

### HU-01 — Contrato em quatro etapas
**Proposta de UX**
| Item | Situação | Evidência |
|---|---|---|
| Etapas "Cliente e imóvel / Condições / Parcelas adicionais / Revisar e criar" | Ausente | `templates/contratos/wizard/step1_basico.html:20-23`: os rótulos são "Dados Básicos / Juros / Intermediárias / Confirmar" |
| Tirar "PMT" do vocabulário | Ausente | `step4_preview.html:88` ("PMT Ciclo 1"), `step3_intermediarias.html:58` ("reduzem o valor da parcela (PMT)") e `step2_juros.html:61-69` |
| Perguntar se há reforços | Parcial | Há um seletor de 3 botões (padrão, manual, nenhuma) em `step3_intermediarias.html:78-93`, mas a tela abre no modo "padrão" com os campos visíveis (`contratos/views.py:2175`). Não existe uma pergunta prévia de sim ou não. |
| Cadastro rápido do comprador | Ausente | O passo 1 só tem um select (`step1_basico.html:119-123`). A API de criação já existe (`core/views.py:3517` `api_compradores` POST), mas nenhuma tela do assistente a usa. |
| Hora do último salvamento | Ausente | O rascunho fica em `localStorage`, só no passo 1 (`step1_basico.html:631-718`). O carimbo `ts` é gravado e nunca exibido. O rascunho é por navegador, não por operador e imobiliária. |

**Aceite de UX executável hoje:** Parcial.
- Criar o contrato sem reforços funciona: basta clicar em "Nenhuma", sem preencher campos.
- Voltar da revisão mantém o comprador, porque o passo 1 é recarregado da sessão (`views.py:2150-2154`).
- Porém, ao reenviar o passo 1, `sess['basico']` é substituído por inteiro (`views.py:2223`). Isso apaga `intermediarias_reduzem_pmt` e `intermediarias_reajustadas` (gravados em `views.py:2269-2270`). No passo 3 as caixas voltam ao padrão sem aviso (`step3:56,66`).
- As intermediárias manuais também se perdem: a view lê `intermediarias_manual` (`views.py:2174`), mas essa chave nunca é gravada (o POST grava `intermediarias_lista`, `views.py:2322`). O operador precisa redigitá-las.

**Cenário funcional:**
- *Retomar em outra sessão:* não há como. O estado fica só na sessão Django (`views.py:2133-2136`), que se perde no logout ou em outro navegador. O rascunho do `localStorage` cobre só o passo 1 e é apagado ao enviá-lo (`step1:714`), então quem para no passo 3 não tem o que retomar.
- *Concluir duas vezes:* gera só um contrato. Há trava JS (`step4_preview.html:321-325`), a sessão é limpa após salvar (`views.py:2338`) e `numero_contrato` é `unique=True` (`contratos/models.py:256-258`). No segundo envio concorrente, porém, o operador vê o dicionário de erro cru ("Erro ao criar contrato: {'imovel': [...], 'numero_contrato': [...]}") e volta para a prévia (confirmado em teste).
- Teste existente: só cobre a regra dos 80% (`tests/unit/contratos/test_hu14_intermediarias_pagamento.py::TestLimiteIntermediarias`). Não há teste de salvar duas vezes nem de retomada.

**Bugs:**
1. O simulador rápido do passo 1 nunca calcula. Ele faz `parseFloat` sobre campos com máscara de moeda ("R$ 350.000,00" vira NaN, depois 0) em `step1_basico.html:571-573`; a máscara está em `contratos/forms.py:598-603` e `static/js/numeric-masks.js:28-36`.
2. Os dois problemas de "voltar" descritos acima (opções de intermediárias reiniciadas e intermediárias manuais perdidas).
3. Isolamento: o menu principal "Novo Contrato" (`templates/base.html:60,211`) abre o formulário Simples (`ContratoCreateView`, `views.py:181`). Esse formulário lista todas as imobiliárias, imóveis e contas ativas do sistema (`contratos/forms.py:179-196`), sem escopo. Confirmei em teste que um usuário da imobiliária A vê a B. O #332 corrigiu só o assistente.

**Depende de decisão:**
- Rascunho no servidor por operador e imobiliária: retenção e quem pode ver.
- Manter ou não o formulário "Simples".
- `numero_contrato` é único no sistema inteiro; a HU-01 RN-01 pede único por imobiliária.

**Esforço estimado para atender a UX:** M (G se o rascunho for para o servidor).

---

### HU-02 — Geração de parcelas
**Proposta de UX**
| Item | Situação | Evidência |
|---|---|---|
| Entrada e principal | Atendido | `step4_preview.html:56-71` e `contrato_detail.html:409-416` |
| 1ª e última prestação | Parcial | A última só aparece no SAC. No PRICE, `pmt_ultimo = pmt_ciclo1` (`views.py:2420`), ignorando o ajuste de centavos da última parcela. |
| Juros estimados | Ausente | Não são calculados na prévia (`views.py:2373-2459`) nem no detalhe. |
| Total com entrada | Ausente | Nenhum card na prévia ou no detalhe. Só o simulador do passo 1 tem "Total a Pagar (est.)" (`step1:602`), que não inclui a entrada e está quebrado pelo bug da máscara. |
| Expandir evolução do saldo | Parcial | Na prévia, a tabela via API mostra 24 parcelas sem saldo (`views.py:2037,2069-2079`). No detalhe, as colunas Amort./Juros vêm ocultas (`d-none`) e não há coluna de saldo (`contrato_detail.html:695-700`). |
| Destacar ajuste final de centavos | Ausente | Nenhuma marcação nas telas. |

**Aceite de UX executável hoje:** Não. Nenhuma tela mostra o total de prestações (R$ 210 mil) nem o desembolso com entrada (R$ 228 mil).

**Cenário funcional:**
- No assistente (com tabela de juros), R$ 80.000 a 1% a.m. em 7 parcelas: PRICE dá amortização R$ 80.000,00, juros R$ 3.231,85, prestações R$ 83.231,85. SAC dá amortização R$ 80.000,00, juros R$ 3.200,00. O saldo final é zero porque a última parcela absorve o resíduo (`financeiro/models.py:1782-1785, 1808-1809`). Confirmei em teste.
- Teste existente: `tests/unit/contratos/test_hu_parcelas_reajuste.py::TestSaldoDevedor::test_sac_saldo_igual_ao_pv` aceita diferença de até R$ 1,00. Não há teste exato de soma igual ao principal.

**Bug:**
- No caminho sem tabela de juros (formulário Simples e `Contrato.save`), a prestação é `financiado/n` arredondada, sem ajuste na última (`contratos/models.py:856, 899-906`). Resultado: 7 × 11.428,57 = R$ 79.999,99, com `amortizacao` nula. Confirmado em teste.
- `gerar_parcelas` não cria as parcelas ENTRADA nem INTERMEDIARIA que a HU-02 pede (CA-2 e CA-3). Só cria NORMAL (`contratos/models.py:890-906`).

**Depende de decisão:**
- Como apresentar as intermediárias que reduzem a prestação.
- Se a entrada vira uma parcela ENTRADA.
- Unificar o caminho Simples com o assistente.

**Esforço estimado para atender a UX:** M.

---

### HU-03 — Boleto individual
**Proposta de UX**
| Item | Situação | Evidência |
|---|---|---|
| Separar Gerado, Aguardando confirmação, Registrado e Recusado | Parcial | `StatusBoleto` tem GERADO e REGISTRADO (`financeiro/models.py:26-35`). "Aguardando" existe só como `StatusCobranca.AGUARDANDO_CIP` (API) ou como item de remessa ativo (CNAB). A recusa no CNAB volta para GERADO com `motivo_rejeicao` (`models.py:3126-3128`). O detalhe da parcela não mostra status nenhum (`detalhe_parcela.html`). |
| Consultar situação na espera | Ausente | `api_status_boleto` (`financeiro/views.py:1781-1809`) só lê o status local, não consulta o banco e nenhum template a usa. |
| Explicar motivo e correção da recusa | Parcial | O motivo é gravado, mas só aparece em `cobranca/conciliacao_saude.html:126` e no portal, não no detalhe da parcela. |

**Aceite de UX executável hoje:** Não. Não existe ação de "consultar"; o único botão disponível é "Gerar Boleto" de novo.

**Cenário funcional:**
- Emissão local: fica GERADO (`models.py:1181`).
- Emissão pela API que recebe 409 (CIP): `status_cobranca` passa a AGUARDANDO_CIP, mas `status_boleto` continua NAO_GERADO e `tem_boleto` fica falso. A tela oferece "Gerar Boleto" de novo, e a segunda tentativa chama o banco outra vez (confirmado: 2 chamadas).
- Teste existente: `tests/unit/financeiro/test_boleto_api_fase5.py::TestAguardandoCip::test_409_cip_marca_aguardando_cip`.

**Bug:**
- No 409, a conta bancária e o provider não são gravados na parcela, porque só são atribuídos no caminho de sucesso (`models.py:1059-1067`). Por isso `reprocessar_fila_cip` pula a parcela (`tasks.py:920-922`, `if not conta: continue`) e a fila nunca reprocessa. Confirmado em teste: 0 reprocessadas.
- O teste `tests/unit/financeiro/test_boleto_api_fase7.py::TestReprocessarCip::test_reprocessa_aguardando_cip` mascara o problema porque a fixture já define `conta_bancaria` na parcela (linha 43-45).
- "Atualizar Boleto" em `contrato_detail.html:781,2171` envia `force=true` sem confirmação e emite outro título (ligado à HU-17).

**Depende de decisão:**
- Política de reemissão e substituição (HU-17, já em aberto).
- O que significa "registrado" no CNAB e na API.
- Quem pode consultar o banco.

**Esforço estimado para atender a UX:** G.

---

### HU-04 — Registro de pagamento
**Proposta de UX**
| Item | Situação | Evidência |
|---|---|---|
| Atualizar a composição ao mudar a data | Parcial | No modal da lista, a mudança de data chama `calcular-encargos` (`listar_parcelas.html:987-1001`). No formulário, há só uma estimativa em JS que sobrescreve o valor pago, sem detalhar a composição nem o desconto (`registrar_pagamento.html:170-188`). |
| Destacar a diferença entre recebido e devido | Ausente | Não há cálculo de diferença em nenhum dos dois caminhos. |
| Nova confirmação se o total mudar | Ausente | O submit é direto (`registrar_pagamento.html:193-204`). |
| Recibo e saldo após gravar | Ausente | Redireciona para o detalhe com uma mensagem (`views.py:935-936`). Não existe recibo de pagamento comum; o único é o de antecipação (`financeiro/urls.py:223`). |
| Só oferecer tratamentos autorizados | Ausente | O caminho AJAX aceita juros, multa e desconto livres de qualquer usuário (`views.py:3807-3816`). |

**Aceite de UX executável hoje:** Não.

**Cenário funcional:**
- R$ 80 e R$ 110 sobre R$ 100 devidos: os dois casos marcam `pago=True`, com `valor_pago` de 80 e 110 e status PAGO. Não fica saldo de R$ 20 nem crédito de R$ 10 (confirmado).
- Estorno: não existe endpoint nem tela. `cancelar_pagamento` (`models.py:716`) não tem nenhum chamador.
- Teste existente: `tests/unit/financeiro/test_hu04_pagamento_status_boleto.py::TestStatusBoletoNoPagamentoManual`. Parcial, excedente e estorno não têm teste.

**Bug:**
- `cancelar_pagamento` deixa `status_boleto=PAGO` com `pago=False` (confirmado). A HU-04 CT-04 pede GERADO.
- A data padrão do formulário é a data de vencimento (`registrar_pagamento.html:102`). Para uma parcela a vencer, o envio padrão é recusado com "data futura" (`views.py:897-899`).
- O caminho AJAX (`views.py:3813-3849`) não faz a transição de `status_cobranca` para LIQUIDADA, que o modelo faz (`models.py:698-705`). A parcela paga continua "Registrada" no painel da Boleto-API.

**Depende de decisão:** pagamento parcial, crédito e estorno (já em aberto); permissão para editar encargos; formato do recibo.

**Esforço estimado para atender a UX:** G.

---

### HU-05 — Reajuste de parcelas
**Proposta de UX**
| Item | Situação | Evidência |
|---|---|---|
| Impacto consolidado | Atendido | Total antes, total depois e variação (`aplicar_reajuste.html:269-284`) |
| Explicar piso e teto | Parcial | Só aparece um selo quando piso ou teto foi ativado (`aplicar_reajuste.html:180-189`). Os limites do contrato não são mostrados, e a grade usa uma regra diferente da prévia (ver bugs). |
| Identificar alteração manual do percentual | Parcial | Há campo de ajuste em p.p. e R$ (`aplicar_reajuste.html:215-247`), mas o cartão de percentual não mostra a linha do ajuste. O percentual final muda sem explicação (`:171-204`). |
| Identificar boletos afetados | Parcial | Lista as parcelas com boleto (`aplicar_reajuste.html:286-291`) e diz que "precisarão ser regeneradas". Na aplicação, porém, os boletos são **cancelados** automaticamente (`models.py:2270-2280`), e o texto não avisa. |

**Aceite de UX executável hoje:** Sim, no modo simples: 36 × R$ 1.000 a 4,5% dá R$ 1.045 por parcela e variação total de +R$ 1.620. No modo PRICE a fórmula é outra (já em aberto).

**Cenário funcional:**
- A prévia de 5% mostra R$ 1.050. Não grava nada: a parcela continua em R$ 1.000 e nenhum `Reajuste` é criado (confirmado).
- Teste existente: não há teste de valores da prévia nem de não persistência. `tests/unit/financeiro/test_reajuste_views.py::TestPreviewReajusteContrato` só cobre autenticação, 404 e ausência de ciclo.

**Bugs:**
1. **Isolamento:** `listar_reajustes` (`views.py:950-952`) lista reajustes de todas as imobiliárias, sem filtro de escopo (confirmado em teste). O #332 cobriu só a grade de pendentes e a aplicação em lote.
2. Nos modos PRICE e SAC, a prévia e a aplicação pegam todas as parcelas NORMAL não pagas, sem `numero_parcela >= parcela_inicial` (`models.py:1924-1927, 2192-2195, 2218-2221`). Uma parcela do ciclo 1 em atraso também é reajustada (confirmado: parcela 12 aparece no ciclo 2). Como o cancelamento de boletos filtra `>= parcela_inicial` (`:2270-2272`), essa parcela fica com um boleto de valor antigo.
3. Com `intermediarias_reajustadas=False`, a prévia mostra 0 intermediárias (`:2038`), mas a aplicação reajusta mesmo assim (`:2282-2306`). Confirmado: R$ 5.000 virou R$ 5.250.
4. O cancelamento por `.update()` não faz a baixa no gateway nem no banco para boletos REGISTRADO da Boleto-API, ao contrário de `cancelar_boleto` (`models.py:1242-1251`).
5. A grade de pendentes soma a taxa de juros da tabela ao índice no modo PRICE e trata piso 0 como "sem piso" (`views.py:5098-5105`). A prévia não faz nenhuma das duas coisas (`models.py:1896-1897, 1906-1907`), então o "Correção %" diverge do que será aplicado.
6. A prévia sempre mostra "+" antes da diferença, mesmo em deflação (`aplicar_reajuste.html:348`).

**Depende de decisão:**
- Fórmula PRICE (já em aberto).
- Se o reajuste alcança parcelas vencidas do ciclo anterior.
- Cancelar ou regenerar boletos.
- Perfil autorizado a aplicar: hoje basta estar logado; não há nenhuma checagem de permissão em `financeiro/views.py`.

**Esforço estimado para atender a UX:** M.

---

### HU-06 — Bloqueio por reajuste
**Proposta de UX**
| Item | Situação | Evidência |
|---|---|---|
| Orientação no detalhe, com o ciclo | Atendido | `detalhe_parcela.html:227-236`: o motivo traz o ciclo e a data (`contratos/models.py:1253-1257`), com o link "Resolver reajuste pendente" |
| Repetir na lista | Parcial | `listar_parcelas.html:884-886, 944-948`: a orientação aparece só depois de tentar gerar. As linhas não indicam bloqueio antes. |
| Repetir na geração em lote | Parcial | KPI de bloqueados, linha BLOQUEADO e "Ver pendentes" (`boletos/geracao_painel.html:90-93,140,445`), sem dizer qual ciclo |
| Indicar quem pode liberar e as ações que continuam disponíveis | Parcial | Mostra "Quitação manual e OFX não são afetadas" (`detalhe_parcela.html:234`). Não há responsável nem permissão: o link aparece para todos e qualquer usuário logado pode aplicar o reajuste. |

**Aceite de UX executável hoje:** Parcial. Todos veem "Resolver reajuste". Não existe distinção por permissão nem a indicação do responsável.

**Cenário funcional:**
- A parcela bloqueada mostra o motivo antes de qualquer clique.
- Aplicar o ciclo 2 libera as parcelas do ciclo 2. As do ciclo 3 continuam bloqueadas se o ciclo 3 já venceu (cascata em `contratos/models.py:1240-1257`).
- Testes existentes: `tests/unit/contratos/test_hu_360_juros_escalantes.py::TestBloqueioHU360` e `TestCascataHU360`, e `tests/unit/views/test_financeiro_views.py::TestBloqueioBoletoPorReajuste`. A tela de detalhe não tem teste.

**Bugs:**
- Qualquer operador contorna o bloqueio com `force=true`, que serve ao mesmo tempo para "regenerar" e para "ignorar bloqueio" (`views.py:1314-1319`).
  - A caixa "Forçar regeneração? Sim — regenerar mesmo se já existe boleto" (`listar_parcelas.html:279-283, 928`) não avisa que também ignora o reajuste.
  - "Atualizar Boleto" (`contrato_detail.html:2171`) sempre envia `force=true`.
- Menor: `aplicar_reajuste` zera `bloqueio_boleto_reajuste` mesmo com outro ciclo pendente (`models.py:2316`). Isso afeta só os indicadores de relatório e do painel, até o próximo recálculo.

**Depende de decisão:** novo perfil ou permissão para liberar reajuste e usar `force`; separar "regenerar" de "ignorar bloqueio".

**Esforço estimado para atender a UX:** M.

---

### Bugs do grupo, em ordem de gravidade
1. **Isolamento entre imobiliárias:**
   - O "Novo Contrato" do menu (formulário Simples) lista e aceita imobiliária, imóvel e conta de qualquer tenant (`contratos/forms.py:179-196`).
   - `listar_reajustes` expõe reajustes de todos (`financeiro/views.py:950`).
2. **HU-06/HU-03:** `force=true` contorna o bloqueio por reajuste para qualquer usuário, por uma caixa cujo texto fala só de regenerar.
3. **HU-05:**
   - Reajuste PRICE ou SAC altera parcelas em aberto do ciclo anterior.
   - Intermediárias são reajustadas mesmo com `intermediarias_reajustadas=False`.
   - Boletos registrados na Boleto-API são cancelados só localmente.
4. **HU-03:** 409/CIP não grava a conta, a fila de reprocessamento nunca age e o operador emite de novo.
5. **HU-04:**
   - `cancelar_pagamento` deixa o boleto PAGO.
   - O caminho AJAX não liquida `status_cobranca`.
   - A data padrão futura bloqueia o pagamento antecipado.
6. **HU-02:** o caminho Simples não ajusta centavos (sobra R$ 0,01) nem preenche a amortização.
7. **HU-01:**
   - Reenviar o passo 1 apaga as opções de intermediárias.
   - As intermediárias manuais se perdem ao voltar.
   - O simulador do passo 1 nunca calcula por causa da máscara de moeda.
   - O duplo envio concorrente mostra o erro cru.
8. **HU-05 (exibição):** a grade de pendentes diverge da prévia no PRICE e com piso 0; aparece "+" em diferença negativa.

### HU-07 — Carnê
**Proposta de UX**
| Item | Situação | Evidência |
|---|---|---|
| Mostrar o intervalo antes de gerar | Parcial | `templates/contratos/contrato_detail.html:2437-2474`: a prévia lista número, vencimento, valor e ciclo de cada parcela, mas não diz "da parcela X à Y". Em `templates/financeiro/listar_parcelas.html:1102-1113` a geração é disparada direto, sem prévia nenhuma. |
| Mostrar o valor total antes de gerar | Ausente | Na prévia do contrato (`contrato_detail.html:2437-2474`) não há soma. Na lista não existe prévia. |
| Mostrar a quantidade antes de gerar | Atendido | `contrato_detail.html:1624-1643`: contadores de Disponíveis, Bloqueadas e Já com boleto. `:1677`: botão "Gerar N Boleto(s)". A quantidade padrão é 1, e não 20 como pede a HU (`:1652`, `:2327`). |
| Separar o resultado em geradas, existentes, bloqueadas e com erro | Parcial | O JSON traz `gerados`, `bloqueados` e `erros` (`financeiro/views.py:4080-4088`). As existentes não são contadas: entram em `resultados` com `sucesso: True` (`:3996-4003`). A lista mostra os três números sem dizer quais parcelas (`listar_parcelas.html:1117-1132`). O contrato mostra só "N gerado(s) com sucesso!" e recarrega a página em 1,5 s, sem mencionar os erros (`contrato_detail.html:2547-2553`). |
| Motivo de cada falha | Parcial | O motivo real fica só no log (`views.py:4025-4026`). O usuário recebe o texto genérico "Falha ao gerar boleto no lote" (`:4036`). |
| Botão "Baixar carnê" | Parcial | Existe só na lista (`listar_parcelas.html:1128-1130`, `:1145-1171`). No contrato há apenas o botão ZIP (`contrato_detail.html:682-687`). E o download tem defeito: veja o bug 1. |
| Botão "Ver detalhes" | Ausente | — |
| Botão "Repetir falhas" | Ausente | Não há o botão. A repetição funciona sem querer: o modal do contrato reenvia só quem está sem boleto (`contrato_detail.html:2506-2513`) e o servidor pula as parcelas que já têm boleto (`views.py:3996`). |

**Aceite de UX executável hoje:** Não. A tela não separa as parcelas existentes nem identifica qual teve erro, e não há "Repetir falhas".

**Cenário funcional:** O lote grava só as parcelas confirmadas no retorno (`financeiro/services/boleto_service.py:1284-1295`). No teste de sonda com 10 parcelas e 2 falhas, a primeira chamada deu 8 gerados e 2 erros. A segunda devolveu as 8 como "Boleto ja existente" e gerou as 2 que faltavam. Resultado: os 8 nossos números anteriores foram mantidos e há 10 títulos únicos. As falhas consomem números da sequência e deixam lacunas, sem duplicidade.
- **Teste:** não há teste de falha parcial com repetição. Os testes existentes simulam o lote com tudo certo (`tests/unit/financeiro/test_hu_boleto_remessa.py::TestHU02_GerarNBoletos::test_gerar_todos_boletos_contrato`).
- **Bugs:**
  1. **"Baixar Carnê PDF" gera títulos novos.** `download_carne_pdf` chama `gerar_carne_pdf`, que chama `BoletoService.gerar_carne` (`boleto_service.py:1067`), e este chama `_montar_dados_boleto` sem `nosso_numero`. Com isso cada download pega números novos da sequência da conta (`financeiro/models.py:942-944`). No teste de sonda, a sequência passou de 4 para 7, a API recebeu os números 5, 6 e 7, e as parcelas continuam gravadas com 2, 3 e 4. O PDF entregue ao comprador não bate com o título gravado nem com a remessa.
     - Em conta C6/Sicoob o efeito é pior: `_gerar_carne_via_boleto_api` registra cobranças novas no banco a cada download e sobrescreve o `cobranca_id` (`financeiro/services/carne_service.py:51-93`). Ficam dois títulos ativos para a mesma parcela.
     - O carnê também usa a conta principal da imobiliária, e não a conta que emitiu cada parcela (`carne_service.py:24`).
  2. **Erros escondidos no contrato.** Com erros, o modal mostra só sucesso e recarrega a página (`contrato_detail.html:2547-2553`). Isso contraria a Definição de Pronto da HU ("erros parciais reportados").
  3. **ZIP com o carnê inteiro em cada arquivo.** O ZIP de "PDFs individuais" coloca em cada arquivo o PDF do lote inteiro, porque `boleto_pdf_db` guarda o lote completo (`boleto_service.py:1312-1313`; `views.py:1600-1610`). Isso contraria o CT-05.

**Depende de decisão:** a quantidade padrão (a HU diz 20, a tela usa 1) e se o carnê deve reimprimir o título existente ou emitir um novo.

**Esforço estimado para atender a UX:** M (a correção do bug 1 é à parte e mexe em service).

### HU-08 — Segunda via
**Proposta de UX**
| Item | Situação | Evidência |
|---|---|---|
| Mostrar o original e o PDF atualizado | Atendido | `templates/financeiro/segunda_via_boleto.html:91-99`: "Baixar boleto original" e "Gerar Segunda Via (PDF atualizado)". |
| Explicar se o valor muda | Atendido | `segunda_via_boleto.html:52-82`: valor, juros, multa e total. |
| Explicar se o vencimento muda | Ausente | Mostra só o vencimento original (`:37`). Não diz que o PDF mantém o vencimento antigo com o valor atualizado (`boleto_service.py:1009-1020`). |
| Explicar se o título (nosso número) muda | Ausente | O nosso número não aparece na tela. O serviço reaproveita o mesmo (`boleto_service.py:993-1006`), mas o usuário não fica sabendo. |
| Confirmação específica quando há substituição bancária | Ausente | Não existe fluxo de substituição. |

**Aceite de UX executável hoje:** Não. Nada na tela diz se o documento anterior continua válido.

**Cenário funcional:** A reimpressão mantém o nosso número e não consome a sequência. Há teste: `tests/unit/test_revisao_hus_regressao.py::TestNossoNumeroSequencial::test_segunda_via_reusa_sequencial_e_nao_consome_contador`. A segunda via também não grava o PDF na parcela (`boleto_service.py:976`). A parte "ao substituir, vínculo com o anterior" não se aplica, porque não há substituição. Mas há dois caminhos que trocam o título sem guardar vínculo:
- o download do carnê (bug 1 da HU-07);
- `Parcela.gerar_boleto(force=True)`, que sobrescreve o nosso número (`financeiro/models.py:1133`, `:1174`).
- **Bugs:**
  1. **Botão "Segunda Via" com texto enganoso quando não há boleto.** O botão aparece mesmo para parcela sem boleto (`templates/financeiro/detalhe_parcela.html:256-260`). A página então diz que "o nosso número será atribuído na emissão" (`segunda_via_boleto.html:104-109`), mas o serviço recusa: "Gere o boleto antes da 2ª via" (`boleto_service.py:996-1000`). Teste da recusa: `tests/unit/test_revisao_hus_regressao.py::TestNossoNumeroSequencial::test_segunda_via_sem_boleto_emitido_e_recusada`.
  2. **Risco em conta C6/Sicoob (não confirmei com o banco).** A segunda via gera o PDF localmente pelo BRCobrança, com o mesmo nosso número e um valor diferente do registrado no banco. Não há nenhuma checagem do provedor da conta (`boleto_service.py:1023-1027`).

**Depende de decisão:** substituição bancária (HU-17), se a segunda via vencida deve trocar o vencimento, e qual é a regra para contas de cobrança registrada.

**Esforço estimado para atender a UX:** P para os textos e o nosso número; G para a confirmação de substituição, que depende da decisão.

### HU-09 — Antecipação
**Proposta de UX**
| Item | Situação | Evidência |
|---|---|---|
| Botão "Calcular antecipação" | Parcial | O texto é "Visualizar Prévia" (`templates/financeiro/simulador_antecipacao.html:131-133`). |
| Botão "Registrar pagamento de R$ X" | Atendido | "Confirmar Antecipação — Pagar {{ total }}" (`:207-211`). |
| Mostrar a economia | Atendido | `:169-173`. |
| Mostrar a validade da simulação | Ausente | — |
| Mostrar as parcelas selecionadas | Atendido | `:175-198`. |
| Mostrar o saldo restante | Ausente | — |

**Aceite de UX executável hoje:** Parcial.
- O que funciona: fechar a prévia não grava nada, e o botão final usa os mesmos valores da prévia do servidor (campos ocultos em `:200-206`).
- O que falha: a tabela da esquerda, recalculada no navegador enquanto o usuário marca as parcelas, perde os centavos (veja o bug 2).

**Cenário funcional:** O desconto é um percentual único para todas as parcelas, limitado entre 0 e 100 sem aviso (`financeiro/views.py:8896`, `:8908`). "Descontos distintos" só existem em reais, porque os valores das parcelas diferem. A parcela não selecionada continua aberta (confirmado no teste de sonda). A confirmação redireciona para o contrato sem link de recibo da operação (`views.py:8964-8969`).
- **Testes:**
  - `tests/unit/financeiro/test_simulador_antecipacao.py::TestSimuladorAplicar::test_aplicar_quita_parcelas`, que não confere a parcela não selecionada;
  - `tests/unit/financeiro/test_simulador_antecipacao.py::TestSimuladorPreview::test_preview_nao_persiste`;
  - o recibo não tem teste.
- **Bugs:**
  1. **O recibo mistura operações.** O botão "Recibo" do contrato (`templates/contratos/contrato_detail.html:232-235`) chama o recibo sem `historico_ids`, e o recibo então junta as últimas 20 antecipações do contrato (`views.py:9009-9013`). No teste de sonda, o recibo saiu com o lote anterior (parcela 1, R$ 7.500,00) somado ao atual (parcelas 2 e 3). A soma do recibo não corresponde à operação. Nenhuma tela passa `historico_ids`.
  2. **Cálculo no navegador sem centavos.** O valor vai para a página como `data-valor="8333,33"`, com vírgula pelo formato pt-br (`simulador_antecipacao.html:96`). O `parseFloat` lê 8333 (`:261`), então os totais da tabela da esquerda saem errados.
  3. **Desconto acima de 100% aceito sem aviso.** Um desconto de 150% vira 100% e quita a parcela com R$ 0,00 (`views.py:8896`; o teste `test_desconto_fora_de_range_truncado` confirma esse comportamento). O CT-04 da HU pede rejeição com mensagem.
  4. **Divergências menores da HU:**
     - a forma de pagamento é fixa em "DINHEIRO" (`:8949`);
     - a origem é gravada como "ANTECIPACAO", e a HU diz MANUAL (`:8952`);
     - o desconto em valor fixo não existe;
     - não há checagem de contrato ATIVO nem de permissão de quitação (só `@login_required`, `:8858-8873`).

**Depende de decisão:**
- desconto por parcela ou em valor fixo;
- antecipar parcela vencida sem cobrar juros (hoje é permitido, `simulador_antecipacao.html:109-111`);
- prazo de validade da simulação;
- dar baixa no banco do boleto registrado de uma parcela antecipada (hoje só marca PAGO no sistema, `views.py:8939-8942`).

**Esforço estimado para atender a UX:** M.

### HU-10 — Extrato OFX
**Proposta de UX**
| Item | Situação | Evidência |
|---|---|---|
| Agrupar por identificado, ambíguo, divergente, sem correspondência e já registrado | Parcial | Há três contadores: Total, Reconciliadas e Não reconciliadas (`templates/financeiro/ofx_upload.html:99-112`). A tabela é uma lista única com um selo de confiança por linha (`:218-232`). O JSON tem `ambiguas` (`views.py:8641`), mas a tela não mostra. Não existe a categoria "divergente". |
| Comparar os candidatos lado a lado | Ausente | O JSON traz `candidatos` com os ids das parcelas (`views.py:8629`), mas a tela mostra só o texto do motivo (`ofx_upload.html:222-224`). |
| Distinguir simulação de baixa efetiva | Parcial | Existe o aviso "Modo simulação" (`ofx_upload.html:116-120`). Porém a opção diz "reconciliar sem quitar parcelas" (`:56-61`), e a simulação só lê o arquivo, sem conciliar nada (`financeiro/services/ofx_service.py:448-466`; tela em `ofx_upload.html:194-209`, com "—" em confiança e parcela). |
| Escolha manual do candidato e registro da decisão | Ausente | Não há tela nem rota para isso. A importação não é salva (não existe modelo de arquivo OFX), então o resultado se perde quando o usuário sai da página. |

**Aceite de UX executável hoje:** Parcial.
- O que funciona: a tela mostra AMBIGUA, sem baixa.
- O que falta: não há grupo "Conferência necessária" nem lista dos candidatos, e a simulação não simula a conciliação.

**Cenário funcional:** Uma transação compatível com duas parcelas volta como AMBIGUA e as duas ficam abertas. Teste: `tests/unit/financeiro/test_ofx_conciliacao.py::TestOFXRegrasConciliacao::test_empate_por_valor_nao_baixa_e_marca_ambigua`.
- **Bugs:**
  1. **Baixa em dobro ao reimportar depois da escolha manual.** Sem conciliação manual pelo OFX, o operador escolhe a parcela e registra o pagamento pela tela comum, que não grava o FITID. Na reimportação, o FITID não é reconhecido (`ofx_service.py:283`), sobra um único candidato e a regra por valor dá baixa nele (`:322`, `:362-372`). No teste de sonda, a segunda importação baixou a parcela 2 com confiança MEDIA: o mesmo crédito quitou duas parcelas. Sem teste.
  2. **FITID verificado em todas as imobiliárias.** A deduplicação procura o FITID no banco inteiro, sem filtrar pela imobiliária (`ofx_service.py:283`), e o campo não é único (`financeiro/models.py:2505-2510`). No teste de sonda, a imobiliária B teve a transação "0001" marcada como DUPLICADA porque a A já tinha importado o mesmo FITID. A parcela de B não foi baixada, e a mensagem revela que o FITID existe em outro cliente. Isso afeta o escopo do #331.
  3. **Divergências menores:**
     - o fallback de leitura pedido no critério 2 da HU não existe (a API fora do ar dá erro, `ofx_service.py:239-248`);
     - o MEMO do arquivo entra em `innerHTML` sem escape (`ofx_upload.html:205`, `:228`);
     - o critério 9 da HU (listar as importações em `/cnab/retorno/`) não é atendido, porque a importação não é salva.

**Depende de decisão:**
- janela de data do OFX (já em aberto);
- regra de conciliação manual e trilha de auditoria;
- se o FITID é único por conta, por imobiliária ou no banco todo;
- se a simulação deve executar a conciliação completa.

**Esforço estimado para atender a UX:** G (modelo de importação, conciliação manual com FITID e agrupamento).

### Bugs do grupo, do mais grave ao menos grave
1. **HU-10 — reimportação dá baixa em dobro.** Depois que o operador resolve uma AMBIGUA pela tela comum, reimportar o mesmo arquivo quita outra parcela com o mesmo crédito (`ofx_service.py:283`, `:362-372`; confirmado no teste de sonda).
2. **HU-07/08 — "Baixar Carnê PDF" gera títulos novos.** Cada download consome nossos números novos, e o PDF sai diferente dos títulos gravados (`boleto_service.py:1067`, `financeiro/models.py:942-944`; confirmado no teste de sonda). Em C6/Sicoob, registra cobranças duplicadas no banco (`carne_service.py:51-93`).
3. **HU-09 — recibo mistura operações.** O recibo padrão junta antecipações de operações diferentes, e o total não confere com a operação (`views.py:9009-9013`; confirmado no teste de sonda).
4. **HU-10 — FITID colide entre imobiliárias.** A deduplicação marca como DUPLICADA uma transação legítima de outra imobiliária e revela dado dela (`ofx_service.py:283`; confirmado no teste de sonda).
5. **HU-07 — erros do carnê escondidos.**
   - O modal do contrato esconde os erros (`contrato_detail.html:2547-2553`).
   - A resposta não diz por que cada parcela falhou (`views.py:4036`).
   - O ZIP repete o carnê inteiro em cada arquivo (`boleto_service.py:1312-1313`).
6. **HU-10 — simulação não simula.** A opção promete "reconciliar sem quitar", mas só lê o arquivo (`ofx_service.py:448-466`).
7. **HU-09 — tela do simulador.** Os totais no navegador perdem os centavos (`simulador_antecipacao.html:96`, `:261`), e o desconto acima de 100% é aceito sem aviso (`views.py:8896`).
8. **HU-08 — segunda via sem boleto.** O botão aparece e a página promete gerar o nosso número, mas o serviço recusa (`detalhe_parcela.html:256-260`, `segunda_via_boleto.html:104-109`).

### HU-11 — Rescisão
**Proposta de UX**
| Item | Situação | Evidência |
|---|---|---|
| Título "Simulação de rescisão — contrato permanece ativo" | Ausente | `templates/contratos/calcular_rescisao.html:16,61`: o título é só "Cálculo de Rescisão / Resultado do Cálculo". Não há aviso de simulação nem de contrato ativo. |
| Data de referência | Parcial | `calcular_rescisao.html:62` mostra a data. Mas `contratos/models.py:1442-1462` só usa a data para contar os meses de fruição. Pagos e saldo são sempre os de hoje. |
| Retenções detalhadas | Atendido | `calcular_rescisao.html:90-117`: fruição, multa penal e despesas administrativas com percentual. Há ainda o alerta da Lei 13.786 (`:137-162`). |
| Devolução | Atendido | `calcular_rescisao.html:120-134`. |
| Separar impressão, aprovação e efetivação | Ausente | Não há botão de imprimir, CSS de impressão, aprovação nem efetivação. `StatusContrato` não tem RESCINDIDO (`models.py:192-197`). O único "cancelar" exclui o contrato e é bloqueado se houver parcela paga (`contrato_detail.html:1427-1444`). |

**Aceite de UX executável hoje:** Não. A impressão não tem marca de simulação e não existe prévia salva nem efetivação para exigir "nova prévia".

**Cenário funcional:** cada POST recalcula a partir do estado atual (`contratos/views.py:2585-2591`). Nada é gravado e o contrato não muda. Como não há efetivação, "efetivar a prévia antiga" não pode ser executado. A tela abre também para contratos QUITADO ou SUSPENSO: não há checagem de status na view (`views.py:2569-2597`) e o link fica visível para qualquer status diferente de CANCELADO (`contrato_detail.html:228,246`).
- Teste: `tests/unit/contratos/test_hu_rescisao_cessao.py::TestFormulasRescisao`, `::TestViewRescisao` e `tests/unit/contratos/test_hu14_intermediarias_pagamento.py::TestRescisaoSemContagemDupla` (#335 confirmado). Nenhum teste cobre o cenário da revisão.
- Bug: nenhum em relação ao texto da HU.
- Risco: o saldo devedor soma só as parcelas NORMAL (`models.py:1090-1096`). Com `intermediarias_reduzem_pmt=True`, a intermediária em aberto fica fora da base das retenções. Reproduzido: saldo de 70.000 com 10.000 de intermediária em aberto.

**Depende de decisão:** fluxo e perfis de aprovação e efetivação; novo status (RESCINDIDO) e o destino das parcelas e boletos em aberto; se o saldo inclui intermediárias em aberto; aplicar ou não o teto legal automaticamente.

**Esforço estimado:** G (o rótulo e a impressão sozinhos seriam P).

### HU-12 — Cessão de direitos
**Proposta de UX**
| Item | Situação | Evidência |
|---|---|---|
| Calcular a taxa | Atendido | `templates/contratos/calcular_cessao.html:66-79` e `models.py:1511-1534`. |
| Comparar titular atual e futuro | Ausente | Só aparece o comprador atual (`calcular_cessao.html:28`). Não há campo de novo titular. |
| Data de efeito | Parcial | Há "Data da Cessão" (`:44-46`), mas o cálculo ignora a data (`models.py:1521-1526`). |
| Documentos pendentes | Ausente | Nada. |
| Responsabilidades conforme o termo | Parcial | Texto fixo dizendo que o saldo "será assumido pelo novo titular" (`calcular_cessao.html:81-86`). Não há termo nem lista de obrigações. |

**Aceite de UX executável hoje:** Parcial. Dá para calcular a taxa sem mudar a titularidade (o cálculo não grava nada). Mas a tela não diz ao usuário o que falta fazer para transferir.

**Cenário funcional:** não existe efetivação de cessão. A única forma de trocar o titular é "Editar Contrato", onde `comprador` é um campo livre (`contratos/forms.py:22`, `views.py:217-238`).
- Essa troca não gera auditoria nem histórico de titulares.
- `HistoricoPagamento` não guarda o pagador (`financeiro/models.py:2410-2462`). Por isso as parcelas já pagas passam a aparecer como do novo comprador, e o histórico é reescrito.
- Teste: `tests/unit/contratos/test_hu_rescisao_cessao.py::TestCalcularCessao`, `::TestViewCessao` e `tests/unit/test_revisao_hus_regressao.py::TestPercentualZero`. O CT-03 (data futura) não tem teste.
- Bug 1: a HU-12 CT-03 (data futura considera só as parcelas restantes) não é atendida. Reproduzido: o saldo é idêntico hoje e daqui a 200 dias (`models.py:1521`).
- Bug 2: a troca de comprador pela edição do contrato não preserva o titular anterior e não deixa rastro.

**Depende de decisão:** termo de cessão e quem responde pela parcela em aberto; data de efeito; documentos exigidos; acesso do cedente e do cessionário ao portal; cobrança da taxa (gera parcela ou não); bloquear `comprador` na edição.

**Esforço estimado:** G.

### HU-13 — Boleto público
**Proposta de UX**
| Item | Situação | Evidência |
|---|---|---|
| Beneficiário em destaque | Parcial | `templates/financeiro/boleto_publico.html:41-42` mostra o nome da imobiliária, sem o rótulo "Beneficiário" e sem o cedente da conta. |
| Valor, vencimento e situação | Atendido | `boleto_publico.html:68-76` (situação), `:91-92` (vencimento), `:97-113` (valor). A ordem no celular é situação, pagador, vencimento e depois valor. |
| Ordem Pix, linha digitável, PDF | Parcial | A ordem atual é linha digitável (`:117-128`), código de barras (`:131-147`), Pix (`:150-171`) e PDF no rodapé (`:177-188`). |
| Confirmação de cópia e alternativa manual | Atendido | `:241-278`: ícone de check, recurso via `execCommand` e seleção com aviso "Ctrl+C". Os botões têm só ícone, sem `aria-label`. |

**Aceite de UX executável hoje:** Parcial.
- Pago: há selo, alerta "Pagamento confirmado" e as opções de pagamento ficam ocultas (`:68-69,116,202-207`).
- Cancelado: só o selo "Cancelado" (`:70-71`), sem explicar o motivo. O contato aparece só no rodapé.
- Parcela paga manualmente sem boleto cai em `sem_boleto`, que diz "ainda não foi gerado ou foi cancelado" (`financeiro/views.py:9369-9373`, `boleto_publico.html:53`). A mensagem não diferencia os motivos.
- Página de link expirado: usa ícones `bi` sem carregar o CSS deles, e o telefone não é clicável (`templates/financeiro/boleto_expirado.html:35-38`).

**Cenário funcional:** não existe ação explícita de "revogar link".
- O token só é renovado em `parcela.renovar_token()` (`financeiro/models.py:757-767`), chamado apenas na geração individual com sucesso (`financeiro/views.py:1362`). Depois disso o token antigo dá 404 genérico (reproduzido) e o novo expira em 90 dias (`BOLETO_TOKEN_DIAS_VALIDADE`; um link expirado responde 410).
- Lote, carnê, geração mensal e intermediária não renovam o token, que fica permanente. A validade varia conforme a origem e já diverge da RN-02.
- As restrições de dados (sem CPF) valem para qualquer token.
- Teste: `tests/unit/financeiro/test_boleto_views.py::TestBoletoPublico` (token, CPF, 404, download). Não há teste de expiração, renovação, cancelado ou pago.
- Bug: `/b/<token>/download/` entrega o PDF de boleto CANCELADO ou PAGO (`financeiro/views.py:9394-9411` só checa `tem_boleto`, e `cancelar_boleto` mantém o `nosso_numero`, `models.py:1232-1255`). Reproduzido: 200 `application/pdf` para um boleto cancelado. A página esconde o PDF, mas o link direto ainda permite pagar indevidamente.

**Depende de decisão:** prazo do link (permanente ou 90 dias, valendo para todas as origens); revogação manual e quem pode fazê-la; mensagem para um link substituído (hoje é um 404 genérico).

**Esforço estimado:** M.

### HU-14 — Parcelas intermediárias
**Proposta de UX**
| Item | Situação | Evidência |
|---|---|---|
| Rótulo "Parcelas adicionais (intermediárias)" | Ausente | `templates/contratos/intermediaria_list.html:16,25,184`: "Prestações Intermediárias / Nova Intermediária". |
| Exemplos de reforço anual, semestral, único ou personalizado | Ausente | O modal tem só mês, valor e observação (`:189-202`). O modo periódico existe só no assistente de criação do contrato. |
| Ver o efeito na prestação mensal e no saldo antes de salvar | Ausente | O modal salva direto (`:309-327`). A tela nem mostra se `intermediarias_reduzem_pmt` está ativo. A prévia existe só no assistente (`api_preview_parcelas`, `views.py:1970`). |

**Aceite de UX executável hoje:** Não. Não há prévia do impacto.

**Cenário funcional:**
- Com `reduzem_pmt=True`, financiado de 80.000 e intermediária de 10.000: a soma das amortizações normais dá 70.000 (reproduzido), sem desconto duplicado.
- Com `reduzem_pmt=False`, as normais amortizam 80.000 e a intermediária vem por cima (90.000 no total), como diz o help_text (`models.py:441-449`). É uma decisão de negócio.
- Teste: `tests/unit/contratos/test_hu14_intermediarias_pagamento.py::TestLimiteIntermediarias`, `::TestPagarIntermediaria`, `::TestGerarBoletoIntermediaria` (#335 confirmado). O cenário 80k/10k não tem teste.
- Bug 1: `recalcular_amortizacao` (`models.py:991-993`) filtra só `tipo_parcela=NORMAL`, sem `pago=False`, apesar do docstring. É chamado ao criar, editar ou excluir intermediária (`views.py:1435-1449`). Efeitos:
  - reescreve o valor de parcelas já pagas. Reproduzido: a parcela paga foi de 6.666,67 para 5.833,33;
  - distribui o valor financiado inteiro por todas as n parcelas, ignorando o que já foi pago;
  - sobrescreve `valor_atual` já reajustado com o valor do ciclo 1.
- Bug 2: `atualizar_intermediaria` não revalida o limite de 80% (`views.py:1531-1582`). Reproduzido: valor de 79.000 sobre 80.000 financiados aceito com 200.
- Bug 3: o modal de pagamento não tem campo "forma de pagamento" (`intermediaria_list.html:222-236`), então tudo é gravado como DINHEIRO (`views.py:1671`).

**Depende de decisão:** semântica de `reduzem_pmt=False` (soma de amortizações acima do financiado); como recalcular depois de pagamentos e reajustes (só as parcelas futuras e sobre o saldo remanescente).

**Esforço estimado:** M para a UX. As correções de cálculo são G.

### HU-15 — Índices econômicos
**Proposta de UX**
| Item | Situação | Evidência |
|---|---|---|
| Fontes e progresso | Parcial | Fontes em `templates/contratos/indice_list.html:246-250`. A barra de progresso é simulada por timer (`:581-600`), não reflete o andamento real. |
| Última competência | Atendido | Cartões por tipo com valor e período (`indice_list.html:104-118`, `views.py:654-666`). |
| Última tentativa | Ausente | Tentativas não ficam registradas. `data_importacao` só existe nas linhas gravadas e não aparece na tela. |
| Contratos afetados | Ausente | Nada. |
| Diferenciar publicação pendente de erro de consulta | Ausente (com bug) | Ver o cenário funcional abaixo. |

**Aceite de UX executável hoje:** Parcial. Há "Tentar Novamente" quando a importação dá erro (`indice_list.html:700-711,737`). Mas a indisponibilidade da fonte no modo incremental aparece como sucesso, e a competência aguardada nunca é informada.

**Cenário funcional:**
- A importação não toca parcelas: não há signal nem chamada a reajuste.
- O reajuste aplicado guarda o percentual usado (`Reajuste.percentual` e `percentual_bruto`, `financeiro/models.py:1503,1547`).
- A retificação sobrescreve a linha do índice no lugar (`views.py:1110-1121`, `bulk_update`; o mesmo vale no cron via `update_or_create`, `financeiro/services/indices_economicos_service.py:361`). Não há versão anterior nem fluxo de recálculo autorizado.
- O modo incremental da tela começa no mês seguinte ao último índice (`views.py:977-984`), então nunca capta uma retificação sem "sobrescrever".
- "Atualizados" conta todo mês buscado de novo, mesmo sem mudança de valor (`views.py:1110-1121`).
- Teste: `tests/unit/contratos/test_indices_views.py::TestImportarIndices` e `tests/unit/contratos/test_indices_permissao.py` (#334, só staff, confirmado). Não há teste de retificação nem de API fora do ar no modo incremental.
- Bug: os `_buscar_*` engolem exceções e devolvem `[]` (`views.py:1235-1236,1277-1278,1346-1347`). No modo incremental a view responde então 200 com "Índices já estão atualizados — nenhum mês novo publicado." (`views.py:1061-1068`). Reproduzido com `ConnectionError`. O teste `::test_fetch_vazio_incremental_ja_atualizado` documenta esse comportamento como correto.

**Depende de decisão:** versionamento do índice e trilha antes e depois; quem autoriza o recálculo e o escopo (contratos com reajuste já aplicado); calendário de publicação esperado por índice.

**Esforço estimado:** M para a UX. Versões e contratos afetados são G.

---

#### Bugs do grupo
1. **HU-14:** `Contrato.recalcular_amortizacao` (`contratos/models.py:991-993`) recalcula também parcelas NORMAL pagas e reajustadas, ao criar, editar ou excluir intermediária com `reduzem_pmt=True`. Altera o valor de parcela já quitada, ignora o saldo pago e desfaz reajustes.
2. **HU-12:** a troca de titular é feita editando `comprador` no formulário do contrato (`contratos/forms.py:22`), sem auditoria nem histórico de titulares. Como `HistoricoPagamento` não guarda o pagador, os pagamentos antigos passam a aparecer como do novo comprador.
3. **HU-15:** API oficial indisponível no modo incremental é informada como "já estão atualizados" (`contratos/views.py:1061-1068` com exceções engolidas em `:1235`, `:1277`, `:1346`). Esconde a falha e impede a nova tentativa.
4. **HU-13:** o download público serve o PDF de boleto CANCELADO ou PAGO (`financeiro/views.py:9394-9411`), permitindo pagamento indevido por link antigo.
5. **HU-14:** editar uma intermediária burla o limite de 80% (`contratos/views.py:1531-1582`).
6. **HU-12:** a data de referência da cessão é ignorada no saldo, contrariando o CT-03 (`contratos/models.py:1521`).
7. **HU-13:** a validade do link é inconsistente. Só a geração individual renova o token e aplica os 90 dias (`financeiro/views.py:1362`); as outras origens deixam o token permanente.
8. **HU-14:** o pagamento de intermediária pela tela sempre grava DINHEIRO, porque o modal não tem forma de pagamento (`templates/contratos/intermediaria_list.html:222-236`, `contratos/views.py:1671`).
9. **HU-15 (menor):** "atualizados" infla a contagem com meses sem mudança.
10. **HU-11 (menor):** a rescisão pode ser calculada para contrato não ativo.

Também a decidir: o saldo devedor de rescisão e cessão exclui intermediárias em aberto (`contratos/models.py:1090-1096`). Isso segue o texto das HU-11/12, mas diverge da lógica de capital das HU-02/14.

### HU-16 — Arquivos CNAB

**Proposta de UX**

| Item | Situação | Evidência |
|---|---|---|
| "Arquivo para enviar ao banco" no lugar de "remessa" | Parcial | `templates/base.html:42` diz "Enviar Remessa ao Banco"; `templates/financeiro/cnab/remessa_painel.html:33` diz "Envio de Remessa Bancária". O termo técnico continua. |
| "Resposta do banco" no lugar de "retorno" | Parcial | `base.html:43` diz "Receber Retorno do Banco"; `retorno_painel.html:33` diz "Processamento de Retorno Bancário". |
| "Pagamento recebido" no lugar de "liquidação" | Ausente | Em `retorno_painel.html`: subtítulo "liquidação" (:34), "Boletos Liquidados" (:83), "Valor Liquidado" (:173). Rótulo do tipo "Liquidação/Pagamento" em `financeiro/models.py:2955`. Cards por tipo mostram o código cru (`LIQUIDACAO`, `REJEICAO`) em `detalhe_retorno.html:151`. |
| Códigos técnicos guardados nos detalhes | Parcial | `detalhe_retorno.html:196` mostra o código e a descrição, mas a descrição é cortada em 30 caracteres. Os códigos já aparecem na tela principal, não ficam reservados aos detalhes. |
| Motivo da recusa por registro | Parcial | O serviço só lê `codigo_ocorrencia` (`financeiro/services/cnab_service.py:993-996`) e grava a descrição genérica da tabela (`:53-67`, por exemplo "Entrada Rejeitada"). O motivo que o banco envia não é capturado. `conciliacao_saude.html:121-129` lista os rejeitados com esse mesmo "Motivo" genérico. |
| Ação indicada por registro | Ausente | Não há nenhum campo nem texto de ação. O único caminho é o link genérico "Ver na remessa" (`conciliacao_saude.html:127`) e "Requer revisão" (`retorno_painel.html:109`). |
| Filtrar ou destacar as recusas no retorno | Parcial | As linhas de rejeição ficam vermelhas (`detalhe_retorno.html:179`). Os cards por tipo (`:138-156`) não são clicáveis, e a view não tem filtro por tipo (`financeiro/views.py:3600-3630`). |
| Repetir só o item pendente | Ausente | `pode_reprocessar` aceita apenas PENDENTE ou ERRO (`models.py:2903-2905`). Um arquivo PROCESSADO_PARCIAL é recusado (`views.py:3697-3701`). |

**Aceite de UX executável hoje:** Parcial. É possível achar três recusas pelas linhas vermelhas do detalhe. Mas o motivo é genérico e cortado, não existe ação indicada e não existe filtro.

**Cenário funcional** (sonda com duas liquidações e um nosso número sem parcela):
- O primeiro processamento baixa as duas parcelas, conta um erro ("Parcela não encontrada") e deixa o arquivo como PROCESSADO_PARCIAL com `pode_reprocessar=False`. O item pendente não pode ser repetido no mesmo arquivo.
- A única saída é reenviar o arquivo inteiro como um retorno novo. Nesse caso as duas liquidações **não** geram baixa nova, por causa da guarda em `models.py:3061-3066` (HistoricoPagamento passou de 2 para 3, só o item corrigido entrou). Porém as duas são gravadas como erro "Parcela já paga — possível retorno duplicado", e o arquivo fica de novo como "Parcial".

Testes que cobrem partes disso:
- `tests/unit/financeiro/test_hu_cnab_e2e.py::TestProcessarRetornoLiquidacao::test_guard_duplicata_nao_reprocessa_parcela_ja_paga`
- `tests/unit/financeiro/test_hu23_remessa_painel.py::TestRejeicaoCNAB::test_rejeicao_devolve_boleto_para_gerado_e_reinclui`

Não há teste para o cenário misto nem para o reprocessamento.

**Bugs**
1. **A baixa pode cair em parcela de outra imobiliária.** `_buscar_parcela_por_nosso_numero` tem um fallback global, sem filtrar conta nem imobiliária (`cnab_service.py:212-216`). Na sonda, um retorno de uma conta da imobiliária B pagou uma parcela da imobiliária A. O #331 restringiu só a conta escolhida no envio, não essa busca. Além disso, o `endswith` com `.first()` sem ordenação (`:207-208`, `:214-215`) é ambíguo: o nosso número 15 casa tanto com "15" quanto com "115".
2. **Dois registros do mesmo nosso número no mesmo arquivo: o segundo é descartado.** O `get_or_create` usa a chave (arquivo, nosso_numero) (`cnab_service.py:1000-1016`). Na sonda, ENTRADA seguida de LIQUIDAÇÃO deixou a parcela sem pagamento, e o arquivo ainda ficou como PROCESSADO, com 2 de 2.
3. **Reprocessar um arquivo com status ERRO não tenta de novo os itens que falharam, e mesmo assim marca o arquivo como PROCESSADO.** Os itens já existentes caem no `continue` (`:1014-1016`) e o erro deles não entra na contagem. Na sonda o resultado foi `registros_erro=0`, status PROCESSADO, e a parcela continuou sem pagamento.
4. **O indicador "Boletos Liquidados" e a taxa de sucesso contam rejeições e entradas.** Ele soma `registros_processados` (`views.py:2565-2575`). Na sonda, um retorno com três rejeições ficou PROCESSADO ("Concluído"), com taxa de sucesso de 100%.
5. **Uma liquidação de qualquer valor quita a parcela inteira, sem apontar divergência.** O código usa `validar_minimo=False` (`models.py:3068-3087`). Isso depende da decisão sobre pagamento parcial.

**Depende de decisão:**
- Como tratar liquidação com valor diferente do título (crédito, parcial ou estorno), ligada à HU-04.
- Se o reprocessamento será por item ou por arquivo.
- O que fazer quando o banco liquida uma parcela que já está paga.
- Status para "baixa" (o código usa BAIXADO; a RN-04 da HU fala em CANCELADO).

**Esforço estimado para atender a UX:** G. Exige ler o motivo do banco, criar a ação indicada e o reprocessamento por item.

---

### HU-17 — Renegociação

**Proposta de UX**

| Item | Situação | Evidência |
|---|---|---|
| Avisar que juros e multa serão zerados | Atendido | `templates/financeiro/renegociar_parcelas.html:22-29` |
| Destacar os valores dispensados | Parcial | A coluna "Juros + Multa" (`:71-74`) mostra os campos gravados na parcela, que podem estar desatualizados. Não há total dispensado. |
| Comparar o total antes e depois | Ausente | Nenhuma soma nem tela intermediária. |
| Comparar vencimentos antes e depois | Parcial | Mostra o vencimento atual e um campo para a nova data (`:67`, `:76`), sem colocar lado a lado. |
| Mostrar as parcelas afetadas | Parcial | Só a lista de seleção, sem resumo. |
| Mostrar os boletos afetados | Ausente | Não há coluna de status do boleto, e a view não mexe no boleto (`views.py:9114-9116`). |
| Prévia antes de confirmar | Ausente | O formulário faz POST direto e grava (`html:32`, `:116`; `views.py:9058-9128`). O simulador de antecipação já tem o padrão preview/aplicar (`views.py:8866-8868`). |
| Cancelar sem alterar o contrato | Atendido | O link "Cancelar" (`html:119-121`) funciona porque nada é gravado antes do POST. |

**Aceite de UX executável hoje:** Parcial. Cancelar funciona, mas não existe uma prévia para cancelar. O valor dispensado não é identificável de forma confiável.

**Cenário funcional**
- **Cancelar:** como não há prévia, o cronograma fica intacto.
- **Confirmar:** altera `valor_atual` e `data_vencimento` na própria parcela, dentro de uma transação. Não cria parcelas novas, então não há soma em dobro no saldo (`contratos/models.py:1090-1096`). Porém, em contrato SAC o saldo usa `amortizacao`, e o desconto em `valor_atual` não aparece no saldo.
- **Testes:** só abertura da tela e isolamento. `tests/test_smoke.py::TestSmokeFinanceiroParcelas::test_renegociar_parcelas` testa o GET, e `tests/unit/test_revisao_hus_regressao.py::TestIsolamentoAcesso::test_usuario_de_outra_imobiliaria_nao_ve_contrato` testa o 403. O isolamento vem do middleware, por `contrato_id`, e funciona. Não há nenhum teste do POST.

**Bugs**
1. **A dispensa de juros e multa não se sustenta quando só o valor muda.** O vencimento antigo é mantido e os encargos voltam a ser calculados a partir dele: no pagamento (`financeiro/models.py:668-675`) e na tarefa diária (`financeiro/tasks.py:150-171`). Na sonda, a parcela renegociada para R$ 8.000 ficou com juros e multa zerados na gravação, mas `calcular_juros_multa(hoje)` já devolve cerca de R$ 1.573 + R$ 160. A mensagem "Juros e multa foram zerados" (`views.py:9125`) fica falsa.
2. **O boleto já emitido continua com o valor e o vencimento antigos.** Na sonda, o status seguiu GERADO com o mesmo nosso número (RN-04; já registrado em `README.md:318`).
3. **Não há auditoria nem registro de antes e depois** (CA-4; já está em `ROADMAP.md:51`).
4. **Cliente e servidor discordam sobre a data de hoje.** O formulário aceita hoje (`min=hoje` em `html:78`, checagem `data < hoje` em `:207`), mas o servidor exige data futura (`views.py:9085`). Na sonda o POST foi recusado. O redirecionamento para o contrato (`:9128`) descarta tudo o que foi preenchido.

**Depende de decisão:**
- Substituição do boleto (já em aberto).
- Se renegociar altera a parcela ou cria um cronograma novo vinculado ao antigo.
- Se o desconto reduz o principal (amortização no SAC) ou só os encargos.
- Se a dispensa de encargos exige mover o vencimento.
- Quem tem permissão para renegociar.

**Esforço estimado para atender a UX:** G. Exige prévia, modelo de auditoria e regra do boleto.

---

### HU-18 — Painel e relatórios

**Proposta de UX**

| Item | Situação | Evidência |
|---|---|---|
| Separar tarefas operacionais, valores financeiros e tendências | Parcial | O painel geral mistura cadastros, parcelas, boletos e IA (`templates/core/dashboard.html:16-268`). O painel financeiro mistura lotes, contratos e arrecadação (`financeiro/dashboard.html:80-172`). Só o painel por imobiliária tem seções separadas (`dashboard_imobiliaria.html:46`, `:86`, `:274`). |
| Mostrar o período | Parcial | Há os cards "Mes Atual", "Mes Passado" etc. (`financeiro/dashboard.html:179-264`), sem datas explícitas. "Mês atual" vai só até hoje (`views.py:207-209`). |
| Mostrar a fórmula | Ausente | Nenhum tooltip ou legenda. "Em Atraso" usa só `valor_atual` (`views.py:189`), enquanto o relatório usa valor + juros + multa − desconto (`relatorio_service.py:151`, `:182`). |
| Mostrar a hora da atualização | Ausente | O painel geral usa cache de 5 minutos sem informar (`core/views.py:211-260`). O relatório tem `data_geracao` (`relatorio_service.py:191`), mas o template não mostra. |
| Filtro de competência | Ausente | Os painéis só filtram por imobiliária (`financeiro/dashboard.html:66-75`), e o painel geral nem isso. Os relatórios têm `data_inicio`/`data_fim`, não competência. |
| Preservar os filtros ao abrir os detalhes | Parcial | O "Voltar" do detalhe da parcela usa o HTTP_REFERER (`views.py:101-109`, `:729`). O card "Em Atraso" não tem link (`financeiro/dashboard.html:144-153`). O link de vencidas do painel geral leva só `?status=vencidas` (`core/dashboard.html:48`). |

**Aceite de UX executável hoje:** Não. O valor vencido do painel financeiro não abre nada. O do painel geral abre a lista, mas sem imobiliária nem competência para onde voltar.

**Cenário funcional:** painel, relatório e exportação não fecham entre si com os mesmos filtros.
- **"Em atraso":** a sonda mostrou R$ 7.500 no painel contra R$ 7.750 no relatório, por causa das fórmulas diferentes.
- **"Arrecadação Mês":** o painel financeiro filtra pela data de vencimento e só até hoje (`views.py:282-291`); o painel geral filtra pela data de pagamento (`core/views.py:230`).
- **Exportação × tela:** a exportação ignora o `status` da posição de contratos e a `imobiliaria` da previsão de reajustes, que a tela aplica depois da consulta (`views.py:6505-6509`, `:6547-6551` contra `:6616-6621`).
- **Arredondamento:** juros e totais do relatório saem sem arredondamento (sonda: `99.9999…`).
- **Testes:** `tests/unit/test_revisao_hus_regressao.py::TestRelatoriosPorTenant::test_exportacao_nao_traz_contrato_de_outra_imobiliaria` e `tests/unit/financeiro/test_isolamento_imobiliarias.py::TestRelatoriosFiltrosIsolamento`. Não há teste que compare painel, relatório e exportação, nem teste de escopo dos painéis.

**Bugs**
1. **Painel geral, painel financeiro e lista de parcelas mostram dados de todas as imobiliárias** (sem o escopo do #332):
   - `core/views.py:215-279` faz consultas sem filtro de imobiliária, e o cache tem chave global (`:211`).
   - `DashboardFinanceiroView` (`views.py:122-139`) lista e aceita qualquer `?imobiliaria=`.
   - `listar_parcelas` (`views.py:537-547`) não filtra parcelas, compradores nem contas.
   - Na sonda, um usuário só da imobiliária A viu as parcelas vencidas de A e de B nas três telas, e abriu `?imobiliaria=B` com R$ 7.500.
   - O middleware só olha parâmetros da rota, não a querystring (`core/middleware.py:152-170`).
2. **Os totais dos relatórios "A pagar" e "Pagas" aparecem vazios.** Os templates leem `relatorio.totalizadores`, mas o serviço devolve `totalizador` (`relatorio_service.py:194`, `:269` contra `prestacoes_a_pagar.html:67` e `prestacoes_pagas.html:63`). Renderizado com 12 parcelas em aberto, a tela mostrou "Parcelas" sem número e R$ 0,00 em todos os valores.
3. **As divergências de fórmula e de filtro entre painel, relatório e exportação** descritas no cenário acima.
4. **O parâmetro `apenas_vencidas` é lido e ignorado** (`views.py:6375`); nunca vira `filtro.status`. Impacto baixo, porque o template não tem esse campo.

**Depende de decisão:**
- O dicionário dos indicadores (fórmula de "vencido" com ou sem encargos, data base de "recebido", arredondamento), junto com a HU-26.
- A definição de competência: mês de vencimento ou de pagamento.
- O que cada perfil vê no painel geral.

**Esforço estimado para atender a UX:** M. Corrigir o escopo e os totais é rápido; a reorganização, as legendas e o filtro de competência ficam entre view e template.

---

### Bugs do grupo, por gravidade

1. **Vazamento entre imobiliárias, em duas frentes.**
   - O retorno CNAB pode quitar parcela de outra imobiliária pelo fallback global do nosso número (HU-16, `cnab_service.py:212-216`).
   - Painel geral, painel financeiro e lista de parcelas mostram e totalizam dados de todas as imobiliárias para qualquer usuário interno (HU-18, `core/views.py:215-279`, `financeiro/views.py:122-139` e `:537-547`).
2. **Pagamento perdido no retorno.** Um retorno com dois registros do mesmo nosso número descarta o segundo, inclusive uma liquidação, e marca o arquivo como PROCESSADO (HU-16).
3. **Status falso no reprocessamento.** Reprocessar um retorno com status ERRO não refaz os itens que falharam e mesmo assim marca PROCESSADO (HU-16).
4. **Dispensa de encargos não se sustenta.** Ao renegociar só o valor, juros e multa voltam no pagamento e na tarefa diária. O boleto também fica com o valor e o vencimento antigos (HU-17).
5. **Totais dos relatórios aparecem vazios ou zerados** em "A pagar" e "Pagas", porque o template procura `totalizadores` e o serviço devolve `totalizador` (HU-18).
6. **"Boletos Liquidados" e a taxa de sucesso contam rejeições** (HU-16). E os números de "em atraso", "recebido no mês" e da exportação divergem entre painel e relatório (HU-18).
7. **Data de hoje recusada.** A renegociação aceita a data de hoje no formulário, mas o servidor recusa e a tela perde o que foi preenchido (HU-17).

### HU-19 — WhatsApp

**Proposta de UX**
| Item | Situação | Evidência |
|---|---|---|
| Informar que a conversa aguarda atendimento | Ausente | `notificacoes/whatsapp_bot.py:715-744`: `_chamar_atendente` só manda "Solicitação enviada!" e um e-mail. Não muda o estado nem grava a solicitação. `notificacoes/models.py:629-643` não tem estado de atendimento. |
| Informar que um atendente assumiu a conversa | Ausente | Não há campo, estado ou tela de "assumido" no model nem no admin (`notificacoes/admin.py:262-282`). |
| Voltar ao menu | Parcial | `whatsapp_bot.py:73,131-140`: "menu", "oi" e "início" reiniciam em qualquer estado. Na seleção, "0" volta (`483-486`). "voltar", "cancelar" e "sair" (RN-01) não estão na lista. No menu, "0" chama o atendente (`406`). |
| Escolher o contrato | Ausente | `_parcelas_abertas` (`838-846`) junta as 5 primeiras parcelas de todos os contratos. A lista mostra só "Parcela N" (`446`, `585`). O resumo mostra `Contrato #{pk}` em vez do número do contrato (`701`). |
| Reutilizar respostas já dadas | Parcial | O comprador fica salvo na sessão. Quando a sessão expira, volta para INICIO (`116-118`) e `_fluxo_identificacao` tenta de novo pelo telefone (`326-341`). Quem foi identificado por CPF (número compartilhado) precisa informar o CPF outra vez. |

**Aceite de UX executável hoje:** Não. Não existe "solicitação" para contar, e o comprador não vê qual contrato escolheu.

**Cenário funcional:** pedir atendente duas vezes envia duas respostas e dois e-mails. Não grava solicitação. A sessão continua em MENU e o bot segue respondendo normalmente (testado: depois do "0", a opção "4" devolveu o resumo). O critério 23 da HU ("pausa o bot") não é cumprido. Teste: nenhum no repo (`tests/unit/notificacoes/test_whatsapp_bot.py` não cobre a opção 0).

**Bugs:**
1. **Mensagem interna enviada ao comprador e comprovante some da fila.** `_registrar_comprovante` cria uma `Notificacao` do tipo WHATSAPP, com status PENDENTE e destinatário igual ao número do comprador (`whatsapp_bot.py:624-635`). O cron `processar_fila_notificacoes` (`core/tasks.py:804,816`, chamado por `task_run_all:922`) envia esse texto ao comprador: "Comprador X enviou comprovante… Confirme o pagamento no admin." Depois marca como ENVIADA, e o comprovante sai da fila `ComprovantePendenteAdmin`, que filtra só PENDENTE (`admin.py:296-302`). Confirmado em teste.
2. O arquivo do comprovante não é baixado nem gravado. O critério 16 pede `HistoricoPagamento.comprovante`, mas o bot só cria a `Notificacao` (`613-662`) e ainda responde "Comprovante recebido!".
3. Atendente sem pausa nem deduplicação (descrito acima).
4. Menor: com IA ativa, uma intenção desconhecida vira chamada de atendente (`215`, `get(intent, '0')`).

**Depende de decisão:** quem assume a conversa e em qual tela (não há perfil nem tela de atendente); prazo e encerramento do atendimento humano; se o bot volta sozinho ao fim.

**Esforço estimado:** G (estado novo, registro de solicitação e tela de atendimento).

### HU-20 — Notificações

**Proposta de UX**
| Item | Situação | Evidência |
|---|---|---|
| Esconder nomes internos | Ausente | `templates/notificacoes/regras_notificacao.html:103-108` mostra `settings.py`, `NOTIFICACAO_DIAS_ANTECEDENCIA` e `NOTIFICACAO_DIAS_INADIMPLENCIA`. A linha `98` mostra `POST /api/tasks/run-all/`. `configuracoes.html:130` mostra `%%NOMECOMPRADOR%%`. |
| Agenda em dias antes/depois do vencimento | Parcial | A tabela da régua mostra Gatilho, `D-n`/`D+n` e Canal (`regras_notificacao.html:42-62`). Não há linha do tempo. |
| Canal | Atendido | `regras_notificacao.html:54-61` e `_regra_form_fields.html` |
| Situação da parcela | Ausente | A regra só tem ANTES/APÓS (`models.py:285-288`). `_processar_regra` filtra `pago=False, NORMAL` (`core/tasks.py:351-353`). |
| Prévia | Parcial | Existe prévia do template (`template_list.html:116,151`, rota `preview_template`). Não existe prévia da regra com uma parcela real. |
| Teste | Parcial | Testa a conexão do canal (`notificacoes/urls.py:31,38`). Não envia um teste da regra. |
| Estimativa de destinatários / próxima mensagem | Ausente | Nenhum cálculo em `listar_regras_notificacao` (`views.py:894-905`). |
| Entregue × falha | Atendido | `painel_mensagens.html:277-283,368` (`status_entrega`) e `listar.html:155-188` (Erro, com botão Reenviar). |

**Aceite de UX executável hoje:** Não. Nenhuma tela mostra quando sai a próxima mensagem nem para quantos destinatários.

**Cenário funcional:**
- Canal desabilitado no comprador (`notificar_*` falso): é pulado, sem registro (`_get_destinatario`, `core/tasks.py:299-317`).
- Envio com sucesso fica ENVIADA e não se repete no mesmo dia.
- Falha fica ERRO (`models.py:277-282`). Como a deduplicação só considera PENDENTE e ENVIADA (`core/tasks.py:362-371`, `186-189`), a falha é repetida ao reprocessar. Confirmado em teste: na 2ª rodada houve um envio, na 3ª nenhum, e ficaram os registros `[ENVIADA, ERRO]`.
- Não há noção de falha "elegível": qualquer erro, até endereço inválido, é tentado de novo a cada execução do dia, sem limite (a fila tem `MAX_TENTATIVAS`, este fluxo não).
- Teste: `tests/unit/core/test_notificacoes_tasks.py::TestN01Vencimento::test_deduplicacao_no_mesmo_dia` e `::test_comprador_notificar_email_false_ignorado`. Não há teste para repetição de falha.

**Bugs:**
1. **Os dias configurados na tela não valem.** `configuracoes_sistema.html:417-436` grava `NOTIFICACAO_DIAS_*` no ParametroSistema. O envio lê `settings` (`core/tasks.py:477,602`). `NOTIFICACAO_EMAIL_AO_GERAR_BOLETO` não é lido em lugar nenhum.
2. **Contrato cancelado continua recebendo cobrança.** `_processar_regra` e `enviar_inadimplentes_sync` não filtram o status do contrato (`core/tasks.py:351-353,605-609`). Confirmado: saiu e-mail de inadimplência para contrato CANCELADO.
3. **Régua e histórico sem isolamento por imobiliária.** `RegraNotificacao` não tem imobiliária (`models.py:569-610`), mas a HU pede régua por imobiliária. As rotas de criar, editar, excluir e alternar regra exigem só login (`views.py:908-990`). O histórico lista tudo de todas as imobiliárias (`views.py:34`, `1030`). O middleware não cobre o namespace `notificacoes`.

**Depende de decisão:** régua por imobiliária ou global; política de nova tentativa (quantas vezes, quais erros contam como permanentes); se o padrão vem da tela ou do `settings`.

**Esforço estimado:** M para a tela (agenda, estimativa, textos). G se a régua passar a ser por imobiliária.

### HU-21 — Portal do comprador

**Proposta de UX**
| Item | Situação | Evidência |
|---|---|---|
| Navegação inferior | Atendido | `portal_base.html:376-396` |
| Destacar a próxima obrigação (contrato e vencimento) | Parcial | `dashboard.html:45-74` lista "Próximas Parcelas" com contrato, vencimento e valor, mas sem destaque para uma única obrigação e sem botão de ação. |
| Priorizar o atraso | Parcial | Há banner (`dashboard.html:15-23`), mas a lista "Em Atraso" (`76-98`) fica abaixo de "Próximas". O valor mostrado é `valor_atual`, sem encargos (`93`). |
| Meios válidos de pagamento | Parcial | Só PDF ou 2ª via (`meus_boletos.html:88-104`). Linha digitável e Pix não aparecem em nenhum template do portal. A API `api_portal_linha_digitavel` existe (`views.py:1113`) e nenhum template a usa. |
| Separar boletos por contrato | Parcial | Cada item mostra o número do contrato (`meus_boletos.html:71`). A view aceita `?contrato=` (`views.py:392,399-400`), mas não há seletor na tela e os filtros de status descartam esse parâmetro (`34-55`). |
| Acompanhar comprovantes | Parcial | O envio existe (`views.py:1161-1213`) e a situação, com motivo da recusa, aparece em Histórico (`historico_unificado.html:53-65`). A lista de boletos não indica comprovante em análise e continua oferecendo "Enviar Comprovante" (`meus_boletos.html:105-110`). |

**Aceite de UX executável hoje:** Parcial. Dá para achar o boleto pelo número do contrato e ver a situação do comprovante em Histórico, mas não dá para filtrar por contrato nem ver a situação na lista de boletos.

**Cenário funcional:** o primeiro acesso cria o usuário e o `AcessoComprador` (`views.py:81-151`). A recuperação manda link assinado de 1 hora, que fica inválido depois da troca de senha (`591-668`). O login volta a mostrar os mesmos contratos. Confirmado em teste: `['CTR-A1','CTR-A2']` antes e depois, 1 usuário, 1 `AcessoComprador`, 0 `AcessoUsuario`. A separação comprador × equipe está garantida por `IsolamentoAcessoMiddleware` (`core/middleware.py:106-155`) e por `AcessoUsuario.clean` (`core/models.py:1585`). Teste: `tests/unit/portal_comprador/test_auth.py::TestEsqueciSenha::test_redefinir_senha_post_sucesso` e `tests/unit/portal_comprador/test_esqueci_senha.py::TestEsqueciSenhaRespostaNeutra`. Não há teste de ponta a ponta do cenário.

**Bugs:**
1. **Contrato cancelado aparece como dívida no portal.** O painel e os boletos não filtram o status do contrato (`views.py:236-238`, `395-397`), e a 2ª via também não (`_parcela_segunda_via_do_comprador`, `1006-1027`). O comprador vê o banner de atraso e consegue emitir 2ª via e enviar comprovante de um contrato que a operação trata como não cobrável (`financeiro/views.py:3196-3198`). Confirmado em teste.
2. **CPF repetido esconde contratos.** `Comprador.cpf` não é único (`core/models.py:1268`, Meta `1462-1471`). O auto-cadastro usa `.first()` (`forms.py:100-114`), então um mesmo CPF cadastrado em duas imobiliárias só mostra os contratos de um dos registros. Confirmado: só apareceu `CTR-I2`.

**Depende de decisão:** se o CPF identifica uma pessoa única entre imobiliárias (unificar os registros); quais meios de pagamento exibir (Pix depende de convênio).

**Esforço estimado:** M.

### HU-22 — Mapa de lotes

**Proposta de UX**
| Item | Situação | Evidência |
|---|---|---|
| Legenda textual | Atendido | `imovel_list.html:614-625` (texto com bolinha colorida). Marcadores com ✓/✗ (`382-384`). Selo "Disponível" na lista (`127-128`). |
| Lista sincronizada com o mapa | Ausente | Os filtros do mapa são só JS (`imovel_list.html:233-249`, `446-448`, `577-579`) e não afetam a lista, que é paginada no servidor com filtros próprios (`core/views.py:1257-1278`). O mapa também ignora busca e imobiliária, porque usa `ativos` (`1282`, `1291-1296`). |
| Busca por quadra e lote | Parcial | A busca textual em `identificacao`, `loteamento`, `cidade` e `bairro` existe só na lista (`views.py:1261-1268`). Não há campos quadra/lote no modelo nem busca no mapa. |
| Filtros de área e preço | Ausente | Não existem. |
| Identificar lotes sem coordenadas | Parcial | Só o selo "Geolocalizado" para quem tem coordenadas (`imovel_list.html:169-173`) e o contador "No Mapa: N" (`94`). Não há marcação nem filtro de "sem coordenadas", nem na página do loteamento. |
| Preservar filtros ao trocar de visão | Ausente | A aba sempre reabre em Lista. O seletor de imobiliária troca a URL inteira e perde a busca (`imovel_list.html:77`). No loteamento, o filtro da lista recarrega a página e o mapa continua mostrando todos os lotes (`views.py:1449-1460`). |
| Negar localização | Atendido | `imovel_list.html:680-727` mostra alerta e o mapa continua funcionando. |

**Aceite de UX executável hoje:** Parcial. Dá para negar a localização e achar o lote pela busca da lista, mas os filtros não passam de uma visão para a outra e os lotes sem coordenadas não são sinalizados.

**Cenário funcional:** ao filtrar loteamento e situação no mapa e passar para a Lista, os itens e as quantidades da lista não mudam (outra fonte, paginada de 20 em 20). Voltando ao mapa, os filtros JS continuam na memória. Os identificadores e as quantidades divergem. Para a HU revisada isso é ausência de função, não bug. Teste: `tests/unit/core/test_imoveis_mapa_escopo.py::TestMapaImoveisEscopo::test_lista_e_mapa_so_com_imoveis_do_usuario` cobre só o escopo, não a sincronização.

**Bug (isolamento, fora do que o #334 corrigiu):** `ImovelUpdateView.get_queryset` retorna `Imovel.objects.filter(ativo=True)` (`views.py:1374-1375`). `ImovelDeleteView` (`1395-1405`) e `api_poligono_imovel` GET (`2623`) também não limitam ao escopo, e o middleware não resolve rotas `imoveis/<pk>` (`core/middleware.py:239-242`). Confirmado: um usuário da imobiliária A abriu a edição (200), leu o polígono (200) e **desativou** (302) um imóvel da imobiliária B. Menor: o overlay do loteamento é buscado só pelo nome (`views.py:1322,1463,2672`), então um nome igual em outra imobiliária exibe a planta errada.

**Depende de decisão:** se quadra e lote viram campos próprios; se os filtros passam a ser no servidor (o RN-04 da HU diz "exclusivamente client-side").

**Esforço estimado:** M.

### Bugs do grupo, em ordem de gravidade

1. **HU-22:** usuário de uma imobiliária edita e desativa imóveis de outra, e lê os polígonos delas (`core/views.py:1374-1375,1395-1405,2623`).
2. **HU-19:** o aviso interno de comprovante é enviado pelo cron ao WhatsApp do próprio comprador e o comprovante some da fila de revisão (`whatsapp_bot.py:624-635` + `core/tasks.py:804,816`). Além disso, o arquivo do comprovante nunca é gravado.
3. **HU-20 e HU-21:** contrato cancelado continua sendo cobrado por e-mail e aparece como atrasado no portal, com 2ª via disponível (`core/tasks.py:351-353,605-609`; `portal_comprador/views.py:236-238,395-397,1006-1027`).
4. **HU-20:** os dias de aviso e de inadimplência editados na tela não têm efeito, porque o envio lê `settings` (`core/tasks.py:477,602`).
5. **HU-20:** régua global editável por qualquer usuário logado e histórico de notificações sem isolamento por imobiliária (`notificacoes/views.py:34,908-990,1030`).
6. **HU-19:** pedir atendente não pausa o bot nem evita solicitação repetida (`whatsapp_bot.py:715-744`).
7. **HU-21:** CPF repetido em dois cadastros faz o portal mostrar só os contratos de um deles (`portal_comprador/forms.py:100-114`).

### HU-23 — Remessa e retorno mensal
**Proposta de UX**
| Item | Situação | Evidência |
|---|---|---|
| Localizar contas em carteiras grandes | Ausente | `templates/financeiro/cnab/remessa_painel.html:50-71`: só filtra imobiliária, mês e ano. Os cards de conta (`:184-209`) não têm busca nem filtro por banco ou conta. |
| Conferir o banco detectado no retorno | Ausente | `financeiro/services/cnab_service.py:866-873` só detecta o layout, pelo tamanho da linha. O banco vem do card que o usuário escolhe (`:875-876`). O código do banco no cabeçalho do arquivo não é lido. |
| Distinguir arquivos gerados, baixados, enviados e confirmados | Parcial | `estado_ui` (`financeiro/models.py:2657-2666`) e os selos (`remessa_painel.html:253-260`) cobrem Gerado, Baixado e Enviado. O estado "confirmado" (PROCESSADO) nunca acontece: `marcar_processado` (`models.py:2695`) não é chamado em lugar nenhum. |
| Agrupar pendências (rejeições) | Ausente | O retorno mostra só o total de rejeições do mês (`views.py:2577-2580`). O histórico mostra apenas processados/erros (`retorno_painel.html:184-188`), e a rejeição conta como "processada" (`models.py:3113-3128`). Não há agrupamento por conta. |

**Aceite de UX executável hoje:** Não. Não existe contagem de rejeições por conta, então seria preciso abrir o detalhe de cada retorno. A parte "preservar as demais" funciona: a geração é independente por conta.

**Cenário funcional:**
- **O que o código faz hoje:**
  - "Gerar todos" percorre conta a conta (`cnab_service.py:1234-1281`). A conta que falha vai para `erros`, e só as contas bem-sucedidas passam a REGISTRADO.
  - A resposta é 200, com `arquivos` e `erros` (`views.py:2425-2439`), e a tela mostra os avisos depois do reload (`remessa_painel.html:356-364`).
  - O card da conta pendente continua na tela para repetir a geração.
  - Uma rejeição devolve o boleto a GERADO e marca o item como REJEITADO.
- **Testes:** `tests/unit/financeiro/test_hu23_remessa_painel.py::TestGerarPorEscopo::test_lote_parcial_reprocessa_apenas_pendentes` e `::TestRejeicaoCNAB::test_rejeicao_devolve_boleto_para_gerado_e_reinclui`.
- **Bugs:**
  1. **O retorno mistura contas e imobiliárias.** Quando o nosso número não existe na conta escolhida, `_buscar_parcela_por_nosso_numero` cai numa busca global (`cnab_service.py:211-216`, com `endswith`). Um .ret enviado na conta A baixa ou rejeita um boleto da Imobiliária B. O #331 restringiu só a conta do upload, não essa busca.
  2. **Reimportar o mesmo .ret duplica o efeito.** Cada upload cria um `ArquivoRetorno` novo (`views.py:2639-2646`). O `get_or_create` só deduplica dentro do mesmo arquivo (`cnab_service.py:1000`), e a rejeição não tem proteção. Depois que o boleto é reincluído, reimportar o arquivo antigo marca o item **novo** como REJEITADO e devolve o boleto a GERADO.
  3. **A remessa nunca vira PROCESSADO.** Mesmo com todos os boletos liquidados, ela fica ENVIADO para sempre. O card de upload de retorno não some (`views.py:2583-2593`), e isso trava a HU-25.
  4. **O aviso "Remessa concluída" aparece cedo demais.** Ele surge com uma conta enviada e outra ainda GERADO, porque `mes_concluido = elegíveis==0 and enviadas>0` (`views.py:2298-2310`). Esse cálculo também ignora os filtros de imobiliária e de mês.

**Depende de decisão:**
- O que conta como "confirmado": quando a remessa passa a PROCESSADO, inclusive com liquidação parcial.
- O que fazer com .ret reimportado: bloquear por hash ou nome, ou só avisar.
- Se o banco divergente no cabeçalho bloqueia o upload ou só alerta.

**Esforço estimado para atender a UX:** G

---

### HU-24 — Geração mensal
**Proposta de UX**
| Item | Situação | Evidência |
|---|---|---|
| Imobiliária, mês e conta em destaque | Parcial | Imobiliária e mês/ano no filtro (`templates/financeiro/boletos/geracao_painel.html:44-69`). A conta não aparece. A geração usa sempre a conta principal (`views.py:2851-2854`). |
| Recolher opções avançadas | Ausente | "Qtde. por contrato" fica no filtro principal (`:63-66`). Quantidade, tipo e intermediárias ficam sempre abertos no modal (`:217-234`). |
| Mostrar exclusões e valor antes de confirmar | Parcial | Os KPIs da página mostram a gerar, valor e bloqueados (`:72-100`). O modal não repete nada disso, e não há total de "já gerados" da competência: `ja_gerados` é do contrato inteiro (`geracao_boletos_service.py:159-162`). |
| Botão com o efeito ("Gerar 288 boletos") | Ausente | Rótulos fixos: "Gerar Boletos" (`:37-39`) e "Confirmar Geração" (`:238-240`). |

**Aceite de UX executável hoje:** Parcial. O KPI "A Gerar" chega a 288 com quantidade 1 e competência definida, mas o botão não mostra o número. Os bloqueados contam 1 por contrato, por causa da regra em cascata (`:93`).

**Cenário funcional:**
- **O que o código faz hoje:** na confirmação, o POST resolve tudo de novo a partir do banco (`views.py:2779-2796`). Uma parcela paga ou gerada nesse meio-tempo sai sem aviso. A resposta (`:3002-3014`) não tem campo de "ignorados" nem de diferença em relação à prévia, e não há trava contra dois cliques simultâneos.
- **Teste:** sem teste para a mudança entre prévia e confirmação. Há testes relacionados em `test_correcoes_ciclo_cobranca.py::TestCompetenciaGeracao::*`.
- **Bug:** a conta do boleto é sempre a principal da imobiliária (`views.py:2852`, repassada em `:2888`). Isso sobrepõe a conta vinculada à parcela, contra o RN-11 da HU ("conta da parcela, ou a principal se não houver").

**Depende de decisão:**
- Se uma diferença entre prévia e confirmação bloqueia a geração ou só informa.
- Qual conta usar: a da parcela (RN-11) ou a principal (como o código faz).

**Esforço estimado para atender a UX:** M

---

### HU-25 — Cobrança do mês
**Proposta de UX**
| Item | Situação | Evidência |
|---|---|---|
| Destacar "Continuar cobrança do mês" | Parcial | O passo recomendado ganha cor e borda (`templates/financeiro/cobranca/hub.html:95,142-148`). Mas o botão principal é fixo, "Gerar boletos do mês e preparar remessa" (`:44-47`), mesmo com o passo 1 já concluído. |
| Mostrar a tarefa pendente | Parcial | Há contadores por passo (`:101,112,123`). Não há texto dizendo qual é a próxima tarefa. |
| Progresso por conta | Ausente | Só totais (`views.py:3067,3091`). Nenhuma lista por conta. |
| Diferenciar API e envio de arquivo | Parcial | Há o contador `a_conciliar_api` (`views.py:3100-3103`, `hub.html:85,124`). Os passos 1 e 2 não separam API de arquivo. |

**Aceite de UX executável hoje:** Não. O passo 3 nunca conclui (ver HU-23, bug 3), e a lista de contas que ainda exigem retorno não é confiável, porque contas já conciliadas continuam nela.

**Cenário funcional:**
- **O que o código faz hoje:**
  - Contas C6/Sicoob ficam fora da remessa (`cnab_service.py:1094-1097`) e do contador de conciliação por arquivo. Só a conta CNAB exige arquivo.
  - Uma baixa CNAB entra uma vez: `get_or_create` por item do retorno, com proteção para parcela já paga (`models.py:3061-3104`).
  - Na geração em massa, a conta usada é sempre a principal. CNAB e API na mesma imobiliária só se misturam com contas em imobiliárias diferentes.
- **Testes:** `tests/unit/financeiro/test_hu25_26_boleto_api.py::TestHu25ContadorApi::test_hub_separa_conciliacao_api_do_cnab` e `test_correcoes_ciclo_cobranca.py::TestHubRemessaNaoEnviada::*`.
- **Bugs:**
  1. **O passo 1 ignora a competência.** `obter_conferencia` é chamado sem mês e ano (`views.py:3048-3051`).
  2. **O botão encadeado não envia mês e ano** (`hub.html:194`). Ele gera as "próximas pendentes" de qualquer mês, apesar do texto "Filtros aplicados aos 4 passos" (`:71`).
  3. **O passo 3 conta toda remessa ENVIADO, sem competência** (`views.py:3086-3091`). Com o bug 3 da HU-23, o ciclo nunca chega a 100% e o aviso de conclusão nunca aparece.

**Depende de decisão:** quando o passo 3 é "concluído": por remessa ou por boleto, e se há prazo-limite para o retorno.

**Esforço estimado para atender a UX:** M

---

### HU-26 — Conciliação
**Proposta de UX**
| Item | Situação | Evidência |
|---|---|---|
| Separar "Fechamento mensal", "Movimentação financeira" e "Carteira em aberto" | Parcial | Os dados já estão separados nas views (`views.py:3344-3361`). Na tela, porém, estão misturados numa única linha de KPIs sem títulos (`templates/financeiro/cobranca/conciliacao_saude.html:50-61`). "Vencido" é um número da carteira, mas aparece junto dos números da competência. |
| Exibir data de corte | Atendido | `:56` ("até dd/mm"). |
| Exibir a fórmula | Parcial | `:56` mostra "R$ X de R$ Y". Não diz o que entra no numerador e no denominador. |
| Exibir as parcelas de origem | Ausente | A tabela é da carteira inteira, todos os vencimentos (`views.py:3374-3377`, `:89-90`). Não há lista dos títulos da competência. |
| Trocar "Aging" por "Tempo de atraso" | Ausente | `:76` e os rótulos em `:158`. |

**Aceite de UX executável hoje:** Parcial.
- Funciona: os 80% saem corretos mesmo com títulos futuros, e "Sem títulos" aparece diferente de 0% (`:53`).
- Falta: a explicação, porque a tela não mostra fórmula nem lista de títulos de origem.

**Cenário funcional:**
- **O que o código faz hoje:** o percentual usa só os títulos com vencimento no mês, com data de corte (`views.py:3169-3227`). As faixas de atraso não se sobrepõem: 0 dias = a vencer, 30 → 1–30, 60 → 31–60, 61 → 61+ (`:3307-3318`).
- **Testes:** `tests/unit/financeiro/test_hu26_indicador_competencia.py::TestIndicadorCompetencia::test_cenario_revisao_80_por_cento` e `::TestAgingSemSobreposicao::test_faixas_0_1_30_31_60_61`.
- **Bug:** a faixa de atraso não bate com a tabela filtrada.
  - As faixas incluem parcelas vencidas sem boleto (`views.py:3288-3297`, vindo do #336).
  - A tabela usa só boletos emitidos (`:3374`). Ao clicar numa faixa, aparecem menos linhas que o contador.
  - A tabela e o CSV param em 100 linhas.

**Depende de decisão:** se o tempo de atraso e o "Vencido" usam o valor com encargos (RN-04 da HU) ou `valor_atual`, como o código faz.

**Esforço estimado para atender a UX:** M

---

### HU-27 — Menu e navegação
**Proposta de UX**
| Item | Situação | Evidência |
|---|---|---|
| Manter Cobrança separada de Financeiro | Atendido | `templates/base.html:116-131,182-206`. |
| Atalhos por perfil | Ausente | Só os itens de administração dependem do perfil (`:69,81,223,244`). A página inicial é genérica (`core/views.py:167-192`). |
| Busca por contrato, comprador e parcela | Parcial | Ctrl+K e "/" funcionam (`base.html:793-860`). A busca cobre contrato, comprador e imóvel (`core/views.py:2467-2522`), mas não parcela nem telas. |
| Recentes e favoritos no celular | Ausente | Não existem. |

**Aceite de UX executável hoje:** Não. A busca não retorna telas: "Cobrança" dá 0 resultados, confirmado pelo teste de sondagem.

**Cenário funcional:**
- **O que o código faz hoje:** desktop e celular levam ao mesmo destino, `cobranca_hub` (`base.html:40` e `:183`). O item "Usuários" segue o perfil da HU-28 (`:69,223`, igual a `pode_gerenciar_usuarios`, `core/models.py:1649-1660`).
- **Divergências de paridade:**
  - No celular faltam "Boletos Pendentes/Gerados" (`:49-55` contra `:195-199`) e, na seção Admin, Configurações, IA e Log de Auditoria (`:84-86` contra `:247-255`).
  - "Acessos de Usuários" só aparece para staff (`:81-84`, `:244-248`), embora o administrador local tenha acesso à tela. Esse administrador fica sem caminho pelo menu para revogar vínculos.
- **Teste:** sem teste de menu.
- **Bugs:**
  1. **A busca global não respeita a imobiliária** (`core/views.py:2451-2524`). Um usuário comum encontra contratos, compradores (com CPF e e-mail) e imóveis de outras imobiliárias.
  2. **Os links de contrato na busca dão 404.** O resultado usa `/contratos/<pk>/` (`:2485`), mas a rota espera hashid.
  3. **"Conciliação Bancária" (`dashboard_conciliacao`, `financeiro/views.py:3455-3548`) não filtra por imobiliária.** Mostra a lista de imobiliárias, pendências, histórico e retornos de todas. Ficou fora do #332.

**Depende de decisão:** atalhos por perfil dependem dos perfis da HU-28; favoritos precisam de onde persistir.

**Esforço estimado para atender a UX:** G

---

### HU-28 — Usuários e acessos
**Proposta de UX**
| Item | Situação | Evidência |
|---|---|---|
| A confirmação mostrar organização, outros vínculos e consequência | Ausente | `templates/core/usuario_list.html:51` usa `confirm('Desativar <nome>?')`. A lista não tem coluna de vínculos (`:24`). `acesso_list.html:153` diz só "remover este acesso?". |
| Separar revogação local de desativação global | Parcial | No backend está separado: desativar é só para o admin global (`core/views.py:2157-2185`) e revogar é soft delete com auditoria (`:2326-2356`). Na tela não: a lista de usuários não tem "revogar vínculo" nem "editar acessos", e o link de revogar quebra (ver bug). |
| Avaliar perfis além de ADMIN e COMUM | Ausente | `core/models.py:1607-1611`. |

**Aceite de UX executável hoje:** Não. Antes de confirmar, o gestor não vê quem perde acesso nem em quais imobiliárias. Pela interface, a revogação local nem chega a executar.

**Cenário funcional:**
- **O que o código faz hoje:** via POST, revogar A preserva B. A revogação gera `ACESSO_REVOGADO` com o estado anterior e bloqueia a remoção do último administrador (`:2337-2340`, `:2176-2179`).
- **Testes:**
  - `tests/unit/core/test_hu28_escopo_ciclo_vida.py::TestEscopoAcessos::test_revogar_vinculo_a_preserva_b`
  - `::TestEscopoAcessos::test_revogacao_registra_auditoria`
  - `::TestUltimoAdministrador::test_nao_revoga_ultimo_admin`
  - Nenhum teste sobre a validade do convite.
- **Bugs:**
  1. **O botão "Excluir" do acesso quebra a página.** Ele é um link GET (`acesso_list.html:152`), e o `AcessoUsuarioDeleteView` não tem template de confirmação: dá `TemplateDoesNotExist`, erro 500. Os testes existentes só fazem POST, por isso não pegaram.
  2. **Conceder ou editar acesso pela tela de Acessos não gera auditoria** (`views.py:2278-2283`, `2306-2318`). Só a criação de usuário audita (`:2139`). Isso fere a HU-28.6.
  3. **Reenviar convite não invalida o link anterior.** O token de reset do Django continua válido (`views.py:2197-2220`, confirmado na sondagem).

**Depende de decisão:**
- Já em aberto: validade do convite e auditoria antes/depois.
- Novos perfis.
- Se o administrador local deve ver "Acessos" no menu.

**Esforço estimado para atender a UX:** M (G se entrarem perfis novos)

---

### Bugs do grupo, em ordem de gravidade

1. **Dados de outras imobiliárias à vista de qualquer usuário logado:** a busca global (Ctrl+K: contratos, compradores com CPF e e-mail, imóveis) e o painel "Conciliação Bancária" (`dashboard_conciliacao`) não filtram por imobiliária.
2. **O retorno CNAB pode baixar ou rejeitar boleto de outra conta ou imobiliária,** pela busca global por nosso número com `endswith`.
3. **Reimportar um .ret antigo rejeita de novo um boleto já reincluído,** porque não há deduplicação entre arquivos.
4. **A remessa nunca chega a PROCESSADO.** O card de retorno não some, o passo 3 do hub fica pendente para sempre e o ciclo nunca conclui.
5. **Revogar acesso pela interface dá erro 500,** e criar ou editar acesso não gera auditoria.
6. **O hub ignora a competência** no passo 1 e no botão encadeado, que gera boletos de qualquer mês.
7. **O aviso "Remessa concluída" aparece com remessa ainda não enviada,** e também ignora os filtros.
8. **A geração em massa usa sempre a conta principal,** contra o RN-11 da HU-24.
9. **Reenviar convite não invalida o link anterior.**
10. **Contador da faixa de atraso maior que as linhas mostradas** (parcelas sem boleto), e os links de contrato na busca dão 404.
