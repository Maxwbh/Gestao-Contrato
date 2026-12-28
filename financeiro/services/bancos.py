"""
Tabela de bancos suportados pela integração BRCobrança.

Fonte primária: discovery via API do boleto_cnab_api (probe dinâmico).
Fallback estático: tabela abaixo (sincronizada com kivanio/brcobrança).

Uso:
    from financeiro.services import bancos
    lista = await bancos.obter_bancos(brcobranca_url)  # via API
    print(bancos.nome('104'))   # Caixa Econômica Federal
    print(bancos.layouts_cnab('001'))     # remessa: ('CNAB_240', 'CNAB_400')
    print(bancos.layouts_retorno('001'))  # retorno: ('CNAB_400',)
"""

import json
import logging
import time

import requests

logger = logging.getLogger(__name__)

# ── Tabela estática (fallback quando o motor está indisponível) ──────────────
# Fonte: GET /api/bancos do motor offline (pyCobrança / boleto_cnab_api) em
# produção, sincronizada em 2026-12-01. Contém SÓ os bancos que o motor atende.
#   layouts_cnab     → layouts de REMESSA que o motor gera
#   layouts_retorno  → layouts de RETORNO que o motor lê (POST /api/retorno)
#   pix              → boleto híbrido (Pix) disponível
#   carteiras        → carteiras declaradas pelo motor. Informativo: na geração
#                      do boleto o motor só recusa carteira fora da lista no C6
#                      (testado); a validação obrigatória fica em
#                      CAMPOS_BANCO_VALIDACAO.
# Bancos fora desta tabela (Inter, Nubank, Cresol, Original, Mercantil,
# Votorantim…) não têm boleto no motor offline: só via provedor on-line.
BANCOS_SUPORTADOS: dict[str, dict] = {
    '001': {'brcobranca_id': 'banco_brasil', 'nome': 'Banco do Brasil',
            'layouts_cnab': ('CNAB_240', 'CNAB_400'), 'layouts_retorno': ('CNAB_400',),
            'pix': True, 'carteiras': ('11', '12', '15', '16', '17', '18', '31', '51')},
    '004': {'brcobranca_id': 'banco_nordeste', 'nome': 'Banco do Nordeste - BNB',
            'layouts_cnab': ('CNAB_400',), 'layouts_retorno': ('CNAB_400',),
            'pix': False, 'carteiras': ('21', '41')},
    '021': {'brcobranca_id': 'banestes', 'nome': 'Banestes',
            'layouts_cnab': (), 'layouts_retorno': (),
            'pix': False, 'carteiras': ('11',)},
    '033': {'brcobranca_id': 'santander', 'nome': 'Santander',
            'layouts_cnab': ('CNAB_240', 'CNAB_400'), 'layouts_retorno': ('CNAB_240', 'CNAB_400'),
            'pix': True, 'carteiras': ('101', '102', '201')},
    '041': {'brcobranca_id': 'banrisul', 'nome': 'Banrisul',
            'layouts_cnab': ('CNAB_400',), 'layouts_retorno': ('CNAB_400',),
            'pix': False, 'carteiras': ('1', '2')},
    '070': {'brcobranca_id': 'banco_brasilia', 'nome': 'BRB - Banco de Brasília',
            'layouts_cnab': ('CNAB_400',), 'layouts_retorno': ('CNAB_400',),
            'pix': False, 'carteiras': ('1', '2')},
    '085': {'brcobranca_id': 'ailos', 'nome': 'Cecred / Ailos',
            'layouts_cnab': ('CNAB_240',), 'layouts_retorno': ('CNAB_240',),
            'pix': False, 'carteiras': ('1',)},
    '097': {'brcobranca_id': 'credisis', 'nome': 'Credisis',
            'layouts_cnab': ('CNAB_400',), 'layouts_retorno': ('CNAB_400',),
            'pix': False, 'carteiras': ('18',)},
    '104': {'brcobranca_id': 'caixa', 'nome': 'Caixa Econômica Federal',
            'layouts_cnab': ('CNAB_240',), 'layouts_retorno': ('CNAB_240',),
            'pix': True, 'carteiras': ('1', '2')},
    '136': {'brcobranca_id': 'unicred', 'nome': 'Unicred',
            'layouts_cnab': ('CNAB_240', 'CNAB_400'), 'layouts_retorno': ('CNAB_400',),
            'pix': False, 'carteiras': ('21',)},
    '237': {'brcobranca_id': 'bradesco', 'nome': 'Bradesco',
            'layouts_cnab': ('CNAB_400',), 'layouts_retorno': ('CNAB_400',),
            'pix': True, 'carteiras': ('06', '09', '19', '21', '22')},
    '336': {'brcobranca_id': 'banco_c6', 'nome': 'C6 Bank',
            'layouts_cnab': ('CNAB_400',), 'layouts_retorno': ('CNAB_400',),
            'pix': True, 'carteiras': ('10', '20')},
    '341': {'brcobranca_id': 'itau', 'nome': 'Itaú',
            'layouts_cnab': ('CNAB_400',), 'layouts_retorno': ('CNAB_400',),
            'pix': True, 'carteiras': ('104', '108', '109', '112', '115', '121', '147', '150', '175', '176', '196')},
    '399': {'brcobranca_id': 'hsbc', 'nome': 'HSBC',
            'layouts_cnab': (), 'layouts_retorno': (),
            'pix': False, 'carteiras': ('CNR', 'CSB')},
    '422': {'brcobranca_id': 'safra', 'nome': 'Safra',
            'layouts_cnab': (), 'layouts_retorno': (),
            'pix': False, 'carteiras': ('1', '2')},
    '745': {'brcobranca_id': 'citibank', 'nome': 'Citibank',
            'layouts_cnab': ('CNAB_400',), 'layouts_retorno': (),
            'pix': False, 'carteiras': ('1', '2', '3')},
    '748': {'brcobranca_id': 'sicredi', 'nome': 'Sicredi',
            'layouts_cnab': ('CNAB_240',), 'layouts_retorno': ('CNAB_240',),
            'pix': False, 'carteiras': ('1', '3')},
    '756': {'brcobranca_id': 'sicoob', 'nome': 'Sicoob',
            'layouts_cnab': ('CNAB_240', 'CNAB_400'), 'layouts_retorno': ('CNAB_240',),
            'pix': True, 'carteiras': ('1', '3', '9')},
}

# ── Cache em memória do resultado do probe (ttl 60 min) ───────────────────────
_cache: dict = {}           # {'bancos': [...], 'ts': float}
_CACHE_TTL = 3600           # segundos


# ── Helpers (operam sobre a tabela estática) ──────────────────────────────────

def nome(codigo: str) -> str:
    """Nome legível do banco pelo código. Retorna o código se não suportado."""
    spec = BANCOS_SUPORTADOS.get(codigo)
    return spec['nome'] if spec else (codigo or '—')


def brcobranca_id(codigo: str) -> str | None:
    """Identificador do banco no BRCobrança, ou None se não suportado."""
    spec = BANCOS_SUPORTADOS.get(codigo)
    return spec['brcobranca_id'] if spec else None


def layouts_cnab(codigo: str) -> tuple:
    """Layouts de remessa CNAB suportados pelo banco na BRCobrança."""
    spec = BANCOS_SUPORTADOS.get(codigo)
    return spec['layouts_cnab'] if spec else ()


def layouts_retorno(codigo: str) -> tuple:
    """Layouts de retorno CNAB que o motor lê para o banco."""
    spec = BANCOS_SUPORTADOS.get(codigo)
    return spec.get('layouts_retorno', ()) if spec else ()


def layouts_ciclo(codigo: str) -> tuple:
    """Layouts que fecham o ciclo no motor: geram remessa E leem o retorno."""
    retorno = layouts_retorno(codigo)
    return tuple(l for l in layouts_cnab(codigo) if l in retorno)


def layout_padrao(codigo: str) -> str:
    """Layout sugerido para uma conta nova: o primeiro que fecha o ciclo."""
    return (layouts_ciclo(codigo) or layouts_cnab(codigo) or ('CNAB_400',))[0]


def suporta_cnab(codigo: str, layout: str) -> bool:
    """True se o banco suporta o layout de remessa específico."""
    return layout in layouts_cnab(codigo)


def suportado(codigo: str) -> bool:
    """True se o banco está na integração BRCobrança."""
    return codigo in BANCOS_SUPORTADOS


# ── Validação de campos da conta por banco (BRCobrança) ───────────────────────
# Fonte: gem brcobrança v12.8.1 (https://github.com/Maxwbh/brcobranca).
# Comprimentos referem-se ao NÚMERO (sem o dígito verificador), em semântica
# 'max' (compatível com a validação anterior do formulário). 'valores' restringe
# a carteira a um conjunto que o próprio BRCobrança valida na inclusão.
CAMPOS_BANCO_VALIDACAO: dict[str, dict] = {
    '001': {'agencia': {'max': 4}, 'conta': {'max': 8}, 'carteira': {'max': 2}},
    '033': {'agencia': {'max': 4}, 'conta': {'max': 9}},
    '041': {'agencia': {'max': 4}, 'conta': {'max': 9}, 'carteira': {'max': 1}},
    '104': {'agencia': {'max': 4}, 'carteira': {'max': 1}},
    '136': {'carteira': {'max': 2}},
    '237': {'agencia': {'max': 4}, 'conta': {'max': 7}, 'carteira': {'max': 2}},
    '336': {'agencia': {'max': 4}, 'conta': {'max': 8}, 'carteira': {'valores': ('10', '20')}},
    '341': {'agencia': {'max': 4}, 'conta': {'max': 5}},
    '748': {'agencia': {'max': 4}, 'conta': {'max': 5}, 'carteira': {'max': 1}},
    '756': {'agencia': {'max': 4}, 'conta': {'max': 8}, 'carteira': {'valores': ('1', '3', '9')}},
}

_ROTULO_CAMPO = {'agencia': 'a agência', 'conta': 'a conta', 'carteira': 'a carteira'}


def _digitos_numero(valor: str) -> str:
    """Parte numérica (sem DV) de um campo '1234-5' / '1234 5' / '1234/5' → '1234'."""
    if not valor:
        return ''
    s = valor.strip()
    for sep in ('-', ' ', '/'):
        if sep in s:
            s = s.split(sep, 1)[0]
            break
    return ''.join(ch for ch in s if ch.isdigit())


def _erro_tamanho(qtd_digitos: int, regra: dict, rotulo: str, banco_nome: str) -> str | None:
    if 'exato' in regra and qtd_digitos != regra['exato']:
        return f"Para {banco_nome}, {rotulo} deve ter exatamente {regra['exato']} dígitos (tem {qtd_digitos})."
    if 'max' in regra and qtd_digitos > regra['max']:
        return f"Para {banco_nome}, {rotulo} deve ter no máximo {regra['max']} dígitos (tem {qtd_digitos})."
    if 'min' in regra and qtd_digitos < regra['min']:
        return f"Para {banco_nome}, {rotulo} deve ter no mínimo {regra['min']} dígitos (tem {qtd_digitos})."
    return None


def validar_campos_conta(codigo: str, *, agencia: str = '', conta: str = '',
                         carteira: str = '') -> dict[str, str]:
    """
    Valida agência, conta e carteira conforme as regras do banco na BRCobrança.

    Comprimentos consideram só o número (DV é descartado). Banco fora da tabela
    não impõe restrições.

    Returns:
        dict {campo: mensagem} — vazio quando tudo válido. Chaves possíveis:
        'agencia', 'conta', 'carteira'.
    """
    regras = CAMPOS_BANCO_VALIDACAO.get(codigo)
    if not regras:
        return {}

    banco_nome = nome(codigo)
    erros: dict[str, str] = {}

    for campo, valor in (('agencia', agencia), ('conta', conta)):
        regra = regras.get(campo)
        if not regra:
            continue
        digitos = _digitos_numero(valor)
        if not digitos:
            continue  # presença/obrigatoriedade é tratada à parte
        msg = _erro_tamanho(len(digitos), regra, _ROTULO_CAMPO[campo], banco_nome)
        if msg:
            erros[campo] = msg

    regra_cart = regras.get('carteira')
    cart = (carteira or '').strip()
    if regra_cart and cart:
        if 'valores' in regra_cart:
            if cart not in regra_cart['valores']:
                permitidos = ', '.join(regra_cart['valores'])
                erros['carteira'] = (
                    f"Para {banco_nome}, a carteira deve ser uma de: {permitidos}."
                )
        else:
            digitos = ''.join(ch for ch in cart if ch.isdigit())
            msg = _erro_tamanho(len(digitos), regra_cart, _ROTULO_CAMPO['carteira'], banco_nome)
            if msg:
                erros['carteira'] = msg

    return erros


def validar_layout_cnab(codigo: str, layout: str) -> str | None:
    """
    Valida o layout CNAB da conta contra o motor.

    - O banco precisa gerar REMESSA no layout escolhido.
    - Se existe layout que também lê o RETORNO, o escolhido precisa ser um
      deles: senão a remessa sai, mas o retorno do banco não é processado
      (ex.: Banco do Brasil gera 240, mas o motor só lê retorno 400).

    Banco sem remessa CNAB no motor não restringe o layout (a conta não entra
    em remessa — HU-23 RN-16). Retorna mensagem de erro ou None.
    """
    layouts = layouts_cnab(codigo)
    if not layouts or not layout:
        return None
    if layout not in layouts:
        disponiveis = ', '.join(l.replace('_', ' ') for l in layouts)
        return (
            f"{nome(codigo)} não suporta {layout.replace('_', ' ')} no motor de cobrança. "
            f"Layouts disponíveis: {disponiveis}."
        )
    ciclo = layouts_ciclo(codigo)
    if ciclo and layout not in ciclo:
        return (
            f"{nome(codigo)} gera remessa em {layout.replace('_', ' ')}, mas o motor só lê o "
            f"retorno em {', '.join(l.replace('_', ' ') for l in ciclo)}. "
            f"Use {ciclo[0].replace('_', ' ')} para fechar o ciclo remessa → retorno."
        )
    return None


def validar_provider_banco(codigo: str, provider: str) -> str | None:
    """Cobrança on-line só em banco que a tem (core.models.PROVIDERS_POR_BANCO)."""
    from core.models import provider_online_do_banco
    provider = provider or 'pycobranca'
    if not codigo or provider in ('pycobranca', 'brcobranca'):
        return None
    online = provider_online_do_banco(codigo)
    if provider == online:
        return None
    if not online:
        return f"{nome(codigo) or codigo} não tem cobrança on-line no sistema: use Off-line."
    return f"A cobrança on-line de {nome(codigo) or codigo} é {online}, não {provider}."


def validar_banco_offline(codigo: str, provider: str) -> str | None:
    """
    Conta no motor offline (provider pyCobrança) exige banco atendido pelo motor.
    Banco fora da tabela só funciona por provedor on-line. Retorna erro ou None.
    """
    if not codigo or (provider or 'pycobranca') not in ('pycobranca', 'brcobranca'):
        return None
    if codigo in BANCOS_SUPORTADOS:
        return None
    return (
        f"O banco {codigo} não é atendido pelo motor offline (boleto/CNAB). "
        "Escolha um banco suportado ou um provedor on-line."
    )


def validar_conta(codigo: str, *, provider: str = '', layout_cnab: str = '', agencia: str = '',
                  conta: str = '', carteira: str = '') -> dict[str, str]:
    """Todas as regras do motor para uma conta bancária: {campo: mensagem}."""
    erros = validar_campos_conta(codigo, agencia=agencia, conta=conta, carteira=carteira)
    erro = validar_banco_offline(codigo, provider)
    if erro:
        erros['banco'] = erro
    erro = validar_provider_banco(codigo, provider)
    if erro:
        erros['provider'] = erro
    if (provider or 'pycobranca') in ('pycobranca', 'brcobranca'):
        erro = validar_layout_cnab(codigo, layout_cnab)
        if erro:
            erros['layout_cnab'] = erro
    return erros


# ── Discovery via API ─────────────────────────────────────────────────────────

_STUB_BOLETO = {
    "nosso_numero": "1",
    "valor": "1.00",
    "cedente": "Teste",
    "sacado": "Teste",
    "sacado_documento": "00000000000",
    "sacado_endereco": "Rua Teste",
    "cedente_documento": "00000000000000",
    "agencia": "0001",
    "conta_corrente": "00001",
    "carteira": "1",
    "data_vencimento": "2099/12/31",
    "data_documento": "2024/01/01",
}

_STUB_EMPRESA = {
    "empresa_mae": "Teste",
    "documento_cedente": "00000000000000",
    "agencia": "0001",
    "agencia_dv": "0",
    "conta_corrente": "00001",
    "digito_conta": "0",
    "convenio": "000001",
    "carteira": "1",
    "sequencial_remessa": 1,
    "codigo_cedente": "000001",
}

# Frases nas mensagens de erro da BRCobrança que indicam que o banco NÃO é
# reconhecido (vs. erros de validação de dados onde o banco É reconhecido).
_ERROS_BANCO_DESCONHECIDO = (
    "uninitialized constant",
    "undefined method",
    "not supported",
    "bank not found",
    "banco nao suportado",
    "invalid bank",
)


def _banco_reconhecido_por_resposta(resp_text: str) -> bool:
    """
    Distingue erro de 'banco desconhecido' de 'dados inválidos mas banco OK'.
    Retorna True se o banco é reconhecido (mesmo que os dados estejam errados).
    """
    lower = resp_text.lower()
    return not any(p in lower for p in _ERROS_BANCO_DESCONHECIDO)


def _probe_boleto(brcobranca_url: str, brc_id: str, timeout: int = 5) -> bool:
    """
    Testa se o banco é suportado para boleto via GET /api/boleto/data.
    Retorna True se o banco é reconhecido pela BRCobrança.
    """
    try:
        resp = requests.get(
            f"{brcobranca_url}/api/boleto/data",
            params={"bank": brc_id, "data": json.dumps(_STUB_BOLETO)},
            headers={"Accept": "application/vnd.BoletoApi-v1+json"},
            timeout=timeout,
        )
        return _banco_reconhecido_por_resposta(resp.text)
    except Exception:
        return False


def _probe_remessa(brcobranca_url: str, brc_id: str, formato: str, timeout: int = 5) -> bool:
    """
    Testa se o banco/layout é suportado para remessa via POST /api/remessa.
    Retorna True se o banco+formato é reconhecido pela BRCobrança.
    """
    try:
        payload = {"banco": brc_id, "formato": formato, "pagamentos": [], **_STUB_EMPRESA}
        resp = requests.post(
            f"{brcobranca_url}/api/remessa",
            json=payload,
            timeout=timeout,
        )
        return _banco_reconhecido_por_resposta(resp.text)
    except Exception:
        return False


def descobrir_bancos(brcobranca_url: str, usar_cache: bool = True) -> list[dict]:
    """
    Descobre bancos e layouts suportados via GET /api/bancos (endpoint dedicado).
    Fallback: probe individual por banco via /api/boleto/data e /api/remessa.

    Resultado é cacheado por _CACHE_TTL segundos.

    Returns:
        Lista de dicts: [{codigo, nome, brcobranca_id, suporta_boleto,
                          layouts_cnab: ['CNAB_240', ...]}, ...]
    """
    global _cache

    agora = time.monotonic()
    if usar_cache and _cache and (agora - _cache.get('ts', 0)) < _CACHE_TTL:
        return _cache['bancos']

    # Tenta endpoint dedicado /api/bancos (documentado no OpenAPI)
    try:
        resp = requests.get(
            f"{brcobranca_url}/api/bancos",
            headers={"Accept": "application/vnd.BoletoApi-v1+json"},
            timeout=10,
        )
        if resp.status_code == 200:
            resultado = []
            for item in resp.json():
                brc_id = item.get('banco', '')
                codigo = item.get('codigo', '')
                # Normaliza layouts CNAB a partir dos campos remessa/retorno da API
                remessa = item.get('remessa') or {}
                formatos = remessa.get('formatos') or []
                layouts: list[str] = []
                if 'cnab240' in formatos:
                    layouts.append('CNAB_240')
                if 'cnab400' in formatos:
                    layouts.append('CNAB_400')
                ret = item.get('retorno') or {}
                fmt_ret = (ret.get('formatos') or []) if ret.get('suportado') else []
                layouts_ret = [k for f, k in (('cnab240', 'CNAB_240'), ('cnab400', 'CNAB_400')) if f in fmt_ret]
                resultado.append({
                    'codigo': codigo,
                    'nome': item.get('nome', brc_id),
                    'brcobranca_id': brc_id,
                    'suporta_boleto': bool((item.get('boleto') or {}).get('suportado', True)),
                    'layouts_cnab': layouts,
                    'layouts_retorno': layouts_ret,
                })
            _cache = {'bancos': resultado, 'ts': agora}
            logger.info("BRCobrança discovery via /api/bancos: %d bancos", len(resultado))
            return resultado
    except Exception as e:
        logger.debug("BRCobrança /api/bancos indisponível, usando probe: %s", e)

    # Fallback: probe individual por banco (API sem /api/bancos)
    resultado = []
    for codigo, spec in BANCOS_SUPORTADOS.items():
        brc_id = spec['brcobranca_id']

        suporta_boleto = _probe_boleto(brcobranca_url, brc_id)

        layouts = []
        for fmt, key in [('cnab240', 'CNAB_240'), ('cnab400', 'CNAB_400')]:
            if _probe_remessa(brcobranca_url, brc_id, fmt):
                layouts.append(key)

        resultado.append({
            'codigo': codigo,
            'nome': spec['nome'],
            'brcobranca_id': brc_id,
            'suporta_boleto': suporta_boleto,
            'layouts_cnab': layouts,
            'layouts_retorno': list(spec.get('layouts_retorno', ())),  # sem probe de retorno
        })
        logger.debug("probe banco=%s boleto=%s layouts=%s", codigo, suporta_boleto, layouts)

    _cache = {'bancos': resultado, 'ts': agora}
    logger.info("BRCobrança discovery por probe: %d bancos", len(resultado))
    return resultado


def descobrir_bancos_fallback(brcobranca_url: str | None = None) -> list[dict]:
    """
    Tenta discovery via API; se BRCobrança estiver indisponível usa fallback estático.
    """
    if brcobranca_url:
        try:
            r = requests.get(f"{brcobranca_url}/", timeout=3)
            if r.status_code in (200, 404, 405):
                return descobrir_bancos(brcobranca_url)
        except Exception:
            pass

    logger.warning("BRCobrança indisponível — usando tabela estática de bancos")
    return [
        {
            'codigo': cod,
            'nome': spec['nome'],
            'brcobranca_id': spec['brcobranca_id'],
            'suporta_boleto': True,
            'layouts_cnab': list(spec['layouts_cnab']),
        }
        for cod, spec in BANCOS_SUPORTADOS.items()
    ]
