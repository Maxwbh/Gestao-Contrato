# BRCobrança — leitura do arquivo de retorno (resposta do banco)

> **Atualização (12/2026): Cobrança_API 3.x.** O motor de cobrança passou a ser
> o Cobrança_API (<https://github.com/Maxwbh/cobranca-api>, engine PyCobrança),
> e o contrato do retorno mudou. Conferido contra o serviço real com o arquivo de
> exemplo público do próprio projeto (`postman/fixtures/retorno_cnab400_bb.ret`):
>
> - a resposta de `POST /api/retorno` é a **lista** de registros (antes,
>   `{"retornos": [...]}`); o sistema aceita os dois formatos;
> - as datas vêm **como o banco escreveu**: `DDMMAA` no CNAB 400 e `DDMMAAAA`
>   no CNAB 240 (antes, `AAAA-MM-DD`); o sistema converte os três;
> - **`motivo_ocorrencia` agora é o rótulo da ocorrência** ("Liquidação
>   normal"), não a lista de códigos. Os códigos do motivo vêm em **`motivos`**
>   (lista), que o sistema passa a ler. Sem `motivos`, `motivo_ocorrencia` só é
>   lido como motivo quando contém apenas códigos (compatibilidade com o
>   BRCobrança);
> - valores (`valor_titulo`, `valor_pago`) já vêm em reais, como o sistema lê.
>
> As seções abaixo registram a conferência feita no BRCobrança e continuam
> valendo para entender os códigos por banco.

Conferência feita em 12/2026 para as decisões 5 e 8 da entrega 2 da Revisão de
UX: banco do cabeçalho e motivo da ocorrência. Este documento registra o que foi
confirmado no código-fonte do BRCobrança, onde foi confirmado e o que ficou sem
confirmação.

## Fontes consultadas

| Fonte | Versão lida | Observação |
|---|---|---|
| Gem `brcobranca`, fork usado pelo motor: <https://github.com/maxwbh/brcobranca> (branch `master`) | commit `ba1e025c3556a1c07c78357e45494596466e06d3` | É a gem que o `Gemfile` do `boleto_cnab_api` usa (ver `Dockerfile.brcobranca`). |
| Gem `brcobranca` original: <https://github.com/kivanio/brcobranca> (branch `master`) | commit `9e28ee273444a098b88aa1742452e28d8d189de1` | Mesmos campos de motivo nos bancos que existem nos dois. |
| API REST original: <https://github.com/akretion/boleto_cnab_api> | commit `2f9de82fa8f52947487a97fc4a49bf98e53ffa6a` | `lib/boleto_api.rb`, recurso `retorno`. |
| API REST usada em produção: <https://github.com/Maxwbh/boleto_cnab_api> | **não lida** | Repositório inacessível nesta conferência. |

A documentação em texto da gem (`README.md`, `docs/api_referencia.md`) só diz que
o retorno expõe "código, motivo, data, sequencial" (`dados_ocorrencia`). As
posições e o formato estão no código das classes `Brcobranca::Retorno::*`, citado
abaixo.

## 1. Banco do cabeçalho (decisão 5) — confirmado

A própria gem lê o código do banco no registro header para escolher a classe do
banco:

- CNAB 400: `lib/brcobranca/retorno/cnab400/base.rb`, `codigo_banco_do_arquivo`:
  `header[76..78]`, isto é, **posições 77 a 79**.
- CNAB 240: `lib/brcobranca/retorno/cnab240/base.rb`, `codigo_banco_do_arquivo`:
  `header[0..2]`, isto é, **posições 1 a 3**.
- `lib/brcobranca.rb`, `Brcobranca.detectar_banco`: mesmas posições
  ("Posições 1-3 no CNAB240", "Posições 77-79 no CNAB400").
- No CNAB 400, a gem trata `033` e `353` como Santander.

O sistema lê essas mesmas posições antes de chamar o motor
(`financeiro/services/cnab_service.py`, `codigo_banco_do_cabecalho`). O motor é
chamado com o banco da conta (`bank=...`), então sem essa conferência um arquivo
de outro banco seria lido no layout errado. Se o código for diferente do banco da
conta, o arquivo fica com status de erro e nenhum registro é processado. Se não
houver código de banco válido no cabeçalho (vazio, `000` ou não numérico), o
processamento segue e o sistema mostra um aviso.

## 2. Campo do motivo da ocorrência (decisão 8) — confirmado

- O campo é **`motivo_ocorrencia`**, declarado em
  `lib/brcobranca/retorno/base.rb` (`attr_accessor` e `ATRIBUTOS`).
- O valor é uma **lista de códigos**: cada classe recorta o trecho do registro em
  pares de caracteres e descarta brancos e `00`
  (`motivos.scan(/.{2}/).reject(&:blank?).reject { |motivo| motivo == '00' }`).
  No C6 (CNAB 400) os códigos têm 4 caracteres e o descarte é de `0000`.
- A API REST serializa esse atributo com o mesmo nome
  (`akretion/boleto_cnab_api`, `lib/boleto_api.rb`, `RETORNO_FIELDS` inclui
  `:motivo_ocorrencia`), e o JSON traz a lista.
- Não existem na gem os nomes `motivos_ocorrencia` nem `motivo_rejeicao` como
  atributo de retorno (`motivo_rejeicao` aparece só em comentários de layout).

Por isso o sistema passou a ler o motivo **só de `motivo_ocorrencia`**
(`cnab_service.py`, `processar_retorno`); a normalização em
`retorno_situacao.normalizar_motivos` já aceita a lista.

## 3. Códigos: FEBRABAN ou layout de cada banco

O que a gem mostra, por posição lida:

| Layout / classe | Posições lidas (1-based) | Origem dos códigos |
|---|---|---|
| CNAB 240 genérico, Caixa, Sicoob, Sicredi, Ailos (`retorno_cnab240.rb`, `cnab240/*.rb`) | Segmento T, 214 a 223 | Campo "Motivo da Ocorrência" do layout FEBRABAN 240. |
| CNAB 240 Santander (`cnab240/santander.rb`) | `208..117` (intervalo vazio) | Falha na gem: o motivo do Santander 240 sempre chega vazio. |
| CNAB 400 Bradesco (`cnab400/bradesco.rb`) | 319 a 328 ("motivo_rejeicao") | Tabela do Bradesco. |
| CNAB 400 Itaú e genérico (`cnab400/itau.rb`, `retorno_cnab400.rb`) | 378 a 385 ("erros_msg") | Tabela do Itaú. |
| CNAB 400 Santander (`cnab400/santander.rb`) | 137 a 146 | Tabela do Santander. |
| CNAB 400 Unicred (`cnab400/unicred.rb`) | 319 a 326 | Tabela da Unicred. |
| CNAB 400 C6 (`cnab400/banco_c6.rb`) | 378 a 393, códigos de 4 caracteres | Tabela do C6. |
| CNAB 400 Banco do Brasil (`cnab400/banco_brasil.rb`) | 87 a 88 | A gem anota essas posições como "natureza do recebimento", não como motivo de recusa. |
| CNAB 400 Banrisul, BRB, BNB | 383 a 392; 365 a 394; 280 a 394 | Trechos de cada banco, sem recorte em códigos. |

Conclusão:

- No **CNAB 240**, o campo lido é o campo FEBRABAN de motivo, e o mapa
  `MOTIVOS_REJEICAO` (códigos FEBRABAN) se aplica diretamente.
- No **CNAB 400**, a gem lê posições próprias de cada banco e **não traduz nem
  documenta** a tabela de códigos. Ela não diz se esses códigos seguem a
  FEBRABAN. Isso **não foi confirmado**: o sistema mantém o mapa FEBRABAN como
  referência (decisão 8). Códigos fora do mapa mostram a descrição do banco e
  "Consulte o banco".

## 4. Pontos não confirmados

- **Formato dos valores na API usada em produção.** O sistema lê `valor_titulo`
  e `valor_pago` já em reais (ex.: `"150.00"`). Na gem, o valor pago se chama
  `valor_recebido` e vem como texto sem vírgula (ex.: `"0000000010050"`). A
  conversão e o nome `valor_pago` devem estar no `Maxwbh/boleto_cnab_api`, que
  não pôde ser lido. A decisão 6 (alerta de valor divergente) usa esses dois
  campos como o sistema já os grava.
- **Tabelas de motivo do CNAB 400 por banco**: ver seção 3.
