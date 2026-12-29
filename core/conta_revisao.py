"""
D03 — Contas com banco e provedor incoerentes.

Regra (aplicada pela migração 0050 e usada pelo relatório `contas_em_revisao`):

  | Situação                                 | Tratamento                       |
  |------------------------------------------|----------------------------------|
  | Banco e provedor on-line compatíveis     | Mantém On-line                   |
  | Banco sem integração on-line             | Off-line + revisão               |
  | Banco com provedor on-line incompatível  | Off-line + revisão               |
  | Provedor off-line (pyCobrança/legado)    | Mantém Off-line                  |
  | Provedor vazio ou desconhecido           | Off-line + revisão               |

O código do banco, agência, conta, convênio e credenciais NUNCA são alterados.
Sem dependência de models: pode ser importado por migrações.
"""

OFFLINE = 'offline'
ONLINE = 'online'
PYCOBRANCA = 'pycobranca'

# Provedor on-line → código do banco que ele atende (igual a PROVIDERS_POR_BANCO).
BANCO_DO_PROVIDER_ONLINE = {'c6': '336', 'sicoob': '756', 'inter': '077'}
NOME_PROVIDER = {'c6': 'C6 Bank', 'sicoob': 'Sicoob', 'inter': 'Banco Inter'}
PROVIDERS_OFFLINE = {'pycobranca', 'brcobranca'}


def classificar(banco, provider):
    """
    Devolve (modo_cobranca, provider, motivo). `motivo` vazio = conta coerente,
    sem revisão. Nunca devolve um banco: o banco original é preservado.
    """
    banco = str(banco or '').strip()
    prov = str(provider or '').strip().lower()
    if prov in PROVIDERS_OFFLINE:
        return OFFLINE, PYCOBRANCA, ''
    if prov in BANCO_DO_PROVIDER_ONLINE:
        if banco == BANCO_DO_PROVIDER_ONLINE[prov]:
            return ONLINE, prov, ''
        nome = NOME_PROVIDER[prov]
        if banco not in BANCO_DO_PROVIDER_ONLINE.values():
            motivo = (f'O banco {banco or "(vazio)"} não tem cobrança on-line, mas a conta '
                      f'estava com o provedor {nome}. A conta passou a Off-line.')
        else:
            motivo = (f'O provedor on-line {nome} não atende o banco {banco}. '
                      f'A conta passou a Off-line.')
        return OFFLINE, PYCOBRANCA, motivo
    if not prov:
        return OFFLINE, PYCOBRANCA, 'Conta sem provedor de cobrança. A conta passou a Off-line.'
    return OFFLINE, PYCOBRANCA, (f'Provedor desconhecido ("{prov[:30]}"). '
                                 f'A conta passou a Off-line.')
