<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../docs/brand/svg/ms-assinatura-horizontal-fundo-escuro.svg">
  <img src="../docs/brand/svg/ms-assinatura-horizontal-fundo-claro.svg" alt="M&S do Brasil" height="44">
</picture>

# Central de documentação — Gestão de Contratos

Porta de entrada da documentação. A visão do produto está no [README](../README.md).

Desenvolvido por **Maxwell da Silva Oliveira** (maxwbh@gmail.com) — M&S do Brasil LTDA (contato@msbrasil.inf.br)

---

## Índice

### Análise de Produto (HUs + Mockups) centralizado
- **[Hub de Análise](analise/README.md)** — Histórias de Usuário, mockups/protótipos e análise de negócio em um só lugar
- **[Índice Mestre das HUs](analise/historias-usuario/INDICE.md)** — matriz de rastreabilidade, personas e fluxo macro

### Principal
- **[README.md](../README.md)** — Visão geral, telas, instalação rápida
- **[CHANGELOG.md](../CHANGELOG.md)** — Histórico de versões
- **[SISTEMA.md](../SISTEMA.md)** — Documentação técnica do sistema (o que está implementado)
- **[ROADMAP.md](../ROADMAP.md)** — Pendentes, prioridades e plano de testes (novas implementações)

### Manuais do Usuário Final
- **[Manual do Contador (Administrador)](manual_contador.md)** — Acesso completo: contratos, financeiro, relatórios, administração
- **[Manual da Imobiliária / Vendedor](manual_imobiliaria.md)** — Acesso filtrado por imobiliária: contratos, boletos, reajustes
- **[Manual do Comprador](manual_comprador.md)** — Portal do comprador: entrada para o Guia do Usuário e o FAQ
- **[Manual de Usuários (Administrador)](manual_usuarios.md)** — Cadastro e gestão de usuários do sistema (perfil, credencial, acessos)

### Deploy e Infraestrutura
- **[Guia Completo de Deploy](deployment/DEPLOY.md)** — Render, Docker, VPS
- **[Render.com](deployment/RENDER.md)** — Configuração passo a passo
- **[Render sem Shell](deployment/RENDER_NO_SHELL.md)** — Alternativas para plano gratuito
- **[Variáveis de Ambiente](deployment/ENV_PARAMETROS.md)** — Todas as variáveis necessárias
- **[CronJob / Tarefas Agendadas](deployment/CRONJOB.md)** — Reajustes, notificações, CNAB

### Desenvolvimento
- **[Setup Local](development/SETUP.md)** — Configuração do ambiente de desenvolvimento
- **[Dados de Teste](development/TEST_DATA.md)** — Como gerar dados de teste
- **[Padrão de Interface](development/PADRAO_INTERFACE.md)** — Ícones por ação, dicas, avisos, confirmação, botões de processamento e movimento
- **[Histórias de Usuário](analise/README.md)** — centralizadas em `docs/analise/` 
- **[Testes](../tests/README.md)** — Estrutura de testes e como executar

### APIs e Integrações
- **[Boleto-API — HUs da Cobrança Registrada (BAPI-01..41)](api/BOLETO_API_HUS.md)** — épico multi-método C6/Sicoob: credenciais cifradas, webhook, estados, Pix Automático, painel de conciliação
- **[Boleto-API — Cenários de Teste (boleto fake)](analise/CENARIOS_TESTE_BOLETO_API.md)** — massa de dados e ciclo de vida sem API de banco
- **[BRCobrança — leitura do retorno](integracao/brcobranca-retorno.md)** — banco do cabeçalho, campo do motivo da ocorrência e o que foi confirmado na gem
- **[ViaCEP](api/VIACEP_INTEGRACAO.md)** — Busca de endereços por CEP

### Arquitetura
- **[Arquitetura e integrações](architecture/README.md)** — Módulos, bancos suportados, integrações, execução agendada (cron × Celery), fluxo de cobrança
- **[Figuras do README](assets/readme/gerar_figuras.py)** — Gerador do banner e dos diagramas (SVG)
- **[Estrutura de Dados](architecture/ESTRUTURA_DADOS.md)** — Modelos e relacionamentos
- **[Grids do Sistema](GRIDS_STATUS.md)** — Status de parcelas, boletos e CNAB nas tabelas AG Grid

### Compliance e Regulamentações
- **[LGPD](compliance/LGPD.md)** — Tratamento de dados pessoais (documento de referência; não é certificação de conformidade)
- **[CNPJ Alfanumérico 2026](compliance/CNPJ_2026.md)** — Formato IN RFB nº 2229/2024 — implementado ✅

### Portal do Comprador
- **[Documentação Detalhada](portal_comprador/PORTAL_COMPRADOR.md)** — Modelos, regras das telas, segurança, configuração, URLs, APIs, testes
- **[Guia do Usuário](portal_comprador/GUIA_USUARIO.md)** — Passo a passo de cada tela, com prints
- **[Perguntas Frequentes](portal_comprador/FAQ.md)** — Dúvidas comuns do comprador
- **[Prints do portal](screenshots/portal/)** — Telas em desktop e celular (dados fictícios)
- **[Roadmap](portal_comprador/ROADMAP_PORTAL.md)** — Funcionalidades pendentes e priorizadas

### Troubleshooting
- **[Problemas Comuns](troubleshooting/COMMON_ISSUES.md)** — Soluções para erros frequentes

---

## Histórico de Atualizações

- **2026-12-01**: versão 3.2.1 publicada: link de pagamento, revisão das HUs, identidade visual M&S do Brasil, licença MIT e tabela de bancos ([CHANGELOG](../CHANGELOG.md))
- **2026-12-01**: README institucional na identidade da M&S do Brasil (diagramas claro/escuro com variante compacta, galeria de telas, limitações conhecidas, resultado real da suíte e cobertura); seção do motor de cobrança offline em [Arquitetura](architecture/README.md#motor-de-cobrança-offline)
- **2026-05-25**: CNPJ alfanumérico 2026 implementado (IN RFB 2229/2024); manuais do usuário final (Contador, Imobiliária, Comprador); Importação de Contratos via IA (34.7); 1335 testes passando
- **2026-04-20**: Portal do Comprador expandido — historico unificado, simulador antecipação, upload comprovante, PWA, push notifications
- **2026-03-30**: Consolidação de TODOs em `ROADMAP.md`; remoção de arquivos defasados
- **2025-11-26**: Reorganização completa da documentação
- **2025-11-24**: Correção de erros 500 na geração de boletos
- **2025-11-23**: Implementação inicial

---

<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../docs/brand/svg/ms-assinatura-horizontal-fundo-escuro.svg">
  <img src="../docs/brand/svg/ms-assinatura-horizontal-fundo-claro.svg" alt="M&S do Brasil" height="36">
</picture>

<sub>Um projeto **M&S do Brasil** · [msbrasil.inf.br](https://msbrasil.inf.br) · contato@msbrasil.inf.br</sub>

</div>
