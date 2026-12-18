# license-issuer (herramienta interna, NO se distribuye)

Emite las licencias JWT EdDSA que verifica `src-python/superifttt/licensing.py`.

```
python gen_keys.py --out ../../scripts/keys          # una sola vez; guarda la privada en un gestor de secretos
python issue.py --key ../../scripts/keys/license_private.pem \
    --machine-code <código que pega el cliente> --customer "Gestoría López SL" \
    --customer-id C-0042 --plan pro --days 365 > licencia.txt
```

- La clave **privada** no entra nunca en el repositorio ni en el build (`scripts/keys/` está en `.gitignore`).
- `build_engine.ps1` incrusta solo la **pública** (`license_public.pem`) en `superifttt/_license_key.py`.
- Planes: ver `PLANS` en `issue.py`. `--limit max_rules=50` sobrescribe un límite concreto.
