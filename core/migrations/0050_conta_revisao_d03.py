"""
D03 — Contas com banco e provedor incoerentes.

Aplica a regra de core.conta_revisao.classificar a toda conta:
  • compatível (on-line no banco certo, ou off-line) → nada muda;
  • incoerente (provedor on-line em outro banco, banco sem cobrança on-line,
    provedor vazio ou desconhecido) → passa a Off-line, `revisao_pendente`
    liga (bloqueia novas emissões) e os valores anteriores ficam em
    `revisao_dados_anteriores`, para reversão.

Nunca altera banco, agência, conta, convênio, credenciais, boletos, parcelas
ou recebimentos. A reversão devolve provider e modo anteriores.
O relatório das contas afetadas: `python manage.py contas_em_revisao`.
"""

from django.db import migrations, models

from core.conta_revisao import classificar


def sinalizar_incoerentes(apps, schema_editor):
    Conta = apps.get_model('core', 'ContaBancaria')
    afetadas = 0
    for c in Conta.objects.all().only('pk', 'banco', 'provider', 'modo_cobranca'):
        modo, prov, motivo = classificar(c.banco, c.provider)
        if not motivo:
            continue
        Conta.objects.filter(pk=c.pk).update(
            modo_cobranca=modo,
            provider=prov,
            revisao_pendente=True,
            revisao_motivo=motivo[:255],
            revisao_dados_anteriores={
                'banco': c.banco,
                'provider': c.provider,
                'modo_cobranca': c.modo_cobranca,
            },
        )
        afetadas += 1
    if afetadas:
        print(f'\n  D03: {afetadas} conta(s) bancária(s) passaram a Off-line com revisão '
              f'pendente. Relatório: python manage.py contas_em_revisao')


def reverter(apps, schema_editor):
    Conta = apps.get_model('core', 'ContaBancaria')
    for c in Conta.objects.filter(revisao_pendente=True).only('pk', 'revisao_dados_anteriores'):
        ant = c.revisao_dados_anteriores or {}
        campos = {k: ant[k] for k in ('provider', 'modo_cobranca') if k in ant}
        if campos:
            Conta.objects.filter(pk=c.pk).update(**campos)


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0049_ux30_comprador_textos"),
    ]

    operations = [
        migrations.AddField(
            model_name="contabancaria",
            name="revisao_dados_anteriores",
            field=models.JSONField(
                blank=True,
                default=dict,
                help_text="Banco, provedor e modo antes da correção automática (sem segredos).",
                verbose_name="Dados anteriores à revisão",
            ),
        ),
        migrations.AddField(
            model_name="contabancaria",
            name="revisao_motivo",
            field=models.CharField(
                blank=True, default="", max_length=255, verbose_name="Motivo da revisão"
            ),
        ),
        migrations.AddField(
            model_name="contabancaria",
            name="revisao_pendente",
            field=models.BooleanField(
                default=False,
                help_text="Emissão bloqueada até a conferência dos dados da conta.",
                verbose_name="Revisão pendente",
            ),
        ),
        migrations.RunPython(sinalizar_incoerentes, reverter),
    ]
