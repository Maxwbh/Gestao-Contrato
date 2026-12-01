"""
Gera as figuras do README (banner e diagramas) em SVG.

- Texto convertido em curvas (Inter, SIL Open Font License): o SVG não depende
  de fonte instalada nem de fonte remota.
- Diagramas em variantes clara/escura e larga/compacta (celular) para o <picture> do README.
- O logotipo é copiado do kit de marca (docs/brand/svg), sem redesenho.

Versões usadas na geração atual (reproduzir com as mesmas):
    - fontTools 4.68.0                      pip install fonttools==4.68.0
    - Inter "Version 4.001;git-66647c0bb"   arquivo Inter[opsz,wght].ttf de
      github.com/google/fonts (ofl/inter), SHA-256
      29160a80ff49ddcab2c97711247e08b1fab27a484a329ce8b813d820dc559031
      (o script avisa se o arquivo for outro)

Uso (a fonte não é versionada):
    python docs/assets/readme/gerar_figuras.py /caminho/da/pasta/da/fonte

Validação: ao final, cada SVG é conferido (XML válido, sem <script>, sem
recurso externo). Exibição não depende de rede nem de fonte instalada.

Licenças: Inter sob SIL Open Font License 1.1 (o contorno das letras embutido
no SVG é uso permitido pela licença). O logotipo vem de docs/brand e segue os
termos de uso da marca (minuta), não a licença MIT do código.

Nenhum SVG desta pasta é editado à mão: mude este script e gere de novo.
"""
import hashlib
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
FONTE_SHA256 = '29160a80ff49ddcab2c97711247e08b1fab27a484a329ce8b813d820dc559031'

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
            usos.append(f'<use href="#{gid}" xlink:href="#{gid}" transform="matrix({esc:.4f} 0 0 {-esc:.4f} {cx:.1f} {y:.1f})"/>')
        cx += gs[g].width * esc
    return f'<g fill="{cor}">{"".join(usos)}</g>' if usos else ''


def linhas(ls, x, y, tam, cor, peso=400, ancora='start', entre=1.35):
    return ''.join(texto(l, x, y + i * tam * entre, tam, cor, peso, ancora) for i, l in enumerate(ls))


def svg(w, h, corpo, titulo, desc):
    defs = ''.join(f'<path id="{gid}" d="{d}"/>' for gid, d in _glifos.values() if d)
    _glifos.clear()
    return (f'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" viewBox="0 0 {w} {h}" width="{w}" height="{h}" '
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
    integ = [('Motor offline (boleto/CNAB)', ['boleto_cnab_api · remessa e retorno'], False),
             ('Cobrança-API', ['C6, Sicoob · Inter em homologação'], True),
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
               '(opcional) e um cron externo, e integra o motor offline de boleto e CNAB (boleto_cnab_api), a Cobrança-API (C6 e Sicoob; Inter '
               'em homologação), IBGE e Banco Central, SMTP, Twilio e WhatsApp, e serviços de IA.')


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

    c += trilho(104, 'Cobrança offline — motor de boleto e CNAB',
                'Conta com provedor pyCobrança (offline). Sem credencial do banco: o arquivo é que registra o título.',
                [('Boleto ou carnê', ['PDF gerado pelo', 'motor (multi-boleto)']),
                 ('Remessa CNAB', ['Arquivo 240 ou 400', 'por conta bancária']),
                 ('Banco', ['Registra e devolve', 'o arquivo de retorno']),
                 ('Retorno CNAB', ['Upload do .ret;', 'rejeição volta a Gerado']),
                 ('Baixa', ['Parcela paga, contrato', 'quitado no fim'])],
                'Também: baixa manual, conciliação por extrato OFX e 2ª via com encargos.')
    c += trilho(352, 'Cobrança registrada — Cobrança-API (C6 · Sicoob; Inter em homologação)',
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


# ── Variantes compactas (celular) ────────────────────────────────────────────
# Mesmo conteúdo, em coluna, para o <picture> servir em telas de até 600 px.
CW = 480


def cab_compacto(t, titulo, sub):
    c = f'<rect width="{CW}" height="100%" rx="14" fill="{t["fundo"]}"/>'
    c += texto(titulo, 20, 42, 23, t['titulo'], 700, display=True)
    c += linhas(sub, 20, 68, 14, t['apoio'])
    return c


def ciclo_compacto(t):
    etapas = [('Cadastro', ['Wizard, imóvel,', 'comprador']), ('Planejamento', ['Price/SAC,', 'intermediárias']),
              ('Reajuste', ['Índice oficial,', 'ciclo de 12 meses']), ('Cobrança', ['Boleto, carnê,', 'Pix, link']),
              ('Conciliação', ['Retorno CNAB,', 'webhook, OFX']), ('Acompanhamento', ['Dashboard, portal,', 'notificações'])]
    c = seta_defs(t) + cab_compacto(t, 'Ciclo de vida do contrato', ['Reajuste, cobrança e conciliação', 'se repetem a cada ciclo.'])
    w, h, gx, gy, y0 = 214, 112, 12, 12, 104
    for i, (nome, desc) in enumerate(etapas):
        x, y = 20 + (i % 2) * (w + gx), y0 + (i // 2) * (h + gy)
        c += caixa(x, y, w, h, t)
        c += f'<circle cx="{x + 24}" cy="{y + 26}" r="13" fill="{t["azul"] if i in (2, 3, 4) else t["apoio"]}"/>'
        c += texto(str(i + 1), x + 24, y + 31.5, 14, t['numero_txt'], 700, 'middle')
        c += texto(nome, x + 46, y + 31.5, 16, t['titulo'], 600)
        c += linhas(desc, x + 14, y + 66, 14, t['texto'])
    y = y0 + 3 * (h + gy) + 6
    c += f'<rect x="20" y="{y}" width="{CW - 40}" height="44" rx="10" fill="none" stroke="{t["ciano"]}" stroke-width="1.6"/>'
    c += texto('Etapas 3, 4 e 5 voltam a cada reajuste', CW / 2, y + 28, 14.5, t['ciano'], 600, 'middle')
    y += 60
    chips = ['Renegociação', 'Antecipação e quitação', '2ª via com encargos', 'Rescisão', 'Cessão de direitos']
    c += f'<rect x="20" y="{y}" width="{CW - 40}" height="176" rx="10" fill="{t["faixa"]}"/>'
    c += texto('A qualquer momento', 36, y + 30, 15.5, t['titulo'], 600)
    cx, cy = 36, y + 46
    for ch_ in chips:
        lw = largura(ch_, 14) + 26
        if cx + lw > CW - 36:
            cx, cy = 36, cy + 40
        c += f'<rect x="{cx}" y="{cy}" width="{lw:.1f}" height="30" rx="15" fill="{t["cartao"]}" stroke="{t["borda"]}"/>'
        c += texto(ch_, cx + 13, cy + 20, 14, t['texto'])
        cx += lw + 8
    return svg(CW, y + 196, c, 'Ciclo de vida do contrato',
               'Cadastro, planejamento, reajuste, cobrança, conciliação e acompanhamento; as etapas 3 a 5 voltam a '
               'cada reajuste; renegociação, antecipação, 2ª via, rescisão e cessão a qualquer momento.')


def _lista(t, itens, y, h=58, w=None, tracejados=()):
    c = ''
    w = w or CW - 40
    for i, (n, d) in enumerate(itens):
        c += caixa(20, y, w, h, t, tracejado=i in tracejados)
        c += texto(n, 34, y + 25, 15.5, t['titulo'], 600)
        c += texto(d, 34, y + 46, 13.5, t['apoio'])
        y += h + 10
    return c, y


def arquitetura_compacta(t):
    c = seta_defs(t) + cab_compacto(t, 'Arquitetura e integrações', ['Componentes conferidos no código.'])
    y = 92
    c += texto('Usuários', 20, y + 6, 14, t['apoio'], 600); y += 16
    parte, y = _lista(t, [('Operação', 'Contabilidade e imobiliária'), ('Comprador', 'Portal PWA, Web Push'),
                          ('Ferramentas de BI', 'API com token (Bearer)')], y)
    c += parte + linha(CW / 2, y - 6, CW / 2, y + 16, t['seta']); y += 22
    ah = 300
    c += caixa(20, y, CW - 40, ah, t, preenchimento=t['destaque_cartao'], borda=t['destaque_cartao'], rx=14)
    c += texto('Gestão de Contratos', 36, y + 34, 19, t['destaque_txt'], 700, display=True)
    c += texto('Django 6 · Python 3.12', 36, y + 58, 14, t['destaque_apoio'])
    mods = ['core', 'contratos', 'financeiro', 'notificacoes', 'portal_comprador', 'accounts']
    for i, m in enumerate(mods):
        mx, my = 36 + (i % 2) * 208, y + 78 + (i // 2) * 70
        c += f'<rect x="{mx}" y="{my}" width="196" height="58" rx="8" fill="#FFFFFF" fill-opacity="0.08" stroke="#FFFFFF" stroke-opacity="0.25"/>'
        c += texto(m, mx + 12, my + 35, 15, '#FFFFFF', 600)
    y += ah + 16
    c += texto('Infraestrutura', 20, y + 6, 14, t['apoio'], 600); y += 16
    parte, y = _lista(t, [('PostgreSQL', 'Banco de dados'), ('Celery + Redis (opcional)', 'Rotinas da cobrança registrada'),
                          ('Cron externo', 'HTTP em /api/tasks/')], y, tracejados=(1,))
    c += parte; y += 8
    c += texto('Integrações', 20, y + 6, 14, t['apoio'], 600); y += 16
    parte, y = _lista(t, [('Motor offline (boleto/CNAB)', 'boleto_cnab_api · remessa e retorno'),
                          ('Cobrança-API ↔ webhook', 'C6, Sicoob · Inter em homologação'),
                          ('IBGE e Banco Central', 'Índices de reajuste'),
                          ('SMTP · Twilio · WhatsApp ↔ webhook', 'Evolution e Meta'),
                          ('IA (Claude, Gemini)', 'Importação de contratos, chatbot')], y)
    c += parte
    c += texto('Tracejado: opcional. ↔: também envia eventos.', 20, y + 14, 13, t['apoio'])
    return svg(CW, y + 36, c, 'Arquitetura e integrações',
               'Usuários, aplicação Django com seis módulos, PostgreSQL, Celery com Redis (opcional), cron externo '
               'e integrações: motor offline, Cobrança-API, IBGE e Banco Central, mensageria e IA.')


def cobranca_compacta(t):
    c = seta_defs(t) + cab_compacto(t, 'Fluxo de cobrança bancária', ['Dois trilhos, conforme o provedor', 'da conta bancária.'])
    y = 104

    def trilho(y, titulo, sub, etapas, nota):
        s = texto(titulo, 20, y + 18, 16, t['titulo'], 700, display=True)
        s += texto(sub, 20, y + 40, 13.5, t['apoio']); y += 54
        for i, (n, d) in enumerate(etapas):
            s += caixa(20, y, CW - 40, 56, t)
            s += texto(n, 34, y + 24, 15, t['titulo'], 600)
            s += texto(d, 34, y + 44, 13.5, t['texto'])
            y += 56
            if i < len(etapas) - 1:
                s += linha(CW / 2, y + 2, CW / 2, y + 14, t['seta']); y += 16
        s += linhas(nota, 20, y + 22, 13, t['apoio'])
        return s, y + 22 + 13 * 1.35 * len(nota) + 10

    parte, y = trilho(y, 'Offline — motor de boleto e CNAB', 'Provedor pyCobrança, sem credencial do banco',
                      [('Boleto ou carnê', 'PDF gerado pelo motor'), ('Remessa CNAB', 'Arquivo 240 ou 400 por conta'),
                       ('Banco', 'Registra e devolve o retorno'), ('Retorno CNAB', 'Upload do .ret; rejeição volta a Gerado'),
                       ('Baixa', 'Parcela paga')],
                      ['Também: baixa manual, extrato OFX, 2ª via.'])
    c += parte
    parte, y = trilho(y, 'Registrada — Cobrança-API', 'C6 e Sicoob; Inter em homologação',
                      [('Registro on-line', 'Boleto, BoletoPix, Pix, Pix Automático, link'),
                       ('Banco / gateway', 'Liquidação pelo pagador'), ('Eventos', 'Webhook HMAC, polling e fila CIP*'),
                       ('Máquina de estados', 'Idempotente, rejeita fora de ordem'), ('Baixa', 'Parcela paga')],
                      ['* Polling, conciliação Pix e fila CIP', 'rodam no Celery beat.'])
    c += parte
    c += caixa(20, y, CW - 40, 74, t, preenchimento=t['destaque_cartao'], borda=t['destaque_cartao'])
    c += texto('Conciliação e saúde da cobrança', 34, y + 30, 15.5, t['destaque_txt'], 700, display=True)
    c += texto('% conciliado, recebido por origem, aging', 34, y + 54, 13.5, t['destaque_apoio'])
    return svg(CW, y + 94, c, 'Fluxo de cobrança bancária',
               'Trilho offline: boleto ou carnê, remessa CNAB, banco, retorno e baixa. Trilho registrado: registro na '
               'Cobrança-API, banco, eventos por webhook, polling e fila CIP, máquina de estados e baixa. Os dois '
               'terminam no painel de conciliação.')


def validar(nome, conteudo):
    import xml.dom.minidom
    xml.dom.minidom.parseString(conteudo)
    externos = re.findall(r'(?:href|src)="(?!#)([^"]+)"', conteudo)
    assert '<script' not in conteudo, f'{nome}: contém <script>'
    assert not externos, f'{nome}: referência externa {externos[:2]}'


if __name__ == '__main__':
    if hashlib.sha256(open(FONTE, 'rb').read()).hexdigest() != FONTE_SHA256:
        print('AVISO: Inter diferente da versão registrada; o desenho pode mudar.')
    saidas = {'hero-gestao-contratos.svg': banner()}
    for nome, fn, fn_c in (('ciclo-contrato', ciclo, ciclo_compacto),
                           ('arquitetura-solucao', arquitetura, arquitetura_compacta),
                           ('fluxo-cobranca', cobranca, cobranca_compacta)):
        for tema, t in TEMAS.items():
            saidas[f'{nome}-{tema}.svg'] = fn(t)
            saidas[f'{nome}-compacto-{tema}.svg'] = fn_c(t)
    for nome, conteudo in saidas.items():
        validar(nome, conteudo)
        with open(os.path.join(AQUI, nome), 'w', encoding='utf-8') as fh:
            fh.write(conteudo)
        print(f'{nome}: {len(conteudo) // 1024} KB')
