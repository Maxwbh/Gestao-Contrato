"""
Gera as figuras do README (banner e diagramas) em SVG.

- Texto convertido em curvas (Inter, SIL Open Font License): o SVG não depende
  de fonte instalada nem de fonte remota.
- Diagramas em duas variantes (clara/escura) para o <picture> do README.
- O logotipo é copiado do kit de marca (docs/brand/svg), sem redesenho.

Uso (a fonte não é versionada):
    pip install fonttools
    # baixe Inter[opsz,wght].ttf (github.com/rsms/inter) para uma pasta
    python docs/assets/readme/gerar_figuras.py /caminho/da/pasta/da/fonte

Nenhum SVG desta pasta é editado à mão: mude este script e gere de novo.
"""
import os
import re
import sys

from fontTools.pens.svgPathPen import SVGPathPen
from fontTools.pens.transformPen import TransformPen
from fontTools.ttLib import TTFont
from fontTools.varLib.instancer import instantiateVariableFont

AQUI = os.path.dirname(os.path.abspath(__file__))
RAIZ = os.path.abspath(os.path.join(AQUI, '..', '..', '..'))
FONTE = os.path.join(sys.argv[1] if len(sys.argv) > 1 else '.', 'Inter[opsz,wght].ttf')

# ── Paleta (docs/brand/tokens/tokens.css, kit v0.7) ───────────────────────────
TEMAS = {
    'claro': dict(fundo='#F4F7FC', cartao='#FFFFFF', borda='#DDE5F2', titulo='#0B1533', texto='#35425E',
                  apoio='#5F6C88', azul='#1D4ED8', ciano='#0891B2', seta='#5F6C88', faixa='#E8EEFC',
                  numero_txt='#FFFFFF', destaque_cartao='#0D1B4B', destaque_txt='#FFFFFF', destaque_apoio='#A9B6D3'),
    'escuro': dict(fundo='#0B1533', cartao='#0D1B4B', borda='#24377F', titulo='#FFFFFF', texto='#DDE5F2',
                   apoio='#A9B6D3', azul='#5B8CFF', ciano='#06B6D4', seta='#A9B6D3', faixa='#16286A',
                   numero_txt='#0B1533', destaque_cartao='#16286A', destaque_txt='#FFFFFF', destaque_apoio='#A9B6D3'),
}

# ── Texto em curvas ───────────────────────────────────────────────────────────
_cache = {}


def _fonte(peso, display=False):
    chave = (peso, display)
    if chave not in _cache:
        f = TTFont(FONTE)
        _cache[chave] = instantiateVariableFont(f, {'wght': peso, 'opsz': 32 if display else 14})
    return _cache[chave]


def largura(s, tam, peso=400, display=False):
    f = _fonte(peso, display)
    gs, cmap, upm = f.getGlyphSet(), f.getBestCmap(), f['head'].unitsPerEm
    return sum(gs[cmap.get(ord(c), cmap[ord('?')])].width for c in s) * tam / upm


_glifos = {}   # (peso, display, glifo) -> (id, d) — definidos uma vez por arquivo


def texto(s, x, y, tam, cor, peso=400, ancora='start', display=False):
    """Linha de texto em curvas; y = linha de base. Cada glifo é definido uma vez
    em <defs> (em unidades da fonte) e reaproveitado com <use>."""
    f = _fonte(peso, display)
    gs, cmap, upm = f.getGlyphSet(), f.getBestCmap(), f['head'].unitsPerEm
    esc = tam / upm
    w = largura(s, tam, peso, display)
    x0 = x - w / 2 if ancora == 'middle' else (x - w if ancora == 'end' else x)
    usos = []
    cx = x0
    for c in s:
        g = cmap.get(ord(c), cmap[ord('?')])
        chave = (peso, display, g)
        if chave not in _glifos:
            pen = SVGPathPen(gs, ntos=lambda v: str(round(v)))
            gs[g].draw(pen)
            _glifos[chave] = (f'g{len(_glifos)}', pen.getCommands())
        gid, d = _glifos[chave]
        if d:
            usos.append(f'<use href="#{gid}" transform="matrix({esc:.4f} 0 0 {-esc:.4f} {cx:.1f} {y:.1f})"/>')
        cx += gs[g].width * esc
    return f'<g fill="{cor}">{"".join(usos)}</g>' if usos else ''


def linhas(ls, x, y, tam, cor, peso=400, ancora='start', entre=1.35):
    return ''.join(texto(l, x, y + i * tam * entre, tam, cor, peso, ancora) for i, l in enumerate(ls))


def svg(w, h, corpo, titulo, desc):
    defs = ''.join(f'<path id="{gid}" d="{d}"/>' for gid, d in _glifos.values() if d)
    _glifos.clear()
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}" '
            f'role="img" aria-labelledby="t d"><title id="t">{titulo}</title><desc id="d">{desc}</desc>'
            f'<defs>{defs}</defs>{corpo}</svg>\n')


def seta_defs(t):
    return (f'<defs><marker id="seta" viewBox="0 0 10 10" refX="8.5" refY="5" markerWidth="7" markerHeight="7" '
            f'orient="auto-start-reverse"><path d="M0 0L10 5L0 10z" fill="{t["seta"]}"/></marker>'
            f'<marker id="setaz" viewBox="0 0 10 10" refX="8.5" refY="5" markerWidth="7" markerHeight="7" '
            f'orient="auto-start-reverse"><path d="M0 0L10 5L0 10z" fill="{t["ciano"]}"/></marker></defs>')


def linha(x1, y1, x2, y2, cor, tracejado=False, marcador='seta', inicio=False, w=1.6):
    dash = ' stroke-dasharray="5 5"' if tracejado else ''
    ini = f' marker-start="url(#{marcador})"' if inicio else ''
    return (f'<path d="M{x1} {y1}L{x2} {y2}" stroke="{cor}" stroke-width="{w}" fill="none"{dash}'
            f' marker-end="url(#{marcador})"{ini}/>')


def caixa(x, y, w, h, t, preenchimento=None, borda=None, rx=10, tracejado=False):
    dash = ' stroke-dasharray="6 5"' if tracejado else ''
    return (f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{rx}" fill="{preenchimento or t["cartao"]}" '
            f'stroke="{borda or t["borda"]}" stroke-width="1.4"{dash}/>')


def cabecalho(t, w, titulo, sub):
    return (f'<rect width="{w}" height="100%" rx="16" fill="{t["fundo"]}"/>'
            + texto(titulo, 32, 50, 26, t['titulo'], 700, display=True)
            + texto(sub, 32, 78, 14.5, t['apoio']))


# ── Ciclo de vida do contrato ────────────────────────────────────────────────
def ciclo(t):
    W, H = 1000, 490
    etapas = [
        ('Cadastro', ['Wizard do contrato,', 'imóvel e comprador']),
        ('Planejamento', ['Parcelas Price/SAC,', 'intermediárias, juros']),
        ('Reajuste', ['IPCA, IGP-M, INCC…', 'por ciclo de 12 meses']),
        ('Cobrança', ['Boleto, carnê, Pix e', 'link de pagamento']),
        ('Conciliação', ['Retorno CNAB,', 'webhook, OFX, manual']),
        ('Acompanhamento', ['Dashboard, relatórios,', 'portal e notificações']),
    ]
    c = seta_defs(t) + cabecalho(t, W, 'Ciclo de vida do contrato',
                                 'Visão funcional. Reajuste, cobrança e conciliação se repetem a cada ciclo.')
    x0, y0, cw, ch, gap = 22, 118, 146, 150, 16
    for i, (nome, desc) in enumerate(etapas):
        x = x0 + i * (cw + gap)
        destaque = i in (2, 3, 4)
        c += caixa(x, y0, cw, ch, t)
        c += f'<circle cx="{x + 26}" cy="{y0 + 30}" r="14" fill="{t["azul"] if destaque else t["apoio"]}"/>'
        c += texto(str(i + 1), x + 26, y0 + 35.5, 15, t['numero_txt'], 700, 'middle')
        c += texto(nome, x + 14, y0 + 75, 14.5, t['titulo'], 600)
        c += linhas(desc, x + 14, y0 + 102, 12.5, t['texto'])
        if i < len(etapas) - 1:
            c += linha(x + cw + 3, y0 + ch / 2, x + cw + gap - 3, y0 + ch / 2, t['seta'])
    # volta do ciclo: conciliação → reajuste
    xa, xb = x0 + 4 * (cw + gap) + cw / 2, x0 + 2 * (cw + gap) + cw / 2
    yb = y0 + ch
    c += (f'<path d="M{xa} {yb + 4}C{xa} {yb + 64} {xb} {yb + 64} {xb} {yb + 6}" stroke="{t["ciano"]}" '
          f'stroke-width="2" fill="none" marker-end="url(#setaz)"/>')
    c += texto('a cada ciclo de reajuste', (xa + xb) / 2, yb + 74, 13, t['ciano'], 600, 'middle')
    # eventos a qualquer momento
    y = 372
    c += f'<rect x="22" y="{y}" width="{W - 44}" height="96" rx="10" fill="{t["faixa"]}"/>'
    c += texto('A qualquer momento do contrato', 45, y + 32, 15, t['titulo'], 600)
    chips = ['Renegociação de parcelas', 'Antecipação e quitação', '2ª via com encargos',
             'Rescisão', 'Cessão de direitos']
    cx, cy = 45, y + 52
    for ch_ in chips:
        w = largura(ch_, 13) + 28
        if cx + w > W - 45:
            cx, cy = 45, cy + 40
        c += f'<rect x="{cx}" y="{cy}" width="{w:.1f}" height="30" rx="15" fill="{t["cartao"]}" stroke="{t["borda"]}"/>'
        c += texto(ch_, cx + 14, cy + 20, 13, t['texto'])
        cx += w + 10
    return svg(W, H, c, 'Ciclo de vida do contrato',
               'Cadastro, planejamento das parcelas, reajuste, cobrança, conciliação e acompanhamento. '
               'Reajuste, cobrança e conciliação se repetem a cada ciclo; renegociação, antecipação, '
               '2ª via, rescisão e cessão podem ocorrer a qualquer momento.')


# ── Arquitetura ──────────────────────────────────────────────────────────────
def arquitetura(t):
    W, H = 1000, 640
    c = seta_defs(t) + cabecalho(t, W, 'Arquitetura e integrações',
                                 'Componentes e integrações conferidos no código (settings, urls, services e tasks).')
    # coluna de usuários
    usuarios = [('Operação', ['Contabilidade e imobiliária']),
                ('Comprador', ['Portal PWA, Web Push']),
                ('Ferramentas de BI', ['API com token (Bearer)'])]
    for i, (n, d) in enumerate(usuarios):
        y = 130 + i * 92
        c += caixa(25, y, 205, 72, t)
        c += texto(n, 41, y + 30, 14.5, t['titulo'], 600)
        c += linhas(d, 41, y + 52, 12.5, t['apoio'])
        c += linha(232, y + 36, 288, y + 36, t['seta'])
    # aplicação
    ax, ay, aw, ah = 292, 118, 380, 300
    c += caixa(ax, ay, aw, ah, t, preenchimento=t['destaque_cartao'], borda=t['destaque_cartao'], rx=14)
    c += texto('Gestão de Contratos', ax + 20, ay + 38, 19, t['destaque_txt'], 700, display=True)
    c += texto('Django 6 · Python 3.12 · Gunicorn', ax + 20, ay + 62, 13, t['destaque_apoio'])
    modulos = [('core', 'cadastros e acessos'), ('contratos', 'contratos e índices'),
               ('financeiro', 'parcelas e cobrança'), ('notificacoes', 'e-mail, SMS, WhatsApp'),
               ('portal_comprador', 'autoatendimento'), ('accounts', 'login e senhas')]
    for i, (m, d) in enumerate(modulos):
        mx, my = ax + 20 + (i % 2) * 175, ay + 84 + (i // 2) * 66
        c += f'<rect x="{mx}" y="{my}" width="165" height="54" rx="8" fill="#FFFFFF" fill-opacity="0.08" stroke="#FFFFFF" stroke-opacity="0.25"/>'
        c += texto(m, mx + 12, my + 23, 13.5, '#FFFFFF', 600)
        c += texto(d, mx + 12, my + 42, 11.5, t['destaque_apoio'])
    # infraestrutura
    infra = [('PostgreSQL', ['dados'], False, True),
             ('Celery + Redis', ['worker e beat'], True, True),
             ('Cron externo', ['/api/tasks/'], False, False)]
    for i, (n, d, opc, ida_e_volta) in enumerate(infra):
        x = ax + i * 130
        y = 452
        c += caixa(x, y, 120, 70, t, tracejado=opc)
        c += texto(n, x + 12, y + 28, 13.5, t['titulo'], 600)
        c += linhas(d, x + 12, y + 49, 11, t['apoio'])
        c += (linha(x + 60, ay + ah + 2, x + 60, y - 3, t['seta'], inicio=True) if ida_e_volta
              else linha(x + 60, y - 3, x + 60, ay + ah + 2, t['seta']))
    # integrações
    integ = [('Motor offline pyCobrança', ['Boleto, remessa e retorno CNAB'], False),
             ('Cobrança-API', ['C6, Sicoob, Inter · webhook'], True),
             ('IBGE e Banco Central', ['Índices de reajuste'], False),
             ('SMTP · Twilio · WhatsApp', ['Evolution/Meta · webhook'], True),
             ('IA (Claude, Gemini)', ['Importação de contratos, chatbot'], False)]
    for i, (n, d, volta) in enumerate(integ):
        y = 118 + i * 84
        c += caixa(730, y, 245, 66, t)
        c += texto(n, 746, y + 28, 14, t['titulo'], 600)
        c += linhas(d, 746, y + 49, 12, t['apoio'])
        c += linha(ax + aw + 2, y + 33, 726, y + 33, t['ciano'] if volta else t['seta'],
                   marcador='setaz' if volta else 'seta', inicio=volta)
    # legenda
    ly = 560
    c += f'<path d="M25 {ly}h34" stroke="{t["seta"]}" stroke-width="1.6" marker-end="url(#seta)"/>'
    c += texto('chamada da aplicação', 68, ly + 4.5, 12.5, t['texto'])
    c += f'<path d="M215 {ly}h34" stroke="{t["ciano"]}" stroke-width="1.6" marker-end="url(#setaz)" marker-start="url(#setaz)"/>'
    c += texto('também envia eventos à aplicação (webhook)', 258, ly + 4.5, 12.5, t['texto'])
    c += f'<rect x="560" y="{ly - 9}" width="30" height="18" rx="4" fill="none" stroke="{t["borda"]}" stroke-dasharray="5 4" stroke-width="1.4"/>'
    c += texto('opcional: exigido pelas rotinas da cobrança registrada', 600, ly + 4.5, 12.5, t['texto'])
    c += texto('Módulos são apps Django; cada usuário só enxerga as imobiliárias a que tem acesso.', 25, ly + 46, 12.5, t['apoio'])
    return svg(W, H, c, 'Arquitetura e integrações',
               'Usuários (operação, comprador, BI) acessam a aplicação Django com os módulos core, contratos, '
               'financeiro, notificacoes, portal_comprador e accounts. Ela usa PostgreSQL, Celery com Redis '
               '(opcional) e um cron externo, e integra o motor offline pyCobrança, a Cobrança-API (C6, Sicoob, '
               'Inter), IBGE e Banco Central, SMTP, Twilio e WhatsApp, e serviços de IA.')


# ── Fluxo de cobrança ────────────────────────────────────────────────────────
def cobranca(t):
    W, H = 1000, 700
    c = seta_defs(t) + cabecalho(t, W, 'Fluxo de cobrança bancária',
                                 'Dois trilhos por conta bancária, conforme o provedor escolhido. Fluxo principal, sem todas as exceções.')

    def trilho(y, titulo, sub, etapas, nota):
        s = f'<rect x="25" y="{y}" width="{W - 50}" height="232" rx="12" fill="{t["faixa"]}"/>'
        s += texto(titulo, 45, y + 34, 16, t['titulo'], 700, display=True)
        s += texto(sub, 45, y + 56, 12.5, t['apoio'])
        n = len(etapas)
        gap = 20
        cw = (W - 90 - gap * (n - 1)) / n
        for i, (nome, desc) in enumerate(etapas):
            x = 45 + i * (cw + gap)
            s += caixa(x, y + 76, cw, 104, t)
            s += texto(nome, x + 12, y + 104, 13.5, t['titulo'], 600)
            s += linhas(desc, x + 12, y + 126, 11.5, t['texto'])
            if i < n - 1:
                s += linha(x + cw + 2, y + 128, x + cw + gap - 2, y + 128, t['seta'])
        s += texto(nota, 45, y + 212, 12, t['apoio'])
        return s

    c += trilho(104, 'Cobrança offline — motor pyCobrança (CNAB)',
                'Conta com provedor pyCobrança. Sem credencial do banco: o arquivo é que registra o título.',
                [('Boleto ou carnê', ['PDF gerado pelo', 'motor (multi-boleto)']),
                 ('Remessa CNAB', ['Arquivo 240 ou 400', 'por conta bancária']),
                 ('Banco', ['Registra e devolve', 'o arquivo de retorno']),
                 ('Retorno CNAB', ['Upload do .ret;', 'rejeição volta a Gerado']),
                 ('Baixa', ['Parcela paga, contrato', 'quitado no fim'])],
                'Também: baixa manual, conciliação por extrato OFX e 2ª via com encargos.')
    c += trilho(352, 'Cobrança registrada — Cobrança-API (C6 · Sicoob · Inter)',
                'Conta com provedor on-line. Registro na hora, credenciais cifradas por conta.',
                [('Registro on-line', ['Boleto, BoletoPix, Pix,', 'Pix Automático, link']),
                 ('Banco / gateway', ['Liquidação pelo', 'pagador']),
                 ('Eventos', ['Webhook HMAC (push),', 'polling e fila CIP*']),
                 ('Máquina de estados', ['Rejeita evento fora', 'de ordem; idempotente']),
                 ('Baixa', ['Parcela paga, contrato', 'quitado no fim'])],
                '* Polling Sicoob (hora em hora), conciliação Pix (diária) e fila CIP (30 min) são tarefas do Celery beat.')
    # convergência
    y = 606
    c += caixa(25, y, W - 50, 66, t, preenchimento=t['destaque_cartao'], borda=t['destaque_cartao'])
    c += texto('Conciliação e saúde da cobrança', 45, y + 30, 15.5, t['destaque_txt'], 700, display=True)
    c += texto('% conciliado, recebido por origem (CNAB, webhook, Pix, OFX, manual), aging e reinclusão de rejeitados',
               45, y + 52, 12.5, t['destaque_apoio'])
    return svg(W, H, c, 'Fluxo de cobrança bancária',
               'Trilho offline: boleto ou carnê, remessa CNAB, banco, retorno CNAB e baixa. Trilho registrado: '
               'registro on-line na Cobrança-API, banco, eventos por webhook, polling e fila CIP, máquina de '
               'estados e baixa. Os dois terminam no painel de conciliação.')


# ── Banner ───────────────────────────────────────────────────────────────────
def banner():
    W, H = 1280, 420
    navy, ciano, branco, apoio = '#0D1B4B', '#06B6D4', '#FFFFFF', '#A9B6D3'
    kit = open(os.path.join(RAIZ, 'docs', 'brand', 'svg', 'ms-assinatura-horizontal-fundo-escuro.svg')).read()
    vb = re.search(r'viewBox="([^"]+)"', kit).group(1)
    miolo = kit[kit.index('>', kit.index('<svg')) + 1:kit.rindex('</svg>')]
    vw, vh = [float(v) for v in vb.split()[2:]]
    lh = 46
    c = f'<rect width="{W}" height="{H}" rx="18" fill="{navy}"/>'
    # grade discreta
    for gx in range(0, W, 40):
        c += f'<path d="M{gx} 0V{H}" stroke="#FFFFFF" stroke-opacity="0.035"/>'
    for gy in range(0, H, 40):
        c += f'<path d="M0 {gy}H{W}" stroke="#FFFFFF" stroke-opacity="0.035"/>'
    c += f'<svg x="64" y="56" width="{lh * vw / vh:.1f}" height="{lh}" viewBox="{vb}">{miolo}</svg>'
    c += texto('Gestão de Contratos', 64, 196, 58, branco, 700, display=True)
    c += texto('Plataforma de gestão financeira e contratual imobiliária', 66, 240, 21, apoio)
    c += f'<rect x="66" y="276" width="56" height="3" fill="{ciano}"/>'
    c += texto('Do contrato à baixa, num só lugar.', 66, 318, 22, ciano, 600)
    # ilustração: losango (motivo da marca) com contrato, imóvel, boleto e gráfico
    cx, cy = 1000, 210
    s = 2.2
    c += (f'<g fill="none" stroke-linejoin="round" stroke-linecap="round">'
          f'<path d="M{cx} {cy - 170}L{cx + 170} {cy}L{cx} {cy + 170}L{cx - 170} {cy}Z" stroke="#FFFFFF" stroke-opacity="0.18" stroke-width="{s}"/>'
          f'<path d="M{cx + 60} {cy - 120}L{cx + 180} {cy}L{cx + 60} {cy + 120}L{cx - 60} {cy}Z" stroke="{ciano}" stroke-opacity="0.35" stroke-width="{s}"/>')
    # contrato
    x, y = cx - 120, cy - 92
    c += (f'<path d="M{x} {y}h74l26 26v112h-100z" stroke="#FFFFFF" stroke-width="{s}"/>'
          f'<path d="M{x + 74} {y}v26h26" stroke="#FFFFFF" stroke-width="{s}"/>')
    for i in range(4):
        c += f'<path d="M{x + 16} {y + 42 + i * 16}h{68 - (i == 3) * 26}" stroke="{apoio}" stroke-width="{s}"/>'
    c += f'<path d="M{x + 16} {y + 118}c10-12 18 8 28-4s14 6 26-2" stroke="{ciano}" stroke-width="{s}"/>'
    # imóvel
    x, y = cx + 8, cy - 118
    c += (f'<path d="M{x} {y + 46}L{x + 44} {y + 8}L{x + 88} {y + 46}" stroke="#FFFFFF" stroke-width="{s}"/>'
          f'<path d="M{x + 12} {y + 38}v52h64v-52" stroke="#FFFFFF" stroke-width="{s}"/>'
          f'<path d="M{x + 36} {y + 90}v-28h16v28" stroke="{ciano}" stroke-width="{s}"/>')
    # boleto (código de barras)
    x, y = cx + 4, cy + 18
    c += f'<rect x="{x}" y="{y}" width="132" height="62" rx="6" stroke="#FFFFFF" stroke-width="{s}"/>'
    larg = [3, 1.5, 1.5, 3, 1.5, 3, 1.5, 1.5, 3, 1.5, 3, 3, 1.5, 1.5, 3, 1.5]
    bx = x + 14
    for i, lw in enumerate(larg):
        c += f'<path d="M{bx:.1f} {y + 14}v34" stroke="{ciano if i % 5 == 0 else apoio}" stroke-width="{lw}"/>'
        bx += 6.6
    # gráfico de barras crescente
    x, y = cx - 112, cy + 112
    for i, hh in enumerate((22, 34, 30, 48)):
        c += f'<path d="M{x + i * 18} {y}v-{hh}" stroke="{ciano if i == 3 else "#FFFFFF"}" stroke-width="7"/>'
    c += '</g>'
    return svg(W, H, c, 'Gestão de Contratos — M&amp;S do Brasil',
               'Banner do produto Gestão de Contratos, da M&amp;S do Brasil: plataforma de gestão financeira e '
               'contratual imobiliária. Do contrato à baixa, num só lugar.')


if __name__ == '__main__':
    saidas = {'hero-gestao-contratos.svg': banner()}
    for nome, fn in (('ciclo-contrato', ciclo), ('arquitetura-solucao', arquitetura), ('fluxo-cobranca', cobranca)):
        for tema, t in TEMAS.items():
            saidas[f'{nome}-{tema}.svg'] = fn(t)
    for nome, conteudo in saidas.items():
        with open(os.path.join(AQUI, nome), 'w', encoding='utf-8') as fh:
            fh.write(conteudo)
        print(f'{nome}: {len(conteudo) // 1024} KB')
