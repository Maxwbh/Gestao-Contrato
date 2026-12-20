"""
A regra de "não pode pagar" é uma só, no serviço financeiro: o portal do
comprador e o atendimento por WhatsApp usam a mesma função e a mesma mensagem.
"""
import ast
from pathlib import Path
from types import SimpleNamespace

from contratos.models import StatusContrato
from financeiro.models import StatusBoleto, StatusCobranca
from financeiro.services import boleto_publico

RAIZ = Path(__file__).resolve().parents[3]


def _parcela(**kw):
    base = dict(
        pago=False, status_boleto=StatusBoleto.GERADO, status_cobranca=None,
        contrato=SimpleNamespace(status=StatusContrato.ATIVO),
    )
    base.update(kw)
    return SimpleNamespace(**base)


def test_portal_reexporta_a_regra_do_servico():
    from portal_comprador import views
    assert views.motivo_sem_pagamento is boleto_publico.motivo_sem_pagamento
    assert views.MSG_SEM_PAGAMENTO_BOLETO == boleto_publico.MSG_SEM_PAGAMENTO_BOLETO


def test_robo_whatsapp_nao_importa_views_do_portal():
    codigo = (RAIZ / 'notificacoes' / 'whatsapp_bot.py').read_text(encoding='utf-8')
    modulos = {n.module for n in ast.walk(ast.parse(codigo)) if isinstance(n, ast.ImportFrom)}
    assert 'portal_comprador.views' not in modulos
    assert 'financeiro.services.boleto_publico' in modulos


def test_parcela_em_aberto_pode_pagar():
    assert boleto_publico.motivo_sem_pagamento(_parcela()) is None


def test_parcela_paga_nao_pode_pagar():
    assert 'já está paga' in boleto_publico.motivo_sem_pagamento(_parcela(pago=True))


def test_contrato_encerrado_nao_pode_pagar():
    p = _parcela(contrato=SimpleNamespace(status=StatusContrato.CANCELADO))
    assert 'encerrado' in boleto_publico.motivo_sem_pagamento(p)


def test_boleto_cancelado_baixado_ou_protestado_nao_pode_pagar():
    for kw in (dict(status_boleto=StatusBoleto.CANCELADO),
               dict(status_boleto=StatusBoleto.BAIXADO),
               dict(status_boleto=StatusBoleto.PROTESTADO),
               dict(status_cobranca=StatusCobranca.ESTORNADA)):
        assert (boleto_publico.motivo_sem_pagamento(_parcela(**kw))
                == boleto_publico.MSG_SEM_PAGAMENTO_BOLETO)
