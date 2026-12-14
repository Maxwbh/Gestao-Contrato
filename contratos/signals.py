"""
Signals do app contratos.

D14 (HU-15): a consulta de índices passou a exigir `view_indicereajuste`.
Para o usuário interno não perder a consulta que sempre teve, quem recebe um
acesso a imobiliária (AcessoUsuario) ganha essa permissão. Ela pode ser
retirada depois pelo Admin do Django (Usuários → Permissões do usuário).
"""
from django.db.models.signals import post_save
from django.dispatch import receiver


@receiver(post_save, sender='core.AcessoUsuario')
def conceder_consulta_indices(sender, instance, created, **kwargs):
    if not created or kwargs.get('raw'):
        return
    from django.contrib.auth.models import Permission
    perm = Permission.objects.filter(
        content_type__app_label='contratos', codename='view_indicereajuste',
    ).first()
    if perm and instance.usuario_id:
        instance.usuario.user_permissions.add(perm)


@receiver(post_save, sender='contratos.Contrato')
def vincular_comprador_a_imobiliaria_do_contrato(sender, instance, **kwargs):
    """D17: todo contrato garante o vínculo cadastral do comprador com a
    imobiliária do contrato (cadastro simples, wizard, importação, comandos)."""
    if kwargs.get('raw') or not instance.comprador_id or not instance.imobiliaria_id:
        return
    from core.models import CompradorImobiliaria, vincular_comprador_imobiliaria
    vincular_comprador_imobiliaria(
        instance.comprador_id, instance.imobiliaria_id,
        origem=CompradorImobiliaria.ORIGEM_CONTRATO,
    )
