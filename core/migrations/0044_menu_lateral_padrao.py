"""
P4 da 4ª revisão de UX: o menu lateral passa a ser o padrão no computador.

`PerfilUsuario.menu_lateral` vira escolha de três estados:
  - vazio (None): o usuário ainda não escolheu → vale MENU_LATERAL_PADRAO;
  - True / False: escolha do usuário, que sempre prevalece.

Quem já ligou o menu lateral (True) continua com ele. O valor False era só o
padrão do campo — não dá para distinguir de uma escolha — e passa a vazio.
"""
from django.db import migrations, models


def false_vira_sem_escolha(apps, schema_editor):
    Perfil = apps.get_model('core', 'PerfilUsuario')
    Perfil.objects.filter(menu_lateral=False).update(menu_lateral=None)


def sem_escolha_vira_false(apps, schema_editor):
    Perfil = apps.get_model('core', 'PerfilUsuario')
    Perfil.objects.filter(menu_lateral__isnull=True).update(menu_lateral=False)


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0043_preferencias_menu_e_favoritos"),
    ]

    operations = [
        migrations.AlterField(
            model_name="perfilusuario",
            name="menu_lateral",
            field=models.BooleanField(
                blank=True, default=None, null=True, verbose_name="Usar menu lateral"
            ),
        ),
        migrations.RunPython(false_vira_sem_escolha, sem_escolha_vira_false),
    ]
