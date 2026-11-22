# Sécurité

- API liée à `127.0.0.1` uniquement, refus de toute autre interface ; jeton aléatoire de 256 bits généré à chaque lancement et transmis par l'environnement (pas en ligne de commande).
- Clés API et identifiants d'imprimantes dans le **trousseau du système** ; jamais en base, jamais dans les sauvegardes, jamais renvoyés en clair à l'interface. Sans trousseau (Linux sans Secret Service), repli chiffré local signalé comme moins sûr.
- CSP stricte dans la WebView ; aucune permission shell côté interface.
- Chemins de fichiers vérifiés (pas de traversée de répertoire), archives de sauvegarde vérifiées (manifeste, SHA-256, `PRAGMA integrity_check`) avant restauration, sauvegarde de sécurité automatique.
- Actions de l'assistant soumises à confirmation et journalisées ; commandes machine limitées aux capacités annoncées par l'imprimante.

[← Retour au README](../README.md)
