# Análise do Sistema — Hub Central

> **Diretório central de análise de produto** do Sistema de Gestão de Contratos.
> Reúne **Histórias de Usuário (HUs)**, **mockups/protótipos** e a análise de
> negócio em um único lugar. Toda nova HU, wireframe ou estudo de funcionalidade
> deve ser criado aqui.
>
> Desenvolvido por **Maxwell da Silva Oliveira** (maxwbh@gmail.com) — M&S do Brasil LTDA
> Última atualização: 2026-12-12

---

## Estrutura

```
docs/analise/
├── README.md              ← você está aqui (hub central)
├── historias-usuario/     ← Histórias de Usuário (HU-01 … HU-28) + INDICE
│   ├── INDICE.md          ← índice mestre: matriz de rastreabilidade + fluxo macro
│   ├── HU-01.md … HU-28.md
└── mockups/               ← protótipos visuais / wireframes (HTML, imagens)
    ├── HU-23-remessa-layout.html
    ├── HU-23-retorno-layout.html
    ├── HU-24-geracao-layout.html
    ├── HU-25-cobranca-hub-layout.html
    ├── HU-26-conciliacao-saude-layout.html
    └── HU-27-menu-layout.html
```

---

## Histórias de Usuário

[Alterações por HU e critérios de revisão](historias-usuario/INDICE.md#índice-de-histórias)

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

---

## Mockups / Protótipos

Wireframes e protótipos de alta fidelidade que acompanham as HUs.

| Mockup | HU | Descrição |
|--------|----|-----------|
| [HU-23-remessa-layout.html](mockups/HU-23-remessa-layout.html) | HU-23 | Tela de Gestão de Arquivos Remessa — Passos 1–4 (Tailwind + Material Symbols) |
| [HU-23-retorno-layout.html](mockups/HU-23-retorno-layout.html) | HU-23 | Tela de Processamento de Retorno Bancário — Passo 5 (Tailwind + Material Symbols) |
| [HU-24-geracao-layout.html](mockups/HU-24-geracao-layout.html) | HU-24 | Tela de Geração de Boletos do Mês + modal de configuração do lote (Tailwind + Material Symbols) |
| [HU-25-cobranca-hub-layout.html](mockups/HU-25-cobranca-hub-layout.html) | HU-25 | Hub "Cobrança do Mês" — stepper 1·2·3, KPIs do ciclo, painel do passo ativo, ação encadeada (Tailwind + Material Symbols) |
| [HU-26-conciliacao-saude-layout.html](mockups/HU-26-conciliacao-saude-layout.html) | HU-26 | Painel de Conciliação & Saúde — KPIs, recebido por origem, aging, pendências e rejeitados (Tailwind + Material Symbols) |
| [HU-27-menu-layout.html](mockups/HU-27-menu-layout.html) | HU-27 | Navbar com dropdown "Cobrança" aberto (hub + passo a passo + acompanhamento) e "Financeiro" enxuto (Tailwind + Material Symbols) |

> Para abrir um mockup HTML, faça o download e abra no navegador (usam CDN do Tailwind).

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
