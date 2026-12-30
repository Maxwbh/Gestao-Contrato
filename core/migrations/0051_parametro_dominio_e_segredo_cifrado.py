"""
Tela de parâmetros: domínio Lista (com opções) e Texto longo, grupos que
faltavam e segredos (Senha / Token) cifrados no banco.

A definição (domínio, opções, grupo, descrição) vem do registro do sistema em
``sync_params_from_env.PARAMETROS``; o valor gravado não muda, exceto os
segredos, que passam a ser guardados cifrados (Fernet, ``core.crypto``).
"""
from django.db import migrations, models

PREFIXO_CIFRADO = 'gAAAAA'


def aplicar(apps, schema_editor):
    from core.crypto import encrypt_str
    from core.management.commands.sync_params_from_env import PARAMETROS

    Parametro = apps.get_model('core', 'ParametroSistema')
    definicoes = {item[0]: item for item in PARAMETROS}
    for p in Parametro.objects.all():
        campos = []
        item = definicoes.get(p.chave)
        if item:
            _, grupo, tipo, _, descricao = item[:5]
            opcoes = item[5] if len(item) > 5 else []
            for campo, valor in (('grupo', grupo), ('tipo', tipo), ('descricao', descricao), ('opcoes', opcoes)):
                if getattr(p, campo) != valor:
                    setattr(p, campo, valor)
                    campos.append(campo)
        if p.tipo == 'secret' and p.valor and not p.valor.startswith(PREFIXO_CIFRADO):
            p.valor = encrypt_str(p.valor)
            campos.append('valor')
        if campos:
            p.save(update_fields=campos)


def reverter(apps, schema_editor):
    from core.crypto import decrypt_str

    Parametro = apps.get_model('core', 'ParametroSistema')
    for p in Parametro.objects.filter(tipo='secret').exclude(valor=''):
        if p.valor.startswith(PREFIXO_CIFRADO):
            p.valor = decrypt_str(p.valor)
            p.save(update_fields=['valor'])
    Parametro.objects.filter(tipo__in=['lista', 'texto']).update(tipo='str')


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0050_conta_revisao_d03'),
    ]

    operations = [
        migrations.AlterField(
            model_name='parametrosistema',
            name='chave',
            field=models.CharField(max_length=100, unique=True, verbose_name='Nome'),
        ),
        migrations.AlterField(
            model_name='parametrosistema',
            name='tipo',
            field=models.CharField(
                choices=[('str', 'Texto'), ('texto', 'Texto longo'), ('int', 'Número'),
                         ('bool', 'Sim / Não'), ('lista', 'Lista'), ('secret', 'Senha / Token')],
                default='str', max_length=10, verbose_name='Domínio'),
        ),
        migrations.AlterField(
            model_name='parametrosistema',
            name='grupo',
            field=models.CharField(
                choices=[('email', 'E-mail SMTP'), ('twilio', 'Twilio (SMS / WhatsApp)'),
                         ('imap', 'Bounce / IMAP'), ('teste', 'Modo de Teste'),
                         ('notificacao', 'Notificações'), ('tarefa', 'Tarefas Agendadas'),
                         ('pycobranca', 'pyCobrança (motor offline)'), ('portal', 'Portal do Comprador'),
                         ('aplicacao', 'Aplicação'), ('bcb', 'APIs BCB'), ('seguranca', 'Segurança'),
                         ('chatbot_ia', 'Inteligência artificial')],
                default='aplicacao', max_length=20, verbose_name='Grupo'),
        ),
        migrations.AddField(
            model_name='parametrosistema',
            name='opcoes',
            field=models.JSONField(blank=True, default=list,
                                   help_text='Domínio Lista: pares [valor, rótulo] aceitos.',
                                   verbose_name='Opções'),
        ),
        migrations.RunPython(aplicar, reverter),
    ]
