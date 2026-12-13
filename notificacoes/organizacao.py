"""
D18 (HU-20): organização responsável pelas notificações já existentes.

Função isolada (recebe o modelo) para ser usada pela data migration com o
modelo histórico e testada diretamente.
"""
from django.db.models import OuterRef, Subquery


def preencher_organizacao_historico(Notificacao):
    """
    Preenche imobiliária e contabilidade das notificações antigas a partir de
    parcela → contrato → imobiliária (e a contabilidade da imobiliária), com
    origem PARCELA. As sem parcela ficam sem organização e sem origem
    (sem vínculo identificável: só o administrador global vê).

    Não altera registros que já têm imobiliária. Retorna quantos atualizou.
    """
    Parcela = Notificacao._meta.get_field('parcela').related_model
    contrato_da_parcela = Parcela.objects.filter(pk=OuterRef('parcela_id'))
    return (
        Notificacao.objects
        .filter(parcela__isnull=False, imobiliaria__isnull=True)
        .update(
            imobiliaria_id=Subquery(
                contrato_da_parcela.values('contrato__imobiliaria_id')[:1]),
            contabilidade_id=Subquery(
                contrato_da_parcela.values('contrato__imobiliaria__contabilidade_id')[:1]),
            origem='PARCELA',
        )
    )
