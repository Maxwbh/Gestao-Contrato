/*
 * HU-07 — Carnê: prévia antes de gerar e resultado separado por situação.
 *
 * Os números vêm do servidor (`gerar-carne` com `previa: true` usa a mesma
 * classificação da geração e não emite nada). Este arquivo só monta a tela:
 *   GCCarne.previa(contratoId, ids, csrf)            → Promise<json>
 *   GCCarne.gerar(contratoId, ids, csrf)             → Promise<json>
 *   GCCarne.htmlPrevia(data)                         → string HTML
 *   GCCarne.renderResultado(el, data, opcoes)        → monta o painel de resultado
 *       opcoes: { baixar(ids), repetir(ids), atualizar() }
 *   GCCarne.baixar(contratoId, ids, csrf, formato)   → Promise (baixa PDF ou ZIP)
 */
(function (global) {
    'use strict';

    var SITUACOES = {
        a_gerar:    {rotulo: 'Será gerado',               cor: 'primary',   icone: 'fa-barcode'},
        gerada:     {rotulo: 'Gerado',                    cor: 'success',   icone: 'fa-circle-check'},
        existente:  {rotulo: 'Já existia',                cor: 'info',      icone: 'fa-copy'},
        bloqueada:  {rotulo: 'Bloqueado por reajuste',    cor: 'warning',   icone: 'fa-lock'},
        aguardando: {rotulo: 'Aguardando o banco',        cor: 'warning',   icone: 'fa-hourglass-half'},
        erro:       {rotulo: 'Com erro',                  cor: 'danger',    icone: 'fa-circle-xmark'}
    };

    function esc(v) {
        return String(v == null ? '' : v)
            .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
    }

    function moeda(v) {
        var n = parseFloat(v);
        if (isNaN(n)) return '-';
        return n.toLocaleString('pt-BR', {style: 'currency', currency: 'BRL'});
    }

    function post(url, body, csrf) {
        return fetch(url, {
            method: 'POST',
            headers: {'Content-Type': 'application/json', 'X-CSRFToken': csrf},
            body: JSON.stringify(body)
        }).then(function (r) { return r.json(); });
    }

    function urlGerar(contratoId) {
        return '/financeiro/contrato/' + contratoId + '/gerar-carne/';
    }

    function previa(contratoId, ids, csrf) {
        return post(urlGerar(contratoId), {parcelas: ids, previa: true}, csrf);
    }

    function gerar(contratoId, ids, csrf) {
        return post(urlGerar(contratoId), {parcelas: ids}, csrf);
    }

    function badge(sit, n) {
        var s = SITUACOES[sit];
        var txtDark = (s.cor === 'warning' || s.cor === 'info') ? ' text-dark' : '';
        return '<span class="badge bg-' + s.cor + txtDark + ' me-1 mb-1">'
            + '<i class="fas ' + s.icone + ' me-1" aria-hidden="true"></i>'
            + (n != null ? n + ' ' : '') + esc(s.rotulo.toLowerCase()) + '</span>';
    }

    function tabela(resultados) {
        var html = '<div class="table-responsive"><table class="table table-sm mb-0">'
            + '<thead class="table-light"><tr><th scope="col">Parcela</th><th scope="col">Vencimento</th>'
            + '<th scope="col" class="text-end">Valor</th><th scope="col">Situação</th><th scope="col">Detalhe</th></tr></thead><tbody>';
        resultados.forEach(function (r) {
            var detalhe = r.erro || r.mensagem || (r.nosso_numero ? 'Nosso número ' + r.nosso_numero : '');
            html += '<tr><td>' + esc(r.numero_parcela) + '</td><td>' + esc(r.vencimento) + '</td>'
                + '<td class="text-end">' + moeda(r.valor) + '</td><td>' + badge(r.situacao) + '</td>'
                + '<td class="small">' + esc(detalhe) + '</td></tr>';
        });
        return html + '</tbody></table></div>';
    }

    function htmlPrevia(data) {
        if (!data || !data.sucesso) {
            return '<div class="alert alert-danger mb-0" role="alert">' + esc((data && data.erro) || 'Não foi possível calcular a prévia.') + '</div>';
        }
        var c = data.contagem || {};
        var html = '<div class="border rounded p-2 bg-light" role="status">';
        if (data.quantidade > 0) {
            var iv = data.intervalo;
            html += '<div><strong>Serão gerados ' + data.quantidade + ' boleto(s)</strong>, '
                + (iv.primeira === iv.ultima
                    ? 'parcela ' + iv.primeira + ' (vencimento ' + esc(iv.primeiro_vencimento) + ')'
                    : 'da parcela ' + iv.primeira + ' à ' + iv.ultima
                      + ' (vencimentos de ' + esc(iv.primeiro_vencimento) + ' a ' + esc(iv.ultimo_vencimento) + ')')
                + ', no valor total de <strong>' + esc(data.valor_total_formatado) + '</strong>.</div>';
        } else {
            html += '<div><strong>Nenhum boleto novo será gerado</strong> com esta seleção.</div>';
        }
        var outros = [];
        ['existente', 'bloqueada', 'aguardando', 'erro'].forEach(function (s) {
            if (c[s]) outros.push(badge(s, c[s]));
        });
        if (outros.length) {
            html += '<div class="mt-1 small">Fora da geração: ' + outros.join(' ') + '</div>';
        }
        html += '<div class="small text-muted mt-1">' + esc(data.mensagem || '') + '</div></div>';
        return html;
    }

    function renderResultado(el, data, opcoes) {
        opcoes = opcoes || {};
        if (!data || !data.sucesso) {
            el.innerHTML = '<div class="alert alert-danger" role="alert"><i class="fas fa-triangle-exclamation me-1" aria-hidden="true"></i>'
                + esc((data && (data.erro || data.mensagem)) || 'Erro ao gerar o carnê.') + '</div>';
            return;
        }
        var resultados = data.resultados || [];
        var comBoleto = resultados.filter(function (r) { return r.situacao === 'gerada' || r.situacao === 'existente'; })
            .map(function (r) { return r.parcela_id; });
        var falhas = data.parcelas_com_erro || [];
        var temPendencia = falhas.length || data.bloqueados || data.aguardando;
        var cls = temPendencia ? 'alert-warning' : 'alert-success';
        var idDet = 'carneDetalhes' + Math.random().toString(36).slice(2, 8);

        var html = '<div class="alert ' + cls + ' mb-2" role="status">'
            + '<div class="fw-semibold mb-1">' + esc(data.mensagem) + '</div><div>';
        [['gerada', data.gerados], ['existente', data.existentes], ['bloqueada', data.bloqueados],
         ['aguardando', data.aguardando], ['erro', data.erros]].forEach(function (p) {
            if (p[1]) html += badge(p[0], p[1]);
        });
        html += '</div>';
        if (data.bloqueados) {
            html += '<div class="small mt-1">Parcelas bloqueadas dependem do reajuste: '
                + '<a class="alert-link" href="/financeiro/reajustes/pendentes/">resolver reajustes pendentes</a>.</div>';
        }
        if (data.aguardando) {
            html += '<div class="small mt-1">O banco ainda não confirmou alguns registros. Consulte a situação na parcela; não gere outro boleto.</div>';
        }
        html += '<div class="d-flex flex-wrap gap-2 mt-2">';
        if (comBoleto.length && opcoes.baixar) {
            html += '<button type="button" class="btn btn-sm btn-primary" data-acao="baixar">'
                + '<i class="fas fa-file-pdf me-1" aria-hidden="true"></i>Baixar carnê (' + comBoleto.length + ' boleto(s))</button>';
        }
        html += '<button type="button" class="btn btn-sm btn-outline-secondary" data-bs-toggle="collapse" data-bs-target="#' + idDet
            + '" aria-expanded="false" aria-controls="' + idDet + '"><i class="fas fa-list me-1" aria-hidden="true"></i>Ver detalhes</button>';
        if (falhas.length && opcoes.repetir) {
            html += '<button type="button" class="btn btn-sm btn-outline-danger" data-acao="repetir">'
                + '<i class="fas fa-rotate-right me-1" aria-hidden="true"></i>Repetir falhas (' + falhas.length + ')</button>';
        }
        if (opcoes.atualizar) {
            html += '<button type="button" class="btn btn-sm btn-outline-secondary" data-acao="atualizar">'
                + '<i class="fas fa-rotate me-1" aria-hidden="true"></i>Atualizar a lista</button>';
        }
        html += '</div></div><div class="collapse" id="' + idDet + '">' + tabela(resultados) + '</div>';
        el.innerHTML = html;

        var b = el.querySelector('[data-acao="baixar"]');
        if (b) b.addEventListener('click', function () { opcoes.baixar(comBoleto); });
        var rp = el.querySelector('[data-acao="repetir"]');
        if (rp) rp.addEventListener('click', function () {
            var texto = 'Repetindo ' + falhas.length + ' parcela(s)…';
            if (global.MsProcessamento) {
                if (!global.MsProcessamento.iniciar(rp, { texto: texto, longo: true })) return;
            } else {
                rp.disabled = true;
                rp.textContent = texto;
            }
            opcoes.repetir(falhas);
        });
        var at = el.querySelector('[data-acao="atualizar"]');
        if (at) at.addEventListener('click', function () { opcoes.atualizar(); });
        // "Ver detalhes" sem Bootstrap carregado: alterna a visibilidade
        var det = el.querySelector('[data-bs-target="#' + idDet + '"]');
        if (det && !(global.bootstrap && global.bootstrap.Collapse)) {
            det.addEventListener('click', function () {
                var alvo = document.getElementById(idDet);
                var aberto = alvo.classList.toggle('show');
                det.setAttribute('aria-expanded', aberto ? 'true' : 'false');
            });
        }
    }

    // D19: carnê com os boletos já emitidos; em contingência, PDFs individuais (ZIP).
    // Nunca emite cobrança nova.
    function baixar(contratoId, ids, csrf, formato) {
        formato = formato || 'pdf';
        return fetch('/financeiro/contrato/' + contratoId + '/carne/pdf/', {
            method: 'POST',
            headers: {'Content-Type': 'application/json', 'X-CSRFToken': csrf},
            body: JSON.stringify({parcela_ids: ids, apenas_com_boleto: true, formato: formato})
        }).then(function (r) {
            if (!r.ok) return r.json().then(function (d) {
                var e = new Error(d.erro || 'Erro ao gerar o PDF');
                e.contingenciaZip = !!d.contingencia_zip;
                throw e;
            });
            return r.blob();
        }).then(function (blob) {
            var url = URL.createObjectURL(blob);
            var a = document.createElement('a');
            a.href = url;
            a.download = formato === 'zip' ? 'boletos.zip' : 'carne.pdf';
            document.body.appendChild(a);
            a.click();
            document.body.removeChild(a);
            URL.revokeObjectURL(url);
        });
    }

    global.GCCarne = {
        previa: previa,
        gerar: gerar,
        htmlPrevia: htmlPrevia,
        renderResultado: renderResultado,
        baixar: baixar,
        esc: esc
    };
})(window);
