#!/usr/bin/env bash
# Overeni vyvojoveho prostredi po vytvoreni kontejneru.
#
# Skript je zamerne neshazujici: kdyz neco chybi, jen to vypise.
# Ma slouzit jako rychla kontrola, ze Python i Rust jsou pripravene.

set -u

echo "== Python =="
python --version || echo "  CHYBI: python"
python -c "import strawberry, fastapi; print('  strawberry + fastapi OK')" \
    || echo "  CHYBI: strawberry/fastapi"

echo "== Rust =="
if command -v cargo >/dev/null 2>&1; then
    cargo --version
    rustc --version
    rustfmt --version || echo "  CHYBI: rustfmt"
    cargo clippy --version || echo "  CHYBI: clippy"
else
    echo "  CHYBI: cargo"
fi

echo "== Rust nastroje =="
for tool in cargo-watch cargo-nextest sqlx; do
    if command -v "$tool" >/dev/null 2>&1; then
        echo "  $tool OK"
    else
        echo "  CHYBI: $tool"
    fi
done

echo "== Debugger =="
if command -v lldb >/dev/null 2>&1; then
    lldb --version | head -1
else
    echo "  CHYBI: lldb"
fi

echo "== Rust workspace =="
if [ -f /app/rust/Cargo.toml ]; then
    echo "  /app/rust nalezen"
    # Prvni build stahne zavislosti; muze trvat nekolik minut.
    if [ "${SKIP_CARGO_FETCH:-0}" != "1" ]; then
        (cd /app/rust && cargo fetch --quiet) \
            && echo "  zavislosti stazeny" \
            || echo "  VAROVANI: cargo fetch selhal (zkontrolujte sit)"
    fi
else
    echo "  CHYBI: /app/rust/Cargo.toml"
fi

echo "== Hotovo =="
