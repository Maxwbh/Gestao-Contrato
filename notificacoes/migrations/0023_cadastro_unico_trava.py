"""
Trava de cadastro único em E-mail e WhatsApp e retirada do cadastro de SMS
(o SMS usa os parâmetros TWILIO_*; ver a migração 0022).
"""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('notificacoes', '0022_cadastro_unico_dados'),
    ]

    operations = [
        migrations.AddField(
            model_name='configuracaoemail',
            name='unico',
            field=models.BooleanField(default=True, editable=False, unique=True),
        ),
        migrations.AddField(
            model_name='configuracaowhatsapp',
            name='unico',
            field=models.BooleanField(default=True, editable=False, unique=True),
        ),
        migrations.DeleteModel(name='ConfiguracaoSMS'),
    ]
