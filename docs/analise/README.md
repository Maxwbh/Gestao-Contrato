# Análise do Sistema — Hub Central

> **Diretório central de análise de produto** do Sistema de Gestão de Contratos.
> Reúne **Histórias de Usuário (HUs)**, **mockups/protótipos** e a análise de
> negócio em um único lugar. Toda nova HU, wireframe ou estudo de funcionalidade
> deve ser criado aqui.
>
> Desenvolvido por **Maxwell da Silva Oliveira** (maxwbh@gmail.com) — M&S do Brasil LTDA
> Última atualização: 2026-12-13

---

## Estrutura

```
docs/analise/
├── README.md              ← você está aqui (hub central)
├── conferencia-ux-codigo.md ← Revisão de UX × código (hml 4dab07b): situação por HU e bugs
├── historias-usuario/     ← Histórias de Usuário (HU-01 … HU-29) + INDICE
│   ├── INDICE.md          ← índice mestre: matriz de rastreabilidade + fluxo macro
│   ├── HU-01.md … HU-29.md
└── mockups/               ← modelos de tela das HUs (HTML estático)
    ├── index.html         ← galeria com todas as HUs e telas
    ├── _modelo.html       ← modelo-base para novas telas
    ├── assets/            ← estilos (tokens M&S) e símbolo da marca
    └── HU-01-….html … HU-28-….html
```

---

## Histórias de Usuário

[Alterações por HU e critérios de revisão](historias-usuario/INDICE.md#índice-de-histórias) · [Conferência da Revisão de UX com o código](conferencia-ux-codigo.md)

Decisões funcionais **D01–D19** (12/2026): a tabela de decisões × HUs está no [índice](historias-usuario/INDICE.md#índice-de-histórias). As D15–D19 foram registradas nas HUs 01, 07, 14, 16, 20 e 23.

📑 **[Índice Mestre das HUs →](historias-usuario/INDICE.md)** — matriz de rastreabilidade
(HU → modelos → services → views), personas, fluxo macro e regras de negócio globais.

| ID | Nome | Módulo | Status |
|----|------|--------|--------|
| [HU-01](historias-usuario/HU-01.md) | Criação de Contrato (Wizard) | `contratos` | 🟠 Precisa de revisão com o código |
| [HU-02](historias-usuario/HU-02.md) | Geração de Parcelas | `financeiro` | 🟠 Precisa de revisão com o código |
| [HU-03](historias-usuario/HU-03.md) | Gerar Boleto Individual | `financeiro` | 🟠 Precisa de revisão com o código |
| [HU-04](historias-usuario/HU-04.md) | Pagamento de Parcela | `financeiro` | 🟠 Precisa de revisão com o código |
| [HU-05](historias-usuario/HU-05.md) | Reajuste de Parcelas | `financeiro` | 🟠 Precisa de revisão com o código |
| [HU-06](historias-usuario/HU-06.md) | Bloqueio de Boleto por Reajuste | `contratos`/`financeiro` | 🟠 Precisa de revisão com o código |
| [HU-07](historias-usuario/HU-07.md) | Gerar Carnê (Lote de Boletos) | `financeiro` | 🟠 Precisa de revisão com o código |
| [HU-08](historias-usuario/HU-08.md) | Segunda Via de Boleto | `financeiro` | 🟠 Precisa de revisão com o código |
| [HU-09](historias-usuario/HU-09.md) | Quitação Manual / Antecipação | `financeiro` | 🟠 Precisa de revisão com o código |
| [HU-10](historias-usuario/HU-10.md) | Quitação via OFX (Extrato Bancário) | `financeiro` | 🟠 Precisa de revisão com o código |
| [HU-11](historias-usuario/HU-11.md) | Calcular Rescisão Contratual | `contratos` | 🟠 Precisa de revisão com o código |
| [HU-12](historias-usuario/HU-12.md) | Calcular Cessão de Direitos | `contratos` | 🟠 Precisa de revisão com o código |
| [HU-13](historias-usuario/HU-13.md) | Link Público de Boleto | `financeiro` | 🟠 Precisa de revisão com o código |
| [HU-14](historias-usuario/HU-14.md) | Gestão de Prestações Intermediárias | `contratos` | 🟠 Precisa de revisão com o código |
| [HU-15](historias-usuario/HU-15.md) | Importação de Índices Econômicos | `contratos` | 🟠 Precisa de revisão com o código |
| [HU-16](historias-usuario/HU-16.md) | CNAB — Remessa e Retorno Bancário | `financeiro` | 🟠 Precisa de revisão com o código |
| [HU-17](historias-usuario/HU-17.md) | Renegociação de Parcelas | `financeiro` | 🟠 Precisa de revisão com o código |
| [HU-18](historias-usuario/HU-18.md) | Relatórios Financeiros e Dashboard | `financeiro` | 🟠 Precisa de revisão com o código |
| [HU-19](historias-usuario/HU-19.md) | Chatbot WhatsApp — Atendimento Automático | `notificacoes` | 🟠 Precisa de revisão com o código |
| [HU-20](historias-usuario/HU-20.md) | Notificações e Cobrança Automática | `notificacoes` | 🟠 Precisa de revisão com o código |
| [HU-21](historias-usuario/HU-21.md) | Portal do Comprador — Autoatendimento | `portal_comprador` | 🟠 Precisa de revisão com o código |
| [HU-22](historias-usuario/HU-22.md) | Mapa Interativo de Lotes | `core` | 🟠 Precisa de revisão com o código |
| [HU-23](historias-usuario/HU-23.md) | Ciclo Mensal de Cobrança CNAB — Remessa + Retorno (Contadora) | `financeiro` | 🟠 Precisa de revisão com o código |
| [HU-24](historias-usuario/HU-24.md) | Geração Mensal de Boletos — tela dedicada por escopo (Contadora) | `financeiro` | 🟠 Precisa de revisão com o código |
| [HU-25](historias-usuario/HU-25.md) | Hub "Cobrança do Mês" — assistente de ciclo mensal (Contadora) | `financeiro` | 🟠 Precisa de revisão com o código |
| [HU-26](historias-usuario/HU-26.md) | Painel de Conciliação & Saúde da Cobrança | `financeiro` | 🟠 Precisa de revisão com o código |
| [HU-27](historias-usuario/HU-27.md) | Reorganização do Menu (navegação orientada à Contadora) | `core` | 🟠 Precisa de revisão com o código |
| [HU-28](historias-usuario/HU-28.md) | Cadastro e gestão de usuários | `accounts`, `core`, `portal_comprador` | 🟠 Precisa de revisão com o código |
| [HU-29](historias-usuario/HU-29.md) | Pagamento parcial e estorno | `financeiro` | ⏳ Implementação futura — não implementado |

---

## Mockups / Protótipos

Um modelo de tela por HU, com a identidade visual do sistema. Cada arquivo mostra
as telas e estados da HU (principal, formulário, erro, vazio, resultado) e, abaixo
de cada tela, anotações numeradas que citam os critérios (CA), regras (RN) e
cenários (CT). O que a HU propõe e ainda não existe no código aparece como
**PROPOSTA**; o que a HU não decide aparece como **a definir**.

📐 **[Galeria dos modelos de tela →](mockups/index.html)** — 28 HUs, 29 arquivos.

| HU | Modelo | HU | Modelo |
|----|--------|----|--------|
| HU-01 | [Criação de contrato](mockups/HU-01-wizard-contrato.html) | HU-15 | [Índices econômicos](mockups/HU-15-indices.html) |
| HU-02 | [Geração de parcelas](mockups/HU-02-parcelas.html) | HU-16 | [Arquivos do banco (CNAB)](mockups/HU-16-cnab-arquivos.html) |
| HU-03 | [Gerar boleto individual](mockups/HU-03-gerar-boleto.html) | HU-17 | [Renegociação](mockups/HU-17-renegociacao.html) |
| HU-04 | [Pagamento de parcela](mockups/HU-04-pagamento.html) | HU-18 | [Relatórios financeiros](mockups/HU-18-relatorios.html) |
| HU-05 | [Reajuste](mockups/HU-05-reajuste.html) | HU-19 | [Chatbot WhatsApp](mockups/HU-19-chatbot-whatsapp.html) |
| HU-06 | [Bloqueio por reajuste](mockups/HU-06-bloqueio-reajuste.html) | HU-20 | [Notificações](mockups/HU-20-notificacoes.html) |
| HU-07 | [Carnê](mockups/HU-07-carne-layout.html) | HU-21 | [Portal do comprador](mockups/HU-21-portal-comprador.html) |
| HU-08 | [Segunda via](mockups/HU-08-segunda-via.html) | HU-22 | [Mapa de lotes](mockups/HU-22-mapa-lotes.html) |
| HU-09 | [Quitação e antecipação](mockups/HU-09-antecipacao.html) | HU-23 | [Preparar arquivo](mockups/HU-23-remessa-layout.html) · [Respostas do banco](mockups/HU-23-retorno-layout.html) |
| HU-10 | [Baixa pelo OFX](mockups/HU-10-importacao-ofx.html) | HU-24 | [Gerar boletos do mês](mockups/HU-24-geracao-layout.html) |
| HU-11 | [Rescisão](mockups/HU-11-rescisao.html) | HU-25 | [Cobrança do Mês](mockups/HU-25-cobranca-hub-layout.html) |
| HU-12 | [Cessão de direitos](mockups/HU-12-cessao-direitos.html) | HU-26 | [Conciliação e saúde](mockups/HU-26-conciliacao-saude-layout.html) |
| HU-13 | [Link público do boleto](mockups/HU-13-link-publico.html) | HU-27 | [Menu por rotina](mockups/HU-27-menu-layout.html) |
| HU-14 | [Intermediárias](mockups/HU-14-intermediarias.html) | HU-28 | [Usuários](mockups/HU-28-usuarios.html) |

> Os modelos são HTML estático, sem CDN nem JavaScript: abrem direto no navegador a
> partir do repositório baixado. Novas telas partem de [`_modelo.html`](mockups/_modelo.html).

---

## Convenções

- **Numeração de HU**: sequencial a partir de `HU-01`. A próxima HU livre é **HU-29**.
- **⚠️ Numeração distinta no ROADMAP**: o [`ROADMAP.md`](../../ROADMAP.md) usa uma numeração
  *interna* `HU-360` (e sub-tarefas `HU-01..HU-13` da seção 13) que é **independente**
  deste índice. Ao referenciar, use o prefixo `HU-360/HU-xx` para evitar ambiguidade.
- **Mockups**: nomear como `HU-XX-<tela>.html` (ou `.png`), sempre vinculados a uma HU.
- **Status**: 🟠 indica que a documentação alterada ainda precisa ser conferida com a implementação e os testes.

---

## Documentação relacionada (fora deste hub)

- [Documentação geral](../README.md) — manuais, deploy, APIs, arquitetura
- [SISTEMA.md](../../SISTEMA.md) — o que está implementado (técnico)
- [ROADMAP.md](../../ROADMAP.md) — pendentes e prioridades
