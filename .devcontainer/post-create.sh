#!/usr/bin/env bash
# Overeni vyvojoveho prostredi po vytvoreni kontejneru.
#
# Skript je zamerne neshazujici: kdyz neco chybi, jen to vypise.
# Slouzi jako rychla kontrola, ze Python a zavislosti jsou pripravene.

set -u

echo "== Python =="
python --version || echo "  CHYBI: python"
python -c "import strawberry, fastapi; print('  strawberry + fastapi OK')" \
    || echo "  CHYBI: strawberry/fastapi"
python -c "import sqlalchemy, asyncpg; print('  sqlalchemy + asyncpg OK')" \
    || echo "  CHYBI: sqlalchemy/asyncpg"
python -c "import uoishelpers; print('  uoishelpers OK')" \
    || echo "  CHYBI: uoishelpers"

echo "== Testovani =="
python -c "import pytest, debugpy; print('  pytest + debugpy OK')" \
    || echo "  CHYBI: pytest/debugpy"

echo "== Hotovo =="
