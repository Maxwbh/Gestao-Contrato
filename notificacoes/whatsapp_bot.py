"""
WhatsApp Chatbot — 2ª via, boletos em atraso, comprovante, resumo financeiro.

Fluxos:
  A — Identificação por telefone ou CPF
  B — Menu principal
  C — 2ª via de boleto
  D — Boletos em atraso (com encargos)
  E — Recebimento de comprovante de pagamento
  F — Resumo financeiro

Estados de sessão (SessaoConversaWhatsApp):
  INICIO              → tenta identificar por telefone, senão pede CPF
  AGUARDA_CPF         → aguarda CPF do cliente
  MENU                → exibe e processa o menu principal
  AGUARDA_SELECAO_BOLETO → aguarda escolha de parcela (modo 2via|atraso|comprovante)
  AGUARDA_COMPROVANTE → aguarda envio da mídia (imagem/PDF)

Atendimento humano (D35): a opção 0 abre um ``AtendimentoWhatsApp`` para a
imobiliária do contrato, o canal e o telefone; enquanto ele estiver aberto o
robô não responde a esse contato (ver ``notificacoes.atendimento_whatsapp``).
"""
import base64
import datetime
import json
import logging
import re
import urllib.error
import urllib.request

logger = logging.getLogger(__name__)

_TIMEOUT_SESSAO_MINUTOS = 20


def _somente_digitos(texto):
    return re.sub(r'\D', '', texto or '')


def _numero_nacional(telefone):
    """Dígitos do telefone sem zeros à esquerda e sem o DDI 55 (quando presente)."""
    digitos = _somente_digitos(telefone).lstrip('0')
    if len(digitos) >= 12 and digitos.startswith('55'):
        digitos = digitos[2:]
    return digitos


def _telefones_conferem(numero_whatsapp, telefone_cadastrado):
    """
    HU-19: confere se o número do WhatsApp é o telefone cadastrado.

    Compara os 8 últimos dígitos (tolera o 9º dígito do celular, que o WhatsApp
    às vezes omite) e o DDD quando ambos os números o trazem.
    """
    a = _numero_nacional(numero_whatsapp)
    b = _numero_nacional(telefone_cadastrado)
    if len(a) < 8 or len(b) < 8 or a[-8:] != b[-8:]:
        return False
    if len(a) >= 10 and len(b) >= 10 and a[:2] != b[:2]:
        return False
    return True


def _fmt_brl(valor):
    try:
        v = float(valor or 0)
    except (TypeError, ValueError):
        return 'R$ 0,00'
    return f"R$ {v:,.2f}".replace(',', 'X').replace('.', ',').replace('X', '.')


def _hoje():
    from django.utils import timezone
    return timezone.localdate()


def _aquecer_cobranca_api(parcelas):
    """
    Render Free: o comprador está a um passo de pedir a 2ª via; acorda em
    segundo plano o Cobrança_API das parcelas listadas (uma vez por host a
    cada ~4 min). Nunca bloqueia nem interrompe a conversa.
    """
    try:
        from financeiro.services.aquecimento_cobranca_api import aquecer_para_parcelas
        aquecer_para_parcelas(parcelas)
    except Exception:  # noqa: BLE001
        logger.warning('[ChatbotWA] warm-up do Cobrança_API não disparado', exc_info=True)


_SAUDACOES = {'oi', 'olá', 'ola', 'bom dia', 'boa tarde', 'boa noite', 'menu', 'início', 'inicio', 'ajuda', 'help'}
# RN-01: palavras que cancelam a etapa atual e voltam ao menu principal.
_PALAVRAS_VOLTAR = {'voltar', 'cancelar', 'sair'}

# HU-19: respostas que a conversa guarda entre as etapas (e depois do aviso de
# inatividade), para o comprador não precisar repeti-las.
_CHAVES_MEMORIA = ('contrato_id', 'atendimento_solicitado_em')


def _memoria(dados):
    """Só as chaves que a conversa guarda entre etapas."""
    dados = dados if isinstance(dados, dict) else {}
    return {k: dados[k] for k in _CHAVES_MEMORIA if k in dados}


def _hora_local(iso):
    """'HH:MM' local de um datetime ISO gravado na sessão ('' se inválido)."""
    from django.utils import timezone
    try:
        momento = datetime.datetime.fromisoformat(iso)
    except (TypeError, ValueError):
        return ''
    if timezone.is_naive(momento):
        momento = timezone.make_aware(momento)
    return timezone.localtime(momento).strftime('%H:%M')


def _rotulo_contrato(contrato):
    """'Contrato 123 — Loteamento X - Lote 4' (o que o comprador reconhece)."""
    rotulo = f'Contrato {contrato.numero_contrato}'
    try:
        imovel = contrato.imovel
    except Exception:
        imovel = None
    return f'{rotulo} — {imovel}' if imovel else rotulo


_PERGUNTOU_CONTRATO = object()


class WhatsAppBotService:
    """Dispatcher de estados para o chatbot WhatsApp (Evolution API)."""

    # -------------------------------------------------------------------------
    # Entry point
    # -------------------------------------------------------------------------

    def processar(self, telefone, mensagem, tipo_msg, config_wa):
        """
        Ponto de entrada chamado pelo webhook para cada mensagem recebida.

        Args:
            telefone:   E.164 sem '+', ex: '5531999998888'
            mensagem:   texto recebido (vazio quando tipo_msg='media')
            tipo_msg:   'text' | 'media'
            config_wa:  ConfiguracaoWhatsApp ativo
        """
        from notificacoes.models import SessaoConversaWhatsApp

        from django.utils import timezone

        sessao, criada = SessaoConversaWhatsApp.objects.get_or_create(
            numero_whatsapp=telefone,
            ativo=True,
            defaults={'instancia': config_wa.instancia if config_wa else ''},
        )

        # D35: com atendimento humano aberto para este contato (imobiliária +
        # canal + telefone), o robô não responde; a mensagem fica para o atendente.
        if self._pausado_para_atendente(sessao, telefone, mensagem, tipo_msg, config_wa):
            return

        # C-14: timeout de sessão — aviso após 20 min de inatividade
        _estados_sem_timeout = (
            SessaoConversaWhatsApp.INICIO,
            SessaoConversaWhatsApp.AGUARDA_CPF,
        )
        if not criada and sessao.estado not in _estados_sem_timeout:
            delta = timezone.now() - sessao.atualizado_em
            if delta > datetime.timedelta(minutes=_TIMEOUT_SESSAO_MINUTOS):
                self._responder(
                    telefone,
                    '⏱ Sua sessão expirou por inatividade.\nDigite *olá* para começar novamente.',
                    config_wa,
                )
                sessao.estado = SessaoConversaWhatsApp.INICIO
                sessao.dados = _memoria(sessao.dados)
                sessao.save(update_fields=['estado', 'dados'])
                return

        try:
            txt = (mensagem or '').strip().lower()
            txt_original = (mensagem or '').strip()

            # H-04: salvar mensagem do usuário no histórico da sessão
            _ia_ativo = self._ia_ativa()
            if _ia_ativo and txt_original and sessao.estado == SessaoConversaWhatsApp.MENU:
                from notificacoes.ai_chatbot import _salvar_historico
                _salvar_historico(sessao, 'user', txt_original)

            # Palavra-chave global: reinicia no menu (exceto estados de identificação)
            if (txt in _SAUDACOES or txt in _PALAVRAS_VOLTAR) and sessao.estado not in (
                SessaoConversaWhatsApp.INICIO,
                SessaoConversaWhatsApp.AGUARDA_CPF,
            ):
                sessao.estado = SessaoConversaWhatsApp.MENU
                sessao.dados = _memoria(sessao.dados)
                sessao.save(update_fields=['estado', 'dados'])
                self._menu_principal(sessao, config_wa)
                return

            # H-02: classificar intent com IA no estado MENU (substitui menu numérico)
            if (_ia_ativo
                    and sessao.estado == SessaoConversaWhatsApp.MENU
                    and txt not in _SAUDACOES
                    and txt not in _PALAVRAS_VOLTAR
                    and txt_original):
                self._processar_com_ia(sessao, txt_original, config_wa)
                return

            dispatch = {
                SessaoConversaWhatsApp.INICIO: self._fluxo_identificacao,
                SessaoConversaWhatsApp.AGUARDA_CPF: self._fluxo_aguarda_cpf,
                SessaoConversaWhatsApp.MENU: lambda s, t, m, c: self._despachar_menu(s, t, m, c),
                SessaoConversaWhatsApp.AGUARDA_SELECAO_BOLETO: lambda s, t, m, c: self._fluxo_selecao_boleto(s, t, c),
                SessaoConversaWhatsApp.AGUARDA_COMPROVANTE: lambda s, t, m, c: self._fluxo_aguarda_comprovante(s, m, c),
            }
            handler = dispatch.get(sessao.estado)
            if handler:
                handler(sessao, txt, tipo_msg, config_wa)

        except Exception:
            logger.exception('[ChatbotWA] erro ao processar mensagem de %s', telefone)
            self._responder(
                telefone,
                'Ops! Ocorreu um erro. Tente novamente ou responda *0* para falar com um atendente.',
                config_wa,
            )

    @staticmethod
    def _imobiliarias_da_conversa(sessao):
        """
        D35: imobiliárias a que a conversa se refere — a do contrato escolhido
        (o pedido de atendimento fixa o contrato) ou as dos contratos do
        comprador. ``None`` quando a conversa ainda não identificou ninguém.
        """
        from contratos.models import Contrato
        from notificacoes.models import SessaoConversaWhatsApp
        if not isinstance(sessao, SessaoConversaWhatsApp) or not sessao.comprador_id:
            return None
        contratos = Contrato.objects.filter(comprador_id=sessao.comprador_id)
        contrato_id = (sessao.dados or {}).get('contrato_id')
        if contrato_id:
            escolhido = contratos.filter(pk=contrato_id)
            if escolhido.exists():
                contratos = escolhido
        return set(contratos.values_list('imobiliaria_id', flat=True))

    def _pausado_para_atendente(self, sessao, telefone, mensagem, tipo_msg, config_wa):
        from notificacoes.atendimento_whatsapp import atendimento_aberto, registrar_mensagem
        atendimento = atendimento_aberto(
            config_wa, telefone, self._imobiliarias_da_conversa(sessao))
        if atendimento is None:
            return False
        # Registra só se o atendimento continuar aberto (pode ter sido
        # encerrado no meio); senão a mensagem segue para o robô.
        return registrar_mensagem(atendimento, mensagem, tipo_msg)

    # -------------------------------------------------------------------------
    # H-10: IA — controle e dispatcher
    # -------------------------------------------------------------------------

    @staticmethod
    def _ia_ativa() -> bool:
        """H-10: retorna True se CHATBOT_IA_ATIVO estiver habilitado."""
        try:
            from core.parametros import get_param
            val = str(get_param('CHATBOT_IA_ATIVO', 'false')).lower()
            return val in ('true', '1', 'yes', 'sim')
        except Exception:
            return False

    def _processar_com_ia(self, sessao, mensagem_original: str, config_wa) -> None:
        """
        H-02..H-07: Classifica intent com IA, despacha fluxo estruturado e
        humaniza a resposta. Fallback silencioso para despachante de regras.
        """
        from notificacoes.ai_chatbot import AIIntentClassifier, AIResponseHumanizer, delay_digitacao

        telefone = sessao.numero_whatsapp

        # H-02: classificar intent
        intent = AIIntentClassifier.classificar(mensagem_original, sessao)

        # H-07: fallback para despachante de regras se IA falhar
        if intent is None:
            txt_lower = mensagem_original.lower()
            self._despachar_menu(sessao, txt_lower, 'text', config_wa)
            return

        # Mapear intent → ação no despachante existente
        _intent_para_opcao = {
            'segunda_via':  '1',
            'atraso':       '2',
            'comprovante':  '3',
            'resumo':       '4',
            'atendente':    '0',
        }

        # H-05: pergunta livre — Claude responde diretamente com dados do comprador
        if intent == 'pergunta_livre':
            self._responder_pergunta_livre(sessao, mensagem_original, config_wa)
            return

        opcao = _intent_para_opcao.get(intent, '0')

        # Capturar resposta do despachante de regras (intercept + humanizar)
        resposta_regras = self._capturar_resposta_menu(sessao, opcao, config_wa)

        # H-03: humanizar resposta
        nome_imob = ''
        if config_wa and hasattr(config_wa, 'nome_imobiliaria'):
            nome_imob = config_wa.nome_imobiliaria or ''
        elif sessao.comprador:
            try:
                nome_imob = sessao.comprador.contratos.first().imobiliaria.nome
            except Exception:
                pass

        nome_comprador = ''
        if sessao.comprador:
            nome_comprador = sessao.comprador.nome.split()[0]

        resposta_humanizada = AIResponseHumanizer.humanizar(
            dados_db=resposta_regras,
            intent=intent,
            sessao=sessao,
            nome_imobiliaria=nome_imob,
            nome_comprador=nome_comprador,
        )

        # H-06: delay de digitação
        delay_digitacao(0.6, 1.8)

        texto_final = resposta_humanizada or resposta_regras or ''
        if texto_final:
            self._responder(telefone, texto_final, config_wa)

    def _responder_pergunta_livre(self, sessao, pergunta: str, config_wa) -> None:
        """H-05: Responde perguntas livres sobre o contrato com dados reais."""
        from notificacoes.ai_chatbot import AIResponseHumanizer, delay_digitacao

        # Montar contexto com dados do comprador
        contexto_partes = [f'Pergunta: {pergunta}']
        if sessao.comprador:
            from django.utils import timezone
            hoje = timezone.localdate()
            try:
                contratos = sessao.comprador.contratos.prefetch_related('parcelas').all()[:3]
                for c in contratos:
                    # Filter in Python to use prefetch cache instead of extra queries
                    pendentes = sorted(
                        (p for p in c.parcelas.all() if not p.pago),
                        key=lambda p: p.data_vencimento
                    )
                    prox = next((p for p in pendentes if p.data_vencimento >= hoje), None)
                    atrasadas = sum(1 for p in pendentes if p.data_vencimento < hoje)
                    contexto_partes.append(
                        f'Contrato {c.numero_contrato}: '
                        f'parcelas em atraso={atrasadas}, '
                        f'próxima={prox.data_vencimento.strftime("%d/%m/%Y") if prox else "nenhuma"}, '
                        f'valor próxima=R$ {prox.valor_atual:,.2f}'.replace(',', 'X').replace('.', ',').replace('X', '.')
                        if prox else ''
                    )
            except Exception:
                pass

        nome_imob = ''
        if config_wa:
            nome_imob = getattr(config_wa, 'nome_imobiliaria', '') or ''

        nome_comprador = sessao.comprador.nome.split()[0] if sessao.comprador else 'Cliente'

        resposta = AIResponseHumanizer.humanizar(
            dados_db='\n'.join(contexto_partes),
            intent='pergunta_livre',
            sessao=sessao,
            nome_imobiliaria=nome_imob,
            nome_comprador=nome_comprador,
        )

        delay_digitacao(0.8, 2.0)

        if resposta:
            self._responder(sessao.numero_whatsapp, resposta, config_wa)
        else:
            self._responder(
                sessao.numero_whatsapp,
                'Não consegui processar sua pergunta no momento. Digite *menu* para ver as opções.',
                config_wa,
            )

    def _capturar_resposta_menu(self, sessao, opcao: str, config_wa) -> str:
        """
        Executa o fluxo de regras para a opção e captura a string de resposta
        sem enviá-la (para posterior humanização).
        """
        respostas = []
        _original = self._responder

        def _intercept(numero, texto, cfg, **kw):
            respostas.append(texto)

        self._responder = _intercept
        try:
            self._despachar_menu(sessao, opcao, 'text', config_wa)
        finally:
            self._responder = _original

        return '\n'.join(respostas)

    # -------------------------------------------------------------------------
    # Fluxo A — Identificação
    # -------------------------------------------------------------------------

    def _fluxo_identificacao(self, sessao, txt, tipo_msg, config_wa):
        # HU-19: quem já foi identificado nesta conversa (por telefone ou CPF) não
        # precisa repetir o CPF depois do aviso de inatividade, desde que o número
        # continue sendo o cadastrado.
        comprador = self._comprador_ja_identificado(sessao)
        if comprador is None:
            comprador = self._identificar_por_telefone(sessao.numero_whatsapp)
        if comprador:
            sessao.comprador = comprador
            sessao.estado = sessao.MENU
            sessao.save(update_fields=['comprador', 'estado'])
            self._menu_principal(sessao, config_wa)
        else:
            sessao.estado = sessao.AGUARDA_CPF
            sessao.dados = {'tentativas': 0}
            sessao.save(update_fields=['estado', 'dados'])
            self._responder(
                sessao.numero_whatsapp,
                'Olá! 👋 Para acessar seus boletos, informe seu *CPF* (somente números):',
                config_wa,
            )

    @staticmethod
    def _comprador_ja_identificado(sessao):
        from notificacoes.models import SessaoConversaWhatsApp
        if not isinstance(sessao, SessaoConversaWhatsApp) or not sessao.comprador_id:
            return None
        comp = sessao.comprador
        if (_telefones_conferem(sessao.numero_whatsapp, comp.celular)
                or _telefones_conferem(sessao.numero_whatsapp, comp.telefone)):
            return comp
        return None

    def _fluxo_aguarda_cpf(self, sessao, txt, tipo_msg, config_wa):
        cpf_digits = _somente_digitos(txt)
        comprador = (
            self._identificar_por_cpf(cpf_digits, sessao.numero_whatsapp)
            if len(cpf_digits) == 11 else None
        )

        if comprador:
            sessao.comprador = comprador
            sessao.estado = sessao.MENU
            sessao.dados = {}
            sessao.save(update_fields=['comprador', 'estado', 'dados'])
            self._menu_principal(sessao, config_wa)
        else:
            tentativas = sessao.dados.get('tentativas', 0) + 1
            if tentativas >= 3:
                sessao.encerrar()
                self._responder(
                    sessao.numero_whatsapp,
                    'Não foi possível confirmar seu cadastro por este número de WhatsApp. '
                    'Procure a imobiliária para atualizar seus dados de contato.',
                    config_wa,
                )
            else:
                sessao.dados = {'tentativas': tentativas}
                sessao.save(update_fields=['dados'])
                self._responder(
                    sessao.numero_whatsapp,
                    f'Não foi possível confirmar seu cadastro por este número ({tentativas}/3). '
                    'Confira e informe apenas os 11 dígitos do CPF:',
                    config_wa,
                )

    # -------------------------------------------------------------------------
    # Fluxo B — Menu principal
    # -------------------------------------------------------------------------

    def _menu_principal(self, sessao, config_wa):
        nome = sessao.comprador.nome.split()[0] if sessao.comprador_id else 'Cliente'
        contratos = self._contratos_abertos(sessao)
        escolhido = self._contrato_escolhido(sessao, contratos)
        situacao = ''
        if escolhido is not None:
            situacao += f'📄 {_rotulo_contrato(escolhido)}\n'
        desde = _hora_local((sessao.dados or {}).get('atendimento_solicitado_em'))
        if desde:
            situacao += f'⏳ Atendimento solicitado às {desde}: aguardando um atendente.\n'
        trocar = '5️⃣  Trocar de contrato\n' if len(contratos) > 1 else ''
        self._responder(
            sessao.numero_whatsapp,
            f'🏠 *Gestão de Contratos*\n'
            f'Olá, {nome}! Como posso ajudar?\n'
            f'{situacao}\n'
            '1️⃣  2ª via de boleto\n'
            '2️⃣  Boletos em atraso\n'
            '3️⃣  Enviar comprovante de pagamento\n'
            '4️⃣  Meu resumo financeiro\n'
            f'{trocar}'
            '0️⃣  Falar com atendente\n\n'
            'Responda com o *número* da opção. Em qualquer etapa, *menu* volta para cá.',
            config_wa,
        )

    def _despachar_menu(self, sessao, txt, tipo_msg, config_wa):
        # Comprovante pode chegar como mídia diretamente (sem selecionar opção)
        if tipo_msg == 'media':
            self._iniciar_comprovante(sessao, config_wa)
            return

        opcoes = {
            '1': self._iniciar_2a_via,
            '2': self._iniciar_atraso,
            '3': self._iniciar_comprovante,
            '4': self._fluxo_resumo,
            '5': self._trocar_contrato,
            '0': self._chamar_atendente,
        }
        aliases = {
            '2a via': '1', '2ª via': '1', 'segunda via': '1', 'boleto': '1', '2via': '1',
            'atraso': '2', 'vencido': '2', 'atrasado': '2', 'dívida': '2', 'divida': '2',
            'comprovante': '3', 'paguei': '3', 'pago': '3',
            'resumo': '4', 'situação': '4', 'situacao': '4', 'saldo': '4', 'financeiro': '4',
            'atendente': '0', 'humano': '0', 'pessoa': '0',
            'contrato': '5', 'trocar contrato': '5', 'trocar de contrato': '5',
        }
        chave = aliases.get(txt, txt)
        handler = opcoes.get(chave)
        if handler:
            handler(sessao, config_wa)
        else:
            self._responder(
                sessao.numero_whatsapp,
                'Opção inválida. Responda com *1*, *2*, *3*, *4* ou *0*.',
                config_wa,
            )

    # -------------------------------------------------------------------------
    # Fluxo C — 2ª via de boleto
    # -------------------------------------------------------------------------

    def _iniciar_2a_via(self, sessao, config_wa):
        contrato = self._exigir_contrato(sessao, config_wa, '2via')
        if contrato is _PERGUNTOU_CONTRATO:
            return
        parcelas = self._parcelas_abertas(sessao.comprador, contrato=contrato)
        if not parcelas:
            self._responder(
                sessao.numero_whatsapp,
                '✅ Você não possui boletos abertos no momento.',
                config_wa,
            )
            return

        from financeiro.services.boleto_publico import motivo_sem_pagamento
        parcelas = [p for p in parcelas if motivo_sem_pagamento(p) is None]
        if not parcelas:
            self._responder(
                sessao.numero_whatsapp,
                'Nenhum boleto disponível para 2ª via. Fale com a imobiliária.',
                config_wa,
            )
            return

        linhas = [f'📋 *Boletos disponíveis para 2ª via*{self._sufixo_contrato(contrato)}\n']
        ids = []
        hoje = _hoje()
        from financeiro.services.valor_atualizado import valor_atualizado_parcela
        for i, p in enumerate(parcelas, 1):
            venc = p.data_vencimento.strftime('%d/%m/%Y')
            icone = '⚠️' if p.data_vencimento < hoje else '📅'
            # D32: vencida informa o total de hoje (principal + multa + juros).
            valor = valor_atualizado_parcela(p, hoje).total
            linhas.append(f'{i}. {icone} Parcela {p.numero_parcela} — Venc. {venc} — {_fmt_brl(valor)}')
            ids.append(p.pk)

        linhas.append('\nQual parcela deseja? Responda com o *número*. (*0* para voltar)')
        self._set_estado(sessao, sessao.AGUARDA_SELECAO_BOLETO, {'parcelas_ids': ids, 'modo': '2via'})
        self._responder(sessao.numero_whatsapp, '\n'.join(linhas), config_wa)
        _aquecer_cobranca_api(parcelas)

    def _iniciar_atraso(self, sessao, config_wa):
        contrato = self._exigir_contrato(sessao, config_wa, 'atraso')
        if contrato is _PERGUNTOU_CONTRATO:
            return
        parcelas = self._parcelas_abertas(sessao.comprador, vencidas_only=True, contrato=contrato)
        if not parcelas:
            self._responder(
                sessao.numero_whatsapp,
                '✅ Você não possui boletos em atraso. Parabéns por estar em dia!',
                config_wa,
            )
            return

        linhas = [f'⚠️ *Boletos em Atraso*{self._sufixo_contrato(contrato)}\n']
        ids = []
        hoje = _hoje()
        from financeiro.services.valor_atualizado import valor_atualizado_parcela
        from financeiro.services.boleto_publico import motivo_sem_pagamento
        disponiveis = []
        for p in parcelas:
            motivo = motivo_sem_pagamento(p)
            marcador = '•'
            if motivo is None:
                disponiveis.append(p)
                ids.append(p.pk)
                marcador = f'{len(ids)}.'
            # D32: mesmo cálculo (e centavos) do painel, do portal e da 2ª via.
            va = valor_atualizado_parcela(p, hoje)
            venc = p.data_vencimento.strftime('%d/%m/%Y')
            linhas.append(
                f'{marcador} Parcela {p.numero_parcela} — Venc. {venc}\n'
                f'   Principal: {_fmt_brl(va.principal)}\n'
                f'   Juros + Multa: {_fmt_brl(va.encargos)}\n'
                f'   *Total hoje: {_fmt_brl(va.total)}*\n'
            )
            if motivo:
                linhas.append(motivo)

        if not ids:
            self._responder(sessao.numero_whatsapp, '\n'.join(linhas), config_wa)
            return
        linhas.append('Deseja a 2ª via de alguma parcela? Responda com o *número* ou *0* para voltar.')
        self._set_estado(sessao, sessao.AGUARDA_SELECAO_BOLETO, {'parcelas_ids': ids, 'modo': 'atraso'})
        self._responder(sessao.numero_whatsapp, '\n'.join(linhas), config_wa)
        _aquecer_cobranca_api(disponiveis)

    def _fluxo_selecao_boleto(self, sessao, txt, config_wa):
        if txt == '0':
            self._set_estado(sessao, sessao.MENU, {})
            self._menu_principal(sessao, config_wa)
            return

        modo = sessao.dados.get('modo', '2via')
        if modo == 'contrato':
            self._fluxo_selecao_contrato(sessao, txt, config_wa)
            return

        parcelas_ids = sessao.dados.get('parcelas_ids', [])

        try:
            idx = int(txt) - 1
            if idx < 0 or idx >= len(parcelas_ids):
                raise ValueError
            parcela_id = parcelas_ids[idx]
        except (ValueError, TypeError):
            self._responder(
                sessao.numero_whatsapp,
                f'Opção inválida. Escolha de *1* a *{len(parcelas_ids)}* ou *0* para voltar.',
                config_wa,
            )
            return

        if modo == 'comprovante':
            self._set_estado(sessao, sessao.AGUARDA_COMPROVANTE, {'parcela_selecionada': parcela_id})
            self._responder(
                sessao.numero_whatsapp,
                'Agora envie a *imagem* ou *PDF* do comprovante de pagamento:',
                config_wa,
            )
        else:
            self._enviar_2a_via_parcela(sessao, parcela_id, config_wa)
            self._set_estado(sessao, sessao.MENU, {})

    def _enviar_2a_via_parcela(self, sessao, parcela_id, config_wa):
        from financeiro.models import Parcela
        from financeiro.services.boleto_service import BoletoService

        try:
            parcela = Parcela.objects.select_related('contrato__imobiliaria').get(pk=parcela_id)
        except Parcela.DoesNotExist:
            self._responder(sessao.numero_whatsapp, 'Parcela não encontrada.', config_wa)
            return

        # Revalidar a seleção salva antes de recuperar ou emitir qualquer título.
        from financeiro.services.boleto_publico import motivo_sem_pagamento
        motivo = motivo_sem_pagamento(parcela)
        if motivo:
            self._responder(sessao.numero_whatsapp, motivo, config_wa)
            return

        conta = parcela.contrato.get_conta_bancaria()
        if not conta:
            self._responder(
                sessao.numero_whatsapp,
                '⚠️ Conta bancária não configurada. Contate a imobiliária.',
                config_wa,
            )
            return

        from financeiro.services.boleto_registrado import boleto_registrado_por_api
        if parcela.tem_boleto and boleto_registrado_por_api(parcela):
            # D40: boleto registrado no banco — sem 2ª via local; envia o
            # próprio título (o banco cobra a multa e os juros no pagamento).
            self._enviar_boleto_registrado(sessao, parcela, conta, config_wa)
            return

        resultado = BoletoService().gerar_segunda_via(parcela, conta, data_referencia=_hoje())
        if not resultado.get('sucesso'):
            self._responder(
                sessao.numero_whatsapp,
                f'⚠️ Não foi possível gerar a 2ª via: {resultado.get("erro", "erro desconhecido")}',
                config_wa,
            )
            return

        # D32: o valor informado é o do cálculo compartilhado (o mesmo do PDF
        # da 2ª via, que usa a mesma data de referência).
        from financeiro.services.valor_atualizado import valor_atualizado_parcela
        total = valor_atualizado_parcela(parcela, _hoje()).total
        linha = parcela.linha_digitavel or '(não disponível)'
        venc = parcela.data_vencimento.strftime('%d/%m/%Y')

        self._responder(
            sessao.numero_whatsapp,
            f'✅ *2ª Via — Parcela {parcela.numero_parcela}*\n'
            f'📋 Linha digitável:\n`{linha}`\n'
            f'📅 Vencimento: {venc}\n'
            f'💰 Valor: {_fmt_brl(total)}',
            config_wa,
        )

        pdf = resultado.get('pdf_content')
        if pdf:
            self._enviar_pdf(
                sessao.numero_whatsapp,
                pdf,
                f'boleto_parcela_{parcela.numero_parcela}.pdf',
                config_wa,
            )

    def _enviar_boleto_registrado(self, sessao, parcela, conta, config_wa):
        """
        D40: boleto registrado no banco (C6/Sicoob/Inter). Envia a linha
        digitável, o Pix (se houver) e o PDF do próprio título; o valor de
        hoje (D32) vai só como informação.
        """
        from financeiro.services.boleto_registrado import (
            cliente_api_interativo, pdf_boleto_registrado,
        )
        from financeiro.services.valor_atualizado import valor_atualizado_parcela
        total = valor_atualizado_parcela(parcela, _hoje()).total
        valor_boleto = parcela.valor_boleto or parcela.valor_atual
        venc = parcela.data_vencimento.strftime('%d/%m/%Y')
        linhas = [
            f'✅ *Boleto — Parcela {parcela.numero_parcela}*',
            'Este boleto está registrado no banco e continua valendo depois do vencimento: '
            'o banco acrescenta a multa e os juros no momento do pagamento.',
            f'📋 Linha digitável:\n`{parcela.linha_digitavel or "(não disponível)"}`',
        ]
        if parcela.pix_copia_cola:
            linhas.append(f'💠 Pix copia e cola:\n`{parcela.pix_copia_cola}`')
        linhas.append(f'📅 Vencimento: {venc}')
        linhas.append(f'💰 Valor do boleto: {_fmt_brl(valor_boleto)}')
        if parcela.data_vencimento < _hoje():
            linhas.append(f'ℹ️ Valor atualizado para hoje (só informação): {_fmt_brl(total)}')
        self._responder(sessao.numero_whatsapp, '\n'.join(linhas), config_wa)

        pdf = pdf_boleto_registrado(parcela, parcela.conta_bancaria or conta,
                                    cliente=cliente_api_interativo())
        if pdf:
            self._enviar_pdf(
                sessao.numero_whatsapp,
                pdf,
                f'boleto_parcela_{parcela.numero_parcela}.pdf',
                config_wa,
                legenda='📄 Boleto registrado no banco',
            )

    # -------------------------------------------------------------------------
    # Fluxo E — Comprovante de pagamento
    # -------------------------------------------------------------------------

    def _iniciar_comprovante(self, sessao, config_wa):
        contrato = self._exigir_contrato(sessao, config_wa, 'comprovante')
        if contrato is _PERGUNTOU_CONTRATO:
            return
        parcelas = self._parcelas_abertas(sessao.comprador, contrato=contrato)
        if not parcelas:
            self._responder(
                sessao.numero_whatsapp,
                '✅ Você não possui parcelas abertas.',
                config_wa,
            )
            return

        linhas = [
            f'📎 *Comprovante de Pagamento*{self._sufixo_contrato(contrato)}\n'
            'A qual parcela este comprovante se refere?\n'
        ]
        ids = []
        for i, p in enumerate(parcelas, 1):
            venc = p.data_vencimento.strftime('%d/%m/%Y')
            linhas.append(f'{i}. Parcela {p.numero_parcela} — Venc. {venc} — {_fmt_brl(p.valor_atual)}')
            ids.append(p.pk)

        linhas.append('\nResponda com o *número* da parcela. (*0* para voltar)')
        self._set_estado(sessao, sessao.AGUARDA_SELECAO_BOLETO, {'parcelas_ids': ids, 'modo': 'comprovante'})
        self._responder(sessao.numero_whatsapp, '\n'.join(linhas), config_wa)

    def _fluxo_aguarda_comprovante(self, sessao, tipo_msg, config_wa):
        if tipo_msg != 'media':
            self._responder(
                sessao.numero_whatsapp,
                'Por favor, envie a *imagem* ou *PDF* do comprovante.',
                config_wa,
            )
            return

        parcela_id = sessao.dados.get('parcela_selecionada')
        if not parcela_id:
            self._set_estado(sessao, sessao.MENU, {})
            self._responder(
                sessao.numero_whatsapp,
                '⚠️ Sessão expirada. Responda *3* para tentar novamente.',
                config_wa,
            )
            return

        self._registrar_comprovante(sessao, parcela_id, config_wa)

    def _registrar_comprovante(self, sessao, parcela_id, config_wa):
        from django.core.mail import send_mail
        from financeiro.models import Parcela
        from notificacoes.models import (
            ASSUNTO_COMPROVANTE_RECEBIDO, Notificacao, OrigemNotificacao, TipoNotificacao,
            StatusNotificacao,
        )

        try:
            parcela = Parcela.objects.select_related('contrato__imobiliaria').get(pk=parcela_id)
        except Parcela.DoesNotExist:
            self._responder(sessao.numero_whatsapp, 'Parcela não encontrada.', config_wa)
            return

        # D18: parte do comprador; responsável é a imobiliária do contrato.
        # C-11: registro da fila de revisão (PENDENTE até confirmar/cancelar);
        # as filas de envio não o despacham. O aviso à equipe é o e-mail abaixo.
        Notificacao.objects.create(
            parcela=parcela,
            origem=OrigemNotificacao.COMPRADOR,
            imobiliaria=parcela.contrato.imobiliaria,
            tipo=TipoNotificacao.WHATSAPP,
            destinatario=sessao.numero_whatsapp,
            assunto=f'{ASSUNTO_COMPROVANTE_RECEBIDO} — Parcela {parcela.numero_parcela}',
            mensagem=(
                f'Comprador {sessao.comprador.nome if sessao.comprador else sessao.numero_whatsapp} '
                f'enviou comprovante via WhatsApp para parcela {parcela.numero_parcela} '
                f'(contrato {parcela.contrato_id}). Confirme o pagamento no admin.'
            ),
            status=StatusNotificacao.PENDENTE,
        )

        self._responder(
            sessao.numero_whatsapp,
            '✅ Comprovante recebido! Nossa equipe confirmará em até *1 dia útil*.',
            config_wa,
        )

        try:
            imob = parcela.contrato.imobiliaria
            if imob and imob.email:
                send_mail(
                    subject=f'[Comprovante WA] {sessao.comprador.nome if sessao.comprador else sessao.numero_whatsapp} — Parcela {parcela.numero_parcela}',
                    message=(
                        f'Comprador: {sessao.comprador.nome if sessao.comprador else "—"}\n'
                        f'WhatsApp: {sessao.numero_whatsapp}\n'
                        f'Parcela: {parcela.numero_parcela}\n'
                        f'Valor: {_fmt_brl(parcela.valor_atual)}\n\n'
                        'Confirme o pagamento no painel administrativo.'
                    ),
                    from_email=None,
                    recipient_list=[imob.email],
                    fail_silently=True,
                )
        except Exception:
            logger.exception('[ChatbotWA] falha ao notificar admin por e-mail')

        self._set_estado(sessao, sessao.MENU, {})

    # -------------------------------------------------------------------------
    # Fluxo F — Resumo financeiro
    # -------------------------------------------------------------------------

    def _fluxo_resumo(self, sessao, config_wa):
        from contratos.models import Contrato
        from financeiro.models import Parcela as _Parcela
        from django.db.models import Prefetch

        contratos = list(Contrato.objects.filter(
            comprador=sessao.comprador, status='ATIVO'
        ).prefetch_related(
            Prefetch(
                'parcelas',
                queryset=_Parcela.objects.filter(pago=False).order_by('data_vencimento'),
                to_attr='_proximas_pre',
            )
        ).order_by('id')[:3])

        if not contratos:
            self._responder(
                sessao.numero_whatsapp,
                '📊 Você não possui contratos ativos.',
                config_wa,
            )
            return

        linhas = []
        for contrato in contratos:
            r = contrato.get_resumo_financeiro()
            _pend = getattr(contrato, '_proximas_pre', None) or []
            prox = _pend[0] if _pend else None
            prox_txt = (
                f"📅 Próx. venc.: {prox.data_vencimento.strftime('%d/%m/%Y')} — {_fmt_brl(prox.valor_atual)}"
                if prox else '✅ Sem parcelas abertas'
            )
            linhas.append(
                f'📊 *{_rotulo_contrato(contrato)}*\n'
                f'✅ Pagas: {r["parcelas_pagas"]} de {r["total_parcelas"]}\n'
                f'💰 Total pago: {_fmt_brl(r["total_pago"])}\n'
                f'{prox_txt}\n'
                f'⚠️ Em atraso: {r["parcelas_vencidas"]} parcela(s)\n'
                f'📈 Progresso: {r.get("progresso_percentual", 0):.0f}%'
            )

        self._responder(sessao.numero_whatsapp, '\n\n'.join(linhas), config_wa)

    # -------------------------------------------------------------------------
    # Opção 0 — Atendente
    # -------------------------------------------------------------------------

    def _chamar_atendente(self, sessao, config_wa):
        """
        Opção 0 (D35): abre o atendimento humano para a imobiliária do contrato
        da conversa, neste canal, e avisa a imobiliária uma única vez. Daí em
        diante o robô fica pausado para este contato até o atendimento ser
        encerrado (pelo atendente ou por inatividade).
        """
        from django.core.mail import send_mail

        contrato = self._contrato_do_atendimento(sessao)
        if contrato is None:
            self._responder(
                sessao.numero_whatsapp,
                'Não encontramos um contrato vinculado a este número. '
                'Procure a imobiliária pelos canais de contato habituais.',
                config_wa,
            )
            return

        atendimento, novo = self._registrar_pedido_atendimento(sessao, contrato, config_wa)
        desde = _hora_local(atendimento.solicitado_em.isoformat())
        if not novo:
            self._responder(
                sessao.numero_whatsapp,
                f'⏳ Seu pedido de atendimento já está registrado desde as {desde}. '
                'Não é preciso pedir de novo: um atendente vai continuar a conversa por aqui.',
                config_wa,
            )
            return

        self._responder(
            sessao.numero_whatsapp,
            f'👤 Pedido de atendimento registrado às {desde}. '
            'Um atendente vai continuar a conversa por aqui.\n\n'
            'Até lá, as respostas automáticas ficam pausadas e suas mensagens '
            'ficam registradas para a equipe.',
            config_wa,
        )

        try:
            imob = contrato.imobiliaria
            if imob and imob.email:
                nome = sessao.comprador.nome if sessao.comprador_id else sessao.numero_whatsapp
                send_mail(
                    subject=f'[Atendimento WA] {nome}',
                    message=(
                        f'Cliente solicitou atendimento via WhatsApp.\n'
                        f'Número: {sessao.numero_whatsapp}\n'
                        f'Comprador: {nome}\n'
                        f'Contrato: {contrato.numero_contrato}\n\n'
                        'Assuma o atendimento em Notificações > Atendimentos WhatsApp.'
                    ),
                    from_email=None,
                    recipient_list=[imob.email],
                    fail_silently=True,
                )
        except Exception:
            logger.exception('[ChatbotWA] falha ao notificar atendente')

    def _contrato_do_atendimento(self, sessao):
        """Contrato escolhido na conversa; senão o primeiro ativo; senão qualquer um."""
        from contratos.models import Contrato
        escolhido = self._contrato_escolhido(sessao, self._contratos_abertos(sessao))
        if escolhido is not None or not sessao.comprador_id:
            return escolhido
        qs = Contrato.objects.filter(comprador_id=sessao.comprador_id).select_related('imobiliaria')
        return qs.filter(status='ATIVO').order_by('id').first() or qs.order_by('id').first()

    @staticmethod
    def _registrar_pedido_atendimento(sessao, contrato, config_wa):
        """
        Abre o atendimento (ou devolve o que já está aberto) para a chave
        imobiliária + canal + telefone. Devolve ``(atendimento, novo)``.

        Duas mensagens simultâneas não abrem dois pedidos: a releitura da sessão
        é feita com trava de linha e o banco aceita um só atendimento aberto
        por chave. O contrato fica fixado na conversa (é ele que diz de qual
        imobiliária é a pausa).
        """
        from django.db import transaction
        from notificacoes.atendimento_whatsapp import solicitar
        from notificacoes.models import SessaoConversaWhatsApp

        with transaction.atomic():
            atual = SessaoConversaWhatsApp.objects.select_for_update().get(pk=sessao.pk)
            atendimento, novo = solicitar(
                imobiliaria=contrato.imobiliaria, config_wa=config_wa,
                telefone=sessao.numero_whatsapp, comprador=sessao.comprador,
                contrato=contrato,
            )
            dados = {
                **(atual.dados or {}),
                'contrato_id': contrato.pk,
                'atendimento_solicitado_em': atendimento.solicitado_em.isoformat(),
            }
            atual.dados = dados
            atual.save(update_fields=['dados', 'atualizado_em'])
            sessao.dados = dados
        return atendimento, novo

    # -------------------------------------------------------------------------
    # Escolha do contrato (HU-19)
    # -------------------------------------------------------------------------

    @staticmethod
    def _contratos_abertos(sessao):
        """Contratos do comprador com parcela em aberto (mesma base das listas)."""
        from contratos.models import Contrato
        comprador_id = sessao.comprador_id
        if not isinstance(comprador_id, int) or not comprador_id:
            return []
        return list(
            Contrato.objects.filter(comprador_id=comprador_id, parcelas__pago=False)
            .select_related('imovel', 'imovel__imobiliaria', 'imobiliaria')
            .distinct().order_by('numero_contrato')
        )

    @staticmethod
    def _contrato_escolhido(sessao, contratos):
        contrato_id = (sessao.dados or {}).get('contrato_id')
        return next((c for c in contratos if c.pk == contrato_id), None)

    @staticmethod
    def _sufixo_contrato(contrato):
        return f' — {_rotulo_contrato(contrato)}' if contrato is not None else ''

    def _exigir_contrato(self, sessao, config_wa, proximo):
        """
        Contrato das listas. Com mais de um contrato em aberto e nenhum escolhido,
        pergunta qual e devolve ``_PERGUNTOU_CONTRATO``; com um só, usa esse.
        """
        contratos = self._contratos_abertos(sessao)
        if len(contratos) <= 1:
            return contratos[0] if contratos else None
        escolhido = self._contrato_escolhido(sessao, contratos)
        if escolhido is not None:
            return escolhido
        self._perguntar_contrato(sessao, contratos, config_wa, proximo)
        return _PERGUNTOU_CONTRATO

    def _perguntar_contrato(self, sessao, contratos, config_wa, proximo):
        linhas = ['📄 *Você tem mais de um contrato.* Qual deles?\n']
        for i, c in enumerate(contratos, 1):
            linhas.append(f'{i}. {_rotulo_contrato(c)}')
        linhas.append('\nResponda com o *número* do contrato. (*0* para voltar)')
        self._set_estado(sessao, sessao.AGUARDA_SELECAO_BOLETO, {
            'modo': 'contrato',
            'contratos_ids': [c.pk for c in contratos],
            'proximo': proximo,
        })
        self._responder(sessao.numero_whatsapp, '\n'.join(linhas), config_wa)

    def _trocar_contrato(self, sessao, config_wa):
        contratos = self._contratos_abertos(sessao)
        if len(contratos) <= 1:
            self._responder(
                sessao.numero_whatsapp,
                'Você tem um único contrato com parcelas em aberto. Responda *menu* para ver as opções.',
                config_wa,
            )
            return
        self._perguntar_contrato(sessao, contratos, config_wa, proximo='menu')

    def _fluxo_selecao_contrato(self, sessao, txt, config_wa):
        ids = sessao.dados.get('contratos_ids', [])
        proximo = sessao.dados.get('proximo', 'menu')
        try:
            idx = int(txt) - 1
            if idx < 0 or idx >= len(ids):
                raise ValueError
        except (ValueError, TypeError):
            self._responder(
                sessao.numero_whatsapp,
                f'Opção inválida. Escolha de *1* a *{len(ids)}* ou *0* para voltar.',
                config_wa,
            )
            return
        contrato = next(
            (c for c in self._contratos_abertos(sessao) if c.pk == ids[idx]), None
        )
        if contrato is None:
            self._set_estado(sessao, sessao.MENU, {})
            self._responder(
                sessao.numero_whatsapp,
                'Esse contrato não tem mais parcelas em aberto. Responda *menu* para recomeçar.',
                config_wa,
            )
            return
        self._set_estado(sessao, sessao.MENU, {'contrato_id': contrato.pk})
        self._responder(
            sessao.numero_whatsapp,
            f'✅ {_rotulo_contrato(contrato)} selecionado. '
            'Para trocar, responda *5* no menu.',
            config_wa,
        )
        seguir = {
            '2via': self._iniciar_2a_via,
            'atraso': self._iniciar_atraso,
            'comprovante': self._iniciar_comprovante,
        }.get(proximo)
        if seguir:
            seguir(sessao, config_wa)
        else:
            self._menu_principal(sessao, config_wa)

    # -------------------------------------------------------------------------
    # Comunicação — Evolution API
    # -------------------------------------------------------------------------

    def _responder(self, telefone, texto, config_wa):
        from notificacoes.services import ServicoWhatsApp
        from notificacoes.modo_teste import (
            CANAL_WHATSAPP, EnvioBloqueadoModoTeste, resolver_destino,
        )
        try:
            if config_wa and config_wa.provedor == 'EVOLUTION':
                # Modo de teste (D01): este caminho não passa por ServicoWhatsApp.enviar
                destino = resolver_destino(CANAL_WHATSAPP, telefone)
                ServicoWhatsApp._enviar_evolution(destino, texto, config_wa)
            else:
                logger.warning(
                    '[ChatbotWA] resposta ignorada — provedor %s não suportado',
                    config_wa.provedor if config_wa else 'None',
                )
        except EnvioBloqueadoModoTeste:
            pass  # já registrado no log (destinatário mascarado)
        except Exception:
            logger.exception('[ChatbotWA] falha ao responder para %s', telefone)

    def _enviar_pdf(self, telefone, pdf_bytes, filename, config_wa, legenda='📄 Boleto — 2ª via'):
        """Envia PDF via Evolution API /message/sendMedia/{instancia}."""
        if not config_wa or config_wa.provedor != 'EVOLUTION':
            return
        if not all([config_wa.api_url, config_wa.api_key, config_wa.instancia]):
            return
        from notificacoes.modo_teste import (
            CANAL_WHATSAPP, EnvioBloqueadoModoTeste, resolver_destino,
        )
        try:
            # Modo de teste (D01): o PDF vai só ao telefone de teste
            destino = resolver_destino(CANAL_WHATSAPP, telefone)
        except EnvioBloqueadoModoTeste:
            return  # já registrado no log (destinatário mascarado)
        if destino != telefone:
            destino = re.sub(r'\D', '', destino)
        try:
            pdf_b64 = base64.b64encode(pdf_bytes).decode()
            url = f"{config_wa.api_url.rstrip('/')}/message/sendMedia/{config_wa.instancia}"
            payload = {
                'number': destino,
                'mediatype': 'document',
                'mimetype': 'application/pdf',
                'media': pdf_b64,
                'fileName': filename,
                'caption': legenda,
            }
            req = urllib.request.Request(
                url,
                data=json.dumps(payload).encode(),
                headers={'Content-Type': 'application/json', 'apikey': config_wa.api_key},
                method='POST',
            )
            with urllib.request.urlopen(req, timeout=20) as resp:
                resp.read()
            logger.info('[ChatbotWA] PDF enviado para %s (%s)', telefone, filename)
        except Exception:
            logger.exception('[ChatbotWA] falha ao enviar PDF para %s', telefone)

    # -------------------------------------------------------------------------
    # Identificação de compradores
    # -------------------------------------------------------------------------

    def _identificar_por_telefone(self, telefone):
        from core.models import Comprador
        digitos = _somente_digitos(telefone)
        # Tenta sufixos de 11 dígitos (celular) e 10 dígitos (fixo)
        sufixos = {digitos[-11:], digitos[-10:]} if len(digitos) >= 11 else {digitos}
        encontrados = {}
        for campo in ('celular', 'telefone'):
            for sfx in sufixos:
                for comp in Comprador.objects.filter(**{f'{campo}__endswith': sfx})[:2]:
                    encontrados[comp.pk] = comp
        # Número compartilhado por mais de um comprador: não identifica
        # automaticamente (segue para a confirmação por CPF).
        if len(encontrados) == 1:
            return next(iter(encontrados.values()))
        return None

    def _identificar_por_cpf(self, cpf_digits, numero_whatsapp):
        """Busca Comprador pelo CPF (11 dígitos sem formatação).

        Aceita o CPF sem formatação ou no padrão XXX.XXX.XXX-XX (forma como
        costuma ser armazenado). HU-19: só identifica se o número do WhatsApp
        conferir com o celular/telefone cadastrado do comprador daquele CPF —
        informar o CPF de outra pessoa não dá acesso aos dados dela.
        """
        from django.db.models import Q
        from core.models import Comprador
        try:
            cpf_formatado = (
                f'{cpf_digits[:3]}.{cpf_digits[3:6]}.{cpf_digits[6:9]}-{cpf_digits[9:]}'
                if len(cpf_digits) == 11 else cpf_digits
            )
            candidatos = Comprador.objects.filter(
                Q(cpf=cpf_digits) | Q(cpf=cpf_formatado)
            ).order_by('pk')
            for comp in candidatos:
                if (_telefones_conferem(numero_whatsapp, comp.celular)
                        or _telefones_conferem(numero_whatsapp, comp.telefone)):
                    return comp
            return None
        except Exception:
            return None

    def _parcelas_abertas(self, comprador, vencidas_only=False, contrato=None):
        """
        D32: parcelas do saldo em aberto pela seleção compartilhada com o
        painel, o portal e o relatório — parcela não paga de contrato não
        cancelado; boleto cancelado ou não emitido não tira a parcela.
        """
        from financeiro.models import Parcela
        from financeiro.services.valor_atualizado import (
            parcelas_em_aberto, parcelas_vencidas_em_aberto,
        )
        qs = parcelas_em_aberto(Parcela.objects.filter(
            contrato__comprador=comprador,
        )).select_related('contrato').order_by('data_vencimento')
        if contrato is not None:
            qs = qs.filter(contrato=contrato)
        if vencidas_only:
            qs = parcelas_vencidas_em_aberto(qs, _hoje())
        return list(qs[:5])

    # -------------------------------------------------------------------------
    # Helper de estado
    # -------------------------------------------------------------------------

    def _set_estado(self, sessao, estado, dados):
        """Troca de etapa guardando as respostas que a conversa memoriza."""
        sessao.estado = estado
        sessao.dados = {**_memoria(sessao.dados), **dados}
        sessao.save(update_fields=['estado', 'dados'])
