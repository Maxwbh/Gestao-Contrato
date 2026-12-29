/**
 * Custom JavaScript for Gestão de Contratos
 * Desenvolvedor: Maxwell da Silva Oliveira
 * Email: maxwbh@gmail.com
 */

(function() {
    'use strict';

    // ========================================================================
    // UTILITY FUNCTIONS
    // ========================================================================

    /**
     * Debounce function to limit function calls
     */
    function debounce(func, wait) {
        let timeout;
        return function executedFunction(...args) {
            const later = () => {
                clearTimeout(timeout);
                func(...args);
            };
            clearTimeout(timeout);
            timeout = setTimeout(later, wait);
        };
    }

    /**
     * Show toast notification
     */
    function showToast(message, type = 'info') {
        let toastContainer = document.getElementById('toastContainer');
        if (!toastContainer) {
            toastContainer = document.createElement('div');
            toastContainer.id = 'toastContainer';
            toastContainer.style.cssText = 'position:fixed;top:20px;right:20px;z-index:9999;';
            document.body.appendChild(toastContainer);
        }

        const toast = document.createElement('div');
        toast.className = `alert alert-${type} alert-dismissible fade show`;
        toast.setAttribute('role', 'alert');
        toast.innerHTML = `
            ${message}
            <button type="button" class="btn-close" data-bs-dismiss="alert"></button>
        `;

        toastContainer.appendChild(toast);

        setTimeout(() => {
            toast.classList.remove('show');
            setTimeout(() => toast.remove(), 300);
        }, 5000);
    }

    // ========================================================================
    // INPUT MASKS
    // ========================================================================

    /**
     * Apply CPF mask (999.999.999-99)
     */
    function mascaraCPF(value) {
        return value
            .replace(/\D/g, '')
            .replace(/(\d{3})(\d)/, '$1.$2')
            .replace(/(\d{3})(\d)/, '$1.$2')
            .replace(/(\d{3})(\d{1,2})$/, '$1-$2')
            .slice(0, 14);
    }

    /**
     * Apply CNPJ mask - Suporta formato numérico e alfanumérico (preparado para 2026)
     */
    function mascaraCNPJ(value) {
        // Remove caracteres especiais mas mantém letras e números
        value = value.toUpperCase().replace(/[^A-Z0-9]/g, '');
        value = value.slice(0, 14);

        // Aplica máscara: XX.XXX.XXX/XXXX-XX
        if (value.length > 2) {
            value = value.substring(0, 2) + '.' + value.substring(2);
        }
        if (value.length > 6) {
            value = value.substring(0, 6) + '.' + value.substring(6);
        }
        if (value.length > 10) {
            value = value.substring(0, 10) + '/' + value.substring(10);
        }
        if (value.length > 15) {
            value = value.substring(0, 15) + '-' + value.substring(15);
        }

        return value.slice(0, 20);
    }

    /**
     * Apply phone mask
     */
    function mascaraTelefone(value) {
        value = value.replace(/\D/g, '');
        if (value.length <= 10) {
            return value
                .replace(/(\d{2})(\d)/, '($1) $2')
                .replace(/(\d{4})(\d)/, '$1-$2');
        } else {
            return value
                .replace(/(\d{2})(\d)/, '($1) $2')
                .replace(/(\d{5})(\d)/, '$1-$2')
                .slice(0, 15);
        }
    }

    /**
     * Apply CEP mask (99999-999)
     */
    function mascaraCEP(value) {
        return value
            .replace(/\D/g, '')
            .replace(/(\d{5})(\d)/, '$1-$2')
            .slice(0, 9);
    }

    /**
     * Buscar endereço via ViaCEP
     */
    async function buscarCEP(cep) {
        const cepLimpo = cep.replace(/\D/g, '');

        if (cepLimpo.length !== 8) {
            return { erro: true, mensagem: 'CEP deve ter 8 dígitos' };
        }

        try {
            const response = await fetch(`https://viacep.com.br/ws/${cepLimpo}/json/`, { signal: AbortSignal.timeout(8000) });
            const data = await response.json();

            if (data.erro) {
                return { erro: true, mensagem: 'CEP não encontrado' };
            }

            return {
                erro: false,
                cep: data.cep,
                logradouro: data.logradouro,
                complemento: data.complemento,
                bairro: data.bairro,
                localidade: data.localidade,
                uf: data.uf
            };
        } catch (error) {
            console.error('Erro ao buscar CEP:', error);
            return { erro: true, mensagem: 'Não foi possível consultar o CEP agora. Preencha o endereço ou tente de novo.', rede: true };
        }
    }

    /**
     * Preencher campos de endereço com dados do ViaCEP
     */
    function preencherEndereco(dados) {
        const campos = {
            logradouro: ['logradouro', 'id_logradouro'],
            bairro: ['bairro', 'id_bairro'],
            cidade: ['cidade', 'id_cidade', 'localidade'],
            estado: ['estado', 'id_estado', 'uf']
        };

        Object.keys(campos).forEach(campo => {
            campos[campo].forEach(possibilidade => {
                const elemento = document.querySelector(`[name="${possibilidade}"]`) ||
                                document.getElementById(possibilidade);

                if (elemento) {
                    if (campo === 'cidade') {
                        elemento.value = dados.localidade || '';
                    } else if (campo === 'estado') {
                        elemento.value = dados.uf || '';
                    } else {
                        elemento.value = dados[campo] || '';
                    }
                    elemento.removeAttribute('readonly');
                    elemento.dispatchEvent(new Event('change'));
                }
            });
        });

        // Foca no campo número
        const campoNumero = document.querySelector('[name="numero"]');
        if (campoNumero) {
            setTimeout(() => campoNumero.focus(), 100);
        }
    }

    /**
     * Buscar dados da empresa via BrasilAPI (CNPJ)
     */
    async function buscarCNPJ(cnpj) {
        const cnpjLimpo = cnpj.replace(/\D/g, '');

        if (cnpjLimpo.length !== 14) {
            return { erro: true, mensagem: 'CNPJ deve ter 14 dígitos' };
        }

        try {
            // Usar o endpoint local que faz proxy para BrasilAPI
            const response = await fetch(`/api/cnpj/${cnpjLimpo}/`, { signal: AbortSignal.timeout(8000) });
            const data = await response.json();

            if (!data.sucesso) {
                return { erro: true, mensagem: data.erro || 'CNPJ não encontrado' };
            }

            return {
                erro: false,
                cnpj: data.cnpj,
                razao_social: data.razao_social,
                nome_fantasia: data.nome_fantasia,
                situacao_cadastral: data.situacao_cadastral,
                email: data.email,
                telefone: data.telefone,
                cep: data.cep,
                logradouro: data.logradouro,
                numero: data.numero,
                complemento: data.complemento,
                bairro: data.bairro,
                cidade: data.cidade,
                estado: data.estado
            };
        } catch (error) {
            console.error('Erro ao buscar CNPJ:', error);
            return { erro: true, mensagem: 'Não foi possível consultar o CNPJ agora. Preencha os dados ou tente de novo.', rede: true };
        }
    }

    /**
     * Preencher campos com dados da empresa (CNPJ)
     */
    function preencherDadosEmpresa(dados) {
        const mapeamento = {
            // Dados da empresa
            'nome': dados.razao_social,
            'id_nome': dados.razao_social,
            'razao_social': dados.razao_social,
            'nome_fantasia': dados.nome_fantasia,
            'id_nome_fantasia': dados.nome_fantasia,

            // Contato
            'email': dados.email,
            'id_email': dados.email,
            'telefone': dados.telefone,
            'id_telefone': dados.telefone,

            // Endereco
            'cep': dados.cep,
            'id_cep': dados.cep,
            'logradouro': dados.logradouro,
            'id_logradouro': dados.logradouro,
            'numero': dados.numero,
            'id_numero': dados.numero,
            'complemento': dados.complemento,
            'id_complemento': dados.complemento,
            'bairro': dados.bairro,
            'id_bairro': dados.bairro,
            'cidade': dados.cidade,
            'id_cidade': dados.cidade,
            'estado': dados.estado,
            'id_estado': dados.estado
        };

        Object.keys(mapeamento).forEach(campo => {
            const valor = mapeamento[campo];
            if (valor) {
                const elemento = document.querySelector(`[name="${campo}"]`) ||
                                document.getElementById(campo);
                if (elemento && !elemento.value) {
                    elemento.value = valor;
                    elemento.dispatchEvent(new Event('change'));
                }
            }
        });

        // Mostrar situacao cadastral
        if (dados.situacao_cadastral) {
            const situacaoDiv = document.getElementById('situacao-cnpj');
            if (situacaoDiv) {
                situacaoDiv.innerHTML = `<span class="badge ${dados.situacao_cadastral === 'ATIVA' ? 'bg-success' : 'bg-danger'}">${dados.situacao_cadastral}</span>`;
            }
        }
    }

    /**
     * Apply currency mask
     */
    function mascaraMoeda(value) {
        value = value.replace(/\D/g, '');
        value = (parseInt(value) / 100).toFixed(2);
        value = value.replace('.', ',');
        value = value.replace(/(\d)(?=(\d{3})+(?!\d))/g, '$1.');
        return 'R$ ' + value;
    }

    // ========================================================================
    // FORM VALIDATION
    // ========================================================================

    /**
     * Validate CPF
     */
    function validarCPF(cpf) {
        cpf = cpf.replace(/\D/g, '');

        if (cpf.length !== 11 || /^(\d)\1{10}$/.test(cpf)) {
            return false;
        }

        let soma = 0;
        let resto;

        for (let i = 1; i <= 9; i++) {
            soma += parseInt(cpf.substring(i - 1, i)) * (11 - i);
        }

        resto = (soma * 10) % 11;
        if (resto === 10 || resto === 11) resto = 0;
        if (resto !== parseInt(cpf.substring(9, 10))) return false;

        soma = 0;
        for (let i = 1; i <= 10; i++) {
            soma += parseInt(cpf.substring(i - 1, i)) * (12 - i);
        }

        resto = (soma * 10) % 11;
        if (resto === 10 || resto === 11) resto = 0;
        if (resto !== parseInt(cpf.substring(10, 11))) return false;

        return true;
    }

    /**
     * Validate CNPJ - Suporta formato numérico e alfanumérico (2026+)
     */
    function validarCNPJ(cnpj) {
        const cnpjLimpo = cnpj.replace(/[.\-\/]/g, '');

        if (cnpjLimpo.length !== 14) {
            return false;
        }

        const isNumerico = /^\d{14}$/.test(cnpjLimpo);

        if (isNumerico) {
            const numeros = cnpjLimpo.replace(/\D/g, '');

            if (/^(\d)\1{13}$/.test(numeros)) {
                return false;
            }

            let tamanho = numeros.length - 2;
            let digitosOriginais = numeros.substring(tamanho);
            let soma = 0;
            let pos = tamanho - 7;

            for (let i = tamanho; i >= 1; i--) {
                soma += numeros.charAt(tamanho - i) * pos--;
                if (pos < 2) pos = 9;
            }

            let resultado = soma % 11 < 2 ? 0 : 11 - soma % 11;
            if (resultado != digitosOriginais.charAt(0)) return false;

            tamanho = tamanho + 1;
            soma = 0;
            pos = tamanho - 7;

            for (let i = tamanho; i >= 1; i--) {
                soma += numeros.charAt(tamanho - i) * pos--;
                if (pos < 2) pos = 9;
            }

            resultado = soma % 11 < 2 ? 0 : 11 - soma % 11;
            if (resultado != digitosOriginais.charAt(1)) return false;

            return true;
        } else {
            // CNPJ alfanumérico (formato 2026+)
            const formatoAlfanumerico = /^[A-Z0-9]{14}$/;
            if (!formatoAlfanumerico.test(cnpjLimpo)) {
                return false;
            }
            console.info('CNPJ alfanumérico detectado. Validação completa disponível após 2026.');
            return true;
        }
    }

    /**
     * Validate email
     */
    function validarEmail(email) {
        const re = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;
        return re.test(email);
    }

    // ========================================================================
    // TIPO PESSOA (PF/PJ) TOGGLE
    // ========================================================================

    function initTipoPessoaToggle() {
        // Buscar tanto select quanto radio buttons
        const tipoPessoaSelect = document.querySelector('select[name="tipo_pessoa"]');
        const tipoPessoaRadios = document.querySelectorAll('input[name="tipo_pessoa"]');
        // Só em telas com PF/PJ: sem isto, qualquer formulário com id_nome
        // (contabilidade, imobiliária...) tinha o rótulo trocado por "Nome completo".
        if (!tipoPessoaSelect && !tipoPessoaRadios.length) return;

        // Elementos do formulário
        const camposPF = document.getElementById('campos-pf');
        const camposPJ = document.getElementById('campos-pj');
        const cardConjuge = document.getElementById('card-conjuge');
        const labelNome = document.querySelector('label[for="id_nome"]');
        const tituloIdentificacao = document.getElementById('titulo-identificacao');

        function getTipoPessoa() {
            // Se for select
            if (tipoPessoaSelect) {
                return tipoPessoaSelect.value;
            }
            // Se for radio buttons
            const checkedRadio = document.querySelector('input[name="tipo_pessoa"]:checked');
            return checkedRadio ? checkedRadio.value : 'PF';
        }

        const CAMPOS_PJ = ['cnpj', 'nome_fantasia', 'inscricao_estadual',
                           'inscricao_municipal', 'responsavel_legal', 'responsavel_cpf'];
        const CAMPOS_PF = ['cpf', 'rg', 'data_nascimento', 'estado_civil', 'profissao',
                           'conjuge_nome', 'conjuge_cpf', 'conjuge_rg'];
        const CAMPOS_CONJUGE = ['conjuge_nome', 'conjuge_cpf', 'conjuge_rg'];
        const estadoCivil = document.querySelector('select[name="estado_civil"]');

        function valor(nome) {
            const campo = document.querySelector(`[name="${nome}"]`);
            return campo ? (campo.value || '').trim() : '';
        }

        // UX30: cônjuge só para casado(a) / união estável — ou se já tiver dados
        function conjugeVisivel(isPF) {
            if (!isPF) return false;
            const ec = estadoCivil ? estadoCivil.value : '';
            if (!estadoCivil) return true;
            return ec === 'CASADO' || ec === 'UNIAO_ESTAVEL' || CAMPOS_CONJUGE.some(n => valor(n));
        }

        function toggleCampos() {
            const isPF = getTipoPessoa() === 'PF';
            const isPJ = !isPF;

            // Esconde sem apagar: trocar PF/PJ por engano não perde o que foi digitado
            if (camposPF) camposPF.style.display = isPF ? 'block' : 'none';
            if (camposPJ) camposPJ.style.display = isPJ ? 'block' : 'none';
            if (cardConjuge) cardConjuge.style.display = conjugeVisivel(isPF) ? 'block' : 'none';

            if (labelNome) {
                // Com .campo-obrigatorio o CSS já põe o "*" vermelho: não repetir.
                const asterisco = labelNome.closest('.campo-obrigatorio, .required-field')
                    ? '' : ' <span class="text-danger">*</span>';
                labelNome.innerHTML = (isPF ? 'Nome completo' : 'Razão social') + asterisco;
            }
            if (tituloIdentificacao) {
                tituloIdentificacao.textContent = isPF ? 'Dados pessoais' : 'Dados da empresa';
            }
            const campoNome = document.querySelector('input[name="nome"]');
            if (campoNome) {
                campoNome.placeholder = isPF ? 'Ex.: Maria da Silva' : 'Ex.: Construtora Exemplo Ltda';
            }
        }

        if (estadoCivil) estadoCivil.addEventListener('change', toggleCampos);

        // Ao salvar, os campos do outro tipo vão vazios (não ficam dados de PJ num PF)
        const formComprador = (camposPF || camposPJ) ? (camposPF || camposPJ).closest('form') : null;
        if (formComprador) {
            formComprador.addEventListener('submit', function () {
                const isPF = getTipoPessoa() === 'PF';
                (isPF ? CAMPOS_PJ : CAMPOS_PF).forEach(nome => {
                    const campo = formComprador.querySelector(`[name="${nome}"]`);
                    if (campo) campo.value = '';
                });
                if (isPF && !conjugeVisivel(true)) {
                    CAMPOS_CONJUGE.forEach(nome => {
                        const campo = formComprador.querySelector(`[name="${nome}"]`);
                        if (campo) campo.value = '';
                    });
                }
            });
        }

        // Adicionar event listeners
        if (tipoPessoaSelect) {
            tipoPessoaSelect.addEventListener('change', toggleCampos);
        }

        if (tipoPessoaRadios.length > 0) {
            tipoPessoaRadios.forEach(radio => {
                radio.addEventListener('change', toggleCampos);
            });
        }

        // Executar na carga da página
        toggleCampos();
    }

    // ========================================================================
    // AUTO-APPLY MASKS
    // ========================================================================

    document.addEventListener('DOMContentLoaded', function() {

        // ====================================================================
        // INICIALIZAR TOGGLE PF/PJ
        // ====================================================================
        initTipoPessoaToggle();

        // ====================================================================
        // CPF inputs
        // ====================================================================
        const cpfInputs = document.querySelectorAll('input[name="cpf"], input[name="conjuge_cpf"], input[name="responsavel_cpf"]');
        cpfInputs.forEach(input => {
            // Aplicar máscara em valores já existentes (edição)
            if (input.value) {
                input.value = mascaraCPF(input.value);
            }

            input.addEventListener('input', function(e) {
                e.target.value = mascaraCPF(e.target.value);
            });

            input.addEventListener('blur', function(e) {
                const cpf = e.target.value;
                if (cpf && cpf.length >= 14 && !validarCPF(cpf)) {
                    e.target.classList.add('is-invalid');
                    e.target.classList.remove('is-valid');
                    let feedback = e.target.parentElement.querySelector('.invalid-feedback');
                    if (!feedback) {
                        feedback = document.createElement('div');
                        feedback.className = 'invalid-feedback';
                        feedback.textContent = 'CPF inválido';
                        e.target.parentElement.appendChild(feedback);
                    }
                } else if (cpf && validarCPF(cpf)) {
                    e.target.classList.remove('is-invalid');
                    e.target.classList.add('is-valid');
                } else {
                    e.target.classList.remove('is-invalid', 'is-valid');
                }
            });
        });

        // ====================================================================
        // CNPJ inputs
        // ====================================================================
        const cnpjInputs = document.querySelectorAll('input[name="cnpj"]');
        cnpjInputs.forEach(input => {
            // Aplicar máscara em valores já existentes (edição)
            if (input.value) {
                input.value = mascaraCNPJ(input.value);
            }

            input.addEventListener('input', function(e) {
                e.target.value = mascaraCNPJ(e.target.value);
            });

            input.addEventListener('blur', function(e) {
                const cnpj = e.target.value;
                if (cnpj && cnpj.length >= 18 && !validarCNPJ(cnpj)) {
                    e.target.classList.add('is-invalid');
                    e.target.classList.remove('is-valid');
                    let feedback = e.target.parentElement.querySelector('.invalid-feedback');
                    if (!feedback) {
                        feedback = document.createElement('div');
                        feedback.className = 'invalid-feedback';
                        feedback.textContent = 'CNPJ inválido';
                        e.target.parentElement.appendChild(feedback);
                    }
                } else if (cnpj && validarCNPJ(cnpj)) {
                    e.target.classList.remove('is-invalid');
                    e.target.classList.add('is-valid');
                } else {
                    e.target.classList.remove('is-invalid', 'is-valid');
                }
            });
        });

        // ====================================================================
        // Phone inputs
        // ====================================================================
        const phoneInputs = document.querySelectorAll('input[name="telefone"], input[name="celular"]');
        phoneInputs.forEach(input => {
            input.addEventListener('input', function(e) {
                e.target.value = mascaraTelefone(e.target.value);
            });
        });

        // Consulta em andamento: mantém o valor visível e o campo no envio do formulário
        function marcarBuscando(campo, ativo) {
            campo.readOnly = ativo;
            campo.classList.toggle('buscando', ativo);
            if (ativo) campo.setAttribute('aria-busy', 'true'); else campo.removeAttribute('aria-busy');
        }

        // ====================================================================
        // CEP inputs with ViaCEP integration
        // ====================================================================
        const cepInputs = document.querySelectorAll('input[name="cep"], .cep-input');
        cepInputs.forEach(input => {
            input.addEventListener('input', function(e) {
                e.target.value = mascaraCEP(e.target.value);
            });

            input.addEventListener('blur', async function(e) {
                const cep = e.target.value.replace(/\D/g, '');

                if (cep.length === 8) {
                    marcarBuscando(e.target, true);

                    const resultado = await buscarCEP(cep);

                    marcarBuscando(e.target, false);

                    if (resultado.erro) {
                        showToast(resultado.mensagem, 'warning');
                        // falha de rede não torna o número inválido
                        e.target.classList.toggle('is-invalid', !resultado.rede);
                        e.target.classList.remove('is-valid');
                    } else {
                        e.target.classList.remove('is-invalid');
                        e.target.classList.add('is-valid');
                        preencherEndereco(resultado);
                        showToast('Endereço encontrado.', 'success');
                    }
                }
            });
        });

        // ====================================================================
        // CNPJ inputs with BrasilAPI integration
        // ====================================================================
        const cnpjInputsBrasilApi = document.querySelectorAll('input[name="cnpj"], .cnpj-input');
        cnpjInputsBrasilApi.forEach(input => {
            input.addEventListener('input', function(e) {
                e.target.value = mascaraCNPJ(e.target.value);
            });

            input.addEventListener('blur', async function(e) {
                const cnpj = e.target.value.replace(/\D/g, '');

                if (cnpj.length === 14) {
                    // Validar CNPJ primeiro
                    if (!validarCNPJ(e.target.value)) {
                        showToast('CNPJ inválido.', 'warning');
                        e.target.classList.add('is-invalid');
                        e.target.classList.remove('is-valid');
                        return;
                    }

                    marcarBuscando(e.target, true);

                    const resultado = await buscarCNPJ(cnpj);

                    marcarBuscando(e.target, false);

                    if (resultado.erro) {
                        showToast(resultado.mensagem, 'warning');
                        // falha de rede não torna o número inválido
                        e.target.classList.toggle('is-invalid', !resultado.rede);
                        e.target.classList.remove('is-valid');
                    } else {
                        e.target.classList.remove('is-invalid');
                        e.target.classList.add('is-valid');
                        preencherDadosEmpresa(resultado);

                        // Mensagem com nome da empresa
                        const nomeEmpresa = resultado.nome_fantasia || resultado.razao_social;
                        showToast(`Empresa encontrada: ${nomeEmpresa}`, 'success');
                    }
                }
            });
        });

        // ====================================================================
        // Email inputs
        // ====================================================================
        const emailInputs = document.querySelectorAll('input[type="email"]');
        emailInputs.forEach(input => {
            input.addEventListener('blur', function(e) {
                const email = e.target.value;
                if (email && !validarEmail(email)) {
                    e.target.classList.add('is-invalid');
                    let feedback = e.target.parentElement.querySelector('.invalid-feedback');
                    if (!feedback) {
                        feedback = document.createElement('div');
                        feedback.className = 'invalid-feedback';
                        feedback.textContent = 'Email inválido';
                        e.target.parentElement.appendChild(feedback);
                    }
                } else {
                    e.target.classList.remove('is-invalid');
                    if (email) e.target.classList.add('is-valid');
                }
            });
        });

        // ====================================================================
        // FORM SUBMIT ANIMATION
        // ====================================================================
        const forms = document.querySelectorAll('form');
        forms.forEach(form => {
            form.addEventListener('submit', function(e) {
                const submitBtn = form.querySelector('button[type="submit"]');
                if (submitBtn && !form.classList.contains('no-loading')) {
                    submitBtn.disabled = true;
                    submitBtn.innerHTML = '<span class="spinner-border spinner-border-sm me-2"></span>Processando...';
                }
            });
        });

        // ====================================================================
        // SEARCH WITH DEBOUNCE
        // ====================================================================
        const searchInputs = document.querySelectorAll('input[name="search"]');
        searchInputs.forEach(input => {
            input.addEventListener('input', debounce(function(e) {
                console.log('Searching for:', e.target.value);
            }, 500));
        });

        // ====================================================================
        // ANIMATE ELEMENTS ON SCROLL — desabilitado
        // A animação de fade-in via IntersectionObserver causava flash de
        // conteúdo invisível (opacity:0) ao fazer scroll. Removido.
        // ====================================================================

        // ====================================================================
        // AUTO-DISMISS ALERTS
        // Only dismisses flash-message alerts (alert-dismissible), never
        // static result cards like the rescisão / cessão calculation output.
        // ====================================================================
        const alerts = document.querySelectorAll('.alert.alert-dismissible:not(.alert-permanent)');
        alerts.forEach(function(alert) {
            setTimeout(function() {
                alert.style.transition = 'opacity 0.4s ease';
                alert.style.opacity = '0';
                setTimeout(function() { if (alert.parentNode) alert.parentNode.removeChild(alert); }, 400);
            }, 5000);
        });

        // ====================================================================
        // CONFIRM DELETIONS
        // Targets only btn-danger submit buttons WITHOUT the no-confirm class.
        // Add class="... no-confirm" to calculation buttons to skip this.
        // ====================================================================
        const deleteButtons = document.querySelectorAll('.btn-danger[type="submit"]:not(.no-confirm)');
        deleteButtons.forEach(button => {
            button.addEventListener('click', function(e) {
                if (!confirm('Tem certeza que deseja executar esta ação?')) {
                    e.preventDefault();
                }
            });
        });

        // ====================================================================
        // TABLE ROW CLICK
        // ====================================================================
        const tableRows = document.querySelectorAll('tr[data-href]');
        tableRows.forEach(row => {
            row.style.cursor = 'pointer';
            row.addEventListener('click', function(e) {
                if (e.target.tagName !== 'BUTTON' && e.target.tagName !== 'A') {
                    window.location.href = this.dataset.href;
                }
            });
        });

        // ====================================================================
        // PRINT FUNCTIONALITY
        // ====================================================================
        window.printPage = function() {
            window.print();
        };

        // ====================================================================
        // COPY TO CLIPBOARD
        // ====================================================================
        window.copyToClipboard = function(text) {
            navigator.clipboard.writeText(text).then(() => {
                showToast('Copiado para a área de transferência!', 'success');
            }).catch(() => {
                showToast('Erro ao copiar', 'danger');
            });
        };
    });

    // ========================================================================
    // BRCOBRANCA QUEUE — warm-up do serviço no cold start (Free Tier Render)
    // ========================================================================
    //
    // Uso:
    //   await GestaoContratos.BrcobrancaQueue.prepararApi(btnEl);
    //   // ... fetch de geração de boleto ...
    //
    // Se o serviço estiver rodando, resolve imediatamente (wait=0).
    // Se estiver dormindo, dispara warm-up no servidor e exibe countdown no btn.
    //
    const BrcobrancaQueue = {
        _warmedAt: 0,
        _warmMs: 10 * 60 * 1000,   // considera quente por 10 minutos

        isWarm() {
            return Date.now() - this._warmedAt < this._warmMs;
        },

        markWarm() {
            this._warmedAt = Date.now();
        },

        async prepararApi(btnEl) {
            if (this.isWarm()) return;

            const csrfToken = (document.cookie.match(/csrftoken=([^;]+)/) || [])[1] || '';

            let wait = 0;
            try {
                const resp = await fetch('/financeiro/api/brcobranca/solicitar/', {
                    method: 'POST',
                    headers: { 'X-CSRFToken': csrfToken },
                });
                const data = await resp.json();
                wait = data.wait || 0;
            } catch (_) {
                // Falha na verificação — tenta gerar mesmo assim
            }

            if (wait > 0) {
                await this._countdown(wait, btnEl);
            }

            this.markWarm();
        },

        _countdown(seconds, btnEl) {
            return new Promise(resolve => {
                let remaining = seconds;
                const update = () => {
                    if (btnEl) {
                        btnEl.innerHTML =
                            `<i class="fas fa-power-off fa-spin me-2"></i>Iniciando serviço... ${remaining}s`;
                    }
                };
                update();
                const iv = setInterval(() => {
                    remaining -= 1;
                    update();
                    if (remaining <= 0) {
                        clearInterval(iv);
                        if (btnEl) {
                            btnEl.innerHTML =
                                '<i class="fas fa-spinner fa-spin me-2"></i>Gerando...';
                        }
                        resolve();
                    }
                }, 1000);
            });
        },
    };

    // ========================================================================
    // EXPOSE UTILITY FUNCTIONS GLOBALLY
    // ========================================================================
    window.GestaoContratos = {
        mascaraCPF,
        mascaraCNPJ,
        mascaraTelefone,
        mascaraCEP,
        mascaraMoeda,
        validarCPF,
        validarCNPJ,
        validarEmail,
        buscarCEP,
        preencherEndereco,
        showToast,
        debounce,
        BrcobrancaQueue,
    };

})();

/* UX37: largura da coluna Ações das grades conforme o nº de botões
   (30px no mouse, 40px no toque — igual ao CSS de .ag-grid-actions). */
window.larguraAcoes = function (botoes) {
    const toque = window.matchMedia && window.matchMedia('(pointer: coarse)').matches;
    return 36 + botoes * ((toque ? 40 : 30) + 2);
};
