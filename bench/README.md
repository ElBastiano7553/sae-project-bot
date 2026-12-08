# Banc d'essai de l'IA locale

Protocole complet : [docs/AI_LOCAL_BENCHMARK.md](../docs/AI_LOCAL_BENCHMARK.md).

* `exemple-synthetique.json` : cas **inventé**, pour vérifier que l'outil tourne. Il ne sert pas à choisir un modèle.
* Les vrais cas (2 à 3 réunions réelles) sont créés avec `python -m src.ai.bench exporter …` : ils sont
  pseudonymisés, mais restent des données de l'équipe. **Ne les ajoutez pas au dépôt Git** : rangez-les dans
  `bench/prives/` (ignoré par Git).
