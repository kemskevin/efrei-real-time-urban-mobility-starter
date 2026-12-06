# Tests

219 tests pytest, exécutés **sans base de données ni réseau** (faux clients
aux frontières du code). Couverture : 100 % sur `backend/`, `data_pipeline/`
et `frontend/`.

```bash
pytest --cov
```

Inventaire par fichier, stratégie, configuration SonarQube et Quality Gate :
[`docs/tests-qualite.md`](../docs/tests-qualite.md).
