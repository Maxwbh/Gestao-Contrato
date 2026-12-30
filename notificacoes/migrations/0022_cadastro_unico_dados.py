"""
Cadastro único de E-mail e WhatsApp, e SMS pelos parâmetros TWILIO_*.

1. SMS: o cadastro ConfiguracaoSMS sai. O registro Twilio ativo (o alterado por
   último) é copiado para os parâmetros TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN e
   TWILIO_PHONE_NUMBER, só onde o parâmetro ainda está vazio. O token é gravado
   cifrado, como todo parâmetro Senha / Token.
2. E-mail e WhatsApp: fica um registro só, o ativo alterado por último (sem
   nenhum ativo, o alterado por último). Os outros são apagados e o nome de
   cada um vai para o log da migração.

A trava no banco (campo ``unico``) vem na migração seguinte, que precisa ser
separada para o ALTER TABLE não cair sobre as exclusões desta.
"""
from django.db import migrations

PREFIXO_CIFRADO = 'gAAAAA'

COPIA_SMS = (
    # (parâmetro, campo do SMS, domínio)
    ('TWILIO_ACCOUNT_SID', 'account_sid', 'str'),
    ('TWILIO_AUTH_TOKEN', 'auth_token', 'secret'),
    ('TWILIO_PHONE_NUMBER', 'numero_remetente', 'str'),
)


def _log(texto):
    print(f'\n  [notificacoes 0022] {texto}', end='')


def copiar_sms_para_parametros(apps, schema_editor):
    from core.crypto import encrypt_str
    from core.management.commands.sync_params_from_env import PARAMETROS

    SMS = apps.get_model('notificacoes', 'ConfiguracaoSMS')
    Parametro = apps.get_model('core', 'ParametroSistema')
    sms = (SMS.objects.filter(ativo=True, provedor='TWILIO').order_by('-atualizado_em', '-pk').first()
           or SMS.objects.filter(provedor='TWILIO').order_by('-atualizado_em', '-pk').first())
    if not sms:
        return
    definicoes = {item[0]: item for item in PARAMETROS}
    copiados = []
    for chave, campo, tipo in COPIA_SMS:
        valor = (getattr(sms, campo) or '').strip()
        if not valor:
            continue
        p = Parametro.objects.filter(chave=chave).first()
        if p and p.valor:
            continue  # parâmetro já preenchido: vale o da tela
        gravado = encrypt_str(valor) if tipo == 'secret' and not valor.startswith(PREFIXO_CIFRADO) else valor
        if p:
            p.valor = gravado
            p.modificado_manualmente = True
            p.save(update_fields=['valor', 'modificado_manualmente'])
        else:
            item = definicoes.get(chave)
            Parametro.objects.create(
                chave=chave, valor=gravado, tipo=tipo,
                grupo=item[1] if item else 'twilio',
                descricao=item[4] if item else '',
                modificado_manualmente=True,
            )
        copiados.append(chave)
    if copiados:
        _log(f'SMS "{sms.nome}" copiado para {", ".join(copiados)}.')


def manter_um_registro(apps, schema_editor):
    for modelo in ('ConfiguracaoEmail', 'ConfiguracaoWhatsApp'):
        Model = apps.get_model('notificacoes', modelo)
        ordem = ('-atualizado_em', '-pk')
        manter = (Model.objects.filter(ativo=True).order_by(*ordem).first()
                  or Model.objects.order_by(*ordem).first())
        if not manter:
            continue
        sobras = Model.objects.exclude(pk=manter.pk)
        nomes = list(sobras.values_list('nome', flat=True))
        if nomes:
            sobras.delete()
            _log(f'{modelo}: mantido "{manter.nome}"; apagados: '
                 + ', '.join(f'"{n}"' for n in nomes) + '.')


def aplicar(apps, schema_editor):
    copiar_sms_para_parametros(apps, schema_editor)
    manter_um_registro(apps, schema_editor)


class Migration(migrations.Migration):

    dependencies = [
        ('notificacoes', '0021_revisao_textos_ajuda'),
        ('core', '0051_parametro_dominio_e_segredo_cifrado'),
    ]

    operations = [
        # Sem volta dos dados: os registros apagados não são recriados.
        migrations.RunPython(aplicar, migrations.RunPython.noop),
    ]
