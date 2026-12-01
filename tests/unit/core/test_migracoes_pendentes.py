"""Garante que toda mudança de modelo vem acompanhada da migração.

Sem este teste, uma alteração de escolhas (choices) passou para hml sem a
migração correspondente, e o Django só avisava no ``migrate``.
"""
from io import StringIO

import pytest
from django.core.management import call_command
from django.test import override_settings


# O pytest.ini usa --no-migrations, que troca MIGRATION_MODULES por um objeto
# que esconde as migrações; aqui o makemigrations precisa enxergar as reais.
@override_settings(MIGRATION_MODULES={})
@pytest.mark.django_db
def test_nao_ha_migracoes_pendentes():
    saida = StringIO()
    try:
        call_command('makemigrations', '--check', '--dry-run', stdout=saida, stderr=saida)
    except SystemExit as exc:  # --check sai com código 1 quando há mudanças
        if exc.code:
            pytest.fail(f'Há mudanças de modelo sem migração:\n{saida.getvalue()}')
