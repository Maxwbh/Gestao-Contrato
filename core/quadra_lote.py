"""D36 — quadra e lote como campos próprios do imóvel.

Funções puras (sem acesso ao banco), usadas pelo modelo `Imovel`, pela migração
de dados que preenche quadra/lote a partir da identificação antiga, pelo
formulário (duplicidade) e pelo relatório de registros a revisar.

O extrator é conservador: só devolve quadra e lote quando o texto traz
exatamente uma quadra e exatamente um lote, sem plural, lista ou intervalo.
Na dúvida, devolve None e o registro fica para revisão manual.
"""
import re
import unicodedata

# Código de quadra/lote: número com sufixo opcional (01, 12, 12A, 12-A, 03-B)
# ou até duas letras com número opcional (A, B, AB, A1). Palavras como "Sul" não
# são aceitas como código (evita "Quadra Sul" virar quadra "SUL").
_CODIGO = r'(?:\d{1,5}[A-Z]{0,2}|[A-Z]{1,2}\d{0,4})(?:-[0-9A-Z]{1,3})?'
_FIM_CODIGO = r'(?![0-9A-Z-])'
# Depois do prefixo: separador (espaço, ponto, dois-pontos, "nº") ou dígito colado.
_SEP = r'(?:[\s.:]+(?:N[º°O]?\.?\s*)?|N[º°]\s*|(?=\d))'

# Prefixos de uma letra só valem com ponto ("Q. 04", "L. 12") para não pegar
# "Rua L 5" ou "Bloco Q".
_PREFIXO_QUADRA = r'(?:QUADRA|QDA|QD|Q(?=\.))'
_PREFIXO_LOTE = r'(?:LOTE|LTE|LT|L(?=\.))'

_RE_QUADRA = re.compile(r'(?<![0-9A-Z])' + _PREFIXO_QUADRA + _SEP + '(' + _CODIGO + ')' + _FIM_CODIGO)
_RE_LOTE = re.compile(r'(?<![0-9A-Z])' + _PREFIXO_LOTE + _SEP + '(' + _CODIGO + ')' + _FIM_CODIGO)

# Sinais de mais de um lote/quadra no mesmo texto: plural ou lista/intervalo.
_RE_PLURAL = re.compile(r'(?<![0-9A-Z])(?:LOTES|QUADRAS|LTS|QDS)(?![0-9A-Z])')
_RE_LISTA_DEPOIS = re.compile(r'^\s*(?:,|/|&|\+|E\s|A\s|AO\s|ATE\s|-\s*\d)\s*\d')


def _normalizar_texto(texto):
    """Maiúsculas sem acentos (mantém º e ° para "nº")."""
    texto = (texto or '').replace('º', '\x01').replace('°', '\x02')
    sem_acento = unicodedata.normalize('NFKD', texto).encode('ascii', 'ignore').decode('ascii')
    return sem_acento.replace('\x01', 'º').replace('\x02', '°').upper()


def _unico(regex, texto):
    """Código do único match de `regex`; None se não houver ou houver mais de um,
    ou se o código vier seguido de outro (lista/intervalo: "10 e 11", "10/11")."""
    matches = list(regex.finditer(texto))
    if len(matches) != 1:
        return None
    m = matches[0]
    if _RE_LISTA_DEPOIS.match(texto[m.end():]):
        return None
    return m.group(1)


def extrair_quadra_lote(texto):
    """Extrai (quadra, lote) de um texto livre de identificação.

    >>> extrair_quadra_lote('Qd 3 Lt 12')
    ('3', '12')
    >>> extrair_quadra_lote('Lotes 10 e 11 Quadra B') is None
    True

    Devolve os códigos como estavam no texto (zeros à esquerda preservados:
    '09', '04'; letras em maiúsculas). None quando não há quadra e lote
    inequívocos — o registro fica para revisão manual.
    """
    texto = _normalizar_texto(texto)
    if not texto.strip() or _RE_PLURAL.search(texto):
        return None
    quadra = _unico(_RE_QUADRA, texto)
    lote = _unico(_RE_LOTE, texto)
    if not quadra or not lote:
        return None
    return quadra, lote


def normalizar_codigo(codigo):
    """Forma de comparação de quadra/lote: sem espaços, maiúsculas, sem zeros à
    esquerda no número inicial ('09' == '9', '012-a' == '12-A')."""
    codigo = re.sub(r'\s+', '', (codigo or '')).upper()
    if not codigo:
        return ''
    m = re.match(r'^0*(\d+)(.*)$', codigo)
    if m:
        return m.group(1) + m.group(2)
    return codigo


def normalizar_complemento(complemento):
    """Forma de comparação do complemento (desmembramento): espaços colapsados,
    sem acento, maiúsculas."""
    return ' '.join(_normalizar_texto(complemento).split())


def _chave_natural(codigo, tamanho=8, largura=40):
    """Chave de ordenação natural de largura fixa, só com letras e dígitos (a
    ordenação do PostgreSQL por idioma ignora pontuação e espaços, então a chave
    não pode depender deles). Números completados com zeros à esquerda e o
    código completado com '0' à direita: '2' < '10' < '12' < '12-A' < '13'.
    Vazio vai para o fim ('Z...')."""
    codigo = re.sub(r'[^0-9A-Z]', '', _normalizar_texto(codigo))
    if not codigo:
        return 'Z' * largura
    partes = re.findall(r'\d+|\D+', codigo)
    chave = ''.join(p.zfill(tamanho) if p.isdigit() else p for p in partes)
    return chave[:largura].ljust(largura, '0')


def chave_ordem(quadra, lote, complemento=''):
    """Chave de ordenação natural de um imóvel por quadra, lote e complemento."""
    resto = re.sub(r'[^0-9A-Z]', '', _normalizar_texto(complemento))
    return (_chave_natural(quadra) + _chave_natural(lote) + resto)[:120]
