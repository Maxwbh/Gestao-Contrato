from django.apps import AppConfig


class ContratosConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'contratos'
    verbose_name = 'Gestão de Contratos'

    def ready(self):
        from . import signals  # noqa: F401
