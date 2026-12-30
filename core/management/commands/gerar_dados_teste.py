"""
Django Management Command para gerar dados de teste

Desenvolvedor: Maxwell da Silva Oliveira
Email: maxwbh@gmail.com
Empresa: M&S do Brasil LTDA

Uso:
    python manage.py gerar_dados_teste
    python manage.py gerar_dados_teste --limpar  # Limpa dados antes
"""
import random
import unicodedata
import re
from decimal import Decimal
from datetime import date, timedelta
from django.core.management.base import BaseCommand

from ._dados_brasil import (  # dados brasileiros válidos p/ massa de teste
    gerar_pessoa, gerar_empresa, gerar_endereco, gerar_telefones, gerar_email,
    gerar_cpf, gerar_cnpj, cnpj_com_dv, gerar_coordenadas, ENDERECOS,
)
from django.utils import timezone
from django.db import transaction
from faker import Faker

from core.models import Contabilidade, Imobiliaria, Imovel, Comprador, TipoImovel, ContaBancaria
from contratos.models import Contrato, TipoCorrecao, TipoAmortizacao, StatusContrato, IndiceReajuste, PrestacaoIntermediaria, TabelaJurosContrato
from financeiro.models import Parcela, Reajuste
from portal_comprador.models import AcessoComprador
from django.contrib.auth.models import User


class Command(BaseCommand):
    help = 'Gera massa de dados de teste para o sistema'

    def add_arguments(self, parser):
        parser.add_argument(
            '--limpar',
            action='store_true',
            help='Limpa todos os dados antes de gerar novos',
        )
        parser.add_argument(
            '--banco',
            type=str,
            choices=['001', '756', '237', '336', '077'],
            default=None,
            help=(
                'Concentra 100%% dos boletos no banco informado e o torna a conta '
                'principal (001=BB, 756=Sicoob, 237=Bradesco, 336=C6, 077=Inter). '
                'Sem este parâmetro, distribui em round-robin entre os 4 bancos. '
                'O Inter (077) só tem cobrança On-line: a conta Inter de teste só é '
                'criada com --banco 077, e os boletos dela são fictícios (sem banco nem gateway).'
            ),
        )
        parser.add_argument(
            '--sem-boletos',
            action='store_true',
            help='Pula a geração de boletos (use o Passo 2 para gerar separadamente).',
        )
        parser.add_argument(
            '--so-boletos',
            action='store_true',
            help='Gera apenas boletos para os dados existentes (Passo 2 do setup).',
        )
        parser.add_argument(
            '--so-remessa',
            action='store_true',
            help='Simula geração de remessa CNAB (Passo 3 do setup).',
        )
        parser.add_argument(
            '--so-retorno',
            action='store_true',
            help='Simula processamento de retorno CNAB com 70%% pago (Passo 3 do setup).',
        )
        parser.add_argument(
            '--so-logos',
            action='store_true',
            help='Gera logos para as imobiliárias de teste (Passo 3 do setup).',
        )
        parser.add_argument(
            '--so-cobranca-api',
            action='store_true',
            help=(
                'Simula apenas o ciclo de vida das cobranças registradas '
                '(HUs BAPI): eventos de webhook fake → liquidada/baixada/'
                'expirada/estornada/aguardando CIP, sem chamar a API do banco.'
            ),
        )

    def normalizar_email(self, texto):
        """Remove acentos e caracteres especiais para criar um email válido"""
        # Remove acentos
        texto = unicodedata.normalize('NFD', texto)
        texto = texto.encode('ascii', 'ignore').decode('utf-8')
        # Substitui espaços por pontos e remove caracteres inválidos
        texto = texto.lower().replace(' ', '.')
        texto = re.sub(r'[^a-z0-9.@]', '', texto)
        # Remove pontos consecutivos
        texto = re.sub(r'\.+', '.', texto)
        # Remove ponto no início ou fim do local part (antes do @)
        partes = texto.split('@')
        if len(partes) == 2:
            local = partes[0].strip('.')
            dominio = partes[1].strip('.')
            texto = f'{local}@{dominio}'
        return texto

    def handle(self, *args, **options):
        self.fake = Faker('pt_BR')
        Faker.seed(12345)  # Para dados consistentes
        random.seed(12345)
        self.banco_unico = options.get('banco')
        self.sem_boletos = options.get('sem_boletos', False)
        self.so_boletos = options.get('so_boletos', False)
        self.so_remessa = options.get('so_remessa', False)
        self.so_retorno = options.get('so_retorno', False)
        self.so_logos = options.get('so_logos', False)
        self.so_cobranca_api = options.get('so_cobranca_api', False)

        if self.so_boletos:
            self._executar_so_boletos()
            return

        if self.so_cobranca_api:
            self._executar_so_cobranca_api()
            return

        if self.so_remessa:
            count = self.simular_remessa_teste()
            self.stdout.write(self.style.SUCCESS(f'Remessa: {count} arquivo(s) gerado(s).'))
            return

        if self.so_retorno:
            count = self.simular_retorno_teste()
            self.stdout.write(self.style.SUCCESS(f'Retorno: {count} parcela(s) marcada(s) como pago.'))
            return

        if self.so_logos:
            count = self.gerar_logos_imobiliarias()
            self.stdout.write(self.style.SUCCESS(f'Logos: {count} imobiliária(s) com logo gerado.'))
            return

        if self.banco_unico:
            nomes = {'001': 'Banco do Brasil', '756': 'Sicoob', '237': 'Bradesco', '336': 'C6 Bank', '077': 'Banco Inter'}
            self.stdout.write(self.style.WARNING(
                f'Modo banco único: 100% dos boletos no {nomes[self.banco_unico]} ({self.banco_unico})'
            ))

        if options['limpar']:
            self.stdout.write(self.style.WARNING('Limpando dados existentes...'))
            self.limpar_dados()
        else:
            # Guarda anti-duplicação: o gerador usa seed fixa (dados reprodutíveis)
            # e cria imóveis/compradores novos a cada execução. Rodar duas vezes
            # sem --limpar produzia o MESMO loteamento, os MESMOS compradores e
            # dois contratos identicos por imovel (bug visto na listagem).
            if Contrato.objects.exists():
                self.stdout.write(self.style.ERROR(
                    'Já existem contratos no banco. Rodar novamente sem --limpar '
                    'duplicaria imóveis, compradores e contratos (o gerador usa '
                    'seed fixa).\n'
                    'Use: manage.py gerar_dados_teste --limpar'
                ))
                return

        self.stdout.write(self.style.SUCCESS('Iniciando geração de dados de teste...'))

        try:
            with transaction.atomic():
                # 1. Criar Contabilidade
                self.stdout.write('Criando Contabilidade...')
                contabilidade = self.criar_contabilidade()

                # 2. Criar 2 Imobiliárias
                self.stdout.write('Criando Imobiliárias...')
                imobiliarias = self.criar_imobiliarias(contabilidade, 2)

                # 2.1 Criar Contas Bancárias para cada imobiliária
                self.stdout.write('Criando Contas Bancárias...')
                contas_bancarias = self.criar_contas_bancarias(imobiliarias)

                # 3. Criar 2 Loteamentos com 30 Lotes cada
                self.stdout.write('Criando Loteamentos...')
                lotes = self.criar_loteamentos(imobiliarias, 2, 30)

                # 4. Criar 5 Terrenos
                self.stdout.write('Criando Terrenos...')
                terrenos = self.criar_terrenos(imobiliarias, 5)

                # 5. Criar 60 Compradores (80% PF, 20% PJ)
                self.stdout.write('Criando Compradores (PF e PJ)...')
                compradores = self.criar_compradores(60)

                # 6. Criar Contratos
                self.stdout.write('Criando Contratos...')
                imoveis = lotes + terrenos
                contratos = self.criar_contratos(imoveis, compradores, imobiliarias)

                # 6b. Criar contratos de cenários HU (determinísticos, para testes)
                self.stdout.write('Criando contratos de cenários HU (parcelas + reajuste + saldo devedor)...')
                contratos_cenarios = self.criar_contratos_cenarios_hu(imobiliarias, compradores)
                contratos += contratos_cenarios
                self.stdout.write(f'   {len(contratos_cenarios)} contratos de cenário criados')

                tabela_juros_count = TabelaJurosContrato.objects.count()

                # 7. Marcar 90% das parcelas VENCIDAS como pagas
                self.stdout.write('Marcando parcelas como pagas...')
                self.marcar_parcelas_pagas(contratos, 0.90)

                # 9. Simular boletos gerados para demonstração da remessa
                if self.sem_boletos:
                    self.stdout.write('Geração de boletos pulada — use o Passo 2 para gerar.')
                    boletos_simulados = 0
                else:
                    self.stdout.write('Simulando boletos gerados (para demo de remessa)...')
                    boletos_simulados = self.simular_boletos_gerados(contratos, contas_bancarias)
                    self.stdout.write(f'   {boletos_simulados} boletos simulados')

                    # 9b. Ciclo de vida das cobranças registradas (HUs BAPI):
                    # eventos fake pelo pipeline real do webhook — sem API do banco.
                    self.stdout.write('Simulando ciclo de cobrança registrada (Boleto-API fake)...')
                    ciclo_api = self.simular_ciclo_cobranca_api()
                    self.stdout.write(
                        '   ' + ', '.join(f'{v} {k}' for k, v in ciclo_api.items() if v)
                    )

                # 10. Gerar índices de reajuste
                self.stdout.write('Gerando índices de reajuste...')
                indices = self.gerar_indices_reajuste()

                # 11. Criar prestações intermediárias para alguns contratos
                self.stdout.write('Criando prestações intermediárias...')
                intermediarias = self.criar_prestacoes_intermediarias(contratos)

                # 12. Criar acessos ao portal para alguns compradores
                self.stdout.write('Criando acessos ao portal do comprador...')
                acessos = self.criar_acessos_portal(compradores)

                # 13. Criar reajustes aplicados para contratos antigos
                self.stdout.write('Criando reajustes aplicados...')
                reajustes = self.criar_reajustes_aplicados(contratos)

                # 13b. Popular índices reais (IPCA e IGPM históricos das planilhas)
                self.stdout.write('Populando índices reais IPCA/IGPM (planilhas)...')
                indices_reais = self.popular_indices_reais()
                self.stdout.write(f'   {indices_reais} índices reais inseridos/atualizados')

                # 13c. Criar contratos reais (Uanda Silva + Henry Magno)
                self.stdout.write('Criando contratos reais (planilhas Uanda + Henry)...')
                contratos_reais = self.criar_contratos_reais(imobiliarias)
                self.stdout.write(f'   {len(contratos_reais)} contrato(s) real(is) criado(s)')

                # 14. Verificar dados para boleto e remessa
                self.stdout.write('Verificando integridade dos dados para boleto/remessa...')
                self.verificar_dados_boleto_remessa(contratos, contas_bancarias)

                # 15. Criar templates padrão de notificação (Email + SMS + WhatsApp)
                self.stdout.write('Criando templates padrão de notificação...')
                templates_criados = self.criar_templates_notificacao()

                # 10.1 Régua de cobrança (N-03) — sem regras a tela fica vazia
                # e o sistema cai nos padrões de settings.py
                regras_criadas = self.criar_regua_cobranca()
                self.stdout.write(f'   {templates_criados} templates criados/verificados')

                # 16. Gerar arquivo remessa CNAB para boletos simulados
                self.stdout.write('Gerando arquivos de remessa CNAB...')
                remessas_geradas = self.gerar_remessas_cnab()
                self.stdout.write(f'   {remessas_geradas} arquivo(s) de remessa gerado(s)')

                # 17. Simular retornos CNAB para dashboard de Conciliação Bancária
                self.stdout.write('Simulando retornos CNAB (dashboard Conciliação Bancária)...')
                retornos_cnab = self.simular_historico_conciliacao(contas_bancarias)

            # Contagem final
            pf_count = len([c for c in compradores if c.tipo_pessoa == 'PF'])
            pj_count = len([c for c in compradores if c.tipo_pessoa == 'PJ'])

            self.stdout.write(self.style.SUCCESS('\n✅ Dados gerados com sucesso!'))
            self.stdout.write(self.style.SUCCESS('   • 1 Contabilidade'))
            self.stdout.write(self.style.SUCCESS('   • 2 Imobiliárias'))
            self.stdout.write(self.style.SUCCESS(f'   • {len(contas_bancarias)} Contas Bancárias'))
            self.stdout.write(self.style.SUCCESS(f'   • {len(lotes)} Lotes'))
            self.stdout.write(self.style.SUCCESS(f'   • {len(terrenos)} Terrenos'))
            self.stdout.write(self.style.SUCCESS(f'   • {len(compradores)} Compradores ({pf_count} PF + {pj_count} PJ)'))
            self.stdout.write(self.style.SUCCESS(f'   • {len(contratos)} Contratos'))
            self.stdout.write(self.style.SUCCESS(f'   • {tabela_juros_count} Faixas de Juros Escalantes (TabelaJurosContrato)'))
            self.stdout.write(self.style.SUCCESS(f'   • {boletos_simulados} Boletos Simulados (prontos para remessa)'))
            self.stdout.write(self.style.SUCCESS(f'   • {remessas_geradas} Arquivos de Remessa CNAB gerados'))
            self.stdout.write(self.style.SUCCESS(f'   • {intermediarias} Prestações Intermediárias'))
            self.stdout.write(self.style.SUCCESS(f'   • {acessos} Acessos ao Portal'))
            self.stdout.write(self.style.SUCCESS(f'   • {reajustes} Reajustes Aplicados'))
            self.stdout.write(self.style.SUCCESS(f'   • {indices} Índices de Reajuste (gerados)'))
            self.stdout.write(self.style.SUCCESS(f'   • {indices_reais} Índices Reais IPCA/IGPM (planilhas)'))
            self.stdout.write(self.style.SUCCESS(f'   • {len(contratos_reais)} Contratos Reais (Uanda + Henry)'))
            self.stdout.write(self.style.SUCCESS(f'   • {templates_criados} Templates de Notificação (Email+SMS+WhatsApp)'))
            self.stdout.write(self.style.SUCCESS(f'   • {regras_criadas} Regras da Régua de Cobrança (N-03)'))
            self.stdout.write(self.style.SUCCESS(f'   • {retornos_cnab} Arquivos de Retorno CNAB (conciliação bancária)'))

        except Exception as e:
            import traceback
            self.stdout.write(self.style.ERROR('\n❌ ERRO NA GERAÇÃO DE DADOS'))
            self.stdout.write(self.style.ERROR('=' * 60))
            self.stdout.write(self.style.ERROR(f'Tipo: {type(e).__name__}'))
            self.stdout.write(self.style.ERROR(f'Mensagem: {str(e)}'))

            # Se for ValidationError, mostrar detalhes dos campos
            if hasattr(e, 'message_dict'):
                self.stdout.write(self.style.ERROR('\nErros de validação por campo:'))
                for field, errors in e.message_dict.items():
                    self.stdout.write(self.style.ERROR(f'  • {field}: {errors}'))

            # Mostrar traceback completo
            self.stdout.write(self.style.ERROR('\nTraceback completo:'))
            self.stdout.write(self.style.ERROR(traceback.format_exc()))
            self.stdout.write(self.style.ERROR('=' * 60))

            # Re-lançar a exceção para que seja capturada pela view
            raise

    def limpar_dados(self):
        """Limpa todos os dados de teste (tolerante a tabelas ausentes)."""
        from django.db import transaction as _tx, ProgrammingError, OperationalError

        def _safe_delete(model_class, label=''):
            """Apaga todos os registros usando savepoint — ignora tabela inexistente."""
            try:
                with _tx.atomic():  # savepoint: rollback só desta operação se falhar
                    model_class.objects.all().delete()
            except (ProgrammingError, OperationalError) as exc:
                if 'does not exist' in str(exc) or 'no such table' in str(exc):
                    self.stdout.write(
                        self.style.WARNING(f'  ⚠ Tabela {label or model_class.__name__} não existe — pulando.')
                    )
                else:
                    raise

        # CNAB (tabelas criadas por migration 0006 — podem não existir ainda)
        from financeiro.models import ArquivoRemessa, ArquivoRetorno
        _safe_delete(ArquivoRemessa, 'financeiro_arquivoremessa')
        _safe_delete(ArquivoRetorno, 'financeiro_arquivoretorno')

        # Boleto-API: FK parcela usa SET_NULL → não cascateia ao deletar Parcela
        try:
            from financeiro.models import EventoCobrancaApi
            _safe_delete(EventoCobrancaApi, 'financeiro_eventocobrancaapi')
        except ImportError:
            pass

        # Notificações (registros de envio + templates padrão)
        try:
            from notificacoes.models import Notificacao, TemplateNotificacao
            _safe_delete(Notificacao, 'notificacoes_notificacao')
            # Remove apenas templates globais (sem imobiliária) para recriar os padrões
            TemplateNotificacao.objects.filter(imobiliaria__isnull=True).delete()
        except ImportError:
            pass

        # Portal do Comprador
        AcessoComprador.objects.all().delete()
        User.objects.filter(username__startswith='comprador_').delete()

        # Financeiro
        Reajuste.objects.all().delete()
        Parcela.objects.all().delete()

        # Contratos
        PrestacaoIntermediaria.objects.all().delete()
        Contrato.objects.all().delete()
        IndiceReajuste.objects.all().delete()

        # Core
        Imovel.objects.all().delete()
        Comprador.objects.all().delete()
        ContaBancaria.objects.all().delete()
        Imobiliaria.objects.all().delete()
        Contabilidade.objects.all().delete()

    def criar_contabilidade(self):
        """Cria 1 Contabilidade (get_or_create — idempotente)"""
        # CNPJ com DV válido (o Cobrança_API recusa documento inválido). Base
        # antiga (DV errado) é corrigida no lugar para manter a idempotência.
        cnpj = cnpj_com_dv('12345678')
        Contabilidade.objects.filter(cnpj='12.345.678/0001-90').exclude(
            cnpj=cnpj).update(cnpj=cnpj)
        obj, created = Contabilidade.objects.get_or_create(
            cnpj=cnpj,
            defaults={
                'nome': 'Contabilidade Sete Lagoas',
                'razao_social': 'M&S Contabilidade e Consultoria LTDA',
                'endereco': 'Rua Principal, 123 - Centro - Sete Lagoas/MG - CEP: 35700-000',
                'telefone': '(31) 3773-1234',
                'email': 'contato@msbrasil.inf.br',
                'responsavel': 'Maxwell da Silva Oliveira',
                'ativo': True,
            }
        )
        if not created:
            self.stdout.write('   → Contabilidade já existe, reutilizando.')
        return obj

    def criar_imobiliarias(self, contabilidade, quantidade):
        """Cria Imobiliárias com endereço estruturado"""
        imobiliarias = []
        dados = [
            {
                'nome': 'Imobiliária Lagoa Real',
                'cep': '35700-000',
                'logradouro': 'Av. Prefeito Alberto Moura',
                'numero': '100',
                'bairro': 'Centro',
                'cidade': 'Sete Lagoas',
                'estado': 'MG',
                'cor_marca': '1A4E8C',
                'rodape_contato': 'Tel: (31) 3773-2000 | contato@imobiliarialagoareal.com.br',
            },
            {
                'nome': 'Imobiliária Sete Colinas',
                'cep': '35701-000',
                'logradouro': 'Rua Monsenhor Messias',
                'numero': '250',
                'bairro': 'Progresso',
                'cidade': 'Sete Lagoas',
                'estado': 'MG',
                'cor_marca': '2D6E45',
                'rodape_contato': 'Tel: (31) 3773-2100 | contato@imobiliariasetecolinas.com.br',
            }
        ]

        for i, d in enumerate(dados[:quantidade]):
            # CNPJ com DV válido: sem isso o serviço recusa todos os boletos
            # ("documento_cedente: CPF/CNPJ brasileiro inválido").
            cnpj = cnpj_com_dv(f'2345678{i}')
            Imobiliaria.objects.filter(cnpj=f'23.456.78{i}/0001-{10+i:02d}').exclude(
                cnpj=cnpj).update(cnpj=cnpj)
            imobiliaria, created = Imobiliaria.objects.get_or_create(
                cnpj=cnpj,
                defaults={
                    'contabilidade': contabilidade,
                    'tipo_pessoa': 'PJ',
                    'nome': d['nome'],
                    'razao_social': f'{d["nome"]} Negócios Imobiliários LTDA',
                    'cep': d['cep'],
                    'logradouro': d['logradouro'],
                    'numero': d['numero'],
                    'bairro': d['bairro'],
                    'cidade': d['cidade'],
                    'estado': d['estado'],
                    'telefone': f'(31) 3773-{2000+i*100}',
                    'email': f'contato@{d["nome"].lower().replace(" ", "")}.com.br',
                    'responsavel_financeiro': self.fake.name(),
                    'banco': 'Banco do Brasil',
                    'agencia': f'{3000+i}',
                    'conta': f'{50000+i*1000}-{i}',
                    'pix': f'pix@{d["nome"].lower().replace(" ", "")}.com.br',
                    'cor_marca': d.get('cor_marca', ''),
                    'rodape_contato': d.get('rodape_contato', ''),
                    'ativo': True,
                }
            )
            if not created:
                self.stdout.write(f'   → Imobiliária "{d["nome"]}" já existe, reutilizando.')
            imobiliarias.append(imobiliaria)

        return imobiliarias

    def criar_contas_bancarias(self, imobiliarias, so_bancos=None):
        """
        Cria Contas Bancárias para cada imobiliária.

        Todas as contas usam o motor OFFLINE (provider=pycobranca — pyCobrança/
        cobranca_api): boletos e remessa CNAB reais sem credenciais de banco.
        A cobrança registrada (provider=c6/sicoob) exige credenciais e gateway
        próprio, indisponíveis na massa de teste; por isso a demo é offline.
        """
        contas = []

        # layout_cnab (remessa E retorno no motor): BB → 400 | Sicoob → 240 | Bradesco → 400 | C6 → 400
        bancos_config = [
            {
                'banco': '001',  # Banco do Brasil — CNAB offline (pyCobrança)
                'descricao': 'Conta Principal BB',
                'agencia': '3073',
                'agencia_dv': '0',
                'conta': '12345678',
                'conta_dv': '9',
                # 7 dígitos — BB: convenio(7) + seq(10) = 17. O Cobrança_API só
                # aceita convênio de 4, 6 ou 7 dígitos (8 recusa o boleto).
                'convenio': '1234567',
                'carteira': '18',
                'layout_cnab': 'CNAB_400',  # motor gera 240/400, mas só lê retorno 400 do BB
                'nosso_numero_atual': 1,
                'provider': 'pycobranca',
                'account_config': None,
            },
            {
                'banco': '756',  # Sicoob — CNAB/boleto offline (pyCobrança)
                'descricao': 'Conta Sicoob',
                'agencia': '3073',
                'agencia_dv': '0',
                'conta': '12345678',
                'conta_dv': '5',
                'convenio': '123456789',  # 9 dígitos (remessa exige 9; boleto usa os 7 primeiros)
                'carteira': '1',  # Sicoob: 1 dígito (1/3/9); a remessa re-padroniza p/ 2
                'layout_cnab': 'CNAB_240',
                'nosso_numero_atual': 1,
                'provider': 'pycobranca',
                'account_config': None,
            },
            {
                'banco': '237',  # Bradesco — CNAB offline (CNAB 400)
                'descricao': 'Conta Bradesco',
                'agencia': '1234',
                'agencia_dv': '5',
                'conta': '1234567',
                'conta_dv': '0',
                'convenio': '',
                'carteira': '06',
                'layout_cnab': 'CNAB_400',
                'nosso_numero_atual': 1,
                'provider': 'pycobranca',
                'account_config': None,
            },
            {
                'banco': '336',  # C6 Bank — CNAB/boleto offline (pyCobrança)
                'descricao': 'Conta C6 Bank',
                'agencia': '1234',
                'agencia_dv': '5',
                'conta': '12345678',
                'conta_dv': '9',
                'convenio': '123456789012',  # código do beneficiário (até 12 dígitos)
                'carteira': '10',  # C6: 10 (emissão banco) ou 20
                'layout_cnab': 'CNAB_400',
                'nosso_numero_atual': 1,
                'provider': 'pycobranca',
                'account_config': None,
            },
        ]
        if self.banco_unico == '077':
            # Inter: só On-line (o motor offline não o atende). Conta de teste em
            # homologação, sem credenciais: os boletos dela são fictícios.
            bancos_config.append({
                'banco': '077',
                'descricao': 'Conta Banco Inter',
                'agencia': '0001',
                'agencia_dv': '',
                'conta': '1234567',
                'conta_dv': '8',
                'convenio': '',
                'carteira': '112',
                'layout_cnab': 'CNAB_400',
                'nosso_numero_atual': 1,
                'provider': 'inter',
                'account_config': {},
            })
        if so_bancos:
            bancos_config = [c for c in bancos_config if c['banco'] in so_bancos]

        # Banco principal: o escolhido via --banco, ou BB (primeiro da lista)
        banco_principal = self.banco_unico or bancos_config[0]['banco']

        for imob_idx, imobiliaria in enumerate(imobiliarias):
            for config in bancos_config:
                eh_principal = (config['banco'] == banco_principal)
                provider = config.get('provider', 'pycobranca')

                # tenant_id único por imobiliária + banco (Boleto-API precisa; CNAB fica vazio)
                tenant_id = f'imob{imob_idx + 1}-{config["banco"]}' if provider != 'pycobranca' else ''

                agencia = config.get('agencia', '')
                agencia_dv = config.get('agencia_dv', '')
                agencia_completa = f"{agencia}-{agencia_dv}" if agencia and agencia_dv else agencia

                conta_numero = config.get('conta', '')
                conta_dv = config.get('conta_dv', '')
                conta_completa = f"{conta_numero}-{conta_dv}" if conta_numero and conta_dv else conta_numero

                conta, criada = ContaBancaria.objects.get_or_create(
                    imobiliaria=imobiliaria,
                    banco=config['banco'],
                    defaults=dict(
                        descricao=f"{config['descricao']} - {imobiliaria.nome}",
                        principal=eh_principal,
                        agencia=agencia_completa,
                        conta=conta_completa,
                        convenio=config['convenio'],
                        carteira=config['carteira'],
                        nosso_numero_atual=config['nosso_numero_atual'],
                        cobranca_registrada=True,
                        prazo_baixa=30,
                        prazo_protesto=0,
                        layout_cnab=config.get('layout_cnab', 'CNAB_240'),
                        numero_remessa_cnab_atual=1,
                        provider=provider,
                        tenant_id=tenant_id,
                        # Padrões da conta: modo Off (pycobranca) e ambiente HML.
                        boleto_api_ambiente='homologacao',
                        account_config=config.get('account_config'),
                        ativo=True,
                    )
                )

                if not criada:
                    # Sincroniza campos que podem ter mudado entre execuções
                    # (inclui a migração de contas registradas → offline).
                    update_fields = []
                    if conta.principal != eh_principal:
                        conta.principal = eh_principal
                        update_fields.append('principal')
                    if conta.provider != provider:
                        conta.provider = provider
                        update_fields.append('provider')
                    if conta.convenio != config['convenio']:
                        conta.convenio = config['convenio']
                        update_fields.append('convenio')
                    if conta.carteira != config['carteira']:
                        conta.carteira = config['carteira']
                        update_fields.append('carteira')
                    if conta.layout_cnab != config.get('layout_cnab', conta.layout_cnab):
                        conta.layout_cnab = config['layout_cnab']
                        update_fields.append('layout_cnab')
                    if conta.tenant_id != tenant_id:
                        conta.tenant_id = tenant_id
                        update_fields.append('tenant_id')
                    if conta.account_config != config.get('account_config'):
                        conta.account_config = config.get('account_config')
                        update_fields.append('account_config')
                    # Massa de teste nunca cobra de verdade: sempre homologação.
                    if conta.boleto_api_ambiente != 'homologacao':
                        conta.boleto_api_ambiente = 'homologacao'
                        conta.set_bapi_token('')
                        update_fields += ['boleto_api_ambiente', 'bapi_token_cifrado',
                                          'bapi_token_criado_em']
                    if update_fields:
                        conta.save(update_fields=update_fields)

                contas.append(conta)

        return contas

    def criar_loteamentos(self, imobiliarias, num_loteamentos, lotes_por_loteamento):
        """
        Cria Loteamentos com Lotes.
        Últimos 20% dos lotes de cada loteamento ficam disponíveis (não vendidos).
        """
        lotes = []
        lotes_disponiveis = []
        nomes_loteamentos = [
            'Residencial Lagoa Dourada',
            'Condomínio Parque das Águas'
        ]

        # Quantidade de lotes que ficarão disponíveis (não vendidos) - 20%
        lotes_nao_vendidos = int(lotes_por_loteamento * 0.20)

        for i in range(num_loteamentos):
            imobiliaria = imobiliarias[i % len(imobiliarias)]
            nome_loteamento = nomes_loteamentos[i]

            for lote_num in range(1, lotes_por_loteamento + 1):
                quadra = (lote_num - 1) // 10 + 1
                lote_na_quadra = (lote_num - 1) % 10 + 1

                area = Decimal(random.randint(250, 500))
                valor_m2 = Decimal(random.randint(150, 350))
                valor_lote = area * valor_m2

                # Últimos lotes ficam disponíveis (não vendidos)
                disponivel = lote_num > (lotes_por_loteamento - lotes_nao_vendidos)

                # Endereço real (CEP coerente com a cidade) + coordenadas dentro
                # da malha urbana: sem isso o mapa do imóvel abre vazio.
                end_lote = gerar_endereco(random)
                lat, lon = gerar_coordenadas(end_lote['cidade'], random)
                lote = Imovel.objects.create(
                    imobiliaria=imobiliaria,
                    tipo=TipoImovel.LOTE,
                    identificacao=f'Quadra {quadra}, Lote {lote_na_quadra:02d}',
                    loteamento=nome_loteamento,
                    cep=end_lote['cep'],
                    logradouro=end_lote['logradouro'],
                    numero=str(lote_na_quadra),
                    bairro=nome_loteamento,
                    cidade=end_lote['cidade'],
                    estado=end_lote['uf'],
                    latitude=lat,
                    longitude=lon,
                    endereco=(f'Quadra {quadra}, Lote {lote_na_quadra:02d} - '
                              f'{nome_loteamento} - {end_lote["cidade"]}/{end_lote["uf"]}'),
                    area=area,
                    valor=valor_lote,
                    matricula=f'{20000+i*1000+lote_num}',
                    inscricao_municipal=f'{10000+i*1000+lote_num}',
                    disponivel=disponivel,
                    ativo=True
                )

                if disponivel:
                    lotes_disponiveis.append(lote)
                else:
                    lotes.append(lote)

        self.stdout.write(f'   → {len(lotes_disponiveis)} lotes disponíveis (não vendidos)')
        return lotes  # Retorna apenas os lotes vendidos para criar contratos

    def criar_terrenos(self, imobiliarias, quantidade):
        """
        Cria Terrenos com endereço estruturado.
        20% dos terrenos ficam disponíveis (não vendidos).
        """
        terrenos = []
        terrenos_disponiveis = []
        bairros = ['Centro', 'Progresso', 'Santa Luzia', 'Várzea', 'Canaan']
        ceps = ['35700-000', '35701-000', '35702-000', '35703-000']

        # 20% dos terrenos ficam disponíveis
        terrenos_nao_vendidos = int(quantidade * 0.20)

        for i in range(quantidade):
            imobiliaria = random.choice(imobiliarias)
            bairro = random.choice(bairros)
            area = Decimal(random.randint(400, 1000))
            valor_m2 = Decimal(random.randint(200, 450))
            valor_terreno = area * valor_m2
            rua = self.fake.street_name()
            numero = str(random.randint(100, 999))

            # Últimos terrenos ficam disponíveis
            disponivel = i >= (quantidade - terrenos_nao_vendidos)

            end_terreno = gerar_endereco(random)
            lat_t, lon_t = gerar_coordenadas(end_terreno['cidade'], random)
            terreno = Imovel.objects.create(
                imobiliaria=imobiliaria,
                tipo=TipoImovel.TERRENO,
                identificacao=f'Terreno {i+1}',
                loteamento=f'Bairro {end_terreno["bairro"]}',
                cep=end_terreno['cep'],
                logradouro=end_terreno['logradouro'],
                numero=end_terreno['numero'],
                bairro=end_terreno['bairro'],
                cidade=end_terreno['cidade'],
                estado=end_terreno['uf'],
                latitude=lat_t,
                longitude=lon_t,
                endereco=(f'{end_terreno["logradouro"]}, {end_terreno["numero"]} - '
                          f'{end_terreno["bairro"]} - {end_terreno["cidade"]}/{end_terreno["uf"]}'),
                area=area,
                valor=valor_terreno,
                matricula=f'{30000+i}',
                inscricao_municipal=f'{15000+i}',
                disponivel=disponivel,
                ativo=True
            )

            if disponivel:
                terrenos_disponiveis.append(terreno)
            else:
                terrenos.append(terreno)

        self.stdout.write(f'   → {len(terrenos_disponiveis)} terrenos disponíveis (não vendidos)')
        return terrenos  # Retorna apenas os terrenos vendidos para criar contratos

    def criar_compradores(self, quantidade):
        """Cria Compradores - 80% Pessoa Física, 20% Pessoa Jurídica"""
        compradores = []
        bairros = ['Centro', 'Progresso', 'Santa Luzia', 'Várzea', 'Canaan', 'Cidade Nova']
        ceps = ['35700-000', '35701-000', '35702-000', '35703-000']

        # 80% PF, 20% PJ
        qtd_pf = int(quantidade * 0.8)
        qtd_pj = quantidade - qtd_pf

        # Criar Pessoas Físicas — dados válidos (CPF com DV, endereço real cujo
        # CEP/logradouro/bairro/cidade/UF são coerentes entre si, DDD da cidade)
        for i in range(qtd_pf):
            pessoa = gerar_pessoa(random)
            endereco = gerar_endereco(random)
            fones = gerar_telefones(endereco['ddd'], random)
            nome = pessoa['nome']
            estado_civil = random.choice(['SOLTEIRO', 'CASADO', 'DIVORCIADO', 'VIUVO'])

            comprador = Comprador.objects.create(
                tipo_pessoa='PF',
                nome=nome,
                cpf=pessoa['cpf'],
                rg=pessoa['rg'],
                data_nascimento=self.fake.date_of_birth(minimum_age=25, maximum_age=65),
                estado_civil=estado_civil,
                profissao=pessoa['profissao'],
                # Endereço estruturado (real e coerente)
                cep=endereco['cep'],
                logradouro=endereco['logradouro'],
                numero=endereco['numero'],
                complemento=endereco['complemento'],
                bairro=endereco['bairro'],
                cidade=endereco['cidade'],
                estado=endereco['uf'],
                # Contato
                telefone=fones['telefone'],
                celular=fones['celular'],
                email=gerar_email(nome)[:100],
                notificar_email=True,
                notificar_sms=random.choice([True, False]),
                notificar_whatsapp=random.choice([True, False]),
                # Cônjuge (se casado)
                conjuge_nome=gerar_pessoa(random)['nome'] if estado_civil == 'CASADO' else '',
                conjuge_cpf=gerar_cpf(random) if estado_civil == 'CASADO' else '',
                ativo=True
            )
            compradores.append(comprador)

        # Criar Pessoas Jurídicas — CNPJ com DV válido e endereço real coerente
        for i in range(qtd_pj):
            empresa = gerar_empresa(random)
            endereco = gerar_endereco(random)
            fones = gerar_telefones(endereco['ddd'], random)
            razao_social = empresa['razao_social']
            nome_fantasia = empresa['nome_fantasia']
            cnpj = empresa['cnpj']
            responsavel = gerar_pessoa(random)

            comprador = Comprador.objects.create(
                tipo_pessoa='PJ',
                nome=razao_social[:200],
                # Campos PF com valores para PJ (constraints do banco)
                cpf=gerar_cpf(random),  # CPF fictício único (constraint UNIQUE no banco)
                rg='',
                data_nascimento=None,
                estado_civil='',
                profissao='',
                # Campos PJ
                cnpj=cnpj,
                nome_fantasia=nome_fantasia[:200],
                inscricao_estadual=f'{random.randint(100, 999)}.{random.randint(100, 999)}.{random.randint(100, 999)}',
                inscricao_municipal=f'{random.randint(10000, 99999)}',
                responsavel_legal=responsavel['nome'],
                responsavel_cpf=responsavel['cpf'],
                # Endereço estruturado (real e coerente)
                cep=endereco['cep'],
                logradouro=endereco['logradouro'],
                numero=endereco['numero'],
                complemento=random.choice(['Sala 01', 'Sala 02', 'Loja', '', '']),
                bairro=endereco['bairro'],
                cidade=endereco['cidade'],
                estado=endereco['uf'],
                # Contato
                telefone=fones['telefone'],
                celular=fones['celular'],
                email=gerar_email(f'contato {nome_fantasia}', 'com.br')[:100],
                notificar_email=True,
                notificar_sms=False,
                notificar_whatsapp=True,
                ativo=True
            )
            compradores.append(comprador)

        random.shuffle(compradores)
        return compradores

    def criar_contratos(self, imoveis, compradores, imobiliarias):
        """
        Cria Contratos com parcelas até a data de hoje.
        O número de parcelas é limitado para não ultrapassar a data atual.
        """
        contratos = []
        compradores_disponiveis = compradores.copy()
        random.shuffle(compradores_disponiveis)
        hoje = timezone.now().date()

        # Offset global para evitar colisão com contratos já existentes no banco
        seq_global = Contrato.objects.count()

        for i, imovel in enumerate(imoveis):
            if not compradores_disponiveis:
                break

            comprador = compradores_disponiveis.pop()

            # Contratos nos últimos 24 meses
            dias_atras = random.randint(60, 730)  # Mínimo 2 meses atrás
            data_contrato = hoje - timedelta(days=dias_atras)

            # Primeiro vencimento 30 dias após a compra
            data_primeiro_vencimento = data_contrato + timedelta(days=30)

            # Calcular quantas parcelas cabem até hoje
            meses_desde_contrato = (hoje.year - data_primeiro_vencimento.year) * 12 + \
                                   (hoje.month - data_primeiro_vencimento.month)

            # 5% dos contratos são longos (120-360 parcelas) — representam loteamentos
            # Para esses, a data do contrato é recuada para caber mais parcelas
            if random.random() < 0.05:
                numero_parcelas = random.choice([120, 180, 240, 360])
                # Recua a data do contrato para ter pelo menos 24 meses decorridos
                dias_atras = random.randint(730, 1460)
                data_contrato = hoje - timedelta(days=dias_atras)
                data_primeiro_vencimento = data_contrato + timedelta(days=30)
            else:
                # Limitar parcelas entre 6 e o máximo que cabe até hoje
                max_parcelas = max(6, min(meses_desde_contrato + 1, 48))
                numero_parcelas = random.randint(min(6, max_parcelas), max_parcelas)

            # Valor do imóvel baseado na área (garantir precisão decimal)
            area = Decimal(str(imovel.area)).quantize(Decimal('0.01'))
            valor_m2 = Decimal(str(random.randint(150, 350)))
            valor_total = (area * valor_m2).quantize(Decimal('0.01'))

            # Limitar valor_total a 9 dígitos inteiros (max 999,999,999.99)
            max_valor = Decimal('999999999.99')
            if valor_total > max_valor:
                valor_total = max_valor

            # Entrada de 10% a 30% (quantizado para 2 casas decimais)
            percentual = Decimal(str(random.randint(10, 30))) / Decimal('100')
            valor_entrada = (valor_total * percentual).quantize(Decimal('0.01'))

            contrato = Contrato.objects.create(
                imovel=imovel,
                comprador=comprador,
                imobiliaria=imovel.imobiliaria,
                numero_contrato=f'CTR-{data_contrato.year}-{seq_global + i + 1:04d}',
                data_contrato=data_contrato,
                data_primeiro_vencimento=data_primeiro_vencimento,
                valor_total=valor_total,
                valor_entrada=valor_entrada,
                numero_parcelas=numero_parcelas,
                dia_vencimento=random.choice([5, 10, 15, 20, 25]),
                percentual_juros_mora=Decimal('1.00'),
                percentual_multa=Decimal('2.00'),
                tipo_correcao=random.choices(
                    [TipoCorrecao.IPCA, TipoCorrecao.IGPM, TipoCorrecao.INCC,
                     TipoCorrecao.IGPDI, TipoCorrecao.INPC, TipoCorrecao.TR,
                     TipoCorrecao.FIXO],
                    weights=[25, 20, 15, 10, 10, 10, 10], k=1
                )[0],
                prazo_reajuste_meses=12,
                # 30% dos contratos têm spread (0.5 a 2 p.p.)
                spread_reajuste=Decimal(str(round(random.uniform(0.5, 2.0), 4))) if random.random() < 0.3 else None,
                # 20% têm piso (0%)
                reajuste_piso=Decimal('0.0000') if random.random() < 0.2 else None,
                # 15% têm teto (entre 10% e 15%)
                reajuste_teto=Decimal(str(round(random.uniform(10.0, 15.0), 4))) if random.random() < 0.15 else None,
                # Fallback INPC para contratos com IGPM (20% de chance)
                tipo_correcao_fallback='INPC' if random.random() < 0.2 else '',
                # Cláusulas padrão
                percentual_fruicao=Decimal('0.5000'),
                percentual_multa_rescisao_penal=Decimal('10.0000'),
                percentual_multa_rescisao_adm=Decimal('12.0000'),
                percentual_cessao=Decimal('3.0000'),
                intermediarias_reduzem_pmt=random.random() < 0.3,
                intermediarias_reajustadas=random.random() < 0.7,
                tipo_amortizacao=TipoAmortizacao.SAC if random.random() < 0.25 else TipoAmortizacao.PRICE,
                status=StatusContrato.ATIVO,
                observacoes='Contrato gerado automaticamente para teste'
            )
            contratos.append(contrato)

            # TabelaJurosContrato:
            # - FIXO: SEMPRE tem tabela com taxa pré-fixada realista (0.3% a 1.2% a.m.)
            # - Outros: 15% têm juros escalantes por ciclo
            eh_fixo = contrato.tipo_correcao == TipoCorrecao.FIXO
            tem_tabela_juros = eh_fixo or (random.random() < 0.15 and numero_parcelas >= 24)
            if tem_tabela_juros:
                if eh_fixo:
                    # Contrato pré-fixado: taxa única do início ao fim
                    taxa_fixa = Decimal(str(round(random.uniform(0.30, 1.20), 4)))
                    TabelaJurosContrato.objects.create(
                        contrato=contrato,
                        ciclo_inicio=1,
                        ciclo_fim=None,
                        juros_mensal=taxa_fixa,
                        observacoes='Taxa pré-fixada — gerado por dados de teste'
                    )
                else:
                    # Pós-fixado com juros escalantes por ciclo
                    faixas = [
                        (1, 1, Decimal('0.0000')),    # Ano 1: sem juros adicionais
                        (2, 2, Decimal('0.6000')),
                        (3, 3, Decimal('0.6500')),
                        (4, 4, Decimal('0.7000')),
                        (5, 5, Decimal('0.7500')),
                        (6, 6, Decimal('0.8000')),
                        (7, None, Decimal('0.8500')),  # Ano 7 em diante
                    ]
                    for ciclo_ini, ciclo_fim, juros in faixas:
                        TabelaJurosContrato.objects.create(
                            contrato=contrato,
                            ciclo_inicio=ciclo_ini,
                            ciclo_fim=ciclo_fim,
                            juros_mensal=juros,
                            observacoes='Gerado por dados de teste'
                        )
                # Recalcula parcelas com sistema correto (Price ou SAC) após TabelaJuros
                contrato.recalcular_amortizacao()

        return contratos

    def remover_parcelas_futuras(self):
        """Remove parcelas com vencimento após o mês atual"""
        from dateutil.relativedelta import relativedelta

        # Último dia do mês atual
        hoje = timezone.now().date()
        ultimo_dia_mes = hoje.replace(day=1) + relativedelta(months=1) - relativedelta(days=1)

        # Deletar parcelas com vencimento futuro
        parcelas_futuras = Parcela.objects.filter(data_vencimento__gt=ultimo_dia_mes)
        count = parcelas_futuras.count()
        parcelas_futuras.delete()

        return count

    def marcar_parcelas_pagas(self, contratos, percentual=0.90):
        """
        Marca parcelas como pagas (somente parcelas vencidas até a data atual).

        Usa bulk_update: pagar parcela a parcela via registrar_pagamento() gera
        milhares de UPDATEs individuais — em banco remoto (Supabase) o setup
        estoura o tempo de vida do worker e a geração nunca conclui.
        """
        from financeiro.models import Parcela

        hoje = timezone.now().date()
        a_atualizar = []

        for contrato in contratos:
            # Filtrar apenas parcelas com vencimento até hoje
            parcelas = list(contrato.parcelas.filter(
                data_vencimento__lte=hoje
            ).order_by('numero_parcela'))

            parcelas_a_pagar = int(len(parcelas) * percentual)

            for i in range(parcelas_a_pagar):
                parcela = parcelas[i]
                # Cachear o FK: parcela.contrato lazy-load dispararia 1 query
                # por parcela dentro de calcular_juros_multa
                parcela.contrato = contrato

                # Data de pagamento entre vencimento e no máximo hoje
                data_pagamento = min(
                    parcela.data_vencimento + timedelta(days=random.randint(0, 10)),
                    hoje,
                )

                if data_pagamento > parcela.data_vencimento:
                    juros, multa = parcela.calcular_juros_multa(data_pagamento)
                    parcela.valor_juros = juros
                    parcela.valor_multa = multa

                parcela.pago = True
                parcela.data_pagamento = data_pagamento
                parcela.valor_pago = parcela.valor_atual + parcela.valor_juros + parcela.valor_multa
                parcela.observacoes = 'Pagamento gerado automaticamente para teste'
                a_atualizar.append(parcela)

        Parcela.objects.bulk_update(
            a_atualizar,
            ['pago', 'data_pagamento', 'valor_pago', 'valor_juros', 'valor_multa', 'observacoes'],
            batch_size=500,
        )

    def _executar_so_boletos(self):
        """Passo 2 do setup: gera (ou regenera) boletos para dados existentes no banco."""
        from core.models import ContaBancaria
        from contratos.models import Contrato
        from financeiro.models import Parcela, StatusBoleto

        self.stdout.write('Buscando dados existentes...')
        contas_bancarias = list(ContaBancaria.objects.all())
        contratos = list(Contrato.objects.all())

        if not contratos:
            self.stdout.write(self.style.ERROR(
                'Nenhum contrato encontrado. Execute o Passo 1 (gerar dados) primeiro.'
            ))
            return

        # Resetar boletos anteriores de parcelas não pagas — garante que Passo 2
        # sempre regenera mesmo que já tenha sido executado antes (setup idempotente).
        reset_qs = Parcela.objects.filter(
            pago=False,
            status_boleto__in=[StatusBoleto.GERADO, StatusBoleto.REGISTRADO],
        )
        qtd_reset = reset_qs.count()
        if qtd_reset > 0:
            self.stdout.write(f'Resetando {qtd_reset} boleto(s) anteriores para regeneração...')
            reset_qs.update(
                status_boleto=StatusBoleto.NAO_GERADO,
                conta_bancaria=None,
                nosso_numero='',
                nosso_numero_formatado='',
                nosso_numero_dv='',
                cobranca_id='',  # Boleto-API: limpar junto com campos CNAB
                boleto_pdf_db=b'',
                data_geracao_boleto=None,
                data_registro_boleto=None,
                # Boleto fake (Boleto-API): rastreio e dados de cobrança registrada
                codigo_barras='',
                linha_digitavel='',
                valor_boleto=None,
                pix_copia_cola='',
                pix_txid='',
                ext_ref='',
                provider='',
                metodo_cobranca='',
                status_cobranca='',
            )

        if self.banco_unico:
            nomes = {'001': 'Banco do Brasil', '756': 'Sicoob', '237': 'Bradesco', '336': 'C6 Bank', '077': 'Banco Inter'}
            self.stdout.write(self.style.WARNING(
                f'Modo banco único: 100% dos boletos no {nomes[self.banco_unico]} ({self.banco_unico})'
            ))
        if self.banco_unico == '077':
            # A conta Inter de teste não vem do Passo 1 (só existe com --banco 077).
            from core.models import Imobiliaria
            imobs = Imobiliaria.objects.filter(pk__in={c.imobiliaria_id for c in contratos})
            self.criar_contas_bancarias(list(imobs), so_bancos={'077'})
            contas_bancarias = list(ContaBancaria.objects.all())

        self.stdout.write(f'Gerando boletos para {len(contratos)} contratos...')
        count = self.simular_boletos_gerados(contratos, contas_bancarias)
        self.stdout.write(self.style.SUCCESS(f'Passo 2 concluído: {count} boleto(s) gerado(s).'))

    def simular_boletos_gerados(self, contratos, contas_bancarias):
        """
        Gera boletos para parcelas VENCIDAS e pendentes, distribuindo entre TODAS
        as contas bancárias disponíveis (BB, Sicoob, Bradesco) de cada imobiliária.

        Estratégia:
          • Motor offline disponível → boletos REAIS via /api/boleto/multi em lotes
            de 10-20 registros (1 chamada à API por lote → PDFs reais armazenados).
          • API indisponível → fallback: popula campos sem PDF (dados suficientes
            para remessa CNAB e testes).

        Parcelas PAGAS não recebem boleto (não entram em remessa).
        """
        from financeiro.models import StatusBoleto
        from django.utils import timezone as tz

        hoje_date = tz.now().date()

        # ── Fase 1: Selecionar parcelas e atribuir contas ────────────────────
        # --banco informado → 100% dos boletos na conta desse banco
        # sem --banco       → round-robin entre as contas da imobiliária
        contas_por_imob: dict = {}
        for cb in contas_bancarias:
            if self.banco_unico and cb.banco != self.banco_unico:
                continue
            contas_por_imob.setdefault(cb.imobiliaria_id, []).append(cb)
        for contas in contas_por_imob.values():
            contas.sort(key=lambda c: (not c.principal, c.banco))

        pares = []   # list of (parcela, conta)
        for idx, contrato in enumerate(contratos):
            contas_imob = contas_por_imob.get(contrato.imobiliaria_id)
            if not contas_imob:
                continue

            conta = contas_imob[idx % len(contas_imob)]

            parcelas_vencidas = list(
                contrato.parcelas.filter(
                    pago=False,
                    data_vencimento__lt=hoje_date,
                    status_boleto=StatusBoleto.NAO_GERADO,
                ).order_by('data_vencimento')[:5]
            )
            parcelas_a_vencer = list(
                contrato.parcelas.filter(
                    pago=False,
                    data_vencimento__gte=hoje_date,
                    status_boleto=StatusBoleto.NAO_GERADO,
                ).order_by('data_vencimento')[:2]
            )
            for parcela in (parcelas_vencidas or parcelas_a_vencer):
                if not parcela.pago:
                    pares.append((parcela, conta))

        if not pares:
            self.stdout.write('   Nenhuma parcela elegível para boleto.')
            return 0

        # ── Fase 2: Separar por provedor ─────────────────────────────────────
        # Boleto-API (Sicoob/C6): sempre simulado em modo setup — gateway real
        # não está disponível durante a geração de dados de demonstração.
        # Offline pyCobrança (BB/Bradesco): usa API real se disponível, fallback simulado.
        pares_cnab = [(p, c) for p, c in pares if getattr(c, 'provider', 'pycobranca') == 'pycobranca']
        pares_api  = [(p, c) for p, c in pares if getattr(c, 'provider', 'pycobranca') != 'pycobranca']
        # Banco sem motor offline (ex.: Inter 077): não há boleto visual pelo motor,
        # então vai direto para o boleto fictício completo.
        from financeiro.services.bancos import BANCOS_SUPORTADOS as _MOTOR
        pares_fake = [(p, c) for p, c in pares_api if c.banco not in _MOTOR]
        pares_api = [(p, c) for p, c in pares_api if c.banco in _MOTOR]

        from financeiro.services.boleto_service import BoletoService
        service = BoletoService()
        api_disponivel = service.verificar_api_disponivel()
        count = 0

        if pares_cnab:
            if api_disponivel:
                self.stdout.write(
                    f'   → Motor offline disponível — {len(pares_cnab)} boletos CNAB '
                    f'via /api/boleto/multi (lotes de até 200)...'
                )
                resultado = service.gerar_boletos_lote(pares_cnab)
                count += resultado['gerados']
                for e in resultado['erros']:
                    self.stdout.write(self.style.WARNING(f'   ⚠ {e}'))
            else:
                self.stdout.write(
                    f'   → Motor offline indisponível — simulando {len(pares_cnab)} boletos CNAB...'
                )
                count += self._gerar_boletos_simulados(pares_cnab)

        if pares_api:
            providers = sorted({getattr(c, 'provider', '?') for _, c in pares_api})
            if api_disponivel:
                # C6/Sicoob têm DOIS modos no gateway: offline (pycobranca —
                # padrão, sem credenciais) e próprio (REST registrado, exige
                # client_id/secret/pfx e *_REGISTERED_READY=true). Na geração de
                # dados de teste não há credenciais de banco, então usa-se o modo
                # OFFLINE via /api/boleto/multi (lotes de até 200): boletos
                # visuais reais. Os metadados de cobrança registrada
                # (cobranca_id/txid/status) são carimbados por cima para manter
                # os painéis BAPI e os cenários de conciliação populados.
                self.stdout.write(
                    f'   → Boleto-API ({", ".join(providers)}) — {len(pares_api)} boletos '
                    f'visuais via /api/boleto/multi (lotes de até 200) '
                    f'+ metadados registrados simulados...'
                )
                resultado = service.gerar_boletos_lote(pares_api)
                count += resultado['gerados']
                for e in resultado['erros']:
                    self.stdout.write(self.style.WARNING(f'   ⚠ {e}'))
                self._carimbar_metadados_api(pares_api)
            else:
                self.stdout.write(
                    f'   → Boleto-API ({", ".join(providers)}) — simulando '
                    f'{len(pares_api)} boletos registrados...'
                )
                count += self._gerar_boletos_simulados(pares_api)

        if pares_fake:
            bancos_fake = sorted({c.banco for _, c in pares_fake})
            self.stdout.write(
                f'   → Banco só On-line ({", ".join(bancos_fake)}) — simulando '
                f'{len(pares_fake)} boletos registrados fictícios...'
            )
            count += self._gerar_boletos_simulados(pares_fake)

        # ── Fase 3: Estatísticas por banco ────────────────────────────────────
        from financeiro.models import Parcela, StatusBoleto as SB
        for cb in contas_bancarias:
            qtd = Parcela.objects.filter(
                conta_bancaria=cb, pago=False,
                status_boleto__in=[SB.GERADO, SB.REGISTRADO],
            ).count()
            if qtd > 0:
                provider = getattr(cb, 'provider', 'pycobranca')
                if provider != 'pycobranca':
                    label = f'boletos simulados ({provider})'
                elif api_disponivel:
                    label = 'boletos reais'
                else:
                    label = 'boletos simulados CNAB'
                self.stdout.write(f'   → {cb.get_banco_display()} ({cb.banco}): {qtd} {label}')

        return count

    def _carimbar_metadados_api(self, pares):
        """
        Complemento da geração multi (/api/boleto/multi) para contas C6/Sicoob:
        o motor offline gera o boleto visual (PDF/linha/barras), e aqui os
        metadados de cobrança registrada são carimbados por cima — mesma
        alternância boleto/bolepix e mesmos formatos de cobranca_id/txid do
        caminho simulado, para popular painéis e conciliação sem gateway real.
        """
        from core.models import MetodoCobranca
        from financeiro.models import Parcela, StatusBoleto, StatusCobranca
        from financeiro.services.boleto_fake import gerar_pix_copia_cola_fake
        from django.utils import timezone as tz

        hoje = tz.now()
        metodo_por_contrato: dict = {}
        a_atualizar = []
        for parcela, conta in pares:
            parcela.refresh_from_db()
            if parcela.status_boleto != StatusBoleto.GERADO:
                continue  # lote falhou para esta parcela — fica como está
            provider = getattr(conta, 'provider', 'pycobranca')
            if provider == 'c6':
                if parcela.contrato_id not in metodo_por_contrato:
                    proximo_e_bolepix = len(metodo_por_contrato) % 2 == 0
                    metodo_por_contrato[parcela.contrato_id] = (
                        MetodoCobranca.BOLETO_PIX if proximo_e_bolepix
                        else MetodoCobranca.BOLETO
                    )
                metodo = metodo_por_contrato[parcela.contrato_id]
            else:
                metodo = MetodoCobranca.BOLETO

            seq = (parcela.nosso_numero or str(parcela.pk)).lstrip('0') or str(parcela.pk)
            cobranca_id = f'sim-{conta.banco}-{conta.pk}-{seq}'
            ext_ref = (f'bp-{conta.banco}-{conta.pk}-{seq}'
                       if metodo == MetodoCobranca.BOLETO_PIX else '')
            txid = f'GC{parcela.contrato_id:07d}P{parcela.numero_parcela:04d}'
            if metodo == MetodoCobranca.BOLETO_PIX and not parcela.pix_copia_cola:
                parcela.pix_copia_cola = gerar_pix_copia_cola_fake(
                    chave=f'demo-{conta.banco}@teste.com.br',
                    nome=parcela.contrato.comprador.nome,
                    cidade='SETE LAGOAS',
                    valor=parcela.valor_boleto or parcela.valor_atual,
                    txid=txid,
                )
            parcela.registrar_emissao(
                provider=provider, metodo=metodo, status=StatusCobranca.REGISTRADA,
                cobranca_id=cobranca_id, ext_ref=ext_ref, txid=txid,
            )
            parcela.status_boleto = StatusBoleto.REGISTRADO
            parcela.data_registro_boleto = hoje
            a_atualizar.append(parcela)

        Parcela.objects.bulk_update(a_atualizar, [
            'status_boleto', 'data_registro_boleto', 'cobranca_id', 'ext_ref',
            'pix_txid', 'pix_copia_cola', 'provider', 'metodo_cobranca',
            'status_cobranca',
        ], batch_size=200)
        if a_atualizar:
            self.stdout.write(f'   → {len(a_atualizar)} boletos multi carimbados como registrados (Boleto-API)')

    def _gerar_boletos_simulados(self, pares):
        """
        Simula campos de boleto sem chamar APIs externas.

        - Offline (provider=pycobranca): popula nosso_numero no formato CNAB.
        - Boleto-API (provider=sicoob/c6): monta um BOLETO FAKE completo via
          financeiro.services.boleto_fake (linha digitável e código de barras
          com DVs reais, Pix copia-e-cola EMV, PDF de demonstração) e registra
          a emissão pelo mesmo caminho da emissão real (registrar_emissao →
          provider/metodo/status_cobranca REGISTRADA + cobranca_id/ext_ref/txid),
          sem tocar o gateway nem a API do banco.
        """
        from core.models import MetodoCobranca
        from contratos.models import Contrato
        from financeiro.models import Parcela, StatusBoleto, StatusCobranca
        from financeiro.services.boleto_fake import montar_boleto_fake
        from django.utils import timezone as tz

        hoje = tz.now()
        contas_modificadas: dict = {}
        a_atualizar = []
        contratos_bolepix = set()
        metodo_por_contrato: dict = {}

        for parcela, conta in pares:
            if parcela.pago:
                continue

            provider = getattr(conta, 'provider', 'pycobranca')
            conta.nosso_numero_atual += 1
            seq_str = str(conta.nosso_numero_atual).zfill(9)

            if provider != 'pycobranca':
                # BoletoPix só no C6 (BAPI-11); alterna os contratos C6 entre
                # boleto e bolepix para popular as telas com os dois métodos.
                if provider == 'c6':
                    if parcela.contrato_id not in metodo_por_contrato:
                        proximo_e_bolepix = len(metodo_por_contrato) % 2 == 0
                        metodo_por_contrato[parcela.contrato_id] = (
                            MetodoCobranca.BOLETO_PIX if proximo_e_bolepix
                            else MetodoCobranca.BOLETO
                        )
                    metodo = metodo_por_contrato[parcela.contrato_id]
                    if metodo == MetodoCobranca.BOLETO_PIX:
                        contratos_bolepix.add(parcela.contrato_id)
                else:
                    metodo = MetodoCobranca.BOLETO

                # conta.pk no id evita colisão entre contas do mesmo banco em
                # imobiliárias diferentes (cada conta tem sequencial próprio).
                cobranca_id = f'sim-{conta.banco}-{conta.pk}-{seq_str}'
                ext_ref = (f'bp-{conta.banco}-{conta.pk}-{seq_str}'
                           if metodo == MetodoCobranca.BOLETO_PIX else '')
                # Mesmo formato de txid da emissão real (_gerar_via_boleto_api)
                txid = f'GC{parcela.contrato_id:07d}P{parcela.numero_parcela:04d}'

                fake = montar_boleto_fake(
                    banco=conta.banco,
                    valor=parcela.valor_atual or parcela.valor_original,
                    vencimento=parcela.data_vencimento,
                    nosso_numero=seq_str,
                    carteira=conta.carteira or '',
                    pagador=parcela.contrato.comprador.nome,
                    contrato=parcela.contrato.numero_contrato,
                    metodo=str(metodo),
                    txid=txid,
                    cobranca_id=cobranca_id,
                    ext_ref=ext_ref,
                )

                parcela.nosso_numero = fake['nosso_numero']
                parcela.nosso_numero_formatado = fake['nosso_numero_formatado']
                parcela.nosso_numero_dv = fake['nosso_numero_dv']
                parcela.codigo_barras = fake['codigo_barras']
                parcela.linha_digitavel = fake['linha_digitavel']
                parcela.valor_boleto = fake['valor']
                parcela.pix_copia_cola = fake['pix_copia_cola']
                parcela.boleto_pdf_db = fake['pdf_content'] or b''
                # BAPI-10: rastreio provider/método/status na emissão
                parcela.registrar_emissao(
                    provider=provider,
                    metodo=metodo,
                    status=StatusCobranca.REGISTRADA,
                    cobranca_id=cobranca_id,
                    ext_ref=ext_ref,
                    txid=txid,
                )
                # Cobrança registrada confirmada no banco (fake) → REGISTRADO
                parcela.status_boleto = StatusBoleto.REGISTRADO
                parcela.data_registro_boleto = hoje
            else:
                # Offline/CNAB: formato nosso_numero varia por banco
                if conta.banco == '001' and conta.convenio:
                    # BB, 17 posições: convênio de 7 → 7 + 10; outros → 8 + 9.
                    conv = ''.join(c for c in str(conta.convenio) if c.isdigit())
                    nosso_numero_fmt = (conv + seq_str.zfill(10) if len(conv) == 7
                                        else conv.zfill(8) + seq_str)
                else:
                    nosso_numero_fmt = seq_str.zfill(10)
                parcela.nosso_numero = nosso_numero_fmt
                parcela.nosso_numero_formatado = nosso_numero_fmt
                parcela.nosso_numero_dv = ''
                parcela.status_boleto = StatusBoleto.GERADO

            parcela.conta_bancaria = conta
            parcela.numero_documento = parcela.gerar_numero_documento()
            parcela.data_geracao_boleto = hoje
            a_atualizar.append(parcela)
            contas_modificadas[conta.pk] = conta

        Parcela.objects.bulk_update(a_atualizar, [
            'conta_bancaria', 'status_boleto', 'nosso_numero',
            'nosso_numero_formatado', 'nosso_numero_dv',
            'cobranca_id', 'numero_documento', 'data_geracao_boleto',
            'data_registro_boleto', 'codigo_barras', 'linha_digitavel',
            'valor_boleto', 'pix_copia_cola', 'pix_txid', 'ext_ref',
            'provider', 'metodo_cobranca', 'status_cobranca', 'boleto_pdf_db',
        ], batch_size=200)

        for conta_mod in contas_modificadas.values():
            conta_mod.save(update_fields=['nosso_numero_atual'])

        # Coerência BAPI-06/07: habilita os métodos na imobiliária e grava o
        # método escolhido nos contratos que receberam BoletoPix.
        if contratos_bolepix:
            from core.models import Imobiliaria
            imob_ids = set(
                Contrato.objects.filter(pk__in=contratos_bolepix)
                .values_list('imobiliaria_id', flat=True)
            )
            for imob in Imobiliaria.objects.filter(pk__in=imob_ids):
                metodos = list(imob.metodos_cobranca or [])
                if MetodoCobranca.BOLETO_PIX not in metodos:
                    metodos.append(str(MetodoCobranca.BOLETO_PIX))
                    imob.metodos_cobranca = metodos
                    imob.save(update_fields=['metodos_cobranca'])
            Contrato.objects.filter(pk__in=contratos_bolepix).update(
                metodo_cobranca=MetodoCobranca.BOLETO_PIX)

        return len(a_atualizar)

    def _executar_so_cobranca_api(self):
        """Executa só a simulação do ciclo de cobrança registrada (HUs BAPI)."""
        resultado = self.simular_ciclo_cobranca_api()
        if not any(resultado.values()):
            self.stdout.write(self.style.ERROR(
                'Nenhuma cobrança registrada (status REGISTRADA) encontrada. '
                'Gere os boletos antes (Passo 2 / --so-boletos).'
            ))
            return
        self.stdout.write(self.style.SUCCESS('Ciclo de cobrança registrada simulado:'))
        for chave, qtd in resultado.items():
            if qtd:
                self.stdout.write(self.style.SUCCESS(f'   • {qtd} {chave}'))

    def simular_ciclo_cobranca_api(self):
        """
        Simula o ciclo de vida das cobranças registradas (HUs BAPI-13..25) SEM
        chamar a API do banco: injeta eventos FAKE no pipeline REAL do webhook
        (_processar_evento_cobranca), exercitando o casamento por múltiplas
        chaves (cobranca_id/ext_ref/txid), a baixa automática, a idempotência,
        a máquina de estados e o log EventoCobrancaApi.

        Distribuição determinística (por índice) das parcelas REGISTRADAS:
          0-2 → LIQUIDADA por cobranca_id (BAPI-18)      3 → LIQUIDADA por ext_ref/txid (BAPI-13)
          4   → LIQUIDADA por pix.recebido/txid (BAPI-16) 5 → BAIXADA (cancelada no banco)
          6   → EXPIRADA (vencida no banco)               7 → LIQUIDADA → ESTORNADA (BAPI-28)
          8-9 → permanecem REGISTRADAS (em aberto)
        Extras: evento duplicado (BAPI-19), evento fora de ordem (BAPI-24),
        evento sem parcela (BAPI-22) e parcelas AGUARDANDO_CIP (BAPI-25/33).
        """
        import json
        from django.utils import timezone as tz
        from financeiro.models import EventoCobrancaApi, Parcela, StatusCobranca
        from financeiro.views import _processar_evento_cobranca

        # Sequência de event_id única entre execuções (idempotência real do
        # webhook dedupa por event_id — reiniciar do zero marcaria tudo como
        # duplicado numa segunda rodada de --so-cobranca-api).
        if not hasattr(self, '_seq_evento_sim'):
            from financeiro.models import EventoCobrancaApi as _Evt
            self._seq_evento_sim = _Evt.objects.filter(
                event_id__startswith='evt-sim-').count()

        def _evento(status, event, *, cobranca_id='', ext_ref='', txid='',
                    paid_at='', valor=''):
            """Injeta um evento fake no pipeline real do webhook."""
            self._seq_evento_sim += 1
            payload = {
                'id': cobranca_id, 'event': event, 'status': status,
                'ext_ref': ext_ref, 'txid': txid, 'paid_at': paid_at,
                'valor': valor, 'event_id': f'evt-sim-{self._seq_evento_sim:05d}',
                'simulado': True,
            }
            return _processar_evento_cobranca(
                cobranca_id=cobranca_id,
                status_cobranca=status,
                event=event,
                paid_at_str=paid_at,
                valor_str=str(valor),
                payload_raw=json.dumps(payload, ensure_ascii=False, default=str),
                event_id=payload['event_id'],
                ext_ref=ext_ref,
                txid=txid,
            )

        parcelas = list(
            Parcela.objects
            .filter(status_cobranca=StatusCobranca.REGISTRADA, pago=False)
            .exclude(cobranca_id='')
            .select_related('contrato')
            .order_by('pk')
        )

        stats = {
            'liquidadas': 0, 'baixadas': 0, 'expiradas': 0, 'estornadas': 0,
            'registradas (em aberto)': 0, 'aguardando CIP': 0,
            'eventos duplicados': 0, 'eventos fora de ordem': 0,
            'eventos sem parcela': 0,
        }
        primeira_liquidada = None
        primeira_baixada = None

        for i, parcela in enumerate(parcelas):
            papel = i % 10
            valor = parcela.valor_boleto or parcela.valor_atual or 0
            pago_em = min(
                parcela.data_vencimento + timedelta(days=(i % 7)),
                tz.now().date(),
            ).isoformat()

            if papel <= 2:  # BAPI-18: baixa automática por cobranca_id
                r = _evento('liquidado', 'cobranca.liquidada',
                            cobranca_id=parcela.cobranca_id, paid_at=pago_em, valor=valor)
            elif papel == 3:  # BAPI-13/16: casamento sem cobranca_id (ext_ref → txid)
                if parcela.ext_ref:
                    r = _evento('liquidado', 'cobranca.liquidada',
                                ext_ref=parcela.ext_ref, paid_at=pago_em, valor=valor)
                else:
                    r = _evento('liquidado', 'cobranca.liquidada',
                                txid=parcela.pix_txid, paid_at=pago_em, valor=valor)
            elif papel == 4:  # BAPI-16: Pix recebido casa por txid
                r = _evento('', 'pix.recebido',
                            txid=parcela.pix_txid, paid_at=pago_em, valor=valor)
            elif papel == 5:  # BAPI-20/26: cancelada/baixada no banco
                r = _evento('baixado', 'cobranca.baixada',
                            cobranca_id=parcela.cobranca_id)
                if r.get('status') == 'atualizado':
                    stats['baixadas'] += 1
                    if primeira_baixada is None:
                        primeira_baixada = parcela
                continue
            elif papel == 6:  # BAPI-20: expirada (vencida no banco)
                r = _evento('expirado', 'cobranca.expirada',
                            cobranca_id=parcela.cobranca_id)
                if r.get('status') == 'atualizado':
                    stats['expiradas'] += 1
                continue
            elif papel == 7:  # BAPI-28: liquidada e depois estornada pela gestão
                _evento('liquidado', 'cobranca.liquidada',
                        cobranca_id=parcela.cobranca_id, paid_at=pago_em, valor=valor)
                # Estorno segue o fluxo da gestão (estornar_cobranca → transição
                # LIQUIDADA→ESTORNADA), não o webhook — que dedupa pós-baixa.
                parcela.refresh_from_db()
                if parcela.transicionar_cobranca(StatusCobranca.ESTORNADA):
                    EventoCobrancaApi.objects.create(
                        cobranca_id=parcela.cobranca_id,
                        event='pix.devolvido',
                        status_cobranca='estornado',
                        parcela=parcela,
                        valor=valor,
                        status='atualizado',
                        payload_raw=json.dumps(
                            {'simulado': True, 'origem': 'estorno-gestao'},
                            ensure_ascii=False),
                    )
                    stats['estornadas'] += 1
                continue
            else:  # 8-9: permanecem em aberto (REGISTRADA)
                stats['registradas (em aberto)'] += 1
                continue

            if r.get('status') == 'baixado':
                stats['liquidadas'] += 1
                if primeira_liquidada is None:
                    primeira_liquidada = parcela

        # ── Cenários de borda (idempotência / máquina de estados / auditoria) ──
        if primeira_liquidada is not None:
            # BAPI-19: reenvio do banco → duplicado (parcela já baixada)
            r = _evento('liquidado', 'cobranca.liquidada',
                        cobranca_id=primeira_liquidada.cobranca_id,
                        valor=primeira_liquidada.valor_boleto or 0)
            if r.get('status') == 'duplicado':
                stats['eventos duplicados'] += 1
        if primeira_baixada is not None:
            # BAPI-24: evento fora de ordem → ignorado pela máquina de estados
            # ('liquidado' tardio após BAIXADA; BAIXADA→LIQUIDADA é ilegal).
            # Obs.: em parcela já LIQUIDADA o reenvio nem chega à máquina de
            # estados — o dedup por cobranca_id+baixado responde antes (BAPI-19).
            r = _evento('liquidado', 'cobranca.liquidada',
                        cobranca_id=primeira_baixada.cobranca_id,
                        valor=primeira_baixada.valor_boleto or 0)
            if r.get('status') == 'ignorado':
                stats['eventos fora de ordem'] += 1

        # BAPI-22: evento sem parcela vinculada → registrado para auditoria
        r = _evento('liquidado', 'cobranca.liquidada',
                    cobranca_id='sim-000-inexistente')
        if r.get('status') == 'sem_parcela':
            stats['eventos sem parcela'] += 1

        # BAPI-25/33: emissões que caíram no 409/CIP — sem cobranca_id (a
        # emissão não completou), com conta atribuída para a fila reprocessar.
        stats['aguardando CIP'] += self._simular_aguardando_cip()

        return stats

    def _simular_aguardando_cip(self, quantidade=4):
        """
        Marca algumas parcelas sem boleto como AGUARDANDO_CIP (BAPI-25),
        simulando emissões que receberam 409 do banco — insumo para a fila de
        reprocessamento (BAPI-33) e para os filtros das telas de cobrança.
        """
        from core.models import ContaBancaria, MetodoCobranca
        from financeiro.models import Parcela, StatusBoleto, StatusCobranca

        contas_api = list(
            ContaBancaria.objects.exclude(provider='pycobranca').filter(ativo=True)
        )
        marcadas = 0
        for conta in contas_api:
            if marcadas >= quantidade:
                break
            parcela = (
                Parcela.objects
                .filter(
                    contrato__imobiliaria_id=conta.imobiliaria_id,
                    pago=False,
                    status_boleto=StatusBoleto.NAO_GERADO,
                    status_cobranca='',
                )
                .order_by('data_vencimento')
                .first()
            )
            if not parcela:
                continue
            parcela.conta_bancaria = conta
            parcela.registrar_emissao(
                provider=conta.provider,
                metodo=MetodoCobranca.BOLETO,
                status=StatusCobranca.AGUARDANDO_CIP,
            )
            parcela.save(update_fields=[
                'conta_bancaria', 'provider', 'metodo_cobranca', 'status_cobranca',
            ])
            marcadas += 1
        return marcadas

    def verificar_dados_boleto_remessa(self, contratos, contas_bancarias):
        """
        Verifica se os dados gerados estão completos para emissão de boleto
        e geração de arquivo remessa, reportando problemas encontrados.

        Regras verificadas (conforme BRCobranca):
        - Conta bancária: agencia, conta, convenio (se obrigatório), posto/byte_idt (Sicredi), emissao (Caixa)
        - Imobiliária: CNPJ preenchido (cedente do boleto)
        - Comprador: CPF ou CNPJ preenchido, endereço, nome
        - Parcela com boleto: nosso_numero, numero_documento, conta_bancaria
        - Parcelas PAGAS não devem ter boleto gerado (não entram em remessa)
        """
        from financeiro.models import Parcela, StatusBoleto

        CAMPOS_OBRIG_BANCO = {
            '001': {'convenio': 'Convênio (4, 6 ou 7 dígitos)'},
            '033': {'convenio': 'Convênio (7 dígitos)'},
            '104': {'convenio': 'Convênio (6 dígitos)', 'emissao': 'Emissão (1 dígito)', 'codigo_beneficiario': 'Código Beneficiário'},
            '748': {'convenio': 'Convênio', 'posto': 'Posto (2 dígitos)', 'byte_idt': 'Byte IDT (1 dígito)'},
            '756': {'convenio': 'Convênio'},
            '336': {'convenio': 'Convênio (código do beneficiário, até 12 dígitos)'},
        }

        alertas = []
        ok_count = 0

        # 1. Verificar contas bancárias
        for cb in contas_bancarias:
            problemas_cb = []
            if not cb.agencia:
                problemas_cb.append('Agência vazia')
            if not cb.conta:
                problemas_cb.append('Conta vazia')
            campos_req = CAMPOS_OBRIG_BANCO.get(cb.banco, {})
            for campo, label in campos_req.items():
                valor = getattr(cb, campo, '') or ''
                if not valor.strip():
                    problemas_cb.append(f'{label} vazio')
            if problemas_cb:
                alertas.append(f'Conta {cb.get_banco_display()} ({cb}): {", ".join(problemas_cb)}')
            else:
                ok_count += 1

        # 2. Verificar imobiliárias
        for contrato in contratos[:10]:  # Amostra
            imob = contrato.imobiliaria
            if not imob.cnpj and not getattr(imob, 'cpf', None):
                alertas.append(f'Imobiliária "{imob.nome}" sem CNPJ/CPF (necessário para cedente do boleto)')

        # 3. Verificar compradores
        sem_doc = 0
        sem_end = 0
        for contrato in contratos:
            c = contrato.comprador
            if not c.cpf and not c.cnpj:
                sem_doc += 1
            if not c.nome:
                alertas.append(f'Comprador ID {c.pk} sem nome')
            if not (getattr(c, 'logradouro', '') or getattr(c, 'endereco', '')):
                sem_end += 1
        if sem_doc:
            alertas.append(f'{sem_doc} comprador(es) sem CPF/CNPJ (campo sacado_documento do boleto)')
        if sem_end:
            alertas.append(f'{sem_end} comprador(es) sem endereço (campo sacado_endereco do boleto)')

        # 4. Verificar parcelas com boleto gerado
        parcelas_boleto = Parcela.objects.filter(status_boleto=StatusBoleto.GERADO)
        sem_nosso_num = parcelas_boleto.filter(nosso_numero='').count()
        sem_num_doc = parcelas_boleto.filter(numero_documento='').count()
        sem_conta = parcelas_boleto.filter(conta_bancaria__isnull=True).count()
        pagas_com_boleto = parcelas_boleto.filter(pago=True).count()

        if sem_nosso_num:
            alertas.append(f'{sem_nosso_num} boleto(s) sem nosso_numero')
        if sem_num_doc:
            alertas.append(f'{sem_num_doc} boleto(s) sem numero_documento')
        if sem_conta:
            alertas.append(f'{sem_conta} boleto(s) sem conta_bancária vinculada')
        if pagas_com_boleto:
            alertas.append(
                f'⚠ {pagas_com_boleto} parcela(s) PAGA(S) ainda com status GERADO '
                f'— não entrarão em remessa (correto), mas status deveria ser PAGO'
            )

        # 5. Resumo por banco
        for cb in contas_bancarias:
            qtd = parcelas_boleto.filter(conta_bancaria=cb, pago=False).count()
            self.stdout.write(f'   [OK] {cb.get_banco_display():20s} — {qtd} boletos prontos para remessa')

        # 6. Exibir resultado
        if alertas:
            self.stdout.write(self.style.WARNING(f'\n⚠ {len(alertas)} problema(s) encontrado(s):'))
            for a in alertas:
                self.stdout.write(self.style.WARNING(f'   • {a}'))
        else:
            self.stdout.write(self.style.SUCCESS('   Todos os dados verificados sem problemas.'))

    def gerar_cpf(self):
        """Gera um CPF fictício formatado"""
        cpf = [random.randint(0, 9) for _ in range(9)]

        soma = sum((10 - i) * cpf[i] for i in range(9))
        digito1 = (soma * 10 % 11) % 10
        cpf.append(digito1)

        soma = sum((11 - i) * cpf[i] for i in range(10))
        digito2 = (soma * 10 % 11) % 10
        cpf.append(digito2)

        return f'{cpf[0]}{cpf[1]}{cpf[2]}.{cpf[3]}{cpf[4]}{cpf[5]}.{cpf[6]}{cpf[7]}{cpf[8]}-{cpf[9]}{cpf[10]}'

    def gerar_cnpj(self):
        """Gera um CNPJ fictício formatado"""
        cnpj = [random.randint(0, 9) for _ in range(8)] + [0, 0, 0, 1]

        # Primeiro dígito verificador
        pesos1 = [5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2]
        soma = sum(cnpj[i] * pesos1[i] for i in range(12))
        resto = soma % 11
        digito1 = 0 if resto < 2 else 11 - resto
        cnpj.append(digito1)

        # Segundo dígito verificador
        pesos2 = [6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2]
        soma = sum(cnpj[i] * pesos2[i] for i in range(13))
        resto = soma % 11
        digito2 = 0 if resto < 2 else 11 - resto
        cnpj.append(digito2)

        return f'{cnpj[0]}{cnpj[1]}.{cnpj[2]}{cnpj[3]}{cnpj[4]}.{cnpj[5]}{cnpj[6]}{cnpj[7]}/{cnpj[8]}{cnpj[9]}{cnpj[10]}{cnpj[11]}-{cnpj[12]}{cnpj[13]}'

    def gerar_indices_reajuste(self):
        """
        Gera índices de reajuste mensais para os últimos 36 meses.
        Valores baseados em médias históricas reais.
        Popula numero_indice para exercitar o caminho de cálculo exato
        em IndiceReajuste.get_acumulado_periodo() (Método 1).
        """
        count = 0
        hoje = timezone.now().date()

        # Configuração: (tipo, min_var%, max_var%, fonte, numero_indice_base)
        # Bases aproximadas de valores reais publicados (referência: jan 36 meses atrás)
        indices_config = [
            ('IPCA',  0.30, 0.80, 'IBGE/SIDRA', Decimal('6000.0000')),
            ('IGPM',  0.20, 1.00, 'BCB/FGV',    Decimal('3000.0000')),
            ('INCC',  0.25, 0.70, 'BCB/FGV',    Decimal('2000.0000')),
            ('IGPDI', 0.20, 0.90, 'BCB/FGV',    Decimal('2500.0000')),
            ('INPC',  0.25, 0.75, 'IBGE/SIDRA', Decimal('5500.0000')),
            ('TR',    0.00, 0.15, 'BCB',         Decimal('3.0000')),
            ('SELIC', 0.80, 1.10, 'BCB',         Decimal('100.0000')),
        ]

        # numero_indice corrente por tipo (começa um mês antes do período)
        numero_indice_atual = {tipo: base for tipo, *_, base in indices_config}

        # Gerar últimos 36 meses (usa relativedelta para datas precisas)
        from dateutil.relativedelta import relativedelta
        for meses_atras in range(36, 0, -1):
            data = hoje - relativedelta(months=meses_atras)
            ano = data.year
            mes = data.month

            for tipo, min_val, max_val, fonte, _ in indices_config:
                valor = Decimal(str(round(random.uniform(min_val, max_val), 4)))

                # Avançar numero_indice: C(t) = C(t-1) × (1 + valor/100)
                numero_indice_atual[tipo] = (
                    numero_indice_atual[tipo] * (1 + valor / 100)
                ).quantize(Decimal('0.0001'))

                acum_ano = None
                if mes > 1:
                    indices_ano = IndiceReajuste.objects.filter(
                        tipo_indice=tipo, ano=ano, mes__lt=mes
                    ).values_list('valor', flat=True)
                    if indices_ano:
                        acum = Decimal('1')
                        for v in indices_ano:
                            acum *= (1 + v / 100)
                        acum *= (1 + valor / 100)
                        acum_ano = (acum - 1) * 100

                IndiceReajuste.objects.update_or_create(
                    tipo_indice=tipo,
                    ano=ano,
                    mes=mes,
                    defaults={
                        'valor': valor,
                        'valor_acumulado_ano': acum_ano,
                        'valor_acumulado_12m': None,
                        'numero_indice': numero_indice_atual[tipo],
                        'fonte': f'{fonte} (teste)',
                        'data_importacao': timezone.now(),
                    }
                )
                count += 1

        return count

    def criar_contratos_cenarios_hu(self, imobiliarias, compradores):
        """
        Cria contratos determinísticos que cobrem todos os cenários da HU:
        Geração de Parcelas, Correção Monetária e Saldo Devedor.

        Cenários criados:
          A — FIXO + Price + TabelaJuros (contrato pré-fixado padrão)
          B — FIXO + SAC + TabelaJuros (pré-fixado amortização constante)
          C — IPCA + Price + sem TabelaJuros + reajuste aplicado (modo SIMPLES)
          D — IPCA + Price + TabelaJuros escalante + reajuste aplicado (modo TABELA PRICE)
          E — IGPM + Price + intermediarias_reduzem_pmt + sem TabelaJuros
        """
        from dateutil.relativedelta import relativedelta
        from contratos.models import IndiceReajuste
        from django.db.models import Sum

        hoje = timezone.now().date()
        imob = imobiliarias[0]
        seq = Contrato.objects.count()
        contratos_criados = []

        # Usar compradores disponíveis (últimos da lista, não usados nos contratos aleatórios)
        pool = list(compradores[-5:]) if len(compradores) >= 5 else list(compradores)

        def _imovel(sufixo, area='300.00'):
            _lat, _lon = gerar_coordenadas('Sete Lagoas', random)
            return Imovel.objects.create(
                imobiliaria=imob,
                tipo=TipoImovel.LOTE,
                identificacao=f'Cenário {sufixo}',
                area=Decimal(area),
                cep='35701-057',
                logradouro='Avenida Dr. Renato Azeredo',
                numero=sufixo,
                bairro='Jardim Cambuí',
                cidade='Sete Lagoas',
                estado='MG',
                latitude=_lat,
                longitude=_lon,
                disponivel=False,
                observacoes=f'Imóvel de cenário de teste HU {sufixo}',
            )

        def _comprador(idx):
            return pool[idx % len(pool)]

        # ── CENÁRIO A: FIXO + Price + TabelaJuros ────────────────────────────
        data_a = hoje - relativedelta(months=18)
        imovel_a = _imovel('HU-A')
        ctr_a = Contrato.objects.create(
            imobiliaria=imob,
            imovel=imovel_a,
            comprador=_comprador(0),
            numero_contrato=f'HU-A-{seq+1:04d}',
            data_contrato=data_a,
            data_primeiro_vencimento=data_a + relativedelta(months=1),
            valor_total=Decimal('130000.00'),
            valor_entrada=Decimal('10000.00'),
            numero_parcelas=24,
            dia_vencimento=15,
            tipo_correcao=TipoCorrecao.FIXO,
            tipo_amortizacao=TipoAmortizacao.PRICE,
            prazo_reajuste_meses=12,
            percentual_juros_mora=Decimal('1.00'),
            percentual_multa=Decimal('2.00'),
            status=StatusContrato.ATIVO,
            observacoes='CENÁRIO HU-A: FIXO + Price + TabelaJuros 0.6% a.m.',
        )
        TabelaJurosContrato.objects.create(
            contrato=ctr_a, ciclo_inicio=1, ciclo_fim=None,
            juros_mensal=Decimal('0.6000'),
            observacoes='Taxa pré-fixada cenário HU-A'
        )
        ctr_a.recalcular_amortizacao()
        contratos_criados.append(ctr_a)

        # ── CENÁRIO B: FIXO + SAC + TabelaJuros ──────────────────────────────
        data_b = hoje - relativedelta(months=18)
        imovel_b = _imovel('HU-B')
        ctr_b = Contrato.objects.create(
            imobiliaria=imob,
            imovel=imovel_b,
            comprador=_comprador(1),
            numero_contrato=f'HU-B-{seq+2:04d}',
            data_contrato=data_b,
            data_primeiro_vencimento=data_b + relativedelta(months=1),
            valor_total=Decimal('130000.00'),
            valor_entrada=Decimal('10000.00'),
            numero_parcelas=24,
            dia_vencimento=10,
            tipo_correcao=TipoCorrecao.FIXO,
            tipo_amortizacao=TipoAmortizacao.SAC,
            prazo_reajuste_meses=12,
            percentual_juros_mora=Decimal('1.00'),
            percentual_multa=Decimal('2.00'),
            status=StatusContrato.ATIVO,
            observacoes='CENÁRIO HU-B: FIXO + SAC + TabelaJuros 0.6% a.m.',
        )
        TabelaJurosContrato.objects.create(
            contrato=ctr_b, ciclo_inicio=1, ciclo_fim=None,
            juros_mensal=Decimal('0.6000'),
            observacoes='Taxa pré-fixada cenário HU-B'
        )
        ctr_b.recalcular_amortizacao()
        contratos_criados.append(ctr_b)

        # ── CENÁRIO C: IPCA + Price + sem TabelaJuros + reajuste SIMPLES ─────
        data_c = hoje - relativedelta(months=20)
        imovel_c = _imovel('HU-C')
        ctr_c = Contrato.objects.create(
            imobiliaria=imob,
            imovel=imovel_c,
            comprador=_comprador(2),
            numero_contrato=f'HU-C-{seq+3:04d}',
            data_contrato=data_c,
            data_primeiro_vencimento=data_c + relativedelta(months=1),
            valor_total=Decimal('96000.00'),
            valor_entrada=Decimal('6000.00'),
            numero_parcelas=36,
            dia_vencimento=5,
            tipo_correcao=TipoCorrecao.IPCA,
            tipo_amortizacao=TipoAmortizacao.PRICE,
            prazo_reajuste_meses=12,
            spread_reajuste=Decimal('0.5000'),
            percentual_juros_mora=Decimal('1.00'),
            percentual_multa=Decimal('2.00'),
            status=StatusContrato.ATIVO,
            observacoes='CENÁRIO HU-C: IPCA + Price + sem TabelaJuros (modo SIMPLES)',
        )
        contratos_criados.append(ctr_c)
        # Aplicar reajuste ciclo 2 se índice disponível
        periodo_inicio = data_c
        periodo_fim = data_c + relativedelta(months=12) - relativedelta(days=1)
        perc_c = IndiceReajuste.get_acumulado_periodo(
            'IPCA', periodo_inicio.year, periodo_inicio.month,
            periodo_fim.year, periodo_fim.month
        )
        if perc_c is not None:
            perc_final_c = perc_c + Decimal('0.5000')
            reajuste_c = Reajuste.objects.create(
                contrato=ctr_c, ciclo=2, data_reajuste=data_c + relativedelta(months=12),
                indice_tipo='IPCA', percentual=perc_final_c, percentual_bruto=perc_c,
                spread_aplicado=Decimal('0.5000'),
                parcela_inicial=13, parcela_final=min(24, 36),
                periodo_referencia_inicio=periodo_inicio, periodo_referencia_fim=periodo_fim,
                aplicado_manual=True,
            )
            reajuste_c.aplicar_reajuste()

        # ── CENÁRIO D: IPCA + Price + TabelaJuros + reajuste TABELA PRICE ────
        data_d = hoje - relativedelta(months=20)
        imovel_d = _imovel('HU-D')
        ctr_d = Contrato.objects.create(
            imobiliaria=imob,
            imovel=imovel_d,
            comprador=_comprador(3),
            numero_contrato=f'HU-D-{seq+4:04d}',
            data_contrato=data_d,
            data_primeiro_vencimento=data_d + relativedelta(months=1),
            valor_total=Decimal('96000.00'),
            valor_entrada=Decimal('6000.00'),
            numero_parcelas=36,
            dia_vencimento=20,
            tipo_correcao=TipoCorrecao.IPCA,
            tipo_amortizacao=TipoAmortizacao.PRICE,
            prazo_reajuste_meses=12,
            percentual_juros_mora=Decimal('1.00'),
            percentual_multa=Decimal('2.00'),
            status=StatusContrato.ATIVO,
            observacoes='CENÁRIO HU-D: IPCA + Price + TabelaJuros (modo TABELA PRICE)',
        )
        TabelaJurosContrato.objects.create(
            contrato=ctr_d, ciclo_inicio=1, ciclo_fim=1, juros_mensal=Decimal('0.0000'),
            observacoes='Ciclo 1 sem juros HU-D'
        )
        TabelaJurosContrato.objects.create(
            contrato=ctr_d, ciclo_inicio=2, ciclo_fim=None, juros_mensal=Decimal('0.6000'),
            observacoes='Ciclo 2+ taxa 0.6% HU-D'
        )
        ctr_d.recalcular_amortizacao()
        contratos_criados.append(ctr_d)
        # Aplicar reajuste ciclo 2 se índice disponível
        perc_d = IndiceReajuste.get_acumulado_periodo(
            'IPCA', data_d.year, data_d.month,
            (data_d + relativedelta(months=12) - relativedelta(days=1)).year,
            (data_d + relativedelta(months=12) - relativedelta(days=1)).month,
        )
        if perc_d is not None:
            fim_ref_d = data_d + relativedelta(months=12) - relativedelta(days=1)
            reajuste_d = Reajuste.objects.create(
                contrato=ctr_d, ciclo=2, data_reajuste=data_d + relativedelta(months=12),
                indice_tipo='IPCA', percentual=perc_d, percentual_bruto=perc_d,
                parcela_inicial=13, parcela_final=min(24, 36),
                periodo_referencia_inicio=data_d, periodo_referencia_fim=fim_ref_d,
                aplicado_manual=True,
            )
            reajuste_d.aplicar_reajuste()

        # ── CENÁRIO E: IGPM + Price + intermediarias_reduzem_pmt ─────────────
        data_e = hoje - relativedelta(months=15)
        imovel_e = _imovel('HU-E')
        ctr_e = Contrato.objects.create(
            imobiliaria=imob,
            imovel=imovel_e,
            comprador=_comprador(4),
            numero_contrato=f'HU-E-{seq+5:04d}',
            data_contrato=data_e,
            data_primeiro_vencimento=data_e + relativedelta(months=1),
            valor_total=Decimal('100000.00'),
            valor_entrada=Decimal('10000.00'),
            numero_parcelas=24,
            dia_vencimento=25,
            tipo_correcao=TipoCorrecao.IGPM,
            tipo_amortizacao=TipoAmortizacao.PRICE,
            prazo_reajuste_meses=12,
            intermediarias_reduzem_pmt=True,
            intermediarias_reajustadas=True,
            percentual_juros_mora=Decimal('1.00'),
            percentual_multa=Decimal('2.00'),
            status=StatusContrato.ATIVO,
            observacoes='CENÁRIO HU-E: IGPM + Price + intermediarias_reduzem_pmt=True',
        )
        # Criar intermediárias ANTES do recalcular_amortizacao (correto)
        PrestacaoIntermediaria.objects.create(
            contrato=ctr_e, numero_sequencial=1, mes_vencimento=6,
            valor=Decimal('5000.00'),
            observacoes='Intermediária cenário HU-E mês 6'
        )
        PrestacaoIntermediaria.objects.create(
            contrato=ctr_e, numero_sequencial=2, mes_vencimento=12,
            valor=Decimal('5000.00'),
            observacoes='Intermediária cenário HU-E mês 12'
        )
        # base_pv = valor_financiado - soma_intermediarias = 90.000 - 10.000 = 80.000
        soma_inter_e = ctr_e.intermediarias.aggregate(total=Sum('valor'))['total'] or Decimal('0')
        base_pv_e = max(ctr_e.valor_financiado - soma_inter_e, Decimal('0.01'))
        ctr_e.recalcular_amortizacao(base_pv=base_pv_e)
        contratos_criados.append(ctr_e)

        return contratos_criados

    def criar_prestacoes_intermediarias(self, contratos):
        """
        Cria prestações intermediárias para alguns contratos.
        30% dos contratos (com prazo >= 24 meses) terão prestações intermediárias.
        """
        count = 0

        # Filtrar apenas contratos com prazo suficiente para intermediárias
        contratos_longos = [c for c in contratos if c.numero_parcelas >= 24]

        if not contratos_longos:
            self.stdout.write('   → Nenhum contrato com prazo >= 24 meses para intermediárias')
            return 0

        contratos_com_intermediarias = random.sample(
            contratos_longos,
            k=min(int(len(contratos_longos) * 0.30), len(contratos_longos))
        )

        for contrato in contratos_com_intermediarias:
            # Pular contratos que já têm intermediárias (ex: cenários HU configurados manualmente)
            if contrato.intermediarias.exists():
                continue

            # Intervalo: 50% usa a cada 6 meses, 50% a cada 12 meses
            intervalo = random.choice([6, 12])
            max_intermediarias = contrato.numero_parcelas // intervalo

            if max_intermediarias < 1:
                continue

            # Número de intermediárias: 1 até o máximo permitido
            num_intermediarias = random.randint(1, min(10, max_intermediarias))

            # Atualizar campo do contrato
            if hasattr(contrato, 'quantidade_intermediarias'):
                contrato.quantidade_intermediarias = num_intermediarias
                contrato.save(update_fields=['quantidade_intermediarias'])

            for seq in range(1, num_intermediarias + 1):
                # Vencimento a cada `intervalo` meses
                mes_vencimento = seq * intervalo
                if mes_vencimento > contrato.numero_parcelas:
                    break

                # Valor: 5% a 15% do valor total do contrato
                percentual = Decimal(str(random.randint(5, 15))) / Decimal('100')
                valor_base = Decimal(str(contrato.valor_total)).quantize(Decimal('0.01'))
                valor = (valor_base * percentual).quantize(Decimal('0.01'))

                # 50% das intermediárias já estão pagas
                paga = random.choice([True, False])
                data_pagamento = None
                valor_pago = None

                if paga:
                    # Data de pagamento no mês do vencimento
                    from dateutil.relativedelta import relativedelta
                    data_base = contrato.data_primeiro_vencimento + relativedelta(months=mes_vencimento - 1)
                    if data_base <= timezone.now().date():
                        data_pagamento = data_base + timedelta(days=random.randint(0, 10))
                        if data_pagamento > timezone.now().date():
                            data_pagamento = timezone.now().date()
                        valor_pago = valor
                    else:
                        paga = False

                PrestacaoIntermediaria.objects.create(
                    contrato=contrato,
                    numero_sequencial=seq,
                    mes_vencimento=mes_vencimento,
                    valor=valor,
                    paga=paga,
                    data_pagamento=data_pagamento,
                    valor_pago=valor_pago,
                    observacoes=f'Prestação intermediária {seq} - gerada para teste'
                )
                count += 1

        return count

    def criar_acessos_portal(self, compradores):
        """
        Cria acessos ao portal do comprador para 20% dos compradores.
        Usa CPF ou CNPJ como username.
        """
        count = 0
        compradores_com_acesso = random.sample(
            compradores,
            k=int(len(compradores) * 0.20)
        )

        for comprador in compradores_com_acesso:
            # Determinar documento (CPF ou CNPJ)
            if comprador.tipo_pessoa == 'PF':
                documento = comprador.cpf.replace('.', '').replace('-', '')
            else:
                documento = comprador.cnpj.replace('.', '').replace('/', '').replace('-', '')

            username = f'comprador_{documento}'

            # Verificar se usuário já existe
            if User.objects.filter(username=username).exists():
                continue

            # Criar usuário
            user = User.objects.create_user(
                username=username,
                email=comprador.email or f'{documento}@teste.com',
                password='teste123',  # Senha padrão para testes
                first_name=comprador.nome.split()[0] if comprador.nome else '',
                last_name=' '.join(comprador.nome.split()[1:3]) if comprador.nome else ''
            )

            # Criar acesso
            AcessoComprador.objects.create(
                comprador=comprador,
                usuario=user,
                email_verificado=True,  # Já verificado para testes
                ativo=True
            )
            count += 1

        self.stdout.write('   → Senha padrão para acessos de teste: teste123')
        return count

    def criar_reajustes_aplicados(self, contratos):
        """
        Cria e aplica reajustes para contratos com mais de 12 meses.

        Regra correta:
        - Ciclo 1 (parcelas 1-12): isento.
        - Ciclo N (parcelas 13-24, 25-36, …): usa o acumulado do índice
          nos 12 meses do ciclo anterior (período de referência correto).
        - Busca o índice real da base; se não disponível, usa percentual
          aleatório realista para não bloquear os dados de teste.
        """
        from dateutil.relativedelta import relativedelta
        from contratos.models import IndiceReajuste, TabelaJurosContrato

        count = 0
        hoje = timezone.now().date()

        for contrato in contratos:
            # FIXO não tem reajuste
            if contrato.tipo_correcao == TipoCorrecao.FIXO:
                continue

            prazo = contrato.prazo_reajuste_meses
            meses_decorridos = (hoje.year - contrato.data_contrato.year) * 12 + \
                               (hoje.month - contrato.data_contrato.month)
            ciclos_completos = meses_decorridos // prazo

            if ciclos_completos < 1:
                continue

            # Aplicar cada ciclo pendente sequencialmente (ciclo 2, 3, …)
            for ciclo in range(2, ciclos_completos + 2):
                data_inicio_ciclo = contrato.data_contrato + relativedelta(months=(ciclo - 1) * prazo)
                if data_inicio_ciclo > hoje:
                    break

                if Reajuste.objects.filter(contrato=contrato, ciclo=ciclo).exists():
                    continue

                parcela_inicial = (ciclo - 1) * prazo + 1
                parcela_final = min(ciclo * prazo, contrato.numero_parcelas)

                if parcela_inicial > contrato.numero_parcelas:
                    break

                # Período de referência: os 12 meses do ciclo anterior
                inicio_ref = contrato.data_contrato + relativedelta(months=(ciclo - 2) * prazo)
                fim_ref = data_inicio_ciclo - relativedelta(days=1)

                # Buscar acumulado real do índice; fallback: percentual aleatório
                percentual_bruto = IndiceReajuste.get_acumulado_periodo(
                    contrato.tipo_correcao,
                    inicio_ref.year, inicio_ref.month,
                    fim_ref.year, fim_ref.month,
                )
                if percentual_bruto is None:
                    percentual_bruto = Decimal(str(round(random.uniform(3.5, 6.5), 4)))

                # Aplicar spread do contrato (índice composto).
                # Em modo TABELA PRICE (TabelaJurosContrato presente), spread NÃO é adicionado
                # ao índice — a taxa de financiamento vem da tabela, não do spread_reajuste.
                tem_tabela = TabelaJurosContrato.objects.filter(contrato=contrato).exists()
                spread = Decimal('0') if tem_tabela else (contrato.spread_reajuste or Decimal('0'))
                percentual_com_spread = percentual_bruto + spread

                # Aplicar teto e piso configurados no contrato
                percentual_final = percentual_com_spread
                if contrato.reajuste_piso is not None:
                    percentual_final = max(contrato.reajuste_piso, percentual_final)
                if contrato.reajuste_teto is not None:
                    percentual_final = min(contrato.reajuste_teto, percentual_final)

                reajuste = Reajuste.objects.create(
                    contrato=contrato,
                    data_reajuste=data_inicio_ciclo,
                    indice_tipo=contrato.tipo_correcao,
                    percentual=percentual_final,
                    percentual_bruto=percentual_bruto,
                    spread_aplicado=spread if spread else None,
                    piso_aplicado=contrato.reajuste_piso,
                    teto_aplicado=contrato.reajuste_teto,
                    parcela_inicial=parcela_inicial,
                    parcela_final=parcela_final,
                    ciclo=ciclo,
                    periodo_referencia_inicio=inicio_ref,
                    periodo_referencia_fim=fim_ref,
                    aplicado_manual=False,
                )

                reajuste.aplicar_reajuste()
                count += 1

        return count

    def criar_regua_cobranca(self):
        """
        N-03: régua de cobrança padrão.

        Sem regras ativas a tela "Régua de Notificação" fica vazia e o sistema
        recorre aos padrões de settings.py. Esta régua cobre o ciclo típico:
        lembretes antes do vencimento e cobranças escalonadas na inadimplência,
        variando o canal conforme o atraso avança.
        """
        from notificacoes.models import (RegraNotificacao, TipoGatilho,
                                         TipoNotificacao, TemplateNotificacao)

        # (nome, gatilho, dias, canal)
        REGUA = [
            ('Lembrete 5 dias antes',   TipoGatilho.ANTES_VENCIMENTO, 5,  TipoNotificacao.EMAIL),
            ('Lembrete 1 dia antes',    TipoGatilho.ANTES_VENCIMENTO, 1,  TipoNotificacao.WHATSAPP),
            ('Vencimento hoje',         TipoGatilho.APOS_VENCIMENTO,  0,  TipoNotificacao.EMAIL),
            ('Cobrança 3 dias após',    TipoGatilho.APOS_VENCIMENTO,  3,  TipoNotificacao.WHATSAPP),
            ('Cobrança 7 dias após',    TipoGatilho.APOS_VENCIMENTO,  7,  TipoNotificacao.EMAIL),
            ('Cobrança 15 dias após',   TipoGatilho.APOS_VENCIMENTO,  15, TipoNotificacao.SMS),
            ('Cobrança 30 dias após',   TipoGatilho.APOS_VENCIMENTO,  30, TipoNotificacao.EMAIL),
        ]

        # Reaproveita um template do mesmo canal, quando existir (o campo do
        # TemplateNotificacao chama-se `tipo`, com os mesmos valores de canal)
        templates = {}
        for t in TemplateNotificacao.objects.filter(ativo=True):
            templates.setdefault(t.tipo, t)

        criadas = 0
        for nome, gatilho, dias, canal in REGUA:
            _, created = RegraNotificacao.objects.get_or_create(
                tipo_gatilho=gatilho, dias_offset=dias, tipo_notificacao=canal,
                defaults={'nome': nome, 'ativo': True,
                          'template': templates.get(canal)},
            )
            criadas += 1 if created else 0
        return criadas

    def criar_templates_notificacao(self):
        """
        Garante que os templates padrão de notificação existam no banco.
        Usa o modelo unificado Email + SMS + WhatsApp por tipo de evento.
        Retorna o número de templates criados.
        """
        try:
            from notificacoes.boleto_notificacao import criar_templates_padrao
            criados = criar_templates_padrao()
            return criados
        except Exception as e:
            self.stdout.write(self.style.WARNING(f'   ⚠ Erro ao criar templates: {e}'))
            return 0

    def gerar_remessas_cnab(self):
        """
        Gera arquivos de remessa CNAB para os boletos simulados.
        Agrupa por conta bancária e chama CNABService.gerar_remessa()
        agrupando por layout_cnab configurado em cada ContaBancaria.
        Retorna o número de remessas geradas.
        """
        from financeiro.models import Parcela, StatusBoleto
        from financeiro.services.cnab_service import CNABService

        service = CNABService()
        count = 0

        # Coletar IDs de boletos GERADO não pagos ainda sem remessa.
        # Contas Boleto-API (Sicoob/C6) não usam CNAB — conciliação é por webhook.
        parcela_ids = list(
            Parcela.objects.filter(
                status_boleto=StatusBoleto.GERADO,
                pago=False,
                nosso_numero__gt='',
                conta_bancaria__provider='pycobranca',
            ).exclude(
                itens_remessa__isnull=False
            ).values_list('pk', flat=True)
        )

        if not parcela_ids:
            self.stdout.write('   Nenhum boleto disponível para remessa — pulando.')
            return 0

        try:
            # Agrupar por layout configurado na conta para não misturar CNAB_240 e CNAB_400
            from financeiro.models import Parcela as _Parcela
            from collections import defaultdict
            grupos_layout = defaultdict(list)
            for p in _Parcela.objects.select_related('conta_bancaria').filter(pk__in=parcela_ids):
                layout = getattr(p.conta_bancaria, 'layout_cnab', 'CNAB_400') or 'CNAB_400'
                grupos_layout[layout].append(p.pk)

            for layout, ids in grupos_layout.items():
                resultado = service.gerar_remessas_por_escopo(
                    parcela_ids=ids,
                    layout=layout,
                )
                for r in resultado.get('remessas_geradas', []):
                    count += 1
                    self.stdout.write(
                        f"   → Remessa #{r.get('numero_remessa')} "
                        f"[{layout}] ({r.get('quantidade_boletos', 0)} boletos)"
                    )
                for e in resultado.get('erros', []):
                    self.stdout.write(self.style.WARNING(f'   ⚠ {e}'))
        except Exception as exc:
            self.stdout.write(self.style.WARNING(f'   ⚠ Erro ao gerar remessa: {exc}'))

        return count

    def simular_historico_conciliacao(self, contas_bancarias):
        """
        Cria ArquivoRetorno + ItemRetorno simulados para demonstrar o
        dashboard de Conciliação Bancária com dados realistas.

        - 1 ArquivoRetorno CNAB400 por conta bancária que tiver boletos GERADO
        - ItemRetorno com tipo_ocorrencia LIQUIDACAO para 50% dos boletos com nosso_numero
        - HistoricoPagamento.origem_pagamento atualizado para 'CNAB' nos pagamentos vinculados
        """
        from financeiro.models import (
            ArquivoRetorno, ItemRetorno, Parcela, HistoricoPagamento, StatusBoleto,
        )
        from django.utils import timezone as tz

        hoje = tz.now()
        retornos_criados = 0
        itens_criados = 0

        for conta in contas_bancarias:
            # Boleto-API (Sicoob/C6): conciliação via webhook push, não CNAB retorno
            if getattr(conta, 'provider', 'pycobranca') != 'pycobranca':
                continue

            # Boletos GERADO com nosso_numero para simular retorno bancário CNAB
            boletos = list(
                Parcela.objects.filter(
                    conta_bancaria=conta,
                    status_boleto=StatusBoleto.GERADO,
                    pago=False,
                    nosso_numero__gt='',
                ).order_by('data_vencimento')[:10]
            )
            if not boletos:
                continue

            from financeiro.models import StatusArquivoRetorno
            # Criar ArquivoRetorno simulado
            arquivo = ArquivoRetorno.objects.create(
                conta_bancaria=conta,
                nome_arquivo=f'RET_{conta.banco}_{hoje.strftime("%Y%m%d")}.RET',
                data_upload=hoje,
                status=StatusArquivoRetorno.PROCESSADO,
                total_registros=len(boletos),
                registros_processados=0,
                registros_erro=0,
                valor_total_pago=0,
                data_processamento=hoje,
            )
            retornos_criados += 1

            valor_total = 0
            processados = 0

            # Metade dos boletos: LIQUIDACAO (pago pelo banco)
            for parcela in boletos[:len(boletos) // 2]:
                data_ocorrencia = parcela.data_vencimento + timedelta(days=random.randint(0, 5))
                if data_ocorrencia > hoje.date():
                    data_ocorrencia = hoje.date()

                valor_pago = float(parcela.valor_atual)

                # CNAB retorna o nosso_numero formatado (completo, como impresso no boleto)
                nn_cnab = parcela.nosso_numero_formatado or parcela.nosso_numero
                item = ItemRetorno.objects.create(
                    arquivo_retorno=arquivo,
                    nosso_numero=nn_cnab,
                    parcela=parcela,
                    codigo_ocorrencia='06',
                    descricao_ocorrencia='Liquidação normal',
                    tipo_ocorrencia='LIQUIDACAO',
                    valor_titulo=valor_pago,
                    valor_pago=valor_pago,
                    data_ocorrencia=hoje.replace(
                        year=data_ocorrencia.year,
                        month=data_ocorrencia.month,
                        day=data_ocorrencia.day,
                    ),
                    data_credito=hoje.replace(
                        year=data_ocorrencia.year,
                        month=data_ocorrencia.month,
                        day=data_ocorrencia.day,
                    ),
                    processado=True,
                )
                itens_criados += 1

                # Registrar pagamento via CNAB
                parcela.registrar_pagamento_boleto(
                    valor_pago=Decimal(str(valor_pago)),
                    data_pagamento=data_ocorrencia,
                    banco_pagador=conta.banco,
                    validar_minimo=False,
                )

                # Vincular ItemRetorno ao HistoricoPagamento criado
                hist = HistoricoPagamento.objects.filter(parcela=parcela).order_by('-id').first()
                if hist:
                    hist.origem_pagamento = 'CNAB'
                    hist.item_retorno = item
                    hist.save(update_fields=['origem_pagamento', 'item_retorno'])

                valor_total += valor_pago
                processados += 1

            # Demais boletos: OUTROS (entrada de registro, sem baixa)
            for parcela in boletos[len(boletos) // 2:]:
                ItemRetorno.objects.create(
                    arquivo_retorno=arquivo,
                    nosso_numero=parcela.nosso_numero_formatado or parcela.nosso_numero,
                    parcela=parcela,
                    codigo_ocorrencia='02',
                    descricao_ocorrencia='Entrada confirmada',
                    tipo_ocorrencia='OUTROS',
                    valor_titulo=float(parcela.valor_atual),
                    valor_pago=None,
                    data_ocorrencia=hoje,
                    processado=True,
                )
                itens_criados += 1

            # Atualizar totais no arquivo
            arquivo.registros_processados = processados
            arquivo.valor_total_pago = Decimal(str(valor_total))
            arquivo.save(update_fields=['registros_processados', 'valor_total_pago'])

        if retornos_criados:
            self.stdout.write(
                f'   → {retornos_criados} arquivos de retorno CNAB · {itens_criados} itens criados'
            )
        return retornos_criados

    # ── PASSO 3: REMESSA / RETORNO / LOGOS ──────────────────────────────────

    def simular_remessa_teste(self):
        """
        Cria ArquivoRemessa + ItemRemessa simulados, agrupando por
        conta_bancaria / mês de vencimento. Marca todos os boletos
        incluídos como REGISTRADO.
        Retorna o número de arquivos de remessa criados.
        """
        from collections import defaultdict
        from django.core.files.base import ContentFile
        from financeiro.models import (
            Parcela, StatusBoleto, ArquivoRemessa, ItemRemessa, StatusArquivoRemessa,
        )
        from django.utils import timezone as tz

        # Contas Boleto-API não usam CNAB remessa — conciliação é por webhook push
        parcelas_qs = Parcela.objects.filter(
            status_boleto=StatusBoleto.GERADO,
            pago=False,
            nosso_numero__gt='',
            conta_bancaria__provider='pycobranca',
        ).exclude(
            itens_remessa__isnull=False
        ).select_related('conta_bancaria').order_by('data_vencimento')

        if not parcelas_qs.exists():
            self.stdout.write('   Nenhum boleto GERADO disponível para remessa.')
            return 0

        # Agrupar por (conta_bancaria, ano, mês)
        grupos = defaultdict(list)
        for p in parcelas_qs:
            chave = (p.conta_bancaria_id, p.data_vencimento.year, p.data_vencimento.month)
            grupos[chave].append(p)

        remessas_criadas = 0
        hoje = tz.now()

        for (conta_id, ano, mes), parcelas in grupos.items():
            conta = parcelas[0].conta_bancaria
            layout = getattr(conta, 'layout_cnab', 'CNAB_400') or 'CNAB_400'

            # Número sequencial da remessa
            num_remessa = (conta.numero_remessa_cnab_atual or 0) + 1
            # Evitar duplicidade
            while ArquivoRemessa.objects.filter(conta_bancaria=conta, numero_remessa=num_remessa).exists():
                num_remessa += 1
            conta.numero_remessa_cnab_atual = num_remessa
            conta.save(update_fields=['numero_remessa_cnab_atual'])

            nome_arquivo = f'REM{conta.banco}{ano:04d}{mes:02d}{num_remessa:04d}.REM'
            valor_total = sum(p.valor_atual for p in parcelas)
            # Conteúdo mínimo (simulação — sem chamada à API BRCobrança)
            conteudo = (
                f'REMESSA SIMULADA | {conta.banco} | {layout} | '
                f'{ano:04d}-{mes:02d} | {len(parcelas)} boletos\n'
            ).encode()

            arquivo_remessa = ArquivoRemessa.objects.create(
                conta_bancaria=conta,
                numero_remessa=num_remessa,
                layout=layout,
                nome_arquivo=nome_arquivo,
                status=StatusArquivoRemessa.ENVIADO,
                quantidade_boletos=len(parcelas),
                valor_total=valor_total,
                data_envio=hoje,
                observacoes='Simulado pelo setup de teste',
            )
            arquivo_remessa.arquivo.save(nome_arquivo, ContentFile(conteudo), save=True)

            # ItemRemessa + status REGISTRADO
            itens = [
                ItemRemessa(
                    arquivo_remessa=arquivo_remessa,
                    parcela=p,
                    nosso_numero=p.nosso_numero_formatado or p.nosso_numero,
                    valor=p.valor_atual,
                    data_vencimento=p.data_vencimento,
                )
                for p in parcelas
            ]
            ItemRemessa.objects.bulk_create(itens)

            Parcela.objects.filter(pk__in=[p.pk for p in parcelas]).update(
                status_boleto=StatusBoleto.REGISTRADO
            )
            remessas_criadas += 1
            self.stdout.write(
                f'   → Remessa #{num_remessa} {conta.banco} {ano}/{mes:02d} '
                f'— {len(parcelas)} boletos (R$ {valor_total:,.2f})'
            )

        return remessas_criadas

    def simular_retorno_teste(self, pct_pago=0.70):
        """
        Cria ArquivoRetorno + ItemRetorno simulados a partir de boletos REGISTRADO.
        pct_pago (70%) recebem LIQUIDACAO e são marcados como PAGO.
        Restante (30%) recebem ENTRADA_CONFIRMADA e permanecem REGISTRADO.
        Retorna o total de parcelas pagas.
        """
        from django.core.files.base import ContentFile
        from financeiro.models import (
            Parcela, StatusBoleto, ArquivoRetorno, ItemRetorno,
            StatusArquivoRetorno, HistoricoPagamento,
        )
        from django.utils import timezone as tz
        from core.models import ContaBancaria

        hoje = tz.now()
        total_pago = 0

        # Agrupar REGISTRADO por conta_bancaria — apenas fluxo CNAB/BRCobrança:
        # cobrança registrada (Sicoob/C6 via Boleto-API) concilia por webhook
        # fake (simular_ciclo_cobranca_api), nunca por retorno CNAB.
        parcelas_por_conta = {}
        for p in Parcela.objects.filter(
            status_boleto=StatusBoleto.REGISTRADO,
            pago=False,
            nosso_numero__gt='',
            conta_bancaria__provider='pycobranca',
        ).select_related('conta_bancaria').order_by('conta_bancaria', 'data_vencimento'):
            parcelas_por_conta.setdefault(p.conta_bancaria_id, []).append(p)

        if not parcelas_por_conta:
            self.stdout.write('   Nenhum boleto REGISTRADO disponível para retorno.')
            return 0

        for conta_id, parcelas in parcelas_por_conta.items():
            conta = parcelas[0].conta_bancaria
            layout = getattr(conta, 'layout_cnab', 'CNAB_400') or 'CNAB_400'
            nome_arquivo = f'RET{conta.banco}{hoje.strftime("%Y%m%d")}.RET'
            conteudo = f'RETORNO SIMULADO | {conta.banco} | {layout} | {len(parcelas)} registros\n'.encode()

            arquivo_ret = ArquivoRetorno.objects.create(
                conta_bancaria=conta,
                nome_arquivo=nome_arquivo,
                layout=layout,
                status=StatusArquivoRetorno.PROCESSADO,
                total_registros=len(parcelas),
                registros_processados=len(parcelas),
                registros_erro=0,
                valor_total_pago=Decimal('0.00'),
                data_processamento=hoje,
            )
            arquivo_ret.arquivo.save(nome_arquivo, ContentFile(conteudo), save=True)

            n_pago = max(1, int(len(parcelas) * pct_pago))
            valor_total_lote = Decimal('0.00')

            for i, parcela in enumerate(parcelas):
                pagar = (i < n_pago)
                nn_cnab = parcela.nosso_numero_formatado or parcela.nosso_numero
                data_ocorrencia = parcela.data_vencimento + timedelta(days=random.randint(0, 7))
                if data_ocorrencia > hoje.date():
                    data_ocorrencia = hoje.date()

                if pagar:
                    valor_pago = float(parcela.valor_atual)
                    ItemRetorno.objects.create(
                        arquivo_retorno=arquivo_ret,
                        nosso_numero=nn_cnab,
                        parcela=parcela,
                        codigo_ocorrencia='06',
                        descricao_ocorrencia='Liquidação normal',
                        tipo_ocorrencia='LIQUIDACAO',
                        valor_titulo=valor_pago,
                        valor_pago=valor_pago,
                        data_ocorrencia=hoje.replace(
                            year=data_ocorrencia.year,
                            month=data_ocorrencia.month,
                            day=data_ocorrencia.day,
                        ),
                        data_credito=hoje.replace(
                            year=data_ocorrencia.year,
                            month=data_ocorrencia.month,
                            day=data_ocorrencia.day,
                        ),
                        processado=True,
                    )
                    parcela.registrar_pagamento_boleto(
                        valor_pago=Decimal(str(valor_pago)),
                        data_pagamento=data_ocorrencia,
                        banco_pagador=conta.banco,
                        validar_minimo=False,
                    )
                    hist = HistoricoPagamento.objects.filter(parcela=parcela).order_by('-id').first()
                    if hist:
                        hist.origem_pagamento = 'CNAB'
                        hist.save(update_fields=['origem_pagamento'])
                    valor_total_lote += Decimal(str(valor_pago))
                    total_pago += 1
                else:
                    ItemRetorno.objects.create(
                        arquivo_retorno=arquivo_ret,
                        nosso_numero=nn_cnab,
                        parcela=parcela,
                        codigo_ocorrencia='02',
                        descricao_ocorrencia='Entrada confirmada',
                        tipo_ocorrencia='OUTROS',
                        valor_titulo=float(parcela.valor_atual),
                        valor_pago=None,
                        data_ocorrencia=hoje,
                        processado=True,
                    )

            arquivo_ret.valor_total_pago = valor_total_lote
            arquivo_ret.save(update_fields=['valor_total_pago'])
            self.stdout.write(
                f'   → Retorno {conta.banco}: {n_pago}/{len(parcelas)} pago(s) '
                f'(R$ {valor_total_lote:,.2f})'
            )

        return total_pago

    def gerar_logos_imobiliarias(self):
        """
        Gera logos PNG coloridas para imobiliárias sem logo usando Pillow.
        Background = cor_marca da imobiliária (ou azul padrão).
        Texto branco com as iniciais da empresa.
        Retorna o número de logos criadas.
        """
        from PIL import Image, ImageDraw
        import io
        from django.core.files.base import ContentFile

        imobiliarias = Imobiliaria.objects.filter(ativo=True)
        criados = 0

        for imob in imobiliarias:
            if imob.logo:
                self.stdout.write(f'   → {imob.nome}: já tem logo, pulando.')
                continue

            # Cor do fundo
            cor_hex = (imob.cor_marca or '1A4E8C').strip().lstrip('#')
            if len(cor_hex) < 6:
                cor_hex = '1A4E8C'
            try:
                r, g, b = int(cor_hex[0:2], 16), int(cor_hex[2:4], 16), int(cor_hex[4:6], 16)
            except ValueError:
                r, g, b = 26, 78, 140

            # Iniciais: até 3 palavras relevantes
            palavras = [w for w in imob.nome.split() if len(w) > 2 and w.lower() not in
                        ('imobiliaria', 'imóveis', 'negócios', 'ltda', 'me', 'sa', 'eireli')]
            iniciais = ''.join(p[0].upper() for p in palavras[:3]) or imob.nome[:3].upper()

            # Logo 480×160 com fundo TRANSPARENTE (PNG), como uma marca real:
            # símbolo (telhado sobre monograma) + nome + linha de contato.
            larg, alt = 480, 160
            img = Image.new('RGBA', (larg, alt), (255, 255, 255, 0))
            draw = ImageDraw.Draw(img)

            claro = (min(255, r + 55), min(255, g + 55), min(255, b + 55))
            escuro = (max(0, r - 45), max(0, g - 45), max(0, b - 45))

            try:
                from PIL import ImageFont
                _bold = '/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf'
                _reg = '/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf'
                font_mono = ImageFont.truetype(_bold, 44)
                font_nome = ImageFont.truetype(_bold, 34)
                font_sub = ImageFont.truetype(_reg, 17)
            except Exception:
                font_mono = font_nome = font_sub = None

            # ── Símbolo: casa estilizada (telhado + corpo arredondado) ──
            sx, sy, s_lado = 22, 32, 96
            draw.rounded_rectangle([sx, sy + 30, sx + s_lado, sy + s_lado],
                                   radius=12, fill=(r, g, b))
            draw.polygon([(sx - 8, sy + 36), (sx + s_lado / 2, sy - 6),
                          (sx + s_lado + 8, sy + 36)], fill=claro)
            # "porta" vazada dá leitura de imóvel mesmo em tamanho pequeno
            draw.rounded_rectangle([sx + 38, sy + 62, sx + 58, sy + s_lado],
                                   radius=4, fill=(255, 255, 255, 235))
            # monograma sobre o telhado
            bbox = draw.textbbox((0, 0), iniciais[:2], font=font_mono)
            draw.text((sx + s_lado / 2 - (bbox[2] - bbox[0]) / 2, sy + 4),
                      iniciais[:2], fill='white', font=font_mono)

            # ── Nome da imobiliária: reduz a fonte até caber na largura útil ──
            tx = sx + s_lado + 26
            disponivel_px = larg - tx - 24
            nome_curto = imob.nome.replace('Imobiliária ', '').strip() or imob.nome

            def _cabe(txt, fonte):
                bb = draw.textbbox((0, 0), txt, font=fonte)
                return (bb[2] - bb[0]) <= disponivel_px

            try:
                from PIL import ImageFont
                for tamanho in (34, 30, 26, 23, 20):
                    _f = ImageFont.truetype(_bold, tamanho)
                    if _cabe(nome_curto, _f):
                        font_nome = _f
                        break
                else:
                    font_nome = ImageFont.truetype(_bold, 20)
            except Exception:
                pass
            draw.text((tx, 46), nome_curto, fill=(r, g, b), font=font_nome)

            # Linha de apoio + contato (truncado com reticências se não couber)
            draw.rectangle([tx, 92, larg - 24, 95], fill=claro)
            rodape = (imob.rodape_contato or imob.telefone or 'Imóveis e Loteamentos')
            if font_sub is not None:
                while rodape and not _cabe(rodape, font_sub):
                    rodape = rodape[:-1]
                if rodape != (imob.rodape_contato or imob.telefone or 'Imóveis e Loteamentos'):
                    rodape = rodape[:-1] + '…'
            draw.text((tx, 102), rodape, fill=escuro, font=font_sub)

            # Salvar
            buf = io.BytesIO()
            img.save(buf, format='PNG', optimize=True)
            buf.seek(0)
            nome_arquivo = f'logo_{re.sub(r"[^a-z0-9]", "_", imob.nome.lower())[:40]}.png'
            imob.logo.save(nome_arquivo, ContentFile(buf.read()), save=True)
            criados += 1
            self.stdout.write(f'   → Logo gerada: {imob.nome} ({iniciais})')

        return criados

    # ── ÍNDICES REAIS ────────────────────────────────────────────────────────

    def popular_indices_reais(self):
        """
        Insere/atualiza IndiceReajuste com dados reais das planilhas:
        - IPCA (IBGE): MAR/2021 → NOV/2025
        - IGPM (FGV/IBRE): JUN/2020 → FEV/2025
        Usa número-índice para calcular variação mensal exata.
        """
        # (year, month, numero_indice)
        _IPCA = [
            (2021,  3, '5674.7200'), (2021,  4, '5692.3100'), (2021,  5, '5739.5600'),
            (2021,  6, '5769.9800'), (2021,  7, '5825.3700'), (2021,  8, '5876.0500'),
            (2021,  9, '5944.2100'), (2021, 10, '6018.5100'), (2021, 11, '6075.6900'),
            (2021, 12, '6120.0400'), (2022,  1, '6153.0900'), (2022,  2, '6215.2400'),
            (2022,  3, '6315.9300'), (2022,  4, '6382.8800'), (2022,  5, '6412.8800'),
            (2022,  6, '6455.8500'), (2022,  7, '6411.9500'), (2022,  8, '6388.8700'),
            (2022,  9, '6370.3400'), (2022, 10, '6407.9300'), (2022, 11, '6434.2000'),
            (2022, 12, '6474.0900'), (2023,  1, '6508.4000'), (2023,  2, '6563.0700'),
            (2023,  3, '6609.6700'), (2023,  4, '6649.9900'), (2023,  5, '6665.2800'),
            (2023,  6, '6659.9500'), (2023,  7, '6667.9400'), (2023,  8, '6683.2800'),
            (2023,  9, '6700.6600'), (2023, 10, '6716.7400'), (2023, 11, '6735.5500'),
            (2023, 12, '6773.2700'), (2024,  1, '6801.7200'), (2024,  2, '6858.1700'),
            (2024,  3, '6869.1400'), (2024,  4, '6895.2400'), (2024,  5, '6926.9600'),
            (2024,  6, '6941.5100'), (2024,  7, '6967.8900'), (2024,  8, '6966.5000'),
            (2024,  9, '6997.1500'), (2024, 10, '7036.3300'), (2024, 11, '7063.7700'),
            (2024, 12, '7100.5000'), (2025,  1, '7111.8600'), (2025,  2, '7205.0300'),
            (2025,  3, '7245.3800'), (2025,  4, '7276.5300'), (2025,  5, '7295.4500'),
            (2025,  6, '7312.9600'), (2025,  7, '7331.9700'), (2025,  8, '7323.9100'),
            (2025,  9, '7359.0600'), (2025, 10, '7365.6900'), (2025, 11, '7378.9400'),
        ]
        _IGPM = [
            (2020,  6, '792.4290'),  (2020,  7, '810.0830'),  (2020,  8, '832.3130'),
            (2020,  9, '868.4420'),  (2020, 10, '896.5050'),  (2020, 11, '925.8870'),
            (2020, 12, '934.7580'),  (2021,  1, '958.8440'),  (2021,  2, '983.0630'),
            (2021,  3, '1011.9480'), (2021,  4, '1027.2110'), (2021,  5, '1069.2890'),
            (2021,  6, '1075.7330'), (2021,  7, '1084.0950'), (2021,  8, '1091.2900'),
            (2021,  9, '1084.3120'), (2021, 10, '1091.2830'), (2021, 11, '1091.4830'),
            (2021, 12, '1100.9880'), (2022,  1, '1120.9990'), (2022,  2, '1141.5460'),
            (2022,  3, '1161.4180'), (2022,  4, '1177.8090'), (2022,  5, '1183.9530'),
            (2022,  6, '1190.8820'), (2022,  7, '1193.3370'), (2022,  8, '1185.0040'),
            (2022,  9, '1173.7930'), (2022, 10, '1162.3910'), (2022, 11, '1155.8290'),
            (2022, 12, '1161.0060'), (2023,  1, '1163.4650'), (2023,  2, '1162.7610'),
            (2023,  3, '1163.3590'), (2023,  4, '1152.3070'), (2023,  5, '1131.0580'),
            (2023,  6, '1109.2300'), (2023,  7, '1101.2040'), (2023,  8, '1099.7100'),
            (2023,  9, '1103.7400'), (2023, 10, '1109.2360'), (2023, 11, '1115.8150'),
            (2023, 12, '1124.0720'), (2024,  1, '1124.8790'), (2024,  2, '1119.0610'),
            (2024,  3, '1113.8370'), (2024,  4, '1117.2800'), (2024,  5, '1127.2330'),
            (2024,  6, '1136.4090'), (2024,  7, '1143.3130'), (2024,  8, '1146.5750'),
            (2024,  9, '1153.7180'), (2024, 10, '1171.2720'), (2024, 11, '1186.4620'),
            (2024, 12, '1197.6150'), (2025,  1, '1200.8480'), (2025,  2, '1213.5770'),
        ]

        count = 0
        for tipo, serie, fonte in [('IPCA', _IPCA, 'IBGE'), ('IGPM', _IGPM, 'FGV/IBRE')]:
            prev_ni = None
            for year, month, ni_str in serie:
                ni = Decimal(ni_str)
                if prev_ni is not None:
                    valor = ((ni / prev_ni) - 1) * 100
                    valor = valor.quantize(Decimal('0.0001'))
                else:
                    valor = Decimal('0.0000')
                prev_ni = ni

                IndiceReajuste.objects.update_or_create(
                    tipo_indice=tipo,
                    ano=year,
                    mes=month,
                    defaults={
                        'valor': valor,
                        'numero_indice': ni,
                        'valor_acumulado_12m': None,
                        'fonte': f'{fonte} (planilha real)',
                        'data_importacao': timezone.now(),
                    }
                )
                count += 1
        return count

    # ── CONTRATOS REAIS ──────────────────────────────────────────────────────

    def criar_contratos_reais(self, imobiliarias):
        """
        Cria 2 contratos baseados em planilhas reais:
          1. UANDA SILVA CARVALHO — IPCA + 0,85% a.m., lote 16 Qd D (24/03/2021)
          2. HENRY MAGNO DE OLIVEIRA SILVA — IGPM + juros escalantes, lote 13 Qd C (22/07/2020)
        Aplica reajustes reais ciclo a ciclo e registra pagamentos históricos.
        """
        hoje = timezone.now().date()
        imob = imobiliarias[0]
        contratos_criados = []

        # ── helper: marcar N parcelas como pagas sequencialmente ────────────
        def _pagar(parcelas_qs, ate_numero):
            """Registra pagamento para parcelas 1..ate_numero (não pagas, vencidas)."""
            for p in parcelas_qs.filter(numero_parcela__lte=ate_numero, pago=False).order_by('numero_parcela'):
                if p.data_vencimento > hoje:
                    break
                data_pag = min(p.data_vencimento + timedelta(days=random.randint(0, 3)), hoje)
                p.registrar_pagamento(
                    valor_pago=p.valor_atual,
                    data_pagamento=data_pag,
                    observacoes='Pagamento real — planilha de controle',
                    validar_minimo=False,
                )

        # ── helper: aplicar reajuste com percentual fixo ─────────────────────
        def _reajuste(contrato, ciclo, data_r, p_ini, p_fim, bruto, final, ref_ini, ref_fim):
            if Reajuste.objects.filter(contrato=contrato, ciclo=ciclo).exists():
                return
            r = Reajuste(
                contrato=contrato,
                ciclo=ciclo,
                data_reajuste=data_r,
                indice_tipo=contrato.tipo_correcao,
                percentual=Decimal(str(final)),
                percentual_bruto=Decimal(str(bruto)),
                parcela_inicial=p_ini,
                parcela_final=p_fim,
                periodo_referencia_inicio=ref_ini,
                periodo_referencia_fim=ref_fim,
                aplicado_manual=True,
                aplicado=False,
            )
            r.save()
            r.aplicar_reajuste()

        # ══════════════════════════════════════════════════════════════════════
        # CONTRATO 1 — UANDA SILVA CARVALHO (IPCA + 0,85% a.m.)
        # ══════════════════════════════════════════════════════════════════════
        comprador_u, _ = Comprador.objects.get_or_create(
            cpf='066.128.216-39',
            defaults=dict(
                tipo_pessoa='PF',
                nome='UANDA SILVA CARVALHO',
                rg='2345678',
                data_nascimento=date(1985, 6, 15),
                estado_civil='CASADO',
                profissao='Professora',
                cep='35700-000',
                logradouro='Rua das Acácias',
                numero='215',
                bairro='Várzea',
                cidade='Sete Lagoas',
                estado='MG',
                telefone='(31) 3773-9001',
                celular='(31) 99901-0001',
                email='uanda.silva.carvalho@email.com.br',
                notificar_email=True,
                notificar_whatsapp=True,
                ativo=True,
            )
        )

        imovel_u, _ = Imovel.objects.get_or_create(
            imobiliaria=imob,
            identificacao='Lote 16, Quadra D',
            loteamento='Res. Parque das Nogueiras',
            defaults=dict(
                tipo=TipoImovel.LOTE,
                area=Decimal('300.00'),
                cep='35700-004',
                latitude=gerar_coordenadas('Sete Lagoas', random)[0],
                longitude=gerar_coordenadas('Sete Lagoas', random)[1],
                logradouro='Rua Parque das Nogueiras',
                numero='16',
                bairro='Parque das Nogueiras',
                cidade='Sete Lagoas',
                estado='MG',
                matricula='45016',
                inscricao_municipal='10016',
                disponivel=False,
                ativo=True,
            )
        )

        if not Contrato.objects.filter(numero_contrato='CTR-L16-QD-2021').exists():
            ctr_u = Contrato.objects.create(
                imobiliaria=imob,
                imovel=imovel_u,
                comprador=comprador_u,
                numero_contrato='CTR-L16-QD-2021',
                data_contrato=date(2021, 3, 24),
                data_primeiro_vencimento=date(2021, 4, 10),
                valor_total=Decimal('235695.82'),
                valor_entrada=Decimal('23569.58'),
                numero_parcelas=120,
                dia_vencimento=10,
                tipo_correcao=TipoCorrecao.IPCA,
                tipo_amortizacao=TipoAmortizacao.PRICE,
                prazo_reajuste_meses=12,
                intermediarias_reduzem_pmt=True,
                intermediarias_reajustadas=False,
                percentual_juros_mora=Decimal('1.00'),
                percentual_multa=Decimal('2.00'),
                percentual_fruicao=Decimal('0.5000'),
                percentual_multa_rescisao_penal=Decimal('10.0000'),
                percentual_multa_rescisao_adm=Decimal('12.0000'),
                percentual_cessao=Decimal('3.0000'),
                status=StatusContrato.ATIVO,
                observacoes=(
                    'Contrato real — Lote 16 Qd D, Res. Parque das Nogueiras | '
                    'IPCA + 0,85% a.m. | Entrada R$23.569,58 + 120×mensal + 10×anual'
                ),
            )

            # 10 parcelas anuais de R$5.000 (saldo remanescente — cláusula 2.2.2)
            for seq in range(1, 11):
                PrestacaoIntermediaria.objects.create(
                    contrato=ctr_u,
                    numero_sequencial=seq,
                    mes_vencimento=min(12 * seq + 1, 120),
                    valor=Decimal('5000.00'),
                    observacoes=f'Saldo remanescente anual parcela {seq}/10 — cláusula 2.2.2',
                )

            # Base PMT = saldo excluindo anuais: 235.695,82 - 23.569,58 - 50.000 = 162.126,24
            ctr_u.recalcular_amortizacao(base_pv=Decimal('162126.24'))

            # Ciclo 1 (1-12): pagar → 1.351,05/parc
            _pagar(ctr_u.parcelas, 12)

            # Ciclo 2 (ABR/22-MAR/23): IPCA 11,30% + juros comp 10,69% = +23,20%
            _reajuste(ctr_u, 2, date(2022, 4, 1), 13, 24,
                      bruto=11.2994, final=23.1980,
                      ref_ini=date(2021, 3, 24), ref_fim=date(2022, 3, 23))
            _pagar(ctr_u.parcelas, 24)

            # Ciclo 3 (ABR/23-MAR/24): IPCA 4,65% + juros comp 10,69% = +15,84%
            _reajuste(ctr_u, 3, date(2023, 4, 1), 25, 36,
                      bruto=4.6508, final=15.8386,
                      ref_ini=date(2022, 3, 24), ref_fim=date(2023, 3, 23))
            _pagar(ctr_u.parcelas, 28)   # pagou até JUL/2023 (parc 28)

            # Ciclo 4 (ABR/24-MAR/25): IPCA 3,93% + juros comp 10,69% = +15,04%
            _reajuste(ctr_u, 4, date(2024, 4, 1), 37, 48,
                      bruto=3.9256, final=15.0359,
                      ref_ini=date(2023, 3, 24), ref_fim=date(2024, 3, 23))

            # Ciclo 5 (ABR/25-MAR/26): IPCA 5,48% + juros comp 10,69% = +16,75%
            _reajuste(ctr_u, 5, date(2025, 4, 1), 49, 60,
                      bruto=5.4773, final=16.7534,
                      ref_ini=date(2024, 3, 24), ref_fim=date(2025, 3, 23))
            # Ciclo 6 pendente (APR/2026 = mês do aniversário) — deixa sem aplicar

            self.stdout.write('   ✓ Uanda Silva Carvalho — CTR-L16-QD-2021 criado')
            contratos_criados.append(ctr_u)
        else:
            self.stdout.write('   → CTR-L16-QD-2021 já existe, reutilizando.')
            contratos_criados.append(
                Contrato.objects.get(numero_contrato='CTR-L16-QD-2021')
            )

        # ══════════════════════════════════════════════════════════════════════
        # CONTRATO 2 — HENRY MAGNO DE OLIVEIRA SILVA (IGPM + juros escalantes)
        # ══════════════════════════════════════════════════════════════════════
        comprador_h, _ = Comprador.objects.get_or_create(
            cpf='074.927.647-90',
            defaults=dict(
                tipo_pessoa='PF',
                nome='HENRY MAGNO DE OLIVEIRA SILVA',
                rg='3456789',
                data_nascimento=date(1978, 11, 3),
                estado_civil='CASADO',
                profissao='Engenheiro Civil',
                cep='35700-000',
                logradouro='Av. Presidente Vargas',
                numero='880',
                complemento='Apto 302',
                bairro='Centro',
                cidade='Sete Lagoas',
                estado='MG',
                telefone='(31) 3773-9002',
                celular='(31) 99902-0002',
                email='henry.magno.oliveira@email.com.br',
                notificar_email=True,
                notificar_whatsapp=False,
                ativo=True,
            )
        )

        imovel_h, _ = Imovel.objects.get_or_create(
            imobiliaria=imob,
            identificacao='Lote 13, Quadra C',
            loteamento='Res. Parque das Nogueiras',
            defaults=dict(
                tipo=TipoImovel.LOTE,
                area=Decimal('360.00'),
                cep='35700-004',
                latitude=gerar_coordenadas('Sete Lagoas', random)[0],
                longitude=gerar_coordenadas('Sete Lagoas', random)[1],
                logradouro='Rua Parque das Nogueiras',
                numero='13',
                bairro='Parque das Nogueiras',
                cidade='Sete Lagoas',
                estado='MG',
                matricula='45013',
                inscricao_municipal='10013',
                disponivel=False,
                ativo=True,
            )
        )

        if not Contrato.objects.filter(numero_contrato='CTR-L13-QC-2020').exists():
            ctr_h = Contrato.objects.create(
                imobiliaria=imob,
                imovel=imovel_h,
                comprador=comprador_h,
                numero_contrato='CTR-L13-QC-2020',
                data_contrato=date(2020, 7, 22),
                data_primeiro_vencimento=date(2020, 8, 10),
                valor_total=Decimal('186334.81'),
                valor_entrada=Decimal('100000.00'),
                numero_parcelas=120,
                dia_vencimento=10,
                tipo_correcao=TipoCorrecao.IGPM,
                tipo_amortizacao=TipoAmortizacao.PRICE,
                prazo_reajuste_meses=12,
                intermediarias_reduzem_pmt=False,
                intermediarias_reajustadas=False,
                percentual_juros_mora=Decimal('1.00'),
                percentual_multa=Decimal('2.00'),
                percentual_fruicao=Decimal('0.5000'),
                percentual_multa_rescisao_penal=Decimal('10.0000'),
                percentual_multa_rescisao_adm=Decimal('12.0000'),
                percentual_cessao=Decimal('3.0000'),
                status=StatusContrato.ATIVO,
                observacoes=(
                    'Contrato real — Lote 13 Qd C, Res. Parque das Nogueiras | '
                    'IGPM + juros escalantes (0% → 0,85% a.m.) | Entrada R$100.000'
                ),
            )

            # Ciclo 1 (1-12): 0% → PMT = 86.334,81 / 120 = 719,46
            _pagar(ctr_h.parcelas, 12)

            # Ciclo 2 (AGO/21): IGPM JUL/20→JUL/21 = 33,83% + juros 0,6%/m (7,44%) = +43,78%
            _reajuste(ctr_h, 2, date(2021, 8, 1), 13, 24,
                      bruto=33.8252, final=43.7850,
                      ref_ini=date(2020, 7, 1), ref_fim=date(2021, 7, 31))
            _pagar(ctr_h.parcelas, 24)

            # Ciclo 3 (AGO/22): IGPM JUL/21→JUL/22 = 10,08% + juros 0,65%/m (8,08%) = +18,98%
            _reajuste(ctr_h, 3, date(2022, 8, 1), 25, 36,
                      bruto=10.0768, final=18.9765,
                      ref_ini=date(2021, 7, 1), ref_fim=date(2022, 7, 31))
            _pagar(ctr_h.parcelas, 36)

            # Ciclo 4 (AGO/23): IGPM JUL/22→JUL/23 = -7,72% + juros 0,70%/m (8,73%) = +0,34%
            _reajuste(ctr_h, 4, date(2023, 8, 1), 37, 48,
                      bruto=-7.7206, final=0.3364,
                      ref_ini=date(2022, 7, 1), ref_fim=date(2023, 7, 31))
            _pagar(ctr_h.parcelas, 48)

            # Ciclo 5 (AGO/24): IGPM JUL/23→JUL/24 = 3,82% + juros 0,75%/m (9,38%) = +13,56%
            _reajuste(ctr_h, 5, date(2024, 8, 1), 49, 60,
                      bruto=3.8239, final=13.5633,
                      ref_ini=date(2023, 7, 1), ref_fim=date(2024, 7, 31))
            _pagar(ctr_h.parcelas, 60)

            # Ciclo 6 (AGO/25): IGPM JUL/24→JUL/25 ≈ 2,96% + juros 0,80%/m (10,03%) = +13,29%
            _reajuste(ctr_h, 6, date(2025, 8, 1), 61, 72,
                      bruto=2.9580, final=13.2886,
                      ref_ini=date(2024, 7, 1), ref_fim=date(2025, 7, 31))
            # Pagou AGO/25 a JAN/26 (parcelas 61-66)
            _pagar(ctr_h.parcelas, 66)
            # Ciclo 7 pendente (AGO/2026) — deixa sem aplicar

            self.stdout.write('   ✓ Henry Magno de Oliveira Silva — CTR-L13-QC-2020 criado')
            contratos_criados.append(ctr_h)
        else:
            self.stdout.write('   → CTR-L13-QC-2020 já existe, reutilizando.')
            contratos_criados.append(
                Contrato.objects.get(numero_contrato='CTR-L13-QC-2020')
            )

        # ── Portal: acesso para ambos os compradores ─────────────────────────
        for comprador, documento in [
            (comprador_u, '06612821639'),
            (comprador_h, '07492764790'),
        ]:
            username = f'comprador_{documento}'
            if not User.objects.filter(username=username).exists():
                user = User.objects.create_user(
                    username=username,
                    email=comprador.email,
                    password='teste123',
                    first_name=comprador.nome.split()[0],
                    last_name=' '.join(comprador.nome.split()[1:3]),
                )
                AcessoComprador.objects.create(
                    comprador=comprador,
                    usuario=user,
                    email_verificado=True,
                    ativo=True,
                )
                self.stdout.write(f'   ✓ Acesso portal criado: {username} / teste123')

        return contratos_criados
