# Histórias de Usuário — Índice Geral

> Gestão de Contratos Imobiliários — Todas as HUs organizadas por módulo e fluxo.
> Última atualização: 2026-12-14

---

## Personas

| Persona | Descrição |
|---------|-----------|
| **Operador** | Cadastra contratos, registra pagamentos, aplica reajustes e gera carnês |
| **Gestor** | Supervisiona múltiplas imobiliárias, valida bloqueios e fluxo financeiro |
| **Comprador** | Recebe boletos e acessa o link público sem login |
| **Contadora** | Executa o ciclo mensal de cobrança: gera boletos dos contratos vigentes e envia arquivos de remessa para um ou mais bancos via tela simplificada (HU-23) |

---

## Índice de Histórias

**12/12/2026 · hml · base `67d0050`** — 28 histórias alteradas, todas pendentes de conferência.

**13/12/2026 · hml · base `4dab07b`** — decisões funcionais D01–D14 aplicadas às HUs 04, 10, 15, 20, 24, 25, 26 e 28. Cada uma ganhou a seção "Situação no código (hml 4dab07b)". Criada a HU-29 (pagamento parcial e estorno), de implementação futura. Total: 29 histórias.

**13/12/2026 · hml · base `089b03c`** — decisões funcionais D15–D19 aplicadas às HUs 01, 07, 14, 16, 20 e 23 (bloco de decisão, regras, critérios e cenários). A D17 não tem HU própria de cadastro de comprador e fica registrada na HU-01.

**17/12/2026 · hml · novas HUs de loteamento e desmembramento** — a partir da decisão D36 e do parecer do responsável, criadas a HU-30 (cadastro de loteamentos: modelo `Loteamento`, `Imovel.loteamento` como chave estrangeira, migração dos nomes por imobiliária e planta baixa ligada ao loteamento) e a HU-31 (desmembramento de imóveis: lote original "Desmembrado", `imovel_origem`, `complemento_lote`, validação de áreas e sem dupla contagem). As duas são de implementação futura, com PR próprio, e dependem da HU-22 e do PR #361. Total: 31 histórias.

| Decisão | Assunto | HU |
|---|---|---|
| D01 | Modo de teste das notificações pelo `.env` | HU-20, HU-24 |
| D02, D03 | Pagamento parcial e estorno | HU-29 (futura); HU-04 remete à HU-29 |
| D04, D05 | Janela de ±5 dias e escolha manual no OFX | HU-10 |
| D06, D07 | Competência ausente ou inválida; intermediárias pelo vencimento efetivo | HU-24 |
| D08 | Filtro de competência compartilhado | HU-24, HU-25, HU-26 |
| D09 | Parcelas futuras sem boleto em "A vencer"; indicadores separados | HU-26 |
| D10, D11, D12, D13 | Convite, auditoria antes e depois, lista de usuários, auditoria em todos os fluxos | HU-28 |
| D14 | Permissões específicas para índices | HU-15 |
| D15 | Preservação dos reajustes no recálculo por intermediária | HU-14 |
| D16 | Nosso número duplicado: sem baixa ambígua, conciliação manual | HU-16, HU-23 |
| D17 | Vínculo cadastral do comprador com a imobiliária e escopo de visualização | HU-01 (vale para o cadastro de comprador) |
| D18 | Escopo das notificações pela origem | HU-20 |
| D19 | `pypdf` e carnê consolidado com os PDFs registrados | HU-07 |
| D20 | Conta da geração em massa: a da parcela ou, se não houver, a do contrato; geração por conta filtrada às parcelas dessa conta (bug 27) | HU-24, HU-25 |
| D21 | Arquivo de resposta de outro banco bloqueado, sem processar nenhum registro | HU-16, HU-23 |
| D22 | Liquidação com valor diferente do título: alerta, baixa pela regra atual; pagamento parcial na HU-29 | HU-16 |
| D23 | Vencido e faixas de tempo de atraso pelo valor total com encargos (RN-04) | HU-26 |
| D24 | Mapa FEBRABAN como referência dos motivos de recusa; divergências do BRCobrança pela documentação dele | HU-16 |
| D25 | Conta bancária desativada bloqueia a geração em massa; a parcela aparece como exclusão | HU-24 |
| D26 | Intermediária sem parcela na carteira: juros e multa como os de uma parcela de mesmo valor e vencimento | HU-26 |
| D37 | Intermediárias no portal do comprador: mostrar, com rótulo, e somar, com os meios de pagamento da parcela mensal | HU-21 |
| D38 | Parcela vencida (ou a vencer em 30 dias) sem boleto: "Gerar boleto atualizado" no portal, com o fluxo da 2ª via | HU-21 |
| D39 | Simulador de antecipação do portal desativado (404) | HU-21 |
| D40 | 2ª via do boleto registrado no banco usa o título registrado (sem 2ª via local; valor atualizado só informativo); vale também para o link público do boleto | HU-08, HU-21 |
| D41 | Boleto protestado não pode ser pago pelo link público (mesma regra do portal: sem código de pagamento nem PDF) | HU-13, HU-21 |

**12/2026 · hml · Revisão de UX, entrega 1 (Prevenção de erros)** — propostas de UX aplicadas às HUs 02, 04, 05, 09, 10, 17 e 28. Cada uma ganhou a seção "Experiência de uso (Revisão de UX — entrega 1)", com critérios de aceite de UX, o aceite de UX proposto, o cenário funcional a conferir e os itens fora do escopo. Nenhuma regra de negócio mudou. Pagamento parcial, crédito e estorno seguem na HU-29; perfis predefinidos além de ADMIN/COMUM aguardam decisão. Na [conferência com o código](../conferencia-ux-codigo.md), os bugs 41, 46, 47 e 48 passam a "Em andamento (UX entrega 1)".

A coluna anterior reproduz o índice antes da revisão. O resumo geral indicava implementação parcial das HUs 19 e 22, embora o índice exibisse ✅ para ambas. Os itens marcados nas histórias e os relatos de testes são históricos. Cada história começa com a proposta e o cenário a conferir. As propostas dependem de validação funcional.

**12/2026 · hml · Revisão de UX, entrega 4 (Comunicação e autonomia)** — propostas de UX aplicadas às HUs 13, 18, 19, 20, 21, 22 e 27. Cada uma ganhou a seção "Experiência de uso (Revisão de UX — entrega 4)", com critérios de aceite de UX, o aceite de UX proposto, o cenário funcional a conferir com os valores do exemplo, os itens fora do escopo, os bugs relacionados e o roteiro de homologação. Os blocos de decisão já existentes (D18 na HU-20) foram preservados. Nenhuma regra de negócio mudou, e as propostas não estão implementadas. Prazo e revogação dos links públicos (HU-13), política de nova tentativa e mudanças na régua de cobrança (HU-20), quem assume o atendimento humano no WhatsApp e o encerramento dele (HU-19), dicionário dos indicadores e definição de competência (HU-18), CPF repetido entre imobiliárias (HU-21), campos de quadra e lote e filtros no servidor (HU-22), favoritos, novos perfis e busca no celular (HU-27), além de pagamento parcial, crédito e estorno, dependem de decisão funcional. Na [conferência com o código](../conferencia-ux-codigo.md), os bugs 19, 20, 34 e 42 e o item da HU-27 do bug 50 passam a "Em andamento (UX entrega 4)"; os bugs 21, 33 e 35 seguem pendentes, à espera de decisão. A coluna "Alteração documental" da tabela abaixo recebe "experiência de uso (UX entrega 4)" nas HUs 13, 19, 20 e 21; nas HUs 18, 22 e 27 ela é registrada na integração com as entregas 1 e 2, que alteram linhas vizinhas.

**16/12/2026 · hml · Revisão de UX, entrega 4 — decisão D27** — a cobrança automática deixa de fora parcelas de contrato cancelado, suspenso ou quitado (D27, HU-20: bloco de decisão, RN-10 e CT-13). Na conferência com o código, o bug 20 passa a "Em andamento (D27)" e o bug 21 (dias da régua editados na tela) entra na correção da régua; a linha dele passa a "Em andamento (UX entrega 4)" na integração com a entrega 2, que altera a linha vizinha. Na tabela de decisões, a linha "D27 — Cobrança automática só de contrato ativo — HU-20" entra depois da D26 na integração com a entrega 2, que acrescenta as linhas D20–D26.

**17/12/2026 · hml · Revisão de UX, entrega 4 — decisões D28–D36** — decisões do responsável de 17/12/2026 aplicadas às HUs 13, 18, 19, 21, 22, 27 e 28 (bloco de decisão, regras, critérios, Definição de Pronto e cenários; na seção "Experiência de uso", os itens decididos saem de "fora do escopo" e os pontos relatados na implementação ficam em "Pendente de decisão"). D28: filtros do mapa no servidor, combináveis e sem recarregar a página (HU-22, RN-02 e RN-04). D29: botão de busca no celular e atalhos `Ctrl+K` e `/` no computador (HU-27). D30: "Acessos de Usuários" em Cadastros para o administrador local, restrito ao escopo, sem conceder administração global e com auditoria (HU-27 e HU-28). D31: favoritos e recentes no navegador, por usuário, provisoriamente (HU-27). D32: valor vencido atualizado, com composição e cálculo único (HU-18, com referência à D23 da HU-26). D33: prazo e invalidação dos links públicos de boleto (HU-13, RN-02). D34: CPF repetido entre imobiliárias, com vínculo verificado no portal (HU-21). D35: atendimento humano no WhatsApp (HU-19). D36: quadra e lote como campos próprios do imóvel; sem HU própria do cadastro de imóveis, fica registrada na HU-22. Na conferência com o código, os bugs 34 e 35 passam a "Em andamento (D35)" e "Em andamento (D34)"; o bug 33 passa a "Em andamento (D33)" na integração com a entrega 3, que altera a linha vizinha (bug 32). A coluna "Alteração documental" recebe as decisões nas HUs 13, 19 e 21; nas HUs 18, 22, 27 e 28 ela é registrada na integração com as entregas 1 e 2, que alteram linhas vizinhas ou a própria linha (HU-28). Na HU-28, o bloco da D30 fica depois da nota "Evidência pendente", porque a entrega 1 acrescenta o seu bloco no mesmo ponto do topo. Na tabela de decisões, as linhas D28–D36 (assunto e HU como acima) entram depois da D27 na integração com a entrega 2, que acrescenta as linhas D20–D26. Revisão 2 de D30–D36, aprovada no mesmo dia, registrada nos blocos "revisão 2" das HUs: D30, só o superusuário é administrador global e o `staff` age pelas permissões concedidas (HU-28, RN-16); D31, limpeza ao sair com link ou formulário (HU-27); D32, a parcela é a referência, com tabela do que compõe o saldo em aberto e o mesmo cálculo e a mesma seleção em painel, carteira, conciliação, portal, listagem, maior atraso, Prestações a Pagar, WhatsApp e 2ª via (HU-18, RN-09); D33, renovação autenticada do link vencido e relatório por imobiliária antes da implantação (HU-13, RN-07); D34, validação pelo administrador da imobiliária do cadastro, com intervenção global só com justificativa e auditoria, registro de quem, quando, papel e motivo, revogação e indicador de pendentes na lista de compradores (HU-21); D35, permissão inicial só para administradores, encerramento de quem aguarda atendente com motivo da lista, grupo "Comunicação" no menu com contador e inatividade só para quem aguarda o comprador (HU-19, RN-14); D36, campo próprio `complemento_lote`, com o cadastro de loteamentos e o desmembramento nas HU-30 e HU-31 (#363). Os pontos ainda abertos da implementação ficam em "Pendente de decisão" de cada HU.

**18/12/2026 · hml · Revisão do portal do comprador — decisões D37–D39** — decisões do responsável sobre os itens 5, 6 e 20 da revisão do portal, aplicadas à HU-21 (bloco de decisão, RN-07 reescrita, RN-12 a RN-14, Definição de Pronto, CT-13 a CT-16 e pontos da implementação em "Pendente de decisão"). D37: intermediárias no portal, com rótulo, somadas no "para pagar hoje", no saldo, nos contadores e nos alertas e com os meios de pagamento da parcela mensal. D38: "Gerar boleto atualizado" para a parcela em aberto sem boleto, vencida ou a vencer em até 30 dias, com o fluxo da 2ª via, a emissão da imobiliária e auditoria; reajuste pendente e falta de conta bancária mostram o contato da imobiliária (com o WhatsApp de atendimento da D35). D39: simulador de antecipação do portal desativado (404), com o código mantido. As linhas D37–D39 entram na tabela de decisões; as linhas D27–D36 seguem para a integração descrita acima. Guia, documentação técnica e manual do comprador atualizados.

**19/12/2026 · hml · Cobrança_API no Render Free — decisão D40** — o motor de boletos passa a ser o Cobrança_API (modo offline pyCobrança e cobrança registrada C6/Sicoob/Inter), no plano gratuito do Render. D40: a 2ª via do boleto registrado no banco é o próprio título registrado; portal, tela da imobiliária e WhatsApp entregam o PDF e a linha digitável dele e mostram o valor atualizado (D32) só como informação; as contas offline mantêm a 2ª via com o valor de hoje. Aplicada à HU-08 (bloco de decisão e RN-06) e à HU-21 (bloco de decisão). Junto com a decisão: cache compartilhado no Redis, warm-up do Cobrança_API no portal e tempos do portal abaixo dos 120 s do gunicorn ([RENDER.md](../../deployment/RENDER.md)).

**19/12/2026 · hml · D40 no link público e `render.yaml` sem o `brcobranca-api`** — o link público do boleto (`/b/<token>/`, D33) passa a seguir a D40: boleto registrado mostra o valor do título, o valor atualizado só como informação e o PDF do próprio título (guardado ou consultado no Cobrança_API, com os tempos e o warm-up do portal), sem 2ª via local; as regras da D33 não mudam. Aplicada à HU-08 (bloco de decisão e RN-06), à HU-21 (bloco de decisão) e à HU-13 (RN-08). O Blueprint do Render deixa de criar o serviço Ruby `brcobranca-api`; `BRCOBRANCA_URL`, `BOLETO_API_URL` e `BOLETO_API_HEALTH_PATH` passam a ser definidas no painel.

**19/12/2026 · hml · Decisão D41** — o link público do boleto (`/b/<token>/`) passa a tratar o boleto protestado como o portal já tratava: mostra o aviso "Este boleto foi protestado e não deve ser pago por aqui", sem linha digitável, Pix nem PDF. A regra fica na `situacao_publica`, usada pelo portal e pelo link público. Aplicada à HU-13 (RN-09).

Para encerrar a revisão de cada HU, registrar o commit avaliado, as regras verificadas, o teste executado e seu resultado. Identificar divergências e indicar se a correção cabe ao código ou à especificação. Atualizar a história e os dois índices juntos. A homologação funcional é uma etapa separada.

**12/2026 · hml · Revisão de UX, entrega 2 (Rotina da contadora)** — propostas de UX aplicadas às HUs 16, 23, 24, 25 e 26. Cada uma ganhou a seção "Experiência de uso (Revisão de UX — entrega 2)", com critérios de aceite de UX, o aceite de UX proposto, o cenário funcional a conferir, os itens fora do escopo e os bugs relacionados. Nenhuma regra de negócio mudou. Na HU-23, os estados do arquivo para o banco (gerado, baixado, enviado, confirmado e parcialmente confirmado) ficam como proposta de UX, condicionada ao aceite do responsável; ela resolve o bug 24. A conta usada na geração em massa (RN-11 da HU-24, bug 27) aguarda decisão; substituição bancária e prazo de links dependem de decisão funcional. Na [conferência com o código](../conferencia-ux-codigo.md), os bugs 22, 23, 24 e 43 passam a "Em andamento (UX entrega 2)".

**14/12/2026 · hml · Revisão de UX, entrega 2 — decisões do responsável** — decisões D20–D24 aplicadas às HUs 16, 23, 24, 25 e 26 (bloco de decisão, regras, critérios e cenários; tabela acima). Registradas também as regras confirmadas pelo responsável: reprocessamento de arquivo "Processado parcialmente" sem repetir baixas (regra 1) e registro duplicado que não conta como erro (regra 2), na HU-16; título pago sem "entrada confirmada" prévia que não conta como respondido (regra 3), na HU-23. Os itens decididos saem de "Fora do escopo desta entrega". Na conferência com o código, o bug 27 passa a "Em andamento (D20)".

**15/12/2026 · hml · Revisão de UX, entrega 2 — decisões D25 e D26** — conta desativada bloqueia a geração em massa (D25, HU-24, CT-23) e intermediária sem parcela entra na carteira com juros e multa de parcela de mesmo valor e vencimento (D26, HU-26).

| ID | Arquivo | Nome | Módulo | Anterior | Alteração documental | Status atual |
|---|---|---|---|---|---|---|
| [HU-01](HU-01.md) | `HU-01.md` | Criação de Contrato (Wizard) | `contratos` | ✅ | Retomada do cadastro após interrupção; escopo do comprador (D17) | 🟠 Precisa de revisão com o código |
| [HU-02](HU-02.md) | `HU-02.md` | Geração de Parcelas | `financeiro` | ✅ | Correção do fechamento de PRICE e SAC; experiência de uso (UX entrega 1) | 🟠 Precisa de revisão com o código |
| [HU-03](HU-03.md) | `HU-03.md` | Gerar Boleto Individual | `financeiro` | ✅ | Emissão local e registro bancário | 🟠 Precisa de revisão com o código |
| [HU-04](HU-04.md) | `HU-04.md` | Pagamento de Parcela | `financeiro` | ✅ | Pagamento parcial e estorno movidos para a HU-29 (D02/D03); experiência de uso (UX entrega 1) | 🟠 Precisa de revisão com o código |
| [HU-05](HU-05.md) | `HU-05.md` | Reajuste de Parcelas | `financeiro` | ✅ | Prévia de reajuste; experiência de uso (UX entrega 1) | 🟠 Precisa de revisão com o código |
| [HU-06](HU-06.md) | `HU-06.md` | Bloqueio de Boleto por Reajuste | `contratos`/`financeiro` | ✅ | Orientação sobre bloqueio | 🟠 Precisa de revisão com o código |
| [HU-07](HU-07.md) | `HU-07.md` | Gerar Carnê (Lote de Boletos) | `financeiro` | ✅ | Retomada de carnê incompleto; carnê consolidado com `pypdf` (D19) | 🟠 Precisa de revisão com o código |
| [HU-08](HU-08.md) | `HU-08.md` | Segunda Via de Boleto | `financeiro` | ✅ | Reimpressão e reemissão; boleto registrado no banco usa o título registrado (D40) | 🟠 Precisa de revisão com o código |
| [HU-09](HU-09.md) | `HU-09.md` | Quitação Manual / Antecipação | `financeiro` | ✅ | Memória de cálculo da antecipação; experiência de uso (UX entrega 1) | 🟠 Precisa de revisão com o código |
| [HU-10](HU-10.md) | `HU-10.md` | Quitação via OFX (Extrato Bancário) | `financeiro` | ✅ | Correspondência ambígua no OFX; janela de ±5 dias e critérios P1–P5 (D04/D05); experiência de uso (UX entrega 1) | 🟠 Precisa de revisão com o código |
| [HU-11](HU-11.md) | `HU-11.md` | Calcular Rescisão Contratual | `contratos` | ✅ | Etapas da rescisão | 🟠 Precisa de revisão com o código |
| [HU-12](HU-12.md) | `HU-12.md` | Calcular Cessão de Direitos | `contratos` | ✅ | Histórico de titulares na cessão | 🟠 Precisa de revisão com o código |
| [HU-13](HU-13.md) | `HU-13.md` | Link Público de Boleto | `financeiro` | ✅ | Revogação e renovação do link público; experiência de uso (UX entrega 4); prazo e invalidação do link (D33) | 🟠 Precisa de revisão com o código |
| [HU-14](HU-14.md) | `HU-14.md` | Gestão de Prestações Intermediárias | `contratos` | ✅ | Intermediárias no saldo financiado; preservação dos reajustes (D15) | 🟠 Precisa de revisão com o código |
| [HU-15](HU-15.md) | `HU-15.md` | Importação de Índices Econômicos | `contratos` | ✅ | Retificação de índice econômico; permissões por operação (D14) | 🟠 Precisa de revisão com o código |
| [HU-16](HU-16.md) | `HU-16.md` | CNAB — Remessa e Retorno Bancário | `financeiro` | ✅ | Reprocessamento de retorno por registro; nosso número duplicado (D16) | 🟠 Precisa de revisão com o código |
| [HU-17](HU-17.md) | `HU-17.md` | Renegociação de Parcelas | `financeiro` | ✅ | Comparação da renegociação; experiência de uso (UX entrega 1) | 🟠 Precisa de revisão com o código |
| [HU-18](HU-18.md) | `HU-18.md` | Relatórios Financeiros e Dashboard | `financeiro` | ✅ | Dicionário dos indicadores | 🟠 Precisa de revisão com o código |
| [HU-19](HU-19.md) | `HU-19.md` | Chatbot WhatsApp — Atendimento Automático | `notificacoes` | ✅ | Transferência do chatbot para atendimento humano; experiência de uso (UX entrega 4); atendimento humano com pausa do robô (D35) | 🟠 Precisa de revisão com o código |
| [HU-20](HU-20.md) | `HU-20.md` | Notificações e Cobrança Automática | `notificacoes` | ✅ | Preferências e repetição de notificações; modo de teste pelo `.env` (D01); escopo pela origem (D18); experiência de uso (UX entrega 4); cobrança só de contrato ativo (D27) | 🟠 Precisa de revisão com o código |
| [HU-21](HU-21.md) | `HU-21.md` | Portal do Comprador — Acesso e Autoatendimento Digital | `portal_comprador` | ✅ | Primeiro acesso e recuperação no portal; experiência de uso (UX entrega 4); CPF repetido com vínculo verificado (D34); intermediárias (D37), boleto da parcela sem boleto (D38), simulador desativado (D39) e 2ª via do boleto registrado (D40) | 🟠 Precisa de revisão com o código |
| [HU-22](HU-22.md) | `HU-22.md` | Mapa Interativo de Lotes | `core` | ✅ | Lista alternativa ao mapa | 🟠 Precisa de revisão com o código |
| [HU-23](HU-23.md) | `HU-23.md` | Ciclo Mensal de Cobrança CNAB — Remessa + Retorno (Fluxo da Contadora) | `financeiro` | ✅ | Separação do ciclo CNAB em seis entregas; nosso número duplicado (D16); banco da resposta (D21); experiência de uso (UX entrega 2) | 🟠 Precisa de revisão com o código |
| [HU-24](HU-24.md) | `HU-24.md` | Geração Mensal de Boletos — tela dedicada por escopo (Fluxo da Contadora) | `financeiro` | ✅ | Prévia financeira da geração mensal; competência e intermediárias (D06/D07/D08); conta da parcela (D20); experiência de uso (UX entrega 2) | 🟠 Precisa de revisão com o código |
| [HU-25](HU-25.md) | `HU-25.md` | Hub "Cobrança do Mês" — assistente de ciclo mensal (passo a passo) | `financeiro` | ✅ | Etapas do assistente por canal; competência compartilhada (D08); conta da parcela (D20); experiência de uso (UX entrega 2) | 🟠 Precisa de revisão com o código |
| [HU-26](HU-26.md) | `HU-26.md` | Painel de Conciliação & Saúde da Cobrança | `financeiro` | ✅ | Competência, carteira e limites de atraso; carteira a vencer e indicadores (D08/D09); vencido com encargos (D23); experiência de uso (UX entrega 2) | 🟠 Precisa de revisão com o código |
| [HU-27](HU-27.md) | `HU-27.md` | Reorganização do Menu (navegação orientada à rotina da Contadora) | `core` (base.html) | ✅ | Navegação por rotina e perfil | 🟠 Precisa de revisão com o código |
| [HU-28](HU-28.md) | `HU-28.md` | Cadastro e Gestão de Usuários do Sistema (Comprador × Usuário Interno) | `accounts` · `core` (AcessoUsuario) · `portal_comprador` | ⬜ | Revogação local e desativação global; convite, auditoria e lista de usuários (D10–D13); experiência de uso (UX entrega 1) | 🟠 Precisa de revisão com o código |
| [HU-29](HU-29.md) | `HU-29.md` | Pagamento Parcial e Estorno | `financeiro` | — | Nova HU: pagamento parcial e estorno (D02/D03) | ⏳ Implementação futura — não implementado |
| [HU-30](HU-30.md) | `HU-30.md` | Cadastro de Loteamentos | `core` | — | Nova HU: cadastro de loteamentos, migração dos nomes e planta baixa ligada ao loteamento (D36) | ⏳ Implementação futura — não implementado |
| [HU-31](HU-31.md) | `HU-31.md` | Gestão do Desmembramento de Imóveis | `core` | — | Nova HU: desmembramento com lote original preservado e sem dupla contagem (D36) | ⏳ Implementação futura — não implementado |

**12/2026 · hml · Revisão de UX, entrega 3 (Operação de contratos)** — propostas de UX aplicadas às HUs 01, 03, 06, 07, 08, 11, 12, 14 e 15. Cada uma ganhou a seção "Experiência de uso (Revisão de UX — entrega 3)", com critérios de aceite de UX, o aceite de UX proposto, o cenário funcional a conferir com os valores do exemplo, os itens fora do escopo, os bugs relacionados e o roteiro de homologação. A HU-01 traz também o fluxo do operador da imobiliária para testar com iniciantes. Nenhuma regra de negócio mudou, e as propostas não estão implementadas. Efetivação de rescisão e de cessão, substituição bancária na segunda via, pagamento parcial, crédito, estorno, prazo de links e novos perfis dependem de decisão funcional; o rascunho do contrato no servidor (HU-01) e o recálculo de contratos depois da retificação de um índice (HU-15) também. Na [conferência com o código](../conferencia-ux-codigo.md), os bugs 16, 30, 32, 38 e 49 e os itens das HUs 11 e 15 do bug 50 passam a "Em andamento (UX entrega 3)". A coluna "Alteração documental" da tabela acima recebe "experiência de uso (UX entrega 3)" nessas HUs na integração com as entregas 1 e 2, que alteram linhas vizinhas.

---

## Cobertura por Funcionalidade

| Funcionalidade do Sistema | HU |
|--------------------------|-----|
| Wizard de criação de contrato | HU-01 |
| Tabela de juros escalante (Price) | HU-01 |
| Geração automática de parcelas | HU-02 |
| Completar parcelas faltantes | HU-02 |
| Gerar boleto por parcela | HU-03 |
| Cancelar / visualizar / status boleto | HU-03 |
| Pagamento manual + AJAX | HU-04 |
| Cálculo de encargos pro rata die | HU-04 |
| Quitação automática do contrato | HU-04 |
| Pagamento parcial e estorno (implementação futura) | HU-29 |
| Preview e aplicação de reajuste | HU-05 |
| Índices IPCA/IGPM/INCC/SELIC/TR/INPC/IGPDI | HU-05, HU-15 |
| Reajuste modo Price com tabela de juros | HU-05 |
| Reajuste em lote | HU-05 |
| Bloqueio de boleto por reajuste | HU-03, HU-06 |
| Painel de reajustes pendentes | HU-06 |
| Carnê 20 meses (PDF + ZIP) | HU-07 |
| Carnê 6 meses | HU-07 |
| Geração de boletos em lote | HU-07 |
| Segunda via com juros atualizados | HU-08 |
| Simulador de antecipação | HU-09 |
| Recibo PDF de quitação | HU-09 |
| Upload OFX e conciliação automática | HU-10 |
| Fallback parser OFX interno | HU-10 |
| Deduplicação por fitid_ofx | HU-10 |
| Cálculo de rescisão | HU-11 |
| Cálculo de cessão de direitos | HU-12 |
| Link público UUID sem login | HU-13 |
| Download PDF público | HU-13 |
| CRUD de prestações intermediárias | HU-14 |
| Pagamento e boleto de intermediárias | HU-14 |
| Importação índices IBGE/BCB/FGV | HU-15 |
| Cálculo acumulado por número-índice | HU-15 |
| Geração de arquivo CNAB de remessa | HU-16, HU-23 |
| Processamento de retorno CNAB | HU-16 |
| Painel mensal de remessa por banco | HU-23 |
| Envio de remessa (fluxo simplificado para contadora) | HU-23 |
| Renegociação de parcelas | HU-17 |
| Relatórios a pagar / pagas / posição | HU-18 |
| Dashboard fluxo de caixa por imobiliária | HU-18 |
| Exportação CSV / PDF / Excel | HU-18 |
| Chatbot WhatsApp — fluxos A-F | HU-19 |
| 2ª via de boleto via WhatsApp | HU-19 |
| Recebimento de comprovante via WhatsApp | HU-19 |
| Resumo financeiro via WhatsApp | HU-19 |
| `SessaoConversaWhatsApp` com timeout | HU-19 |
| Notificações de vencimento (D-5) | HU-20 |
| Notificações de inadimplência (D+3) | HU-20 |
| Régua de cobrança configurável (`RegraNotificacao`) | HU-20 |
| Templates multi-canal (`TemplateNotificacao`) | HU-20 |
| Modo de teste pelo `.env` (`TEST_MODE`, destinatários de teste, faixa e auditoria) | HU-20 |
| Normalização E.164 de telefones | HU-20 |
| Portal do Comprador — auto-cadastro e login | HU-21 |
| Dashboard KPIs consolidados (N contratos) | HU-21 |
| Download e visualização de boleto | HU-21 |
| APIs JSON: parcelas, resumo, vencimentos, 2ª via | HU-21 |
| `AcessoComprador` — controle de acesso e auditoria | HU-21 |
| Mapa Leaflet com marcadores disponível/vendido | HU-22 |
| Clustering de marcadores por proximidade | HU-22 |
| Filtros de loteamento e status (client-side) | HU-22 |
| Página dedicada por loteamento com KPIs | HU-22 |
| Cadastro de loteamentos e migração dos nomes (implementação futura) | HU-30 |
| Desmembramento de imóveis (implementação futura) | HU-31 |

---

## Fluxo Macro

```
HU-01 Criar Contrato ──► HU-14 Intermediárias (CRUD pós-criação)
        │
        ▼
HU-02 Gerar Parcelas ─────────────────────────────────────────────┐
        │                                                          │
        ├──► HU-03 Gerar Boleto ──► HU-13 Link Público            │
        │          │                                               │
        │          ├──► HU-08 Segunda Via                          │
        │          │                                               │
        │          └──► HU-07 Carnê ──► HU-16 CNAB Remessa        │
        │                                     │                    │
        │                                HU-23 Envio              │
        │                                Mensal Remessa            │
        │                                (Contadora)               │
        │                                     │                    │
        │                                     ▼                    │
        │                               CNAB Retorno ─────────────┤
        │                                                          │
        ├──► HU-04 Registrar Pagamento ────────────────────────────┤
        │          └──► HU-29 Pagamento parcial e estorno (futura)   │
        │                                                          │
        ├──► HU-05 Reajuste ──► HU-06 Bloqueio                    │
        │          │                                               │
        │          └──► HU-15 Importar Índices                     │
        │                                                          │
        ├──► HU-09 Quitação Manual (antecipação)                   │
        │                                                          │
        ├──► HU-10 Quitação via OFX ───────────────────────────────┘
        │                 │
        │                 ▼
        │         Contrato QUITADO
        │
        ├──► HU-11 Calcular Rescisão ──► Contrato CANCELADO
        │
        ├──► HU-12 Calcular Cessão de Direitos
        │
        ├──► HU-17 Renegociar Parcelas
        │
        ├──► HU-18 Relatórios e Dashboard
        │
        └──► HU-20 Notificações e Cobrança
                    │
                    └──► HU-19 Chatbot WhatsApp (2ª via, comprovante, resumo)

HU-21 Portal do Comprador ──► auto-cadastro → dashboard → boletos → dados
    (acesso direto pelo comprador, independente do chatbot)
```

> **Nota sobre numeração interna do ROADMAP**: O ROADMAP usa uma numeração interna de HU-01..HU-13 como sub-tarefas da HU-360 (seção 13 — Contrato Tabela Price com Juros Escalantes e Intermediárias). Essa numeração é **independente e diferente** do índice HU-01..HU-20 desta documentação. Ao referenciar HUs do ROADMAP, utilizar o prefixo `HU-360/HU-xx` para evitar ambiguidade.

---

## Matriz de Rastreabilidade

| HU | Modelos Django | Services | Views / URLs |
|----|---------------|----------|--------------|
| HU-01 | `Contrato`, `TabelaJurosContrato`, `PrestacaoIntermediaria` | `gerar_parcelas()`, `recalcular_amortizacao()` | `ContratoWizardView /contratos/wizard/` |
| HU-02 | `Parcela` | `gerar_parcelas()`, `completar_parcelas_faltantes()` | `/contratos/wizard/api/preview-parcelas/` |
| HU-03 | `Parcela`, `StatusBoleto` | `BoletoService.gerar_boleto()` | `POST /financeiro/parcelas/<id>/boleto/gerar/` |
| HU-04 | `Parcela`, `HistoricoPagamento` | — | `registrar_pagamento`, `pagar_parcela_ajax` |
| HU-05 | `Reajuste`, `IndiceReajuste` | `ReajusteService` | `/financeiro/contrato/<id>/reajuste/preview/`, `/api/` |
| HU-06 | `Contrato.bloqueio_boleto_reajuste` | `Parcela.pode_gerar_boleto()` | `/financeiro/reajustes/pendentes/` |
| HU-07 | `Parcela`, `StatusBoleto` | `BoletoService.gerar_carne()` | `gerar_carne`, `download_carne_pdf`, `download_zip_boletos` |
| HU-08 | `Parcela` | `BoletoService.gerar_segunda_via()` | `GET /financeiro/parcelas/<id>/boleto/segunda-via/` |
| HU-09 | `HistoricoPagamento (antecipado)` | `recibo_service` | `/financeiro/contrato/<id>/simulador/` |
| HU-10 | `HistoricoPagamento (fitid_ofx)` | `OFXService` | `POST /financeiro/cnab/ofx/upload/` |
| HU-11 | `Contrato` | `Contrato.calcular_rescisao()` | `/contratos/<id>/rescisao/` |
| HU-12 | `Contrato` | `Contrato.calcular_cessao()` | `/contratos/<id>/cessao/` |
| HU-13 | `Parcela.token_publico` | `BoletoService` | `/b/<uuid>/`, `/b/<uuid>/download/` |
| HU-14 | `PrestacaoIntermediaria` | `BoletoService` | `/contratos/<id>/intermediarias/criar/`, `/pagar/`, `/gerar-boleto/` |
| HU-15 | `IndiceReajuste` | `IndicesEconomicosService` | `POST /contratos/indices/importar/`, `/financeiro/api/indice-reajuste/` |
| HU-16 | `ArquivoRemessa`, `ArquivoRetorno`, `ItemRetorno` | `CNABService` | `/financeiro/cnab/remessa/gerar/`, `/cnab/retorno/upload/` |
| HU-17 | `Parcela`, auditoria | — | `/financeiro/contrato/<id>/renegociar/` |
| HU-18 | `Parcela`, `HistoricoPagamento` | `RelatorioService` | `/financeiro/relatorios/`, `/imobiliaria/<id>/dashboard/` |
| HU-19 | `SessaoConversaWhatsApp`, `HistoricoPagamento` | `WhatsAppBotService`, `BoletoService` | `POST /notificacoes/webhook/evolution/` |
| HU-20 | `RegraNotificacao`, `TemplateNotificacao`, `Notificacao`, `ConfiguracaoWhatsApp` | `enviar_notificacoes_sync()`, `enviar_inadimplentes_sync()` | `POST /api/tasks/enviar-notificacoes/`, `/api/tasks/enviar-inadimplentes/`, `POST /financeiro/parcelas/<pk>/notificar/` |
| HU-21 | `AcessoComprador`, `LogAcessoComprador` | — | `/portal/cadastro/`, `/portal/login/`, `/portal/`, `/portal/contratos/`, `/portal/boletos/`, `/portal/meus-dados/`, `/portal/api/*` |
| HU-22 | `Imovel` | — | `/imoveis/` (mapa com marcadores Leaflet + markercluster), `/imoveis/loteamento/<nome>/` |
| HU-23 | `ArquivoRemessa`, `ItemRemessa`, `ArquivoRetorno`, `ItemRetorno`, `ContaBancaria` | `CNABService` | **Tela 1 (Remessa):** `/financeiro/remessa/` (wizard), `/remessa/gerar/` (escopo: todos/imobiliaria/conta/boleto), `download-lote/`, `cancelar-envio/`. **Tela 2 (Retorno):** `/financeiro/retorno/` (KPIs + upload por banco), `/retorno/upload/` (upload + baixa em 1 passo) |
| HU-24 | `Parcela`, `PrestacaoIntermediaria`, `ContaBancaria` | `BoletoService` (`gerar_boletos_lote`) | **Tela dedicada:** `/financeiro/boletos/` (wizard), `/boletos/gerar/` (escopo: todos/imobiliaria/contratos/parcela/intermediaria, quantidade 1/X), `api/boletos/elegiveis/`. Etapa anterior à HU-23 |
| HU-25 | *(orquestra HU-24/HU-23 — sem modelos novos)* | reutiliza `boletos_painel_gerar`, `remessa_painel_gerar`, `remessa_retorno_upload` | **Hub:** `/financeiro/cobranca/` (stepper 1·2·3), `api/cobranca/estado/`. Costura geração→remessa→retorno num fluxo guiado (📋 especificada) |
| HU-26 | `HistoricoPagamento`, `EventoPIX`, `ItemRemessa` | reutiliza serviços de baixa/relatório (HU-04/16/18) | **Painel:** `/financeiro/cobranca/conciliacao/`, `api/conciliacao/saude/`. KPIs de saúde, recebido por origem, aging, rejeitados (📋 especificada) |
| HU-27 | Navegação | — | `templates/base.html` — Cobrança no topo, separada de Financeiro |
| HU-28 | `AcessoUsuario`, `AcessoComprador` | Gestão de vínculos e contas | `core/views.py`, `accounts/views.py`, `portal_comprador/views.py` |
| HU-29 | `Parcela`, `HistoricoPagamento` | — (implementação futura) | — (implementação futura) |
| HU-30 | `Loteamento`, `Imovel`, `LoteamentoOverlay` | — (implementação futura) | — (implementação futura) |
| HU-31 | `Imovel` (`imovel_origem`, `complemento_lote`) | — (implementação futura) | — (implementação futura) |

---

## Regras de Negócio Globais

| Código | Regra | HU(s) |
|--------|-------|-------|
| RN-G01 | `tipo_correcao=FIXO` nunca bloqueia boleto nem consulta índices | HU-03, HU-06, HU-15 |
| RN-G02 | Ciclo 1 nunca requer reajuste — boletos sempre liberados | HU-06 |
| RN-G03 | Quitação manual e OFX ignoram bloqueio de reajuste | HU-09, HU-10 |
| RN-G04 | `devolucao = max(0, total_pago − total_retencoes)` | HU-11 |
| RN-G05 | CPF do comprador nunca aparece em páginas públicas | HU-13 |
| RN-G06 | `fitid_ofx` é único — mesma transação nunca gera pagamento duplo | HU-10 |
| RN-G07 | `valor_original` nunca é alterado; apenas `valor_atual` muda | HU-05, HU-17 |
| RN-G08 | CNAB retorno é idempotente — segundo processamento não duplica | HU-16 |
| RN-G09 | `nosso_numero` obrigatório para incluir boleto na remessa CNAB | HU-16 |
| RN-G10 | Remessa inclui apenas parcelas com `data_vencimento >= date.today()` — vencimentos passados não entram | HU-23 |
| RN-G11 | Boleto em remessa `ENVIADA` ou `PROCESSADA` não pode entrar em nova remessa — evita registro duplicado no banco | HU-23 |
